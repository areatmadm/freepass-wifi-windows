# Builds windows\csharp: bin\freepass-wifi.exe (release) and bin\test\freepass-wifi-test.exe (test build).
# Form: .NET Framework 4.x console exe (see README.md for why not Native AOT / single file).
# The only tool needed is the Roslyn compiler that ships in the .NET SDK, plus the Framework that
# Windows 10/11 already has. No NuGet, no network.
param([switch]$Release, [switch]$Test)
$ErrorActionPreference = 'Stop'
if (-not $Release -and -not $Test) { $Release = $true; $Test = $true }

$root = $PSScriptRoot
$sources = Get-ChildItem (Join-Path $root 'src') -Filter *.cs | ForEach-Object { $_.FullName }
$csc = Get-ChildItem (Join-Path $env:ProgramFiles 'dotnet\sdk\*\Roslyn\bincore\csc.dll') |
    Sort-Object { [version]($_.FullName -replace '.*\\sdk\\([\d.]+)\\.*', '$1') } -Descending | Select-Object -First 1
if (-not $csc) { throw 'Roslyn csc.dll not found under the .NET SDK' }
$fx = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319'
$refs = 'mscorlib.dll', 'System.dll', 'System.Core.dll' | ForEach-Object { "-r:$(Join-Path $fx $_)" }

function Invoke-Csc($out, $defines) {
    New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
    $args = @($csc.FullName, '-nologo', '-noconfig', '-nostdlib', '-langversion:7.3', '-target:exe', '-platform:anycpu',
        '-optimize+', '-debug-', '-warn:4', '-warnaserror+', "-out:$out") + $refs
    if ($defines) { $args += "-define:$defines" }
    & dotnet @args @sources
    if ($LASTEXITCODE -ne 0) { throw "csc failed for $out" }
    "{0}  {1:N0} bytes" -f $out, (Get-Item $out).Length
}

if ($Release) {
    Invoke-Csc (Join-Path $root 'bin\freepass-wifi.exe') $null
    # The release build must not contain the test hook, in either string encoding.
    $bytes = [IO.File]::ReadAllBytes((Join-Path $root 'bin\freepass-wifi.exe'))
    $name = 'FREEPASS_TEST_MAP'
    $latin = [Text.Encoding]::ASCII.GetString($bytes)
    $wide = [Text.Encoding]::Unicode.GetString($bytes)
    $wide1 = [Text.Encoding]::Unicode.GetString($bytes, 1, $bytes.Length - 1)
    if ($latin.Contains($name) -or $wide.Contains($name) -or $wide1.Contains($name) -or $latin.Contains('FREEPASS_TEST')) {
        throw "release build contains $name"
    }
    "release build: no FREEPASS_TEST_MAP string (ASCII and UTF-16 searched)"
}
if ($Test) {
    Invoke-Csc (Join-Path $root 'bin\test\freepass-wifi-test.exe') 'TEST'
}
