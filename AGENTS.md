# freepass-wifi (Windows)

Windows port of [freepass-wifi/freepass-wifi](https://github.com/freepass-wifi/freepass-wifi) (the macOS original by kecan0406), developed with the original author's permission. This repository lives at `freepass-wifi/freepass-wifi-windows` and is no longer a GitHub fork. The tool sends the KT_starbucks captive portal consent request on each join. The Windows port is experimental and written in Rust. A first store test on one laptop was reported successful (port, SSID and conditions are not recorded yet), and the only release channel is GitHub Releases. Earlier C#, C++ and Python ports were removed once Rust was chosen; they are in the history at commit `b787956`.

## Layout

- `.github/workflows/windows-ci.yml` (build and scenarios) and `windows-release.yml` (tags `vX.Y.Z`, published releases; `vX.Y.Z-suffix` as prereleases).
- The macOS program is not in this repository. The port is translated from `Sources/freepass-wifi.swift` in [freepass-wifi/freepass-wifi-macos](https://github.com/freepass-wifi/freepass-wifi-macos) (the same file was in this repository's history until it was removed).
- `windows/rust/`: the port, with its own build script (`build.ps1`) and scenario runner (`run-scenarios.py`, `diff-parse.py`). Windows crate, static CRT, hand-written parsers.
- `spec/portals.md`: per-portal constants (SSIDs, hosts, POST path, masking keys, request byte layout, outcome rules). `spec/log-schema.json`: the log line schema.
- `testdata/<portal>/`: response bundles, `scenarios.json` (expected outcomes) and `markers.json` (fake MAC/IP/ID that must never reach a log). Every response is hand-made and carries `synthetic` in its name.
- `tools/mock-portal/`: loopback server replaying `testdata/` (`server.py`) its self-check (`selftest.py`) and `build.ps1` (PyInstaller one-file exe into `out/survey-exe/`, never committed).
- `tools/survey/`: field collector for unsurveyed portals (`collect.py`: GET-only probe and page capture, HAR summary; masked summaries, raw output stays local) and its self-check (`selftest.py`).
- `tools/bench/`: `validate_log.py`, `report.py`, `compare.py` (`compare.py` was used to compare the removed ports; its other entries point at builds that no longer exist).
- `docs/porting-plan.md`: Windows design and open questions. `docs/measurements.md`: measured results and their conditions. `docs/teardown.md`: portal analysis (upstream).
- `README.md`: user docs in Korean, including the terms each request agrees to.
- `SKILLS.md`: step-by-step procedures for recurring tasks (verify the port, add a portal, release, store test).
- `out/` and `windows/rust/`'s `bin/`, `out/`, `target/`: build and measurement output. Never commit.

## Local work history

After completing a task, append a dated entry in Korean to the repository-root `HISTORY.md`. Record what changed and which checks ran. Create the file if needed. Git ignores this local record.

## Check before each commit

If you touched the port, build both flavors and run every scenario. Each `build.ps1` fails the release build if test-hook strings are in the exe. Each runner starts the mock portal per scenario, compares outcome, request order and request bytes, then runs `validate_log.py` and `report.py` over the logs.

```
# Rust
powershell -File windows/rust/build.ps1
python windows/rust/run-scenarios.py
python windows/rust/diff-parse.py
```

`--skip-slow` skips the two slow scenarios (the full run takes about two minutes). After changing `testdata/` or `tools/mock-portal/`, run `python tools/mock-portal/selftest.py`, `python tools/survey/selftest.py` and the Rust runner. After changing `tools/survey/`, run `python tools/survey/selftest.py`. To check a log by hand: `python tools/bench/validate_log.py <log>`.

The scenarios only prove agreement with synthetic responses and with the reference model in `selftest.py`. The real flow can only be verified at a store. The agent logs to `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`.

Do not run `on`, `off` or `run`, register the HKCU Run value, or change Wi-Fi state while developing. Only `status` and read-only queries are allowed. Test through the test build's `scenario` entry point against the mock portal.

## Release

GitHub Releases carry the Rust exe as `freepass-wifi-windows-x64.zip` with a `sha256sum`-style `.sha256`, the format the project's one-line installer (`install.ps1` in [freepass-wifi/freepass-wifi](https://github.com/freepass-wifi/freepass-wifi), planned) reads from the latest release. A `vX.Y.Z` tag publishes a release and marks it latest; `vX.Y.Z-suffix` publishes a prerelease. The tag's `X.Y.Z` must equal `version` in `windows/rust/Cargo.toml`. Pushing a tag is outward-facing: only on the user's request. No code signing is chosen.

macOS and Linux releases live in their own repositories. Shared rules for every OS: [CONTRIBUTING.md](https://github.com/freepass-wifi/freepass-wifi/blob/main/CONTRIBUTING.md).

## Rules

- Requests match the browser's: header order, cookies, form encoding, HTTP/1.1. Which of these the portal checks is unknown. The byte layout is in `spec/portals.md`.
- Write HTTP directly on a socket. No WinHTTP, `HttpClient` or other high-level client: they guarantee neither header order nor the outgoing interface.
- Bind every connection to the Wi-Fi interface with `IP_UNICAST_IF` before `connect`, index in network byte order. If binding fails, send nothing.
- Act only when the joined SSID equals a listed one byte for byte and the agent's own probe is intercepted. Do not depend on the NCSI verdict.
- Data is only POSTed under `first.wifi.olleh.com/starbucks/`.
- On failure, open the portal in the browser. Never change NCSI registry settings to suppress the system's portal window.
- Handle only what the documented portal flow needs. No general-purpose URL or HTTP features.
- `FREEPASS_TEST_MAP` and the test entry points exist only in test builds. The release exe must not contain those strings; keep the check in each build script.
- Add a category (enum case, error case, outcome) only where handling differs.
- Output is English system messages only: state, result, error. `on`, `off` and `status` print the resulting state; failures print `error: ...` to stderr. Explanations and terms go in the README.
- Logs follow `spec/log-schema.json`. Logged URLs mask `ID`, `ip`, `mac` and `ap_mac`. Never log request or response bodies, cookie values, raw `Location` headers or the BSSID.
- A new portal ships only after its terms link is verified, and the README lists only Wi-Fi with a verified link. Follow the survey procedure in `docs/porting-plan.md` and write `docs/portals/<name>.md`. Until its masking keys are settled, mask every query value. Never commit a raw HAR.
- Compare builds only with `tools/bench/compare.py` (interleaved, same conditions) and record conditions with the numbers in `docs/measurements.md`. Do not rank a difference the data cannot distinguish.
- Do not measure while another agent is building or running on the same machine.
