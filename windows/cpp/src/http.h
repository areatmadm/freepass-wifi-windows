// HTTP/1.1 written straight onto a Winsock socket bound to the Wi-Fi interface with
// IP_UNICAST_IF. No client library: header order and the bound interface are the point.
#pragma once
#include <cstdint>
#include <string>
#include <string_view>

#include "text.h"

extern const char kProbeUrl[];

// A request did not finish (Network) or the flow does not have the documented shape (Unrecognized).
struct Err {
    enum Kind { None, Unrecognized, Network } kind = None;
    const char* step = "";   // Unrecognized: the log `step`
    const char* stage = "";  // Network: dns, connect, send or receive
    std::string reason;
};

struct Response {
    int status = 0;
    Fields headers;
    std::string body;
    const std::string* header(sv name) const;  // first header of that name, or null
};

// One Wi-Fi join: its id, the request counter (runs across retry attempts) and the timings the
// outcome event reports.
struct Join {
    std::string id;
    unsigned seq = 0;
    double start_ms = 0;
    unsigned attempts = 0;
    bool has_auth_start = false, has_auth_end = false, has_open = false, has_code = false;
    double auth_start = 0, auth_end = 0, open_ms = 0;
    std::string code;
};

bool in_portal(sv url);  // http, first.wifi.olleh.com, path under /starbucks/

class Session {
public:
    Session(uint32_t ifindex, Join& join) : ifindex_(ifindex), join_(join) {}
    // `step` names the flow object this request fetches. It is what an Unrecognized carries when
    // the address is not one we may send to. Sends a POST when `data` is given.
    bool request(sv url, const Fields* data, const std::string* referer, bool scripted, const char* step, Response& out, Err& err);

private:
    uint32_t ifindex_;
    Join& join_;
    Fields cookies_;
};

#ifdef TEST_HOOKS
namespace hooks {
// 0: no map is set (resolve normally). 1: `ip_net` (network order) and `port` are the target.
// -1: a map is set and the host is not in it (nothing may leave the machine).
int target(sv host, uint32_t& ip_net, uint16_t& port);
}  // namespace hooks
#endif
