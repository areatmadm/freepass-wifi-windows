#include "agent.h"

#include <process.h>

#include <cstring>

#include "log.h"
#include "portal.h"

namespace agent {

namespace {

constexpr double kNcsiWatchMs = 120000.0;
constexpr double kSampleAfterMs = 60000.0;

bool same(const GUID& a, const GUID& b) { return std::memcmp(&a, &b, sizeof a) == 0; }

void forget(Ctx& ctx, const GUID& guid) {
    for (size_t i = 0; i < ctx.settled.size(); ++i)
        if (same(ctx.settled[i], guid)) {
            ctx.settled.erase(ctx.settled.begin() + static_cast<std::ptrdiff_t>(i));
            return;
        }
}

bool settled(const Ctx& ctx, const GUID& guid) {
    for (const GUID& g : ctx.settled)
        if (same(g, guid)) return true;
    return false;
}

class Held final : public Claim {
public:
    Held(const Env& env, const GUID& guid, const std::vector<uint8_t>& ssid) : env_(env), guid_(guid), ssid_(ssid) {}
    bool held() const override {
        std::vector<uint8_t> now;
        return !win::stopping() && env_.ssid_of(guid_, now) && now == ssid_;
    }

private:
    const Env& env_;
    GUID guid_;
    std::vector<uint8_t> ssid_;
};

class LiveEnv final : public Env {
public:
    explicit LiveEnv(const win::Wlan& wlan) : wlan_(wlan) {}
    bool ssid_of(const GUID& g, std::vector<uint8_t>& ssid) const override { return wlan_.current_ssid(g, ssid); }
    uint32_t index_of(const GUID& g) const override { return win::interface_index(g); }

private:
    const win::Wlan& wlan_;
};

void stopped(const std::string& reason) { logx::Entry("stopped").str("reason", reason).write(); }

}  // namespace

// ---- connectivity watcher ---------------------------------------------------------------------------------

struct Watcher {
    HANDLE trigger = nullptr;
    volatile LONG64 until_ms_x10 = 0;  // deadline in mono_ms * 10
};

static unsigned __stdcall watcher_thread(void* arg) {
    Watcher* w = static_cast<Watcher*>(arg);
    win::Connectivity connectivity;
    if (!connectivity.open()) return 0;
    for (;;) {
        if (WaitForSingleObject(w->trigger, INFINITE) != WAIT_OBJECT_0) return 0;
        const char* last = connectivity.state();
        while (logx::mono_ms() * 10.0 < static_cast<double>(w->until_ms_x10)) {
            if (win::pause(250)) return 0;  // the stop event ends the wait
            const char* state = connectivity.state();
            if (std::strcmp(state, last) != 0) {
                logx::Entry("ncsi").str("state", state).write();
                last = state;
            }
        }
    }
}

Watcher* start_watcher() {
    Watcher* w = new Watcher;
    w->trigger = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    uintptr_t thread = w->trigger ? _beginthreadex(nullptr, 128 * 1024, watcher_thread, w, STACK_SIZE_PARAM_IS_A_RESERVATION, nullptr) : 0;
    if (!thread) {
        if (w->trigger) CloseHandle(w->trigger);
        delete w;
        return nullptr;
    }
    CloseHandle(reinterpret_cast<HANDLE>(thread));
    return w;  // lives until the process ends
}

void watch(Watcher* w, double seconds) {
    if (!w) return;
    InterlockedExchange64(&w->until_ms_x10, static_cast<LONG64>((logx::mono_ms() + seconds * 1000.0) * 10.0));
    SetEvent(w->trigger);
}

// ---- reacting to a change ----------------------------------------------------------------------------------

bool on_change(Ctx& ctx, const win::Change& change, const Env& env, std::string& summary) {
    if (!change.connected) {
        forget(ctx, change.guid);
        return false;
    }
    std::vector<uint8_t> ssid = change.ssid;
    if (ssid.empty() && !env.ssid_of(change.guid, ssid)) return false;  // the notification had no SSID (location access off?)
    const PortalInfo* portal = portal_for(ssid.data(), ssid.size());
    if (!portal) {
        forget(ctx, change.guid);
        return false;
    }
    if (settled(ctx, change.guid)) return false;
    uint32_t ifindex = env.index_of(change.guid);
    if (ifindex == 0) return false;
    watch(ctx.watcher, kNcsiWatchMs / 1000.0);
    Held claim(env, change.guid, ssid);
    Handled done = handle_join(*portal, change.notified_ms, ifindex, claim);
    if (done.keep) ctx.settled.push_back(change.guid);
    summary = std::move(done.summary);
    return true;
}

int run() {
    HANDLE mutex = win::acquire_agent();
    if (!mutex) return 0;  // another agent runs for this user
    win::detach_console();
    win::create_stop_event();
    logx::Entry("started").str("os_build", win::os_build()).write();
    HANDLE wake = win::make_wake();
    win::Wlan wlan;
    DWORD code = wlan.open(true);
    if (code != 0) {
        stopped("cannot open the Wlan client (error " + std::to_string(code) + ")");
        return 1;
    }
    Ctx ctx(start_watcher());
    LiveEnv env(wlan);
    std::vector<win::Change> pending;  // already connected when the agent starts
    for (const GUID& g : wlan.interfaces()) {
        win::Change c;
        if (wlan.current_ssid(g, c.ssid)) {
            c.connected = true;
            c.guid = g;
            c.notified_ms = logx::mono_ms();
            pending.push_back(std::move(c));
        }
    }
    bool sampled = false;
    while (!win::stopping()) {
        for (win::Change& c : win::take_changes()) pending.push_back(std::move(c));
        std::vector<win::Change> batch;
        batch.swap(pending);
        for (const win::Change& c : batch) {
            if (win::stopping()) break;
            std::string summary;
            on_change(ctx, c, env, summary);
        }
        if (!sampled && logx::mono_ms() >= kSampleAfterMs) {
            logx::resources(nullptr);
            sampled = true;
        }
        DWORD ms = sampled ? INFINITE : static_cast<DWORD>(kSampleAfterMs - logx::mono_ms()) + 1;
        win::wait(wake, ms);
    }
    stopped("stop requested");
    return 0;
}

}  // namespace agent
