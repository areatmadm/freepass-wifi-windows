#include "text.h"

#include "ascii.h"

// ---- fields --------------------------------------------------------------------------------------

void assign(Fields& fields, sv key, sv value) {
    for (Field& f : fields)
        if (f.first == key) {
            f.second.assign(value);
            return;
        }
    fields.emplace_back(std::string(key), std::string(value));
}

const std::string* lookup(const Fields& fields, sv key) {
    for (const Field& f : fields)
        if (f.first == key) return &f.second;
    return nullptr;
}

bool ieq(sv a, sv b) {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i)
        if (ascii::lower(static_cast<unsigned char>(a[i])) != ascii::lower(static_cast<unsigned char>(b[i]))) return false;
    return true;
}

// Letters, digits and _ . - ~ stay; a space becomes +; every other byte becomes %XX (upper case).
std::string quote_plus(sv text) {
    static const char hex[] = "0123456789ABCDEF";
    std::string out;
    out.reserve(text.size());
    for (unsigned char c : text) {
        if (ascii::is_word(c) || c == '.' || c == '-' || c == '~') {
            out += static_cast<char>(c);
        } else if (c == ' ') {
            out += '+';
        } else {
            out += '%';
            out += hex[c >> 4];
            out += hex[c & 15];
        }
    }
    return out;
}

std::string urlencode(const Fields& fields) {
    std::string out;
    for (const Field& f : fields) {
        if (!out.empty()) out += '&';
        out += quote_plus(f.first);
        out += '=';
        out += quote_plus(f.second);
    }
    return out;
}

// ---- addresses -----------------------------------------------------------------------------------

Address::Address(sv url) {
    sv rest = url;
    size_t sep = rest.find("://");
    if (sep != sv::npos && rest.substr(0, sep).find_first_of("/?#") == sv::npos) {
        for (char c : rest.substr(0, sep)) scheme += static_cast<char>(ascii::lower(static_cast<unsigned char>(c)));
        rest.remove_prefix(sep + 3);
        size_t end = rest.find_first_of("/?#");
        if (end == sv::npos) end = rest.size();
        host.assign(rest.substr(0, end));
        rest.remove_prefix(end);
    }
    size_t hash = rest.find('#');
    if (hash != sv::npos) rest = rest.substr(0, hash);
    size_t mark = rest.find('?');
    if (mark != sv::npos) {
        query.assign(rest.substr(mark + 1));
        rest = rest.substr(0, mark);
    }
    path.assign(rest);
}

std::string join_url(sv base, sv reference) {
    if (!Address(reference).scheme.empty()) return std::string(reference);
    Address origin(base);
    if (!reference.empty() && reference[0] == '/') return origin.root() + std::string(reference);
    size_t slash = origin.path.rfind('/');
    std::string directory = slash == std::string::npos ? "/" : origin.path.substr(0, slash + 1);
    return origin.root() + directory + std::string(reference);
}

static bool secret_key(sv key) { return key == "ID" || key == "ip" || key == "mac" || key == "ap_mac"; }

std::string log_url(sv url) {
    constexpr size_t kLimit = 2000;
    Address target(url);
    std::string query;
    size_t p = 0;
    while (p <= target.query.size()) {
        size_t amp = target.query.find('&', p);
        if (amp == std::string::npos) amp = target.query.size();
        sv pair = sv(target.query).substr(p, amp - p);
        p = amp + 1;
        if (pair.empty()) continue;
        if (!query.empty()) query += '&';
        size_t eq = pair.find('=');
        if (eq != sv::npos && secret_key(pair.substr(0, eq))) {
            query.append(pair.substr(0, eq));
            query += "=<masked>";
        } else {
            query.append(pair);
        }
    }
    target.query = query;
    static const char hex[] = "0123456789ABCDEF";
    std::string out;
    bool cut = false;
    for (unsigned char c : target.str()) {
        if (out.size() + 3 > kLimit) {
            cut = true;
            break;
        }
        if (c <= 0x20 || c >= 0x7f || c == '"' || c == '\\') {
            out += '%';
            out += hex[c >> 4];
            out += hex[c & 15];
        } else {
            out += static_cast<char>(c);
        }
    }
    if (cut) {
        // Never leave half of a "key=<masked>" behind: drop the last, possibly partial, parameter.
        size_t boundary = out.find_last_of("&?");
        if (boundary != std::string::npos && out.find('?') != std::string::npos) out.resize(boundary);
    }
    return out;
}
