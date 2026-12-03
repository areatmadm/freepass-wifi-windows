"""Test-only entry points. This module is built into the test exe only; the shipped build never imports it
(build.ps1 excludes it and check-release.py proves it is absent).

  scenario <portal-id> [--log <path>]   one join against the loopback mock (FREEPASS_TEST_MAP), through the same
                                        queue -> Agent.on_change -> portal.handle path as a real Wlan notification
  wlan-info                             Wlan interfaces and whether each is connected (read only)
  ncsi-state                            INetworkListManager connectivity as the agent classifies it (read only)
  logpath                               where the log goes
  logfill <path> <lines>                write lines to a log path (rotation check)
  idle <seconds> [--log <path>]         Wlan client + notification subscription, nothing handled; then one resources event
  agent-selftest <portal-id> [--log <path>]
                                        the agent's real event loop (wait, queue, settled, connectivity polling) on a fake
                                        Wlan client and a throw-away stop event; connected, connected again (ignored),
                                        disconnected, connected: two joins expected
  ipc-selftest                          mutex and stop event code on throw-away names (the real names are not touched)
  autostart-selftest                    HKCU registry code on a throw-away key (the real Run key is not touched)
"""

import os
import sys

from . import cli, portal, text, wire
from .logger import log, mono_ms

DISABLED = "disabled in the test build"


def option(args, name):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


def load_map():
    """FREEPASS_TEST_MAP=host=127.0.0.1:port,... (loopback only). Hosts missing from the map fail to resolve,
    so nothing can leave the machine."""
    spec = os.environ.get("FREEPASS_TEST_MAP")
    if spec is None:
        return None
    table = {}
    for item in spec.split(","):
        host, eq, target = item.partition("=")
        ip, colon, port = target.rpartition(":")
        if eq and colon and port.isdigit() and ip.startswith("127.") and ip.count(".") == 3:
            table[host.strip().lower()] = (ip, int(port))
    return table


def install_map(table):
    def redirect(host):
        found = table.get(host.lower())
        if found is None:
            raise wire.Network("dns", "host not in the test map")
        return found

    wire.redirect = redirect


class FakeWlan:
    """What the agent asks the Wlan client for, answered as if one interface were connected to `ssid`."""

    def __init__(self, ssid):
        self.ssid = ssid

    def current_ssid(self, guid):
        return self.ssid

    def interface_index(self, guid):
        return 1  # never used for binding: loopback targets skip it


def scenario(args):
    import threading

    from . import winapi
    from .agent import Agent

    ssid = next((s for s, p in text.SSIDS.items() if args and p == args[0]), None)
    if ssid is None:
        sys.stderr.write("error: unknown portal id\n")
        return 2
    table = load_map()
    if table is None:
        sys.stderr.write("error: the map variable is not set; nothing is sent without it\n")
        return 2
    install_map(table)
    path = option(args, "--log")
    if path:
        log.set_path(path)
    portal.browser = lambda url: None  # a fallback is logged, no real browser is opened
    agent = Agent(FakeWlan(ssid))
    guid = b"freepass-test-01"
    threading.Thread(target=lambda: agent.post("connected", guid, ssid, mono_ms())).start()
    winapi.wait_any([agent.wake], 5000)
    handled = agent.drain()
    if handled is not None:
        print("%s (attempts %d)" % (handled[0].result, handled[1]))
    return 0


def agent_selftest(args):
    import threading
    import time

    from . import winapi
    from .agent import Agent

    ssid = next((s for s, p in text.SSIDS.items() if args and p == args[0]), None)
    table = load_map()
    if ssid is None or table is None:
        sys.stderr.write("error: usage: agent-selftest <portal-id> (with the map variable set)\n")
        return 2
    install_map(table)
    if option(args, "--log"):
        log.set_path(option(args, "--log"))
    portal.browser = lambda url: None
    handled = []
    real = portal.handle

    def counting(*a, **k):
        handled.append(1)
        return real(*a, **k)

    portal.handle = counting
    agent = Agent(FakeWlan(ssid))
    stop = winapi.create_event(None, True)
    guid = b"freepass-test-02"

    def feed():
        agent.post("connected", guid, ssid, mono_ms())
        time.sleep(0.6)
        agent.post("connected", guid, ssid, mono_ms())     # same connection again: settled, ignored
        time.sleep(0.2)
        agent.post("disconnected", guid, b"", mono_ms())
        agent.post("connected", guid, b"", mono_ms())      # empty notified SSID: read back from the client
        time.sleep(1.2)
        winapi.set_event(stop)

    threading.Thread(target=feed).start()
    reason = agent.loop(stop)
    agent.close()
    print("agent loop: %s; joins handled: %d" % (reason, len(handled)))
    return 0 if reason == "stop requested" and len(handled) == 2 else 1


def wlan_info():
    from . import winapi

    try:
        wlan = winapi.Wlan.open()
    except OSError as error:
        print("wlan: cannot open (error %s)" % error.errno)
        return 0
    try:
        interfaces = wlan.interfaces()
        print("wlan interfaces: %d" % len(interfaces))
        for guid in interfaces:
            ssid = wlan.current_ssid(guid)
            state = "connected, ssid is %d bytes" % len(ssid) if ssid else "not connected or ssid not readable"
            print("  ifindex %d: %s" % (wlan.interface_index(guid), state))
    finally:
        wlan.close()
    return 0


def ncsi_state():
    from . import winapi

    try:
        print(winapi.Connectivity().state())
    except OSError:
        print("unavailable")
    return 0


def logfill(args):
    if len(args) < 2 or not args[1].isdigit():
        sys.stderr.write("usage: logfill <path> <lines>\n")
        return 2
    log.set_path(args[0])
    for _ in range(int(args[1])):
        log.write("stopped", reason="rotation test")
    return 0


def idle(args):
    from . import winapi
    from .agent import Agent

    seconds = int(args[0]) if args and args[0].isdigit() else 60
    path = option(args, "--log")
    if path:
        log.set_path(path)
    agent = Agent(None)
    try:
        agent.wlan = winapi.Wlan.open(agent.post)
    except OSError:
        sys.stderr.write("error: cannot open the Wlan client\n")
        return 1
    try:
        agent.wlan.interfaces()
        end = mono_ms() + seconds * 1000.0
        while mono_ms() < end:
            winapi.wait_any([agent.wake], int(max(0.0, end - mono_ms())) + 1)
            agent.queue.clear()  # notifications are drained and ignored
        log.resources()
    finally:
        agent.wlan.close()
        agent.close()
    return 0


def ipc_selftest():
    from . import winapi

    suffix = "selftest-%d" % os.getpid()
    winapi.MUTEX_NAME = "Local\\freepass-wifi-" + suffix
    winapi.STOP_NAME = "Local\\freepass-wifi-stop-" + suffix
    checks = []
    first = winapi.acquire_agent()
    checks.append(("acquire", first is not None))
    checks.append(("running seen", winapi.agent_running()))
    second = winapi.acquire_agent()
    checks.append(("second acquire refused", second is None))
    stop = winapi.create_stop_event()
    checks.append(("not stopping before signal", winapi.wait_any([stop], 0) == winapi.WAIT_TIMEOUT))
    checks.append(("signal_stop", winapi.signal_stop()))
    checks.append(("stopping after signal", winapi.wait_any([stop], 0) == 0))
    winapi.close_handle(stop)
    winapi.close_handle(first)
    checks.append(("not running after release", not winapi.agent_running()))
    for name, ok in checks:
        print("%s: %s" % (name, "ok" if ok else "FAILED"))
    return 0 if all(ok for _, ok in checks) else 1


def autostart_selftest():
    import winreg

    from . import winapi

    winapi.RUN_KEY = r"Software\freepass-wifi-selftest\Run"
    checks = []
    command = cli.autostart_command()
    print("command: %s" % command)
    try:
        checks.append(("absent at first", not winapi.autostart_registered()))
        winapi.autostart_set(command)
        checks.append(("registered after set", winapi.autostart_registered()))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, winapi.RUN_KEY) as key:
            checks.append(("value round trip", winreg.QueryValueEx(key, winapi.RUN_VALUE)[0] == command))
        winapi.autostart_clear()
        checks.append(("absent after clear", not winapi.autostart_registered()))
        winapi.autostart_clear()
        checks.append(("clear twice is fine", True))
    finally:
        for key_path in (winapi.RUN_KEY, r"Software\freepass-wifi-selftest"):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
            except OSError:
                pass
    for name, ok in checks:
        print("%s: %s" % (name, "ok" if ok else "FAILED"))
    return 0 if all(ok for _, ok in checks) else 1


def main(argv):
    command, args = (argv[0], argv[1:]) if argv else (None, [])
    if command in ("on", "off", "run"):
        sys.stderr.write("error: %s\n" % DISABLED)
        return 1
    if command == "scenario":
        return scenario(args)
    if command == "wlan-info":
        return wlan_info()
    if command == "ncsi-state":
        return ncsi_state()
    if command == "logpath":
        from .logger import default_path

        print(log.path or default_path())
        return 0
    if command == "logfill":
        return logfill(args)
    if command == "idle":
        return idle(args)
    if command == "agent-selftest":
        return agent_selftest(args)
    if command == "ipc-selftest":
        return ipc_selftest()
    if command == "autostart-selftest":
        return autostart_selftest()
    return cli.main(argv)
