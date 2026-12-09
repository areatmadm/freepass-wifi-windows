#!/usr/bin/env python3
"""Checks that every scenario in testdata/ replays as documented.

For each scenario it starts the mock on an ephemeral loopback port, walks the
portal flow with a small reference model of Sources/freepass-wifi.swift in the
macOS repository freepass-wifi/freepass-wifi-macos (same regexes, same checks,
same request layout) and compares the outcome and
the request sequence with the scenario's `expect` block. It also checks that
the request bytes the mock stored equal the bytes the model sent.

This is a check of the response bundles and of the mock. It is NOT a port: no
interface binding, no retries, no logging, fixed mock address. Python 3 stdlib.

    python selftest.py                  # all portals, all scenarios
    python selftest.py --skip-slow      # leave out the scenarios marked slow
    python selftest.py kt-starbucks     # one portal
"""

import argparse
import json
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server as mock  # noqa: E402

PROBE = "http://captive.apple.com/hotspot-detect.html"
PORTAL_HOST = "first.wifi.olleh.com"
PORTAL_PATH = "/starbucks/"
CONSENT_PAGE = "auth_issue.php"
WELCOME_MARK = "wireless.do"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)
BRANCH_LINK = r"""["'](http://first\.wifi\.olleh\.com/webauth/redirection\w*\.php[^"']*)["']"""
IO_TIMEOUT = 1.5


class Unrecognized(Exception):
    def __init__(self, step=None):
        super().__init__(step)
        self.step = step


class Network(Exception):
    pass


def assign(fields, key, value):
    for item in fields:
        if item[0] == key:
            item[1] = value
            return
    fields.append([key, value])


def quote_plus(text):
    safe = set(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-~")
    out = []
    for byte in text.encode("utf-8"):
        if byte in safe:
            out.append(chr(byte))
        elif byte == 0x20:
            out.append("+")
        else:
            out.append("%%%02X" % byte)
    return "".join(out)


def urlencode(fields):
    return "&".join(f"{quote_plus(k)}={quote_plus(v)}" for k, v in fields)


def in_portal(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "http" and (parts.hostname or "").lower() == PORTAL_HOST and parts.path.startswith(PORTAL_PATH)


class Reply:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def header(self, name):
        return [v for k, v in self.headers if k.lower() == name.lower()]

    @property
    def text(self):
        return self.body.decode("utf-8", errors="replace")


class Client:
    """Reference model of Session.request in the Swift source."""

    def __init__(self, address, strip_cookies=False):
        self.address = address
        self.cookies = []
        self.sent = []
        self.received = bytearray()
        self.strip_cookies = strip_cookies

    def request(self, url, data=None, referer=None, scripted=False):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "http" or (data is not None and not in_portal(url)):
            raise Unrecognized()
        host = parts.hostname.lower()
        on_portal = host == PORTAL_HOST
        headers = [["User-Agent", USER_AGENT], ["Accept-Language", "ko-KR,ko;q=0.9"], ["Connection", "close"]]
        if referer:
            headers.append(["Referer", referer])
        if on_portal and self.cookies and not self.strip_cookies:
            headers.append(["Cookie", "; ".join(f"{k}={v}" for k, v in self.cookies)])
        if data is not None:
            headers.append(["Content-Type", "application/x-www-form-urlencoded"])
        if scripted:
            assign(headers, "Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
            headers.append(["Origin", f"{parts.scheme}://{parts.netloc}"])
            headers.append(["X-Requested-With", "XMLHttpRequest"])
            headers.append(["Accept", "*/*"])
        method = "GET" if data is None else "POST"
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        body = urlencode(data) if data is not None else None
        lines = [f"{method} {path} HTTP/1.1", f"Host: {parts.netloc}", "Accept-Encoding: identity"]
        if body is not None:
            lines.append(f"Content-Length: {len(body.encode())}")
        lines += [f"{k}: {v}" for k, v in headers]
        message = ("\r\n".join(lines) + "\r\n\r\n" + (body or "")).encode("utf-8")
        self.sent.append(message)
        reply = self._exchange(message)
        if on_portal:
            for line in reply.header("Set-Cookie"):
                pair = line.split(";")[0]
                key, _, value = pair.partition("=")
                assign(self.cookies, key.strip(), value.strip())
            for key, value in re.findall(r'document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)"', reply.text):
                assign(self.cookies, key, value)
        return reply

    def _exchange(self, message):
        try:
            with socket.create_connection(self.address, timeout=IO_TIMEOUT) as conn:
                conn.settimeout(IO_TIMEOUT)
                conn.sendall(message)
                buffer = b""
                while b"\r\n\r\n" not in buffer:
                    chunk = conn.recv(65536)
                    if not chunk:
                        raise Network("IncompleteRead")
                    buffer += chunk
                head, _, rest = buffer.partition(b"\r\n\r\n")
                lines = head.decode("latin-1").split("\r\n")
                status_line = lines[0].split(" ", 2)
                if len(status_line) < 2 or not status_line[0].startswith("HTTP/"):
                    raise Network("BadStatusLine")
                headers = []
                for line in lines[1:]:
                    if ":" in line:
                        key, _, value = line.partition(":")
                        headers.append((key, value.strip()))
                length = next((int(v) for k, v in headers if k.lower() == "content-length"), None)
                body = rest
                while length is not None and len(body) < length:
                    chunk = conn.recv(65536)
                    if not chunk:
                        raise Network("IncompleteRead")
                    body += chunk
                self.received += head + b"\r\n\r\n" + body
                return Reply(int(status_line[1]), headers, body)
        except (OSError, socket.timeout) as error:
            raise Network(str(error))


def hidden_form(text):
    form = re.search(r"<form\b([^>]*)>(.*?)</form>", text, re.S | re.I)
    if not form:
        return None
    action = re.search(r'action="([^"]*)"', form.group(1), re.I)
    if not action:
        return None
    fields = []
    for name, value in re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', form.group(2), re.I):
        assign(fields, name, value)
    return action.group(1), fields


def consent_fields(text):
    block = re.search(r"data:\s*\{(.*?)\}\s*,\s*url:", text, re.S)
    if not block:
        raise Unrecognized("consent_fields")
    fields = []
    for key, value in re.findall(r"'(\w+)'\s*:\s*([^,\n]+)", block.group(1)):
        value = value.strip()
        if value == "device":
            assign(fields, key, "pc")
        elif len(value) > 1 and value[0] in "\"'" and value[-1] == value[0]:
            assign(fields, key, value[1:-1])
        else:
            raise Unrecognized("consent_fields")
    return fields


def lookup(fields, key):
    return next((v for k, v in fields if k == key), None)


def online(reply):
    return reply.status == 200 and "Success" in reply.text


def authenticate(client, entry):
    try:
        entry_page = client.request(entry).text
    except Unrecognized:
        raise Unrecognized("entry")
    link = re.search(BRANCH_LINK, entry_page)
    if not link:
        raise Unrecognized("branch")
    branch = link.group(1)
    text = client.request(branch, referer=entry).text
    form = hidden_form(text)
    if form is None:
        if WELCOME_MARK in text:
            return "already authorized", None
        raise Unrecognized("consent_page")
    page = urllib.parse.urljoin(branch, form[0])
    try:
        consent_text = client.request(page, data=form[1], referer=branch).text
    except Unrecognized:
        raise Unrecognized("consent_page")
    consent = consent_fields(consent_text)
    if lookup(consent, "firstflag") != "starbucks":
        raise Unrecognized("consent_fields")
    if "secure" in (lookup(consent, "ssid") or "") and not (lookup(consent, "secure_id") or ""):
        raise Unrecognized("consent_fields")
    try:
        reply = client.request(urllib.parse.urljoin(page, CONSENT_PAGE), data=consent, referer=page, scripted=True)
    except Network:
        return "authorized", None
    match = re.search(r'"result_cd"\s*:\s*"(\w+)"', reply.text)
    code = match.group(1) if match else "unreadable"
    return ("authorized" if code == "0000" else "consent rejected"), code


def run_model(client, polls=3):
    """Return the outcome the Swift flow would report, plus whether it would fall back."""
    ok_results = ("authorized", "already authorized", "already online")
    step = code = None
    try:
        reply = client.request(PROBE)
        if online(reply):
            return dict(ok=True, result="already online", step=None, code=None, fallback=False)
        location = reply.header("Location")
        if not location:
            raise Unrecognized("probe")
        result, code = authenticate(client, urllib.parse.urljoin(PROBE, location[0]))
        if result != "consent rejected":
            opened = False
            for _ in range(polls):
                if online(client.request(PROBE)):
                    opened = True
                    break
                time.sleep(0.05)
            if not opened:
                result = "authorized but still offline"
    except Unrecognized as error:
        result, step = "unrecognized portal", error.step
    except Network:
        result = "network unreachable"
    ok = result in ok_results
    fallback = False
    if not ok:
        try:
            fallback = not online(client.request(PROBE))
        except (Network, Unrecognized):
            fallback = True
    return dict(ok=ok, result=result, step=step, code=code, fallback=fallback)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def check_scenario(testdata, portal, name, spec, out_root, strip_cookies=False, expect_override=None):
    expect = expect_override or spec["expect"]
    problems = []
    if spec.get("listen") is False:
        try:
            mock.build_server(testdata, portal, name, out_root / "x")
            problems.append("mock started although the scenario says nothing may listen")
        except mock.ScenarioError:
            pass
        client = Client(("127.0.0.1", free_port()))
        server = None
    else:
        server = mock.build_server(testdata, portal, name, out_root, hang_seconds=4.0, quiet=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        client = Client(server.server_address[:2], strip_cookies=strip_cookies)
    try:
        got = run_model(client)
    finally:
        if server:
            server.shutdown()
            server.server_close()
    for key in ("ok", "result", "step", "code", "fallback"):
        want = expect.get(key)
        if got[key] != want:
            problems.append(f"{key}: expected {want!r}, got {got[key]!r}")
    if server:
        index = [json.loads(l) for l in (out_root / "index.jsonl").read_text(encoding="utf-8").splitlines()]
        sequence = [f"{r['method']} {r['host']} {r['path']}" for r in index]
        if "requests" in expect and sequence != expect["requests"]:
            problems.append(f"request sequence differs:\n      expected {expect['requests']}\n      got      {sequence}")
        for host in expect.get("forbidden_hosts", []):
            if any(r["host"] == host for r in index):
                problems.append(f"forbidden host {host} was contacted")
        stored = [(out_root / r["file"]).read_bytes() for r in index]
        if stored != client.sent[: len(stored)] or len(stored) != len(client.sent):
            problems.append("stored request bytes differ from the bytes the model sent")
    return problems, client


def check_markers(testdata, portal, out_root):
    """The leak check only means something if every marker occurs in the replayed responses."""
    markers = json.loads((Path(testdata) / portal / "markers.json").read_text(encoding="utf-8"))["markers"]
    spec = json.loads((Path(testdata) / portal / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]["normal"]
    _problems, client = check_scenario(testdata, portal, "normal", spec, out_root)
    seen = bytes(client.received)
    return [f"marker {m['name']} ({m['value']}) never appears in the normal replay" for m in markers if m["value"].encode() not in seen]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("portal", nargs="*", help="portal bundle names (default: all)")
    parser.add_argument("--testdata", default=str(mock.DEFAULT_TESTDATA))
    parser.add_argument("--skip-slow", action="store_true")
    args = parser.parse_args(argv)
    failures = 0
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for portal in args.portal or mock.portals(args.testdata):
            manifest = mock.read_json(Path(args.testdata) / portal / "scenarios.json")
            for name, spec in manifest["scenarios"].items():
                if args.skip_slow and spec.get("slow"):
                    print(f"SKIP  {portal}/{name} (slow)")
                    continue
                total += 1
                started = time.monotonic()
                problems, _ = check_scenario(args.testdata, portal, name, spec, tmp / portal / name)
                took = time.monotonic() - started
                if problems:
                    failures += 1
                    print(f"FAIL  {portal}/{name} ({took:.1f}s)")
                    for problem in problems:
                        print(f"      {problem}")
                else:
                    print(f"ok    {portal}/{name} ({took:.1f}s)")
            # Extras
            total += 1
            problems = check_markers(args.testdata, portal, tmp / portal / "markers")
            print(("FAIL  " if problems else "ok    ") + f"{portal}/markers appear in the replay")
            for problem in problems:
                print(f"      {problem}")
            failures += bool(problems)
            if portal == "kt-starbucks":
                total += 1
                spec = manifest["scenarios"]["normal"]
                expect = dict(spec["expect"], ok=False, result="consent rejected", code="3001", fallback=True)
                expect.pop("requests", None)
                problems, _ = check_scenario(
                    args.testdata, portal, "normal", spec, tmp / portal / "nocookie", strip_cookies=True, expect_override=expect
                )
                print(("FAIL  " if problems else "ok    ") + f"{portal}/normal without cookies is rejected (3001)")
                for problem in problems:
                    print(f"      {problem}")
                failures += bool(problems)
    print(f"\n{total - failures}/{total} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
