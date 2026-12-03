# windows/python

freepass-wifi의 Python 포트. 다른 포트와 코드를 공유하지 않는다. 사용하는 것은 `spec/`, `testdata/`, `tools/`뿐이다.
포털 흐름, 헤더 순서, 쿠키, 폼 인코딩, 판정 규칙은 `Sources/freepass-wifi.swift`와 `spec/portals.md`를 그대로 옮겼다. 표준 라이브러리만 쓴다(외부 패키지 없음). 빌드 도구는 PyInstaller 6.22.3(사용자 영역 설치, Python 3.14.6).

## 형태

- `freepass_wifi.py`: 배포 프로그램의 진입점(PyInstaller가 이 파일을 묶는다). `fpw/` 패키지에 본체가 있다.
- HTTP는 `socket` 위에 직접 쓴다(`fpw/wire.py`). `http.client`, `urllib`, `requests` 없음. 헤더 순서는 `spec/portals.md`의 "요청 바이트 구성"과 같고, 소켓은 `connect` 전에 `IP_UNICAST_IF`(옵션 31, 값은 `struct.pack("!I", ifindex)`, 즉 네트워크 바이트 순서)를 건다. 걸지 못하면 요청을 보내지 않는다. 이름 풀이는 시스템 리졸버(`getaddrinfo`)를 스레드에서 돌려 4초로 제한한다.
- 정규식은 `re`를 쓴다(`fpw/text.py`). Swift의 다섯 패턴과 같은 모양이고 `tools/mock-portal/selftest.py`의 기준 모형이 쓰는 것과 같은 패턴이다.
- Win32는 `ctypes`(`fpw/winapi.py`): wlanapi(`WlanOpenHandle`, `WlanRegisterNotification`, `WlanEnumInterfaces`, `WlanQueryInterface`), iphlpapi(`ConvertInterfaceGuidToLuid`, `ConvertInterfaceLuidToIndex`), kernel32(이름 있는 뮤텍스·이벤트, `K32GetProcessMemoryInfo`, `GetProcessTimes`, `GetProcessHandleCount`), shell32(`ShellExecuteW`), ole32(`INetworkListManager`를 vtable로 직접 호출), `winreg`(HKCU Run). DLL과 함수는 처음 쓸 때 묶으므로 `status`는 kernel32와 `winreg`만 쓴다.
- SSID 감지: `WlanRegisterNotification`(ACM)의 연결 완료 알림(이유 코드 0). 시작할 때 이미 연결돼 있으면 `WlanQueryInterface`로 읽고, 알림에 SSID가 없으면 같은 조회로 다시 읽는다. 대상은 `KT_starbucks`, `KT_starbucks_Secure`이며 바이트 단위로 비교한다. 한 연결은 끊김 알림이 오기 전까지 한 번만 처리한다(`settled`).
- **ctypes 콜백 수명**: 콜백 객체(`WINFUNCTYPE`)는 `Wlan` 인스턴스가 들고 있고, 인스턴스는 에이전트가 끝날 때까지 산다. 네이티브 쪽은 함수 포인터만 갖고 있어서 객체가 수거되면 다음 알림에서 프로세스가 죽는다. 콜백은 Wlan 스레드에서 불리며(ctypes가 GIL을 잡는다) 알림을 읽어 `deque`에 넣고 이벤트를 세울 뿐이고 예외는 밖으로 내보내지 않는다. 포털 처리는 전부 주 스레드에서 한다. 종료는 알림 등록 해제(`WlanRegisterNotification`에 널 콜백) 뒤 `WlanCloseHandle`이며, `WlanCloseHandle`은 실행 중인 콜백을 기다리므로 콜백 안에서는 부르지 않는다.
- 명령은 `on`, `off`, `status`, 숨김 `run`. 출력은 영어 시스템 메시지(`freepass-wifi is on`, `... is on but not running`, `... is off`, 실패는 stderr의 `error: ...`). 에이전트는 이름 있는 뮤텍스 `Local\freepass-wifi`로 사용자당 하나이고, `off`와 `on`의 재시작은 이름 있는 이벤트 `Local\freepass-wifi-stop`으로 끝낸다(10초 안에 안 끝나면 `error: cannot stop the agent`). 이름은 Rust, C# 포트와 같으므로 한 PC에서 여러 포트를 함께 켜면 하나만 뜬다.
- 로그: `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`(JSON Lines, `impl=python`, `ver`는 `0.1.0+onefile`, `+onedir`, 소스 실행이면 `+src`). 파일 3개(`.log`, `.1`, `.2`), 1 MB를 넘기 전에 회전. 파일을 연 채로 줄마다 한 번 쓴다(버퍼 없음). `resources`는 `run` 시작 60초 뒤와 매 `outcome` 뒤(`GetProcessMemoryInfo`의 작업 집합, CPU 시간, 핸들 수). `ncsi`는 접속 처리 뒤 120초 동안 0.25초마다 `INetworkListManager.GetConnectivity`를 읽어 바뀔 때만 적는다(`internet`, `local`, `subnet`, `disconnected`; 주 스레드의 대기 루프 안에서 하므로 스레드를 더 만들지 않는다). `joined`에는 선택 필드 `notify_mono_ms`(Wlan 콜백이 알림을 받은 시각)를 쓴다. `mono_ms`는 `fpw` 패키지를 처음 가져온 시각 기준이다.
- 로그 URL은 `ID`, `ip`, `mac`, `ap_mac` 값을 `<masked>`로 바꾸고(빈 값도), 인쇄 가능한 ASCII 밖의 바이트는 퍼센트 인코딩하며, 2000자를 넘으면 쌍 경계에서 자른다. 본문, 쿠키 값, `Location` 원문, BSSID는 기록하지 않는다.
- 콘솔 서브시스템 exe이고 `--hide-console hide-early`로 묶는다: 콘솔 창을 이 프로세스가 만든 경우(로그온 때 Run 키로 뜰 때)에만 부트로더가 창을 바로 숨긴다. 터미널에서 `status`를 칠 때는 그대로 출력된다. `run`은 시작하자마자 `FreeConsole`도 부른다.

## 빌드

빌드와 `check-release.py`는 `python -I`가 아니라 그냥 `python`으로 돈다(PyInstaller가 사용자 영역에 있어서 `-I`가 그것을 가린다). pip install은 하지 않는다.

```
powershell -File build.ps1                    onefile과 onedir, 배포와 시험 모두
powershell -File build.ps1 -Form onedir       한 형태만
powershell -File build.ps1 -Release           배포 빌드만 (-Test: 시험 빌드만)
```

| 산출물 | 내용 |
|---|---|
| `bin\onefile\freepass-wifi.exe` | 배포, onefile |
| `bin\onedir\freepass-wifi.exe` + `_internal\` | 배포, onedir |
| `bin\onefile-test\freepass-wifi-test.exe` | 시험, onefile |
| `bin\onedir-test\freepass-wifi-test.exe` + `_internal-test\` | 시험, onedir |

옵션: `--optimize 2`(`-OO`: assert와 docstring 제거), `--noupx`(**UPX는 쓰지 않았다**: 백신 오탐 우려), `--hide-console hide-early`, 쓰지 않는 표준 라이브러리 `--exclude-module`(`build.ps1`의 목록). 제외 목록의 핵심은 `ssl`/`hashlib`로, 이것들이 `libcrypto-3.dll`, `libssl-3.dll` 등을 끌고 와서 묶음이 약 20 MB에서 약 10.5 MB(onedir)로 줄었다. `zipfile`/`shutil`은 PyInstaller의 `inspect` 런타임 훅이 필요로 해서 남겼고, Python 3.12에서는 `pathlib`이 `urllib.parse`를 가져오므로 `urllib`도 제외하지 않는다(CI의 3.12에서 exe가 시작 때 죽어 확인했다. 3.14에서는 안 죽는다)(제외하면 exe가 시작 때 죽는다. 그래서 `build.ps1`은 빌드 직후 배포 exe의 `status`를 실행해 확인한다).

### 시험 빌드와 배포 빌드의 분리

- 시험 전용 코드는 `fpw/testhooks.py` 한 파일이고 진입점 `freepass_wifi_test.py`만 가져온다. 배포 빌드는 `freepass_wifi.py`에서 시작하고 `--exclude-module fpw.testhooks`도 준다. 본체(`wire.py`, `portal.py`)에는 시험을 위한 이음매(`wire.redirect`: 호스트 이름 → 주소 바꿔치기 함수, 기본 `None`; `portal.browser`: 브라우저 열기 함수)만 있고 환경변수 이름이나 시험 명령 문자열은 없다.
- **검사(`check-release.py`, `build.ps1`이 빌드마다 실행)**: 필요 문자열 10개(`FREEPASS_TEST_MAP`, `FREEPASS_TEST`, `disabled in the test build`, `host not in the test map`, `logfill`, `wlan-info`, `ncsi-state`, `ipc-selftest`, `autostart-selftest`, `testhooks`)를 (1) 모든 파일의 원본 바이트에서 ASCII와 UTF-16LE로, (2) exe 안의 PyInstaller CArchive 항목을 하나씩 풀어서, (3) 그 안의 PYZ의 모듈 이름과 모듈마다 풀어낸 marshal 코드에서, (4) `base_library.zip` 같은 zip의 멤버에서 찾는다. 배포 빌드는 하나라도 나오면 빌드 실패.
- **이 검사가 원본 바이트 검색만으로는 부족한 이유**: 시험 exe에서도 `FREEPASS_TEST_MAP` 같은 문자열은 원본 바이트에서 보이지 않는다(PYZ가 zlib으로 압축돼 있다). 그래서 같은 검사를 시험 빌드에도 돌려 "모든 문자열이 나와야 통과"인 양성 대조를 한다(PYZ 안의 `fpw.testhooks`에서 전부 찾았다). 원본 바이트만 검색했다면 시험 빌드도 통과했을 것이다.
- 배포 exe에 `wlan-info` 같은 시험 명령을 주면 도움말(`usage:`)과 종료 코드 2가 나온다. 배포 exe에는 `on`/`off`/`run`을 거부하는 코드도 없다.

### 시험 진입점 (시험 exe, 다른 포트와 같은 규약)

```
scenario <portal-id> [--log <path>]   FREEPASS_TEST_MAP=호스트=127.0.0.1:포트,... 로 모의 서버에 접속 한 번. 맵이 없으면 거부(아무것도 안 보냄)
wlan-info                              Wlan 인터페이스와 연결 여부 (읽기 전용)
ncsi-state                             INetworkListManager 상태 (읽기 전용)
logpath                                로그 경로
logfill <path> <lines>                 회전 확인
idle <seconds> [--log <path>]          Wlan 클라이언트와 알림 구독만 열어 둔 상주 비용, 끝에 resources 한 줄
agent-selftest <portal-id> [--log]     에이전트의 실제 대기 루프(큐, settled, ncsi 폴링)를 가짜 Wlan으로 돌림
ipc-selftest                           뮤텍스·정지 이벤트 코드를 임시 이름으로 확인(실제 이름은 건드리지 않음)
autostart-selftest                     레지스트리 코드를 임시 키로 확인(실제 Run 키는 건드리지 않음)
on, off, run                           error: disabled in the test build (종료 코드 1)
```

`scenario`는 실제 Wlan 알림과 같은 길(스레드에서 `Agent.post` → 이벤트로 깨움 → `Agent.on_change` → `portal.handle`)로 접속 한 번을 돌린다. 모의 서버로 가는 접속은 루프백이라 `IP_UNICAST_IF`를 건너뛴다. 브라우저는 열지 않고 `fallback` 사건만 남긴다. `tools/bench/compare.py`는 이 규약(`scenario <portal> --log <path>` + `FREEPASS_TEST_MAP`, `idle <s> --log <path>`, 배포 exe의 `status`)으로 부른다.

## 시험

```
python run-scenarios.py [--form onedir|onefile|src] [--skip-slow] [portal ...]
python -I test-wire.py                       HTTP 읽기·쓰기, 마스킹, join 단위 점검 (소스에서 실행)
```

`run-scenarios.py`는 시나리오마다 `tools/mock-portal/server.py`를 띄워 `outcome`(`ok`, `result`, `step`, `code`), `fallback`, 재시도, `outcome` 뒤 `resources`, 서버가 받은 요청 순서, 금지 호스트 미접속, 저장된 요청 바이트와 `selftest.py` 기준 모형의 일치를 확인하고, 끝에 `validate_log.py`(스키마와 표식 값 누출)와 `report.py`를 돌린다. `--form src`는 소스에서(`python -I freepass_wifi_test.py`) 돈다. 결과는 `out\scenarios-<form>\`.

### 결과 (이 PC, 2026-12-02, 지연은 재지 않았다)

| 항목 | onedir | onefile |
|---|---|---|
| 시나리오 (`kt-starbucks` 19 + `kt-starbucks-secure` 4, 느린 `net-hang`, `authorized-still-offline` 포함) | **23/23** | **23/23** |
| `validate_log.py` 위반 / `report.py` | 0 / 실행됨 | 0 / 실행됨 |
| 배포 exe 문자열 검사 (원본 바이트, 아카이브 항목, PYZ 모듈, zip) | 통과 (시험 빌드에서 양성 대조 통과) | 통과 (같음) |
| `agent-selftest` (대기 루프, 두 번째 접속 처리, ncsi 사건) | 통과 | 통과 |
| `idle`, `logfill 20000`(회전: `.log`/`.1`/`.2` 각 1 MB 이하) | 동작 | 동작 |
| `test-wire.py`(소스) | 전부 통과 | |

## 배포 형태: onefile과 onedir

크기와 빌드 시간(부하와 무관한 값). 시작 시간(`status`)은 PC에 다른 작업이 있어 이번에 재지 않았고 통합 측정(`tools/bench/compare.py`의 `py-onefile`, `py-onedir`)에 맡긴다.

| | onefile | onedir |
|---|---|---|
| 배포 exe | 4,882,751 B (1 파일) | 1,235,364 B + `_internal\` 8개 파일, 합계 10,471,434 B (9 파일) |
| 압축해서 옮길 때 | exe 그대로 4.9 MB | zip 약 4.9 MB |
| 시험 exe | 4,891,566 B | 1,243,471 B + `_internal-test\`, 합계 10,479,541 B |
| 빌드 시간 | 약 12 s | 약 11 s |
| 구성 | exe 하나 | `python314.dll` 6.78 MB, `base_library.zip` 1.27 MB, `unicodedata.pyd` 0.76 MB, `_ctypes.pyd`, `_socket.pyd`, `select.pyd`, `VCRUNTIME140.dll`, `libffi-8.dll` |

**기본은 onedir로 정한다.** 근거는 구조에서 오는 것들이고, 수치로 확인한 것이 아니다.

1. onefile은 **실행할 때마다**(`status`도) 압축을 풀어 `%TEMP%\_MEI<난수>\`에 파일 약 9 MB를 쓰고 끝나면 지운다. 시작 시간이 압축 해제와 백신의 새 파일 검사만큼 늘고, 그 대부분은 `status`나 상주 프로세스의 시작 비용에 그대로 얹힌다. onedir는 설치 폴더에서 바로 읽는다.
2. onefile은 **프로세스가 둘**이다(부트로더가 부모, Python이 자식). 강제 종료하면 `_MEI` 폴더가 남는다. `off`가 정지 이벤트로 정상 종료하므로 보통은 지워지지만, 비정상 종료에는 임시 폴더가 쌓인다. 외부에서 본 메모리와 CPU(`compare.py`의 `peak_ws_kb`, `cpu_*`)는 부모만 잰 것이라 onefile에서는 실제를 반영하지 못한다(`resources` 사건은 자식 프로세스 자신의 값이라 정확하다).
3. 에이전트는 상주 프로세스라 "시작 때 한 번 푸는 비용"을 매번 치르는 쪽이 불리하다. 반대로 onedir의 단점은 파일 여러 개를 폴더째로 옮겨야 하고, HKCU Run 값이 그 폴더 안의 exe를 가리키므로 폴더를 옮기면 `on`을 다시 해야 하는 것이다. 압축해서 옮기는 크기는 두 형태가 같다(약 4.9 MB).

`build.ps1`은 둘 다 만들고, 둘 다 같은 시나리오를 통과한다. 통합 측정에서 onefile이 눈에 띄게 낫게 나오면 이 결정은 뒤집을 수 있다(코드는 같고 빌드 옵션만 다르다).

## 자동 시작과 개발 중 실행

- 배포 형태(PyInstaller exe)에서 Run 값은 `"<exe 경로>" run`이다(`sys.executable`; onefile에서도 원래 exe 경로). `on`은 값을 쓰고, 이미 도는 에이전트가 있으면 정지 이벤트로 끝낸 뒤, 같은 명령으로 콘솔 없이(`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, 표준 입출력은 `DEVNULL`) 새 에이전트를 띄우고 뮤텍스가 나타날 때까지 기다린 다음 상태를 출력한다.
- 소스에서 개발 중이면(`frozen`이 아님) Run 값은 `"<pythonw.exe>" -I "<freepass_wifi.py의 절대 경로>" run`이다(`pythonw.exe`가 없으면 `python.exe`). 개발 중 `on`은 소스 트리에 묶이므로 그 폴더를 옮기면 깨진다. 진입점 스크립트가 `-I`로 빠진 자기 폴더를 `sys.path`에 스스로 넣는다(`frozen`일 때는 넣지 않는다).
- `off`는 에이전트를 끝내고(10초 안에 안 끝나면 오류) Run 값을 지운 뒤 상태를 출력한다.

## 결정한 것

- `outcome.auth_ms`는 마지막 시도의 첫 탐지 요청부터 동의 요청에 응답이 오거나 오류로 끝난 시각까지다. 동의 요청에 이르지 못한 접속은 `null`. `open_ms`는 인증 단계가 끝난 시각부터 직접 탐지가 열릴 때까지이고, 열리지 않았으면 `null`이다. 동의 요청이 응답 없이 끝나면 `authorized`(코드 `null`)로 보고 개통을 기다린다(Swift와 같음).
- `request.dns_ms`는 이름 풀이, `connect_ms`는 연결, `ttfb_ms`는 요청을 다 보낸 뒤 첫 응답 바이트까지, `total_ms`는 요청 시작부터 본문을 다 읽을 때까지다. `seq`는 한 접속 안에서 재시도와 마지막 탐지까지 이어서 센다. 실패한 요청도 번호를 쓴다.
- `step`은 `spec/portals.md`의 표를 따랐다. 사건 순서는 `joined`, `request`들, `outcome`, (`fallback`의 근거가 되는 탐지 요청들, `fallback`), `resources`.
- 네트워크 오류는 접속 처리 시작부터 10초 안에서 1초 간격으로 재시도한다(Swift의 `retryWindow`). HTTP 제한 시간 8초, 개통 대기 30초(0.5초 간격 탐지).
- 응답은 4 MB까지만 받는다. 소켓 오류 문구는 윈도 현지화 문구 대신 영어 고정 문구로 바꿔 로그에 쓴다(`connection refused`, `timed out` 등).
- 처리 중 예기치 못한 예외가 나면 에이전트는 `stopped`(`internal error (<예외 이름>)`)를 남기고 끝난다(조용히 삼키지 않는다).

## 소스 줄 수

`fpw/*.py` 1,700줄(시험 전용 `testhooks.py` 291줄 포함, 제외하면 1,409줄), 진입점 2개 22줄. 도구: `build.ps1` 91, `check-release.py` 96, `run-scenarios.py` 170, `test-wire.py` 152.

## 확인하지 못한 것

- 매장 시험, 실제 `KT_starbucks`/`KT_starbucks_Secure` 연결에서의 포털 흐름, 포털 창이 뜨는지(안 뜸/일반 페이지/포털).
- Wlan 알림 콜백이 실제 연결에서 SSID를 주는지. 이 PC의 Wi-Fi 인터페이스는 시험 시점에 연결돼 있지 않았다. `WlanRegisterNotification` 등록과 해제, `WlanEnumInterfaces`, `WlanQueryInterface`(연결 안 됨 응답), `interface_index`는 확인했지만, **콜백이 실제로 불리는 경로와 `WLAN_CONNECTION_NOTIFICATION_DATA`의 바이트 오프셋 해석(SSID는 516, 이유 코드는 560)은 실제 알림으로 확인하지 못했다.** 대기 루프는 `agent-selftest`에서 가짜 Wlan으로만 돌렸다. 위치 권한이 꺼졌을 때 SSID가 비는지도 못 봤다(코드는 알림의 SSID가 비면 조회로 다시 읽고, 그래도 못 읽으면 아무것도 하지 않는다).
- `IP_UNICAST_IF`로 요청이 실제로 와이파이 인터페이스로 나가는지(유선 동시 연결, 패킷 캡처). 루프백 시험은 바인딩을 건너뛴다. 값을 네트워크 바이트 순서로 넣는 `setsockopt` 호출 자체도 외부 주소로는 실행해 보지 않았다(`test-wire.py`는 인덱스가 0이면 연결하지 않는 것만 확인).
- `on`, `off`, `run` 본체, 실제 HKCU Run 값 등록·삭제, 로그온 때의 자동 시작, `--hide-console hide-early`가 로그온 때 콘솔 창을 가리는지, `CreateMutexW`/정지 이벤트의 실제 이름(임시 이름으로 `ipc-selftest`만), `subprocess.Popen`으로 에이전트를 띄우는 부분. 개발 규칙상 실행하지 않았다.
- 실제 기본 브라우저 열기(`ShellExecuteW`). 시험 빌드는 열지 않는다.
- 유선이 기본 경로일 때의 이름 풀이, 24시간 상주 비용, 시작 60초 뒤 `resources`, `ncsi` 사건이 접속 직후 실제로 어떻게 바뀌는지(`ncsi-state`가 이 PC에서 `internet`을 돌려주는 것과 `agent-selftest`에서 `ncsi` 사건이 쓰이는 것만 확인), 코드 서명과 SmartScreen.
- 요청 바이트 정답 파일(macOS 구현이 만든 것)은 아직 없어서 `selftest.py`의 기준 모형과만 대조했다.
- 시작 시간, 메모리, 지연 수치: 재지 않았다(통합 측정 대상). 백신(Windows Defender)이 PyInstaller exe를 오탐하는지는 이 PC에서 겪지 않았지만 다른 PC와 다른 백신에서는 확인하지 못했다.
