#!/usr/bin/env python3
"""Captive portal survey collector (Windows first).

Records what an unknown captive portal (Public WiFi Free, KTX train Wi-Fi)
serves before the user agrees to anything, so the flow can be written up in
docs/portals/<name>.md. Python 3 standard library only.

    python collect.py collect [--ssid NAME] [--out DIR]
    python collect.py har <file.har> [--all]

collect
    Reads the joined SSID, sends the connectivity probes over the Wi-Fi
    interface (IP_UNICAST_IF), follows only what a browser follows by itself
    (HTTP redirects, meta refresh, script location changes, frames, same-host
    scripts) plus links that look like terms or privacy pages, with GET only.
    It never submits a form and never POSTs: the consent step is left to the
    user, in the browser. Forms, script endpoints and document.cookie names
    are listed, not used.

har
    Summarises a HAR saved from the browser's developer tools after pressing
    the portal button, with every value masked.

Output (collect): <out>/<UTC time>-<ssid>/
    raw/        responses and requests as received. Contains MAC, IP and
                session values. Keep it local; never commit or share it.
    summary.md, summary.json
                masked: every query value, form value and cookie value is
                replaced, MAC and IPv4 patterns and this PC's own addresses
                are replaced. Review before sharing anyway.

This tool does not join, leave or change any Wi-Fi network.
"""

import argparse
import datetime
import hashlib
import html
import json
import os
import platform
import re
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl

HERE = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    # Packaged exe: __file__ is inside PyInstaller's temp folder, so write next to the exe.
    DEFAULT_OUT = Path(sys.executable).resolve().parent / "survey-out"
else:
    DEFAULT_OUT = HERE.parent.parent / "out" / "survey"

PROBES = [
    "http://captive.apple.com/hotspot-detect.html",
    "http://www.msftconnecttest.com/connecttest.txt",
    "http://connectivitycheck.gstatic.com/generate_204",
]
# A probe is "not intercepted" when it gets exactly this answer.
PROBE_OK = {
    "captive.apple.com": (200, b"Success"),
    "www.msftconnecttest.com": (200, b"Microsoft Connect Test"),
    "connectivitycheck.gstatic.com": (204, None),
}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
IP_UNICAST_IF = 31  # Windows ws2ipdef.h
TIMEOUT = 8.0
MAX_BODY = 2 * 1024 * 1024
MAX_STEPS = 40
MAX_LINKS_LISTED = 60

# SSIDs worth listing from a scan. Other networks' names are not recorded.
SCAN_KEEP = re.compile(r"KTX|korail|코레일|SRT|Public\s*Wi-?Fi|wififree", re.I)
TERMS_LINK = re.compile(r"약관|개인정보|이용안내|이용 안내|privacy|terms|policy|agreement|stipulation|clause", re.I)
NOT_FOLLOW = re.compile(r"agree|accept|auth|login|logon|confirm|submit|logout|signup|join|동의|확인|접속|이용하기", re.I)

MAC_RE = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
MAC_ESC_RE = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}%3[Aa]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
IPV4_RE = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])")


class Refused(Exception):
    pass


# ---------------------------------------------------------------- masking

def mask_text(text):
    if text is None:
        return None
    text = MAC_RE.sub("<mac>", text)
    text = MAC_ESC_RE.sub("<mac>", text)
    return IPV4_RE.sub("<ip>", text)


def mask_url(url):
    """Keep scheme, host and path; replace every query value; drop the fragment."""
    if not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<unparsable url>"
    query = "&".join(
        f"{k}=<masked>" if v != "" else f"{k}=" for k, v in parse_qsl(parts.query, keep_blank_values=True)
    )
    if parts.query and not query:
        query = "<masked>"
    return mask_text(urlunsplit((parts.scheme, parts.netloc, parts.path, query, "")))


def masked_value(value):
    if value is None or value == "":
        return ""
    return f"<masked len={len(value)}>"


class LocalGuard:
    """Replaces this PC's own MAC and IPv4 addresses, in any common spelling."""

    def __init__(self, macs, ips):
        self.patterns = []
        for mac in macs:
            hexes = re.sub(r"[^0-9a-f]", "", mac.lower())
            if len(hexes) != 12:
                continue
            pairs = [hexes[i:i + 2] for i in range(0, 12, 2)]
            for sep in (":", "-", "", "%3a"):
                self.patterns.append((re.compile(re.escape(sep.join(pairs)), re.I), "<local-mac>"))
        for ip in ips:
            if ip and not ip.startswith("127."):
                self.patterns.append((re.compile(r"(?<![\d.])" + re.escape(ip) + r"(?![\d.])"), "<local-ip>"))
        self.hits = 0

    def apply(self, text):
        for pattern, repl in self.patterns:
            text, n = pattern.subn(repl, text)
            self.hits += n
        return text


# ---------------------------------------------------------------- Windows queries (read-only)

def run_text(args):
    try:
        out = subprocess.run(args, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "", str(exc)
    enc = "oem" if os.name == "nt" else "utf-8"
    return out.stdout.decode(enc, "replace"), out.stderr.decode(enc, "replace")


def powershell_json(command):
    text, _ = run_text(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        f"{command} | ConvertTo-Json -Compress -Depth 3"])
    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else [data]


def windows_state():
    """SSID, Wi-Fi adapter and the PC's own addresses. Changes nothing."""
    state = {"ssid": [], "ssid_note": None, "adapters": [], "macs": [], "ips": [], "visible": []}
    if os.name != "nt":
        state["ssid_note"] = "not Windows: SSID and adapter are not read"
        return state
    text, _ = run_text(["netsh", "wlan", "show", "interfaces"])
    for line in text.splitlines():
        m = re.match(r"^\s*SSID\s*:\s?(.*)$", line)  # the BSSID line does not match
        if m:
            state["ssid"].append(m.group(1).rstrip())
    if not state["ssid"]:
        state["ssid_note"] = "netsh gave no SSID (not joined, or Windows location access is off)"
    text, _ = run_text(["netsh", "wlan", "show", "networks"])
    for line in text.splitlines():
        m = re.match(r"^SSID \d+\s*:\s?(.*)$", line)
        if m and SCAN_KEEP.search(m.group(1)):
            state["visible"].append(m.group(1).rstrip())
    for a in powershell_json("Get-NetAdapter | Select-Object Name,InterfaceDescription,ifIndex,Status,PhysicalMediaType,MacAddress"):
        if a.get("MacAddress"):
            state["macs"].append(a["MacAddress"])
        state["adapters"].append({
            "name": a.get("Name"), "description": a.get("InterfaceDescription"), "ifindex": a.get("ifIndex"),
            "status": a.get("Status"), "media": a.get("PhysicalMediaType"),
        })
    for ip in powershell_json("Get-NetIPAddress -AddressFamily IPv4 | Select-Object IPAddress"):
        if ip.get("IPAddress"):
            state["ips"].append(ip["IPAddress"])
    return state


def pick_wifi(adapters, ifindex=None):
    up = [a for a in adapters if a.get("status") == "Up"]
    if ifindex is not None:
        for a in up:
            if a.get("ifindex") == ifindex:
                return a, []
        raise Refused(f"no adapter with ifIndex {ifindex} is up")
    wifi = [a for a in up if "802.11" in str(a.get("media") or "")]
    if not wifi:
        raise Refused("no Wi-Fi adapter is up; join the Wi-Fi first")
    notes = []
    if len(wifi) > 1:
        notes.append(f"{len(wifi)} Wi-Fi adapters are up; using ifIndex {wifi[0]['ifindex']}")
    return wifi[0], notes


# ---------------------------------------------------------------- HTTP over a bound socket

class Fetcher:
    def __init__(self, ifindex=None, resolve=None, raw_dir=None):
        self.ifindex = ifindex
        self.resolve = resolve or {}
        self.raw_dir = raw_dir
        self.jar = []  # (domain, host_only, name, value)
        self.seq = 0

    def cookies_for(self, host):
        pairs = []
        for domain, host_only, name, value in self.jar:
            if host == domain or (not host_only and host.endswith("." + domain)):
                pairs.append(f"{name}={value}")
        return "; ".join(pairs)

    def store_cookie(self, host, header):
        first, _, attrs = header.partition(";")
        name, _, value = first.partition("=")
        name = name.strip()
        if not name:
            return None
        domain, host_only = host, True
        for attr in attrs.split(";"):
            k, _, v = attr.strip().partition("=")
            if k.lower() == "domain" and v.strip():
                domain, host_only = v.strip().lstrip(".").lower(), False
        self.jar = [c for c in self.jar if not (c[0] == domain and c[2] == name)]
        self.jar.append((domain, host_only, name, value.strip()))
        return name

    def connect(self, host, port):
        target = self.resolve.get(host.lower())
        if target:
            addr, port = target
        else:
            infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
            addr = infos[0][4][0]
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(TIMEOUT)
        if self.ifindex is not None:
            try:
                sock.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, socket.htonl(self.ifindex))
            except OSError as exc:
                sock.close()
                raise Refused(f"cannot bind to the Wi-Fi interface: {exc}")
        sock.connect((addr, port))
        return sock

    def get(self, url):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"unsupported url scheme: {parts.scheme}")
        host = parts.hostname.lower()
        default = 443 if parts.scheme == "https" else 80
        port = parts.port or default
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        host_line = host if port == default else f"{host}:{port}"
        lines = [
            f"GET {target} HTTP/1.1", f"Host: {host_line}", f"User-Agent: {USER_AGENT}",
            "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language: ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7", "Accept-Encoding: identity",
            "Connection: close",
        ]
        cookie = self.cookies_for(host)
        if cookie:
            lines.append(f"Cookie: {cookie}")
        request = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")
        started = time.monotonic()
        sock = self.connect(host, port)
        try:
            if parts.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            sock.sendall(request)
            data = bytearray()
            while len(data) < MAX_BODY + 65536:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        finally:
            sock.close()
        elapsed = int((time.monotonic() - started) * 1000)
        self.seq += 1
        if self.raw_dir:
            name = f"{self.seq:03d}-{re.sub(r'[^A-Za-z0-9.-]', '_', host)[:50]}.http"
            (self.raw_dir / name).write_bytes(
                b"### URL " + url.encode("utf-8", "replace") + b"\r\n### REQUEST\r\n" + request
                + b"### RESPONSE\r\n" + bytes(data))
        return parse_response(bytes(data)), elapsed


def parse_response(data):
    head, sep, body = data.partition(b"\r\n\r\n")
    if not sep:
        raise ValueError("no complete response head")
    lines = head.decode("iso-8859-1").split("\r\n")
    m = re.match(r"HTTP/\d\.\d\s+(\d{3})\s*(.*)", lines[0])
    if not m:
        raise ValueError("not an HTTP response")
    headers = []
    for line in lines[1:]:
        k, _, v = line.partition(":")
        headers.append((k.strip(), v.strip()))
    hmap = {}
    for k, v in headers:
        hmap.setdefault(k.lower(), []).append(v)
    if "chunked" in ",".join(hmap.get("transfer-encoding", [])).lower():
        body = dechunk(body)
    elif hmap.get("content-length"):
        try:
            body = body[: int(hmap["content-length"][0])]
        except ValueError:
            pass
    return {"status": int(m.group(1)), "reason": m.group(2), "headers": headers, "hmap": hmap, "body": body[:MAX_BODY]}


def dechunk(body):
    out, pos = bytearray(), 0
    while pos < len(body):
        end = body.find(b"\r\n", pos)
        if end < 0:
            break
        try:
            size = int(body[pos:end].split(b";")[0], 16)
        except ValueError:
            break
        if size == 0:
            break
        out += body[end + 2:end + 2 + size]
        pos = end + 2 + size + 2
    return bytes(out)


# ---------------------------------------------------------------- page analysis

ATTR_RE = re.compile(r"""([A-Za-z_:][-A-Za-z0-9_:.]*)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")


def attrs(tag_text):
    found = {}
    for m in ATTR_RE.finditer(tag_text):
        name = m.group(1).lower()
        value = next((g for g in m.group(2, 3, 4) if g is not None), "")
        found.setdefault(name, html.unescape(value))
    return found


def decode_body(body, hmap):
    charset = None
    m = re.search(r"charset=([\w-]+)", ",".join(hmap.get("content-type", [])), re.I)
    if m:
        charset = m.group(1)
    else:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:4096], re.I)
        if m:
            charset = m.group(1).decode("ascii", "replace")
    for enc in filter(None, [charset, "utf-8", "cp949"]):
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", "replace")


def strip_tags(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def analyse_html(text, base_url):
    base = base_url
    m = re.search(r"<base\s[^>]*>", text, re.I)
    if m and attrs(m.group(0)[5:-1]).get("href"):
        base = urljoin(base_url, attrs(m.group(0)[5:-1])["href"])
    page = {"title": None, "follow": [], "forms": [], "links": [], "terms": [], "scripts": [],
            "endpoints": [], "js_cookies": [], "frames": []}
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    if m:
        page["title"] = strip_tags(m.group(1))[:200]
    for m in re.finditer(r"<meta\s[^>]*>", text, re.I):
        a = attrs(m.group(0)[5:-1])
        if a.get("http-equiv", "").lower() == "refresh":
            u = re.search(r"url\s*=\s*['\"]?([^'\";]+)", a.get("content", ""), re.I)
            if u:
                page["follow"].append(("meta-refresh", urljoin(base, u.group(1).strip())))
    js_loc = re.compile(
        r"""(?:location(?:\.href)?\s*=|location\.(?:replace|assign)\s*\()\s*['"]([^'"]+)['"]""", re.I)
    for m in js_loc.finditer(text):
        if not m.group(1).lower().startswith("javascript:"):
            page["follow"].append(("script-location", urljoin(base, html.unescape(m.group(1)))))
    for m in re.finditer(r"<(?:i?frame)\s[^>]*>", text, re.I):
        src = attrs(m.group(0)).get("src")
        if src:
            page["frames"].append(urljoin(base, src))
            page["follow"].append(("frame", urljoin(base, src)))
    for m in re.finditer(r"<script\s[^>]*>", text, re.I):
        src = attrs(m.group(0)).get("src")
        if src:
            page["scripts"].append(urljoin(base, src))
    for m in re.finditer(r"<form\b([^>]*)>(.*?)(?:</form>|$)", text, re.I | re.S):
        fa = attrs(m.group(1))
        fields = []
        for f in re.finditer(r"<(input|select|textarea|button)\b([^>]*)>", m.group(2), re.I):
            a = attrs(f.group(2))
            fields.append({"tag": f.group(1).lower(), "name": a.get("name"), "type": a.get("type"),
                           "value": masked_value(a.get("value")), "id": a.get("id")})
        page["forms"].append({"name": fa.get("name") or fa.get("id"), "method": (fa.get("method") or "get").lower(),
                              "action": mask_url(urljoin(base, fa.get("action") or "")), "onsubmit": bool(fa.get("onsubmit")),
                              "fields": fields})
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", text, re.I | re.S):
        href = attrs(m.group(1)).get("href", "")
        label = strip_tags(m.group(2))[:120]
        if not href or href.startswith("#"):
            continue
        absolute = href if href.lower().startswith("javascript:") else urljoin(base, href)
        page["links"].append((label, absolute))
        if TERMS_LINK.search(label + " " + href) and not href.lower().startswith("javascript:") \
                and not NOT_FOLLOW.search(urlsplit(absolute).path + "?" + urlsplit(absolute).query):
            page["terms"].append((label, absolute))
    page["js_cookies"] = sorted(set(re.findall(r"""document\.cookie\s*=\s*['"]\s*([^=;'"\s]+)\s*=""", text)))
    endpoint_re = re.compile(
        r"""(?:\$\.(?:ajax|post|get|getJSON)\s*\(\s*\{?\s*(?:url\s*:\s*)?|fetch\s*\(\s*|\.open\s*\(\s*['"](?:GET|POST)['"]\s*,\s*|url\s*:\s*)['"]([^'"]+)['"]""",
        re.I)
    page["endpoints"] = sorted(set(urljoin(base, u) for u in endpoint_re.findall(text)))
    page["onload_submit"] = bool(re.search(r"\.submit\s*\(\s*\)", text))
    return page


def analyse_script(text, base_url):
    page = analyse_html("", base_url)
    page["js_cookies"] = sorted(set(re.findall(r"""document\.cookie\s*=\s*['"]\s*([^=;'"\s]+)\s*=""", text)))
    endpoint_re = re.compile(
        r"""(?:\$\.(?:ajax|post|get|getJSON)\s*\(\s*\{?\s*(?:url\s*:\s*)?|fetch\s*\(\s*|\.open\s*\(\s*['"](?:GET|POST)['"]\s*,\s*|url\s*:\s*)['"]([^'"]+)['"]""",
        re.I)
    page["endpoints"] = sorted(set(urljoin(base_url, u) for u in endpoint_re.findall(text)))
    return page


# ---------------------------------------------------------------- collect

def probe_intercepted(url, resp):
    expect = PROBE_OK.get(urlsplit(url).hostname or "")
    if not expect:
        return True
    status, needle = expect
    if resp["status"] != status:
        return True
    return needle is not None and needle not in resp["body"]


def collect(args):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    state = windows_state() if not args.no_bind or os.name == "nt" else {
        "ssid": [], "ssid_note": "not read (--no-bind)", "adapters": [], "macs": [], "ips": [], "visible": []}
    notes = []
    ssid = args.ssid or (state["ssid"][0] if state["ssid"] else None)
    if args.ssid and state["ssid"] and args.ssid not in state["ssid"]:
        notes.append("--ssid differs from the SSID Windows reports; both are recorded")
    wifi = None
    if not args.no_bind:
        wifi, more = pick_wifi(state["adapters"], args.ifindex)
        notes += more
    resolve = {}
    for item in args.resolve or []:
        host, _, target = item.partition("=")
        addr, _, port = target.rpartition(":")
        if not (host and addr and port.isdigit()):
            raise Refused(f"bad --resolve {item!r}; expected HOST=ADDR:PORT")
        resolve[host.lower()] = (addr, int(port))

    slug = re.sub(r"[^0-9A-Za-z가-힣._-]+", "_", ssid or "unknown-ssid")[:40]
    out = Path(args.out) / f"{stamp}-{slug}"
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=False)
    (raw / "README.txt").write_text(
        "Raw responses and requests as received. They contain MAC, IP and session values.\n"
        "Keep this folder local. Never commit it or post it. Share summary.md / summary.json instead.\n",
        encoding="utf-8")

    fetcher = Fetcher(wifi["ifindex"] if wifi else None, resolve, raw)
    guard = LocalGuard(state["macs"], state["ips"])
    steps, seen = [], set()
    queue = [(u, "probe", None) for u in (args.probe or PROBES)]
    chain_started = False
    print(f"SSID: {ssid or '(unknown)'}; interface: {wifi['name'] + ' (ifIndex ' + str(wifi['ifindex']) + ')' if wifi else 'not bound'}")
    while queue and len(steps) < args.max_steps:
        url, reason, parent = queue.pop(0)
        key = url.split("#")[0]
        if key in seen:
            continue
        seen.add(key)
        step = {"n": len(steps) + 1, "reason": reason, "from": parent, "method": "GET", "url": url}
        steps.append(step)
        try:
            resp, elapsed = fetcher.get(url)
        except Refused:
            raise
        except ssl.SSLCertVerificationError as exc:
            step["error"] = f"tls certificate not trusted: {exc.verify_message}"
            print(f"#{step['n']:02d} {reason:15} {mask_url(url)} -> {step['error']}")
            continue
        except (OSError, ValueError) as exc:
            step["error"] = f"{type(exc).__name__}: {exc}"
            print(f"#{step['n']:02d} {reason:15} {mask_url(url)} -> {step['error']}")
            continue
        step.update(status=resp["status"], ms=elapsed, bytes=len(resp["body"]),
                    sha256=hashlib.sha256(resp["body"]).hexdigest(), headers=resp["headers"],
                    content_type=(resp["hmap"].get("content-type") or [""])[0])
        step["set_cookies"] = [fetcher.store_cookie(urlsplit(url).hostname.lower(), v)
                               for v in resp["hmap"].get("set-cookie", [])]
        print(f"#{step['n']:02d} {reason:15} {mask_url(url)} -> {resp['status']} {step['bytes']}B {elapsed}ms")
        follow = []
        if reason == "probe":
            step["intercepted"] = probe_intercepted(url, resp)
            if not step["intercepted"] or chain_started:
                if resp["hmap"].get("location"):
                    step["location"] = urljoin(url, resp["hmap"]["location"][0])
                continue
            chain_started = True
        if resp["hmap"].get("location") and 300 <= resp["status"] < 400:
            step["location"] = urljoin(url, resp["hmap"]["location"][0])
            follow.append(("redirect", step["location"]))
        ctype = step["content_type"].lower()
        text = None
        if "html" in ctype or resp["body"].lstrip()[:1] == b"<":
            text = decode_body(resp["body"], resp["hmap"])
            page = analyse_html(text, url)
        elif "javascript" in ctype or url.lower().split("?")[0].endswith(".js"):
            text = decode_body(resp["body"], resp["hmap"])
            page = analyse_script(text, url)
        else:
            page = None
        if page:
            step["page"] = page
            follow += page["follow"]
            host = urlsplit(url).hostname
            follow += [("script", s) for s in page["scripts"] if urlsplit(s).hostname == host]
            follow += [("terms-link", u) for _, u in page["terms"]]
            if reason == "terms-link" and text:
                step["text_chars"] = len(strip_tags(re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)))
        for why, target in follow:
            if urlsplit(target).scheme in ("http", "https"):
                queue.append((target, why, step["n"]))
    if queue:
        notes.append(f"stopped at --max-steps {args.max_steps}; {len(queue)} URLs not fetched")
    if not chain_started:
        notes.append("no probe was intercepted: already authorized, no portal, or not joined")

    env = {
        "tool": "tools/survey/collect.py collect",
        "time_utc": stamp,
        "ssid": ssid,
        "ssid_reported_by_windows": state["ssid"],
        "ssid_note": state["ssid_note"],
        "visible_ssids_matching": sorted(set(state["visible"])),
        "windows": platform.platform(),
        "wifi_adapter": {k: wifi[k] for k in ("name", "description", "ifindex")} if wifi else None,
        "bound_to_wifi": wifi is not None,
        "other_adapters_up": sorted({str(a.get("media")) for a in state["adapters"]
                                     if a.get("status") == "Up" and a is not wifi}),
        "dns": "system resolver (not bound to Wi-Fi)",
        "user_agent": USER_AGENT,
        "notes": notes,
    }
    write_summary(out, env, [summarise_step(s) for s in steps], guard)
    print(f"\nraw (local only): {raw}\nsummary: {out / 'summary.md'}")
    if guard.hits:
        print(f"note: {guard.hits} occurrences of this PC's own MAC/IP were replaced in the summary")
    print("next: press the portal button in the browser with developer tools open, save the HAR into raw/, then run:\n"
          f"  python {Path(__file__).name} har \"{raw / 'portal.har'}\"")
    return 0


def summarise_step(s):
    out = {"n": s["n"], "reason": s["reason"], "from": s["from"], "method": s["method"], "url": mask_url(s["url"])}
    if "error" in s:
        out["error"] = mask_text(s["error"])
        return out
    out.update(status=s["status"], ms=s["ms"], bytes=s["bytes"], sha256=s["sha256"],
               content_type=s["content_type"], header_names=[k for k, _ in s["headers"]],
               set_cookie_names=[n for n in s["set_cookies"] if n])
    for k in ("intercepted", "text_chars"):
        if k in s:
            out[k] = s[k]
    if s.get("location"):
        out["location"] = mask_url(s["location"])
    p = s.get("page")
    if p:
        out["title"] = mask_text(p["title"])
        out["forms"] = [dict(f, fields=[{k: v for k, v in fld.items() if v not in (None, "")} for fld in f["fields"]])
                        for f in p["forms"]]
        out["onload_submit"] = p.get("onload_submit", False)
        out["terms_links"] = [{"text": mask_text(t), "url": mask_url(u)} for t, u in p["terms"]]
        out["links"] = [{"text": mask_text(t), "url": mask_url(u) if not u.lower().startswith("javascript:") else "javascript:"}
                        for t, u in p["links"][:MAX_LINKS_LISTED]]
        out["scripts"] = [mask_url(u) for u in p["scripts"]]
        out["frames"] = [mask_url(u) for u in p["frames"]]
        out["script_endpoints"] = [mask_url(u) for u in p["endpoints"]]
        out["document_cookie_names"] = p["js_cookies"]
    return out


def write_summary(out_dir, env, steps, guard):
    data = {"environment": env, "steps": steps}
    text = guard.apply(json.dumps(data, ensure_ascii=False, indent=2))
    (out_dir / "summary.json").write_text(text + "\n", encoding="utf-8")
    data = json.loads(text)
    md = guard.apply(render_md(data))
    (out_dir / "summary.md").write_text(md, encoding="utf-8")


def render_md(data):
    env, steps = data["environment"], data["steps"]
    lines = ["# Portal survey (masked)", "",
             "Query values, form values and cookie values are masked; MAC and IPv4 patterns are replaced. "
             "Review before sharing. The raw folder is not part of this summary.", "",
             "## Environment", ""]
    for k, v in env.items():
        lines.append(f"- **{k}**: {json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}")
    lines += ["", "## Requests", "", "| # | why | from | method | url | status | type | bytes | ms |", "|---|---|---|---|---|---|---|---|---|"]
    for s in steps:
        status = s.get("status", s.get("error", ""))
        lines.append(f"| {s['n']} | {s['reason']} | {s.get('from') or ''} | {s['method']} | `{s['url']}` | {status} | "
                     f"{s.get('content_type', '')} | {s.get('bytes', '')} | {s.get('ms', '')} |")
    for s in steps:
        if "error" in s:
            continue
        lines += ["", f"### {s['n']}. {s['method']} `{s['url']}`", ""]
        if "intercepted" in s:
            lines.append(f"- intercepted: {s['intercepted']}")
        lines.append(f"- status {s['status']}, {s['bytes']} bytes, sha256 `{s['sha256'][:16]}…`")
        lines.append(f"- response headers (order): {', '.join(s['header_names'])}")
        if s["set_cookie_names"]:
            lines.append(f"- Set-Cookie names: {', '.join(s['set_cookie_names'])}")
        if s.get("location"):
            lines.append(f"- Location: `{s['location']}`")
        if s.get("title"):
            lines.append(f"- title: {s['title']}")
        if s.get("document_cookie_names"):
            lines.append(f"- document.cookie names: {', '.join(s['document_cookie_names'])}")
        if s.get("onload_submit"):
            lines.append("- page calls form.submit() (auto-submit; not followed)")
        for f in s.get("forms", []):
            lines.append(f"- form `{f.get('name') or ''}` {f['method'].upper()} `{f['action']}` (not submitted)")
            for fld in f["fields"]:
                lines.append(f"  - {fld.get('tag')} name=`{fld.get('name', '')}` type=`{fld.get('type', '')}` value=`{fld.get('value', '')}`")
        for t in s.get("terms_links", []):
            lines.append(f"- terms/privacy link: {t['text']} → `{t['url']}`")
        for u in s.get("script_endpoints", []):
            lines.append(f"- script endpoint (not called): `{u}`")
        for u in s.get("frames", []):
            lines.append(f"- frame: `{u}`")
        if s.get("links"):
            lines.append(f"- links ({len(s['links'])} listed): " + "; ".join(f"{l['text'] or '(no text)'} → `{l['url']}`" for l in s["links"]))
        if "text_chars" in s:
            lines.append(f"- visible text: {s['text_chars']} characters (full page in raw/)")
    lines += ["", "## Next", "",
              "1. In the browser, open developer tools (F12) → Network, tick Preserve log.",
              "2. Load any http:// page, read the portal screen, copy its terms and privacy text and links.",
              "3. Press the portal button yourself only if you agree to its terms.",
              "4. Save all as HAR into raw/, then run `python collect.py har <file.har>`.",
              "5. Write `docs/portals/<name>.md` from the summaries. Never commit raw/ or the HAR.", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- har

SKIP_TYPES = {"image", "font", "stylesheet", "media", "manifest", "ping"}


def har(args):
    path = Path(args.har)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    entries = data.get("log", {}).get("entries", [])
    state = windows_state() if os.name == "nt" else {"macs": [], "ips": []}
    guard = LocalGuard(state["macs"], state["ips"])
    steps, t0 = [], None
    for e in entries:
        req, res = e.get("request", {}), e.get("response", {})
        rtype = e.get("_resourceType") or ""
        mime = (res.get("content") or {}).get("mimeType") or ""
        if not args.all and (rtype in SKIP_TYPES or re.match(r"(image|font)/|text/css", mime)):
            continue
        started = e.get("startedDateTime")
        try:
            ts = datetime.datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
        except (AttributeError, ValueError):
            ts = None
        if ts is not None and t0 is None:
            t0 = ts
        step = {"n": len(steps) + 1, "t_ms": int((ts - t0) * 1000) if ts is not None and t0 is not None else None,
                "type": rtype, "initiator": (e.get("_initiator") or {}).get("type"),
                "method": req.get("method"), "url": mask_url(req.get("url")), "http": req.get("httpVersion"),
                "request_header_names": [h.get("name") for h in req.get("headers", [])],
                "request_cookie_names": [c.get("name") for c in req.get("cookies", [])],
                "status": res.get("status"), "response_header_names": [h.get("name") for h in res.get("headers", [])],
                "set_cookie_names": [c.get("name") for c in res.get("cookies", [])],
                "location": mask_url(res.get("redirectURL")) or None, "mime": mime,
                "response_bytes": (res.get("content") or {}).get("size")}
        post = req.get("postData")
        if post:
            fields = post.get("params")
            if not fields and "x-www-form-urlencoded" in (post.get("mimeType") or ""):
                fields = [{"name": k, "value": v} for k, v in parse_qsl(post.get("text") or "", keep_blank_values=True)]
            step["post"] = {"mime": post.get("mimeType"), "bytes": len(post.get("text") or ""),
                            "fields": [{"name": f.get("name"), "value": masked_value(f.get("value"))} for f in fields or []]}
        steps.append(step)
    summary = {"environment": {"tool": "tools/survey/collect.py har", "har": path.name, "entries_total": len(entries),
                               "entries_listed": len(steps), "skipped_types": [] if args.all else sorted(SKIP_TYPES)},
               "steps": steps}
    text = guard.apply(mask_text(json.dumps(summary, ensure_ascii=False, indent=2)))
    out_json = path.with_suffix(".summary.json")
    out_json.write_text(text + "\n", encoding="utf-8")
    summary = json.loads(text)
    lines = ["# HAR summary (masked)", "", f"From `{path.name}`: {len(steps)} of {len(entries)} entries.", "",
             "| # | t ms | type | method | url | status | post fields | set-cookie |", "|---|---|---|---|---|---|---|---|"]
    for s in summary["steps"]:
        pf = ", ".join(f["name"] for f in s.get("post", {}).get("fields", []))
        lines.append(f"| {s['n']} | {s['t_ms']} | {s['type']} | {s['method']} | `{s['url']}` | {s['status']} | {pf} | {', '.join(s['set_cookie_names'])} |")
    for s in summary["steps"]:
        lines += ["", f"### {s['n']}. {s['method']} `{s['url']}` → {s['status']}", "",
                  f"- request headers (order): {', '.join(s['request_header_names'])}",
                  f"- request cookies: {', '.join(s['request_cookie_names']) or '-'}",
                  f"- response headers (order): {', '.join(s['response_header_names'])}"]
        if s.get("location"):
            lines.append(f"- Location: `{s['location']}`")
        if s.get("post"):
            lines.append(f"- body {s['post']['mime']}, {s['post']['bytes']} bytes: "
                         + ", ".join(f"`{f['name']}`={f['value']}" for f in s["post"]["fields"]))
    out_md = path.with_suffix(".summary.md")
    out_md.write_text(guard.apply("\n".join(lines) + "\n"), encoding="utf-8")
    print(f"summary: {out_md}\n         {out_json}")
    print("the HAR itself holds MAC, IP and cookie values: keep it local, never commit it")
    return 0


# ---------------------------------------------------------------- main

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("collect", help="probe and record the portal pages (GET only)")
    c.add_argument("--ssid", help="SSID to record when Windows does not report it (location access off)")
    c.add_argument("--out", default=str(DEFAULT_OUT), help=f"output root (default {DEFAULT_OUT})")
    c.add_argument("--ifindex", type=int, help="Wi-Fi interface index, when several are up")
    c.add_argument("--max-steps", type=int, default=MAX_STEPS, help=f"request limit (default {MAX_STEPS})")
    c.add_argument("--probe", action="append", help=argparse.SUPPRESS)  # tests only
    c.add_argument("--resolve", action="append", metavar="HOST=ADDR:PORT", help=argparse.SUPPRESS)  # tests only
    c.add_argument("--no-bind", action="store_true", help=argparse.SUPPRESS)  # tests only: loopback mock
    h = sub.add_parser("har", help="summarise a HAR saved from the browser, masked")
    h.add_argument("har")
    h.add_argument("--all", action="store_true", help="also list images, fonts, stylesheets")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        return collect(args) if args.command == "collect" else har(args)
    except Refused as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
