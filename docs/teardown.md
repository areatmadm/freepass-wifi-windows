# KT_starbucks 포털 해체분석

분석일 2026-12-01, macOS 27.3, 매장 1곳에서 관측.

## 결론

"무료 인터넷 사용하기" 버튼은 `first.wifi.olleh.com/starbucks/auth_issue.php`로 가는 POST 한 번이다.
토큰, 캡차, 서명은 없지만 브라우저가 거쳐 온 흔적은 확인한다. 포털 스크립트가 심는 쿠키 없이 요청만 보내면 거부된다.

macOS에는 특정 와이파이의 포털 처리를 앱이 맡겠다고 등록하는 공식 API가 있다.
등록해 두면 포털 창이 아예 뜨지 않고, 그사이 에이전트가 브라우저와 같은 순서로 요청을 보내면 된다.

미인증 상태에서 경로 추적부터 동의 성공(`0000`)까지 자동으로 처리되는 것은 확인했다.
동의 뒤 인터넷이 열리기까지 몇 초가 걸린다.

## 확인 수준

| 항목 | 수준 | 근거 |
|---|---|---|
| 게이트웨이의 첫 리다이렉트 주소와 쿼리 | 확인 | 새 기기 주소로 접속해 기록 |
| 스타벅스 분기 규칙 (`ssid` 값으로 갈림) | 확인 | `redirection.php` 응답 |
| 동의 요청의 주소와 필드 | 확인 | 포털 페이지 소스 |
| 쿠키와 헤더를 갖춘 동의 요청이 `0000`을 받음 | 확인 | 실제 기기 값으로 재생 |
| 쿠키 없이 보낸 동의 요청은 `3001`을 받음 | 확인 | 같은 값으로 재생 |
| 등록한 SSID에서는 포털 창이 뜨지 않음 | 확인 | 시스템 로그, 창 실행 0회 |
| 처리 실패 시 브라우저로 포털이 열림 | 확인 | 실제 실패 상황에서 동작 |
| Secure SSID로 붙어도 포털이 뜸 | 확인 | KT 공식 안내 페이지 |
| 미인증 상태에서 경로 추적부터 동의 `0000`까지 자동 처리 | 확인 | `KT_starbucks_Secure` 첫 접속의 서비스 로그 |
| 인증된 뒤 인터넷이 열리기까지의 지연 | 일부 확인 | 개방형은 즉시. Secure는 이미 인증된 기기도 접속 후 12초쯤 걸림(2회 관측: 12.5초, 11.8초). 도구는 30초까지 기다림 |
| 인증이 유지되는 기간 | 미확인 | 개방형은 1시간 30분, Secure는 1시간 10분 뒤에도 유지됨. 상한은 모름 |

## 흐름

```
와이파이 접속
  └ macOS가 http://captive.apple.com/hotspot-detect.html 요청
      └ 게이트웨이가 302로 가로챔
          └ /webauth/index.html?ip=&mac=&url=&ssid=&ap_mac=&apmodel=   WISPr 블록 + JS 이동
              └ /webauth/redirection.php?(같은 쿼리)                    쿠키 13개를 JS로 심고 숨은 폼 자동 제출
                  └ POST /starbucks/index_kr.html                       동의 화면 (체크박스 2개 + 버튼)
                      └ POST /starbucks/auth_issue.php                  실제 인증
                          └ http://www.istarbucks.co.kr/util/wireless.do   환영 페이지
```

호스트는 전부 `first.wifi.olleh.com`이고 전 구간이 HTTP다.

Secure SSID는 입구가 다르다. 게이트웨이가 `/webauth/secure.html?ID=...`로 보내고, 그 페이지는 `/webauth/redirection_secure.php`로 넘긴다. 이후는 같다.
`ID`는 기기마다 다른 44자 값이고, 동의 화면이 이것을 `secure_id`로 채워 준다. 개방형용 `redirection.php`로 가면 `secure_id`가 비고 동의 요청이 응답 없이 시간 초과된다.

게이트웨이는 이미 인증된 기기도 재접속 직후 첫 요청은 가로챈다. 이때 `redirection.php`는 동의 화면 대신 환영 페이지로 바로 보낸다.

### redirection.php

쿼리의 `ssid`에 `starbucks`가 들어 있으면 `firstflag=starbucks`를 채우고 `/starbucks/index_*.html`로 숨은 폼을 제출한다.
`ssid`가 없으면 KT 가입자용 일반 로그인 화면(`/ko/index_new.html`)으로 간다.

폼 필드: `ip` `mac` `url` `firstflag` `branchflag` `ssid` `mmcap` `hotspot` `apmodel` `conn_check` `apurl` `rand` `result` `ap_mac`

같은 페이지가 `document.cookie`로 쿠키를 심는다: `mac` `mac_addr` `ip` `ssid` `apmodel` `apurl` `firstflag` 등.
HTTP 응답 헤더로 오는 쿠키는 `PHPSESSID`뿐이라, 스크립트를 실행하지 않는 클라이언트는 이 쿠키들을 직접 읽어 담아야 한다.

언어는 `Accept-Language`로 갈린다. 한국어면 `index_kr.html`, 없으면 `index_en.html`.

### auth_issue.php

```
POST http://first.wifi.olleh.com/starbucks/auth_issue.php
Content-Type: application/x-www-form-urlencoded; charset=UTF-8
X-Requested-With: XMLHttpRequest
Origin: http://first.wifi.olleh.com
Referer: http://first.wifi.olleh.com/starbucks/index_kr.html
Cookie: PHPSESSID=...; mac=...; ip=...; (redirection.php가 심은 것들)

firstflag=starbucks
branchflag=
lang=ko              영문 페이지는 en
devicecode=pc        UA나 화면 폭으로 pc 또는 mobile
ip=<기기 IP>
secure_id=           Secure SSID일 때만 채워짐. 게이트웨이가 준 ID 값
ssid=kt_starbucks
mac=<기기 MAC>
apmodel=<AP 모델>
apmac=<AP MAC>
```

응답은 JSON이고 `result_cd`로 판정한다.

| result_cd | 뜻 |
|---|---|
| `0000` | 성공. 환영 페이지로 이동 |
| `2001` | 와이파이 인증 장애 |
| `3001` | 비정상 요청 |

같은 필드 값으로 두 번 보냈다. 동의 화면만 받아 HTTPS로 바로 보낸 요청은 `3001`, 위 흐름을 순서대로 밟아 쿠키와 헤더를 갖춘 요청은 `0000`이었다.
쿠키, 헤더, 프로토콜 중 무엇이 결정적인지는 가려내지 않았다. 도구는 셋 다 브라우저와 같게 맞춘다.

`ip` `mac` `apmodel` `apmac`는 서버가 동의 화면의 JS 안에 미리 써 넣는다. 클라이언트는 그대로 읽으면 된다.

체크박스 두 개는 브라우저 안에서만 검사한다. 요청에는 동의 여부 필드가 없다.

## 포털 창을 띄우지 않기

`SystemConfiguration`의 `CNSetSupportedSSIDs`에 SSID 목록을 넘기면, 그 와이파이가 포털에 걸렸을 때 시스템이 창을 띄우지 않는다.
macOS에서는 폐기되지 않은 API이고 권한이나 앱 번들 없이 일반 프로세스에서 호출된다. 등록은 프로세스가 살아 있는 동안만 유지된다.

등록된 SSID에 붙었을 때 시스템이 하는 일을 로그로 확인했다.

```
WISPr detected → UIRequired → "The current ssid is found in ssidLookup" → ThirdPartyApp → Authenticated → RankDefault
```

시스템은 앱의 완료 신호를 기다리지 않고 곧바로 인증된 것으로 치고 와이파이를 기본 경로로 올린다.

세 가지를 지켜야 한다.

- **`CNMarkPortalOffline`을 부르지 않는다.** 부르면 시스템이 그 와이파이의 자동 연결을 끈다. 사용자가 설정에서 직접 다시 켜야 풀린다.
- **연결을 와이파이 인터페이스에 묶는다.** 다른 인터페이스가 기본 경로여도 요청은 와이파이로 나가야 하므로 `IP_BOUND_IF`로 묶는다. 이름 조회는 일반 조회를 쓴다. 등록한 SSID에서는 시스템이 와이파이를 곧바로 기본 경로로 올리고, 포털 호스트는 공개 DNS에 있는 이름이다. 창이 뜨는 일반 경로에서는 와이파이가 기본 경로가 아니어서(`RankNever`) 일반 조회가 실패한다.
- **실패하면 직접 포털을 보여 준다.** 창을 막아 둔 채 처리에 실패하면 사용자는 아무 안내도 못 받는다. 인터넷이 닫혀 있으면 기본 브라우저로 포털을 연다.

### 언제 움직일지

시스템은 인터페이스마다 포털 처리 단계를 동적 저장소에 공개한다.

```
State:/Network/Interface/en0/CaptiveNetwork  →  { Stage: ..., WaitingOnUI: ... }
```

등록한 SSID에 붙으면 `Stage`가 `Maintain → UIRequired → ThirdPartyApp`으로 바뀌고, `CNMarkPortalOnline`을 부르면 `Online`이 된다. 개방형과 Secure 양쪽에서 같은 순서를 확인했다.

`ThirdPartyApp`은 "포털에 걸렸고, 등록한 와이파이이고, 시스템이 앱에 맡겼다"는 뜻이다. 도구는 이 키의 변경 알림만 구독하고 이 값일 때만 움직인다.
그래서 다른 와이파이에서는 아무 요청도 보내지 않고, SSID를 따로 읽을 필요도 없다. 루트 권한이나 폴링도 없다.

개방형에서는 같은 키에 WISPr 정보(`Redirect`)도 실리지만 Secure에서는 실리지 않아서 쓰지 않는다.

## 같은 방식이 통하는 범위

조건은 네 가지다.

1. 리다이렉트 경로만 보고 어느 포털인지 가려낼 수 있다.
2. 인증이 HTTP 요청 하나이고, 필요한 값을 전부 페이지가 준다.
3. 사람임을 확인하는 단계(문자 인증, 캡차)나 대가(광고 시청, 결제)가 없다.
4. 동의할 약관이 고정된 문서라 설치할 때 미리 보여 줄 수 있다.

`redirection.php`에 SSID 키워드 130개가량을 넣어 KT 포털의 분기를 찾았다. 아래가 전부라는 보장은 없다.

| 분기 | 걸리는 SSID | 인증 방식 | 판정 |
|---|---|---|---|
| `starbucks` | `starbucks`가 들어간 이름. `KT_starbucks`, `KT_starbucks_Secure` | 체크박스 2개 + 버튼, POST 1회 | 대상 |
| `seoul` | `seoul`이 들어간 이름 | 버튼 1개, 숨은 폼을 `/seoul/login.php`로 POST | 가능. 실제 운영 여부 미확인 |
| `kt_free` | `KT_Free_WiFi` | 약관 동의 뒤 동영상 광고 시청, 1시간마다 반복 | 하지 않음. 광고가 이용 대가 |
| `giga_apt` | `KT_GiGA_WiFi` | 휴대전화 번호 입력, 마케팅 수신 동의 | 불가 |
| `free`, `train` | `public`, `korail`이 들어간 이름 | `cpnia.com`에서 문자 또는 이메일 인증 | 불가 |
| 기본 | 그 밖의 KT SSID | KT 가입자 ID와 비밀번호 | 불가 |

분기 판정은 페이지 소스를 읽은 것이다. 스타벅스 외의 분기는 실제 매장에서 본 적이 없다.

KT가 아닌 통신사나 매장의 포털은 조사하지 않았다. 위 네 조건을 만족하면 같은 구조로 처리할 수 있지만, 포털마다 요청 형식을 따로 알아내야 한다.

도구는 페이지의 스크립트를 해석해 따라가지 않고 정해진 순서로만 요청한다. 첫 페이지에서는 KT 포털의 분기 페이지 주소(`/webauth/redirection*.php`)만 골라 읽고, 응답이 예상한 모양(스타벅스 동의 화면으로 가는 폼, 또는 환영 페이지 이동)이 아니면 멈추고 브라우저로 넘긴다. 값을 실어 보내는 요청은 `first.wifi.olleh.com/starbucks/` 아래로만 간다.

범용으로 따라가면 다른 분기(`seoul`)의 숨은 폼을 대신 제출하거나, 이동 주소를 찾는 정규식이 WISPr 블록의 `SchemaLocation="..."`에 걸린다.

## 탈락한 방안

| 방안 | 이유 |
|---|---|
| `KT_starbucks_Secure`로 접속 | KT 공식 안내가 접속 뒤에도 포털에서 동의하라고 명시. 암호화는 얻지만 포털은 그대로 |
| WISPr 자동 로그인 | 로그인 주소가 KT 가입자 계정용. 스타벅스 무료 접속과 무관 |
| macOS 포털 감지 끄기 | 전역 설정이라 다른 모든 와이파이의 포털도 안 뜸 |
| 창이 뜬 뒤 빨리 인증해 닫히게 하기 | 동작은 하지만 창이 잠깐 보이고 포커스를 뺏음. SSID 등록 방식이 이를 대체 |

Secure SSID의 계정은 KT 안내 페이지에 공개돼 있다. ID `starbucks`, 비밀번호 `starbucks`.

## 지켜야 할 선

이 도구는 사용자를 대신해 두 가지에 동의한다.

- KT 무선인터넷 서비스 이용약관
- 개인정보 수집·이용: 단말 MAC 주소, 기기 종류(PC/모바일), 쿠키. 목적은 WiFi 인증과 서비스 제공. 보유 3개월

그래서 README에 이 두 문서를 밝히고, 사용자가 `freepass-wifi on`을 직접 실행했을 때만 동작한다. 조용히 대신 동의하는 도구가 되면 안 된다.

범위도 버튼과 같은 요청을 보내는 것까지다. MAC 위조, 다른 기기의 인증 재사용, DNS 터널 같은 우회는 다루지 않는다.

## 남은 확인

동의 뒤 창 없이 열리는 것까지의 전체 과정. 서비스가 켜진 채로 새 매장이나 새 날에 접속하면 로그에 결과와 열리기까지 걸린 시간이 남는다.

```
tail "$(brew --prefix)/var/log/freepass-wifi.log"
```

실패하면 거쳐 간 주소가 민감값을 가린 채 함께 기록된다.

인증 유지 기간은 며칠에 걸쳐 접속 시각과 포털 발생 여부를 적어야 알 수 있다.
