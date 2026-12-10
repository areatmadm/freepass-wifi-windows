# Packages tools/survey/collect.py into one exe with PyInstaller, for field PCs without Python.
#
#   powershell -File tools/survey/build.ps1
#
# Output: out/survey-exe/freepass-wifi-survey.exe (git-ignored). Needs `pip install pyinstaller`
# on the build PC only. The exe is unsigned: Windows SmartScreen or an antivirus may warn about it.
# Does not join, leave or change any Wi-Fi network, and sends no network requests itself.

$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$out = Join-Path $root 'out\survey-exe'
$work = Join-Path $out 'work'

& python -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller is not installed (python -m pip install pyinstaller)' }

if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force $work | Out-Null

# Parts of the standard library the collector never imports.
$excludes = @('tkinter', 'unittest', 'pydoc', 'doctest', 'test', 'sqlite3', 'asyncio', 'multiprocessing',
              'xml', 'email', 'http', 'curses', 'lib2to3', 'distutils', 'ensurepip', 'idlelib')
$args = @('-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--console', '--noupx',
          '--name', 'freepass-wifi-survey', '--distpath', $out, '--workpath', (Join-Path $work 'build'),
          '--specpath', $work)
foreach ($m in $excludes) { $args += @('--exclude-module', $m) }
$args += (Join-Path $PSScriptRoot 'collect.py')
& python @args
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }

$exe = Join-Path $out 'freepass-wifi-survey.exe'
if (-not (Test-Path $exe)) { throw 'exe was not produced' }
Remove-Item -Recurse -Force $work
$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
"$hash  freepass-wifi-survey.exe" | Set-Content -Encoding ascii (Join-Path $out 'freepass-wifi-survey.exe.sha256')
'{0}  {1:N0} bytes' -f $exe, (Get-Item $exe).Length
"sha256 $hash"
