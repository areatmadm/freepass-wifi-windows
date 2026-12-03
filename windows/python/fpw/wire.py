"""HTTP/1.1 on a plain socket: header order is ours, the connection is pinned to the Wi-Fi interface.

Only what the documented portal flow needs: GET and form POST over http, one request per connection
(`Connection: close`), Content-Length, chunked or read-to-close bodies.
"""

import socket
import struct
import time

from . import text

HTTP_TIMEOUT = 8.0
LOOKUP_TIMEOUT = 4.0
MAX_RESPONSE = 4 * 1024 * 1024
IP_UNICAST_IF = 31  # IPPROTO_IP option; the value is the interface index in network byte order

# When set, maps a host name to (ip, port) instead of resolving it, and no interface binding is done.
# Stays None in the shipped program; only the loopback harness of the test build sets it.
redirect = None

_perf = time.perf_counter


class Network(Exception):
    """A transport failure: stage is dns, connect, send or receive; reason is a short English message."""

    def __init__(self, stage, reason):
        Exception.__init__(self, reason)
        self.stage = stage
        self.reason = reason


class Unrecognized(Exception):
    """The portal (or our request) does not have the documented shape. `step` names which part."""

    def __init__(self, step=None):
        Exception.__init__(self, step)
        self.step = step


_WSA = {
    10061: "connection refused", 10054: "connection reset", 10053: "connection aborted", 10060: "timed out",
    10051: "network unreachable", 10065: "host unreachable", 10064: "host is down", 10050: "network is down",
    10013: "permission denied", 10049: "address not available", 10048: "address in use",
}


def reason_of(error):
    if isinstance(error, TimeoutError):
        return "timed out"
    if isinstance(error, ConnectionRefusedError):
        return "connection refused"
    if isinstance(error, ConnectionResetError):
        return "connection reset"
    if isinstance(error, ConnectionAbortedError):
        return "connection aborted"
    code = getattr(error, "winerror", None) or getattr(error, "errno", None)
    return _WSA.get(code, "socket error %s" % code)


class Response:
    __slots__ = ("status", "headers", "body")

    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name):
        name = name.lower()
        return [v for k, v in self.headers if k.lower() == name]

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")


# ---------------------------------------------------------------- connect

def _resolve(host):
    """IPv4 address of `host` through the system resolver, bounded by LOOKUP_TIMEOUT."""
    import threading

    box = []

    def work():
        try:
            box.append(socket.getaddrinfo(host, 80, socket.AF_INET, socket.SOCK_STREAM)[0][4][0])
        except Exception as error:  # OSError (gaierror), or UnicodeError for an odd host name
            box.append(error)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(LOOKUP_TIMEOUT)
    if not box:
        raise Network("dns", "lookup timed out")
    found = box[0]
    if isinstance(found, str):
        return found
    code = getattr(found, "errno", None) or (found.args[0] if found.args else None)
    raise Network("dns", "host not found" if code in (11001, 11004) else "lookup failed")


def _connect(host, ifindex):
    """(socket, dns_ms, connect_ms). The interface is chosen with IP_UNICAST_IF before connect; if that fails
    nothing is sent."""
    t0 = _perf()
    if redirect is not None:
        ip, port = redirect(host)
        pinned = False
    else:
        ip, port, pinned = _resolve(host), 80, True
    t1 = _perf()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if pinned:
            if not ifindex:
                raise Network("connect", "no interface index")
            try:
                sock.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack("!I", ifindex))
            except OSError as error:
                raise Network("connect", "cannot bind to the Wi-Fi interface (%s)" % reason_of(error))
        sock.settimeout(HTTP_TIMEOUT)
        sock.connect((ip, port))
    except Network:
        sock.close()
        raise
    except OSError as error:
        sock.close()
        raise Network("connect", reason_of(error))
    return sock, (t1 - t0) * 1000.0, (_perf() - t1) * 1000.0


# ---------------------------------------------------------------- receive

class _Reader:
    def __init__(self, sock):
        self.sock = sock
        self.buffer = bytearray()
        self.closed = False
        self.first = None

    def fill(self):
        try:
            chunk = self.sock.recv(65536)
        except OSError as error:
            raise Network("receive", reason_of(error))
        if not chunk:
            self.closed = True
            return
        if self.first is None:
            self.first = _perf()
        self.buffer += chunk
        if len(self.buffer) > MAX_RESPONSE:
            raise Network("receive", "response too large")

    def through(self, marker):
        scanned = 0
        while True:
            at = self.buffer.find(marker, scanned)
            if at >= 0:
                taken = bytes(self.buffer[:at])
                del self.buffer[:at + len(marker)]
                return taken
            if self.closed:
                raise Network("receive", "incomplete read")
            scanned = max(0, len(self.buffer) - len(marker) + 1)
            self.fill()

    def count(self, size):
        while len(self.buffer) < size:
            if self.closed:
                raise Network("receive", "incomplete read")
            self.fill()
        taken = bytes(self.buffer[:size])
        del self.buffer[:size]
        return taken

    def line(self):
        raw = self.through(b"\n")
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        return raw.decode("utf-8", "replace")


_HEX = frozenset("0123456789abcdefABCDEF")


def _receive(sock):
    """(Response, time of the first response byte)."""
    reader = _Reader(sock)
    status_line = reader.line().split(" ", 2)
    if len(status_line) < 2 or not status_line[0].startswith("HTTP/") or not status_line[1].isdigit():
        raise Network("receive", "bad status line")
    headers = []
    while True:
        line = reader.line()
        if not line:
            break
        colon = line.find(":")
        if colon >= 0:
            headers.append((line[:colon], line[colon + 1:].strip()))
    response = Response(int(status_line[1]), headers, b"")
    length = next((v for v in response.header("Content-Length") if v.isdigit()), None)
    if any("chunked" in v.lower() for v in response.header("Transfer-Encoding")):
        body = bytearray()
        while True:
            field = reader.line().split(";")[0].strip()
            if not field or any(c not in _HEX for c in field):
                raise Network("receive", "incomplete read")
            size = int(field, 16)
            if size == 0:
                break
            body += reader.count(size)
            reader.line()
        response.body = bytes(body)
    elif length is not None:
        response.body = reader.count(int(length))
    else:
        while not reader.closed:
            reader.fill()
        response.body = bytes(reader.buffer)
    return response, reader.first


# ---------------------------------------------------------------- session

class Session:
    """Cookies and request building for one pass through the portal. `trace` (optional) gets one call per
    request: trace.request(method, url, status, nbytes, dns, connect, ttfb, total) or trace.failed(method, url, stage, reason)."""

    def __init__(self, ifindex, trace=None):
        self.ifindex = ifindex
        self.trace = trace
        self.cookies = []

    def request(self, url, data=None, referer=None, scripted=False):
        target = text.Address(url)
        if target.scheme != "http" or (data is not None and not text.in_portal(target)):
            raise Unrecognized()
        on_portal = target.host.lower() == text.PORTAL_HOST
        headers = [["User-Agent", text.USER_AGENT], ["Accept-Language", "ko-KR,ko;q=0.9"], ["Connection", "close"]]
        if referer:
            headers.append(["Referer", referer])
        if on_portal and self.cookies:
            headers.append(["Cookie", "; ".join("%s=%s" % (k, v) for k, v in self.cookies)])
        if data is not None:
            headers.append(["Content-Type", "application/x-www-form-urlencoded"])
        if scripted:
            text.assign(headers, "Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
            headers.append(["Origin", target.root])
            headers.append(["X-Requested-With", "XMLHttpRequest"])
            headers.append(["Accept", "*/*"])
        method = "GET" if data is None else "POST"
        path = (target.path or "/") + ("?" + target.query if target.query else "")
        body = text.urlencode(data) if data is not None else None
        lines = ["%s %s HTTP/1.1" % (method, path), "Host: %s" % target.host, "Accept-Encoding: identity"]
        if body is not None:
            lines.append("Content-Length: %d" % len(body.encode("utf-8")))
        lines += ["%s: %s" % (k, v) for k, v in headers]
        message = ("\r\n".join(lines) + "\r\n\r\n" + (body or "")).encode("utf-8")

        t0 = _perf()
        try:
            sock, dns_ms, connect_ms = _connect(target.host, self.ifindex)
            with sock:
                try:
                    sock.sendall(message)
                except OSError as error:
                    raise Network("send", reason_of(error))
                sent = _perf()
                response, first = _receive(sock)
        except Network as error:
            if self.trace is not None:
                self.trace.failed(method, url, error.stage, error.reason)
            raise
        done = _perf()
        if on_portal:
            for line in response.header("Set-Cookie"):
                key, _, value = line.split(";")[0].partition("=")
                text.assign(self.cookies, key.strip(), value.strip())
            for key, value in text.SCRIPT_COOKIE.findall(response.text):
                text.assign(self.cookies, key, value)
        if self.trace is not None:
            self.trace.request(method, url, response.status, len(response.body), dns_ms, connect_ms,
                               ((first or done) - sent) * 1000.0, (done - t0) * 1000.0)
        return response
