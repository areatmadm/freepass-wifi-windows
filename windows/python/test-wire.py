#!/usr/bin/env python3
"""Unit checks of the HTTP reader/writer and the text helpers, against canned raw responses on loopback.

  python -I test-wire.py

Covers what the portal scenarios do not: chunked bodies, read-until-close bodies, a bad status line, an oversized
response, a header-less cut-off, cookie order, request bytes of a POST, address joining and URL masking.
Runs from the source tree (the shipped exe has no copy of this). Standard library only.
"""

import os
import socket
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fpw import text, wire  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print(("ok    " if condition else "FAIL  ") + name + ("" if condition else f"  {detail}"))
    if not condition:
        failures.append(name)


def serve(raw, hold=None):
    """One-shot server: reads the request head (and body), answers `raw`, closes. Returns (port, received list)."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    received = []

    def work():
        conn, _ = listener.accept()
        with conn, listener:
            data = b""
            while b"\r\n\r\n" not in data:
                data += conn.recv(65536)
            head, _, body = data.partition(b"\r\n\r\n")
            need = 0
            for line in head.split(b"\r\n"):
                if line.lower().startswith(b"content-length:"):
                    need = int(line.split(b":")[1])
            while len(body) < need:
                body += conn.recv(65536)
            received.append(data + (body[len(data.partition(b"\r\n\r\n")[2]):] if False else b""))
            try:
                for part in (raw if isinstance(raw, list) else [raw]):
                    conn.sendall(part)
            except OSError:
                pass  # the client gave up (the oversize case)

    threading.Thread(target=work, daemon=True).start()
    return listener.getsockname()[1], received


def fetch(raw, url="http://captive.apple.com/x", **kw):
    port, received = serve(raw)
    wire.redirect = lambda host: ("127.0.0.1", port)
    try:
        return wire.Session(1).request(url, **kw), received
    finally:
        wire.redirect = None


def fails(raw, stage=None, **kw):
    try:
        fetch(raw, **kw)
    except wire.Network as error:
        return error if stage is None or error.stage == stage else None
    return None


# --- bodies
r, _ = fetch(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")
check("content-length body", r.status == 200 and r.body == b"hello")
r, _ = fetch(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3;x=1\r\nabc\r\n2\r\nde\r\n0\r\n\r\n")
check("chunked body", r.body == b"abcde", r.body)
r, _ = fetch([b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\npart1-", b"part2"])
check("body until close", r.body == b"part1-part2", r.body)
r, _ = fetch(b"HTTP/1.1 302 Found\r\nLocation: http://a/b\r\nlocation: second\r\n\r\n")
check("header lookup is case-insensitive and keeps order", r.header("LOCATION") == ["http://a/b", "second"] and r.status == 302)
r, _ = fetch(b"HTTP/1.1 200\r\nX: y\r\n\r\n")
check("status line without reason", r.status == 200)
check("bad status line", fails(b"garbage\r\n\r\n", "receive") is not None)
check("truncated body", fails(b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nabc", "receive") is not None)
check("closed before any byte", fails(b"", "receive") is not None)
check("bad chunk size", fails(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n", "receive") is not None)
big = fails([b"HTTP/1.1 200 OK\r\n\r\n"] + [b"x" * 65536] * 70, "receive")
check("response over 4 MB is refused", big is not None and "large" in big.reason, big and big.reason)

# --- request bytes
r, got = fetch(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n", url="http://first.wifi.olleh.com/starbucks/auth_issue.php",
               data=[["a b", "c&d"], ["k", "é"]], referer="http://first.wifi.olleh.com/starbucks/index_kr.html", scripted=True)
expected = (
    "POST /starbucks/auth_issue.php HTTP/1.1\r\nHost: first.wifi.olleh.com\r\nAccept-Encoding: identity\r\nContent-Length: 18\r\n"
    f"User-Agent: {text.USER_AGENT}\r\nAccept-Language: ko-KR,ko;q=0.9\r\nConnection: close\r\n"
    "Referer: http://first.wifi.olleh.com/starbucks/index_kr.html\r\n"
    "Content-Type: application/x-www-form-urlencoded; charset=UTF-8\r\nOrigin: http://first.wifi.olleh.com\r\n"
    "X-Requested-With: XMLHttpRequest\r\nAccept: */*\r\n\r\na+b=c%26d&k=%C3%A9"
).encode()
check("POST request bytes (header order, form encoding)", got and got[0] == expected, got and got[0])

# --- safety
try:
    wire.Session(1).request("http://offportal.test/starbucks/x", data=[["a", "b"]])
    check("POST outside the portal host is refused", False)
except wire.Unrecognized:
    check("POST outside the portal host is refused", True)
for bad in ("http://first.wifi.olleh.com/other/x", "https://first.wifi.olleh.com/starbucks/x", "http://first.wifi.olleh.com.evil.test/starbucks/x"):
    try:
        wire.Session(1).request(bad, data=[["a", "b"]])
        check("POST refused for " + bad, False)
    except wire.Unrecognized:
        check("POST refused for " + bad, True)
try:
    wire.Session(1).request("https://captive.apple.com/")
    check("https GET is refused", False)
except wire.Unrecognized:
    check("https GET is refused", True)
wire.redirect = None
err = None
try:
    wire.Session(0).request("http://127.0.0.1:9/")  # no interface index: nothing may be sent
except wire.Network as error:
    err = error
check("no interface index, no connection", err is not None and err.stage in ("dns", "connect"), err and (err.stage, err.reason))

# --- cookies
page = b'<script>document.cookie = "mac=new"; x</script>'
port, _ = serve(b"HTTP/1.1 200 OK\r\nSet-Cookie: PHPSESSID=abc; path=/\r\nSet-Cookie: mac=old\r\nContent-Length: %d\r\n\r\n" % len(page) + page)
wire.redirect = lambda host: ("127.0.0.1", port)
s = wire.Session(1)
s.request("http://first.wifi.olleh.com/webauth/index.html")
wire.redirect = None
check("cookies: header first, script value replaces in place", s.cookies == [["PHPSESSID", "abc"], ["mac", "new"]], s.cookies)

# --- text helpers
check("join relative", text.join("http://h/a/b.php?x=1", "c.html") == "http://h/a/c.html")
check("join absolute path", text.join("http://h/a/b.php", "/z/y") == "http://h/z/y")
check("join full url", text.join("http://h/a", "http://o/p") == "http://o/p")
check("masked keys, including empty values", text.masked("http://h/p?ID=1&ip=&mac=m&ap_mac=z&ssid=KT&apmodel=A#f")
      == "http://h/p?ID=<masked>&ip=<masked>&mac=<masked>&ap_mac=<masked>&ssid=KT&apmodel=A")
check("masked url has no spaces or control characters", text.masked("http://h/p q?x=a b\n") == "http://h/p%20q?x=a%20b%0A")
long = text.masked("http://h/p?" + "&".join(f"k{i}=v" for i in range(2000)) + "&ID=secret")
check("long url is cut at a pair boundary", len(long) <= 2000 and "secret" not in long and not long.endswith("&"), long[-30:])
check("Address with no scheme", text.Address("/a?b=1").path == "/a" and text.Address("/a?b=1").scheme == "")

print(f"\n{'all checks passed' if not failures else str(len(failures)) + ' failed'}")
sys.exit(1 if failures else 0)
