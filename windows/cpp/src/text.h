// Strings, addresses and the five page readers of the documented portal flow.
// Every reader works on raw bytes and checks every index; none of them throws.
#pragma once
#include <cstddef>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

using sv = std::string_view;
using Field = std::pair<std::string, std::string>;
using Fields = std::vector<Field>;

// ---- fields ------------------------------------------------------------------------------------
void assign(Fields& fields, sv key, sv value);  // replaces in place, else appends
const std::string* lookup(const Fields& fields, sv key);
bool ieq(sv a, sv b);  // ASCII case-insensitive equality
std::string quote_plus(sv text);
std::string urlencode(const Fields& fields);

// ---- addresses -----------------------------------------------------------------------------------
struct Address {
    std::string scheme, host, path, query;
    explicit Address(sv url);
    std::string root() const { return scheme + "://" + host; }
    std::string str() const { return root() + path + (query.empty() ? "" : "?" + query); }
};
std::string join_url(sv base, sv reference);
// The URL as it may appear in the log: ID, ip, mac and ap_mac values replaced by <masked>
// (also when empty), everything outside printable ASCII percent-encoded, at most 2000 bytes.
std::string log_url(sv url);

// ---- page readers (the five patterns of Sources/freepass-wifi.swift) ---------------------------
bool branch_link(sv page, std::string& link);
void script_cookies(sv page, Fields& cookies);  // every match, in order
bool hidden_form(sv page, std::string& action, Fields& fields);
bool consent_block(sv page, sv& block);
void consent_pairs(sv block, std::vector<std::pair<sv, sv>>& pairs);  // raw (key, value)
bool result_code(sv page, std::string& code);
