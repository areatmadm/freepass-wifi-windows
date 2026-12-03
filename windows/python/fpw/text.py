"""Portal constants, the five patterns of the Swift source, form encoding, addresses, log masking.

Constants and rules come from Sources/freepass-wifi.swift and spec/portals.md.
"""

import re

PROBE_URL = "http://captive.apple.com/hotspot-detect.html"
PORTAL_HOST = "first.wifi.olleh.com"
PORTAL_PATH = "/starbucks/"
CONSENT_PAGE = "auth_issue.php"
WELCOME_MARK = "wireless.do"
SECRET_KEYS = frozenset(("ID", "ip", "mac", "ap_mac"))
MASK = "<masked>"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)
# Exact byte match only (spec: no partial or case-insensitive match). Value: portal id of spec/portals.md.
SSIDS = {b"KT_starbucks": "kt-starbucks", b"KT_starbucks_Secure": "kt-starbucks-secure"}

BRANCH_LINK = re.compile(r"""["'](http://first\.wifi\.olleh\.com/webauth/redirection\w*\.php[^"']*)["']""")
SCRIPT_COOKIE = re.compile(r'document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)"')
FORM = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.S | re.I)
ACTION = re.compile(r'action="([^"]*)"', re.I)
INPUT = re.compile(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', re.I)
CONSENT_BLOCK = re.compile(r"data:\s*\{(.*?)\}\s*,\s*url:", re.S)
CONSENT_PAIR = re.compile(r"'(\w+)'\s*:\s*([^,\n]+)")
RESULT_CD = re.compile(r'"result_cd"\s*:\s*"(\w+)"')


# ---------------------------------------------------------------- ordered fields

def assign(fields, key, value):
    """Set `key` in a list of [key, value] pairs, keeping the position of an existing key."""
    for item in fields:
        if item[0] == key:
            item[1] = value
            return
    fields.append([key, value])


def lookup(fields, key):
    for item in fields:
        if item[0] == key:
            return item[1]
    return None


_SAFE = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-~")


def quote_plus(value):
    out = []
    for byte in value.encode("utf-8"):
        if byte in _SAFE:
            out.append(chr(byte))
        elif byte == 0x20:
            out.append("+")
        else:
            out.append("%%%02X" % byte)
    return "".join(out)


def urlencode(fields):
    return "&".join("%s=%s" % (quote_plus(k), quote_plus(v)) for k, v in fields)


# ---------------------------------------------------------------- addresses

class Address:
    """scheme://host/path?query, split the way the Swift Address does (no port handling, fragment dropped)."""

    __slots__ = ("scheme", "host", "path", "query")

    def __init__(self, url):
        self.scheme = self.host = self.path = self.query = ""
        rest = url
        sep = rest.find("://")
        if sep >= 0 and not any(c in "/?#" for c in rest[:sep]):
            self.scheme = rest[:sep].lower()
            rest = rest[sep + 3:]
            end = len(rest)
            for i, c in enumerate(rest):
                if c in "/?#":
                    end = i
                    break
            self.host = rest[:end]
            rest = rest[end:]
        hash_at = rest.find("#")
        if hash_at >= 0:
            rest = rest[:hash_at]
        mark = rest.find("?")
        if mark >= 0:
            self.query = rest[mark + 1:]
            rest = rest[:mark]
        self.path = rest

    @property
    def root(self):
        return "%s://%s" % (self.scheme, self.host)

    def __str__(self):
        return self.root + self.path + ("?" + self.query if self.query else "")


def join(base, reference):
    if Address(reference).scheme:
        return reference
    origin = Address(base)
    if reference.startswith("/"):
        return origin.root + reference
    cut = origin.path.rfind("/")
    directory = origin.path[:cut + 1] if cut >= 0 else "/"
    return origin.root + directory + reference


def in_portal(target):
    """Data may only be sent to http://first.wifi.olleh.com/starbucks/..."""
    if not isinstance(target, Address):
        target = Address(target)
    return target.scheme == "http" and target.host.lower() == PORTAL_HOST and target.path.startswith(PORTAL_PATH)


def masked(url):
    """URL for the log: ID, ip, mac, ap_mac values replaced (empty ones too), printable ASCII only, bounded."""
    target = Address(url)
    pairs = []
    for pair in target.query.split("&"):
        if not pair:
            continue
        key, eq, _ = pair.partition("=")
        pairs.append("%s=%s" % (key, MASK) if eq and key in SECRET_KEYS else pair)
    target.query = "&".join(pairs)
    out = []
    for byte in str(target).encode("utf-8"):
        out.append(chr(byte) if 0x21 <= byte <= 0x7E else "%%%02X" % byte)
    line = "".join(out)
    if len(line) > 2000:
        line = line[:2000]
        cut = max(line.rfind("&"), line.rfind("?"))
        if cut > 0:
            line = line[:cut]  # drop the partial pair, never leave a half-masked value
    return line
