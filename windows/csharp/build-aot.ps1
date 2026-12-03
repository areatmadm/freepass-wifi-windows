# Builds the Native AOT flavor (net11.0, win-x64) from the same src\*.cs as build.ps1.
#   bin\net11-aot\freepass-wifi.exe            release (no test code)
#   bin\net11-aot-test\freepass-wifi-test.exe  test build (TEST defined)
# Needs the .NET 11 SDK and the MSVC Build Tools (linker). Does not touch bin\freepass-wifi.exe (netfx).
param([switch]$Release, [switch]$Test)
$ErrorActionPreference = 'Stop'
if (-not $Release -and -not $Test) { $Release = $true; $Test = $true }
$proj = Join-Path $PSScriptRoot 'net11\freepass-wifi.csproj'

function Invoke-Publish($extra) {
    $time = Measure-Command { & dotnet publish $proj -c Release --nologo -v:q @extra | Out-Host }
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed" }
    "publish time: {0:N1} s (incremental restore/obj included)" -f $time.TotalSeconds
}

if ($Release) {
    Invoke-Publish @()
    $exe = Join-Path $PSScriptRoot 'bin\net11-aot\freepass-wifi.exe'
    "{0}  {1:N0} bytes" -f $exe, (Get-Item $exe).Length
    # Native AOT stores string literals as UTF-16 and overwrites the last character's high byte with the next
    # object's header, so the full name never matches; the prefix 'FREEPASS_TEST' is what is searched.
    # The release exe must not contain the test hook, in ASCII or UTF-16 (any alignment).
    $bytes = [IO.File]::ReadAllBytes($exe)
    $latin = [Text.Encoding]::ASCII.GetString($bytes)
    $wide0 = [Text.Encoding]::Unicode.GetString($bytes)
    $wide1 = [Text.Encoding]::Unicode.GetString($bytes, 1, $bytes.Length - 1)
    foreach ($name in 'FREEPASS_TEST_MAP', 'FREEPASS_TEST') {
        if ($latin.Contains($name) -or $wide0.Contains($name) -or $wide1.Contains($name)) { throw "release AOT build contains $name" }
    }
    "release AOT build: no FREEPASS_TEST string (ASCII and UTF-16 searched)"
}
if ($Test) {
    Invoke-Publish @('-p:TestBuild=true')
    $exe = Join-Path $PSScriptRoot 'bin\net11-aot-test\freepass-wifi-test.exe'
    "{0}  {1:N0} bytes" -f $exe, (Get-Item $exe).Length
}
