#!/usr/bin/env python3
"""Looks for test-only strings in a PyInstaller build (an exe, or the folder of a onedir/onefile output).

  python check-release.py --expect-absent  bin\\onedir      shipped build: fail if any needle is found
  python check-release.py --expect-present bin\\onedir-test test build: fail unless every needle is found
                                                            (positive control: proves the scan can see them)

Where it looks, for every file under the path:
  1. the raw bytes, as ASCII and as UTF-16LE (what `strings`/a hex search would find)
  2. in every .exe that carries a PyInstaller archive: each CArchive entry decompressed (bootstrap modules,
     entry script, runtime hooks, and the embedded PYZ), and inside the PYZ the name and the marshalled code
     of every module (that is where compressed module code hides from a raw search)
  3. every .zip (base_library.zip): each member decompressed
Needs the Python that has PyInstaller installed (plain `python`, not `python -I`).
"""

import argparse
import sys
import zipfile
from pathlib import Path

NEEDLES = [
    "FREEPASS_TEST_MAP", "FREEPASS_TEST", "disabled in the test build", "host not in the test map",
    "logfill", "wlan-info", "ncsi-state", "ipc-selftest", "autostart-selftest", "testhooks",
]


def scan(data, where, found):
    for needle in NEEDLES:
        for label, pattern in (("ascii", needle.encode("ascii")), ("utf-16", needle.encode("utf-16-le"))):
            if pattern in data:
                found.setdefault(needle, []).append(f"{where} [{label}]")


def scan_exe(path, found, stats):
    from PyInstaller.archive.readers import CArchiveReader

    try:
        archive = CArchiveReader(str(path))
    except Exception:
        return  # not a PyInstaller exe
    for name, entry in archive.toc.items():
        data = archive.extract(name)
        stats["entries"] += 1
        scan(name.encode("utf-8"), f"{path.name}:{name} (entry name)", found)
        scan(data, f"{path.name}:{name}", found)
        if entry[4] == "z":
            pyz = archive.open_embedded_archive(name)
            for module in pyz.toc:
                stats["modules"] += 1
                scan(module.encode("utf-8"), f"{path.name}:PYZ:{module} (module name)", found)
                scan(pyz.extract(module, raw=True), f"{path.name}:PYZ:{module}", found)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--expect-absent", action="store_true")
    mode.add_argument("--expect-present", action="store_true")
    parser.add_argument("path")
    args = parser.parse_args()
    root = Path(args.path)
    files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    found = {}
    stats = {"files": len(files), "bytes": 0, "entries": 0, "modules": 0, "zip_members": 0}
    for path in files:
        data = path.read_bytes()
        stats["bytes"] += len(data)
        scan(data, f"{path.relative_to(root.parent)} (raw bytes)", found)
        if path.suffix.lower() == ".exe":
            scan_exe(path, found, stats)
        elif path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                for member in archive.namelist():
                    stats["zip_members"] += 1
                    scan(archive.read(member), f"{path.name}:{member}", found)
    print(f"scanned {stats['files']} files, {stats['bytes']:,} bytes, {stats['entries']} archive entries, "
          f"{stats['modules']} PYZ modules, {stats['zip_members']} zip members; {len(NEEDLES)} needles, ASCII and UTF-16")
    if args.expect_absent:
        for needle, places in found.items():
            print(f"FOUND '{needle}' in {places[0]}" + (f" (+{len(places) - 1} more)" if len(places) > 1 else ""))
        if found:
            return 1
        print("release build: none of the test strings is present (raw bytes, archive entries, PYZ modules)")
        return 0
    missing = [n for n in NEEDLES if n not in found]
    for needle in NEEDLES:
        print(f"  {'found  ' if needle in found else 'MISSING'} {needle}" + (f"  e.g. {found[needle][0]}" if needle in found else ""))
    if missing:
        print("positive control failed: the scan did not find these in the test build, so a clean release result would mean nothing")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
