# freepass-wifi (C++ / Win32)

Windows 용 freepass-wifi 의 C++ 포트. Swift 원본(`Sources/freepass-wifi.swift`)의 동작을 따르고, Rust/C# 포트는 규약(로그 스키마, 이름)만 참고했다. Win32 와 표준 라이브러리만 쓴다. 외부 의존성 없음.

## 동작

Wi-Fi 에 붙을 때마다(Wlan 알림) 현재 SSID 가 `KT_starbucks` 또는 `KT_starbucks_Secure` 이면 캡티브 포털의 동의 요청을 보낸다. 흐름: 프로브 -> 진입 페이지 -> 분기 링크 -> 동의 페이지 -> `auth_issue.php` -> 열림 대기(재시도 창 10 s, 열림 대기 30 s) -> 실패 시 브라우저 폴백.

- 소켓 + 직접 HTTP/1.1 (WinHTTP 안 씀). 연결은 논블로킹 connect + select 8 s, DNS 는 보조 스레드에서 `getaddrinfo` 4 s 제한.
- `IP_UNICAST_IF` 에 Wi-Fi 인터페이스 인덱스를 네트워크 바이트 순서(`htonl`)로 지정.
- 응답 상한 4 MB, 헤더 줄 64 KB, 헤더 256 개. 상태 코드는 100..599 만 인정.
- NCSI(INetworkListManager) 상태 감시, 60 초마다 `resources` 이벤트.
- 뮤텍스 `Local\freepass-wifi`, 종료 이벤트 `Local\freepass-wifi-stop`, HKCU Run 값 `freepass-wifi` (다른 포트와 같은 이름: 포트들을 동시에 켜지 말 것).
- 로그: `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`, JSON Lines, `impl=cpp`, 1 MB 회전(.log/.1/.2), 파일 핸들 유지(FILE_APPEND_DATA). `log_url` 은 ID/ip/mac/ap_mac 값을 마스킹(빈 값 포함)하고 비출력 바이트를 퍼센트 인코딩, 약 2000 B 에서 파라미터 경계로 자른다.

## 명령

```
freepass-wifi on | off | status | run
```

`on` 은 Run 키 등록 후 분리 프로세스로 `run` 을 띄운다. 로그온 시 Run 키로 시작하면 콘솔 창이 잠깐 보일 수 있다(콘솔 서브시스템 exe).

## 빌드

MSVC 14.44 Build Tools (vswhere + vcvars64 를 build.ps1 이 찾는다).

```
powershell -File build.ps1            # Release + Test
powershell -File build.ps1 -Asan      # AddressSanitizer 빌드 (bin\asan)
powershell -File build.ps1 -Matrix    # 컴파일 옵션 비교표 (out\matrix)
powershell -File build.ps1 -Regex     # std::regex 실험 빌드 (out\matrix)
```

산출물: `bin\freepass-wifi.exe`(배포), `bin\test\freepass-wifi-test.exe`(시험).

## 시험 훅 (TEST_HOOKS 빌드 전용)

`/DTEST_HOOKS` 일 때만 `FREEPASS_TEST_MAP=host=127.0.0.1:port,...` (루프백만 허용, 목록에 없는 호스트는 실패)와 다음 명령이 생긴다: `scenario <portal> [--log F]`, `parse <files>`, `wlan-info`, `ncsi-state`, `logpath`, `logfill`, `idle`, `ipc-selftest`. 시험 빌드의 `on/off/run` 은 "disabled in the test build" 로 거부된다. build.ps1 은 배포 exe 에서 훅 문자열을 ASCII 와 UTF-16 으로 검색해 없음을 확인하고(시험 exe 에는 `FREEPASS_TEST_MAP` 이 있음을 반대로 확인).

시험 도구:
- `run-scenarios.py` 23 시나리오 + validate_log + report.py (`--exe`, `--skip-slow`)
- `diff-parse.py` 손으로 짠 파서와 Python `re`(bytes 패턴)의 차분 시험 + 변이 + 대형 입력
- `fuzz-http.py` 악성 HTTP 응답 30 종

## 컴파일 옵션 결정

선택: `/O1 /GL /Gy /Gw /Zc:inline /MT /GS /sdl /GR- /D_HAS_EXCEPTIONS=0`, 링크 `/LTCG /OPT:REF,ICF`. 최종 소스 기준 크기(바이트, 한 번 측정, 크기는 결정적):

| 변형 | 바이트 |
|---|---|
| O1 (배포) | 186,368 |
| O2 | 212,992 |
| O2 + Os | 185,856 |
| Ox + Os | 186,368 |
| Od | 260,096 |
| /MD (VC 런타임 재배포 필요) | 93,184 |
| /GL 없음 | 190,976 |
| OPT:REF,ICF 없음 | 755,712 |
| OPT:REF 만 | 192,000 |
| /Gy /Gw 없음 | 186,368 |
| 예외+RTTI 켬 | 204,288 |
| /GS /sdl 없음 | 193,024 |
| /guard:cf 추가 | 186,880 |
| /MANIFEST:NO | 186,368 |

- /O1 vs O2: O2 가 26 KB 크다. O2+Os 는 O1 과 사실상 같아(-0.5 KB) 단순한 O1 을 택했다. 이 프로그램은 네트워크 대기가 거의 전부라 속도 이득이 의미 없다.
- /MT: /MD 가 훨씬 작지만 VC 재배포 패키지가 없는 PC 에서 실행되지 않는다. 단일 exe 배포를 우선해 /MT.
- /GL /LTCG, /OPT:REF,ICF: 크기 이득(ICF 포함 약 6 KB, 링크 최적화 없으면 +570 KB). 유지.
- 예외/RTTI 끔: +18 KB 절약. 코드는 예외 없이 오류 값을 반환한다.
- /GS /sdl: 7 KB 비용, 보안 가치 때문에 유지. /guard:cf 는 +0.5 KB 지만 이득이 불분명해 넣지 않았다.
- 정적 CRT 의 바닥: 빈 `wmain` 이 102,912 B. printf 계열을 쓰면 +30 KB 이상이라 로그/콘솔 출력의 서식화를 직접 구현(`append_fixed`, `WriteFile`)해 약 37 KB 줄였다. 우리 코드는 약 53 KB.

## std::regex vs 손으로 짠 파서

Swift 는 정규식 5 개로 페이지를 읽는다. 둘을 모두 만들어 비교했고 **수작업 파서를 배포**한다.

- 크기: 같은 EH+RTTI 옵션에서 regex 빌드 338,432 B vs 수작업 256,000 B (약 +82 KB). regex 는 예외와 RTTI 도 요구한다.
- 시간/안정성: 2 MB 악성 입력(`data:{` 반복 180만 바이트)에서 std::regex 는 300 초 시험 제한을 넘겨도 끝나지 않았고, 수작업 파서는 같은 입력을 73 ms 에 처리한다. 다른 대형 입력도 수작업은 64~121 ms. std::regex 는 역추적과 재귀로 입력 길이에 따라 시간과 스택 위험이 있다.
- 정확성: 두 구현 모두 testdata 23 파일 + 변이에서 Python `re` 와 0 차이(수작업: 시드 1 에서 3473 입력, ASan 시드 11 에서 6923 입력, regex: 483 입력). 수작업 파서는 역추적 순서, 태그 길이(16 KB)와 시도 횟수(20000) 상한, 조기 종료로 O(n) 에 가깝게 유지한다.
- 차이점(의도): `\w`, `\s`, 대소문자 접기는 ASCII 만 처리한다. Swift NSRegularExpression 은 유니코드라 비ASCII 공백/문자에서 결과가 다를 수 있다(포털 응답은 ASCII 라 실사용 영향 없음).

## 안전성 쪽 의도된 차이

- 요청 URL 에 0x20 이하/0x7f 바이트나 잘못된 호스트 문자가 있으면 전송하지 않는다(요청 분할 방지).
- 청크/길이 숫자는 오버플로를 검사한다. 응답 4 MB 초과는 실패.
- 로그 URL 의 빈 ID/ip/mac 도 마스킹.

## 검증 결과 (최종 소스)

- 일반 시험 빌드: 23/23 시나리오, validate_log 0 문제, report.py 정상. 요청 바이트는 selftest 기준 모델과 일치.
- ASan 빌드: 23/23 시나리오(net-hang 포함), validate_log 0 문제, fuzz-http 30/30, 1.2~2.2 MB 악성 파서 입력 충돌 없음(230~585 ms).
- 로그 회전(20000 줄): .log/.1/.2 모두 1 MB 미만, 유효.
- `ipc-selftest`: 두 번째 뮤텍스 획득 거부, 종료 이벤트 동작. `status` 는 off 출력.

## 하지 않은 것 / 알려진 한계

- 실제 SSID 연결, Wlan 알림이 SSID 를 (위치 권한 때문에) 주는지, `IP_UNICAST_IF` 의 실제 동작은 실기 시험을 하지 못했다.
- `on/off/run` 실행, HKCU Run 등록, 에이전트 루프의 `resources`/`ncsi` 이벤트, 브라우저 열기는 실행하지 않았다(코드는 있으나 미실행).
- 스토어 시험 없음. macOS 에서 만든 골든 요청 바이트와의 직접 비교는 없고 selftest 모델과만 비교.
- compare.py 측정과 `docs/measurements.md` 의 C++ 열은 조율자가 따로 수행한다(compare.py 에는 `cpp` 빌드가 추가되어 있다).
