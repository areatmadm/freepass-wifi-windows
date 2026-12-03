// EXPERIMENT, not shipped: the five page readers with std::regex, to measure what std::regex
// costs in size and time against parse_manual.cpp. Built only by `build.ps1 -Regex` (needs
// exceptions and RTTI, which the shipped build switches off).
#include <regex>

#include "text.h"

namespace {

using Cre = std::cregex_iterator;

const std::regex& re(int which) {
    static const std::regex patterns[] = {
        std::regex(R"RX(["'](http://first\.wifi\.olleh\.com/webauth/redirection\w*\.php[^"']*)["'])RX"),
        std::regex(R"RX(document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)")RX"),
        std::regex(R"RX(<form\b([^>]*)>([\s\S]*?)</form>)RX", std::regex::icase),
        std::regex(R"RX(action="([^"]*)")RX", std::regex::icase),
        std::regex(R"RX(<input[^>]*name="([^"]+)"[^>]*value="([^"]*)")RX", std::regex::icase),
        std::regex(R"RX(data:\s*\{([\s\S]*?)\}\s*,\s*url:)RX"),
        std::regex(R"RX('(\w+)'\s*:\s*([^,\n]+))RX"),
        std::regex(R"RX("result_cd"\s*:\s*"(\w+)")RX"),
    };
    return patterns[which];
}

sv group(sv base, const std::cmatch& m, size_t i) { return sv(base.data() + m.position(i), static_cast<size_t>(m.length(i))); }

}  // namespace

bool branch_link(sv page, std::string& link) {
    std::cmatch m;
    if (!std::regex_search(page.data(), page.data() + page.size(), m, re(0))) return false;
    link.assign(m[1].first, m[1].second);
    return true;
}

void script_cookies(sv page, Fields& cookies) {
    for (Cre it(page.data(), page.data() + page.size(), re(1)), end; it != end; ++it) cookies.emplace_back((*it)[1].str(), (*it)[2].str());
}

bool hidden_form(sv page, std::string& action, Fields& fields) {
    std::cmatch form;
    if (!std::regex_search(page.data(), page.data() + page.size(), form, re(2))) return false;
    std::cmatch a;
    if (!std::regex_search(form[1].first, form[1].second, a, re(3))) return false;
    action.assign(a[1].first, a[1].second);
    for (Cre it(form[2].first, form[2].second, re(4)), end; it != end; ++it) assign(fields, (*it)[1].str(), (*it)[2].str());
    return true;
}

bool consent_block(sv page, sv& block) {
    std::cmatch m;
    if (!std::regex_search(page.data(), page.data() + page.size(), m, re(5))) return false;
    block = group(page, m, 1);
    return true;
}

void consent_pairs(sv block, std::vector<std::pair<sv, sv>>& pairs) {
    for (Cre it(block.data(), block.data() + block.size(), re(6)), end; it != end; ++it) pairs.emplace_back(group(block, *it, 1), group(block, *it, 2));
}

bool result_code(sv page, std::string& code) {
    std::cmatch m;
    if (!std::regex_search(page.data(), page.data() + page.size(), m, re(7))) return false;
    code.assign(m[1].first, m[1].second);
    return true;
}
