"""The agent: Wlan notifications in, portal flow out. Single threaded apart from the Wlan callback thread,
which only appends to a queue and signals an event.
"""

import collections

from . import portal, text, winapi
from .logger import log, mono_ms

RESOURCES_AFTER_MS = 60_000.0
NCSI_WATCH_MS = 120_000.0
NCSI_POLL_MS = 250.0


class Change:
    __slots__ = ("kind", "guid", "ssid", "notify_ms")

    def __init__(self, kind, guid, ssid, notify_ms):
        self.kind = kind          # "connected" or "disconnected"
        self.guid = guid          # 16 raw bytes of the interface GUID
        self.ssid = ssid          # SSID bytes from the notification (may be empty)
        self.notify_ms = notify_ms


class Agent:
    def __init__(self, wlan):
        self.wlan = wlan
        self.queue = collections.deque()
        self.wake = winapi.create_event()
        self.settled = set()
        self.connectivity = None
        self.watch_until = 0.0
        self.watch_next = 0.0
        self.last_state = None

    # ---- called from any thread
    def post(self, kind, guid, ssid, notify_ms=None):
        self.queue.append(Change(kind, guid, ssid, mono_ms() if notify_ms is None else notify_ms))
        winapi.set_event(self.wake)

    # ---- main thread
    def drain(self):
        """Handle every queued change; returns the (result, attempts) of the last join handled, or None."""
        last = None
        while self.queue:
            handled = self.on_change(self.queue.popleft())
            if handled is not None:
                last = handled
        return last

    def on_change(self, change):
        if change.kind == "disconnected":
            self.settled.discard(change.guid)
            return None
        ssid = change.ssid or self.wlan.current_ssid(change.guid)
        portal_id = text.SSIDS.get(ssid)
        if portal_id is None or change.guid in self.settled:
            return None
        ifindex = self.wlan.interface_index(change.guid)
        if not ifindex:
            return None
        guid = change.guid

        def claimed():
            return self.wlan.current_ssid(guid) == ssid

        settled, result, attempts = portal.handle(ifindex, ssid, portal_id, claimed, change.notify_ms)
        if settled:
            self.settled.add(guid)
        self.watch_connectivity()
        return result, attempts

    def scan(self):
        """Joins that already exist when the agent starts."""
        for guid in self.wlan.interfaces():
            ssid = self.wlan.current_ssid(guid)
            if ssid:
                self.post("connected", guid, ssid, mono_ms())

    def watch_connectivity(self):
        self.watch_until = mono_ms() + NCSI_WATCH_MS
        self.watch_next = 0.0
        self.last_state = None

    def poll_connectivity(self):
        try:
            if self.connectivity is None:
                self.connectivity = winapi.Connectivity()
            state = self.connectivity.state()
        except OSError:
            self.watch_until = 0.0
            return
        if state != self.last_state:
            self.last_state = state
            log.write("ncsi", state=state)

    def loop(self, stop):
        resources_due = RESOURCES_AFTER_MS
        while True:
            now = mono_ms()
            due = []
            if resources_due is not None:
                due.append(resources_due)
            if self.watch_until > now:
                due.append(self.watch_next)
            timeout = int(max(0.0, min(due) - now)) + 1 if due else winapi.INFINITE
            woke = winapi.wait_any([stop, self.wake], timeout)
            if woke == 0 or woke == winapi.INFINITE:
                return "stop requested" if woke == 0 else "wait failed"
            self.drain()
            now = mono_ms()
            if resources_due is not None and now >= resources_due:
                log.resources()
                resources_due = None
            if self.watch_until > now and now >= self.watch_next:
                self.poll_connectivity()
                self.watch_next = mono_ms() + NCSI_POLL_MS

    def close(self):
        if self.connectivity is not None:
            self.connectivity.close()
        winapi.close_handle(self.wake)


def run():
    """The agent process (`run`). Returns the exit code."""
    winapi.free_console()
    mutex = winapi.acquire_agent()
    if mutex is None:
        return 0  # one agent per user
    stop = winapi.create_stop_event()
    log.write("started", os_build=winapi.os_build())
    agent = Agent(None)
    try:
        agent.wlan = winapi.Wlan.open(agent.post)
    except OSError:
        log.write("stopped", reason="cannot open the Wlan client")
        return 1
    reason = "stop requested"
    code = 0
    try:
        agent.scan()
        reason = agent.loop(stop)
    except Exception as error:
        reason = "internal error (%s)" % type(error).__name__
        code = 1
    finally:
        agent.wlan.close()
        agent.close()
        log.write("stopped", reason=reason)
        winapi.close_handle(stop)
        winapi.close_handle(mutex)
    return code
