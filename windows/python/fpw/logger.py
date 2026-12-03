"""JSON Lines log (spec/log-schema.json). One file kept open, 1 MB rotation to .1 and .2, errors swallowed."""

import json
import os
import sys
import time

from . import IMPL, START, VERSION

LIMIT = 1024 * 1024
KEEP = 2  # .1 and .2 besides the live file

_perf = time.perf_counter


def mono_ms():
    return (_perf() - START) * 1000.0


def new_id():
    return os.urandom(9).hex()


def form():
    """Build form for the ver field: onefile, onedir or src (running from the source tree)."""
    if not getattr(sys, "frozen", False):
        return "src"
    base = getattr(sys, "_MEIPASS", "")
    return "onedir" if os.path.dirname(os.path.abspath(base)) == os.path.dirname(os.path.abspath(sys.executable)) else "onefile"


def default_path():
    root = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(root, "freepass-wifi", "freepass-wifi.log")


def ms3(value):
    return round(max(0.0, value), 3)


class Log:
    def __init__(self):
        self.path = None
        self.file = None
        self.size = 0
        self.run = new_id()
        self.ver = None

    def set_path(self, path):
        self._close()
        self.path = path

    def _open(self):
        if self.path is None:
            self.path = default_path()
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self.file = open(self.path, "ab", buffering=0)
        self.size = os.fstat(self.file.fileno()).st_size

    def _close(self):
        if self.file is not None:
            try:
                self.file.close()
            except OSError:
                pass
            self.file = None

    def _rotate(self):
        self._close()
        base = self.path
        try:
            for i in range(KEEP, 0, -1):
                src = base if i == 1 else "%s.%d" % (base, i - 1)
                if os.path.exists(src):
                    os.replace(src, "%s.%d" % (base, i))
        except OSError:
            pass
        self._open()

    def write(self, event, join=None, **fields):
        if self.ver is None:
            self.ver = "%s+%s" % (VERSION, form())
        now = time.time()
        stamp = int(now * 1000)
        entry = {
            "v": 1,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(stamp // 1000)) + ".%03dZ" % (stamp % 1000),
            "mono_ms": ms3(mono_ms()),
            "impl": IMPL,
            "ver": self.ver,
            "run": self.run,
        }
        if join is not None:
            entry["join"] = join
        entry["event"] = event
        entry.update(fields)
        data = (json.dumps(entry, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            if self.file is None:
                self._open()
            if self.size and self.size + len(data) > LIMIT:
                self._rotate()
            self.file.write(data)
            self.size += len(data)
        except OSError:
            self._close()

    def resources(self, join=None):
        from . import winapi

        rss_kb, cpu_ms, handles = winapi.process_stats()
        self.write("resources", join, rss_kb=rss_kb, cpu_ms=ms3(cpu_ms), handles=handles)


log = Log()
