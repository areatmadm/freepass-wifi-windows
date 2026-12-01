# freepass-wifi

macOS agent that sends the KT_starbucks captive portal consent request on each join, so the portal window never appears. One Swift file, built by a Homebrew formula and run by `brew services`.

## Layout

- `Sources/freepass-wifi.swift`: the whole program. CLI (`on`, `off`, `status`, hidden `run`), stage watcher, HTTP client, portal flow.
- `Formula/freepass-wifi.rb`: builds the tagged release (or `--HEAD`) with `swiftc` and defines the launchd service. The repo is the tap, hence the `homebrew-` name.
- `README.md`: user docs in Korean, including the terms each request agrees to.
- `docs/teardown.md`: portal and macOS analysis in Korean.

## Check before each commit

```
swiftc -O -swift-version 5 -module-name FreepassWifi -o "$TMPDIR/freepass-wifi" Sources/freepass-wifi.swift
"$TMPDIR/freepass-wifi" --help
ruby -c Formula/freepass-wifi.rb
```

There is no test suite. The portal flow can only be verified at a store; the service logs to `$(brew --prefix)/var/log/freepass-wifi.log`.
Do not run `freepass-wifi on` or `off` while developing: they restart or stop the installed service. `status` is read-only.

## Release

1. Tag `vX.Y.Z` on main and push the tag.
2. `curl -sL https://github.com/kecan0406/homebrew-freepass-wifi/archive/refs/tags/vX.Y.Z.tar.gz | shasum -a 256`
3. Set `url` and `sha256` in the formula, commit, push.

## Rules

- Requests match the browser's: header order, cookies, form encoding, HTTP/1.1. Which of these the portal checks is unknown.
- Bind every connection to the Wi-Fi interface with `IP_BOUND_IF`. Never call `CNMarkPortalOffline`. On failure, open the portal in the browser.
- Data is only POSTed under `first.wifi.olleh.com/starbucks/`.
- Act only when the stage is `ThirdPartyApp`; that already limits the agent to the claimed SSIDs.
- Handle only what the documented portal flow needs. No general-purpose URL or HTTP features.
- Add a category (enum case, error case, outcome) only where handling differs.
- Output is English system messages only: state, result, error. `on`, `off` and `status` print the resulting state; failures print `error: ...` to stderr. Explanations and terms go in the README.
- Logged URLs mask `ID`, `ip`, `mac` and `ap_mac`.
