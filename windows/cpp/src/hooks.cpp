// Test-only entry points. Compiled in only with /DTEST_HOOKS; a release build has none of this
// code and none of these strings.
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <process.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "agent.h"
#include "http.h"
#include "log.h"
#include "portal.h"
#include "text.h"
#include "win.h"

namespace hooks {

namespace {

bool g_no_browser = false;

struct Target {
    std::string host;
    uint32_t ip_net;
    uint16_t port;
};

// FREEPASS_TEST_MAP=host=127.0.0.1:port,... Loopback addresses only.
const std::vector<Target>* map() {
    static std::vector<Target>* parsed = [] () -> std::vector<Target>* {
        char text[4096];
        DWORD n = GetEnvironmentVariableA("FREEPASS_TEST_MAP", text, sizeof text);
        if (n == 0 || n >= sizeof text) return nullptr;
        auto* list = new std::vector<Target>;
        sv rest(text, n);
        while (!rest.empty()) {
            size_t comma = rest.find(',');
            sv item = rest.substr(0, comma);
            rest = comma == sv::npos ? sv() : rest.substr(comma + 1);
            size_t eq = item.find('=');
            size_t colon = item.rfind(':');
            if (eq == sv::npos || colon == sv::npos || colon < eq) continue;
            std::string host(item.substr(0, eq)), ip(item.substr(eq + 1, colon - eq - 1)), port(item.substr(colon + 1));
            in_addr addr;
            if (InetPtonA(AF_INET, ip.c_str(), &addr) != 1 || (ntohl(addr.S_un.S_addr) >> 24) != 127) continue;
            char* end = nullptr;
            long p = std::strtol(port.c_str(), &end, 10);
            if (port.empty() || *end || p < 1 || p > 65535) continue;
            for (char& c : host) c = static_cast<char>(c >= 'A' && c <= 'Z' ? c + 32 : c);
            list->push_back({host, addr.S_un.S_addr, static_cast<uint16_t>(p)});
        }
        return list;
    }();
    return parsed;
}

}  // namespace

bool no_browser() { return g_no_browser; }

int target(sv host, uint32_t& ip_net, uint16_t& port) {
    const std::vector<Target>* m = map();
    if (!m) return 0;
    for (const Target& t : *m)
        if (ieq(t.host, host)) {
            ip_net = t.ip_net;
            port = t.port;
            return 1;
        }
    return -1;
}

namespace {

const wchar_t* option_wide(int argc, wchar_t** argv, const wchar_t* name, int from) {
    for (int i = from; i + 1 < argc; ++i)
        if (std::wcscmp(argv[i], name) == 0) return argv[i + 1];
    return nullptr;
}

// A join as if a Wlan notification had arrived: the change is queued from another thread and
// picked up by the same wake-up path the agent uses.
class ScriptEnv final : public agent::Env {
public:
    explicit ScriptEnv(const std::vector<uint8_t>& ssid) : ssid_(ssid) {}
    bool ssid_of(const GUID&, std::vector<uint8_t>& ssid) const override {
        ssid = ssid_;
        return true;
    }
    uint32_t index_of(const GUID&) const override { return 1; }

private:
    std::vector<uint8_t> ssid_;
};

struct Injected {
    win::Change change;
};

unsigned __stdcall inject_thread(void* arg) {
    Injected* i = static_cast<Injected*>(arg);
    i->change.notified_ms = logx::mono_ms();
    win::inject(i->change);
    return 0;
}

int scenario(int argc, wchar_t** argv) {
    if (argc < 3) return 2;
    std::string id = win::narrow(argv[2]);
    const char* ssid = nullptr;
    if (id == "kt-starbucks") ssid = "KT_starbucks";
    else if (id == "kt-starbucks-secure") ssid = "KT_starbucks_Secure";
    if (!ssid) {
        std::fputs("error: unknown portal id\n", stderr);
        return 2;
    }
    uint32_t probe_ip;
    uint16_t probe_port;
    if (target("captive.apple.com", probe_ip, probe_port) == 0) {
        std::fputs("error: the scenario needs the loopback map set\n", stderr);  // never reach the real hosts
        return 2;
    }
    if (const wchar_t* path = option_wide(argc, argv, L"--log", 3)) logx::set_path(path);
    g_no_browser = true;
    HANDLE wake = win::make_wake();
    Injected inject;
    inject.change.connected = true;
    inject.change.ssid.assign(ssid, ssid + std::strlen(ssid));
    inject.change.guid = {0x66726565, 0x7061, 0x7373, {0, 0, 0, 0, 0, 0, 0, 1}};
    uintptr_t thread = _beginthreadex(nullptr, 0, inject_thread, &inject, 0, nullptr);
    if (!thread) return 1;
    win::wait(wake, 5000);
    WaitForSingleObject(reinterpret_cast<HANDLE>(thread), INFINITE);
    CloseHandle(reinterpret_cast<HANDLE>(thread));
    agent::Ctx ctx;
    ScriptEnv env(inject.change.ssid);
    for (const win::Change& change : win::take_changes()) {
        std::string summary;
        if (agent::on_change(ctx, change, env, summary)) std::printf("%s\n", summary.c_str());
    }
    return 0;
}

int wlan_info() {
    win::Wlan wlan;
    DWORD code = wlan.open(false);
    if (code != 0) {
        std::printf("wlan: cannot open (error %lu)\n", code);
        return 0;
    }
    std::vector<GUID> interfaces = wlan.interfaces();
    std::printf("wlan interfaces: %zu\n", interfaces.size());
    for (const GUID& g : interfaces) {
        std::vector<uint8_t> ssid;
        if (wlan.current_ssid(g, ssid))
            std::printf("  ifindex %u: connected, ssid is %zu bytes\n", win::interface_index(g), ssid.size());
        else
            std::printf("  ifindex %u: not connected or ssid not readable\n", win::interface_index(g));
    }
    return 0;
}

int logfill(int argc, wchar_t** argv) {
    long count = argc >= 4 ? std::wcstol(argv[3], nullptr, 10) : -1;
    if (argc < 4 || count < 0) {
        std::fputs("usage: logfill <path> <lines>\n", stderr);
        return 2;
    }
    logx::set_path(argv[2]);
    for (long i = 0; i < count; ++i) logx::Entry("stopped").str("reason", "rotation test").write();
    return 0;
}

std::string json(sv text) {
    static const char hex[] = "0123456789abcdef";
    std::string out = "\"";
    for (unsigned char c : text) {
        if (c == '"') out += "\\\"";
        else if (c == '\\') out += "\\\\";
        else if (c < 0x20 || c >= 0x7f) {
            out += "\\u00";
            out += hex[c >> 4];
            out += hex[c & 15];
        } else out += static_cast<char>(c);
    }
    return out + "\"";
}

std::string json_pairs(const Fields& pairs) {
    std::string out = "[";
    for (size_t i = 0; i < pairs.size(); ++i) out += (i ? "," : "") + std::string("[") + json(pairs[i].first) + "," + json(pairs[i].second) + "]";
    return out + "]";
}

// One JSON object per file: what each page reader finds. For the comparison with the Python
// `re` versions of the Swift patterns (diff-parse.py).
int parse(int argc, wchar_t** argv) {
    for (int a = 2; a < argc; ++a) {
        HANDLE file = CreateFileW(argv[a], GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) return 2;
        std::string page;
        char chunk[65536];
        DWORD n;
        while (ReadFile(file, chunk, sizeof chunk, &n, nullptr) && n) page.append(chunk, n);
        CloseHandle(file);
        std::string link, action, code;
        Fields cookies, form;
        sv block;
        std::vector<std::pair<sv, sv>> raw;
        bool has_link = branch_link(page, link);
        script_cookies(page, cookies);
        bool has_form = hidden_form(page, action, form);
        bool has_block = consent_block(page, block);
        if (has_block) consent_pairs(block, raw);
        Fields pairs;
        for (const auto& p : raw) pairs.emplace_back(std::string(p.first), std::string(p.second));
        bool has_code = result_code(page, code);
        std::printf("{\"branch\":%s,\"cookies\":%s,\"form\":%s,\"block\":%s,\"pairs\":%s,\"code\":%s}\n", has_link ? json(link).c_str() : "null",
                    json_pairs(cookies).c_str(), has_form ? ("[" + json(action) + "," + json_pairs(form) + "]").c_str() : "null",
                    has_block ? json(block).c_str() : "null", has_block ? json_pairs(pairs).c_str() : "null", has_code ? json(code).c_str() : "null");
    }
    return 0;
}

// Idle cost of the agent: Wlan client, notification subscription and connectivity watcher, with
// nothing handled. Logs a `resources` event after `seconds`.
int idle(int argc, wchar_t** argv) {
    long seconds = argc >= 3 ? std::wcstol(argv[2], nullptr, 10) : 60;
    if (seconds < 0 || seconds > 86400) seconds = 60;
    if (const wchar_t* path = option_wide(argc, argv, L"--log", 3)) logx::set_path(path);
    HANDLE wake = win::make_wake();
    win::Wlan wlan;
    if (wlan.open(true) != 0) {
        std::fputs("error: cannot open the Wlan client\n", stderr);
        return 1;
    }
    agent::start_watcher();
    wlan.interfaces();
    const double end = logx::mono_ms() + static_cast<double>(seconds) * 1000.0;
    while (logx::mono_ms() < end) {
        win::wait(wake, static_cast<DWORD>(end - logx::mono_ms()) + 1);
        win::take_changes();  // notifications are drained and ignored
    }
    logx::resources(nullptr);
    return 0;
}

// The per-user mutex and stop event, exercised inside this process only (no agent is started).
int ipc_selftest(int argc, wchar_t** argv) {
    if (argc >= 3 && std::wcscmp(argv[2], L"child") == 0) {
        HANDLE second = win::acquire_agent();
        std::printf("child: second acquire %s\n", second ? "GRANTED" : "refused");
        return 0;
    }
    if (win::agent_running()) {
        std::fputs("error: an agent is running; not touching its mutex\n", stderr);
        return 1;
    }
    HANDLE held = win::acquire_agent();
    std::printf("acquire: %s\n", held ? "ok" : "FAILED");
    std::printf("running seen: %s\n", win::agent_running() ? "true" : "false");
    std::wstring command = L"\"" + win::exe_path() + L"\" ipc-selftest child";
    STARTUPINFOW startup = {};
    startup.cb = sizeof startup;
    PROCESS_INFORMATION process = {};
    std::fflush(stdout);
    if (CreateProcessW(nullptr, &command[0], nullptr, nullptr, TRUE, 0, nullptr, nullptr, &startup, &process)) {
        WaitForSingleObject(process.hProcess, 10000);
        CloseHandle(process.hThread);
        CloseHandle(process.hProcess);
    }
    win::create_stop_event();
    std::printf("stopping before signal: %s\n", win::stopping() ? "true" : "false");
    std::printf("signal_stop: %s\n", win::signal_stop() ? "true" : "false");
    std::printf("stopping after signal: %s\n", win::stopping() ? "true" : "false");
    std::printf("pause returns early: %s\n", win::pause(2000) ? "true" : "false");
    return 0;
}

}  // namespace

// -1 when the arguments are not a test command.
int dispatch(int argc, wchar_t** argv) {
    if (argc < 2) return -1;
    std::wstring name = argv[1];
    if (name == L"on" || name == L"off" || name == L"run") {
        std::fputs("error: disabled in the test build\n", stderr);
        return 1;
    }
    if (name == L"scenario") return scenario(argc, argv);
    if (name == L"wlan-info") return wlan_info();
    if (name == L"ncsi-state") {
        win::Connectivity c;
        std::printf("%s\n", c.open() ? c.state() : "unavailable");
        return 0;
    }
    if (name == L"logpath") {
        std::printf("%s\n", win::narrow(logx::path()).c_str());
        return 0;
    }
    if (name == L"logfill") return logfill(argc, argv);
    if (name == L"parse") return parse(argc, argv);
    if (name == L"idle") return idle(argc, argv);
    if (name == L"ipc-selftest") return ipc_selftest(argc, argv);
    return -1;
}

}  // namespace hooks
