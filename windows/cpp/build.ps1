# Builds windows\cpp with the MSVC Build Tools (cl.exe called directly; no CMake or Ninja needed).
#   bin\freepass-wifi.exe              release build (what would ship)
#   bin\test\freepass-wifi-test.exe    same flags + /DTEST_HOOKS (FREEPASS_TEST_MAP, scenario, wlan-info, ...)
#   bin\asan\freepass-wifi-asan.exe    test build with /fsanitize=address (-Asan)
# -Matrix builds the release sources with other flag sets and prints the sizes (README, "Size").
# -Regex builds the experiment with std::regex instead of the hand-written readers (README, "Parsing").
# Needs: Visual Studio Build Tools with the C++ x64 tools and a Windows SDK. cl.exe is found with
# vswhere and run inside the vcvars64.bat environment.
param([switch]$Release, [switch]$Test, [switch]$Asan, [switch]$Matrix, [switch]$Regex)
$ErrorActionPreference = 'Stop'
if (-not ($Release -or $Test -or $Asan -or $Matrix -or $Regex)) { $Release = $true; $Test = $true }

# ---- MSVC environment ---------------------------------------------------------------------------
function Enter-Msvc {
    if (Get-Command cl.exe -ErrorAction SilentlyContinue) { return }
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path $vswhere)) { throw 'vswhere.exe not found: install the Visual Studio Build Tools (C++ workload)' }
    $root = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $root) { throw 'no Visual Studio installation with the C++ x64 tools' }
    $vcvars = Join-Path $root 'VC\Auxiliary\Build\vcvars64.bat'
    if (-not (Test-Path $vcvars)) { throw "missing $vcvars" }
    $dump = cmd /c "`"$vcvars`" >nul 2>&1 && set"
    foreach ($line in $dump) {
        $i = $line.IndexOf('=')
        if ($i -gt 0) { Set-Item -Path ("Env:" + $line.Substring(0, $i)) -Value $line.Substring($i + 1) }
    }
    if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) { throw 'cl.exe not found after vcvars64.bat' }
}
Enter-Msvc
Set-Location $PSScriptRoot

# ---- flag sets ------------------------------------------------------------------------------------
$sources = 'text.cpp', 'parse_manual.cpp', 'log.cpp', 'win.cpp', 'http.cpp', 'portal.cpp', 'agent.cpp', 'main.cpp'
$libs = 'ws2_32.lib', 'wlanapi.lib', 'iphlpapi.lib', 'ole32.lib', 'uuid.lib', 'advapi32.lib', 'shell32.lib'
$always = '/nologo', '/std:c++17', '/W4', '/WX', '/utf-8', '/DWIN32_LEAN_AND_MEAN', '/DNOMINMAX', '/DUNICODE', '/D_UNICODE'
# Shipped: size-optimised, static CRT, whole-program optimisation, no exceptions, no RTTI, stack
# cookies and the /sdl checks, ASLR and DEP, unused code and duplicates folded by the linker.
$ship = @{
    C = @('/O1', '/GL', '/Gy', '/Gw', '/Zc:inline', '/MT', '/GS', '/sdl', '/GR-', '/D_HAS_EXCEPTIONS=0', '/DNDEBUG')
    L = @('/LTCG', '/OPT:REF,ICF', '/INCREMENTAL:NO', '/DYNAMICBASE', '/NXCOMPAT', '/HIGHENTROPYVA')
}

function Invoke-Cl([string]$Name, [string[]]$C, [string[]]$L, [string[]]$Src, [string]$Out) {
    $obj = "obj\$Name\"
    New-Item -ItemType Directory -Force $obj | Out-Null
    New-Item -ItemType Directory -Force (Split-Path $Out) | Out-Null
    $srcPaths = $Src | ForEach-Object { "src\$_" }
    $args = @($always) + $C + @("/Fo$obj", "/Fe$Out", "/Fd$obj") + $srcPaths + @('/link') + $L + $libs
    $log = & cl.exe @args 2>&1
    if ($LASTEXITCODE -ne 0) { ($log | Select-Object -First 40) | Out-String | Write-Host; throw "cl failed for $Name" }
    $warn = $log | Where-Object { $_ -match 'warning' }
    if ($warn) { $warn | Write-Host }
    "{0}  {1:N0} bytes" -f $Out, (Get-Item $Out).Length
}

# Strings that must not be in the shipped exe, searched as ASCII and as UTF-16 (both alignments).
function Assert-NoHooks([string]$Exe, [string[]]$Needles) {
    $bytes = [IO.File]::ReadAllBytes($Exe)
    $ascii = [Text.Encoding]::ASCII.GetString($bytes)
    $wide0 = [Text.Encoding]::Unicode.GetString($bytes)
    $wide1 = [Text.Encoding]::Unicode.GetString($bytes, 1, $bytes.Length - 1)
    foreach ($n in $Needles) {
        if ($ascii.Contains($n) -or $wide0.Contains($n) -or $wide1.Contains($n)) { throw "$Exe contains '$n'" }
    }
}
$hookStrings = 'FREEPASS_TEST_MAP', 'FREEPASS_TEST', 'TEST_HOOKS', 'disabled in the test build', 'not in the test map', 'wlan-info', 'ncsi-state', 'logfill', 'ipc-selftest', 'rotation test', 'loopback map', 'unknown portal id'

if ($Release) {
    $exe = Join-Path $PSScriptRoot 'bin\freepass-wifi.exe'
    Invoke-Cl 'release' $ship.C $ship.L $sources $exe
    Assert-NoHooks $exe $hookStrings
    'release build: no test-hook strings (ASCII and UTF-16 searched)'
}
if ($Test) {
    $exe = Join-Path $PSScriptRoot 'bin\test\freepass-wifi-test.exe'
    Invoke-Cl 'test' ($ship.C + '/DTEST_HOOKS') $ship.L ($sources + 'hooks.cpp') $exe
    # The check above is only worth something if the test build does contain them.
    $bytes = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($exe))
    if (-not $bytes.Contains('FREEPASS_TEST_MAP')) { throw 'test build lacks FREEPASS_TEST_MAP: the release check is vacuous' }
}
if ($Asan) {
    # AddressSanitizer: test hooks included, optimised like the release, debug info for the reports.
    $exe = Join-Path $PSScriptRoot 'bin\asan\freepass-wifi-asan.exe'
    $c = @('/O1', '/Zi', '/MT', '/GS', '/sdl', '/GR-', '/D_HAS_EXCEPTIONS=0', '/DTEST_HOOKS', '/fsanitize=address', '/D_DISABLE_VECTOR_ANNOTATION', '/D_DISABLE_STRING_ANNOTATION')
    $l = @('/INCREMENTAL:NO', '/DEBUG', '/DYNAMICBASE', '/NXCOMPAT')
    Invoke-Cl 'asan' $c $l ($sources + 'hooks.cpp') $exe
    $runtime = Get-ChildItem (Join-Path $env:VCToolsInstallDir 'bin\Hostx64\x64') -Filter 'clang_rt.asan_dynamic-x86_64.dll' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($runtime) { Copy-Item $runtime.FullName (Split-Path $exe) -Force; "copied $($runtime.Name) next to the exe" }
}
if ($Regex) {
    # std::regex needs exceptions and RTTI, so the comparison is against the same flags with the
    # hand-written readers (-Matrix names "eh+rtti"), not against the shipped flags.
    $c = @('/O1', '/GL', '/Gy', '/Gw', '/Zc:inline', '/MT', '/GS', '/sdl', '/EHsc', '/GR', '/DNDEBUG', '/DTEST_HOOKS')
    $swap = $sources | ForEach-Object { if ($_ -eq 'parse_manual.cpp') { 'parse_regex.cpp' } else { $_ } }
    Invoke-Cl 'regex' $c $ship.L ($swap + 'hooks.cpp') (Join-Path $PSScriptRoot 'out\matrix\regex-test.exe')
    Invoke-Cl 'manual-eh' $c $ship.L ($sources + 'hooks.cpp') (Join-Path $PSScriptRoot 'out\matrix\manual-eh-test.exe')
}
if ($Matrix) {
    $variants = [ordered]@{
        'O1 (shipped)'              = @{ C = $ship.C; L = $ship.L }
        'O2'                        = @{ C = ($ship.C | ForEach-Object { if ($_ -eq '/O1') { '/O2' } else { $_ } }); L = $ship.L }
        'O2 + Os'                   = @{ C = ($ship.C | ForEach-Object { if ($_ -eq '/O1') { '/O2' } else { $_ } }) + '/Os'; L = $ship.L }
        'Ox + Os'                   = @{ C = ($ship.C | ForEach-Object { if ($_ -eq '/O1') { '/Ox' } else { $_ } }) + '/Os'; L = $ship.L }
        'Od (no optimisation)'      = @{ C = ($ship.C | ForEach-Object { if ($_ -eq '/O1') { '/Od' } else { $_ } } | Where-Object { $_ -ne '/GL' }); L = ($ship.L | Where-Object { $_ -ne '/LTCG' }) }
        'dynamic CRT (/MD)'         = @{ C = ($ship.C | ForEach-Object { if ($_ -eq '/MT') { '/MD' } else { $_ } }); L = $ship.L }
        'no /GL, no /LTCG'          = @{ C = ($ship.C | Where-Object { $_ -ne '/GL' }); L = ($ship.L | Where-Object { $_ -ne '/LTCG' }) }
        'no /OPT:REF,ICF'           = @{ C = $ship.C; L = ($ship.L | ForEach-Object { if ($_ -eq '/OPT:REF,ICF') { '/OPT:NOREF,NOICF' } else { $_ } }) }
        'OPT:REF only (no ICF)'     = @{ C = $ship.C; L = ($ship.L | ForEach-Object { if ($_ -eq '/OPT:REF,ICF') { '/OPT:REF,NOICF' } else { $_ } }) }
        'no /Gy /Gw'                = @{ C = ($ship.C | Where-Object { $_ -ne '/Gy' -and $_ -ne '/Gw' }); L = $ship.L }
        'exceptions + RTTI on'      = @{ C = (($ship.C | Where-Object { $_ -ne '/GR-' -and $_ -ne '/D_HAS_EXCEPTIONS=0' }) + '/EHsc' + '/GR'); L = $ship.L }
        'no /GS, no /sdl'           = @{ C = (($ship.C | Where-Object { $_ -ne '/GS' -and $_ -ne '/sdl' }) + '/GS-'); L = $ship.L }
        '+ /guard:cf'               = @{ C = ($ship.C + '/guard:cf'); L = ($ship.L + '/GUARD:CF') }
        '+ /MANIFEST:NO'            = @{ C = $ship.C; L = ($ship.L + '/MANIFEST:NO') }
    }
    $rows = @()
    foreach ($key in $variants.Keys) {
        $v = $variants[$key]
        $safe = ($key -replace '[^A-Za-z0-9]+', '_')
        $out = Join-Path $PSScriptRoot "out\matrix\$safe.exe"
        $null = Invoke-Cl "m_$safe" $v.C $v.L $sources $out
        $rows += [pscustomobject]@{ variant = $key; bytes = (Get-Item $out).Length }
    }
    $rows | Format-Table -AutoSize | Out-String | Write-Host
    $rows | ConvertTo-Json | Set-Content (Join-Path $PSScriptRoot 'out\matrix\sizes.json')
}
