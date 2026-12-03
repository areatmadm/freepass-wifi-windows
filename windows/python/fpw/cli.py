"""Commands: on, off, status and the hidden run."""

import os
import sys
import time

USAGE = """usage: freepass-wifi {on,off,status}

  on      start sending the portal consent on each join
  off     stop sending it
  status  show whether it is on"""

STOP_WAIT = 10.0  # seconds to wait for a running agent to end, or for a new one to appear


def fail(message):
    sys.stderr.write("error: %s\n" % message)
    return 1


def autostart_command():
    """The HKCU Run value. Shipped as a PyInstaller exe: the exe itself ("<exe>" run). Running from the source
    tree (development): pythonw.exe (no console window) with -I and the absolute path of the entry script."""
    if getattr(sys, "frozen", False):
        return '"%s" run' % sys.executable
    interpreter = sys.executable
    windowless = os.path.join(os.path.dirname(interpreter), "pythonw.exe")
    if os.path.exists(windowless):
        interpreter = windowless
    entry = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "freepass_wifi.py")
    return '"%s" -I "%s" run' % (interpreter, entry)


def report():
    from . import winapi

    try:
        registered = winapi.autostart_registered()
        running = winapi.agent_running()
    except OSError:
        return fail("cannot read the state")
    if running:
        print("freepass-wifi is on")
    elif registered:
        print("freepass-wifi is on but not running")
    else:
        print("freepass-wifi is off")
    return 0


def wait_until(condition):
    deadline = time.perf_counter() + STOP_WAIT
    while time.perf_counter() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return condition()


def stop_agent():
    """Ends a running agent through its stop event. False when it does not end in time."""
    from . import winapi

    if not winapi.agent_running():
        return True
    if not winapi.signal_stop():
        return False
    return wait_until(lambda: not winapi.agent_running())


def command_on():
    from . import winapi

    try:
        winapi.autostart_set(autostart_command())
    except OSError:
        return fail("cannot register autostart")
    if not stop_agent():
        return fail("cannot stop the agent")
    import subprocess

    command = autostart_command()
    try:
        # No console, own process group, not tied to this console's lifetime.
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x00000008 | 0x00000200, close_fds=True)
    except OSError:
        return fail("cannot start the agent")
    if not wait_until(winapi.agent_running):
        return fail("cannot start the agent")
    return report()


def command_off():
    from . import winapi

    if not stop_agent():
        return fail("cannot stop the agent")
    try:
        winapi.autostart_clear()
    except OSError:
        return fail("cannot remove autostart")
    return report()


def command_run():
    from . import agent

    return agent.run()


def main(argv):
    if argv == ["on"]:
        return command_on()
    if argv == ["off"]:
        return command_off()
    if argv == ["status"]:
        return report()
    if argv == ["run"]:
        return command_run()
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    sys.stderr.write(USAGE + "\n")
    return 2
