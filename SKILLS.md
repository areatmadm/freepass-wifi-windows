# Procedures

Repeatable tasks in this repository, as short checklists. Rules live in `CLAUDE.md` and the commands in `AGENTS.md`; this file only orders the steps and does not repeat them. A step that cannot be done here (a store, a real portal) is marked **field**.

## Verify a port

1. Build both flavors with the port's `build.ps1` (C# also `build-aot.ps1`). A failed build can be the test-hook string check failing.
2. Run the port's `run-scenarios.py` (add `--aot`, `--form` where the port has them). Full run is about two minutes; `--skip-slow` for a quick pass.
3. Rust and C++: also `diff-parse.py`.
4. Check a log by hand: `python tools/bench/validate_log.py <log>`.
5. Only `status` and the test build's `scenario` entry point. Never `on`, `off`, `run`, the HKCU Run value or Wi-Fi state.

Passing proves agreement with synthetic responses only.

## Change shared test data or the mock portal

1. Edit `testdata/` or `tools/mock-portal/`. Keep `synthetic` in every response name and the fake values in `markers.json`.
2. `python tools/mock-portal/selftest.py`.
3. Run every port's runner. A change to one port's expected outcome is a change to all.

## Change request bytes, masking or log fields

1. Update `spec/portals.md` or `spec/log-schema.json` first.
2. Change each port separately (no shared code), then verify each.
3. Confirm no marker value reaches a log (`validate_log.py` does this).

## Add a port

1. Own directory under `windows/<lang>/` with a build script and a scenario runner, same flavors and checks as the others.
2. Raw sockets, `IP_UNICAST_IF` before `connect`, same mutex and Run value names (so one port runs at a time).
3. The build script fails the release build if test-hook strings are in the exe.
4. All scenarios pass, then add the port to `README.md` (status table), `AGENTS.md` (layout, check commands) and `.github/workflows/windows-ci.yml`.

## Add a portal

1. Survey procedure in `docs/porting-plan.md`; write `docs/portals/<name>.md`. Never commit a raw HAR.
2. Verify the terms link. Without a verified link the portal stays out of the README.
3. Until masking keys are settled, mask every query value.
4. Add `testdata/<portal>/` (scenarios, markers, synthetic responses) and extend the spec, mock portal and every port.

## Compare ports

1. Nothing else building or running on the machine; no other agent working.
2. `tools/bench/compare.py` (interleaved, same conditions).
3. Record numbers with their conditions in `docs/measurements.md`. Do not rank differences the data cannot distinguish.

## Release builds

1. Windows tags are `win-v*` only, through `windows-release.yml` (draft releases). Never push `v*` tags or run `release.yml`.
2. Rust is the primary release and C++ is attached alongside; no other channel and no signing. Do not change these without the user.
3. Do not commit `out/` or any `bin/`, `obj/`, `out/`, `target/`.

## Store test (**field**)

1. Build release exes, record their SHA-256, one port at a time.
2. `status` first. Then `on`, join the SSID, observe the portal window, internet and time, then `off`.
3. Copy the log (`%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`) per port before switching.
4. Bring back logs and notes, not response bodies or HARs.
5. Record results in `docs/measurements.md` or the README limits list, not as a passed scenario.

## Finish a task

1. Run the checks that apply (above).
2. Append a dated Korean entry to `HISTORY.md` (what changed, which checks ran). Git ignores it.
3. Commit only when asked.
