# windows/rust

freepass-wifi의 Rust 포트(작업 묶음 C). 다른 포트와 코드를 공유하지 않는다. 사용하는 것은 `spec/`, `testdata/`, `tools/`뿐이다.
포털 흐름, 헤더 순서, 쿠키, 폼 인코딩, 판정 규칙은 macOS 판 저장소 [freepass-wifi-macos](https://github.com/freepass-wifi/freepass-wifi-macos)의 `Sources/freepass-wifi.swift`와 `spec/portals.md`를 그대로 옮겼다.

## 형태

- 콘솔 exe 하나. 의존성은 `windows` 크레이트(0.101) 하나이고 정규식 크레이트는 쓰지 않는다. 정규식 다섯 개는 `src/text.rs`에 손으로 풀어 썼다(아래 "수동 파싱").
- HTTP는 Winsock 소켓 위에 직접 쓴다(`src/http.rs`). WinHTTP, `HttpClient` 같은 상위 클라이언트는 없다. 소켓은 `connect` 전에 `IP_UNICAST_IF`(옵션 31, 인터페이스 인덱스를 네트워크 바이트 순서로)를 걸고, 실패하면 요청을 보내지 않는다. 이름 풀이만 `getaddrinfo`(std)를 쓴다.
- SSID 감지는 `WlanRegisterNotification`(ACM)의 연결 완료 알림이다. 시작할 때 이미 연결돼 있으면 `WlanQueryInterface`로 읽고, 알림에 SSID가 없으면 같은 조회로 다시 읽는다. 대상은 `KT_starbucks`, `KT_starbucks_Secure`이며 바이트 단위로 비교한다.
- 자동 시작은 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`의 `freepass-wifi`(`"<exe>" run`). 에이전트는 이름 있는 뮤텍스 `Local\freepass-wifi`로 사용자당 하나이고, `off`와 `on`의 재시작은 이름 있는 이벤트 `Local\freepass-wifi-stop`으로 끝낸다(10초 안에 안 끝나면 `error: cannot stop the agent`).
- 명령은 `on`, `off`, `status`, 숨김 `run`. 출력은 영어 시스템 메시지(`freepass-wifi is on`, `... is on but not running`, `... is off`, 실패는 stderr의 `error: ...`).
- 콘솔 서브시스템이다. `run`은 시작하자마자 콘솔을 떼고, `on`은 창 없이 띄운다. 그러나 로그온 때 Run 키로 뜰 때는 콘솔 창이 잠깐 보일 수 있다(GUI 서브시스템으로 만들면 `status` 출력이 셸 프롬프트와 뒤섞이므로 택하지 않았다).
- 로그는 `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`(JSON Lines, `impl=rust`). 파일 3개(`.log`, `.1`, `.2`), 1 MB를 넘기 전에 회전한다. `resources`는 `run` 시작 60초 뒤와 매 `outcome` 뒤. `ncsi`는 접속 뒤 120초 동안 `INetworkListManager.GetConnectivity`를 0.25초마다 읽어 바뀔 때만 적는다(상태 값: `internet`, `local`, `subnet`, `disconnected`). `joined`에는 선택 필드 `notify_mono_ms`(Wlan 알림을 받은 시각)를 쓴다. `mono_ms`는 `main` 시작 기준이다.

## 빌드

```
powershell -File build.ps1            배포 빌드와 시험 빌드 둘 다
powershell -File build.ps1 -Release   bin\freepass-wifi.exe 만
powershell -File build.ps1 -Test      bin\test\freepass-wifi-test.exe 만 (release 최적화 + --features test-hooks)
```

cargo가 PATH에 없으면 `%USERPROFILE%\.cargo\bin`을 PATH에 넣는다(`build.ps1`은 스스로 넣는다). 도구는 rustup `stable-x86_64-pc-windows-msvc`(rustc 1.100.1)와 MSVC Build Tools다. 처음 한 번 `windows` 크레이트를 crates.io에서 받는다.

릴리스 프로필(`Cargo.toml`)과 `.cargo/config.toml`:

| 설정 | 값 | 이유 |
|---|---|---|
| `opt-level` | `"z"` | 크기 최적화. 같은 소스에서 `z` 444,416 B, `s` 468,480 B, `3` 504,832 B |
| `lto` | `true` | 크레이트 사이 중복 제거 |
| `codegen-units` | `1` | 크기 |
| `panic` | `"abort"` | 되감기 코드 제거 |
| `strip` | `true` | 심볼 제거 |
| `rustflags` | `-C target-feature=+crt-static` | C 런타임을 정적 연결. `vcruntime140.dll` 같은 VC++ 재배포 패키지가 필요 없다(가져오는 DLL은 kernel32, advapi32, ws2_32, iphlpapi, wlanapi, ole32, shell32 등 Windows 기본 DLL뿐) |

배포 빌드 뒤 `build.ps1`이 exe 바이트에서 `FREEPASS_TEST_MAP`, `disabled in the test build` 등을 ASCII와 UTF-16 둘로 찾고, 있으면 빌드를 실패시킨다. 시험 빌드에는 그 문자열이 있다(점검이 허탕이 아님을 확인했다).

## 시험 빌드 (`--features test-hooks`)

`src/hooks.rs`와 `http.rs`, `portal.rs`, `main.rs`의 `#[cfg(feature = "test-hooks")]` 부분이 시험 빌드에만 들어간다. 배포 빌드는 이 코드도 이름도 없다.

- `FREEPASS_TEST_MAP=호스트=127.0.0.1:포트,...`: 호스트 이름의 접속 대상만 바꾼다. 루프백 주소만 받고, 맵이 켜져 있으면 맵에 없는 호스트는 실패한다(밖으로 나가지 않는다). `Host` 줄은 원래 이름 그대로다. 루프백이면 `IP_UNICAST_IF`를 건너뛴다(바인딩 자체는 이 서버로 시험할 수 없다).
- `scenario <portal-id> [--log <path>]`: `Wlan` 알림이 들어온 것처럼 변경을 큐에 넣고(다른 스레드에서 이벤트로 깨움), 에이전트와 같은 `agent::on_change` → `portal::handle`로 접속 한 번을 돌린다. Wlan, 자동 시작, 진짜 브라우저는 쓰지 않는다(브라우저는 `fallback` 사건만 남긴다).
- `on`, `off`, `run`은 시험 빌드에서 거부한다(`error: disabled in the test build`).
- 읽기 전용 확인: `wlan-info`(인터페이스 열거와 연결 여부), `ncsi-state`, `logpath`. 로그 회전 확인: `logfill <path> <lines>`. 정규식 대조: `parse <file>...`. 에이전트의 상주 비용: `idle <seconds> [--log path]`(Wlan 클라이언트를 열고 알림을 구독하고 연결 감시 스레드를 띄운 채 알림은 버리고, 끝에 `resources` 한 줄). `ipc-selftest`(뮤텍스와 정지 이벤트만 한 프로세스에서 확인. 에이전트가 이미 떠 있으면 건드리지 않고 끝낸다).

```
python run-scenarios.py [--skip-slow] [--repeat N]    testdata/ 시나리오 전부(느린 것 포함 약 2분)
python diff-parse.py [--mutations N] [--seed S]       수동 파서와 Python re 대조
```

`run-scenarios.py`는 시나리오마다 `tools/mock-portal/server.py`를 띄워 로그의 `outcome`·`fallback`·`resources`, 서버의 요청 순서, 금지 호스트, `selftest.py` 기준 모형과의 요청 바이트 일치를 확인하고, 끝에 `validate_log.py`와 `report.py`를 돌린다. `--repeat N`은 `normal`을 포털마다 N번 더 돌려 `out/repeat/`에 쌓는다. 결과는 `out/`에 남는다(`.gitignore`로 제외).

## 수동 파싱 (정규식 없음)

Swift 정규식 5개를 `text.rs`의 함수로 옮겼다: `branchLink`, `document.cookie`, `<form>`과 `<input>`, `data: {...}, url:`와 `'키': 값`, `result_cd`. 크기를 줄이려는 선택이다. 같은 입력에서 같은 결과를 내는지는 `diff-parse.py`로 본다. testdata의 23개 파일과 파일마다 150개 무작위 변형(따옴표·`>`·`</form>`·`data:` 등을 넣고 빼고 자름)을 Python `re`(`selftest.py`와 같은 패턴)와 대조해 seed 1과 seed 7에서 3,473건씩 차이 0이었다. 알려진 차이는 다음뿐이다.

- 대소문자 무시(`(?i)`)는 ASCII만 접는다. 정규식 엔진은 유니코드 접기를 하므로 `<FORM>` 같은 ASCII 표기는 같지만 `ſ` 같은 글자는 다르다.
- `\w`, `\s`는 Rust의 `char::is_alphanumeric/is_whitespace`로 대신했다. Python·ICU와 소수의 결합 문자에서 다를 수 있다.

Swift와 달리 하는 것 세 가지(앞의 둘은 로그 스키마 때문, 셋째는 메모리 보호): 로그 URL에서 `ID`·`ip`·`mac`·`ap_mac` 키는 값이 비어 있어도 `<masked>`로 바꾼다, 로그 URL의 공백과 제어 문자는 퍼센트 인코딩하고 2000바이트로 자른다, 응답은 4 MB까지만 받는다.

## 결정한 것

- `outcome.auth_ms`는 첫 탐지 요청부터 동의 요청에 응답이 오거나 오류로 끝난 시각까지다. 동의 요청에 이르지 못한 접속(`already authorized`, `already online`, `unrecognized portal`, 네트워크 오류)은 스키마 설명대로 `null`이다. `open_ms`는 `authenticate`가 끝난 시각부터 직접 탐지가 열릴 때까지다.
- `request.dns_ms`는 요청 시작부터 이름 풀이가 끝날 때까지, `connect_ms`는 연결에 쓴 시간, `ttfb_ms`는 요청을 다 보낸 뒤 첫 응답 바이트까지, `total_ms`는 요청 시작부터 본문을 다 읽을 때까지다. `seq`는 재시도에 걸쳐 이어지고 실패한 요청도 번호를 쓴다.
- `step` 값은 `spec/portals.md`의 표를 따랐다: 탐지 응답에 `Location` 없음 `probe`, 첫 페이지 주소가 `http`가 아님 `entry`, 분기 링크 없음 `branch`, 폼도 환영 표지도 없거나 폼이 포털 밖을 가리킴 `consent_page`, 동의 화면의 필드를 못 읽음·`firstflag`가 다름·Secure인데 `secure_id`가 빔 `consent_fields`.
- 로그 줄마다 파일을 여닫지 않고 연 채로 한 줄씩 쓴다(접속 한 번의 "프로그램이 쓴 시간"이 3.5 ms에서 1.0 ms로 줄었다).

## 검증과 측정 (이 PC, 2026-12-02)

시나리오: `kt-starbucks` 19개와 `kt-starbucks-secure` 4개, 느린 것(`net-hang`, `authorized-still-offline`) 포함 **23/23 통과**. 각각 `result`, `step`, `code`, `ok`, 브라우저 대체(`fallback`), 요청 순서, 금지 호스트 미접속, 저장된 요청 바이트와 `selftest.py` 기준 모형의 일치를 확인했다. 시나리오 로그와 `normal` 100회 로그 모두 `validate_log.py` 위반 0(표식 값 누출 검사 포함), `report.py`도 통과.

측정은 루프백 모의 서버 상대이고 C# 칸은 같은 PC에서 같은 방법(Python `subprocess` 21회, 첫 3회 제외)으로 잰 참고값이다(C# 포트의 `README`에는 수치가 없었다). 재부팅 직후의 콜드 스타트가 아니라 반복 실행의 중앙값이다.

| 항목 | Rust | (참고) C# |
|---|---|---|
| 배포 exe 크기 | 444,416 B (434 KiB) | 36,864 B (.NET Framework 4.x 필요) |
| `status` 실행 시간 (21회 중앙값, 최소~최대) | 39.8 ms (36.6~52.2) | 68.0 ms (61.6~110.6) |
| (기준) `cmd /c exit` 중앙값, 같은 방법 | 35.2 ms | |
| 접속 처리 직후 `resources` (`scenario` 프로세스, 100회) | rss 9,316 KB, cpu 46.9 ms, 핸들 140 | 재지 않음 |
| 에이전트 대기 상태 (`idle`, Wlan 구독 + 감시 스레드, 5회) | rss 10,960 KB, cpu 31~63 ms, 핸들 172 | 재지 않음 |
| `auth_ms` 중앙값 (루프백, 50회) | kt-starbucks 52.2 ms, secure 56.2 ms | |
| 프로그램이 쓴 시간 중앙값 (`auth_ms` − 요청별 `total_ms` 합) | 1.0 ms / 0.9 ms | |
| 감지 지연 중앙값 (알림 큐에 넣은 때부터 `joined`) | 0.1 ms / 0.1 ms | |
| `total_ms` 중앙값 | 57.8 ms / 63.5 ms | |
| 소스 줄 수 (`src/*.rs`, `wc -l`) | 2,011 (시험용 `hooks.rs` 223 포함, 제외하면 1,788) | `src/*.cs` 1,612 |

- `rss_kb`는 작업 집합(working set)이라 공유 DLL 페이지를 포함한다. 계획 3절의 예상 2~5 MB보다 크다.
- "프로그램이 쓴 시간"에는 로그 쓰기가 들어 있다. "감지 지연"은 프로세스 안의 경로(큐 → 이벤트 깨움 → SSID 대조 → `joined`)만 잰 값이고 OS가 Wlan 알림을 콜백으로 넘기기까지의 시간은 들어 있지 않다.
- `resources`의 60초 뒤 표본과 24시간 뒤 값, 실제 SSID 접속 뒤 `ncsi`의 OS 인식 지연은 잴 수 없었다(`run`을 돌리지 않았고 연결할 Wi-Fi가 없다).

## 확인하지 못한 것

- 매장 시험, 실제 `KT_starbucks`/`KT_starbucks_Secure` 연결에서의 포털 흐름, 포털 창이 뜨는지(안 뜸/일반 페이지/포털).
- Wlan 알림 콜백이 실제 연결에서 SSID를 주는지. 이 PC의 Wi-Fi 인터페이스는 시험 시점에 연결돼 있지 않았다. `WlanRegisterNotification` 등록과 `WlanEnumInterfaces`, `WlanQueryInterface`(연결 안 됨 응답)는 확인했지만 연결 완료 알림 자체는 받아 보지 못했다.
- 위치 권한이 꺼진 상태에서 알림과 조회의 SSID가 비는지(계획의 첫 번째 조사 항목). 코드는 알림의 SSID가 비면 조회로 다시 읽고, 그래도 못 읽으면 아무것도 하지 않는다(로그에도 남기지 않는다).
- `IP_UNICAST_IF`로 요청이 실제로 와이파이 인터페이스로 나가는지(유선 동시 연결, 패킷 캡처). 루프백 시험은 바인딩을 건너뛴다. 소켓 옵션을 건 `connect`가 외부 주소에서 성공하는 경로는 실행해 보지 않았다.
- `on`, `off`, `run` 본체, HKCU Run 등록과 삭제, 로그온 때의 자동 시작, `off`의 정지 대기. 시험 규칙상 실행하지 않았다. 뮤텍스와 정지 이벤트의 조합만 `ipc-selftest`로 확인했다(그동안 `status`가 잠깐 `on`으로 보일 수 있는 시험이다).
- 실제 기본 브라우저 열기(`ShellExecuteW`). 시험 빌드는 열지 않는다.
- 유선이 기본 경로일 때의 이름 풀이, 24시간 상주 비용, `ncsi` 사건의 실제 값, 코드 서명과 SmartScreen.
- 요청 바이트 정답 파일(macOS 구현이 만든 것)은 아직 없어서, `selftest.py`의 기준 모형(Swift 요청 구성을 따라 한 것)과만 대조했다.
