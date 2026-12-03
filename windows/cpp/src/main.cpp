// freepass-wifi for Windows: sends the KT_starbucks captive portal consent request on each join.
#include <winsock2.h>
#include <windows.h>

#include <cstring>
#include <string>

#include "agent.h"
#include "log.h"
#include "win.h"

#ifdef TEST_HOOKS
namespace hooks {
int dispatch(int argc, wchar_t** argv);  // -1: not a test command
}
#endif

namespace {

const char kUsage[] =
    "usage: freepass-wifi {on,off,status}\n"
    "\n"
    "  on      start sending the portal consent on each join\n"
    "  off     stop sending it\n"
    "  status  show whether it is on\n";

// Console output through WriteFile: no stdio and no printf machinery in the shipped exe.
void print(DWORD handle, const char* text) {
    DWORD written;
    WriteFile(GetStdHandle(handle), text, static_cast<DWORD>(std::strlen(text)), &written, nullptr);
}

int fail(const char* message) {
    print(STD_ERROR_HANDLE, (std::string("error: ") + message + "\n").c_str());
    return 1;
}

int report() {
    print(STD_OUTPUT_HANDLE, win::agent_running()          ? "freepass-wifi is on\n"
                             : win::autostart_registered() ? "freepass-wifi is on but not running\n"
                                                           : "freepass-wifi is off\n");
    return 0;
}

template <class Done>
bool wait_until(DWORD limit_ms, Done done) {
    const DWORD start = GetTickCount();
    while (!done()) {
        if (GetTickCount() - start > limit_ms) return false;
        Sleep(100);
    }
    return true;
}

bool stop_agent() {
    return !win::agent_running() || (win::signal_stop() && wait_until(10000, [] { return !win::agent_running(); }));
}

int command_on() {
    const std::wstring exe = win::exe_path();
    if (exe.empty()) return fail("cannot find the program path");
    std::wstring command = L"\"" + exe + L"\" run";
    if (!win::set_autostart(command)) return fail("cannot register autostart");
    if (!stop_agent()) return fail("cannot stop the running agent");
    STARTUPINFOW startup = {};
    startup.cb = sizeof startup;
    PROCESS_INFORMATION process = {};
    if (!CreateProcessW(exe.c_str(), &command[0], nullptr, nullptr, FALSE, DETACHED_PROCESS | CREATE_NO_WINDOW, nullptr, nullptr, &startup, &process))
        return fail("cannot start the agent");
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    if (!wait_until(5000, win::agent_running)) return fail("the agent did not start (see the log)");
    return report();
}

int command_off() {
    if (!win::clear_autostart()) return fail("cannot remove autostart");
    if (!stop_agent()) return fail("cannot stop the agent");
    return report();
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    logx::start_clock();
#ifdef TEST_HOOKS
    int code = hooks::dispatch(argc, argv);
    if (code >= 0) return code;
#endif
    const std::wstring first = argc == 2 ? argv[1] : L"";
    if (first == L"on") return command_on();
    if (first == L"off") return command_off();
    if (first == L"status") return report();
    if (first == L"run") return agent::run();
    if (first == L"-h" || first == L"--help") {
        print(STD_OUTPUT_HANDLE, kUsage);
        return 0;
    }
    print(STD_ERROR_HANDLE, kUsage);
    return 2;
}
