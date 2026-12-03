#include "win.h"

#include <iphlpapi.h>
#include <netlistmgr.h>
#include <objbase.h>
#include <psapi.h>
#include <shellapi.h>
#include <wlanapi.h>

#include <cstddef>

#include "log.h"

namespace win {

namespace {

const wchar_t kRunKey[] = L"Software\\Microsoft\\Windows\\CurrentVersion\\Run";
const wchar_t kRunValue[] = L"freepass-wifi";
const wchar_t kMutexName[] = L"Local\\freepass-wifi";
const wchar_t kStopName[] = L"Local\\freepass-wifi-stop";

HANDLE g_stop = nullptr;
volatile HANDLE g_wake = nullptr;

SRWLOCK g_lock = SRWLOCK_INIT;
std::vector<Change> g_changes;

}  // namespace

std::wstring widen(std::string_view text) {
    if (text.empty() || text.size() > 0x7fffffff) return std::wstring();
    int n = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    if (n <= 0) return std::wstring();
    std::wstring out(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), &out[0], n);
    return out;
}

std::string narrow(const std::wstring& text) {
    if (text.empty() || text.size() > 0x7fffffff) return std::string();
    int n = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    if (n <= 0) return std::string();
    std::string out(static_cast<size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), &out[0], n, nullptr, nullptr);
    return out;
}

// ---- time and process counters ------------------------------------------------------------------------

Utc utc_now() {
    SYSTEMTIME t;
    GetSystemTime(&t);
    return Utc{t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, t.wMilliseconds};
}

static double filetime_ms(const FILETIME& t) {
    return static_cast<double>((static_cast<uint64_t>(t.dwHighDateTime) << 32) | t.dwLowDateTime) / 10000.0;
}

Stats process_stats() {
    Stats s{0, 0, 0};
    HANDLE me = GetCurrentProcess();
    PROCESS_MEMORY_COUNTERS memory = {};
    memory.cb = sizeof memory;
    if (GetProcessMemoryInfo(me, &memory, memory.cb)) s.rss_kb = memory.WorkingSetSize / 1024;
    FILETIME created, exited, kernel, user;
    if (GetProcessTimes(me, &created, &exited, &kernel, &user)) s.cpu_ms = filetime_ms(kernel) + filetime_ms(user);
    DWORD handles = 0;
    if (GetProcessHandleCount(me, &handles)) s.handles = handles;
    return s;
}

// ---- registry ---------------------------------------------------------------------------------------------

std::string os_build() {
    wchar_t build[32] = {};
    DWORD size = sizeof build - sizeof(wchar_t);  // keeps the last character free for the terminator
    LSTATUS ok = RegGetValueW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion", L"CurrentBuildNumber", RRF_RT_REG_SZ, nullptr, build, &size);
    DWORD ubr = 0;
    DWORD ubr_size = sizeof ubr;
    LSTATUS has_ubr = RegGetValueW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion", L"UBR", RRF_RT_REG_DWORD, nullptr, &ubr, &ubr_size);
    if (ok != ERROR_SUCCESS || build[0] == 0) return "unknown";
    std::string text = narrow(build);
    if (has_ubr == ERROR_SUCCESS) text += "." + std::to_string(ubr);
    return text;
}

bool autostart_registered() {
    HKEY key;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, kRunKey, 0, KEY_READ, &key) != ERROR_SUCCESS) return false;
    bool found = RegQueryValueExW(key, kRunValue, nullptr, nullptr, nullptr, nullptr) == ERROR_SUCCESS;
    RegCloseKey(key);
    return found;
}

bool set_autostart(const std::wstring& command) {
    HKEY key;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, kRunKey, 0, KEY_WRITE, &key) != ERROR_SUCCESS) return false;
    size_t bytes = (command.size() + 1) * sizeof(wchar_t);
    bool ok = bytes <= 0xffff && RegSetValueExW(key, kRunValue, 0, REG_SZ, reinterpret_cast<const BYTE*>(command.c_str()), static_cast<DWORD>(bytes)) == ERROR_SUCCESS;
    RegCloseKey(key);
    return ok;
}

bool clear_autostart() {
    HKEY key;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, kRunKey, 0, KEY_WRITE, &key) != ERROR_SUCCESS) return true;  // no Run key: nothing registered
    LSTATUS code = RegDeleteValueW(key, kRunValue);
    RegCloseKey(key);
    return code == ERROR_SUCCESS || code == ERROR_FILE_NOT_FOUND;
}

// ---- one agent per user: mutex and stop event --------------------------------------------------------------

bool agent_running() {
    HANDLE h = OpenMutexW(SYNCHRONIZE, FALSE, kMutexName);
    if (!h) return false;
    CloseHandle(h);
    return true;
}

HANDLE acquire_agent() {
    HANDLE h = CreateMutexW(nullptr, FALSE, kMutexName);
    if (!h) return nullptr;
    if (GetLastError() == ERROR_ALREADY_EXISTS) {
        CloseHandle(h);
        return nullptr;
    }
    return h;  // stays open for the life of the process
}

void create_stop_event() {
    HANDLE e = CreateEventW(nullptr, TRUE, FALSE, kStopName);
    if (e) {
        ResetEvent(e);
        g_stop = e;
    }
}

bool signal_stop() {
    HANDLE e = OpenEventW(EVENT_MODIFY_STATE, FALSE, kStopName);
    if (!e) return false;
    bool ok = SetEvent(e) != 0;
    CloseHandle(e);
    return ok;
}

bool stopping() { return g_stop && WaitForSingleObject(g_stop, 0) == WAIT_OBJECT_0; }

bool pause(DWORD ms) {
    if (!g_stop) {
        Sleep(ms);
        return false;
    }
    return WaitForSingleObject(g_stop, ms) == WAIT_OBJECT_0;
}

std::wstring exe_path() {
    std::wstring buffer(260, L'\0');
    for (int i = 0; i < 8; ++i) {
        DWORD n = GetModuleFileNameW(nullptr, &buffer[0], static_cast<DWORD>(buffer.size()));
        if (n == 0) return std::wstring();
        if (n < buffer.size()) {
            buffer.resize(n);
            return buffer;
        }
        buffer.resize(buffer.size() * 2);
    }
    return std::wstring();
}

// ---- Wlan ------------------------------------------------------------------------------------------------

static void queue_change(Change&& change) {
    AcquireSRWLockExclusive(&g_lock);
    if (g_changes.size() < 256) g_changes.push_back(std::move(change));  // a burst never grows without bound
    ReleaseSRWLockExclusive(&g_lock);
    HANDLE wake = g_wake;
    if (wake) SetEvent(wake);
}

std::vector<Change> take_changes() {
    std::vector<Change> taken;
    AcquireSRWLockExclusive(&g_lock);
    taken.swap(g_changes);
    ReleaseSRWLockExclusive(&g_lock);
    return taken;
}

static void WINAPI on_notification(PWLAN_NOTIFICATION_DATA data, PVOID) {
    double received = logx::mono_ms();
    if (!data || data->NotificationSource != WLAN_NOTIFICATION_SOURCE_ACM) return;
    Change change;
    change.guid = data->InterfaceGuid;
    change.notified_ms = received;
    if (data->NotificationCode == wlan_notification_acm_connection_complete) {
        if (!data->pData || data->dwDataSize < offsetof(WLAN_CONNECTION_NOTIFICATION_DATA, strProfileXml)) return;
        const auto* info = static_cast<const WLAN_CONNECTION_NOTIFICATION_DATA*>(data->pData);
        if (info->wlanReasonCode != WLAN_REASON_CODE_SUCCESS) return;  // the attempt failed; nothing is connected
        ULONG length = info->dot11Ssid.uSSIDLength;
        if (length > DOT11_SSID_MAX_LENGTH) length = DOT11_SSID_MAX_LENGTH;
        change.connected = true;
        change.ssid.assign(info->dot11Ssid.ucSSID, info->dot11Ssid.ucSSID + length);
    } else if (data->NotificationCode == wlan_notification_acm_disconnected) {
        change.connected = false;
    } else {
        return;
    }
    queue_change(std::move(change));
}

HANDLE make_wake() {
    HANDLE wake = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    g_wake = wake;
    return wake;
}

void wait(HANDLE wake, DWORD ms) {
    if (g_stop) {
        HANDLE both[2] = {g_stop, wake};
        WaitForMultipleObjects(2, both, FALSE, ms);
    } else {
        WaitForSingleObject(wake, ms);
    }
}

#ifdef TEST_HOOKS
void inject(const Change& change) {
    Change copy = change;
    queue_change(std::move(copy));
}
#endif

Wlan::~Wlan() {
    if (handle_) WlanCloseHandle(handle_, nullptr);
}

DWORD Wlan::open(bool notify) {
    DWORD negotiated = 0;
    HANDLE h = nullptr;
    DWORD code = WlanOpenHandle(2, nullptr, &negotiated, &h);
    if (code != ERROR_SUCCESS) return code;
    if (notify) {
        code = WlanRegisterNotification(h, WLAN_NOTIFICATION_SOURCE_ACM, TRUE, on_notification, nullptr, nullptr, nullptr);
        if (code != ERROR_SUCCESS) {
            WlanCloseHandle(h, nullptr);
            return code;
        }
    }
    handle_ = h;
    return 0;
}

std::vector<GUID> Wlan::interfaces() const {
    std::vector<GUID> found;
    PWLAN_INTERFACE_INFO_LIST list = nullptr;
    if (!handle_ || WlanEnumInterfaces(handle_, nullptr, &list) != ERROR_SUCCESS || !list) return found;
    DWORD count = list->dwNumberOfItems < 64 ? list->dwNumberOfItems : 64;
    for (DWORD i = 0; i < count; ++i) found.push_back(list->InterfaceInfo[i].InterfaceGuid);
    WlanFreeMemory(list);
    return found;
}

bool Wlan::current_ssid(const GUID& interface_guid, std::vector<uint8_t>& ssid) const {
    if (!handle_) return false;
    DWORD size = 0;
    PVOID data = nullptr;
    if (WlanQueryInterface(handle_, &interface_guid, wlan_intf_opcode_current_connection, nullptr, &size, &data, nullptr) != ERROR_SUCCESS || !data) return false;
    bool connected = false;
    if (size >= sizeof(WLAN_CONNECTION_ATTRIBUTES)) {
        const auto* info = static_cast<const WLAN_CONNECTION_ATTRIBUTES*>(data);
        if (info->isState == wlan_interface_state_connected) {
            const DOT11_SSID& s = info->wlanAssociationAttributes.dot11Ssid;
            ULONG length = s.uSSIDLength < DOT11_SSID_MAX_LENGTH ? s.uSSIDLength : DOT11_SSID_MAX_LENGTH;
            ssid.assign(s.ucSSID, s.ucSSID + length);
            connected = true;
        }
    }
    WlanFreeMemory(data);
    return connected;
}

uint32_t interface_index(const GUID& interface_guid) {
    NET_LUID luid;
    NET_IFINDEX index = 0;
    if (ConvertInterfaceGuidToLuid(&interface_guid, &luid) != NO_ERROR || ConvertInterfaceLuidToIndex(&luid, &index) != NO_ERROR) return 0;
    return index;
}

// ---- browser, connectivity, console -------------------------------------------------------------------------

bool open_browser(const char* url) {
    std::wstring target = widen(url);
    return reinterpret_cast<INT_PTR>(ShellExecuteW(nullptr, L"open", target.c_str(), nullptr, nullptr, SW_SHOWNORMAL)) > 32;
}

Connectivity::~Connectivity() {
    if (manager_) static_cast<INetworkListManager*>(manager_)->Release();
}

bool Connectivity::open() {
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    INetworkListManager* manager = nullptr;
    if (FAILED(CoCreateInstance(CLSID_NetworkListManager, nullptr, CLSCTX_ALL, IID_INetworkListManager, reinterpret_cast<void**>(&manager))) || !manager) return false;
    manager_ = manager;
    return true;
}

const char* Connectivity::state() const {
    NLM_CONNECTIVITY flags = NLM_CONNECTIVITY_DISCONNECTED;
    if (!manager_ || FAILED(static_cast<INetworkListManager*>(manager_)->GetConnectivity(&flags))) return "disconnected";
    unsigned bits = static_cast<unsigned>(flags);
    if (bits & (NLM_CONNECTIVITY_IPV4_INTERNET | NLM_CONNECTIVITY_IPV6_INTERNET)) return "internet";
    if (bits & (NLM_CONNECTIVITY_IPV4_LOCALNETWORK | NLM_CONNECTIVITY_IPV6_LOCALNETWORK)) return "local";
    if (bits & (NLM_CONNECTIVITY_IPV4_SUBNET | NLM_CONNECTIVITY_IPV6_SUBNET)) return "subnet";
    return "disconnected";
}

void detach_console() { FreeConsole(); }

}  // namespace win
