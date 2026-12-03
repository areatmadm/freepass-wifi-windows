#include "log.h"

#include "win.h"

extern "C" BOOLEAN NTAPI SystemFunction036(PVOID buffer, ULONG length);

namespace logx {

const char kVersion[] = "0.1.0";

namespace {

constexpr uint64_t kMaxBytes = 1024 * 1024;

LARGE_INTEGER g_freq;
LARGE_INTEGER g_start;
std::wstring g_path;

struct Sink {
    CRITICAL_SECTION lock;
    HANDLE file = INVALID_HANDLE_VALUE;
    uint64_t size = 0;
    bool ready = false;
};
Sink g_sink;

Sink& sink() {
    // Created on first use. The first line is written before any other thread exists.
    if (!g_sink.ready) {
        InitializeCriticalSection(&g_sink.lock);
        g_sink.ready = true;
    }
    return g_sink;
}

std::wstring numbered(const std::wstring& base, int n) { return base + L"." + std::to_wstring(n); }

// .1 -> .2, then the log -> .1. The oldest one is dropped.
void rotate(const std::wstring& base) {
    for (int i = 2; i >= 1; --i) {
        std::wstring target = numbered(base, i);
        DeleteFileW(target.c_str());
        MoveFileW((i == 1 ? base : numbered(base, i - 1)).c_str(), target.c_str());
    }
}

uint64_t file_size(const std::wstring& file) {
    WIN32_FILE_ATTRIBUTE_DATA data;
    if (!GetFileAttributesExW(file.c_str(), GetFileExInfoStandard, &data)) return 0;
    return (static_cast<uint64_t>(data.nFileSizeHigh) << 32) | data.nFileSizeLow;
}

void close_sink(Sink& s) {
    if (s.file != INVALID_HANDLE_VALUE) CloseHandle(s.file);
    s.file = INVALID_HANDLE_VALUE;
    s.size = 0;
}

void append(const std::string& line) {
    Sink& s = sink();
    EnterCriticalSection(&s.lock);
    const std::wstring file = path();
    if (s.file != INVALID_HANDLE_VALUE && s.size + line.size() > kMaxBytes) {
        close_sink(s);  // close before renaming
        rotate(file);
    }
    if (s.file == INVALID_HANDLE_VALUE) {
        size_t slash = file.find_last_of(L"\\/");
        if (slash != std::wstring::npos) CreateDirectoryW(file.substr(0, slash).c_str(), nullptr);
        if (file_size(file) + line.size() > kMaxBytes) rotate(file);
        // Append-only access: every write lands at the end, even next to another reader.
        s.file = CreateFileW(file.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_ALWAYS,
                             FILE_ATTRIBUTE_NORMAL, nullptr);
        s.size = s.file == INVALID_HANDLE_VALUE ? 0 : file_size(file);
    }
    if (s.file != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        if (WriteFile(s.file, line.data(), static_cast<DWORD>(line.size()), &written, nullptr) && written == line.size())
            s.size += written;
        else
            close_sink(s);
    }
    LeaveCriticalSection(&s.lock);
}

void escape(std::string& out, std::string_view text) {
    static const char hex[] = "0123456789abcdef";
    out += '"';
    for (unsigned char c : text) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20 || c >= 0x7f) {  // the log is plain ASCII
                    out += "\\u00";
                    out += hex[c >> 4];
                    out += hex[c & 15];
                } else {
                    out += static_cast<char>(c);
                }
        }
    }
    out += '"';
}

// "%.1f" without the C runtime's floating-point formatter (about 30 KB of the static CRT).
void append_fixed(std::string& out, double value) {
    uint64_t tenths = value > 0 && value < 1e15 ? static_cast<uint64_t>(value * 10.0 + 0.5) : 0;
    out += std::to_string(tenths / 10);
    out += '.';
    out += static_cast<char>('0' + tenths % 10);
}

void append_padded(std::string& out, unsigned value, int width) {
    std::string digits = std::to_string(value);
    for (int i = static_cast<int>(digits.size()); i < width; ++i) out += '0';
    out += digits;
}

}  // namespace

void start_clock() {
    if (g_freq.QuadPart == 0) {
        QueryPerformanceFrequency(&g_freq);
        QueryPerformanceCounter(&g_start);
    }
}

double mono_ms() {
    start_clock();
    LARGE_INTEGER now;
    QueryPerformanceCounter(&now);
    return static_cast<double>(now.QuadPart - g_start.QuadPart) * 1000.0 / static_cast<double>(g_freq.QuadPart);
}

std::string new_id() {
    unsigned char bytes[8] = {};
    if (!SystemFunction036(bytes, sizeof bytes)) {  // RtlGenRandom, exported by advapi32
        LARGE_INTEGER t;
        QueryPerformanceCounter(&t);
        for (int i = 0; i < 8; ++i) bytes[i] = static_cast<unsigned char>((t.QuadPart >> (i * 4)) ^ GetCurrentProcessId());
    }
    static const char hex[] = "0123456789abcdef";
    std::string id;
    for (unsigned char b : bytes) {
        id += hex[b >> 4];
        id += hex[b & 15];
    }
    return id;
}

const std::string& run_id() {
    static const std::string id = new_id();
    return id;
}

std::wstring path() {
    if (g_path.empty()) {
        wchar_t base[MAX_PATH + 2];
        DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", base, MAX_PATH);
        std::wstring dir;
        if (n > 0 && n < MAX_PATH) {
            dir.assign(base, n);
        } else {
            n = GetTempPathW(MAX_PATH, base);
            dir.assign(base, n > 0 && n < MAX_PATH ? n : 0);
            while (!dir.empty() && (dir.back() == L'\\' || dir.back() == L'/')) dir.pop_back();
        }
        g_path = dir + L"\\freepass-wifi\\freepass-wifi.log";
    }
    return g_path;
}

#ifdef TEST_HOOKS
void set_path(const std::wstring& p) { g_path = p; }
#endif

Entry::Entry(const char* event, const std::string* join) {
    win::Utc t = win::utc_now();
    line_ = "{\"v\":1,\"ts\":\"";
    append_padded(line_, t.year, 4);
    line_ += '-';
    append_padded(line_, t.month, 2);
    line_ += '-';
    append_padded(line_, t.day, 2);
    line_ += 'T';
    append_padded(line_, t.hour, 2);
    line_ += ':';
    append_padded(line_, t.minute, 2);
    line_ += ':';
    append_padded(line_, t.second, 2);
    line_ += '.';
    append_padded(line_, t.millis, 3);
    line_ += "Z\",\"mono_ms\":";
    append_fixed(line_, mono_ms());
    line_ += ",\"impl\":\"cpp\",\"ver\":\"";
    line_ += kVersion;
    line_ += "\",\"run\":\"";
    line_ += run_id();
    line_ += '"';
    if (join) {
        line_ += ",\"join\":";
        escape(line_, *join);
    }
    line_ += ",\"event\":\"";
    line_ += event;
    line_ += '"';
}

Entry& Entry::str(const char* name, std::string_view value) {
    line_ += ",\"";
    line_ += name;
    line_ += "\":";
    escape(line_, value);
    return *this;
}

Entry& Entry::null(const char* name) {
    line_ += ",\"";
    line_ += name;
    line_ += "\":null";
    return *this;
}

Entry& Entry::integer(const char* name, uint64_t value) {
    line_ += ",\"";
    line_ += name;
    line_ += "\":";
    line_ += std::to_string(value);
    return *this;
}

Entry& Entry::num(const char* name, double value) {
    line_ += ",\"";
    line_ += name;
    line_ += "\":";
    append_fixed(line_, value);
    return *this;
}

Entry& Entry::num_or_null(const char* name, bool present, double value) { return present ? num(name, value) : null(name); }

Entry& Entry::boolean(const char* name, bool value) {
    line_ += ",\"";
    line_ += name;
    line_ += value ? "\":true" : "\":false";
    return *this;
}

void Entry::write() {
    line_ += "}\n";
    append(line_);
}

void resources(const std::string* join) {
    win::Stats s = win::process_stats();
    Entry("resources", join).integer("rss_kb", s.rss_kb).num("cpu_ms", s.cpu_ms).integer("handles", s.handles).write();
}

}  // namespace logx
