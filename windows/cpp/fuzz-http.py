#!/usr/bin/env python3
"""Feeds hostile HTTP responses to the C++ test build and checks that it neither crashes nor
reports a memory error (use it with the AddressSanitizer build).

    python fuzz-http.py [--exe PATH]

For each case a loopback server answers every connection with the same raw bytes and the exe runs
`scenario kt-starbucks` against it. Checks: exit code 0, no sanitizer report on stderr, the log is
valid (tools/bench/validate_log.py), and the outcome is what the case expects (`expect` below; None
means "any outcome except a crash"). The probe request is the first one, so a hostile answer to it
is the whole test. Python 3 standard library only.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
HOSTS = ("captive.apple.com", "first.wifi.olleh.com", "offportal.test")
OK = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"


def chunked(parts, trailer=b""):
    body = b"".join(b"%x\r\n%s\r\n" % (len(p), p) for p in parts)
    return OK + b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n" + body + b"0\r\n" + trailer + b"\r\n"


CASES = {
    # control cases: the answer is well formed and says "Success" -> already online
    "plain-success": (OK + b"Content-Length: 7\r\n\r\nSuccess", "already online"),
    "chunked-success": (chunked([b"Suc", b"cess"]), "already online"),
    "chunked-extension-trailer": (chunked([b"Succ", b"ess"], b"X-T: 1\r\n").replace(b"4\r\n", b"4;ext=1\r\n", 1), "already online"),
    "close-delimited-success": (OK + b"\r\nSuccess", "already online"),
    "lf-only-lines": (b"HTTP/1.1 200 OK\nContent-Length: 7\n\nSuccess", "already online"),
    # hostile: the exe must survive and report something sensible
    "chunk-size-huge": (OK + b"Transfer-Encoding: chunked\r\n\r\nFFFFFFFFFFFFFFFF\r\nxx\r\n0\r\n\r\n", "network unreachable"),
    "chunk-size-overflow": (OK + b"Transfer-Encoding: chunked\r\n\r\n" + b"F" * 40 + b"\r\nxx\r\n0\r\n\r\n", "network unreachable"),
    "chunk-size-signed": (OK + b"Transfer-Encoding: chunked\r\n\r\n-5\r\nxx\r\n0\r\n\r\n", "network unreachable"),
    "chunk-size-0x": (OK + b"Transfer-Encoding: chunked\r\n\r\n0x4\r\nSucc\r\n0\r\n\r\n", "network unreachable"),
    "chunk-size-empty": (OK + b"Transfer-Encoding: chunked\r\n\r\n\r\nxx\r\n0\r\n\r\n", "network unreachable"),
    "chunk-truncated": (OK + b"Transfer-Encoding: chunked\r\n\r\n10\r\nshort", "network unreachable"),
    "length-overflow": (OK + b"Content-Length: 99999999999999999999999\r\n\r\nSuccess", None),
    "length-over-cap": (OK + b"Content-Length: 5000000\r\n\r\n" + b"A" * 100000, "network unreachable"),
    "length-negative": (OK + b"Content-Length: -1\r\n\r\nSuccess", None),
    "length-trailing-junk": (OK + b"Content-Length: 7abc\r\n\r\nSuccess", None),
    "length-short-body": (OK + b"Content-Length: 100\r\n\r\nSuccess", "network unreachable"),
    "header-line-200k": (OK + b"X-Big: " + b"A" * 200000 + b"\r\n\r\n", "network unreachable"),
    "header-no-newline-200k": (b"HTTP/1.1 200 OK\r\nX: " + b"B" * 200000, "network unreachable"),
    "headers-300": (OK + b"".join(b"X-%d: v\r\n" % i for i in range(300)) + b"\r\nSuccess", "network unreachable"),
    "status-99999": (b"HTTP/1.1 99999 X\r\n\r\n", "network unreachable"),
    "status-short": (b"HTTP/1.1 20\r\n\r\n", "network unreachable"),
    "status-empty": (b"\r\n\r\n", "network unreachable"),
    "status-binary": (bytes(range(256)) * 4, "network unreachable"),
    "nul-bytes": (b"HTTP/1.1 200 OK\r\nContent-Length: 12\r\n\r\n" + b"\x00" * 12, "unrecognized portal"),
    "body-8mb": (OK + b"\r\n" + b"S" * (8 * 1024 * 1024), "network unreachable"),
    "location-crlf": (b"HTTP/1.1 302 Found\r\nLocation: http://first.wifi.olleh.com/webauth/index.html\rX-Evil: 1\r\nContent-Length: 0\r\n\r\n", "unrecognized portal"),
    "location-space": (b"HTTP/1.1 302 Found\r\nLocation: http://first.wifi.olleh.com/a b\r\nContent-Length: 0\r\n\r\n", "unrecognized portal"),
    "location-https": (b"HTTP/1.1 302 Found\r\nLocation: https://first.wifi.olleh.com/x\r\nContent-Length: 0\r\n\r\n", "unrecognized portal"),
    "location-long-host": (b"HTTP/1.1 302 Found\r\nLocation: http://" + b"a" * 5000 + b"/x\r\nContent-Length: 0\r\n\r\n", "unrecognized portal"),
    "location-weird-host": (b"HTTP/1.1 302 Found\r\nLocation: http://host\x01name/x\r\nContent-Length: 0\r\n\r\n", "unrecognized portal"),
}


def serve(payload, stop):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    listener.settimeout(0.2)

    def handle(conn):
        try:
            conn.settimeout(2)
            try:
                conn.recv(65536)
            except OSError:
                pass
            conn.sendall(payload)
        except OSError:
            pass
        finally:
            try:
                conn.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            conn.close()

    def loop():
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=handle, args=(conn,), daemon=True).start()
        listener.close()

    threading.Thread(target=loop, daemon=True).start()
    return listener.getsockname()[1]


def run_case(exe, name, payload, expect, out):
    stop = threading.Event()
    port = serve(payload, stop)
    env = dict(os.environ)
    env["FREEPASS_TEST_MAP"] = ",".join(f"{h}=127.0.0.1:{port}" for h in HOSTS)
    log = out / f"{name}.jsonl"
    if log.exists():
        log.unlink()
    try:
        done = subprocess.run([str(exe), "scenario", "kt-starbucks", "--log", str(log)], env=env, capture_output=True, timeout=120)
    finally:
        stop.set()
    problems = []
    err = done.stderr.decode(errors="replace")
    if done.returncode != 0:
        problems.append(f"exit code {done.returncode}")
    if "Sanitizer" in err or "ERROR:" in err:
        problems.append("sanitizer report: " + err[:600])
    events = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines() if l.strip()] if log.exists() else []
    outcomes = [e for e in events if e["event"] == "outcome"]
    if len(outcomes) != 1:
        problems.append(f"{len(outcomes)} outcome events")
    elif expect and outcomes[0]["result"] != expect:
        problems.append(f"outcome {outcomes[0]['result']!r}, expected {expect!r}")
    return name, problems, outcomes[0]["result"] if outcomes else None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exe", default=str(HERE / "bin" / "test" / "freepass-wifi-test.exe"))
    parser.add_argument("--out", default=str(HERE / "out" / "fuzz-http"))
    args = parser.parse_args()
    args.exe = str(Path(args.exe).resolve())
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    bad = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(run_case, args.exe, n, p, e, out) for n, (p, e) in CASES.items()]
        for f in futures:
            name, problems, result = f.result()
            print(("FAIL  " if problems else "ok    ") + f"{name}: {result}")
            for p in problems:
                print("      " + p)
            bad += bool(problems)
    check = subprocess.run([sys.executable, str(REPO / "tools" / "bench" / "validate_log.py"), str(out / "*.jsonl")], capture_output=True, text=True)
    print(f"\n{len(CASES) - bad}/{len(CASES)} cases passed; validate_log exit code {check.returncode}")
    if check.returncode:
        print(check.stdout[-1500:])
    return 1 if bad or check.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
