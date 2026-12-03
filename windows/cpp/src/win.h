// Windows calls: Wlan notifications and queries, interface index, auto start, named mutex and
// event, browser, NLM connectivity, process counters.
#pragma once
#include <winsock2.h>
#include <windows.h>

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace win {

std::wstring widen(std::string_view utf8);
std::string narrow(const std::wstring& text);

struct Utc {
    unsigned year, month, day, hour, minute, second, millis;
};
Utc utc_now();

struct Stats {
    uint64_t rss_kb;
    double cpu_ms;
    uint32_t handles;
};
Stats process_stats();
std::string os_build();

// ---- auto start (HKCU Run) and one agent per user --------------------------------------------------
bool autostart_registered();
bool set_autostart(const std::wstring& command);
bool clear_autostart();
bool agent_running();
HANDLE acquire_agent();  // null when another agent holds the mutex
void create_stop_event();
bool signal_stop();
bool stopping();
bool pause(DWORD ms);  // sleeps; true when the stop event ended it early
std::wstring exe_path();

// ---- Wlan --------------------------------------------------------------------------------------------
struct Change {
    bool connected = false;
    GUID guid{};
    std::vector<uint8_t> ssid;  // from the notification, may be empty
    double notified_ms = 0;
};
std::vector<Change> take_changes();
HANDLE make_wake();  // auto-reset event the notification callback sets
void wait(HANDLE wake, DWORD ms);  // wake or stop event, at most ms
#ifdef TEST_HOOKS
void inject(const Change& change);
#endif

class Wlan {
public:
    Wlan() = default;
    ~Wlan();
    Wlan(const Wlan&) = delete;
    Wlan& operator=(const Wlan&) = delete;
    DWORD open(bool notify);  // 0 on success, else the Win32 error
    std::vector<GUID> interfaces() const;
    bool current_ssid(const GUID& interface_guid, std::vector<uint8_t>& ssid) const;  // false: not connected or unreadable

private:
    HANDLE handle_ = nullptr;
};
uint32_t interface_index(const GUID& interface_guid);  // IPv4 index, 0 when unknown

// ---- browser, connectivity, console --------------------------------------------------------------------
bool open_browser(const char* url);

class Connectivity {
public:
    Connectivity() = default;
    ~Connectivity();
    Connectivity(const Connectivity&) = delete;
    Connectivity& operator=(const Connectivity&) = delete;
    bool open();  // COM is initialised for the calling thread
    const char* state() const;  // internet, local, subnet, disconnected

private:
    void* manager_ = nullptr;
};

void detach_console();

}  // namespace win
