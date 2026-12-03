// The agent (`run`): Wlan notifications in, one handle_join per matching join out.
#pragma once
#include <cstdint>
#include <string>
#include <vector>

#include "win.h"

namespace agent {

// How a change reads the system: the real one asks the Wlan client, the test hooks answer from a script.
class Env {
public:
    virtual bool ssid_of(const GUID& interface_guid, std::vector<uint8_t>& ssid) const = 0;
    virtual uint32_t index_of(const GUID& interface_guid) const = 0;  // 0: unknown

protected:
    ~Env() = default;
};

// Logs `ncsi` events for a while after each join (the OS-side view of the internet state).
struct Watcher;
Watcher* start_watcher();
void watch(Watcher* watcher, double seconds);

struct Ctx {
    explicit Ctx(Watcher* w = nullptr) : watcher(w) {}
    std::vector<GUID> settled;  // interfaces whose current connection was already handled
    Watcher* watcher;
};

// Reacts to one change. Returns true and fills `summary` when it handled a join.
bool on_change(Ctx& ctx, const win::Change& change, const Env& env, std::string& summary);

int run();

}  // namespace agent
