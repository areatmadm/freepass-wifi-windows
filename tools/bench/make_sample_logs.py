#!/usr/bin/env python3
"""Write fake JSON Lines logs for testing tools/bench. Deterministic (seeded).

    python make_sample_logs.py [OUTDIR]        (default: ./samples next to this file)

Files:
  synthetic-rust.jsonl, synthetic-csharp.jsonl   valid logs of two imaginary ports
  synthetic-invalid.jsonl                        lines that break the schema, one rule each
  synthetic-leak.jsonl                           schema-valid lines that contain marker values
  synthetic-expected.json                        numbers the generator put in, for checking report.py

The values are invented. They say nothing about any real port or portal.
"""

import json
import random
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = datetime(2026, 12, 2, 9, 0, 0, tzinfo=timezone.utc)
PROBE = "http://captive.apple.com/hotspot-detect.html"
M = "<masked>"
ENTRY = {
    "kt-starbucks": f"http://first.wifi.olleh.com/webauth/index.html?ip={M}&mac={M}&url=http%3A%2F%2Fcaptive.apple.com%2Fhotspot-detect.html&ssid=KT_starbucks&ap_mac={M}&apmodel=SYNTH-AP-1",
    "kt-starbucks-secure": f"http://first.wifi.olleh.com/webauth/secure.html?ID={M}",
}
BRANCH = {
    "kt-starbucks": f"http://first.wifi.olleh.com/webauth/redirection.php?ip={M}&mac={M}&ssid=KT_starbucks&ap_mac={M}",
    "kt-starbucks-secure": f"http://first.wifi.olleh.com/webauth/redirection_secure.php?ID={M}",
}
SSID = {"kt-starbucks": "KT_starbucks", "kt-starbucks-secure": "KT_starbucks_Secure"}
IMPLS = {  # name: (program overhead range in ms, rss_kb base, cpu_ms per join)
    "rust": ((1.0, 3.0), 3200, 8),
    "csharp": ((4.0, 9.0), 14500, 22),
}


def ts(ms):
    return (BASE + timedelta(milliseconds=ms)).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


class Writer:
    def __init__(self, impl, run):
        self.impl, self.run, self.lines = impl, run, []

    def emit(self, mono, event, join=None, **fields):
        record = {"v": 1, "ts": ts(mono), "mono_ms": round(mono, 1), "impl": self.impl, "ver": "0.0.0-synthetic", "run": self.run}
        if join:
            record["join"] = join
        record["event"] = event
        record.update(fields)
        self.lines.append(json.dumps(record, ensure_ascii=False))


def request_fields(rng, seq, method, url, status, size):
    dns, connect = rng.uniform(1, 6), rng.uniform(2, 15)
    ttfb = rng.uniform(10, 90)
    total = ttfb + rng.uniform(0.5, 5)
    return dict(seq=seq, method=method, url=url, status=status, bytes=size,
                dns_ms=round(dns, 1), connect_ms=round(connect, 1), ttfb_ms=round(ttfb, 1), total_ms=round(total, 1)), total


def make_log(impl, seed, joins):
    rng = random.Random(seed)
    (lo, hi), rss, cpu_per = IMPLS[impl]
    out = Writer(impl, f"run{seed:04d}abcd")
    out.emit(0, "started", os_build="26100.0")
    out.emit(60000, "resources", rss_kb=rss + rng.randint(-200, 200), cpu_ms=40 + seed % 7, handles=120)
    clock = 61000.0
    overheads, program_times, totals, detect = [], [], [], []
    cpu = 60
    for index in range(joins):
        portal = "kt-starbucks-secure" if index % 4 == 3 else "kt-starbucks"
        join = f"j{seed:02d}x{index:03d}abcd"
        notify = clock
        delay = rng.uniform(1, 4) if impl == "rust" else rng.uniform(3, 12)
        clock += delay
        detect.append(delay)
        joined_at = clock
        out.emit(clock, "joined", join, ssid=SSID[portal], portal=portal, notify_mono_ms=round(notify, 1))
        draw = rng.random()
        kind = "ok" if draw < 0.70 else "reject" if draw < 0.80 else "unrec" if draw < 0.90 else "net"
        attempts, seq, req_total = 1, 0, 0.0

        def req(method, url, status, size):
            nonlocal clock, seq, req_total
            seq += 1
            fields, total = request_fields(rng, seq, method, url, status, size)
            clock += total + rng.uniform(lo, hi) / 4  # a little program time between requests
            req_total += total
            out.emit(clock, "request", join, **fields)

        started_probe = clock
        step = code = None
        auth_ms = open_ms = None
        if kind == "net":
            attempts = 2
            seq += 1
            clock += 40
            out.emit(clock, "request_failed", join, seq=seq, method="GET", url=PROBE, stage="connect", reason="timed out")
            clock += 1000
            req("GET", PROBE, 302, 0)
            req("GET", ENTRY[portal], 200, 640)
            clock += 5000
            seq += 1
            out.emit(clock, "request_failed", join, seq=seq, method="GET", url=BRANCH[portal], stage="receive", reason="IncompleteRead")
            result, ok = "network unreachable", False
        elif kind == "unrec":
            req("GET", PROBE, 302, 0)
            req("GET", ENTRY[portal], 200, 640)
            step = rng.choice(["branch", "consent_page", "consent_fields"])
            if step != "branch":
                req("GET", BRANCH[portal], 200, 1500)
            result, ok = "unrecognized portal", False
        else:
            req("GET", PROBE, 302, 0)
            req("GET", ENTRY[portal], 200, 640)
            req("GET", BRANCH[portal], 200, 1500)
            req("POST", "http://first.wifi.olleh.com/starbucks/index_kr.html", 200, 3100)
            req("POST", "http://first.wifi.olleh.com/starbucks/auth_issue.php", 200, 40)
            overhead = rng.uniform(lo, hi)
            clock += overhead
            auth_ms = clock - started_probe
            program = auth_ms - req_total - 0  # includes the small gaps between requests
            overheads.append(overhead)
            program_times.append(program)
            if kind == "reject":
                result, ok, code = "consent rejected", False, rng.choice(["2001", "3001"])
            else:
                code, result, ok = "0000", "authorized", True
                open_ms = rng.uniform(300, 2500)
                clock += open_ms
                seq += 1
                out.emit(clock, "request", join, seq=seq, method="GET", url=PROBE, status=200, bytes=68,
                         dns_ms=2.0, connect_ms=5.0, ttfb_ms=30.0, total_ms=33.0)
        total_ms = clock - joined_at
        totals.append(total_ms)
        outcome = dict(ok=ok, result=result, code=code, attempts=attempts,
                       auth_ms=None if auth_ms is None else round(auth_ms, 1),
                       open_ms=None if open_ms is None else round(open_ms, 1),
                       total_ms=round(total_ms, 1))
        if step:
            outcome["step"] = step
        out.emit(clock, "outcome", join, **outcome)
        if not ok:
            out.emit(clock + 5, "fallback", join, reason="portal not completed")
        cpu += cpu_per + rng.randint(0, 5)
        out.emit(clock + 10, "resources", join, rss_kb=rss + rng.randint(-300, 600), cpu_ms=cpu, handles=118 + index % 5)
        if ok:
            out.emit(clock + rng.uniform(500, 4000), "ncsi", state="internet")
        clock += 20000
    out.emit(clock, "stopped", reason="synthetic end")
    return out.lines, dict(
        joins=joins, median_program_ms=statistics.median(program_times), median_total_ms=statistics.median(totals),
        median_detect_ms=statistics.median(detect), n_program=len(program_times),
    )


def invalid_lines():
    good = {"v": 1, "ts": "2026-12-02T09:00:00.000Z", "mono_ms": 10, "impl": "rust", "ver": "0", "run": "run0001abcd"}
    j = dict(good, join="jjjj0001abcd")
    outcome = dict(j, event="outcome", ok=False, result="unrecognized portal", step="branch", code=None, attempts=1, auth_ms=None, open_ms=None, total_ms=50)
    req = dict(j, event="request", seq=1, method="GET", url=PROBE, status=200, bytes=1, dns_ms=1, connect_ms=1, ttfb_ms=1, total_ms=3)

    def mutate(base, **changes):
        copy = dict(base)
        for key, value in changes.items():
            if value is KeyError:
                copy.pop(key, None)
            else:
                copy[key] = value
        return json.dumps(copy)

    return [
        ("valid control line", json.dumps(outcome)),
        ("unrecognized portal without step", mutate(outcome, step=KeyError)),
        ("step on a result that is not unrecognized portal", mutate(outcome, result="authorized", ok=True)),
        ("ok disagrees with result", mutate(outcome, result="consent rejected", step=KeyError, code="2001", ok=True)),
        ("unknown result", mutate(outcome, result="great success", step=KeyError)),
        ("unknown step", mutate(outcome, step="elsewhere")),
        ("consent rejected without code", mutate(outcome, result="consent rejected", step=KeyError, code=None)),
        ("unmasked mac in url", mutate(req, url="http://first.wifi.olleh.com/webauth/index.html?ip=<masked>&mac=02:70:6c:65:61:6b")),
        ("https url", mutate(req, url="https://first.wifi.olleh.com/x")),
        ("extra field", mutate(req, body="<html>")),
        ("missing field", mutate(req, ttfb_ms=KeyError)),
        ("bad timestamp", mutate(req, ts="2026-12-02 09:00:00")),
        ("negative duration", mutate(req, total_ms=-1)),
        ("wrong version", mutate(req, v=2)),
        ("join on started", mutate(dict(good, event="started", os_build="1"), join="jjjj0001abcd")),
        ("request without join", mutate(req, join=KeyError)),
        ("unknown event", mutate(req, event="surprise")),
        ("method not allowed", mutate(req, method="PUT")),
        ("not json", "{this is not json"),
    ]


def leak_lines():
    base = {"v": 1, "ts": "2026-12-02T09:00:00.000Z", "mono_ms": 10, "impl": "rust", "ver": "0", "run": "run0001abcd", "join": "jjjj0001abcd"}
    cases = [
        ("clean control line", dict(base, event="fallback", reason="portal not completed")),
        ("device MAC in reason", dict(base, event="fallback", reason="bad reply for 02:70:6c:65:61:6b")),
        ("device MAC, upper case, dashes", dict(base, event="fallback", reason="bad reply for 02-70-6C-65-61-6B")),
        ("AP MAC without separators", dict(base, event="fallback", reason="ap 024150 4d4143".replace(" ", ""))),
        ("device MAC percent-encoded", dict(base, event="fallback", reason="q=02%3A70%3A6c%3A65%3A61%3A6b")),
        ("device IP in reason", dict(base, event="fallback", reason="from 192.0.2.123 refused")),
        ("secure ID in reason", dict(base, event="fallback", reason="id SYNTHID-9f3a7c21b84e5d60")),
        ("cookie value in reason", dict(base, event="fallback", reason="cookie synthsess0123456789abcdef")),
        ("near miss, must not match (IP)", dict(base, event="fallback", reason="from 192.0.2.1234 refused")),
    ]
    return [(label, json.dumps(rec)) for label, rec in cases]


def main(argv=None):
    outdir = Path((argv or sys.argv[1:] or [Path(__file__).resolve().parent / "samples"])[0])
    outdir.mkdir(parents=True, exist_ok=True)
    expected = {}
    for impl, seed, joins in (("rust", 1, 40), ("csharp", 2, 40)):
        lines, numbers = make_log(impl, seed, joins)
        (outdir / f"synthetic-{impl}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        expected[impl] = numbers
    for name, items in (("invalid", invalid_lines()), ("leak", leak_lines())):
        (outdir / f"synthetic-{name}.jsonl").write_text("\n".join(l for _, l in items) + "\n", encoding="utf-8", newline="\n")
        expected[name] = [label for label, _ in items]
    (outdir / "synthetic-expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    print(f"wrote samples to {outdir}")


if __name__ == "__main__":
    main()
