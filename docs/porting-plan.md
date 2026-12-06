# Windows 포팅 설계

> **기록용 문서.** 이 설계는 여러 언어로 포팅해 비교하던 때의 것이다. 지금은 Rust만 남아 있고, 언어별 추천과 C#, C++, Python 항목은 역사다. 제거 전 코드는 커밋 `b787956`에 있다.

macOS 전용 freepass-wifi를 Windows로 옮기고 대상 와이파이를 넓히기 위한 설계다. 코드는 아직 없다.
조사 기준일은 2026-12-02다.

이 문서에서 **확인됨**은 저장소의 기존 분석(`docs/teardown.md`, `Sources/freepass-wifi.swift`)이나 기준일에 직접 읽은 공식 페이지에 근거가 있다는 뜻이다. **조사 필요**는 근거를 찾지 못했다는 뜻이며, 그 항목에 적힌 내용은 가설이다.

## 핵심 결정

1. **대상은 포털 흐름과 약관 링크가 둘 다 확인된 와이파이로 한정한다.** 지금 이 조건을 채우는 것은 `KT_starbucks`와 `KT_starbucks_Secure`뿐이다. `Public WiFi Free`와 KTX 와이파이는 현장 조사가 끝나야 넣을 수 있다.
2. **`Public WiFi Secure`는 대상에서 뺀다.** 공식 안내에 따르면 접속 화면을 거치지 않으므로 대신 보낼 요청이 없다.
3. **Windows에는 SSID별로 포털 처리를 맡는 API가 확인되지 않았다.** 그래서 창을 막는 대신, 시스템이 브라우저를 열기 전에 인증을 끝내는 방식으로 간다. 이 방식이 통하는지는 측정해야 안다.
4. **움직이는 조건은 "연결된 SSID가 목록에 있고, 직접 보낸 탐지 요청이 예상한 포털 호스트로 가로채였을 때"다.** NCSI 판정에는 의존하지 않는다.
5. **관리자 권한 없이 사용자 세션에서 도는 에이전트로 만든다.** 세션 0 서비스는 실패했을 때 브라우저를 열기 어렵다.
6. **Rust와 C# 두 가지를 먼저 포팅해 측정한다.** 추천 순위는 Rust, C#, C++, Python이다.
7. **모든 포트는 같은 JSON Lines 로그를 쓰고, 같은 응답 묶음과 요청 바이트 정답 파일로 검증한다.**

## 1. 대상 와이파이

| SSID | 운영 | 포털 유무 | 흐름 | 상태 |
|---|---|---|---|---|
| `KT_starbucks` | KT | 있음 | 확인됨 | 포팅 대상 |
| `KT_starbucks_Secure` | KT | 있음 | 확인됨 | 포팅 대상 |
| `Public WiFi Free` | 과학기술정보통신부, NIA, 이동통신 3사 | 있음 | 조사 필요 | 조사 뒤 결정 |
| `Public WiFi Secure` | 위와 같음 | 없음 | 해당 없음 | 제외 |
| KTX 열차 와이파이 | 코레일 | 조사 필요 | 조사 필요 | 조사 뒤 결정 |

### KT_starbucks, KT_starbucks_Secure

흐름은 `docs/teardown.md`에 있고 macOS 구현이 그대로 따른다. 요약하면 탐지 요청이 302로 가로채이고, `/webauth/index.html`(Secure는 `/webauth/secure.html`), `/webauth/redirection*.php`, `POST /starbucks/index_kr.html`, `POST /starbucks/auth_issue.php` 순서로 간다. 호스트는 전부 `first.wifi.olleh.com`이고 전 구간이 HTTP다.

Windows에서 새로 확인할 것은 두 가지다.

- **탐지 URL.** macOS 구현은 `http://captive.apple.com/hotspot-detect.html`을 직접 요청하고 `Location` 헤더를 따라간다. 이 요청은 OS와 무관한 평범한 HTTP GET이므로 Windows에서도 같은 URL을 쓴다. 게이트웨이가 `http://www.msftconnecttest.com/connecttest.txt`도 같은 방식으로 가로채는지는 조사 필요다.
- **User-Agent.** 지금은 macOS Safari 문자열을 보낸다. 포털이 무엇을 검사하는지 모르므로, 첫 구현은 검증된 요청을 바이트 단위로 그대로 보낸다. Windows 브라우저 문자열로 바꿔도 통과하는지는 매장에서 따로 시험한다.

### Public WiFi Free

확인됨 (공식 안내 <https://www.wififree.kr/pu/si/N01.do>, <https://www.wififree.kr/pu/fq/S01.do>):

- SSID 이름은 `Public WiFi Free`다.
- SSID를 고르고 웹브라우저를 실행한 뒤, 접속 화면 가운데의 "공공와이파이 이용하기"를 누르면 연결된다.
- 접속 지속 시간은 1시간 단위로 제한된다.
- 서비스는 이동통신 3사(KT, SKT, LG U+)의 협조로 운영된다.

조사 필요:

- 포털 호스트, 요청 순서, 필드, 쿠키. 공식 안내에는 버튼 하나만 나온다.
- 통신사나 장소(버스, 주민센터 등)에 따라 포털 구현이 다른지. 다르다면 포털마다 따로 분석하고 따로 분기해야 한다.
- 접속 화면에 약관이나 개인정보 동의 문구가 있는지. 공식 안내 페이지에서는 약관 링크를 찾지 못했다.
- 1시간 제한이 끝났을 때 포털이 다시 뜨는지, 연결이 끊기는지. 다시 뜬다면 접속 시점 외에도 움직여야 한다.
- 지자체가 따로 운영하는 SSID(서울의 `SEOUL` 등)는 이 표의 대상이 아니다.

### Public WiFi Secure

확인됨 (공식 안내 <https://www.wififree.kr/pu/si/N021.do>): 사용자 이름 `wifi`, 암호 `wifi`로 접속하며 "Public WiFi 접속화면 페이지를 거치지 않고 바로 인터넷 이용 가능"하다.

포털이 없으므로 이 도구가 할 일이 없다. 802.1X 프로필을 대신 설정해 주는 기능은 "문서화된 포털 흐름에 필요한 것만 처리한다"는 규칙 밖이라 만들지 않는다.

### KTX 열차 와이파이

확인된 것이 없다. 코레일 공식 안내 페이지를 찾지 못했다(`letskorail.com`의 옛 안내 주소는 404다).

조사 필요:

- SSID의 정확한 철자. 요청서의 `KTX_WiFi`, 흔히 쓰이는 `KTX-WiFi-Free` 모두 공식 근거를 찾지 못했다. 철자가 틀리면 아예 동작하지 않으므로 현장에서 직접 읽어야 한다.
- 열린 SSID에 포털이 있는지, 있다면 약관 동의인지 광고 화면인지.
- 운영 사업자, 약관과 개인정보 안내 주소, 데이터 제한.
- Secure SSID는 한 언론 기사가 802.1X 방식이라고 전하지만 코레일이 확인한 내용이 아니다. 사실이라면 `Public WiFi Secure`와 같은 이유로 제외한다.

### 새 포털 조사 절차

포털마다 `docs/portals/<이름>.md`를 만들고 `docs/teardown.md`와 같은 형식으로 쓴다.

1. 현장에서 브라우저 개발자 도구로 접속부터 인터넷 개통까지를 HAR로 저장한다.
2. HAR에서 요청 순서, 헤더 순서, 쿠키가 생기는 곳(응답 헤더인지 스크립트인지), 폼 필드, 성공 판정 기준을 정리한다.
3. 기기를 식별하는 값(IP, MAC, 세션 ID 등)의 키 이름을 적어 마스킹 목록에 넣는다.
4. 접속 화면에 나오는 약관과 개인정보 문구, 링크를 그대로 옮겨 적는다.
5. 값을 가린 응답을 `testdata/<이름>/`에 넣는다.
6. 이미 인증된 상태로 재접속했을 때, 세션이 만료됐을 때의 응답도 저장한다.

HAR 원본에는 MAC과 IP가 들어 있으므로 저장소에 올리지 않는다.

## 2. Windows 플랫폼

### macOS와의 대응

| macOS | Windows | 근거 |
|---|---|---|
| `CNSetSupportedSSIDs`로 포털 처리 등록 | 대응하는 API 없음 | 조사 필요 |
| `CaptiveNetwork` 단계가 `ThirdPartyApp`일 때 동작 | Wlan 연결 알림 + SSID 대조 + 직접 탐지 | 설계 |
| `IP_BOUND_IF` | `IP_UNICAST_IF` | 확인됨 |
| `CNMarkPortalOnline` | 없음. NCSI가 스스로 재판정 | 확인됨 |
| `brew services` | 사용자 세션 자동 시작 | 설계 |
| `/usr/bin/open` | 기본 브라우저 실행 | 설계 |

### 포털 감지 (NCSI)

확인됨 (Microsoft Learn의 NCSI 개요, FAQ, 문제 해결 문서):

- Windows 10과 11은 `http://www.msftconnecttest.com/connecttest.txt`를 받아 본문에 `Microsoft Connect Test`가 있는지 본다. IPv6용은 `http://ipv6.msftconnecttest.com/connecttest.txt`다.
- 응답이 왔지만 본문이 다르거나 302 같은 상태가 오면 핫스팟으로 판정한다.
- 핫스팟 판정은 능동 탐지가 `Microsoft Connect Test`를 돌려받아야 풀린다.
- 로그인이 필요한 네트워크면 Windows가 기본 브라우저로 로그인 페이지를 연다. Microsoft는 이를 의도된 동작이라고 설명한다.
- 수동 탐지는 기본 15초 간격이고, 사용자가 로그인해 있을 때만 돈다.

설계에서는 NCSI 판정을 계기로 쓰지 않는다. NCSI가 핫스팟을 알리는 시점은 브라우저를 여는 시점과 같아서, 그때 움직이면 이미 늦다. 대신 Wlan 연결 알림을 받자마자 직접 탐지 요청을 보낸다.

NCSI 상태는 측정용으로만 읽는다. `INetworkListManager`로 인터넷 연결 상태가 바뀐 시각을 기록하면 "인증 후 Windows가 인터넷을 인식하기까지" 시간을 잴 수 있다. 핫스팟 여부를 알려 주는 속성(`NLM_INTERNET_CONNECTIVITY_WEBHIJACK`)의 정확한 사용법은 이번에 읽은 문서에 없어서 조사 필요다.

### SSID 감지 (Wlan API)

- `WlanRegisterNotification`으로 ACM 알림을 구독하고, 연결 완료 알림에 담긴 SSID를 목록과 대조한다.
- 에이전트가 시작될 때 이미 연결돼 있을 수 있으므로 `WlanQueryInterface`로 현재 연결도 한 번 읽는다.
- SSID 비교는 바이트 단위로 정확히 일치할 때만 참이다. 부분 일치나 대소문자 무시는 하지 않는다.
- 같은 연결에서 한 번 처리했으면 연결이 끊길 때까지 다시 움직이지 않는다. macOS 구현의 `settled`와 같은 역할이다.

조사 필요: Windows 11 24H2부터 SSID를 돌려주는 Wlan API는 위치 접근 권한을 요구하는 것으로 알려져 있다. 권한이 꺼져 있을 때 연결 알림의 SSID가 비는지, 호출이 실패하는지, 사용자에게 무엇을 안내해야 하는지를 실제 기기에서 확인해야 한다. 이 항목이 막히면 설계 전체가 영향을 받으므로 가장 먼저 확인한다.

열린 SSID는 누구나 같은 이름으로 만들 수 있다. 이름이 맞아도 탐지 요청이 예상한 포털 호스트로 가로채이지 않으면 아무것도 보내지 않는다.

### 인터페이스 바인딩

확인됨 (Microsoft Learn의 IPPROTO_IP 소켓 옵션 문서): `IP_UNICAST_IF`는 IPv4 송신 인터페이스를 정한다. 값은 인터페이스 인덱스이며 **네트워크 바이트 순서**로 넣어야 한다. Windows Vista부터 지원한다.

- Wlan API가 주는 인터페이스 GUID를 `GetAdaptersAddresses` 등으로 인덱스로 바꾼다.
- 소켓을 만들고 `connect` 전에 옵션을 건다. 실패하면 요청을 보내지 않는다.
- 유선과 와이파이를 함께 쓰는 기기에서 요청이 와이파이로 나가는지를 패킷 캡처로 한 번 확인한다.

이름 풀이는 macOS 구현처럼 시스템 리졸버를 쓴다. 유선이 기본 경로일 때 리졸버가 와이파이 쪽 DNS를 쓰는지는 조사 필요다. 문제가 되면 `DnsQueryEx`에 인터페이스 인덱스를 지정하는 방법을 검토한다.

HTTP는 macOS 구현처럼 소켓 위에 직접 쓴다. 헤더 순서를 정해진 대로 보내야 하는데 WinHTTP나 `HttpClient` 같은 상위 클라이언트는 순서와 송신 인터페이스를 보장하지 않는다. 전 구간이 HTTP라 TLS는 필요 없다.

### 포털 창 억제

확인된 범위에서는 **macOS처럼 깔끔하게 막을 방법이 없다.**

| 방법 | 평가 |
|---|---|
| SSID별 포털 처리 등록 | NCSI 문서에 그런 API가 없다. UWP의 `HotspotAuthenticationContext`는 통신사 프로비저닝이 전제인 것으로 알려져 있으나 이번에 확인하지 못했다. 조사 필요 |
| 수동 탐지 끄기 (`DisablePassivePolling=1`) | 관리자 권한이 필요하고 모든 네트워크에 적용된다. 채택하지 않는다 |
| 능동 탐지 끄기 (`NoActiveProbe=1`, `EnableActiveProbing=0`) | Microsoft가 권하지 않는다. 다른 구성 요소가 NCSI에 의존한다. 채택하지 않는다 |
| 브라우저보다 먼저 인증 끝내기 | 채택. 통하는지는 측정 대상 |

레지스트리로 탐지를 끄면 이 도구와 무관한 와이파이에서도 로그인 창이 뜨지 않게 되므로, 선택 기능으로도 넣지 않는다.

먼저 끝내기 방식에서 예상되는 결과는 셋이다. 어느 쪽이 얼마나 나오는지가 4절의 측정 항목이다.

- 브라우저가 열리지 않는다. NCSI의 탐지보다 인증이 먼저 끝난 경우.
- 브라우저가 열렸다가 MSN 같은 일반 페이지로 간다. 탐지가 먼저 가로채였지만 탭이 뜰 때는 인증이 끝난 경우.
- 브라우저에 포털이 그대로 뜬다. 인증이 늦은 경우.

두 번째와 세 번째가 대부분이라면 Windows 판의 가치는 "버튼을 안 눌러도 된다"로 줄어든다. README의 Windows 설명은 측정 결과를 본 뒤에 쓴다.

### 실행 형태

사용자 세션에서 도는 창 없는 프로세스로 만든다.

- 세션 0에서 도는 Windows 서비스는 사용자의 기본 브라우저를 바로 열 수 없다. 실패 시 포털을 브라우저로 여는 것이 규칙이므로 서비스는 맞지 않는다.
- Wlan 알림 구독과 소켓 옵션은 관리자 권한이 필요 없다.
- 자동 시작은 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`에 등록한다. 관리자 권한이 필요 없고 `off`에서 지우기 쉽다.
- 비정상 종료 시 재시작이 필요하다고 판단되면 작업 스케줄러로 바꾼다. 일반 사용자가 로그온 계기 작업을 만들 수 있는지는 조사 필요다.

명령은 macOS와 같다.

| 명령 | 동작 |
|---|---|
| `on` | 자동 시작을 등록하고 에이전트를 (다시) 띄운 뒤 상태를 출력 |
| `off` | 에이전트를 끝내고 자동 시작을 지운 뒤 상태를 출력 |
| `status` | 등록 여부와 실행 여부를 읽어 출력. 읽기 전용 |
| `run` | 에이전트 본체. 도움말에 나오지 않음 |

에이전트는 한 사용자당 하나만 돈다. 이름 있는 뮤텍스로 중복 실행을 막는다.

### 실패 처리

macOS 구현과 같다. 처리에 실패했고 직접 탐지로도 인터넷이 닫혀 있으면 기본 브라우저로 탐지 URL을 연다. Windows가 이미 브라우저를 열었을 수 있어 탭이 둘이 될 수 있다. 이를 피할 수 있는지는 창 억제 측정 결과를 보고 정한다.

### 배포

조사 필요로 남긴다. 후보는 GitHub 릴리스의 실행 파일, winget, Scoop이다. 서명하지 않은 실행 파일은 SmartScreen 경고가 뜨므로 코드 서명 비용을 함께 따져야 한다.

## 3. 언어 비교

수치는 비슷한 규모의 Windows 프로그램에서 흔히 보는 범위로 잡은 **예상치**다. 측정값이 아니며, 4절의 측정으로 바꿔 넣는다.

이 프로그램은 접속할 때 HTTP 요청 네댓 번을 보내고 나머지 시간은 알림을 기다린다. 처리 시간은 포털 응답 시간이 대부분이라 언어 차이는 수 밀리초 수준일 것으로 본다. 실제로 갈리는 것은 상주 메모리, 콜드 스타트, 배포 크기, 설치 조건이다.

| | Rust | C# | C++ | Python |
|---|---|---|---|---|
| 배포 형태 | 단일 exe | Native AOT 단일 exe, 또는 .NET Framework 4.8용 exe | 단일 exe | PyInstaller 묶음 |
| 예상 크기 | 0.3–1 MB | AOT 3–8 MB, Framework용 0.1 MB 안팎 | 0.1–0.5 MB | 10–20 MB |
| 예상 상주 메모리 | 2–5 MB | AOT 10–20 MB, Framework 20–40 MB | 2–4 MB | 20–35 MB |
| 예상 시작 시간 | 수 ms | AOT 수십 ms, Framework 100 ms 안팎 | 수 ms | 0.3–1 s |
| 런타임 설치 | 불필요 | AOT는 불필요. Framework 4.8은 Windows 10/11에 기본 포함 | 정적 링크 시 불필요 | 불필요(묶음) |
| Win32 접근 | `windows` 크레이트 | P/Invoke 선언 직접 작성 | 직접 호출 | `ctypes` |
| 구현 난이도 | 중 | 하 | 상 | 하 |

### Rust

- 장점: 런타임 없는 작은 단일 파일. 메모리 안전. `windows` 크레이트가 Wlan, 소켓, 레지스트리를 모두 다룬다. 소켓 위에 HTTP를 직접 쓰기에 무리가 없다.
- 단점: Win32 호출은 `unsafe`다. 정규식 크레이트를 넣으면 크기가 늘어난다. 빌드 도구 설치가 필요하다.
- Swift 원본과 구조가 가장 비슷하게 옮겨진다(값 타입, `Result`, 열거형 오류).

### C#

- 장점: 가장 빨리 쓸 수 있다. 정규식, JSON, 소켓이 표준 라이브러리에 있다. .NET Framework 4.8로 만들면 런타임 설치 없이 아주 작은 exe가 된다.
- 단점: Wlan API는 P/Invoke 선언을 직접 써야 하고 콜백 수명 관리에 주의가 필요하다. 상주 메모리가 크다. Native AOT는 크기가 크고, Framework 4.8은 새 언어 기능을 못 쓴다.
- 어느 쪽으로 만들지는 포팅을 시작할 때 정하고, 한 가지만 측정한다.

### C++

- 장점: 가장 작고 가볍다. Win32 헤더를 그대로 쓴다.
- 단점: 응답 파싱과 문자열 처리를 손으로 써야 해 코드가 가장 길고, 신뢰할 수 없는 포털 응답을 다루는 코드에서 메모리 오류 위험이 가장 크다. Rust가 같은 크기와 성능을 더 안전하게 낸다.

### Python

- 장점: 포털 흐름을 가장 빨리 시험해 볼 수 있다.
- 단점: 배포가 무겁고 시작이 느리다. PyInstaller 묶음은 백신 오탐이 잦다. 상주 프로세스로 두기엔 메모리가 크다.
- 배포용으로는 맞지 않는다.

### 추천 순위

1. **Rust.** 크기, 메모리, 안전성이 고르게 좋고 원본 구조와 가깝다.
2. **C#.** 구현이 가장 쉽고 기본 포함된 런타임을 쓸 수 있다. 상주 메모리가 약점이다.
3. **C++.** 수치는 가장 좋지만 Rust 대비 얻는 것보다 잃는 것이 많다.
4. **Python.** 배포 조건에서 탈락한다.

**먼저 포팅해 측정할 후보는 Rust와 C#이다.** 두 결과의 차이가 사용자가 체감할 수준이 아니면 유지 보수가 쉬운 쪽을 고른다. C++과 Python은 두 후보가 모두 막혔을 때만 진행한다.

## 4. 로깅

로그는 두 가지 질문에 답해야 한다. 얼마나 빠르고 가벼운가, 그리고 실패했을 때 어디서 왜 실패했는가.

### 위치와 형식

- 경로: `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`
- 형식: JSON Lines. 한 줄에 사건 하나. UTF-8, 줄 끝은 `\n`.
- 크기가 1 MB를 넘으면 `.1`로 돌리고 세 개까지 둔다.
- 메시지 문자열은 영어 시스템 메시지만 쓴다(기존 규칙).

macOS 구현의 텍스트 로그는 바꾸지 않는다. JSON Lines는 Windows 포트의 형식이다.

### 공통 필드

| 필드 | 뜻 |
|---|---|
| `v` | 스키마 버전. `1`부터 |
| `ts` | UTC 시각, ISO 8601, 밀리초 |
| `mono_ms` | 프로세스 시작 뒤 단조 시계 값. 구간 계산은 이 값으로 한다 |
| `impl` | `rust`, `csharp` 등 |
| `ver` | 프로그램 버전 |
| `run` | 프로세스 실행마다 새로 만드는 무작위 ID |
| `join` | 접속 한 번마다 새로 만드는 무작위 ID. 접속과 무관한 사건에는 없음 |
| `event` | 아래 표의 사건 이름 |

### 사건

| `event` | 추가 필드 | 언제 |
|---|---|---|
| `started` | `os_build` | 에이전트 시작 |
| `joined` | `ssid`, `portal` | 목록에 있는 SSID에 연결됨 |
| `request` | `seq`, `method`, `url`, `status`, `bytes`, `dns_ms`, `connect_ms`, `ttfb_ms`, `total_ms` | 요청 하나가 끝남 |
| `request_failed` | `seq`, `method`, `url`, `stage`, `reason` | 요청이 실패함. `stage`는 `dns`, `connect`, `send`, `receive` |
| `outcome` | `ok`, `result`, `code`, `attempts`, `auth_ms`, `open_ms`, `total_ms` | 접속 한 번의 처리가 끝남 |
| `fallback` | `reason` | 브라우저로 포털을 엶 |
| `ncsi` | `state` | Windows가 본 인터넷 연결 상태가 바뀜 |
| `resources` | `rss_kb`, `cpu_ms`, `handles` | 시작 60초 뒤, 그리고 매 `outcome` 뒤 |
| `stopped` | `reason` | 에이전트 종료 |

`outcome`의 `result`는 macOS 구현의 결과 문구를 그대로 쓴다: `authorized`, `already authorized`, `already online`, `consent rejected`, `authorized but still offline`, `network changed`, `network unreachable`, `unrecognized portal`. 처리가 달라지는 경우에만 값을 늘린다(기존 규칙). `code`는 포털이 돌려준 결과 코드(`result_cd`)다.

`unrecognized portal`에는 어느 단계에서 모양이 달랐는지를 `step`에 적는다: `probe`, `entry`, `branch`, `consent_page`, `consent_fields`. 현장에서 재현하기 어려운 실패라서 이 값이 없으면 원인을 찾을 수 없다.

### 지표

**성능**

| 지표 | 계산 |
|---|---|
| 감지 지연 | `joined`의 `mono_ms`에서 Wlan 알림 수신 시각을 뺀 값. 수 ms여야 한다 |
| 인증 시간 (`auth_ms`) | 첫 탐지 요청부터 동의 요청 응답까지 |
| 개통 대기 (`open_ms`) | 동의 요청 응답부터 직접 탐지가 성공할 때까지 |
| 전체 시간 (`total_ms`) | `joined`부터 `outcome`까지 |
| 요청별 시간 | `request`의 `dns_ms`, `connect_ms`, `ttfb_ms`, `total_ms` |
| OS 인식 지연 | `outcome`부터 `ncsi`가 인터넷 연결됨으로 바뀔 때까지 |
| 상주 비용 | `resources`의 `rss_kb`, `cpu_ms` |
| 배포 크기, 콜드 스타트 | 로그 밖에서 잰다. 5절의 측정표에 적는다 |

언어 비교에서 의미 있는 값은 감지 지연, `auth_ms`에서 요청별 `total_ms` 합을 뺀 값(프로그램이 쓴 시간), 상주 비용이다. 나머지는 포털과 무선 환경이 정한다.

**기능**

| 지표 | 계산 |
|---|---|
| 성공률 | `ok`가 참인 `outcome`의 비율. `portal`, `impl`별로 |
| 실패 분포 | `result`와 `step`별 건수 |
| 재시도 | `attempts`의 분포 |
| 브라우저 대체 실행 비율 | `fallback` 건수 / `joined` 건수 |
| 포털 창 발생 | 자동으로 알 수 없다. 현장 시험표에 사람이 적는다 |

포털 창 발생 여부는 프로그램이 믿을 만하게 알아낼 방법을 찾지 못했다. 다른 프로세스의 창을 들여다보는 기능은 넣지 않는다. 현장 시험자가 `join` ID 옆에 "안 뜸 / 일반 페이지 / 포털"을 적는다.

### 마스킹

기존 규칙을 그대로 지킨다. 로그에 찍는 URL의 쿼리에서 `ID`, `ip`, `mac`, `ap_mac` 값을 `<masked>`로 바꾼다.

포털이 늘어나므로 다음을 더한다.

- 마스킹 키 목록은 포털마다 따로 둔다. 새 포털은 조사 절차 3번에서 목록을 정한다.
- 목록이 확정되지 않은 포털의 URL은 쿼리 값을 전부 가린다. 가릴 키를 고르는 방식이 아니라 남길 키를 고르는 방식으로 시작한다.
- 요청 본문, 응답 본문, 쿠키 값, `Location` 헤더 원문은 기록하지 않는다. 본문은 크기만 적는다.
- BSSID(AP의 MAC)는 기록하지 않는다. SSID는 기록한다.
- 사용자 이름이 들어가는 경로는 기록하지 않는다.

마스킹은 공통 테스트로 검증한다(6절). 값이 든 URL을 넣고 로그 줄에 그 값이 없는지 본다.

## 5. README 약관 안내

### 확인한 링크

| 대상 | 문서 | 주소 | 상태 |
|---|---|---|---|
| KT_starbucks | KT 개인정보처리방침 | <https://first.wifi.olleh.com/starbucks/privacy_new.html> | 확인됨. `http`와 `https` 모두 열림 |
| KT_starbucks | KT 무선인터넷 서비스 이용약관 | | 확인 필요. 전문은 인증 페이지에 표시되나 단독 주소를 찾지 못함 |
| Public WiFi Free | 이용약관 | | 확인 필요. `wififree.kr`의 이용안내, 안전하게 이용하기, FAQ에 링크 없음 |
| Public WiFi Free | 개인정보 안내 | | 확인 필요 |
| Public WiFi Free | 서비스 이용안내(약관 아님) | <https://www.wififree.kr/pu/si/N01.do> | 확인됨 |
| KTX 열차 와이파이 | 이용약관, 개인정보 안내 | | 확인 필요 |

`wififree.kr`의 "이용문의"와 "App 다운로드" 페이지는 읽지 못했다. 약관은 포털 접속 화면에만 있을 수도 있으므로 현장 조사 4번에서 함께 확인한다.

### 원칙

- **약관 링크를 확인하지 못한 와이파이는 릴리스에 넣지 않는다.** 사용자가 읽을 수 없는 약관에 대신 동의하게 만들 수는 없다.
- README에는 확인한 주소만 싣는다. "확인 필요" 표시는 이 설계 문서에만 두고 README에는 내보내지 않는다. README에 실린 와이파이는 모두 링크가 있어야 한다.
- "동의한 것으로 간주한다"는 문장은 이 도구가 하는 일을 사용자에게 알리는 문장이다. 운영자와의 관계에서 어떤 효력이 있는지는 이 문서가 판단하지 않는다. 각 포털이 요구하는 동의 방식(체크박스, 버튼)과 요청에 동의 여부가 실리는지를 포털 분석 문서에 적어 둔다.
- 접속 화면에 약관 동의가 없고 버튼만 있는 포털이라면, README에는 "이 화면의 버튼을 대신 누른다"만 쓰고 동의 문구를 지어내지 않는다.

### 문안

지금의 "동의 내용" 절을 아래 구조로 바꾼다. 표의 행은 릴리스에 들어간 와이파이만 남긴다.

```markdown
## 동의 내용

이 도구는 아래 와이파이의 인증 페이지에서 사용 시작 버튼을 대신 누릅니다.
`freepass-wifi on`을 실행하면, 아래 와이파이에 연결할 때마다 해당 와이파이의 약관과
개인정보 수집·이용에 직접 버튼을 눌러 동의한 것과 같이 동의한 것으로 간주합니다.
켜기 전에 각 약관을 읽어 주세요.

| 와이파이 | 운영 | 약관 | 개인정보 |
|---|---|---|---|
| KT_starbucks, KT_starbucks_Secure | KT | 인증 페이지에 표시 | <https://first.wifi.olleh.com/starbucks/privacy_new.html> |

**정보를 수집하는 곳은 각 와이파이의 운영자입니다.**
**이 도구는 개인정보를 따로 모으지 않으며, 각 와이파이의 인증 페이지 외의 곳으로 보내지도 않습니다.**

동의하지 않는 와이파이가 하나라도 있으면 이 도구를 켜지 마세요.
```

와이파이별로 켜고 끄는 기능은 넣지 않는다. 명령은 `on`, `off`, `status` 셋으로 유지하고, 그래서 마지막 문장이 필요하다. 대상이 늘어 이 제약이 불편해지면 그때 다시 정한다.

KT 항목의 수집 항목과 보유 기간(단말 MAC 주소, 기기 종류, 쿠키, 3개월) 설명은 지금 README에 있는 문장을 표 아래에 그대로 둔다. 다른 와이파이는 포털 화면에서 확인한 내용만 같은 형식으로 더한다.

## 6. 병렬 포팅 분담

### 디렉터리

macOS 쪽 파일(`Sources/`, `Formula/`, `.github/workflows/release.yml`)은 건드리지 않는다.

```
Sources/freepass-wifi.swift     macOS (그대로)
Formula/                        macOS (그대로)
windows/
  rust/                         Rust 포트
  csharp/                       C# 포트
  cpp/                          (보류)
  python/                       (보류)
spec/
  log-schema.json               로그 스키마 (4절)
  portals.md                    포털별 상수: SSID, 호스트, POST 허용 경로, 마스킹 키
testdata/
  kt-starbucks/                 가린 응답 묶음과 요청 바이트 정답 파일
  kt-starbucks-secure/
tools/
  mock-portal/                  응답 묶음을 재생하는 로컬 서버
  bench/                        로그를 읽어 지표 표를 만드는 스크립트
docs/
  teardown.md                   (그대로)
  porting-plan.md               이 문서
  portals/                      새 포털 분석
  measurements.md               측정 결과
```

포트끼리 코드를 공유하지 않는다. 공유하는 것은 `spec/`, `testdata/`, `tools/`뿐이다.

### 작업 묶음

| | 작업 | 산출물 | 선행 |
|---|---|---|---|
| A | 플랫폼 확인 | 위치 권한, 바인딩, 창 억제, 자동 시작에 대한 실험 결과. 2절의 조사 필요 항목을 지움 | 없음 |
| B | 공통 규격 | `spec/`, `testdata/kt-starbucks*`, `tools/mock-portal`, `tools/bench` | 없음 |
| C | Rust 포트 | `windows/rust/` | B의 규격 초안 |
| D | C# 포트 | `windows/csharp/` | B의 규격 초안 |
| E | 포털 현장 조사 | `docs/portals/*.md`, 새 `testdata/` | 현장 방문 |
| F | README 약관 절 | README 수정안 | E |
| G | 측정과 선택 | `docs/measurements.md`, 언어 결정 | C, D |

A와 B는 바로 시작할 수 있고 서로 독립이다. C와 D는 B의 규격 초안이 나오면 동시에 진행한다. E는 현장 방문이 필요해 일정이 따로 간다. A에서 위치 권한 문제가 설계를 바꿀 정도로 나오면 C와 D를 멈추고 2절을 다시 쓴다.

C와 D의 범위는 KT_starbucks 두 SSID다. 새 포털은 E가 끝난 뒤, 선택된 언어 하나에만 더한다.

`testdata/kt-starbucks*`의 응답 묶음은 매장에서 다시 받아야 한다. 저장소에는 응답 원문이 없고, `docs/teardown.md`와 Swift 코드의 정규식으로 모양만 알 수 있다. 그 전까지는 문서와 정규식에 맞춰 손으로 만든 응답으로 시작하고, 파일 이름에 `synthetic`을 붙여 구분한다.

### 공통 테스트

현장에 가지 않고 할 수 있는 검증은 셋이다.

1. **요청 바이트 대조.** 각 포트가 가짜 포털 서버를 상대로 흐름을 끝까지 돌리고, 서버가 받은 요청을 바이트 그대로 저장한다. 이것을 `testdata/`의 정답 파일과 비교한다. 정답 파일은 macOS 구현이 같은 서버에 보낸 요청으로 만든다. 헤더 순서, 쿠키 순서, 폼 인코딩이 원본과 같은지를 이것으로 본다.
2. **응답 변형.** 가짜 서버가 다음 경우를 재생하고, 각 포트의 `outcome`이 정해진 값인지 본다.

   | 경우 | 기대하는 `result` |
   |---|---|
   | 정상 | `authorized` |
   | Secure 정상 | `authorized` |
   | 이미 인증됨(환영 페이지로 이동) | `already authorized` |
   | 탐지가 바로 성공 | `already online` |
   | `result_cd`가 `2001`, `3001` | `consent rejected` |
   | 분기 링크 없음, 폼 없음, 동의 필드 모양 다름 | `unrecognized portal`과 해당 `step` |
   | Secure인데 `secure_id`가 빔 | `unrecognized portal` |
   | 동의 요청에 응답 없음 | `authorized` |
   | 연결 거부, 응답 중 끊김, 시간 초과 | `network unreachable` |
   | 포털 밖 호스트로 가는 폼 | `unrecognized portal`. 서버가 POST를 받지 않았는지도 확인 |

3. **로그 검사.** 각 포트의 로그를 `spec/log-schema.json`으로 검증하고, 응답 묶음에 넣어 둔 표식 값(가짜 MAC, IP, ID)이 로그 어디에도 없는지 찾는다.

가짜 서버는 루프백에서 돈다. 포털 호스트 이름을 루프백으로 돌리는 방법은 포트마다 테스트 전용 설정으로 두되, 배포 빌드에는 그 설정을 읽는 코드가 들어가지 않게 한다. "범용 URL 기능을 넣지 않는다"는 규칙 때문이다.

### 현장 시험

매장에서만 할 수 있는 검증이다. 포트마다 같은 표를 채워 `docs/measurements.md`에 넣는다.

| 항목 | 방법 |
|---|---|
| 첫 접속 | 와이파이를 잊게 한 뒤 다시 연결. 5회 |
| 재접속 | 인증된 상태에서 끊었다가 연결. 5회 |
| Secure SSID | 위 두 가지를 각각 3회 |
| 유선 동시 연결 | 유선이 기본 경로인 상태에서 첫 접속. 3회 |
| 절전 복귀 | 덮개를 닫았다 열기. 3회 |
| 포털 창 | 접속마다 "안 뜸 / 일반 페이지 / 포털"을 적음 |
| 실패 대체 | 가짜 응답을 쓸 수 없으므로, 목록에 없는 포털 와이파이에서 아무 요청도 나가지 않는지만 확인 |

같은 기기, 같은 매장, 같은 날에 두 포트를 번갈아 돌린다. 포털 응답 시간이 날마다 다를 수 있어서다.

### 측정표

`docs/measurements.md`에 포트별로 다음을 적는다. 3절의 예상치는 이 값으로 바꾼다.

| 항목 | 방법 |
|---|---|
| 실행 파일 크기 | 릴리스 빌드 파일 크기 |
| 콜드 스타트 | 재부팅 뒤 `status` 실행 시간. 5회 중앙값 |
| 상주 메모리, CPU | `resources` 사건. 시작 60초 뒤 값과 24시간 뒤 값 |
| 프로그램이 쓴 시간 | `auth_ms`에서 요청별 `total_ms` 합을 뺀 값. 가짜 서버 상대로 50회 중앙값 |
| 현장 `auth_ms`, `open_ms`, `total_ms` | 현장 시험 로그의 중앙값과 최댓값 |
| 성공률, 포털 창 분포 | 현장 시험표 |
| 코드 줄 수 | 포트 디렉터리의 소스 줄 수 |

### 선택 기준

1. 공통 테스트를 전부 통과하지 못한 포트는 탈락.
2. 현장 성공률이 낮은 쪽은 탈락. 원인이 언어가 아니라 구현 실수면 고친 뒤 다시 잰다.
3. 남은 차이가 상주 메모리와 크기뿐이면, 수십 MB 안쪽의 차이는 유지 보수 편의보다 가볍게 본다.

## 남은 조사 항목

우선순위 순이다.

1. Windows 11 24H2 이후 위치 권한이 꺼져 있을 때 Wlan 알림과 조회가 SSID를 주는지.
2. 브라우저보다 먼저 인증을 끝낼 수 있는지, 못 끝낼 때 사용자가 무엇을 보는지.
3. `Public WiFi Free` 포털의 흐름, 통신사별 차이, 접속 화면의 약관 문구와 링크, 1시간 만료 때의 동작.
4. KTX 열차 와이파이의 SSID 철자, 포털 유무와 흐름, 운영자, 약관 링크.
5. KT 무선인터넷 서비스 이용약관의 단독 주소.
6. KT 게이트웨이가 Windows 탐지 URL과 Windows 브라우저 User-Agent를 어떻게 다루는지.
7. 유선이 기본 경로일 때의 이름 풀이.
8. SSID별 포털 처리를 맡는 Windows API(`HotspotAuthenticationContext` 등)가 일반 앱에 열려 있는지.
9. 일반 사용자 권한으로 로그온 계기 작업을 만들 수 있는지, 배포 경로와 코드 서명.

## 참고한 자료

- 저장소: `docs/teardown.md`, `Sources/freepass-wifi.swift`, `README.md`, `AGENTS.md`
- 공공와이파이: <https://www.wififree.kr/index.do>, <https://www.wififree.kr/pu/si/N01.do>, <https://www.wififree.kr/pu/si/N021.do>, <https://www.wififree.kr/pu/fq/S01.do>
- KT: <https://first.wifi.olleh.com/starbucks/privacy_new.html>
- NCSI: <https://learn.microsoft.com/en-us/windows-server/networking/ncsi/ncsi-overview>, <https://learn.microsoft.com/en-us/windows-server/networking/ncsi/ncsi-frequently-asked-questions>, <https://learn.microsoft.com/en-us/troubleshoot/windows-client/networking/internet-explorer-edge-open-connect-corporate-public-network>
- 소켓 옵션: <https://learn.microsoft.com/en-us/windows/win32/winsock/ipproto-ip-socket-options>
- KTX Secure 접속 방식(비공식, 언론 기사): <https://www.wikitree.co.kr/articles/1154575>
