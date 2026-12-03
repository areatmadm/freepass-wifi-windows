# Builds windows\python with PyInstaller 6 (user-site install: run with the plain `python`, not `python -I`).
#
#   powershell -File build.ps1                      both forms, release and test
#   powershell -File build.ps1 -Form onedir         one form (onedir or onefile)
#   powershell -File build.ps1 -Release | -Test     only the shipped program / only the test build
#
# Outputs (all under bin\, ignored by git):
#   bin\onefile\freepass-wifi.exe                    bin\onefile-test\freepass-wifi-test.exe
#   bin\onedir\freepass-wifi.exe + _internal\        bin\onedir-test\freepass-wifi-test.exe + _internal-test\
#
# The shipped build is made from freepass_wifi.py with fpw.testhooks excluded. After every shipped build,
# check-release.py looks for the test strings in the exe bytes (ASCII and UTF-16) AND inside the PyInstaller
# archives (CArchive entries, the PYZ and every marshalled module) and fails the build if any is found. The same
# check is run on the test build, where the strings must be found (a positive control: the check is not blind).
#
# Options: --optimize 2 (python -OO: no asserts, no docstrings), --noupx (UPX is never used: it raises antivirus
# false positives), --exclude-module for stdlib packages the program does not import, --hide-console hide-early
# (a console exe started by the Run key at logon would otherwise keep a console window open).
param(
    [ValidateSet('both', 'onefile', 'onedir')][string]$Form = 'both',
    [switch]$Release,
    [switch]$Test
)
$ErrorActionPreference = 'Stop'
if (-not $Release -and -not $Test) { $Release = $true; $Test = $true }
$here = $PSScriptRoot
$python = 'python'

# Standard library parts the program never imports (found with the PyInstaller xref; the scenarios, status
# and the test commands are run from the result, see README). ssl/hashlib drag in libcrypto and libssl (7.5 MB).
$excludes = @(
    'ssl', '_ssl', 'hashlib', '_hashlib', 'decimal', '_decimal', '_pydecimal', 'lzma', '_lzma', 'bz2', '_bz2',
    'compression', '_zstd', 'tarfile', 'tempfile', 'statistics', 'random', 'fractions',
    'http', 'urllib', 'email', 'xml', 'xmlrpc', 'ftplib', 'sqlite3', '_sqlite3', 'tkinter', '_tkinter', 'curses',
    'unittest', 'pydoc', 'pydoc_data', 'doctest', 'pdb', 'argparse', 'logging', 'asyncio', 'multiprocessing',
    'concurrent', 'difflib', 'gettext', 'optparse', 'distutils', 'lib2to3', 'idlelib', 'turtle', 'webbrowser'
)

function Invoke-Build([string]$FormName, [string]$Kind) {
    $test = $Kind -eq 'test'
    $script = Join-Path $here ($(if ($test) { 'freepass_wifi_test.py' } else { 'freepass_wifi.py' }))
    $name = $(if ($test) { 'freepass-wifi-test' } else { 'freepass-wifi' })
    $tag = "$FormName-$Kind"
    $dist = Join-Path $here "out\dist\$tag"
    $work = Join-Path $here "out\work\$tag"
    $spec = Join-Path $here "out\spec\$tag"
    foreach ($d in $dist, $work, $spec) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
    New-Item -ItemType Directory -Force (Join-Path $here 'out') | Out-Null

    $pyArgs = @('-m', 'PyInstaller', '--noconfirm', '--clean', '--console', '--noupx', '--optimize', '2',
        '--hide-console', 'hide-early', '--name', $name, '--distpath', $dist, '--workpath', $work, '--specpath', $spec,
        '--paths', $here, '--log-level', 'WARN')
    $pyArgs += $(if ($FormName -eq 'onefile') { '--onefile' } else { '--onedir', '--contents-directory', $(if ($test) { '_internal-test' } else { '_internal' }) })
    foreach ($m in $excludes) { $pyArgs += '--exclude-module', $m }
    if (-not $test) { $pyArgs += '--exclude-module', 'fpw.testhooks' }
    $pyArgs += $script

    $clock = [Diagnostics.Stopwatch]::StartNew()
    Push-Location (Join-Path $here 'out')   # python -m puts the cwd on sys.path: keep it free of stray modules
    try { & $python @pyArgs } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed for $tag" }
    $clock.Stop()

    $target = Join-Path $here ("bin\" + $(if ($test) { "$FormName-test" } else { $FormName }))
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    if ($FormName -eq 'onefile') {
        New-Item -ItemType Directory -Force $target | Out-Null
        Copy-Item (Join-Path $dist "$name.exe") $target
    } else {
        New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
        Copy-Item (Join-Path $dist $name) $target -Recurse
    }
    $exe = Join-Path $target "$name.exe"
    $files = Get-ChildItem $target -Recurse -File
    $total = ($files | Measure-Object Length -Sum).Sum
    "{0,-14} built in {1,5:N1} s   exe {2,11:N0} B   total {3,11:N0} B in {4} files" -f $tag, $clock.Elapsed.TotalSeconds, (Get-Item $exe).Length, $total, $files.Count

    # Smoke test: the frozen exe must start and answer. `status` is read only.
    # Native stderr must not become a terminating error here (ErrorActionPreference is Stop), or a
    # traceback from the frozen exe would be cut off after its first line.
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    $said = & $exe 'status' 2>&1 | ForEach-Object { "$_" } | Out-String
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0 -or $said -notmatch '^freepass-wifi is (on|off)') { throw "$tag exe does not run: $said" }
    "{0,-14} smoke test: {1}" -f $tag, $said.Trim()

    & $python (Join-Path $here 'check-release.py') $(if ($test) { '--expect-present' } else { '--expect-absent' }) $target
    if ($LASTEXITCODE -ne 0) { throw "check-release.py failed for $tag" }
}

$forms = $(if ($Form -eq 'both') { @('onefile', 'onedir') } else { @($Form) })
foreach ($f in $forms) {
    if ($Release) { Invoke-Build $f 'release' }
    if ($Test) { Invoke-Build $f 'test' }
}
