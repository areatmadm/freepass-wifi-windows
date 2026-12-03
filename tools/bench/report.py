#!/usr/bin/env python3
"""Turn freepass-wifi JSON Lines logs into the metric tables of docs/porting-plan.md section 4.

    python report.py LOG [LOG ...]            Markdown to stdout
    python report.py --out report.md LOG...   Markdown to a file

Several files may be given (globs are expanded here, so PowerShell works too).
Rows are grouped by impl and portal; the portal of a join comes from its
`joined` event. Lines that are not JSON objects are counted and skipped; run
validate_log.py to find out why.

Times are in ms. "median" is the median, "max" the maximum, n the sample count.
Python 3 standard library only.
"""

import argparse
import glob
import json
import statistics
import sys
from collections import Counter, defaultdict

AUTH_REQUEST_PATH = "/starbucks/auth_issue.php"


def expand(patterns):
    files = []
    for pattern in patterns:
        matched = sorted(glob.glob(pattern))
        files += matched if matched else [pattern]
    return files


def load(files):
    records, skipped = [], 0
    for name in files:
        with open(name, "r", encoding="utf-8-sig") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    skipped += 1
                    continue
                if isinstance(record, dict) and "event" in record:
                    records.append(record)
                else:
                    skipped += 1
    return records, skipped


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def fmt(value):
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def stats(values):
    """(n, median, max) of the numeric values."""
    values = [v for v in values if number(v)]
    if not values:
        return 0, None, None
    return len(values), statistics.median(values), max(values)


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(fmt(cell) for cell in row) + " |")
    return "\n".join(lines)


def percent(part, whole):
    return f"{100.0 * part / whole:.1f}% ({part}/{whole})" if whole else "-"


def path_of(url):
    rest = url.split("://", 1)[-1]
    rest = rest.split("?", 1)[0].split("#", 1)[0]
    return "/" + rest.split("/", 1)[1] if "/" in rest else "/"


def build(records, online_state):
    """Collect everything the tables need."""
    portal_of = {}
    joined = {}
    for r in records:
        if r["event"] == "joined" and "join" in r:
            key = (r.get("run"), r["join"])
            portal_of[key] = r.get("portal", "(unknown)")
            joined[key] = r

    def group(r):
        key = (r.get("run"), r.get("join"))
        return (r.get("impl", "?"), portal_of.get(key, "(unknown)"))

    outcomes = [r for r in records if r["event"] == "outcome"]
    fallbacks = Counter(group(r) for r in records if r["event"] == "fallback")
    joins = Counter(group(r) for r in records if r["event"] == "joined")

    by_group = defaultdict(list)
    for r in outcomes:
        by_group[group(r)].append(r)

    requests = defaultdict(list)  # (run, join) -> request events
    for r in records:
        if r["event"] == "request" and "join" in r:
            requests[(r.get("run"), r["join"])].append(r)

    program = defaultdict(list)
    program_skipped = Counter()
    detect = defaultdict(list)
    os_delay = defaultdict(list)
    by_run = defaultdict(list)
    for r in records:
        by_run[r.get("run")].append(r)
    for r in outcomes:
        key = (r.get("run"), r.get("join"))
        g = group(r)
        auth = r.get("auth_ms")
        if number(auth):
            asked = sorted(requests.get(key, []), key=lambda x: x.get("seq", 0))
            consent = [x for x in asked if path_of(x.get("url", "")) == AUTH_REQUEST_PATH]
            if r.get("attempts") == 1 and consent:
                upto = consent[0].get("seq", 0)
                spent = sum(x["total_ms"] for x in asked if x.get("seq", 0) <= upto and number(x.get("total_ms")))
                program[g].append(auth - spent)
            else:
                program_skipped[g] += 1
        # OS recognition delay: first ncsi "online" after this outcome and before the next join of the run.
        if r.get("ok") and number(r.get("mono_ms")):
            later = [
                x for x in by_run[r.get("run")]
                if number(x.get("mono_ms")) and x["mono_ms"] >= r["mono_ms"]
            ]
            for x in later:
                if x["event"] == "joined":
                    break
                if x["event"] == "ncsi" and x.get("state") == online_state:
                    os_delay[g].append(x["mono_ms"] - r["mono_ms"])
                    break
    for key, j in joined.items():
        if number(j.get("notify_mono_ms")) and number(j.get("mono_ms")):
            detect[(j.get("impl", "?"), j.get("portal", "(unknown)"))].append(j["mono_ms"] - j["notify_mono_ms"])
    return dict(
        outcomes=by_group, fallbacks=fallbacks, joins=joins, requests=requests, program=program,
        program_skipped=program_skipped, detect=detect, os_delay=os_delay, group=group,
    )


def render(records, skipped, files, online_state):
    data = build(records, online_state)
    groups = sorted(set(data["outcomes"]) | set(data["joins"]))
    out = ["# freepass-wifi log summary", ""]
    out.append(f"Input: {len(files)} file(s), {len(records)} events, {skipped} line(s) skipped (not JSON objects).")
    out.append("")

    if not groups:
        out.append("No `joined` or `outcome` events found.")
    else:
        out += ["## Success and fallback", ""]
        rows = []
        for g in groups:
            oc = data["outcomes"].get(g, [])
            ok = sum(1 for r in oc if r.get("ok") is True)
            retried = sum(1 for r in oc if isinstance(r.get("attempts"), int) and r["attempts"] > 1)
            rows.append([g[0], g[1], data["joins"].get(g, 0), len(oc), percent(ok, len(oc)),
                         percent(data["fallbacks"].get(g, 0), data["joins"].get(g, 0)), percent(retried, len(oc))])
        out.append(table(["impl", "portal", "joins", "outcomes", "success rate", "browser fallback / joins", "attempts > 1"], rows))
        out.append("")

        out += ["## Result and step distribution", ""]
        rows = []
        for g in groups:
            counts = Counter()
            for r in data["outcomes"].get(g, []):
                label = r.get("result", "?") + (f" / {r['step']}" if r.get("step") else "")
                counts[label] += 1
            total = sum(counts.values())
            for label, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
                rows.append([g[0], g[1], label, count, percent(count, total)])
        out.append(table(["impl", "portal", "result / step", "count", "share"], rows))
        out.append("")

        out += ["## Attempts", ""]
        rows = []
        for g in groups:
            counts = Counter(r.get("attempts") for r in data["outcomes"].get(g, []))
            for attempts, count in sorted(counts.items(), key=lambda kv: str(kv[0])):
                rows.append([g[0], g[1], attempts, count])
        out.append(table(["impl", "portal", "attempts", "outcomes"], rows))
        out.append("")

        out += ["## Timing per join (ms)", ""]
        rows = []
        for g in groups:
            oc = data["outcomes"].get(g, [])
            for label, values in (
                ("auth_ms", [r.get("auth_ms") for r in oc]),
                ("open_ms", [r.get("open_ms") for r in oc]),
                ("total_ms", [r.get("total_ms") for r in oc]),
                ("program time (auth_ms minus request total_ms)", data["program"].get(g, [])),
                ("detection latency (joined - notify)", data["detect"].get(g, [])),
                ("OS recognition delay (outcome -> ncsi online)", data["os_delay"].get(g, [])),
            ):
                n, med, top = stats(values)
                rows.append([g[0], g[1], label, n, med, top])
        out.append(table(["impl", "portal", "metric", "n", "median", "max"], rows))
        out.append("")
        skipped_program = sum(data["program_skipped"].values())
        out.append(
            "Program time = `auth_ms` minus the `total_ms` of every request up to and including "
            f"`{AUTH_REQUEST_PATH}`. Joins with attempts > 1 or without that request are left out "
            f"({skipped_program} such join(s) with an `auth_ms`). Detection latency needs the optional "
            "`notify_mono_ms` on `joined`. OS recognition delay counts `ncsi` events with "
            f"state `{online_state}`."
        )
        out.append("")

    out += ["## Per-request timing (ms, median / max)", ""]
    per = defaultdict(lambda: defaultdict(list))
    for reqs in data["requests"].values():
        for r in reqs:
            g = data["group"](r)
            label = f"{r.get('method', '?')} {path_of(r.get('url', ''))}"
            for field in ("dns_ms", "connect_ms", "ttfb_ms", "total_ms"):
                per[(g, label)][field].append(r.get(field))
    rows = []
    for (g, label), fields in sorted(per.items()):
        row = [g[0], g[1], label, stats(fields["total_ms"])[0]]
        for field in ("dns_ms", "connect_ms", "ttfb_ms", "total_ms"):
            _, med, top = stats(fields[field])
            row.append(f"{fmt(med)} / {fmt(top)}")
        rows.append(row)
    out.append(table(["impl", "portal", "request", "n", "dns", "connect", "ttfb", "total"], rows))
    failed = Counter(
        (r.get("impl", "?"), r.get("stage", "?")) for r in records if r["event"] == "request_failed"
    )
    out.append("")
    if failed:
        out.append("Failed requests: " + ", ".join(f"{i}/{s}: {c}" for (i, s), c in sorted(failed.items())) + ".")
        out.append("")

    out += ["## Resident cost", ""]
    rows = []
    res = defaultdict(lambda: {"start": [], "after": []})
    for r in records:
        if r["event"] == "resources":
            res[r.get("impl", "?")]["after" if "join" in r else "start"].append(r)
    for impl in sorted(res):
        for label, items in (("60 s after start (no join)", res[impl]["start"]), ("after outcome (join)", res[impl]["after"])):
            row = [impl, label, len(items)]
            for field in ("rss_kb", "cpu_ms", "handles"):
                _, med, top = stats([x.get(field) for x in items])
                row.append(f"{fmt(med)} / {fmt(top)}")
            rows.append(row)
    out.append(table(["impl", "sample", "n", "rss_kb median / max", "cpu_ms median / max", "handles median / max"], rows))
    out.append("")

    out += [
        "## Not measurable from the log",
        "",
        "- Portal window shown (none / ordinary page / portal): written by hand next to the `join` id during the field test.",
        "- Executable size and cold start: measured outside the log (porting plan section 6, measurement table).",
        "",
    ]
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logs", nargs="+", help="JSON Lines files (globs allowed)")
    parser.add_argument("--out", help="write the Markdown here instead of stdout")
    parser.add_argument("--ncsi-online-state", default="internet", help="ncsi `state` that means connected (default: internet)")
    args = parser.parse_args(argv)
    files = expand(args.logs)
    try:
        records, skipped = load(files)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    text = render(records, skipped, files, args.ncsi_online_state)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
