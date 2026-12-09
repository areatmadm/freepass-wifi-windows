# Procedures

Repeatable tasks in this repository, as short checklists. Rules live in `CLAUDE.md` and the commands in `AGENTS.md`; this file only orders the steps and does not repeat them. A step that cannot be done here (a store, a real portal) is marked **field**.

## Verify the port

1. Build both flavors with `windows/rust/build.ps1`. A failed build can be the test-hook string check failing.
2. Run `windows/rust/run-scenarios.py`. Full run is about two minutes; `--skip-slow` for a quick pass.
3. Also `windows/rust/diff-parse.py`.
4. Check a log by hand: `python tools/bench/validate_log.py <log>`.
5. Only `status` and the test build's `scenario` entry point. Never `on`, `off`, `run`, the HKCU Run value or Wi-Fi state.

Passing proves agreement with synthetic responses only.

## Change shared test data or the mock portal

1. Edit `testdata/` or `tools/mock-portal/`. Keep `synthetic` in every response name and the fake values in `markers.json`.
2. `python tools/mock-portal/selftest.py`.
3. Run the Rust runner.

## Change request bytes, masking or log fields

1. Update `spec/portals.md` or `spec/log-schema.json` first.
2. Change the Rust port, then verify it.
3. Confirm no marker value reaches a log (`validate_log.py` does this).

## Add a portal

1. Survey procedure in `docs/porting-plan.md`; write `docs/portals/<name>.md`. Never commit a raw HAR.
2. Verify the terms link. Without a verified link the portal stays out of the README.
3. Until masking keys are settled, mask every query value.
4. Add `testdata/<portal>/` (scenarios, markers, synthetic responses) and extend the spec, mock portal and the Rust port.

## Compare builds

1. Nothing else building or running on the machine; no other agent working.
2. `tools/bench/compare.py` (interleaved, same conditions). Its entries for the removed ports point at builds that no longer exist; edit the table for what you compare (for example two Rust builds snapshotted with `--snapshot`).
3. Record numbers with their conditions in `docs/measurements.md`. Do not rank differences the data cannot distinguish.

## Release builds

1. Windows tags are `win-v*` only, through `windows-release.yml` (draft releases). Do not push `v*` tags until `windows-release.yml` handles them (issue #4).
2. The release carries the Rust exe; no other channel and no signing. Do not change these without the user.
3. Do not commit `out/` or any `bin/`, `obj/`, `out/`, `target/`.

## Store test (**field**)

1. Build the release exe (or take the draft release's zip) and record its SHA-256.
2. `status` first. Then `on`, join the SSID, observe the portal window, internet and time, then `off`.
3. Copy the log (`%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`) per device and run.
4. Bring back logs and notes, not response bodies or HARs.
5. Record results in `docs/measurements.md` or the README limits list, not as a passed scenario.

## Finish a task

1. Run the checks that apply (above).
2. Append a dated Korean entry to `HISTORY.md` (what changed, which checks ran). Git ignores it.
3. Commit only when asked.
