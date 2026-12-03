#!/usr/bin/env python3
"""Runs every scenario of testdata/ against the Rust test build and checks the result.

Per scenario: start tools/mock-portal/server.py on a free loopback port, run
bin\\test\\freepass-wifi-test.exe scenario <portal> with FREEPASS_TEST_MAP pointing the three
hosts at it, then compare the log (outcome, fallback) and the mock's index.jsonl (request
order, forbidden hosts) with the scenario's `expect`. The request bytes the mock stored are
also compared with the bytes of the reference model in tools/mock-portal/selftest.py.
At the end it runs tools/bench/validate_log.py and report.py over all logs.

    python run-scenarios.py [--skip-slow] [--repeat N] [portal ...]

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
EXE = HERE / "bin" / "test" / "freepass-wifi-test.exe"
OUT = HERE / "out" / "scenarios"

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
        time.sleep(0.1)
    return False


def read_log(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_one(portal, name, spec, mock_root, log_path, check_bytes=True):
    expect = spec["expect"]
    mock_out = mock_root / portal / name
    port = free_port()
    server = None
    if spec.get("listen", True):
        server = subprocess.Popen(
            [sys.executable, str(MOCK / "server.py"), "--portal", portal, "--scenario", name, "--port", str(port),
             "--out", str(mock_root), "--hang-seconds", "30"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not wait_listening(port, server):
            return ["mock server did not start: " + server.stderr.read().decode(errors="replace")], 0
    env = dict(os.environ)
    target = f"127.0.0.1:{port}"
    env["FREEPASS_TEST_MAP"] = ",".join(f"{h}={target}" for h in ("captive.apple.com", "first.wifi.olleh.com", "offportal.test"))
    started = time.monotonic()
    try:
        done = subprocess.run([str(EXE), "scenario", portal, "--log", str(log_path)], env=env,
                              capture_output=True, timeout=120)
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)
    took = time.monotonic() - started
    problems = []
    if done.returncode != 0:
        problems.append(f"exit code {done.returncode}: {done.stderr.decode(errors='replace')}")
    events = read_log(log_path)
    outcomes = [e for e in events if e["event"] == "outcome"]
    if len(outcomes) != 1:
        return problems + [f"expected one outcome event, got {len(outcomes)}"], took
    got = outcomes[0]
    fallback = any(e["event"] == "fallback" for e in events)
    checks = {"ok": got["ok"], "result": got["result"], "step": got.get("step"), "code": got["code"], "fallback": fallback}
    for key, have in checks.items():
        want = expect.get(key)
        if have != want:
            problems.append(f"{key}: expected {want!r}, got {have!r}")
    if expect.get("retries") and got["attempts"] < 2:
        problems.append(f"expected retries, attempts={got['attempts']}")
    if not any(e["event"] == "resources" and e.get("join") for e in events):
        problems.append("no resources event after the outcome")
    if server:
        index_path = mock_out / "index.jsonl"
        index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines()] if index_path.exists() else []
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
    parser.add_argument("--repeat", type=int, default=1, help="run the 'normal' scenarios N times more, logs to out/repeat/ (timing)")
    args = parser.parse_args()
    if not EXE.exists():
        print(f"missing {EXE}; run build.ps1 first")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.jsonl"):
        old.unlink()
    failures = total = 0
    for portal in args.portal or mock.portals(TESTDATA):
        manifest = mock.read_json(TESTDATA / portal / "scenarios.json")
        for name, spec in manifest["scenarios"].items():
            if args.skip_slow and spec.get("slow"):
                print(f"SKIP  {portal}/{name} (slow)")
                continue
            total += 1
            log_path = OUT / f"{portal}.{name}.jsonl"
            problems, took = run_one(portal, name, spec, OUT / "mock", log_path)
            if problems:
                failures += 1
                print(f"FAIL  {portal}/{name} ({took:.1f}s)")
                for p in problems:
                    print("      " + p)
            else:
                print(f"ok    {portal}/{name} ({took:.1f}s)")
    print(f"\n{total - failures}/{total} scenarios passed")
    if args.repeat > 1:
        repeat = OUT.parent / "repeat"
        repeat.mkdir(parents=True, exist_ok=True)
        for old in repeat.glob("*.jsonl"):
            old.unlink()
        for portal in args.portal or mock.portals(TESTDATA):
            spec = mock.read_json(TESTDATA / portal / "scenarios.json")["scenarios"]["normal"]
            for i in range(args.repeat):
                problems, _ = run_one(portal, "normal", spec, repeat / "mock", repeat / f"{portal}.normal.{i:03d}.jsonl", check_bytes=False)
                if problems:
                    print(f"repeat FAIL {portal} #{i}: {problems}")
                    failures += 1
        print(f"repeated 'normal' {args.repeat}x per portal -> {repeat}")
    logs = str(OUT / "*.jsonl")
    print("\n== validate_log.py ==")
    check = subprocess.run([sys.executable, str(BENCH / "validate_log.py"), logs], capture_output=True, text=True)
    print((check.stdout + check.stderr).strip()[-1500:] or "(no output)")
    print(f"validate_log exit code: {check.returncode}")
    report = subprocess.run([sys.executable, str(BENCH / "report.py"), logs, "--out", str(OUT / "report.md")],
                            capture_output=True, text=True)
    print(f"report.py exit code: {report.returncode} -> {OUT / 'report.md'}")
    if report.returncode:
        print((report.stdout + report.stderr).strip()[-800:])
    return 1 if failures or check.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
