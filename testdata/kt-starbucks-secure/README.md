# testdata/kt-starbucks-secure

KT_starbucks_Secure 포털의 **손으로 만든(synthetic) 응답 묶음**이다. 매장 응답이 아니다. 성격과 규칙은 `../kt-starbucks/README.md`와 같다. 이 문서는 다른 점만 적는다.

## 표식 값

`../kt-starbucks/README.md`의 네 값(`device_mac`, `ap_mac`, `device_ip`, `phpsessid`)에 하나가 더해진다.

| 이름 | 값 | 쓰이는 곳 |
|---|---|---|
| `secure_id` | `SYNTHID-9f3a7c21b84e5d60` | 탐지 302 `Location`의 `ID`, 분기 링크 쿼리 `ID`, 숨은 폼 `ID`, 동의 화면 `secure_id` |

`ID`는 `spec/portals.md`의 마스킹 키다. 로그의 URL에는 `ID=<masked>`만 남아야 한다.

## 파일

| 파일 | 역할 | 근거 |
|---|---|---|
| `entry-secure.synthetic.html` | `/webauth/secure.html`: `redirection_secure.php`로 가는 스크립트 | teardown.md Secure 절 |
| `branch-secure.synthetic.html` | `/webauth/redirection_secure.php`: 쿠키, 숨은 폼(`ID` 포함) | teardown.md, `hiddenForm` |
| `branch-welcome.synthetic.html` | 이미 인증된 기기 | `welcomeMark` |
| `consent-index_kr-secure.synthetic.html` | 동의 화면. `ssid`가 `kt_starbucks_secure`, `secure_id`가 채워짐 | teardown.md, `authenticate` |
| `consent-empty-secure-id.synthetic.html` | 같은 화면인데 `secure_id`가 빔 | `authenticate` |
| `probe-success`, `auth-ok`, `auth-2001` | `../kt-starbucks/`와 같은 내용의 사본 | |
| `scenarios.json`, `markers.json` | 시나리오와 표식 값 | |

## 시나리오

| 시나리오 | 기대 `result` (`step`) | 6절의 경우 |
|---|---|---|
| `normal` | `authorized` | Secure 정상 |
| `already-authorized` | `already authorized` | |
| `consent-rejected-2001` | `consent rejected` | |
| `empty-secure-id` | `unrecognized portal` (`consent_fields`) | Secure인데 `secure_id`가 빔 |

탐지 실패, 연결 오류 같은 변형은 입구와 무관하므로 `../kt-starbucks/`의 시나리오로 시험한다.

## 추측으로 채운 부분

teardown.md가 Secure에 대해 말하는 것은 입구(`secure.html?ID=...` → `redirection_secure.php`)와 "동의 화면이 `ID`를 `secure_id`로 채운다"까지다. 아래는 그 사이를 메우려고 임의로 정했다.

- 첫 페이지와 분기 페이지 쿼리가 `ID`와 `ssid`만 갖는다는 것. 실제로는 다른 키가 더 있을 수 있다.
- 분기 페이지의 숨은 폼이 `ID`라는 이름의 필드로 값을 넘긴다는 것. 포털이 `ID`를 동의 화면에 넘기는 방법(필드, 쿠키, 서버 세션)은 모른다.
- 동의 요청의 `ssid` 값이 `kt_starbucks_secure`라는 것. Swift가 `secure`(소문자) 포함 여부만 보므로 그 조건을 만족하게 썼다.
- 모의 서버의 쿠키 검사에서 거부 시 돌려주는 코드(`2001`). 비-Secure 쪽은 `3001`이다.
