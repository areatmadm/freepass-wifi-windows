# freepass-wifi (Windows fork)

Fork of [kecan0406/homebrew-freepass-wifi](https://github.com/kecan0406/homebrew-freepass-wifi), developing the Windows port with the original author's permission. The tool sends the KT_starbucks captive portal consent request on each join. The Windows port is experimental: several ports of the same agent are being compared, none has been tested at a store, and the only release channel is a draft GitHub Release (Rust first, C++ alongside).

## Layout

- `Sources/`, `Formula/`, `.github/workflows/release.yml`: the macOS program, its Homebrew formula and release workflow. Owned by upstream. Never edit them here; they change only by syncing from upstream. The fork's own `.github/workflows/windows-ci.yml` and `windows-release.yml` (Windows only, tags `win-v*`, draft releases) are the exception; never push a `v*` tag. `Sources/freepass-wifi.swift` is the reference the ports are translated from.
- `windows/<lang>/`: one self-contained port per directory, each with its own build script and scenario runner.
  - `csharp/`: one source tree, two builds: .NET Framework 4.8 (`build.ps1`) and .NET 11 Native AOT (`build-aot.ps1`).
  - `rust/`.
  - `cpp/`: MSVC, static CRT, hand-written parsers (no `std::regex`).
  - `python/`: standard library plus `ctypes`, packaged with PyInstaller (`onedir` default, `onefile` for comparison).
- `spec/portals.md`: per-portal constants (SSIDs, hosts, POST path, masking keys, request byte layout, outcome rules). `spec/log-schema.json`: the log line schema.
- `testdata/<portal>/`: response bundles, `scenarios.json` (expected outcomes) and `markers.json` (fake MAC/IP/ID that must never reach a log). Every response is hand-made and carries `synthetic` in its name.
- `tools/mock-portal/`: loopback server replaying `testdata/` (`server.py`) and its self-check (`selftest.py`).
- `tools/bench/`: `validate_log.py`, `report.py`, `compare.py`.
- `docs/porting-plan.md`: Windows design and open questions. `docs/measurements.md`: measured results and their conditions. `docs/teardown.md`: portal analysis (upstream).
- `README.md`: user docs in Korean, including the terms each request agrees to.
- `SKILLS.md`: step-by-step procedures for recurring tasks (verify or add a port, add a portal, compare, store test).
- `out/` and each port's `bin/`, `obj/`, `out/`, `target/`: build and measurement output. Never commit.

## Local work history

After completing a task, append a dated entry in Korean to the repository-root `HISTORY.md`. Record what changed and which checks ran. Create the file if needed. Git ignores this local record.

## Check before each commit

For each port you touched, build both flavors and run every scenario. Each `build.ps1` fails the release build if test-hook strings are in the exe. Each runner starts the mock portal per scenario, compares outcome, request order and request bytes, then runs `validate_log.py` and `report.py` over the logs.

```
# C# (.NET Framework)
powershell -File windows/csharp/build.ps1
python windows/csharp/run-scenarios.py

# C# (Native AOT)
powershell -File windows/csharp/build-aot.ps1
python windows/csharp/run-scenarios.py --aot

# Rust
powershell -File windows/rust/build.ps1
python windows/rust/run-scenarios.py
python windows/rust/diff-parse.py

# C++
powershell -File windows/cpp/build.ps1
python windows/cpp/run-scenarios.py
python windows/cpp/diff-parse.py

# Python (PyInstaller; run build.ps1 and check-release.py with plain `python`, not `python -I`)
powershell -File windows/python/build.ps1
python windows/python/run-scenarios.py            # --form onedir (default) | onefile | src
```

`--skip-slow` skips the two slow scenarios (the full run takes about two minutes). After changing `testdata/` or `tools/mock-portal/`, run `python tools/mock-portal/selftest.py` and every port's runner. To check a log by hand: `python tools/bench/validate_log.py <log>`.

The scenarios only prove agreement with synthetic responses and with the reference model in `selftest.py`. The real flow can only be verified at a store. The agent logs to `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`.

Do not run `on`, `off` or `run`, register the HKCU Run value, or change Wi-Fi state while developing. Only `status` and read-only queries are allowed. Test through the test build's `scenario` entry point against the mock portal.

## Release

GitHub Releases (draft, tags `win-v*`): the Rust port is the primary build and the C++ port is attached alongside. The C# and Python ports are not released. No other distribution channel and no code signing are chosen.

macOS releases are upstream's. Do not push `v*` tags or run `.github/workflows/release.yml` here: the workflow is the macOS release.

No `upstream` remote is configured. If a sync is needed, add one: `git remote add upstream https://github.com/kecan0406/homebrew-freepass-wifi.git`.

## Rules

- Requests match the browser's: header order, cookies, form encoding, HTTP/1.1. Which of these the portal checks is unknown. The byte layout is in `spec/portals.md`.
- Write HTTP directly on a socket. No WinHTTP, `HttpClient` or other high-level client: they guarantee neither header order nor the outgoing interface.
- Bind every connection to the Wi-Fi interface with `IP_UNICAST_IF` before `connect`, index in network byte order. If binding fails, send nothing.
- Act only when the joined SSID equals a listed one byte for byte and the agent's own probe is intercepted. Do not depend on the NCSI verdict.
- Data is only POSTed under `first.wifi.olleh.com/starbucks/`.
- On failure, open the portal in the browser. Never change NCSI registry settings to suppress the system's portal window.
- Handle only what the documented portal flow needs. No general-purpose URL or HTTP features.
- `FREEPASS_TEST_MAP` and the test entry points exist only in test builds. The release exe must not contain those strings; keep the check in each build script.
- Ports share no code. Only `spec/`, `testdata/` and `tools/` are shared.
- Add a category (enum case, error case, outcome) only where handling differs.
- Output is English system messages only: state, result, error. `on`, `off` and `status` print the resulting state; failures print `error: ...` to stderr. Explanations and terms go in the README.
- Logs follow `spec/log-schema.json`. Logged URLs mask `ID`, `ip`, `mac` and `ap_mac`. Never log request or response bodies, cookie values, raw `Location` headers or the BSSID.
- A new portal ships only after its terms link is verified, and the README lists only Wi-Fi with a verified link. Follow the survey procedure in `docs/porting-plan.md` and write `docs/portals/<name>.md`. Until its masking keys are settled, mask every query value. Never commit a raw HAR.
- Compare ports only with `tools/bench/compare.py` (interleaved, same conditions) and record conditions with the numbers in `docs/measurements.md`. Do not rank a difference the data cannot distinguish.
- Do not measure while another agent is building or running on the same machine.
