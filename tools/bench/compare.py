#!/usr/bin/env python3
"""Fair, interleaved comparison of the Windows builds (Rust, C++, C# netfx, C# net11 Native AOT).

Every phase runs the builds ROUND-ROBIN (A,B,C,D,E,A,B,...; the start of the cycle rotates by one
each round so no build always follows the same neighbour). One build is never measured in a block.

Builds (each is a release exe for `status` and a test exe for the loopback scenario):
  netfx-cur  C# .NET Framework, Log.cs as before (open-write-close on every line)
  aot-cur    C# net11 Native AOT, Log.cs as before
  netfx-keep C# .NET Framework, log file kept open
  aot-keep   C# net11 Native AOT, log file kept open
  rust       Rust (log file kept open)
  cpp        C++ MSVC, static CRT (log file kept open)
  py-onefile Python 3.14 + PyInstaller --onefile (log file kept open). The exe unpacks itself to %TEMP% on each
             start and runs as two processes (bootloader + Python): the external peak working set / CPU times
             measured here are the bootloader's; the Python process' own numbers are the `resources` event.
  py-onedir  Python + PyInstaller --onedir: exe plus an _internal/ folder (_internal-test/ for the test exe) next to it.
The exes are snapshots in out/bench/bin/<build>/{release,test}.exe (see --prepare).

Phases
  status    release exe `status`, wall time and kernel process lifetime; `cmd /c exit` as a floor.
  scenario  test exe `scenario <portal>` against a fresh tools/mock-portal/server.py per run,
            portals kt-starbucks and kt-starbucks-secure, scenario `normal`. Per run: auth_ms, open_ms,
            total_ms, request total_ms sum up to /starbucks/auth_issue.php, program time
            (auth_ms - that sum, the same formula as tools/bench/report.py), detection latency,
            resources event (rss, cpu_ms, handles), external peak working set / CPU times, and
            time from spawn to the first request reaching the server.
  cold      `status` of a freshly copied (never executed) exe: first-run approximation. The file
            cache is NOT flushed (needs admin / reboot); see the output for the caveat.
  idle      Rust, C++ and Python `idle <s>` (the C# test build has no idle entry point).

Never runs on/off/run, never touches HKCU Run or Wi-Fi. Python 3 standard library only.

    python compare.py --prepare            snapshot the current exes of windows/ into out/bench/bin
    python compare.py                      full run (status 30, scenario 100 per portal)
    python compare.py --status-n 5 --scenario-n 5 --cold-n 3 --idle-n 2   smoke test
    python compare.py --report out/bench/<stamp>                           re-render summary from raw.json
"""

import argparse
import ctypes
import datetime
import json
import os
import platform
import random
import shutil
import socket
import statistics
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
MOCK = REPO / "tools" / "mock-portal"
BENCH_ROOT = REPO / "out" / "bench"
BIN = BENCH_ROOT / "bin"
PORTALS = ["kt-starbucks", "kt-starbucks-secure"]
SCENARIO = "normal"
AUTH_PATH = "/starbucks/auth_issue.php"
HOSTS = ("captive.apple.com", "first.wifi.olleh.com", "offportal.test")

BUILDS = ["netfx-cur", "aot-cur", "netfx-keep", "aot-keep", "rust", "cpp", "py-onefile", "py-onedir"]
LABEL = {
    "netfx-cur": "C# netfx, log open/close per line (as before)",
    "aot-cur": "C# AOT, log open/close per line (as before)",
    "netfx-keep": "C# netfx, log kept open",
    "aot-keep": "C# AOT, log kept open",
    "rust": "Rust, log kept open",
    "cpp": "C++ (MSVC, static CRT), log kept open",
    "py-onefile": "Python (PyInstaller --onefile), log kept open",
    "py-onedir": "Python (PyInstaller --onedir), log kept open",
}
SOURCES = {  # where --prepare copies the current build outputs from
    "netfx": (REPO / "windows/csharp/bin/freepass-wifi.exe", REPO / "windows/csharp/bin/test/freepass-wifi-test.exe"),
    "aot": (REPO / "windows/csharp/bin/net11-aot/freepass-wifi.exe", REPO / "windows/csharp/bin/net11-aot-test/freepass-wifi-test.exe"),
    "rust": (REPO / "windows/rust/bin/freepass-wifi.exe", REPO / "windows/rust/bin/test/freepass-wifi-test.exe"),
    "cpp": (REPO / "windows/cpp/bin/freepass-wifi.exe", REPO / "windows/cpp/bin/test/freepass-wifi-test.exe"),
    "py-onefile": (REPO / "windows/python/bin/onefile/freepass-wifi.exe", REPO / "windows/python/bin/onefile-test/freepass-wifi-test.exe"),
    "py-onedir": (REPO / "windows/python/bin/onedir/freepass-wifi.exe", REPO / "windows/python/bin/onedir-test/freepass-wifi-test.exe"),
}
# onedir builds keep their supporting files in a folder next to the exe (name given to PyInstaller at build time).
CONTENTS = {"release": "_internal", "test": "_internal-test"}


# ---------------------------------------------------------------- Windows process numbers (ctypes)

class MemCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def _filetime(ft):
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 10000.0  # ms


def process_numbers(proc):
    """Peak working set, CPU times and lifetime of a (finished) child, from its still-open handle."""
    try:
        handle = wintypes.HANDLE(int(proc._handle))
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        counters = MemCounters()
        counters.cb = ctypes.sizeof(counters)
        ok_mem = k32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        ok_t = k32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user))
        out = {}
        if ok_mem:
            out["peak_ws_kb"] = counters.PeakWorkingSetSize // 1024
            out["peak_pagefile_kb"] = counters.PeakPagefileUsage // 1024
        if ok_t:
            out["life_ms"] = _filetime(exited) - _filetime(created)
            out["cpu_kernel_ms"] = _filetime(kernel)
            out["cpu_user_ms"] = _filetime(user)
        return out
    except Exception:
        return {}


# ---------------------------------------------------------------- stats

def pct(sorted_values, p):
    if not sorted_values:
        return None
    k = (len(sorted_values) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def dist(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return {"n": len(values), "min": values[0], "p10": pct(values, 10), "median": pct(values, 50),
            "p90": pct(values, 90), "max": values[-1], "mean": statistics.fmean(values)}


def boot_diff(a, b, resamples=2000, seed=12345):
    """95% bootstrap interval of median(a) - median(b)."""
    if len(a) < 5 or len(b) < 5:
        return None
    rng = random.Random(seed)
    diffs = []
    for _ in range(resamples):
        ra = sorted(rng.choices(a, k=len(a)))
        rb = sorted(rng.choices(b, k=len(b)))
        diffs.append(pct(ra, 50) - pct(rb, 50))
    diffs.sort()
    return pct(diffs, 2.5), pct(diffs, 97.5)


def verdict(a, b):
    ci = boot_diff(a, b)
    if ci is None:
        return "?", None
    lo, hi = ci
    if hi < 0:
        return "<", ci
    if lo > 0:
        return ">", ci
    return "~", ci


# ---------------------------------------------------------------- environment

def ps(command, timeout=60):
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=timeout)
        return (done.stdout + done.stderr).strip()
    except Exception as exc:  # pragma: no cover
        return f"(failed: {exc})"


def environment(label):
    return {
        "label": label,
        "time_local": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "cpu": ps("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"),
        "logical_cpus": os.cpu_count(),
        "os": ps("$v=Get-CimInstance Win32_OperatingSystem; \"$($v.Caption) $($v.Version) build $($v.BuildNumber)\""),
        "ram_gb": ps("[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1)"),
        "power_scheme": ps("powercfg /getactivescheme"),
        "defender_realtime": ps("try { (Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled } catch { 'unknown (' + $_.Exception.Message.Split([char]10)[0] + ')' }"),
        "cpu_load_5s": ps("try { (Get-Counter '\\Processor(_Total)\\% Processor Time' -SampleInterval 1 -MaxSamples 5 -ErrorAction Stop).CounterSamples | ForEach-Object { [math]::Round($_.CookedValue,1) }"
                          " } catch { 'unavailable' }"),
        "top_cpu_processes": ps("Get-Process | Sort-Object CPU -Descending | Select-Object -First 10 Name,Id,@{n='CPUs';e={[math]::Round($_.CPU,1)}},@{n='WS_MB';e={[math]::Round($_.WorkingSet64/1MB,1)}} | Format-Table -AutoSize | Out-String"),
        "python": platform.python_version(),
    }


# ---------------------------------------------------------------- helpers

def build_exe(build, kind):
    return BIN / build / f"{kind}.exe"


def order(builds, round_index):
    k = round_index % len(builds)
    return builds[k:] + builds[:k]


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_listening(port, proc):
    for _ in range(500):
        if proc.poll() is not None:
            return False
        with socket.socket() as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.01)
    return False


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def log_metrics(events):
    """The per-join numbers of one scenario log. Same formula as tools/bench/report.py."""
    out = {}
    outcome = next((e for e in events if e["event"] == "outcome"), None)
    joined = next((e for e in events if e["event"] == "joined"), None)
    started = next((e for e in events if e["event"] == "started"), None)
    requests = sorted((e for e in events if e["event"] == "request"), key=lambda e: e.get("seq", 0))
    if not outcome:
        return {"valid": False, "why": "no outcome"}
    out["result"] = outcome.get("result")
    out["valid"] = outcome.get("result") == "authorized" and outcome.get("attempts") == 1
    for key in ("auth_ms", "open_ms", "total_ms", "attempts"):
        out[key] = outcome.get(key)
    consent = [r for r in requests if r.get("url", "").split("?")[0].endswith(AUTH_PATH)]
    if consent and outcome.get("auth_ms") is not None:
        upto = consent[0]["seq"]
        spent = sum(r["total_ms"] for r in requests if r["seq"] <= upto)
        out["req_sum_ms"] = spent
        out["program_ms"] = outcome["auth_ms"] - spent
    if joined and joined.get("notify_mono_ms") is not None:
        out["detect_ms"] = joined["mono_ms"] - joined["notify_mono_ms"]
    if started:
        out["started_mono_ms"] = started["mono_ms"]
    if joined:
        out["joined_mono_ms"] = joined["mono_ms"]
    if requests:
        first = requests[0]
        out["first_req_start_mono_ms"] = first["mono_ms"] - first["total_ms"]  # event is written when the request ends
    res = [e for e in events if e["event"] == "resources" and e.get("join")]
    if res:
        out["rss_kb"] = res[-1].get("rss_kb")
        out["cpu_ms"] = res[-1].get("cpu_ms")
        out["handles"] = res[-1].get("handles")
    return out


# ---------------------------------------------------------------- phases

def phase_status(builds, n, warm, rows, say):
    total = n + warm
    floor = ["cmd", "/c", "exit"]
    for r in range(total):
        for b in order(builds + ["cmd-floor"], r):
            cmd = floor if b == "cmd-floor" else [str(build_exe(b, "release")), "status"]
            t0 = time.perf_counter()
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.wait()
            wall = (time.perf_counter() - t0) * 1000
            row = {"phase": "status", "build": b, "round": r, "warmup": r < warm, "exit": proc.returncode, "wall_ms": wall}
            row.update({k: v for k, v in process_numbers(proc).items() if k in ("life_ms", "peak_ws_kb", "cpu_kernel_ms", "cpu_user_ms")})
            rows.append(row)
        if r % 10 == 9:
            say(f"status {r + 1}/{total}")


def run_scenario(build, portal, work, log_path, mock_out):
    port = free_port()
    server = subprocess.Popen(
        [sys.executable, "-I", str(MOCK / "server.py"), "--portal", portal, "--scenario", SCENARIO, "--port", str(port),
         "--out", str(mock_out), "--hang-seconds", "30"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_listening(port, server):
            return {"valid": False, "why": "mock did not start"}
        env = dict(os.environ)
        env["FREEPASS_TEST_MAP"] = ",".join(f"{h}=127.0.0.1:{port}" for h in HOSTS)
        if log_path.exists():
            log_path.unlink()
        spawn = now_utc()
        t0 = time.perf_counter()
        proc = subprocess.Popen([str(build_exe(build, "test")), "scenario", portal, "--log", str(log_path)],
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc.wait()
        wall = (time.perf_counter() - t0) * 1000
        numbers = process_numbers(proc)
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
    row = {"exit": proc.returncode, "wall_ms": wall}
    row.update(numbers)
    index = read_jsonl(mock_out / portal / SCENARIO / "index.jsonl")
    if index:
        arrived = datetime.datetime.fromisoformat(index[0]["ts"])
        row["spawn_to_first_request_ms"] = (arrived - spawn).total_seconds() * 1000
    row.update(log_metrics(read_jsonl(log_path)))
    if proc.returncode != 0:
        row["valid"] = False
        row["why"] = f"exit {proc.returncode}"
    return row


def phase_scenario(builds, n, warm, rows, outdir, say):
    logs = outdir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    mock_out = outdir / "mock"
    total = n + warm
    for r in range(total):
        for portal in PORTALS:
            for b in order(builds, r):
                log_path = logs / f"{b}.{portal}.{r:03d}.jsonl"
                row = run_scenario(b, portal, outdir, log_path, mock_out)
                row.update({"phase": "scenario", "build": b, "portal": portal, "round": r, "warmup": r < warm})
                rows.append(row)
        if r % 10 == 9:
            say(f"scenario {r + 1}/{total}")


def phase_cold(builds, n, rows, outdir, say):
    """First run of a never-executed copy of the exe (new path each time). Approximation only."""
    cold = outdir / "cold"
    cold.mkdir(parents=True, exist_ok=True)
    for r in range(n):
        for b in order(builds, r):
            target = cold / f"{b}-{r:02d}-{os.getpid()}.exe"
            folder = None
            contents = build_exe(b, "release").parent / CONTENTS["release"]
            if contents.is_dir():  # onedir build: the exe needs its folder, so copy both to a new directory
                folder = cold / f"{b}-{r:02d}-{os.getpid()}"
                folder.mkdir()
                target = folder / "release.exe"
                shutil.copytree(contents, folder / CONTENTS["release"])
            shutil.copyfile(build_exe(b, "release"), target)
            t0 = time.perf_counter()
            proc = subprocess.Popen([str(target), "status"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.wait()
            first = (time.perf_counter() - t0) * 1000
            t0 = time.perf_counter()
            proc = subprocess.Popen([str(target), "status"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.wait()
            second = (time.perf_counter() - t0) * 1000
            rows.append({"phase": "cold", "build": b, "round": r, "warmup": False, "wall_ms": first, "second_wall_ms": second, "exit": proc.returncode})
            try:
                if folder is not None:
                    shutil.rmtree(folder)
                else:
                    target.unlink()
            except OSError:
                pass
        if r % 5 == 4:
            say(f"cold {r + 1}/{n}")


IDLE_BUILDS = ("rust", "cpp", "py-onefile", "py-onedir")


def phase_idle(n, seconds, rows, outdir, say):
    logs = outdir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    builds = [b for b in IDLE_BUILDS if build_exe(b, "test").exists()]
    for r in range(n):
        for b in order(builds, r):
            log_path = logs / f"{b}.idle.{r:03d}.jsonl"
            if log_path.exists():
                log_path.unlink()
            proc = subprocess.Popen([str(build_exe(b, "test")), "idle", str(seconds), "--log", str(log_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.wait()
            res = [e for e in read_jsonl(log_path) if e["event"] == "resources"]
            row = {"phase": "idle", "build": b, "round": r, "warmup": False, "exit": proc.returncode}
            if res:
                row.update({"rss_kb": res[-1]["rss_kb"], "cpu_ms": res[-1]["cpu_ms"], "handles": res[-1]["handles"]})
            rows.append(row)
        say(f"idle {r + 1}/{n}")


# ---------------------------------------------------------------- reporting

def f1(v):
    return "-" if v is None else f"{v:,.1f}"


def f0(v):
    return "-" if v is None else f"{v:,.0f}"


def dist_cells(d, fmt=f1):
    if not d:
        return ["-"] * 5
    return [fmt(d["p10"]), fmt(d["median"]), fmt(d["p90"]), fmt(d["max"]), str(d["n"])]


def select(rows, **kw):
    return [r for r in rows if not r.get("warmup") and all(r.get(k) == v for k, v in kw.items())]


def values(rows, key, valid_only=False):
    return [r[key] for r in rows if r.get(key) is not None and (not valid_only or r.get("valid", True))]


def md_table(headers, body):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in body]
    return "\n".join(lines)


PAIRS = [("netfx-keep", "aot-keep"), ("netfx-keep", "rust"), ("aot-keep", "rust"), ("rust", "cpp"), ("aot-keep", "cpp"), ("netfx-keep", "cpp"),
         ("netfx-cur", "netfx-keep"), ("aot-cur", "aot-keep"), ("netfx-cur", "rust"), ("aot-cur", "rust"), ("netfx-cur", "aot-cur"),
         ("py-onefile", "py-onedir"), ("rust", "py-onedir"), ("aot-keep", "py-onedir"), ("netfx-keep", "py-onedir")]


def summarize(data):
    rows = data["rows"]
    out = {"dist": {}, "pairs": {}}
    metrics = {
        "status": ["wall_ms", "life_ms", "cpu_kernel_ms", "cpu_user_ms"],
        "scenario": ["auth_ms", "open_ms", "total_ms", "req_sum_ms", "program_ms", "detect_ms", "rss_kb", "cpu_ms", "handles",
                     "peak_ws_kb", "cpu_user_ms", "cpu_kernel_ms", "wall_ms", "life_ms", "spawn_to_first_request_ms",
                     "started_mono_ms", "joined_mono_ms", "first_req_start_mono_ms"],
        "cold": ["wall_ms", "second_wall_ms"],
        "idle": ["rss_kb", "cpu_ms", "handles"],
    }
    builds = sorted({r["build"] for r in rows}, key=lambda b: (BUILDS + ["cmd-floor"]).index(b) if b in BUILDS + ["cmd-floor"] else 99)
    for phase, keys in metrics.items():
        for portal in (PORTALS if phase == "scenario" else [None]):
            for b in builds:
                sel = select(rows, phase=phase, build=b) if portal is None else select(rows, phase=phase, build=b, portal=portal)
                if phase == "scenario":
                    sel = [r for r in sel if r.get("valid")]
                for k in keys:
                    d = dist(values(sel, k))
                    if d:
                        out["dist"][f"{phase}|{portal}|{b}|{k}"] = d
            for k in keys:
                for a, b in PAIRS:
                    sa = select(rows, phase=phase, build=a) if portal is None else select(rows, phase=phase, build=a, portal=portal)
                    sb = select(rows, phase=phase, build=b) if portal is None else select(rows, phase=phase, build=b, portal=portal)
                    if phase == "scenario":
                        sa = [r for r in sa if r.get("valid")]
                        sb = [r for r in sb if r.get("valid")]
                    va, vb = values(sa, k), values(sb, k)
                    if len(va) >= 5 and len(vb) >= 5:
                        v, ci = verdict(va, vb)
                        out["pairs"][f"{phase}|{portal}|{k}|{a}|{b}"] = {"verdict": v, "ci95": ci}
    return out


def render(data, summary):
    d = summary["dist"]
    pairs = summary["pairs"]
    env = data["env"]
    cfg = data["config"]
    L = []
    L.append(f"# compare.py result {env['time_local']}")
    L.append("")
    L.append(f"- CPU {env['cpu']} ({env['logical_cpus']} logical), RAM {env['ram_gb']} GB, {env['os']}")
    L.append(f"- power: {env['power_scheme']}; Defender real-time: {env['defender_realtime']}")
    L.append(f"- CPU load before (5 x 1 s samples, %): {env['cpu_load_5s']}")
    L.append(f"- repeats: status {cfg['status_n']} (+{cfg['status_warm']} warm-up), scenario {cfg['scenario_n']} per portal (+{cfg['scenario_warm']} warm-up), cold {cfg['cold_n']}, idle {cfg['idle_n']}")
    L.append("- builds run round-robin; the start of each cycle rotates by one build per round. Warm-up rounds are in raw.json/csv but not in the statistics.")
    L.append("")
    L.append("Top CPU processes before the run:")
    L.append("```\n" + env["top_cpu_processes"] + "\n```")
    L.append("")

    def dtable(title, phase, portal, key, builds, fmt=f1):
        body = []
        for b in builds:
            body.append([b] + dist_cells(d.get(f"{phase}|{portal}|{b}|{key}"), fmt))
        L.append(f"### {title}")
        L.append(md_table(["build", "p10", "median", "p90", "max", "n"], body))
        L.append("")

    all_builds = BUILDS
    dtable("status wall time, ms (Popen to exit, Python clock)", "status", None, "wall_ms", ["cmd-floor"] + all_builds)
    dtable("status process lifetime, ms (kernel create to exit)", "status", None, "life_ms", ["cmd-floor"] + all_builds)
    for portal in PORTALS:
        for key, title, fmt in [("auth_ms", "auth_ms", f1), ("req_sum_ms", "sum of request total_ms up to auth_issue.php", f1),
                                ("program_ms", "program time (auth_ms - request sum)", f1), ("total_ms", "outcome total_ms", f1),
                                ("detect_ms", "detection latency (joined - notify)", f1), ("spawn_to_first_request_ms", "spawn to first request at server", f1),
                                ("first_req_start_mono_ms", "Main start to first request start (log mono_ms)", f1),
                                ("rss_kb", "resources rss_kb after the join", f0), ("handles", "resources handles after the join", f0),
                                ("cpu_ms", "resources cpu_ms after the join", f1), ("peak_ws_kb", "external peak working set kb", f0),
                                ("wall_ms", "scenario process wall ms", f1)]:
            dtable(f"{portal} {SCENARIO}: {title}", "scenario", portal, key, all_builds, fmt)
    dtable("cold approximation: first run of a fresh copy, ms", "cold", None, "wall_ms", all_builds)
    dtable("cold approximation: second run of that copy, ms", "cold", None, "second_wall_ms", all_builds)
    dtable("idle rss_kb", "idle", None, "rss_kb", list(IDLE_BUILDS), f0)
    dtable("idle handles", "idle", None, "handles", list(IDLE_BUILDS), f0)
    dtable("idle cpu_ms", "idle", None, "cpu_ms", list(IDLE_BUILDS), f1)

    L.append("### pairwise medians (95% bootstrap interval of median(A) - median(B); `<` A lower, `>` A higher, `~` not distinguishable)")
    body = []
    for phase, portal, key in [("status", None, "wall_ms"), ("status", None, "life_ms"), ("scenario", PORTALS[0], "auth_ms"), ("scenario", PORTALS[0], "program_ms"),
                               ("scenario", PORTALS[0], "rss_kb"), ("scenario", PORTALS[0], "spawn_to_first_request_ms"),
                               ("scenario", PORTALS[1], "auth_ms"), ("scenario", PORTALS[1], "program_ms"), ("cold", None, "wall_ms")]:
        for a, b in PAIRS:
            p = pairs.get(f"{phase}|{portal}|{key}|{a}|{b}")
            if p:
                ci = p["ci95"]
                body.append([f"{phase}{'/' + portal if portal else ''}", key, a, b, p["verdict"], f"[{ci[0]:+.1f}, {ci[1]:+.1f}]"])
    L.append(md_table(["phase", "metric", "A", "B", "verdict", "95% CI of median(A)-median(B)"], body))
    L.append("")
    bad = [r for r in data["rows"] if r["phase"] == "scenario" and not r.get("valid")]
    L.append(f"Invalid scenario runs (not authorized / exit != 0): {len(bad)}")
    return "\n".join(L)


def write_csv(rows, path):
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(",".join(keys) + "\n")
        for r in rows:
            f.write(",".join("" if r.get(k) is None else str(r.get(k)) for k in keys) + "\n")


# ---------------------------------------------------------------- main

def prepare():
    """Snapshot the CURRENT exes under windows/. Name them with --variant (netfx-cur, netfx-keep, ...)."""
    raise SystemExit("use --snapshot <variant> instead")


def snapshot(variant):
    family = variant.split("-")[0]
    if variant in ("rust", "cpp", "py-onefile", "py-onedir"):
        family = variant
    release, test = SOURCES[family]
    target = BIN / variant
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(release, target / "release.exe")
    shutil.copyfile(test, target / "test.exe")
    for kind, source in (("release", release), ("test", test)):  # onedir: the folder next to each exe
        contents = source.parent / CONTENTS[kind]
        if contents.is_dir():
            shutil.copytree(contents, target / CONTENTS[kind], dirs_exist_ok=True)
    print(f"{variant}: {release.stat().st_size} / {test.stat().st_size} bytes")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", metavar="VARIANT", help="copy the current exes of one build family into out/bench/bin/<VARIANT>")
    ap.add_argument("--status-n", type=int, default=30)
    ap.add_argument("--status-warm", type=int, default=3)
    ap.add_argument("--scenario-n", type=int, default=100)
    ap.add_argument("--scenario-warm", type=int, default=5)
    ap.add_argument("--cold-n", type=int, default=15)
    ap.add_argument("--idle-n", type=int, default=20)
    ap.add_argument("--idle-seconds", type=int, default=3)
    ap.add_argument("--builds", default=",".join(BUILDS))
    ap.add_argument("--skip", default="", help="comma list of phases to skip: status,scenario,cold,idle")
    ap.add_argument("--label", default="")
    ap.add_argument("--report", metavar="DIR", help="re-render summary.md/json from DIR/raw.json")
    args = ap.parse_args()

    if args.snapshot:
        snapshot(args.snapshot)
        return 0
    if args.report:
        outdir = Path(args.report)
        data = json.loads((outdir / "raw.json").read_text(encoding="utf-8"))
        summary = summarize(data)
        (outdir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        (outdir / "summary.md").write_text(render(data, summary), encoding="utf-8")
        print(outdir / "summary.md")
        return 0

    builds = args.builds.split(",")
    for b in builds:
        for kind in ("release", "test"):
            if not build_exe(b, kind).exists():
                print(f"missing {build_exe(b, kind)}; run --snapshot {b} first")
                return 2
    skip = set(filter(None, args.skip.split(",")))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    outdir = BENCH_ROOT / stamp
    outdir.mkdir(parents=True)
    start = time.time()

    def say(msg):
        print(f"[{time.time() - start:6.0f}s] {msg}", flush=True)

    say("recording environment")
    env = environment(args.label)
    exes = {f"{b}/{k}": {"bytes": build_exe(b, k).stat().st_size} for b in builds for k in ("release", "test")}
    rows = []
    config = {"status_n": args.status_n, "status_warm": args.status_warm, "scenario_n": args.scenario_n, "scenario_warm": args.scenario_warm,
              "cold_n": args.cold_n, "idle_n": args.idle_n, "idle_seconds": args.idle_seconds, "builds": builds, "portals": PORTALS, "scenario": SCENARIO}
    if "status" not in skip:
        phase_status(builds, args.status_n, args.status_warm, rows, say)
    if "scenario" not in skip:
        phase_scenario(builds, args.scenario_n, args.scenario_warm, rows, outdir, say)
    if "cold" not in skip:
        phase_cold(builds, args.cold_n, rows, outdir, say)
    if "idle" not in skip and any(b in builds for b in IDLE_BUILDS):
        phase_idle(args.idle_n, args.idle_seconds, rows, outdir, say)
    env["top_cpu_processes_after"] = ps("Get-Process | Sort-Object CPU -Descending | Select-Object -First 10 Name,Id,@{n='CPUs';e={[math]::Round($_.CPU,1)}} | Format-Table -AutoSize | Out-String")
    env["cpu_load_after_5s"] = ps("try { (Get-Counter '\\Processor(_Total)\\% Processor Time' -SampleInterval 1 -MaxSamples 5 -ErrorAction Stop).CounterSamples | ForEach-Object { [math]::Round($_.CookedValue,1) } } catch { 'unavailable' }")
    env["finished_local"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    data = {"env": env, "config": config, "exes": exes, "rows": rows}
    (outdir / "raw.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    write_csv(rows, outdir / "raw.csv")
    summary = summarize(data)
    (outdir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    (outdir / "summary.md").write_text(render(data, summary), encoding="utf-8")
    say(f"done: {outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
