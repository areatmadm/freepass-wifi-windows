#!/usr/bin/env python3
"""Runs every scenario of testdata/ against the C++ test build and checks the result.

Per scenario: start tools/mock-portal/server.py on a free loopback port, run
`freepass-wifi-test.exe scenario <portal> --log <file>` with FREEPASS_TEST_MAP pointing the three
hosts at it, then compare the log (outcome, fallback) and the mock's index.jsonl (request order,
forbidden hosts) with the scenario's `expect`. The request bytes the mock stored are also compared
with what the reference model of tools/mock-portal/selftest.py sends. At the end validate_log.py
and report.py run over all logs.

    python run-scenarios.py [--skip-slow] [--exe PATH] [--out DIR] [--repeat N] [portal ...]

--exe takes another build of the test hooks (for example bin\\asan\\freepass-wifi-asan.exe).
Never starts the agent and never touches autostart or Wi-Fi. Python 3 standard library only.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
MOCK = REPO / "tools" / "mock-portal"
BENCH = REPO / "tools" / "bench"
TESTDATA = REPO / "testdata"
HOSTS = ("captive.apple.com", "first.wifi.olleh.com", "offportal.test")

sys.path.insert(0, str(MOCK))
import selftest  # noqa: E402
import server as mock  # noqa: E402


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_listening(port, proc):
    for _ in range(100):
        if proc.poll() is not None:
            return False
        with socket.socket() as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.05)
    return False


def read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_one(exe, portal, name, spec, mock_root, log_path, check_bytes=True):
    expect = spec["expect"]
    mock_out = mock_root / portal / name
    server = None
    port = free_port()
    if spec.get("listen", True):
        server = subprocess.Popen(
            [sys.executable, str(MOCK / "server.py"), "--portal", portal, "--scenario", name, "--port", str(port),
             "--out", str(mock_root), "--hang-seconds", "30"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not wait_listening(port, server):
            return ["mock server did not start: " + server.stderr.read().decode(errors="replace")], 0
    env = dict(os.environ)
    env["FREEPASS_TEST_MAP"] = ",".join(f"{h}=127.0.0.1:{port}" for h in HOSTS)
    if log_path.exists():
        log_path.unlink()
    started = time.monotonic()
    try:
        done = subprocess.run([str(exe), "scenario", portal, "--log", str(log_path)], env=env, capture_output=True, timeout=120)
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)
    took = time.monotonic() - started
    problems = []
    if done.returncode != 0:
        problems.append(f"exit code {done.returncode}: {(done.stdout + done.stderr).decode(errors='replace')[:2000]}")
    events = read_jsonl(log_path)
    outcomes = [e for e in events if e["event"] == "outcome"]
    if len(outcomes) != 1:
        return problems + [f"expected one outcome event, got {len(outcomes)}"], took
    got = outcomes[0]
    fallback = any(e["event"] == "fallback" for e in events)
    have = {"ok": got["ok"], "result": got["result"], "step": got.get("step"), "code": got["code"], "fallback": fallback}
    for key, value in have.items():
        if value != expect.get(key):
            problems.append(f"{key}: expected {expect.get(key)!r}, got {value!r}")
    if expect.get("retries") and got["attempts"] < 2:
        problems.append(f"expected retries, attempts={got['attempts']}")
    if not any(e["event"] == "resources" and e.get("join") for e in events):
        problems.append("no resources event after the outcome")
    if server:
        index = read_jsonl(mock_out / "index.jsonl")
        sequence = [f"{r['method']} {r['host']} {r['path']}" for r in index]
        if "requests" in expect and sequence != expect["requests"]:
            problems.append(f"request sequence differs:\n      expected {expect['requests']}\n      got      {sequence}")
        for host in expect.get("forbidden_hosts", []):
            if any(r["host"] == host for r in index):
                problems.append(f"forbidden host {host} was contacted")
        if check_bytes:
            # The same flow through the reference model: the stored bytes must be identical.
            model_out = mock_out.parent / (mock_out.name + "-model")
            _, client = selftest.check_scenario(str(TESTDATA), portal, name, spec, model_out)
            mine = [(mock_out / r["file"]).read_bytes() for r in index]
            compared = min(len(mine), len(client.sent), 5 if spec.get("slow") else 99)
            for i in range(compared):
                if mine[i] != client.sent[i]:
                    problems.append(f"request {i + 1} bytes differ from the reference model")
                    break
            if "requests" in expect and len(mine) != len(client.sent):
                problems.append(f"request count {len(mine)} vs model {len(client.sent)}")
    return problems, took


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("portal", nargs="*")
    parser.add_argument("--skip-slow", action="store_true")
    parser.add_argument("--exe", default=str(HERE / "bin" / "test" / "freepass-wifi-test.exe"))
    parser.add_argument("--out", default=str(HERE / "out" / "scenarios"))
    parser.add_argument("--repeat", type=int, default=1, help="run the 'normal' scenarios N times more, logs to <out>/../repeat (timing)")
    args = parser.parse_args()
    exe, out = Path(args.exe), Path(args.out)
    if not exe.exists():
        print(f"missing {exe}; run build.ps1 first")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.jsonl"):
        old.unlink()
    failures = total = 0
    for portal in args.portal or mock.portals(TESTDATA):
        manifest = mock.read_json(TESTDATA / portal / "scenarios.json")
        for name, spec in manifest["scenarios"].items():
            if args.skip_slow and spec.get("slow"):
                print(f"SKIP  {portal}/{name} (slow)")
                continue
            total += 1
            problems, took = run_one(exe, portal, name, spec, out / "mock", out / f"{portal}.{name}.jsonl")
            if problems:
                failures += 1
                print(f"FAIL  {portal}/{name} ({took:.1f}s)")
                for p in problems:
                    print("      " + p)
            else:
                print(f"ok    {portal}/{name} ({took:.1f}s)")
    print(f"\n{total - failures}/{total} scenarios passed")
    if args.repeat > 1:
        repeat = out.parent / "repeat"
        repeat.mkdir(parents=True, exist_ok=True)
        for old in repeat.glob("*.jsonl"):
            old.unlink()
        for portal in args.portal or mock.portals(TESTDATA):
            spec = mock.read_json(TESTDATA / portal / "scenarios.json")["scenarios"]["normal"]
            for i in range(args.repeat):
                problems, _ = run_one(exe, portal, "normal", spec, repeat / "mock", repeat / f"{portal}.normal.{i:03d}.jsonl", check_bytes=False)
                if problems:
                    print(f"repeat FAIL {portal} #{i}: {problems}")
                    failures += 1
        print(f"repeated 'normal' {args.repeat}x per portal -> {repeat}")
    logs = str(out / "*.jsonl")
    print("\n== validate_log.py ==")
    check = subprocess.run([sys.executable, str(BENCH / "validate_log.py"), logs], capture_output=True, text=True)
    print((check.stdout + check.stderr).strip()[-1500:] or "(no output)")
    print(f"validate_log exit code: {check.returncode}")
    report = subprocess.run([sys.executable, str(BENCH / "report.py"), logs, "--out", str(out / "report.md")], capture_output=True, text=True)
    print(f"report.py exit code: {report.returncode} -> {out / 'report.md'}")
    if report.returncode:
        print((report.stdout + report.stderr).strip()[-800:])
    return 1 if failures or check.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
