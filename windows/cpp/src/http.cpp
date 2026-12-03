#include "http.h"

#include <winsock2.h>
#include <ws2tcpip.h>
#include <process.h>

#include "log.h"
#include "win.h"

const char kProbeUrl[] = "http://captive.apple.com/hotspot-detect.html";

namespace {

const char kPortalHost[] = "first.wifi.olleh.com";
const char kPortalPath[] = "/starbucks/";
const char kUserAgent[] =
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15";
constexpr DWORD kHttpTimeoutMs = 8000;
constexpr DWORD kLookupTimeoutMs = 4000;
constexpr size_t kMaxResponse = 4 * 1024 * 1024;  // body bytes
constexpr size_t kMaxLine = 64 * 1024;            // one header line
constexpr size_t kMaxHeaders = 256;

bool fail(Err& err, const char* stage, std::string reason) {
    err.kind = Err::Network;
    err.stage = stage;
    err.reason = std::move(reason);
    return false;
}

bool unrecognized(Err& err, const char* step) {
    err.kind = Err::Unrecognized;
    err.step = step;
    return false;
}

std::string describe(int code) {
    switch (code) {
        case WSAECONNREFUSED: return "connection refused";
        case WSAETIMEDOUT:
        case WSAEWOULDBLOCK: return "timed out";
        case WSAECONNRESET: return "connection reset";
        case WSAECONNABORTED: return "connection aborted";
        case WSAENETUNREACH:
        case WSAEHOSTUNREACH: return "network unreachable";
        case WSAEADDRINUSE:
        case WSAEADDRNOTAVAIL: return "address unavailable";
        default: return "socket error " + std::to_string(code);
    }
}

sv trim(sv text) {
    while (!text.empty() && (text.front() == ' ' || text.front() == '\t')) text.remove_prefix(1);
    while (!text.empty() && (text.back() == ' ' || text.back() == '\t')) text.remove_suffix(1);
    return text;
}

// Digits only, no overflow. False when empty, not all digits, or above `limit`.
bool parse_number(sv text, unsigned radix, uint64_t limit, uint64_t& value) {
    if (text.empty()) return false;
    uint64_t v = 0;
    for (char c : text) {
        unsigned d;
        if (c >= '0' && c <= '9') d = static_cast<unsigned>(c - '0');
        else if (radix == 16 && c >= 'a' && c <= 'f') d = static_cast<unsigned>(c - 'a' + 10);
        else if (radix == 16 && c >= 'A' && c <= 'F') d = static_cast<unsigned>(c - 'A' + 10);
        else return false;
        if (v > (limit - d) / radix) return false;  // v * radix + d would pass the limit
        v = v * radix + d;
    }
    value = v;
    return true;
}

void startup() {
    static const int once = [] {
        WSADATA data;
        return WSAStartup(MAKEWORD(2, 2), &data);
    }();
    (void)once;
}

// ---- name lookup on a helper thread, so a stuck resolver costs at most the lookup timeout -----------

struct Lookup {
    volatile LONG refs = 2;  // the waiter and the thread
    char host[256] = {};
    uint32_t addr = 0;
    int status = -1;
    HANDLE done = nullptr;
    void release() {
        if (InterlockedDecrement(&refs) == 0) {
            CloseHandle(done);
            delete this;
        }
    }
};

unsigned __stdcall lookup_thread(void* arg) {
    Lookup* l = static_cast<Lookup*>(arg);
    addrinfo hints = {};
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    addrinfo* found = nullptr;
    int code = getaddrinfo(l->host, nullptr, &hints, &found);
    l->status = code;
    if (code == 0 && found && found->ai_addr && found->ai_family == AF_INET && found->ai_addrlen >= sizeof(sockaddr_in))
        l->addr = reinterpret_cast<const sockaddr_in*>(found->ai_addr)->sin_addr.S_un.S_addr;
    else if (code == 0)
        l->status = -2;
    if (found) freeaddrinfo(found);
    SetEvent(l->done);
    l->release();
    return 0;
}

bool resolve(const std::string& host, uint32_t& addr_net, Err& err) {
    startup();
    if (host.size() >= sizeof(Lookup::host)) return fail(err, "dns", "host name too long");
    Lookup* l = new Lookup;
    host.copy(l->host, host.size());
    l->done = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    uintptr_t thread = l->done ? _beginthreadex(nullptr, 256 * 1024, lookup_thread, l, STACK_SIZE_PARAM_IS_A_RESERVATION, nullptr) : 0;
    if (!thread) {
        if (l->done) CloseHandle(l->done);
        delete l;
        return fail(err, "dns", "cannot start the lookup");
    }
    CloseHandle(reinterpret_cast<HANDLE>(thread));
    DWORD waited = WaitForSingleObject(l->done, kLookupTimeoutMs);
    bool ok = waited == WAIT_OBJECT_0 && l->status == 0;
    const char* reason = waited != WAIT_OBJECT_0 ? "lookup timed out" : l->status == -2 ? "no IPv4 address" : "lookup failed";
    if (ok) addr_net = l->addr;
    l->release();
    return ok ? true : fail(err, "dns", reason);
}

// ---- connecting ------------------------------------------------------------------------------------------

bool connect_bound(uint32_t addr_net, uint16_t port, uint32_t ifindex, bool bind_to_interface, SOCKET& out, Err& err) {
    startup();
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return fail(err, "connect", describe(WSAGetLastError()));
    std::string reason;
    do {
        if (bind_to_interface) {
            // IP_UNICAST_IF takes the interface index in network byte order (IPv4).
            DWORD index = htonl(ifindex);
            if (setsockopt(s, IPPROTO_IP, IP_UNICAST_IF, reinterpret_cast<const char*>(&index), sizeof index) != 0) {
                reason = describe(WSAGetLastError());
                break;
            }
        }
        u_long nonblocking = 1;
        ioctlsocket(s, FIONBIO, &nonblocking);
        sockaddr_in address = {};
        address.sin_family = AF_INET;
        address.sin_port = htons(port);
        address.sin_addr.S_un.S_addr = addr_net;
        if (connect(s, reinterpret_cast<const sockaddr*>(&address), sizeof address) != 0) {
            if (WSAGetLastError() != WSAEWOULDBLOCK) {
                reason = describe(WSAGetLastError());
                break;
            }
            fd_set writable, failed;
            FD_ZERO(&writable);
            FD_ZERO(&failed);
            FD_SET(s, &writable);
            FD_SET(s, &failed);
            timeval wait = {static_cast<long>(kHttpTimeoutMs / 1000), 0};
            int ready = select(0, nullptr, &writable, &failed, &wait);
            if (ready == 0) {
                reason = "timed out";
                break;
            }
            if (ready < 0) {
                reason = describe(WSAGetLastError());
                break;
            }
            int code = 0, size = sizeof code;
            getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&code), &size);
            if (code != 0 || FD_ISSET(s, &failed)) {
                reason = describe(code != 0 ? code : WSAECONNREFUSED);
                break;
            }
        }
        nonblocking = 0;
        ioctlsocket(s, FIONBIO, &nonblocking);
        DWORD timeout = kHttpTimeoutMs;
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof timeout);
        setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof timeout);
        out = s;
        return true;
    } while (false);
    closesocket(s);
    return fail(err, "connect", reason);
}

// ---- reading a response ------------------------------------------------------------------------------------

struct Reader {
    SOCKET socket;
    std::string buf;
    size_t pos = 0;
    bool closed = false;
    double first_byte_ms = -1;

    bool fill(Err& err) {
        char chunk[16384];
        int n = recv(socket, chunk, sizeof chunk, 0);
        if (n < 0) return fail(err, "receive", describe(WSAGetLastError()));
        if (n > 0 && first_byte_ms < 0) first_byte_ms = logx::mono_ms();
        closed = n == 0;
        buf.append(chunk, static_cast<size_t>(n));
        if (buf.size() - pos > kMaxResponse + kMaxLine) return fail(err, "receive", "response too large");
        return true;
    }

    void compact() {
        if (pos > 65536) {
            buf.erase(0, pos);
            pos = 0;
        }
    }

    bool line(std::string& out, Err& err) {
        compact();
        size_t from = pos;
        for (;;) {
            size_t nl = buf.find('\n', from);
            if (nl != std::string::npos) {
                out.assign(buf, pos, nl - pos);
                pos = nl + 1;
                if (!out.empty() && out.back() == '\r') out.pop_back();
                return true;
            }
            from = buf.size();
            if (buf.size() - pos > kMaxLine) return fail(err, "receive", "header line too long");
            if (closed) return fail(err, "receive", "incomplete read");
            if (!fill(err)) return false;
        }
    }

    bool take(size_t count, std::string& out, Err& err) {
        compact();
        while (buf.size() - pos < count) {
            if (closed) return fail(err, "receive", "incomplete read");
            if (!fill(err)) return false;
        }
        out.append(buf, pos, count);
        pos += count;
        return true;
    }

    bool response(Response& r, Err& err) {
        std::string text;
        if (!line(text, err)) return false;
        // HTTP/x.y SP status SP reason: the second word is the status, at most three digits.
        size_t a = text.find_first_not_of(' ');
        size_t b = a == std::string::npos ? a : text.find(' ', a);
        size_t c = b == std::string::npos ? b : text.find_first_not_of(' ', b);
        size_t d = c == std::string::npos ? c : text.find(' ', c);
        sv version = a == std::string::npos ? sv() : sv(text).substr(a, b - a);
        sv code = c == std::string::npos ? sv() : sv(text).substr(c, d == std::string::npos ? sv::npos : d - c);
        uint64_t status = 0;
        if (version.substr(0, 5) != "HTTP/" || !parse_number(code, 10, 599, status) || status < 100) return fail(err, "receive", "bad status line");
        r.status = static_cast<int>(status);
        size_t total = 0;
        for (;;) {
            if (!line(text, err)) return false;
            if (text.empty()) break;
            total += text.size();
            if (r.headers.size() >= kMaxHeaders || total > kMaxLine) return fail(err, "receive", "headers too large");
            size_t colon = text.find(':');
            if (colon == std::string::npos) continue;
            r.headers.emplace_back(text.substr(0, colon), std::string(trim(sv(text).substr(colon + 1))));
        }
        bool chunked = false;
        for (const Field& h : r.headers) {
            if (!ieq(h.first, "Transfer-Encoding")) continue;
            for (size_t i = 0; i + 7 <= h.second.size(); ++i)
                if (ieq(sv(h.second).substr(i, 7), "chunked")) chunked = true;
        }
        const std::string* length = r.header("Content-Length");
        uint64_t n = 0;
        if (chunked) {
            for (;;) {
                if (!line(text, err)) return false;
                sv size_field = trim(sv(text).substr(0, text.find(';')));
                uint64_t size = 0;
                if (!parse_number(size_field, 16, kMaxResponse, size)) return fail(err, "receive", "incomplete read");
                if (size == 0) break;
                if (r.body.size() + size > kMaxResponse) return fail(err, "receive", "response too large");
                if (!take(static_cast<size_t>(size), r.body, err) || !line(text, err)) return false;
            }
        } else if (length && parse_number(trim(*length), 10, UINT64_MAX / 16, n)) {
            if (n > kMaxResponse) return fail(err, "receive", "response too large");
            if (!take(static_cast<size_t>(n), r.body, err)) return false;
        } else {
            while (!closed)
                if (!fill(err)) return false;
            r.body.assign(buf, pos, std::string::npos);
        }
        return true;
    }
};

bool send_all(SOCKET s, const std::string& data, Err& err) {
    size_t offset = 0;
    while (offset < data.size()) {
        size_t left = data.size() - offset;
        int n = send(s, data.data() + offset, static_cast<int>(left < (1u << 20) ? left : (1u << 20)), 0);
        if (n <= 0) return fail(err, "send", describe(WSAGetLastError()));
        offset += static_cast<size_t>(n);
    }
    return true;
}

// Request line, URL and header values must be plain: anything else could split the message.
bool sendable(const Address& a, sv url) {
    for (unsigned char c : url)
        if (c <= 0x20 || c == 0x7f) return false;
    if (a.host.empty() || a.host.size() > 253) return false;
    for (unsigned char c : a.host)
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '.' || c == '-' || c == '_')) return false;
    return true;
}

}  // namespace

const std::string* Response::header(sv name) const {
    for (const Field& h : headers)
        if (ieq(h.first, name)) return &h.second;
    return nullptr;
}

bool in_portal(sv url) {
    Address target(url);
    return target.scheme == "http" && ieq(target.host, kPortalHost) && target.path.compare(0, sizeof kPortalPath - 1, kPortalPath) == 0;
}

bool Session::request(sv url, const Fields* data, const std::string* referer, bool scripted, const char* step, Response& out, Err& err) {
    Address target(url);
    if (target.scheme != "http" || (data && !in_portal(url)) || !sendable(target, url)) return unrecognized(err, step);
    const bool on_portal = ieq(target.host, kPortalHost);

    Fields headers = {{"User-Agent", kUserAgent}, {"Accept-Language", "ko-KR,ko;q=0.9"}, {"Connection", "close"}};
    if (referer) headers.emplace_back("Referer", *referer);
    if (on_portal && !cookies_.empty()) {
        std::string cookie;
        for (const Field& c : cookies_) {
            if (!cookie.empty()) cookie += "; ";
            cookie += c.first + "=" + c.second;
        }
        headers.emplace_back("Cookie", cookie);
    }
    if (data) headers.emplace_back("Content-Type", "application/x-www-form-urlencoded");
    if (scripted) {
        assign(headers, "Content-Type", "application/x-www-form-urlencoded; charset=UTF-8");
        headers.emplace_back("Origin", target.root());
        headers.emplace_back("X-Requested-With", "XMLHttpRequest");
        headers.emplace_back("Accept", "*/*");
    }
    const char* method = data ? "POST" : "GET";
    std::string body = data ? urlencode(*data) : std::string();
    std::string message = std::string(method) + " " + (target.path.empty() ? "/" : target.path) + (target.query.empty() ? "" : "?" + target.query) +
                          " HTTP/1.1\r\nHost: " + target.host + "\r\nAccept-Encoding: identity\r\n";
    if (data) message += "Content-Length: " + std::to_string(body.size()) + "\r\n";
    for (const Field& h : headers) message += h.first + ": " + h.second + "\r\n";
    message += "\r\n" + body;

    const unsigned seq = ++join_.seq;
    const double started = logx::mono_ms();
    double dns_done = 0, connect_done = 0, sent = 0;
    Reader reader;
    reader.socket = INVALID_SOCKET;
    Response response;
    Err failure;
    bool ok = [&] {
        uint32_t addr = 0;
        uint16_t port = 80;
        bool bind_to_interface = true;
#ifdef TEST_HOOKS
        int mapped = hooks::target(target.host, addr, port);
        if (mapped < 0) return fail(failure, "dns", "host not in the test map");
        if (mapped > 0) bind_to_interface = false;  // loopback cannot be bound to the Wi-Fi interface
        if (mapped == 0 && !resolve(target.host, addr, failure)) return false;
#else
        if (!resolve(target.host, addr, failure)) return false;
#endif
        dns_done = logx::mono_ms();
        if (!connect_bound(addr, port, ifindex_, bind_to_interface, reader.socket, failure)) return false;
        connect_done = logx::mono_ms();
        if (!send_all(reader.socket, message, failure)) return false;
        sent = logx::mono_ms();
        return reader.response(response, failure);
    }();
    if (reader.socket != INVALID_SOCKET) closesocket(reader.socket);
    const std::string masked = log_url(url);
    if (!ok) {
        logx::Entry("request_failed", &join_.id)
            .integer("seq", seq)
            .str("method", method)
            .str("url", masked)
            .str("stage", failure.stage)
            .str("reason", failure.reason.empty() ? "failed" : failure.reason)
            .write();
        err = failure;
        return false;
    }
    if (on_portal) {
        for (const Field& h : response.headers) {
            if (!ieq(h.first, "Set-Cookie")) continue;
            sv pair = sv(h.second).substr(0, h.second.find(';'));
            size_t eq = pair.find('=');
            assign(cookies_, trim(pair.substr(0, eq)), eq == sv::npos ? sv() : trim(pair.substr(eq + 1)));
        }
        Fields scripted_cookies;
        script_cookies(response.body, scripted_cookies);
        for (const Field& c : scripted_cookies) assign(cookies_, c.first, c.second);
    }
    const double total = logx::mono_ms() - started;
    const double first = reader.first_byte_ms < 0 ? started + total : reader.first_byte_ms;
    logx::Entry("request", &join_.id)
        .integer("seq", seq)
        .str("method", method)
        .str("url", masked)
        .integer("status", static_cast<uint64_t>(response.status))
        .integer("bytes", response.body.size())
        .num("dns_ms", dns_done - started)
        .num("connect_ms", connect_done - dns_done)
        .num("ttfb_ms", first - sent)
        .num("total_ms", total)
        .write();
    out = std::move(response);
    return true;
}
