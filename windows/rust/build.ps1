# Builds windows\rust: bin\freepass-wifi.exe (release) and bin\test\freepass-wifi-test.exe (release + test-hooks).
# Needs rustup's stable-x86_64-pc-windows-msvc and the MSVC Build Tools. Network is needed once, for the
# windows crate (cargo fetches it from crates.io).
param([switch]$Release, [switch]$Test)
$ErrorActionPreference = 'Stop'
if (-not $Release -and -not $Test) { $Release = $true; $Test = $true }
$cargoBin = Join-Path $env:USERPROFILE '.cargo\bin'
if (-not (Get-Command cargo -ErrorAction SilentlyContinue) -and (Test-Path $cargoBin)) { $env:Path += ";$cargoBin" }

Push-Location $PSScriptRoot
try {
    function Copy-Out($from, $to) {
        New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
        Copy-Item $from $to -Force
        "{0}  {1:N0} bytes" -f $to, (Get-Item $to).Length
    }
    if ($Release) {
        cargo build --release
        if ($LASTEXITCODE -ne 0) { throw 'cargo build --release failed' }
        $exe = Join-Path $PSScriptRoot 'bin\freepass-wifi.exe'
        Copy-Out 'target\release\freepass-wifi.exe' $exe
        # The release binary must not contain the test hooks, in ASCII (Rust strings) or UTF-16.
        $bytes = [IO.File]::ReadAllBytes($exe)
        $ascii = [Text.Encoding]::ASCII.GetString($bytes)
        $wide0 = [Text.Encoding]::Unicode.GetString($bytes)
        $wide1 = [Text.Encoding]::Unicode.GetString($bytes, 1, $bytes.Length - 1)
        foreach ($needle in 'FREEPASS_TEST_MAP', 'FREEPASS_TEST', 'test-hooks', 'disabled in the test build', 'host not in the test map') {
            if ($ascii.Contains($needle) -or $wide0.Contains($needle) -or $wide1.Contains($needle)) {
                throw "release build contains '$needle'"
            }
        }
        'release build: no test-hook strings (ASCII and UTF-16 searched)'
    }
    if ($Test) {
        cargo build --release --features test-hooks --target-dir target\test
        if ($LASTEXITCODE -ne 0) { throw 'cargo build (test-hooks) failed' }
        Copy-Out 'target\test\release\freepass-wifi.exe' (Join-Path $PSScriptRoot 'bin\test\freepass-wifi-test.exe')
    }
} finally {
    Pop-Location
}
