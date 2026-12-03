#!/usr/bin/env python3
"""Compares the page readers of a C++ build with the Python `re` versions of the Swift patterns
on every testdata file and on random mutations of them.

    python diff-parse.py [--exe PATH] [--mutations N] [--seed S] [--big]

The readers of the test exe (`parse <file>...`) are checked against Python `re` on BYTES patterns,
which fold case and classify \\w and \\s in ASCII only, the same as the C++ readers (Swift's
NSRegularExpression is Unicode: see the README). Works for the shipped hand-written readers and
for the std::regex experiment build (`build.ps1 -Regex`). Python 3 standard library only.
"""

import argparse
import json
import random
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
BRANCH = rb"""["'](http://first\.wifi\.olleh\.com/webauth/redirection\w*\.php[^"']*)["']"""
TOKENS = [b'"', b"'", b">", b"<", b"<form", b"</form>", b"<input", b"data:", b"{", b"}", b",", b"url:", b'name="', b'value="',
          b'action="', b"document.cookie", b"=", b";", b":", b" ", b"\n", b"\t", b"\r", b"\x0b", b"\x0c", b"result_cd", b"<FORM", b"<Input ",
          b"http://first.wifi.olleh.com/webauth/redirection", b".php", b"device", b"\\", b"\xc3\xa9", b"\xed\x95\x9c", b"\xff", b"\x00"]


def assign(fields, key, value):
    for item in fields:
        if item[0] == key:
            item[1] = value
            return
    fields.append([key, value])


def latin(b):
    return None if b is None else b.decode("latin-1")


def reference(data):
    link = re.search(BRANCH, data)
    cookies = [[latin(a), latin(b)] for a, b in re.findall(rb'document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)"', data)]
    form = None
    m = re.search(rb"<form\b([^>]*)>(.*?)</form>", data, re.S | re.I)
    if m:
        action = re.search(rb'action="([^"]*)"', m.group(1), re.I)
        if action:
            fields = []
            for name, value in re.findall(rb'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', m.group(2), re.I):
                assign(fields, latin(name), latin(value))
            form = [latin(action.group(1)), fields]
    block = re.search(rb"data:\s*\{(.*?)\}\s*,\s*url:", data, re.S)
    code = re.search(rb'"result_cd"\s*:\s*"(\w+)"', data)
    return {
        "branch": latin(link.group(1)) if link else None,
        "cookies": cookies,
        "form": form,
        "block": latin(block.group(1)) if block else None,
        "pairs": [[latin(a), latin(b)] for a, b in re.findall(rb"'(\w+)'\s*:\s*([^,\n]+)", block.group(1))] if block else None,
        "code": latin(code.group(1)) if code else None,
    }


def mutate(data, rng):
    for _ in range(rng.randint(1, 4)):
        if not data:
            break
        at = rng.randrange(len(data))
        kind = rng.random()
        if kind < 0.3:
            data = data[:at] + data[at + rng.randint(1, 12):]
        elif kind < 0.8:
            data = data[:at] + rng.choice(TOKENS) + data[at:]
        elif kind < 0.9:
            data = data[:at] + bytes([rng.randrange(256)]) + data[at + 1:]
        else:
            data = data[:at]
    return data


def run_parse(exe, files):
    shown = []
    for start in range(0, len(files), 100):
        chunk = files[start:start + 100]
        done = subprocess.run([str(exe), "parse"] + [str(f.name) for f in chunk], cwd=chunk[0].parent, capture_output=True, timeout=300)
        if done.returncode != 0:
            raise SystemExit(f"parse failed (exit {done.returncode}): {done.stderr.decode(errors='replace')[:400]}")
        lines = done.stdout.decode("ascii").splitlines()
        if len(lines) != len(chunk):
            raise SystemExit(f"expected {len(chunk)} result lines, got {len(lines)}")
        shown += [json.loads(line) for line in lines]
    return shown


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exe", default=str(HERE / "bin" / "test" / "freepass-wifi-test.exe"))
    parser.add_argument("--mutations", type=int, default=150, help="mutants per testdata file")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--big", action="store_true", help="also feed 2 MB hostile inputs (timing, no crash)")
    args = parser.parse_args()
    args.exe = str(Path(args.exe).resolve())
    rng = random.Random(args.seed)
    sources = sorted(p for p in (REPO / "testdata").glob("*/*.synthetic.*"))
    work = HERE / "out" / "diff"
    work.mkdir(parents=True, exist_ok=True)
    for old in work.glob("*.bin"):
        old.unlink()
    originals = [p.read_bytes() for p in sources]
    inputs = list(originals)
    for data in originals:
        inputs += [mutate(data, rng) for _ in range(args.mutations)]
    files = []
    for i, data in enumerate(inputs):
        f = work / f"{i:05d}.bin"
        f.write_bytes(data)
        files.append(f)
    got = run_parse(args.exe, files)
    differences = 0
    for data, f, have in zip(inputs, files, got):
        want = reference(data)
        if have != want:
            differences += 1
            if differences <= 5:
                bad = [k for k in want if want[k] != have.get(k)]
                print(f"DIFF {f.name}: fields {bad}")
                for k in bad[:2]:
                    print(f"   python: {str(want[k])[:300]}")
                    print(f"   c++   : {str(have.get(k))[:300]}")
    print(f"{len(inputs)} inputs ({len(sources)} testdata files + mutants, seed {args.seed}): {differences} differences")
    if args.big:
        import time
        hostile = {
            "form-many-inputs": b"<form action=\"/starbucks/x\">" + b'<input name="a" value="b">' * 80000 + b"</form>",
            "inputs-without-gt": b"<form action=\"x\">" + b'<input name="n" value="v"' * 80000 + b"</form>",
            "name-quotes": b"<form action=\"x\"><input " + b'name="' * 300000 + b"</form>",
            "data-braces": b"data:{" * 300000,
            "braces-no-url": b"data:{" + b"} , " * 300000,
            "quotes-pairs": b"'a':" + b"'b' : " * 300000,
            "cookies": b'document.cookie = "a=b";' * 90000,
            "branch-quotes": b"'" * 1000000,
            "whitespace": b"'a'" + b" " * 1500000,
        }
        files = []
        for name, data in hostile.items():
            f = work / f"big-{name}.bin"
            f.write_bytes(data)
            files.append(f)
        for f in files:
            t0 = time.perf_counter()
            done = subprocess.run([str(args.exe), "parse", f.name], cwd=f.parent, capture_output=True, timeout=300)
            took = time.perf_counter() - t0
            print(f"  big {f.name[4:-4]:<18} {f.stat().st_size:>9} B: exit {done.returncode}, {took * 1000:7.1f} ms")
    return 1 if differences else 0


if __name__ == "__main__":
    sys.exit(main())
