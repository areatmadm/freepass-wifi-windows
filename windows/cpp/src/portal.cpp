#include "portal.h"

#include <cstring>
#include <vector>

#include "http.h"
#include "log.h"
#include "win.h"

#ifdef TEST_HOOKS
namespace hooks {
bool no_browser();
}
#endif

namespace {

const char kConsentPage[] = "auth_issue.php";
const char kWelcomeMark[] = "wireless.do";
constexpr double kOpenWaitMs = 30000.0;
constexpr double kRetryWindowMs = 10000.0;

const PortalInfo kPortals[] = {{"KT_starbucks", "kt-starbucks"}, {"KT_starbucks_Secure", "kt-starbucks-secure"}};

struct Outcome {
    bool ok;
    const char* result;
    const char* step;  // only with "unrecognized portal"
};

bool unrecognized(Err& err, const char* step) {
    err.kind = Err::Unrecognized;
    err.step = step;
    return false;
}

bool online(const Response& reply) { return reply.status == 200 && reply.body.find("Success") != std::string::npos; }

bool probe_online(uint32_t ifindex, Join& join) {
    Session session(ifindex, join);
    Response reply;
    Err err;
    return session.request(kProbeUrl, nullptr, nullptr, false, "probe", reply, err) && online(reply);
}

sv trim_space(sv text) {
    auto space = [](char c) { return c == ' ' || (c >= 9 && c <= 13); };
    while (!text.empty() && space(text.front())) text.remove_prefix(1);
    while (!text.empty() && space(text.back())) text.remove_suffix(1);
    return text;
}

// The `data: {...}` block of the consent screen: every value is a quoted string or `device`.
bool consent_fields(sv page, Fields& fields) {
    sv block;
    if (!consent_block(page, block)) return false;
    std::vector<std::pair<sv, sv>> pairs;
    consent_pairs(block, pairs);
    for (const auto& pair : pairs) {
        sv value = trim_space(pair.second);
        if (value == "device") {
            assign(fields, pair.first, "pc");
        } else if (value.size() > 1 && (value.front() == '"' || value.front() == '\'') && value.back() == value.front()) {
            assign(fields, pair.first, value.substr(1, value.size() - 2));
        } else {
            return false;
        }
    }
    return true;
}

bool authenticate(Session& session, Join& join, const std::string& entry, Outcome& out, Err& err) {
    Response page;
    if (!session.request(entry, nullptr, nullptr, false, "entry", page, err)) return false;
    std::string branch;
    if (!branch_link(page.body, branch)) return unrecognized(err, "branch");
    Response branch_page;
    if (!session.request(branch, nullptr, &entry, false, "branch", branch_page, err)) return false;
    std::string action;
    Fields form;
    if (!hidden_form(branch_page.body, action, form)) {
        if (branch_page.body.find(kWelcomeMark) != std::string::npos) {
            out = {true, "already authorized", nullptr};
            return true;
        }
        return unrecognized(err, "consent_page");
    }
    const std::string consent_screen = join_url(branch, action);
    Response screen;
    if (!session.request(consent_screen, &form, &branch, false, "consent_page", screen, err)) return false;
    Fields consent;
    if (!consent_fields(screen.body, consent)) return unrecognized(err, "consent_fields");
    const std::string* firstflag = lookup(consent, "firstflag");
    if (!firstflag || *firstflag != "starbucks") return unrecognized(err, "consent_fields");
    const std::string* ssid = lookup(consent, "ssid");
    const std::string* secure_id = lookup(consent, "secure_id");
    if (ssid && ssid->find("secure") != std::string::npos && (!secure_id || secure_id->empty())) return unrecognized(err, "consent_fields");
    const std::string consent_url = join_url(consent_screen, kConsentPage);
    Response reply;
    Err sent;
    if (!session.request(consent_url, &consent, &consent_screen, true, "consent_fields", reply, sent)) {
        if (sent.kind != Err::Network) {
            err = sent;
            return false;
        }
        // No answer to the consent request: assume it went through and wait for the network to open.
        join.has_auth_end = true;
        join.auth_end = logx::mono_ms();
        out = {true, "authorized", nullptr};
        return true;
    }
    std::string code;
    if (!result_code(reply.body, code)) code = "unreadable";
    join.has_auth_end = true;
    join.auth_end = logx::mono_ms();
    join.has_code = true;
    join.code = code;
    out = code != "0000" ? Outcome{false, "consent rejected", nullptr} : Outcome{true, "authorized", nullptr};
    return true;
}

bool await_open(uint32_t ifindex, Join& join, const Claim& claim, double& waited) {
    const double started = logx::mono_ms();
    while (logx::mono_ms() - started < kOpenWaitMs && claim.held()) {
        if (probe_online(ifindex, join)) {
            waited = logx::mono_ms() - started;
            return true;
        }
        if (win::pause(500)) break;
    }
    return false;
}

bool attempt(uint32_t ifindex, Join& join, const Claim& claim, Outcome& out, Err& err) {
    Session session(ifindex, join);
    join.has_auth_start = true;
    join.auth_start = logx::mono_ms();
    Response reply;
    if (!session.request(kProbeUrl, nullptr, nullptr, false, "probe", reply, err)) return false;
    if (online(reply)) {
        out = {true, "already online", nullptr};
        return true;
    }
    const std::string* location = reply.header("Location");
    if (!location) return unrecognized(err, "probe");
    Outcome result;
    if (!authenticate(session, join, join_url(kProbeUrl, *location), result, err)) return false;
    if (!result.ok) {
        out = result;
        return true;
    }
    double waited = 0;
    if (await_open(ifindex, join, claim, waited)) {
        join.has_open = true;
        join.open_ms = waited;
        out = result;
    } else {
        out = claim.held() ? Outcome{false, "authorized but still offline", nullptr} : Outcome{false, "network changed", nullptr};
    }
    return true;
}

bool open_browser() {
#ifdef TEST_HOOKS
    if (hooks::no_browser()) return true;
#endif
    return win::open_browser(kProbeUrl);
}

}  // namespace

const PortalInfo* portal_for(const uint8_t* ssid, size_t length) {
    for (const PortalInfo& p : kPortals)
        if (std::strlen(p.ssid) == length && (length == 0 || std::memcmp(p.ssid, ssid, length) == 0)) return &p;
    return nullptr;
}

Handled handle_join(const PortalInfo& portal, double notified_ms, uint32_t ifindex, const Claim& claim) {
    Join join;
    join.id = logx::new_id();
    join.start_ms = logx::mono_ms();
    logx::Entry("joined", &join.id).str("ssid", portal.ssid).str("portal", portal.id).num("notify_mono_ms", notified_ms).write();
    Outcome result{false, "network unreachable", nullptr};
    for (;;) {
        ++join.attempts;
        join.has_auth_start = join.has_auth_end = join.has_open = join.has_code = false;
        join.code.clear();
        Err err;
        if (attempt(ifindex, join, claim, result, err)) break;
        if (err.kind == Err::Unrecognized) {
            result = {false, "unrecognized portal", err.step};
            break;
        }
        if (logx::mono_ms() - join.start_ms < kRetryWindowMs && !win::pause(1000)) continue;
        result = {false, "network unreachable", nullptr};
        break;
    }
    const double now = logx::mono_ms();
    logx::Entry outcome("outcome", &join.id);
    outcome.boolean("ok", result.ok).str("result", result.result);
    if (result.step) outcome.str("step", result.step);
    if (join.has_code)
        outcome.str("code", join.code);
    else
        outcome.null("code");
    outcome.integer("attempts", join.attempts)
        .num_or_null("auth_ms", join.has_auth_start && join.has_auth_end, join.auth_end - join.auth_start)
        .num_or_null("open_ms", join.has_open, join.open_ms)
        .num("total_ms", now - join.start_ms)
        .write();

    std::string summary = result.result;
    if (result.step) summary += std::string(" (") + result.step + ")";
    if (join.has_code) summary += " code=" + join.code;
    const bool keep = claim.held();
    if (keep && !result.ok) {
        if (!probe_online(ifindex, join)) {
            std::string reason = result.result;
            if (result.step) reason += std::string(" at ") + result.step;
            if (!open_browser()) reason = "cannot open browser";
            logx::Entry("fallback", &join.id).str("reason", reason).write();
            summary += "; opened portal in browser";
        } else {
            summary += "; online anyway";
        }
    }
    logx::resources(&join.id);
    return Handled{keep, summary};
}
