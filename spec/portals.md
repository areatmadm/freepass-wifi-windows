# 포털별 상수

모든 포트가 같은 값을 쓰기 위한 표다. 값은 macOS 판 저장소 [freepass-wifi-macos](https://github.com/freepass-wifi/freepass-wifi-macos)의 `Sources/freepass-wifi.swift`(이하 Swift)에서 그대로 옮겼고, Swift에 없는 값은 `docs/teardown.md`에서 가져와 출처를 적었다. 둘 다 없는 값은 "미정"으로 두었다.

## 공통 (Swift 상수)

| 항목 | 값 | Swift |
|---|---|---|
| 탐지 URL | `http://captive.apple.com/hotspot-detect.html` | `probeURL` |
| 포털 호스트 | `first.wifi.olleh.com` | `portalHost` |
| POST 허용 경로 접두사 | `/starbucks/` | `portalPath` |
| 분기 링크 정규식 | `["'](http://first\.wifi\.olleh\.com/webauth/redirection\w*\.php[^"']*)["']` | `branchLink` |
| 동의 요청 파일 이름 | `auth_issue.php` | `consentPage` |
| 환영 페이지 표지 | 응답 본문에 `wireless.do`가 있음 | `welcomeMark` |
| 허용 SSID | `KT_starbucks`, `KT_starbucks_Secure` (바이트 단위 일치만. 2절 Wlan 설계는 `docs/porting-plan.md`) | `ssids` |
| 로그 마스킹 키 | `ID`, `ip`, `mac`, `ap_mac` | `secretKeys` |
| 마스킹 값 | `<masked>` | `masked()` |

값을 실어 보내는 요청(`data != nil`)은 다음을 모두 만족할 때만 보낸다(Swift `inPortal`, `Session.request`).

- 스킴이 `http`
- 호스트가 `first.wifi.olleh.com`과 같음(대소문자 무시)
- 경로가 `/starbucks/`로 시작

GET도 스킴이 `http`가 아니면 보내지 않는다. 어긋나면 `unrecognized portal`이다.

### 판정 규칙 (Swift)

| 판정 | 조건 |
|---|---|
| 인터넷 열림 (`online`) | 탐지 응답 상태가 200이고 본문에 `Success`가 있음 |
| 이미 인증됨 | 분기 페이지에 `<form`이 없고 본문에 `wireless.do`가 있음 |
| 동의 거부 | `result_cd`(`"result_cd"\s*:\s*"(\w+)"`)가 `0000`이 아님. 못 읽으면 코드는 `unreadable` |
| 동의 요청 무응답 | 동의 요청에서 네트워크 오류가 나면 `authorized`로 보고 개통을 기다림 |

### 시간 상수 (Swift, 참고)

포트가 같은 값을 쓸지는 따로 정한다. 응답 변형 시험의 기대값(특히 `network unreachable`)이 이 값에 기대므로 적어 둔다.

| 항목 | 값 | Swift |
|---|---|---|
| HTTP 시간 제한(연결, 송수신) | 8초 | `httpTimeout` |
| 이름 풀이 제한 | 4초 | `lookupTimeout` |
| 개통 대기 | 30초, 0.5초 간격 탐지 | `openWait` |
| 네트워크 오류 재시도 창 | 10초, 1초 간격 | `retryWindow` |

### 요청 바이트 구성 (Swift `Session.request`)

헤더 순서와 쿠키·폼 인코딩이 원본과 같은지를 대조하기 위한 정리다. 순서는 Swift가 만드는 순서 그대로다.

```
<METHOD> <path>[?<query>] HTTP/1.1
Host: <host>
Accept-Encoding: identity
Content-Length: <n>                 POST일 때만
User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15
Accept-Language: ko-KR,ko;q=0.9
Connection: close
Referer: <referer>                  있을 때만
Cookie: k=v; k=v                    포털 호스트이고 쿠키가 있을 때만
Content-Type: application/x-www-form-urlencoded     POST일 때만. 동의 요청은 같은 자리에서 "; charset=UTF-8"이 붙음
Origin: <scheme>://<host>           동의 요청만
X-Requested-With: XMLHttpRequest    동의 요청만
Accept: */*                         동의 요청만
<빈 줄>
<본문>
```

- 줄 끝은 `\r\n`. 포트는 항상 80. 호스트 줄에 포트를 붙이지 않는다.
- 폼 본문은 `키=값`을 `&`로 이으며, 영숫자와 `_ . - ~`만 그대로 두고 공백은 `+`, 나머지는 바이트마다 `%XX`(대문자 16진수)로 쓴다.
- 쿠키는 포털 호스트 응답에서만 모은다. 순서는 받은 순서이고, 같은 이름은 자리를 유지한 채 값만 바뀐다. 모으는 곳은 두 군데다: `Set-Cookie` 헤더의 첫 `이름=값`, 그리고 본문의 `document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)"`.
- `Referer`: 분기 요청은 첫 페이지 주소, 동의 화면 요청(`index_kr.html`)은 분기 페이지 주소, 동의 요청은 동의 화면 주소다. 탐지 요청과 첫 페이지 요청에는 없다.

## KT_starbucks

| 항목 | 값 | 출처 |
|---|---|---|
| SSID | `KT_starbucks` | Swift `ssids` |
| 포털 id (로그 `joined.portal`) | `kt-starbucks` | **제안.** `docs/porting-plan.md`의 `testdata/` 디렉터리 이름을 따름. Swift에는 없음 |
| 호스트 | `first.wifi.olleh.com` | Swift |
| 탐지 URL | `http://captive.apple.com/hotspot-detect.html` | Swift. Windows 쪽 탐지 URL(`msftconnecttest.com`)은 미정 |
| 첫 페이지 | `/webauth/index.html?ip=&mac=&url=&ssid=&ap_mac=&apmodel=` | teardown.md |
| 분기 페이지 | `/webauth/redirection*.php` (쿼리는 첫 페이지와 같음) | Swift `branchLink`, teardown.md |
| 동의 화면 | `POST /starbucks/index_kr.html` | teardown.md |
| 동의 요청 | `POST /starbucks/auth_issue.php` | teardown.md, Swift `consentPage` |
| 동의 요청 필드 순서 | `firstflag branchflag lang devicecode ip secure_id ssid mac apmodel apmac` | teardown.md. 실제 순서는 동의 화면 스크립트의 `data` 블록이 정한다 |
| `firstflag` | `starbucks` 여야 함 | Swift `authenticate` |
| POST 허용 경로 | `/starbucks/` | Swift `portalPath` |
| 마스킹 키 | `ID`, `ip`, `mac`, `ap_mac` | Swift `secretKeys` |

## KT_starbucks_Secure

| 항목 | 값 | 출처 |
|---|---|---|
| SSID | `KT_starbucks_Secure` | Swift `ssids` |
| 포털 id | `kt-starbucks-secure` | **제안.** 위와 같음 |
| 호스트, 탐지 URL, POST 허용 경로, 마스킹 키 | KT_starbucks와 같음 | Swift |
| 첫 페이지 | `/webauth/secure.html?ID=...` | teardown.md |
| 분기 페이지 | `/webauth/redirection_secure.php` | teardown.md. Swift `branchLink`의 `\w*`가 받아들임 |
| `secure_id` | 동의 화면이 `ID` 값으로 채움. 동의 요청의 `ssid`에 소문자 `secure`가 들어 있는데 `secure_id`가 비면 `unrecognized portal` | teardown.md, Swift `authenticate` |
| 이후 흐름 | KT_starbucks와 같음 | teardown.md |

## 로그 `outcome.step` (unrecognized portal)

`docs/porting-plan.md` 4절은 값 목록(`probe`, `entry`, `branch`, `consent_page`, `consent_fields`)만 정하고 각 값의 뜻은 적지 않았다. 아래는 Swift 코드에서 `Failure.unrecognized`가 나는 자리를 값 목록에 대응시킨 **제안**이다. 규칙은 "얻지 못했거나 허용되지 않은 대상의 이름을 쓴다"이다.

| `step` | Swift에서 던지는 자리 | 예 |
|---|---|---|
| `probe` | 탐지 응답이 열림이 아닌데 `Location` 헤더가 없음 | 200이지만 `Success`가 없고 `Location`도 없음 |
| `entry` | `Location`이 가리키는 첫 페이지 주소를 보내면 안 됨(스킴이 `http`가 아님) | `Location: https://...` |
| `branch` | 첫 페이지에서 분기 링크(`branchLink`)를 못 찾음 | 링크가 없거나 호스트가 다름 |
| `consent_page` | 분기 페이지에서 동의 화면으로 갈 길이 없음: 폼이 없고 환영 표지도 없음, 또는 폼이 가리키는 주소가 POST 허용 범위 밖 | 폼 없음, 폼의 action이 다른 호스트나 `/starbucks/` 밖 |
| `consent_fields` | 동의 화면에서 필드를 읽지 못함: `data` 블록 없음, 값이 따옴표 문자열도 `device`도 아님, `firstflag`가 `starbucks`가 아님, Secure인데 `secure_id`가 빔 | 값이 변수 참조 |

이 대응이 바뀌면 `testdata/*/scenarios.json`의 `expect.step`도 같이 바꾼다.
