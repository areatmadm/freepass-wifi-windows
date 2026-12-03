// JSON Lines log (spec/log-schema.json, schema version 1), impl "cpp".
// The file stays open between lines; 1 MB rotates .log -> .1 -> .2. Logging never fails the program.
#pragma once
#include <cstdint>
#include <string>
#include <string_view>

namespace logx {

extern const char kVersion[];

void start_clock();  // first thing in main: mono_ms() counts from here
double mono_ms();
std::string new_id();  // 16 hex digits from the system RNG
const std::string& run_id();
std::wstring path();
#ifdef TEST_HOOKS
void set_path(const std::wstring& path);
#endif

class Entry {
public:
    Entry(const char* event, const std::string* join = nullptr);
    Entry& str(const char* name, std::string_view value);
    Entry& null(const char* name);
    Entry& integer(const char* name, uint64_t value);
    Entry& num(const char* name, double value);
    Entry& num_or_null(const char* name, bool present, double value);
    Entry& boolean(const char* name, bool value);
    void write();

private:
    std::string line_;
};

void resources(const std::string* join);  // rss_kb, cpu_ms, handles

}  // namespace logx
