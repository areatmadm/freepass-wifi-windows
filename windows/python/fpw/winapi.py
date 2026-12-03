"""Win32 through ctypes: Wlan notifications, interface index, named mutex and event, process numbers,
connectivity state (INetworkListManager), autostart (HKCU Run), opening the default browser.

DLLs and functions are bound on first use, so `status` loads only kernel32 and winreg.
"""

import ctypes
import struct
import sys
from ctypes import wintypes as wt

MUTEX_NAME = "Local\\freepass-wifi"
STOP_NAME = "Local\\freepass-wifi-stop"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "freepass-wifi"

INFINITE = 0xFFFFFFFF
WAIT_TIMEOUT = 0x102
ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000
EVENT_MODIFY_STATE = 0x0002

_dlls = {}
_fns = {}


def _fn(dll, name, restype, *argtypes):
    key = (dll, name)
    func = _fns.get(key)
    if func is None:
        lib = _dlls.get(dll)
        if lib is None:
            lib = _dlls[dll] = ctypes.WinDLL(dll, use_last_error=True)
        func = getattr(lib, name)
        func.restype = restype
        func.argtypes = argtypes
        _fns[key] = func
    return func


def _k32(name, restype, *argtypes):
    return _fn("kernel32", name, restype, *argtypes)


# ---------------------------------------------------------------- handles, mutex, events

def close_handle(handle):
    if handle:
        _k32("CloseHandle", wt.BOOL, wt.HANDLE)(handle)


def create_event(name=None, manual=False):
    return _k32("CreateEventW", wt.HANDLE, wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR)(None, manual, False, name) or None


def set_event(handle):
    return bool(_k32("SetEvent", wt.BOOL, wt.HANDLE)(handle))


def reset_event(handle):
    return bool(_k32("ResetEvent", wt.BOOL, wt.HANDLE)(handle))


def wait_any(handles, timeout_ms):
    """Index of the signalled handle, WAIT_TIMEOUT, or INFINITE (0xFFFFFFFF) on failure."""
    array = (wt.HANDLE * len(handles))(*handles)
    return _k32("WaitForMultipleObjects", wt.DWORD, wt.DWORD, ctypes.POINTER(wt.HANDLE), wt.BOOL, wt.DWORD)(
        len(handles), array, False, timeout_ms)


def acquire_agent():
    """The per-user agent mutex, or None when another agent holds it."""
    handle = _k32("CreateMutexW", wt.HANDLE, wt.LPVOID, wt.BOOL, wt.LPCWSTR)(None, False, MUTEX_NAME)
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        close_handle(handle)
        return None
    return handle


def agent_running():
    """True when some process holds the agent mutex. Opens it read-only; never creates it."""
    handle = _k32("OpenMutexW", wt.HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR)(SYNCHRONIZE, False, MUTEX_NAME)
    if not handle:
        return False
    close_handle(handle)
    return True


def create_stop_event():
    handle = create_event(STOP_NAME, True)
    if handle:
        reset_event(handle)  # a stale signal from a previous agent must not stop this one
    return handle


def signal_stop():
    handle = _k32("OpenEventW", wt.HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR)(EVENT_MODIFY_STATE, False, STOP_NAME)
    if not handle:
        return False
    try:
        return set_event(handle)
    finally:
        close_handle(handle)


def free_console():
    _k32("FreeConsole", wt.BOOL)()


def open_url(url):
    """Open `url` in the default browser. True when the shell accepted it."""
    result = _fn("shell32", "ShellExecuteW", ctypes.c_void_p, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR,
                 ctypes.c_int)(None, "open", url, None, None, 1)
    return (result or 0) > 32


def os_build():
    v = sys.getwindowsversion()
    return "%d.%d.%d" % (v.major, v.minor, v.build)


# ---------------------------------------------------------------- process numbers

class _Counters(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def process_stats():
    """(working set KB, cpu ms kernel+user, handle count) of this process."""
    me = _k32("GetCurrentProcess", wt.HANDLE)()
    counters = _Counters()
    counters.cb = ctypes.sizeof(counters)
    _k32("K32GetProcessMemoryInfo", wt.BOOL, wt.HANDLE, ctypes.POINTER(_Counters), wt.DWORD)(
        me, ctypes.byref(counters), counters.cb)
    created, exited, kernel, user = (wt.FILETIME() for _ in range(4))
    _k32("GetProcessTimes", wt.BOOL, wt.HANDLE, *(ctypes.POINTER(wt.FILETIME),) * 4)(
        me, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user))
    handles = wt.DWORD()
    _k32("GetProcessHandleCount", wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))(me, ctypes.byref(handles))

    def ms(ft):
        return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 10000.0

    return counters.WorkingSetSize // 1024, ms(kernel) + ms(user), handles.value


# ---------------------------------------------------------------- Wlan

WLAN_NOTIFICATION_SOURCE_ACM = 8
ACM_CONNECTION_COMPLETE = 10
ACM_DISCONNECTED = 21
WLAN_INTF_OPCODE_CURRENT_CONNECTION = 7
INTERFACE_STATE_CONNECTED = 1


class _Notification(ctypes.Structure):
    _fields_ = [("source", wt.DWORD), ("code", wt.DWORD), ("guid", ctypes.c_ubyte * 16),
                ("size", wt.DWORD), ("data", ctypes.c_void_p)]


_NOTIFY = ctypes.WINFUNCTYPE(None, ctypes.POINTER(_Notification), ctypes.c_void_p)


class Wlan:
    """A Wlan client handle with an ACM notification subscription.

    `sink(kind, guid, ssid)` is called on a Wlan thread (kind "connected" or "disconnected"; ssid is the
    notified SSID bytes, possibly empty). The ctypes callback object lives on the instance for as long
    as the registration does: the native side holds only a bare function pointer, so a collected callback
    would crash the process on the next notification.
    """

    def __init__(self, handle, sink):
        self.handle = handle
        self.sink = sink
        self._callback = _NOTIFY(self._notify) if sink else None
        self._closed = False

    @classmethod
    def open(cls, sink=None):
        """Raises OSError when the Wlan service is not available."""
        negotiated = wt.DWORD()
        handle = wt.HANDLE()
        rc = _fn("wlanapi", "WlanOpenHandle", wt.DWORD, wt.DWORD, wt.LPVOID, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.HANDLE))(
            2, None, ctypes.byref(negotiated), ctypes.byref(handle))
        if rc != 0:
            raise OSError(rc, "WlanOpenHandle failed")
        wlan = cls(handle.value, sink)
        if sink:
            previous = wt.DWORD()
            rc = _fn("wlanapi", "WlanRegisterNotification", wt.DWORD, wt.HANDLE, wt.DWORD, wt.BOOL, _NOTIFY, wt.LPVOID, wt.LPVOID,
                     ctypes.POINTER(wt.DWORD))(handle.value, WLAN_NOTIFICATION_SOURCE_ACM, False, wlan._callback, None, None,
                                               ctypes.byref(previous))
            if rc != 0:
                wlan.close()
                raise OSError(rc, "WlanRegisterNotification failed")
        return wlan

    def _notify(self, data, _context):
        # Runs on a Wlan thread. Only reads the notification and hands it over; never raises.
        try:
            note = data.contents
            if note.source != WLAN_NOTIFICATION_SOURCE_ACM:
                return
            guid = bytes(note.guid)
            if note.code == ACM_DISCONNECTED:
                self.sink("disconnected", guid, b"")
            elif note.code == ACM_CONNECTION_COMPLETE and note.data and note.size >= 564:
                raw = ctypes.string_at(note.data, 564)
                reason = struct.unpack_from("<I", raw, 560)[0]
                length = min(struct.unpack_from("<I", raw, 516)[0], 32)
                if reason == 0:
                    self.sink("connected", guid, raw[520:520 + length])
        except Exception:
            pass

    def interfaces(self):
        """GUIDs (16 raw bytes) of the Wlan interfaces."""
        listing = ctypes.c_void_p()
        rc = _fn("wlanapi", "WlanEnumInterfaces", wt.DWORD, wt.HANDLE, wt.LPVOID, ctypes.POINTER(ctypes.c_void_p))(
            self.handle, None, ctypes.byref(listing))
        if rc != 0 or not listing.value:
            return []
        try:
            count = struct.unpack("<I", ctypes.string_at(listing.value, 4))[0]
            return [ctypes.string_at(listing.value + 8 + i * 532, 16) for i in range(count)]
        finally:
            _fn("wlanapi", "WlanFreeMemory", None, ctypes.c_void_p)(listing)

    def current_ssid(self, guid):
        """SSID bytes of the current connection of an interface, or None (not connected, or not readable)."""
        size = wt.DWORD()
        data = ctypes.c_void_p()
        rc = _fn("wlanapi", "WlanQueryInterface", wt.DWORD, wt.HANDLE, ctypes.c_char_p, ctypes.c_int, wt.LPVOID,
                 ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_void_p), wt.LPVOID)(
            self.handle, guid, WLAN_INTF_OPCODE_CURRENT_CONNECTION, None, ctypes.byref(size), ctypes.byref(data), None)
        if rc != 0 or not data.value:
            return None
        try:
            if size.value < 556:
                return None
            raw = ctypes.string_at(data.value, 556)
            if struct.unpack_from("<I", raw, 0)[0] != INTERFACE_STATE_CONNECTED:
                return None
            length = min(struct.unpack_from("<I", raw, 520)[0], 32)
            return raw[524:524 + length] or None
        finally:
            _fn("wlanapi", "WlanFreeMemory", None, ctypes.c_void_p)(data)

    def interface_index(self, guid):
        """IPv4 interface index for IP_UNICAST_IF, or 0."""
        luid = ctypes.c_uint64()
        if _fn("iphlpapi", "ConvertInterfaceGuidToLuid", wt.DWORD, ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint64))(
                guid, ctypes.byref(luid)) != 0:
            return 0
        index = ctypes.c_uint32()
        if _fn("iphlpapi", "ConvertInterfaceLuidToIndex", wt.DWORD, ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint32))(
                ctypes.byref(luid), ctypes.byref(index)) != 0:
            return 0
        return index.value

    def close(self):
        # WlanCloseHandle waits for running callbacks: never call this from inside one.
        if self._closed:
            return
        self._closed = True
        try:
            if self._callback is not None:
                # Same binding (and argtypes) as in open(); a null callback removes the subscription.
                _fn("wlanapi", "WlanRegisterNotification", wt.DWORD, wt.HANDLE, wt.DWORD, wt.BOOL, _NOTIFY, wt.LPVOID, wt.LPVOID,
                    ctypes.POINTER(wt.DWORD))(self.handle, 0, False, _NOTIFY(), None, None, None)
        finally:
            _fn("wlanapi", "WlanCloseHandle", wt.DWORD, wt.HANDLE, wt.LPVOID)(self.handle, None)


# ---------------------------------------------------------------- connectivity (INetworkListManager)

def _guid(text):
    parts = text.split("-")
    return struct.pack("<IHH", int(parts[0], 16), int(parts[1], 16), int(parts[2], 16)) + bytes.fromhex(parts[3] + parts[4])


class Connectivity:
    """INetworkListManager::GetConnectivity, called through the vtable (no comtypes). Main thread only."""

    def __init__(self):
        _fn("ole32", "CoInitializeEx", ctypes.c_long, wt.LPVOID, wt.DWORD)(None, 0)  # S_OK, S_FALSE and a mode clash are fine
        self.pointer = ctypes.c_void_p()
        clsid = _guid("DCB00C01-570F-4A9B-8D69-199FDBA5723B")
        iid = _guid("DCB00000-570F-4A9B-8D69-199FDBA5723B")
        rc = _fn("ole32", "CoCreateInstance", ctypes.c_long, ctypes.c_char_p, wt.LPVOID, wt.DWORD, ctypes.c_char_p,
                 ctypes.POINTER(ctypes.c_void_p))(clsid, None, 0x17, iid, ctypes.byref(self.pointer))
        if rc != 0 or not self.pointer.value:
            raise OSError(rc, "INetworkListManager is not available")
        table = ctypes.cast(ctypes.cast(self.pointer, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        self._get = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32))(table[13])
        self._release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])

    def state(self):
        value = ctypes.c_int32()
        if self._get(self.pointer, ctypes.byref(value)) != 0:
            return "unavailable"
        v = value.value
        if v & 0x440:
            return "internet"
        if v & 0x220:
            return "local"
        if v & 0x110:
            return "subnet"
        return "disconnected"

    def close(self):
        if self.pointer.value:
            self._release(self.pointer)
            self.pointer = ctypes.c_void_p()


# ---------------------------------------------------------------- autostart (HKCU Run)

def autostart_registered():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
        return True
    except FileNotFoundError:
        return False


def autostart_set(command):
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, command)


def autostart_clear():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_VALUE)
    except FileNotFoundError:
        pass
