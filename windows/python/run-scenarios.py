#!/usr/bin/env python3
"""Replays every scenario of testdata/ against the Python port's TEST build and checks the result.

  python run-scenarios.py [--form onedir|onefile|src] [--skip-slow] [portal ...]

--form picks what is run: bin\\onedir-test\\freepass-wifi-test.exe (default), bin\\onefile-test\\..., or the
source tree (python -I freepass_wifi_test.py). Per scenario: a fresh tools/mock-portal/server.py on a free
loopback port, `scenario <portal>` with FREEPASS_TEST_MAP pointing the three hosts at it, then
  - log: outcome (ok, result, step, code), fallback event, retries, a resources event after the outcome
  - mock index.jsonl: request order (method host path), forbidden hosts never contacted
  - mock .req files: the request bytes equal the bytes of the reference model of tools/mock-portal/selftest.py
At the end tools/bench/validate_log.py (schema and marker leaks) and report.py run over all logs.
Never starts the agent, never touches autostart or Wi-Fi. Standard library only.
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


def command_for(form):
    if form == "src":
        return [sys.executable, "-I", str(HERE / "freepass_wifi_test.py")]
    return [str(HERE / "bin" / f"{form}-test" / "freepass-wifi-test.exe")]


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listening(port, server):
    for _ in range(200):
        if server.poll() is not None:
            return False
        with socket.socket() as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.05)
    return False


def read_lines(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_one(command, portal, name, spec, mock_root, log_path):
    expect = spec["expect"]
    problems = []
    server = None
    port = free_port()
    if spec.get("listen", True):
        server = subprocess.Popen([sys.executable, "-I", str(MOCK / "server.py"), "--portal", portal, "--scenario", name,
                                   "--port", str(port), "--out", str(mock_root), "--hang-seconds", "30"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not listening(port, server):
            return ["mock server did not start: " + server.stderr.read().decode(errors="replace")], 0.0
    if log_path.exists():
        log_path.unlink()
    env = dict(os.environ, FREEPASS_TEST_MAP=",".join(f"{h}=127.0.0.1:{port}" for h in HOSTS))
    began = time.monotonic()
    try:
        done = subprocess.run(command + ["scenario", portal, "--log", str(log_path)], env=env, capture_output=True, timeout=180)
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)
    took = time.monotonic() - began
    if done.returncode != 0:
        problems.append(f"exit code {done.returncode}: {done.stderr.decode(errors='replace')[:300]}")
    events = read_lines(log_path)
    outcomes = [e for e in events if e["event"] == "outcome"]
    if len(outcomes) != 1:
        return problems + [f"expected one outcome event, got {len(outcomes)}"], took
    got = outcomes[0]
    seen = {"ok": got["ok"], "result": got["result"], "step": got.get("step"), "code": got["code"],
            "fallback": any(e["event"] == "fallback" for e in events)}
    for key, value in seen.items():
        if value != expect.get(key):
            problems.append(f"{key}: expected {expect.get(key)!r}, got {value!r}")
    if expect.get("retries") and got["attempts"] < 2:
        problems.append(f"expected retries, attempts={got['attempts']}")
    if not any(e["event"] == "resources" and e.get("join") for e in events):
        problems.append("no resources event after the outcome")
    if server:
        mock_out = mock_root / portal / name
        index = read_lines(mock_out / "index.jsonl")
        order = [f"{r['method']} {r['host']} {r['path']}" for r in index]
        if "requests" in expect and order != expect["requests"]:
            problems.append(f"request order differs:\n      expected {expect['requests']}\n      got      {order}")
        for host in expect.get("forbidden_hosts", []):
            if any(r["host"] == host for r in index):
                problems.append(f"forbidden host {host} was contacted")
        _, model = selftest.check_scenario(str(TESTDATA), portal, name, spec, mock_out.parent / (name + "-model"))
        stored = [(mock_out / r["file"]).read_bytes() for r in index]
        compared = min(len(stored), len(model.sent), 5 if spec.get("slow") else len(stored))
        for i in range(compared):
            if stored[i] != model.sent[i]:
                problems.append(f"request {i + 1} differs from the reference model")
                break
        if "requests" in expect and len(stored) != len(model.sent):
            problems.append(f"{len(stored)} requests stored, the model sent {len(model.sent)}")
    return problems, took


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("portal", nargs="*")
    parser.add_argument("--form", choices=("onedir", "onefile", "src"), default="onedir")
    parser.add_argument("--skip-slow", action="store_true")
    args = parser.parse_args()
    command = command_for(args.form)
    if not Path(command[-1]).exists():
        print(f"missing {command[-1]}; run build.ps1 first")
        return 2
    out = HERE / "out" / f"scenarios-{args.form}"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.jsonl"):
        old.unlink()
    total = failed = 0
    for portal in args.portal or mock.portals(TESTDATA):
        for name, spec in mock.read_json(TESTDATA / portal / "scenarios.json")["scenarios"].items():
            if args.skip_slow and spec.get("slow"):
                print(f"SKIP  {portal}/{name} (slow)")
                continue
            total += 1
            problems, took = run_one(command, portal, name, spec, out / "mock", out / f"{portal}.{name}.jsonl")
            if problems:
                failed += 1
                print(f"FAIL  {portal}/{name} ({took:.1f}s)")
                for problem in problems:
                    print("      " + problem)
            else:
                print(f"ok    {portal}/{name} ({took:.1f}s)")
    print(f"\n{total - failed}/{total} scenarios passed")
    logs = str(out / "*.jsonl")
    print("\n== validate_log.py ==")
    check = subprocess.run([sys.executable, "-I", str(BENCH / "validate_log.py"), logs], capture_output=True, text=True)
    print((check.stdout + check.stderr).strip()[-1500:] or "(no output)")
    print(f"validate_log exit code: {check.returncode}")
    report = subprocess.run([sys.executable, "-I", str(BENCH / "report.py"), logs, "--out", str(out / "report.md")],
                            capture_output=True, text=True)
    print(f"report.py exit code: {report.returncode} -> {out / 'report.md'}")
    if report.returncode:
        print((report.stdout + report.stderr).strip()[-800:])
    return 1 if failed or check.returncode or report.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
