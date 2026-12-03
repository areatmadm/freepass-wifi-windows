"""The KT_starbucks portal flow (Swift process/authenticate/handle) with its log events."""

import time

from . import text, wire
from .logger import log, mono_ms, ms3, new_id

OPEN_WAIT = 30.0     # seconds to wait for the direct probe to succeed after the consent
RETRY_WINDOW = 10.0  # seconds during which a network failure is retried, one second apart

# Called with the probe URL when the portal has to be shown to the user. The shipped program sets it to
# opening the default browser (see open_portal); the loopback harness of the test build replaces it.
browser = None

_perf = time.perf_counter


def open_portal():
    global browser
    if browser is None:
        from . import winapi

        browser = winapi.open_url
    browser(text.PROBE_URL)


class Result:
    __slots__ = ("ok", "result", "step", "code", "auth_ms", "open_ms")

    def __init__(self, ok, result, step=None, code=None, auth_ms=None, open_ms=None):
        self.ok = ok
        self.result = result
        self.step = step
        self.code = code
        self.auth_ms = auth_ms
        self.open_ms = open_ms


class Trace:
    """Request events of one join. seq counts up across retry attempts and includes failed requests."""

    def __init__(self, join):
        self.join = join
        self.seq = 0

    def request(self, method, url, status, nbytes, dns_ms, connect_ms, ttfb_ms, total_ms):
        self.seq += 1
        log.write("request", self.join, seq=self.seq, method=method, url=text.masked(url), status=status, bytes=nbytes,
                  dns_ms=ms3(dns_ms), connect_ms=ms3(connect_ms), ttfb_ms=ms3(ttfb_ms), total_ms=ms3(total_ms))

    def failed(self, method, url, stage, reason):
        self.seq += 1
        log.write("request_failed", self.join, seq=self.seq, method=method, url=text.masked(url), stage=stage, reason=reason)


# ---------------------------------------------------------------- pieces of the page flow

def hidden_form(page):
    form = text.FORM.search(page)
    if form is None:
        return None
    action = text.ACTION.search(form.group(1))
    if action is None:
        return None
    fields = []
    for name, value in text.INPUT.findall(form.group(2)):
        text.assign(fields, name, value)
    return action.group(1), fields


def consent_fields(page):
    block = text.CONSENT_BLOCK.search(page)
    if block is None:
        raise wire.Unrecognized("consent_fields")
    fields = []
    for key, value in text.CONSENT_PAIR.findall(block.group(1)):
        value = value.strip()
        if value == "device":
            text.assign(fields, key, "pc")
        elif len(value) > 1 and value[0] in "\"'" and value[-1] == value[0]:
            text.assign(fields, key, value[1:-1])
        else:
            raise wire.Unrecognized("consent_fields")
    return fields


def online(reply):
    return reply.status == 200 and "Success" in reply.text


def authenticate(session, entry, t_auth):
    """Walk entry page, branch page, consent screen and consent request. Returns a Result for the outcomes
    that need no waiting for the connection (authorized, already authorized, consent rejected)."""
    try:
        entry_page = session.request(entry).text
    except wire.Unrecognized:
        raise wire.Unrecognized("entry")
    link = text.BRANCH_LINK.search(entry_page)
    if link is None:
        raise wire.Unrecognized("branch")
    branch = link.group(1)
    page_text = session.request(branch, referer=entry).text
    form = hidden_form(page_text)
    if form is None:
        if text.WELCOME_MARK in page_text:
            return Result(True, "already authorized")
        raise wire.Unrecognized("consent_page")
    page = text.join(branch, form[0])
    try:
        screen = session.request(page, data=form[1], referer=branch).text
    except wire.Unrecognized:
        raise wire.Unrecognized("consent_page")
    consent = consent_fields(screen)
    if text.lookup(consent, "firstflag") != "starbucks":
        raise wire.Unrecognized("consent_fields")
    if "secure" in (text.lookup(consent, "ssid") or "") and not text.lookup(consent, "secure_id"):
        raise wire.Unrecognized("consent_fields")
    try:
        reply = session.request(text.join(page, text.CONSENT_PAGE), data=consent, referer=page, scripted=True)
    except wire.Network:
        # The consent request got no answer. The portal may still have taken it; wait for the connection.
        return Result(True, "authorized", auth_ms=(_perf() - t_auth) * 1000.0)
    auth_ms = (_perf() - t_auth) * 1000.0
    match = text.RESULT_CD.search(reply.text)
    code = match.group(1) if match else "unreadable"
    if code != "0000":
        return Result(False, "consent rejected", code=code, auth_ms=auth_ms)
    return Result(True, "authorized", code=code, auth_ms=auth_ms)


def probe_online(ifindex, trace):
    try:
        return online(wire.Session(ifindex, trace).request(text.PROBE_URL))
    except (wire.Network, wire.Unrecognized):
        return False


def await_open(ifindex, trace, claimed):
    """Seconds until the direct probe succeeded, or None."""
    started = _perf()
    while _perf() - started < OPEN_WAIT and claimed():
        if probe_online(ifindex, trace):
            return _perf() - started
        time.sleep(0.5)
    return None


def process(ifindex, trace, claimed):
    session = wire.Session(ifindex, trace)
    t_auth = _perf()
    reply = session.request(text.PROBE_URL)
    if online(reply):
        return Result(True, "already online")
    location = reply.header("Location")
    if not location:
        raise wire.Unrecognized("probe")
    result = authenticate(session, text.join(text.PROBE_URL, location[0]), t_auth)
    if not result.ok:
        return result
    waited = await_open(ifindex, trace, claimed)
    if waited is None:
        result.ok = False
        result.result = "network changed" if not claimed() else "authorized but still offline"
    else:
        result.open_ms = waited * 1000.0
    return result


def handle(ifindex, ssid, portal_id, claimed, notify_ms=None):
    """One join: log it, process it (retrying network failures for RETRY_WINDOW), log the outcome, open the
    portal in the browser if the connection is still closed. Returns (settled, result, attempts); settled is
    False when the network changed meanwhile (the caller must not treat the join as settled)."""
    join = new_id()
    t_join = mono_ms()
    extra = {} if notify_ms is None else {"notify_mono_ms": ms3(notify_ms)}
    log.write("joined", join, ssid=ssid.decode("ascii", "replace"), portal=portal_id, **extra)
    trace = Trace(join)
    started = _perf()
    attempts = 0
    while True:
        attempts += 1
        try:
            result = process(ifindex, trace, claimed)
        except wire.Network:
            result = Result(False, "network unreachable")
            if _perf() - started < RETRY_WINDOW:
                time.sleep(1)
                continue
        except wire.Unrecognized as error:
            result = Result(False, "unrecognized portal", step=error.step or "probe")
        break
    fields = {"ok": result.ok, "result": result.result}
    if result.result == "unrecognized portal":
        fields["step"] = result.step
    fields.update(code=result.code, attempts=attempts,
                  auth_ms=None if result.auth_ms is None else ms3(result.auth_ms),
                  open_ms=None if result.open_ms is None else ms3(result.open_ms),
                  total_ms=ms3(mono_ms() - t_join))
    log.write("outcome", join, **fields)
    settled = claimed()
    if settled and not result.ok and not probe_online(ifindex, trace):
        log.write("fallback", join, reason="%s; the connection check still fails" % result.result)
        open_portal()
    log.resources(join)
    return settled, result, attempts
