# testdata/kt-starbucks

KT_starbucks 포털의 **손으로 만든(synthetic) 응답 묶음**이다. 매장에서 받은 응답이 아니다. `docs/teardown.md`와 macOS 판 저장소 [freepass-wifi-macos](https://github.com/freepass-wifi/freepass-wifi-macos)의 `Sources/freepass-wifi.swift` 정규식(`branchLink`, `hiddenForm`, `consentFields`, `document.cookie` 수집, `result_cd`)이 읽는 모양에 맞춰 썼다. 실제 응답에서 확인된 것은 그 정규식이 통과하는 모양뿐이고, 이 파일의 나머지 부분(주변 HTML, 값, 필드 값)은 임의다. 매장에서 원문을 받으면(`docs/porting-plan.md` 6절) 같은 이름에서 `.synthetic`만 뺀 파일로 바꾼다.

모든 파일 이름에 `synthetic`이 들어 있다. `markers.json`과 `scenarios.json`은 묶음의 메타 파일이다.

## 표식 값

로그 누출 검사용 가짜 값이다. 응답 어디에서도 실제 기기 값이 아니며, 서로 겹치지 않고 눈에 띄도록 골랐다. **이 값이 포트의 로그에 한 번이라도 나오면 마스킹 실패다.** `tools/bench/validate_log.py`가 `markers.json`을 읽어 찾는다.

| 이름 | 값 | 쓰이는 곳 |
|---|---|---|
| `device_mac` | `02:70:6c:65:61:6b` | 탐지 302의 `Location` 쿼리 `mac`, 첫 페이지 링크 쿼리, 분기 페이지 쿠키와 폼 `mac`, 동의 화면 `mac` |
| `ap_mac` | `02:41:50:4d:41:43` | 쿼리 `ap_mac`, 폼 `ap_mac`, 동의 화면 `apmac` |
| `device_ip` | `192.0.2.123` (문서용 주소 TEST-NET-1) | 쿼리 `ip`, 쿠키 `ip`, 폼 `ip`, 동의 화면 `ip` |
| `phpsessid` | `synthsess0123456789abcdef` | 분기 페이지의 `Set-Cookie: PHPSESSID` |

로그 검사는 값을 그대로, 퍼센트 인코딩을 푼 형태로, 대소문자를 무시하고, MAC은 `:`와 `-`를 뺀 형태로도 찾는다. 요청 URL에 값이 든 채로 남아 있어도(`mac=02%3A70...`) 걸린다.

그 밖의 가짜 값(표식 아님): `SYNTH-AP-1`(apmodel), `synth-rand-0001`(rand), `synthetic-apurl`(apurl).

## 파일

| 파일 | 역할 | 근거 |
|---|---|---|
| `probe-success.synthetic.html` | 탐지 성공 응답 (본문에 `Success`) | Swift `online()` |
| `probe-no-location.synthetic.html` | `Success`도 `Location`도 없는 200 | Swift `process()` |
| `entry-index.synthetic.html` | `/webauth/index.html`: WISPr 주석 블록과 분기 링크로 가는 스크립트 | teardown.md 흐름, `branchLink` |
| `branch-redirection.synthetic.html` | `/webauth/redirection.php`: `document.cookie` 7개, 숨은 폼 14필드, `PHPSESSID` 쿠키는 헤더로 | teardown.md, `hiddenForm`, 쿠키 수집 정규식 |
| `branch-welcome.synthetic.html` | 이미 인증된 기기의 분기 페이지. 폼 없이 `wireless.do`로 이동 | teardown.md, `welcomeMark` |
| `consent-index_kr.synthetic.html` | `POST /starbucks/index_kr.html`의 응답. `data: {...}, url:` 블록에 동의 필드 10개 | teardown.md, `consentFields` |
| `auth-ok/2001/3001.synthetic.json` | `auth_issue.php` 응답 | teardown.md `result_cd` 표 |
| `entry-no-branch-link.synthetic.html` | 분기 링크가 포털 호스트가 아닌 `offportal.test`를 가리킴 | `branchLink` |
| `branch-no-form.synthetic.html` | 폼도 환영 표지도 없음 | `hiddenForm`, `welcomeMark` |
| `branch-offportal-form.synthetic.html` | 폼 `action`이 `http://offportal.test/starbucks/...` | `inPortal` |
| `branch-offpath-form.synthetic.html` | 폼 `action`이 `/other/index_kr.html` (`/starbucks/` 밖) | `inPortal` |
| `consent-bad-shape.synthetic.html` | `'ip': deviceIp,` 처럼 따옴표 없는 값 | `consentFields` |
| `consent-wrong-firstflag.synthetic.html` | `firstflag`가 `other` | `authenticate` |
| `scenarios.json` | 요청별 응답과 시나리오(6절 응답 변형 표), 기대값 | |
| `markers.json` | 표식 값 목록 (기계가 읽는 형태) | |

## 6절 응답 변형 표와의 대응

시나리오 이름은 `tools/mock-portal/server.py --list`로도 볼 수 있다. 기대값은 `scenarios.json`의 `expect`다.

| 6절의 경우 | 시나리오 | 기대 `result` (`step`) |
|---|---|---|
| 정상 | `normal` | `authorized` |
| 이미 인증됨 | `already-authorized` | `already authorized` |
| 탐지가 바로 성공 | `already-online` | `already online` |
| `result_cd` 2001, 3001 | `consent-rejected-2001`, `consent-rejected-3001` | `consent rejected` |
| 분기 링크 없음 | `unrecognized-branch` | `unrecognized portal` (`branch`) |
| 폼 없음 | `unrecognized-consent-page-no-form` | `unrecognized portal` (`consent_page`) |
| 동의 필드 모양 다름 | `unrecognized-consent-fields`, `unrecognized-consent-firstflag` | `unrecognized portal` (`consent_fields`) |
| 동의 요청에 응답 없음 | `consent-no-response` | `authorized` |
| 연결 거부, 응답 중 끊김, 시간 초과 | `net-refused`, `net-reset`, `net-truncated`, `net-hang` | `network unreachable` |
| 포털 밖 호스트로 가는 폼 | `unrecognized-offportal-form`, `unrecognized-offpath-form` | `unrecognized portal` (`consent_page`), 해당 호스트와 경로에 POST가 없어야 함 |
| (표에 없음) 탐지 응답에 `Location` 없음 | `unrecognized-probe` | `unrecognized portal` (`probe`) |
| (표에 없음) `https` 로 가는 `Location` | `unrecognized-entry` | `unrecognized portal` (`entry`) |
| (표에 없음) 인증 뒤 개통 안 됨 | `authorized-still-offline` (느림) | `authorized but still offline` |

`network changed`는 접속 중에 네트워크가 바뀌어야 하므로 이 묶음으로 재생할 수 없다.

`step` 값의 뜻은 `docs/porting-plan.md`에 정의가 없어서 `spec/portals.md`에 제안으로 적었다.

## 추측으로 채운 부분

- 탐지 302의 `Location` 쿼리가 MAC을 콜론 그대로 싣는지, `%3A`로 싣는지. 여기서는 콜론 그대로다.
- `entry-index`의 WISPr 블록 내용과 `redirection.php` 쿼리의 키 구성(`ip mac url ssid ap_mac apmodel`은 teardown.md의 목록).
- 분기 페이지의 `document.cookie` 문자열이 `"이름=값"` 한 덩어리인지. 정규식이 그 모양만 받으므로 그렇게 썼다.
- 숨은 폼의 값(`mmcap`, `hotspot`, `conn_check`, `apurl`, `rand`, `result`)은 임의다. 필드 이름만 teardown.md에 있다.
- 동의 화면의 `data` 블록 필드 순서는 teardown.md의 요청 본문 순서를 따랐다.
- 모의 서버는 `auth_issue.php`에서 쿠키 `PHPSESSID`, `mac`, `ip`, `firstflag`가 없으면 `3001`을 돌려준다. 실제 포털이 어떤 쿠키를 보는지는 모른다(teardown.md는 "쿠키 없이 요청만 보내면 거부된다"까지만 적음). 이 검사는 쿠키를 빼먹은 포트를 잡으려는 모의 서버 쪽 장치다.
- 동의 요청의 `Referer`, `Origin` 등은 모의 서버가 검사하지 않는다.
