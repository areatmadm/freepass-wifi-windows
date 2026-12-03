#!/usr/bin/env python3
"""Compares the hand-written readers of the Rust port with the Python `re` versions of the
Swift patterns (the ones tools/mock-portal/selftest.py uses), on every testdata file and on
random mutations of them.

    python diff-parse.py [--mutations N] [--seed S]

Uses bin\\test\\freepass-wifi-test.exe (`parse <file>...`). Python 3 standard library only.
"""

import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "tools" / "mock-portal"))
import selftest  # noqa: E402

EXE = HERE / "bin" / "test" / "freepass-wifi-test.exe"
TOKENS = ['"', "'", ">", "<", "<form", "</form>", "<input", "data:", "{", "}", ",", "url:", "name=\"", "value=\"",
          "action=\"", "document.cookie", "=", ";", ":", " ", "\n", "\t", "result_cd", "http://first.wifi.olleh.com/webauth/redirection",
          ".php", "device", "\\", "é", "한"]


def reference(text):
    link = re.search(selftest.BRANCH_LINK, text)
    cookies = [list(m) for m in re.findall(r'document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)"', text)]
    form = selftest.hidden_form(text)
    block = re.search(r"data:\s*\{(.*?)\}\s*,\s*url:", text, re.S)
    code = re.search(r'"result_cd"\s*:\s*"(\w+)"', text)
    return {
        "branch": link.group(1) if link else None,
        "cookies": cookies,
        "form": [form[0], form[1]] if form else None,
        "block": block.group(1) if block else None,
        "pairs": [list(m) for m in re.findall(r"'(\w+)'\s*:\s*([^,\n]+)", block.group(1))] if block else None,
        "code": code.group(1) if code else None,
    }


def mutate(text, rng):
    for _ in range(rng.randint(1, 4)):
        if not text:
            break
        at = rng.randrange(len(text))
        kind = rng.random()
        if kind < 0.35:
            text = text[:at] + text[at + rng.randint(1, 12):]
        elif kind < 0.8:
            text = text[:at] + rng.choice(TOKENS) + text[at:]
        else:
            text = text[:at]
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mutations", type=int, default=150)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    sources = sorted(p for p in (REPO / "testdata").rglob("*.synthetic.*"))
    cases = []
    for path in sources:
        text = path.read_bytes().decode("utf-8", errors="replace")
        cases.append((f"{path.parent.name}/{path.name}", text))
        cases += [(f"{path.name} mutation {i}", mutate(text, rng)) for i in range(args.mutations)]
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for i, (_, text) in enumerate(cases):
            file = Path(tmp) / f"{i}.txt"
            file.write_bytes(text.encode("utf-8"))
            files.append(str(file))
        lines = []
        for start in range(0, len(files), 200):
            done = subprocess.run([str(EXE), "parse"] + files[start:start + 200], capture_output=True)
            if done.returncode:
                print("parse failed:", done.stderr.decode(errors="replace"))
                return 2
            lines += done.stdout.decode("utf-8").splitlines()
    bad = 0
    for (name, text), line in zip(cases, lines):
        have, want = json.loads(line), reference(text)
        if have != want:
            bad += 1
            if bad <= 5:
                print(f"DIFF {name}")
                for key in want:
                    if have[key] != want[key]:
                        print(f"   {key}: rust {have[key]!r}\n   {' ' * len(key)}  re   {want[key]!r}")
    print(f"{len(cases)} cases ({len(sources)} files, {args.mutations} mutations each), {bad} differences")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
