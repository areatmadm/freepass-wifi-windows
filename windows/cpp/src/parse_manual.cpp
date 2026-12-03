// The five page readers, written by hand. See parse_regex.cpp for the std::regex version that
// was measured against these (size and speed) and not shipped.
#include <cstring>

#include "ascii.h"
#include "text.h"

using ascii::is_space;
using ascii::is_word;
using ascii::lower;

static bool at(sv t, size_t p, sv literal) {
    return p <= t.size() && t.size() - p >= literal.size() && std::memcmp(t.data() + p, literal.data(), literal.size()) == 0;
}

// `literal` must be lower case.
static bool at_ci(sv t, size_t p, sv literal) {
    if (p > t.size() || t.size() - p < literal.size()) return false;
    for (size_t i = 0; i < literal.size(); ++i)
        if (lower(static_cast<unsigned char>(t[p + i])) != static_cast<unsigned char>(literal[i])) return false;
    return true;
}

static size_t find_ci(sv t, sv literal, size_t from) {
    if (literal.empty() || t.size() < literal.size()) return sv::npos;
    for (size_t p = from; p <= t.size() - literal.size(); ++p)
        if (at_ci(t, p, literal)) return p;
    return sv::npos;
}

static size_t skip_space(sv t, size_t p) {
    while (p < t.size() && is_space(static_cast<unsigned char>(t[p]))) ++p;
    return p;
}

// ---- page readers ----------------------------------------------------------------------------------
// Each reader is the hand-written equivalent of one Swift pattern. They follow the pattern's
// backtracking order (greedy and lazy parts). \w and \s and case folding are ASCII only.

// ["'](http://first\.wifi\.olleh\.com/webauth/redirection\w*\.php[^"']*)["']
bool branch_link(sv t, std::string& link) {
    static const sv prefix = "http://first.wifi.olleh.com/webauth/redirection";
    for (size_t i = 0; i < t.size(); ++i) {
        if (t[i] != '"' && t[i] != '\'') continue;
        size_t start = i + 1;
        if (!at(t, start, prefix)) continue;
        size_t p = start + prefix.size();
        while (p < t.size() && is_word(static_cast<unsigned char>(t[p]))) ++p;
        if (!at(t, p, ".php")) continue;
        p += 4;
        while (p < t.size() && t[p] != '"' && t[p] != '\'') ++p;
        if (p >= t.size()) return false;  // no quote after this point, so none can close a later start either
        link.assign(t.substr(start, p - start));
        return true;
    }
    return false;
}

// document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)"
void script_cookies(sv t, Fields& cookies) {
    static const sv mark = "document.cookie";
    size_t i = 0;
    while ((i = t.find(mark, i)) != sv::npos) {
        size_t p = skip_space(t, i + mark.size());
        if (p >= t.size() || t[p] != '=') { ++i; continue; }
        p = skip_space(t, p + 1);
        if (p >= t.size() || t[p] != '"') { ++i; continue; }
        size_t name = ++p;
        while (p < t.size() && t[p] != '=' && t[p] != ';' && t[p] != '"') ++p;
        if (p == name || p >= t.size() || t[p] != '=') { ++i; continue; }
        size_t value = p + 1, q = value;
        while (q < t.size() && t[q] != ';' && t[q] != '"') ++q;
        if (q >= t.size() || t[q] != '"') { ++i; continue; }
        cookies.emplace_back(std::string(t.substr(name, p - name)), std::string(t.substr(value, q - value)));
        i = q + 1;
    }
}

// <form\b([^>]*)>(.*?)</form>, then action="([^"]*)" in the first group and
// <input[^>]*name="([^"]+)"[^>]*value="([^"]*)" over the second. The input scan is bounded
// (tag length, number of tries) so a hostile page cannot make it quadratic; real pages never
// come near the limits.
static const size_t kTagLimit = 16 * 1024;
static const size_t kTryLimit = 20000;

bool hidden_form(sv t, std::string& action, Fields& fields) {
    size_t i = 0, gt = 0;
    for (;;) {
        i = find_ci(t, "<form", i);
        if (i == sv::npos) return false;
        size_t p = i + 5;
        if (p < t.size() && is_word(static_cast<unsigned char>(t[p]))) { ++i; continue; }  // \b
        gt = t.find('>', p);
        if (gt == sv::npos) return false;
        break;
    }
    sv attrs = t.substr(i + 5, gt - (i + 5));
    size_t content = gt + 1;
    size_t end = find_ci(t, "</form>", content);
    if (end == sv::npos) return false;
    sv inner = t.substr(content, end - content);

    size_t a = find_ci(attrs, "action=\"", 0);
    if (a == sv::npos) return false;
    size_t aq = attrs.find('"', a + 8);
    if (aq == sv::npos) return false;
    action.assign(attrs.substr(a + 8, aq - (a + 8)));

    size_t tries = 0, from = 0;
    size_t memo_from = 0, memo_at = 0;  // no '>' in [memo_from, memo_at); inner[memo_at] is '>' or the end
    bool memo = false;
    auto next_gt = [&](size_t pos) {
        if (!memo || pos < memo_from || pos > memo_at) {
            size_t f = inner.find('>', pos);
            memo_from = pos;
            memo_at = f == sv::npos ? inner.size() : f;
            memo = true;
        }
        return memo_at;
    };
    while ((i = find_ci(inner, "<input", from)) != sv::npos) {
        size_t body = i + 6;
        size_t e = next_gt(body);  // the first [^>]* ends at or before here
        from = i + 1;
        if (e < body || e - body > kTagLimit || e - body < 6) continue;
        bool matched = false;
        for (size_t k = e - 6;; --k) {  // greedy: the last name=" first
            if (at_ci(inner, k, "name=\"")) {
                if (++tries > kTryLimit) return true;  // give up with what was read
                size_t ns = k + 6;
                size_t q1 = inner.find('"', ns);
                if (q1 != sv::npos && q1 > ns && q1 - ns <= kTagLimit) {
                    size_t e2 = next_gt(q1 + 1);
                    if (e2 >= q1 + 1 + 7 && e2 - (q1 + 1) <= kTagLimit) {
                        for (size_t m = e2 - 7;; --m) {  // greedy again: the last value=" first
                            if (at_ci(inner, m, "value=\"")) {
                                size_t q2 = inner.find('"', m + 7);
                                if (q2 != sv::npos) {
                                    assign(fields, inner.substr(ns, q1 - ns), inner.substr(m + 7, q2 - (m + 7)));
                                    from = q2 + 1;
                                    matched = true;
                                    break;
                                }
                            }
                            if (m == q1 + 1) break;
                        }
                    }
                }
                if (matched) break;
            }
            if (k == body) break;
        }
    }
    return true;
}

// data:\s*\{(.*?)\}\s*,\s*url:
bool consent_block(sv t, sv& block) {
    size_t i = 0;
    while ((i = t.find("data:", i)) != sv::npos) {
        size_t p = skip_space(t, i + 5);
        if (p >= t.size() || t[p] != '{') { ++i; continue; }
        size_t open = p + 1;
        // Lazy (.*?): the first '}' followed by \s*,\s*url:. When none exists after this
        // 'data:', none exists after a later one either, so one pass is enough.
        for (size_t j = open; j < t.size(); ++j) {
            if (t[j] != '}') continue;
            size_t q = skip_space(t, j + 1);
            if (q >= t.size() || t[q] != ',') continue;
            q = skip_space(t, q + 1);
            if (at(t, q, "url:")) {
                block = t.substr(open, j - open);
                return true;
            }
        }
        return false;
    }
    return false;
}

// '(\w+)'\s*:\s*([^,\n]+)
void consent_pairs(sv t, std::vector<std::pair<sv, sv>>& pairs) {
    size_t i = 0;
    while (i < t.size()) {
        if (t[i] != '\'') { ++i; continue; }
        size_t ks = i + 1, p = ks;
        while (p < t.size() && is_word(static_cast<unsigned char>(t[p]))) ++p;
        if (p == ks || p >= t.size() || t[p] != '\'') { ++i; continue; }
        sv key = t.substr(ks, p - ks);
        p = skip_space(t, p + 1);
        if (p >= t.size() || t[p] != ':') { ++i; continue; }
        size_t colon = p;
        size_t v = skip_space(t, colon + 1);  // greedy \s*; back off while [^,\n]+ cannot start there
        auto blocked = [&](size_t x) { return x >= t.size() || t[x] == ',' || t[x] == '\n'; };
        while (v > colon + 1 && blocked(v)) --v;
        if (blocked(v)) { ++i; continue; }
        size_t e = v;
        while (e < t.size() && t[e] != ',' && t[e] != '\n') ++e;
        pairs.emplace_back(key, t.substr(v, e - v));
        i = e;
    }
}

// "result_cd"\s*:\s*"(\w+)"
bool result_code(sv t, std::string& code) {
    static const sv mark = "\"result_cd\"";
    size_t i = 0;
    while ((i = t.find(mark, i)) != sv::npos) {
        size_t p = skip_space(t, i + mark.size());
        if (p >= t.size() || t[p] != ':') { ++i; continue; }
        p = skip_space(t, p + 1);
        if (p >= t.size() || t[p] != '"') { ++i; continue; }
        size_t s = ++p;
        while (p < t.size() && is_word(static_cast<unsigned char>(t[p]))) ++p;
        if (p == s || p >= t.size() || t[p] != '"') { ++i; continue; }
        code.assign(t.substr(s, p - s));
        return true;
    }
    return false;
}
