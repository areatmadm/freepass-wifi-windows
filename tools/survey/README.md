# tools/survey

아직 분석하지 않은 인증 포털(`Public WiFi Free`, KTX 열차 와이파이)을 현장에서 조사할 때 쓰는 수집기다. `docs/porting-plan.md`의 "새 포털 조사 절차"를 돕는다. Windows에서 먼저 쓰며, Python 3 표준 라이브러리만 쓴다. 현장 노트북에 Python이 있으면 `collect.py`를 그대로 쓰고, 없으면 아래 exe를 쓴다.

## exe로 묶기

```
powershell -File tools\surveyuild.ps1
```

빌드하는 PC에만 `python -m pip install pyinstaller`가 필요하다. 결과는 `out\survey-exereepass-wifi-survey.exe`(약 9 MB)와 `.sha256`이다. 현장 PC에는 이 exe 하나만 옮기면 되고, 아래 `python tools\survey\collect.py`를 `freepass-wifi-survey.exe`로 바꿔 읽는다. exe는 결과를 **exe가 있는 폴더의 `survey-out\`**에 쓴다(`--out`으로 바꿀 수 있다). 서명하지 않은 실행 파일이라 SmartScreen이나 백신이 경고할 수 있다. 옮긴 뒤 `Get-FileHash`로 `.sha256` 값과 같은지 확인한다.

## 하는 일과 하지 않는 일

- **하는 일:** 연결된 SSID를 읽고, 탐지 요청(`captive.apple.com`, `msftconnecttest.com`, `gstatic.com`)을 와이파이 인터페이스에 묶어(`IP_UNICAST_IF`) 보낸다. 가로채였으면 브라우저가 스스로 따라가는 것(HTTP 리디렉션, meta refresh, 스크립트의 `location` 이동, 프레임, 같은 호스트의 스크립트)과 약관·개인정보로 보이는 링크만 **GET으로** 따라가 저장한다.
- **하지 않는 일:** 폼을 제출하지 않고 POST를 보내지 않는다. 동의 버튼은 사용자가 약관을 읽고 브라우저에서 직접 누른다. 폼, 스크립트 속 주소, `document.cookie` 이름은 목록으로만 남긴다. 와이파이에 연결하거나 끊거나 설정을 바꾸지 않는다.
- 와이파이 어댑터가 없거나 인터페이스 묶기에 실패하면 아무 요청도 보내지 않고 끝낸다.

## 현장에서

1. 조사할 와이파이에 연결한다. 브라우저에 인증 창이 떠도 아직 누르지 않는다.
2. 수집:

   ```
   python tools\survey\collect.py collect
   ```

   Windows 위치 접근이 꺼져 있으면 SSID를 못 읽는다. 화면에 보이는 이름을 그대로 넘긴다: `--ssid "Public WiFi Free"`. 와이파이 어댑터가 여럿이면 `--ifindex N`.
3. 브라우저에서 개발자 도구(F12) → Network → Preserve log를 켜고 아무 `http://` 페이지를 연다. 접속 화면의 약관과 개인정보 문구, 링크를 옮겨 적는다.
4. 약관에 동의할 때만 버튼을 직접 누른다. 인터넷이 열리면 Network 탭에서 HAR로 저장해 수집 결과의 `raw\` 안에 둔다.
5. HAR 요약:

   ```
   python tools\survey\collect.py har out\survey\<시각>-<SSID>\raw\portal.har
   ```

6. 1시간 제한이 끝났을 때, 인증된 상태로 다시 연결했을 때도 2번을 다시 돌린다.

## 결과

`out\survey\<UTC 시각>-<SSID>\` (`--out`으로 바꿀 수 있다)

| 파일 | 내용 | 공유 |
|---|---|---|
| `raw\NNN-<host>.http` | 보낸 요청과 받은 응답 원문 | **안 됨.** MAC, IP, 세션 값이 들어 있다 |
| `raw\*.har` | 브라우저에서 저장한 HAR | **안 됨.** 저장소에 올리지 않는다 |
| `summary.md`, `summary.json` | 요청 순서, 상태, 응답 헤더 이름 순서, 쿠키 이름, 폼(필드 이름, 값은 가림), 약관 링크, 스크립트 속 주소 | 검토한 뒤 공유 |
| `raw\portal.summary.md`, `.json` | HAR 요약: 요청 헤더 이름 순서, 쿠키 이름, POST 필드 이름(값은 가림) | 검토한 뒤 공유 |

요약에서 가리는 것: 모든 쿼리 값(가릴 키가 정해지지 않은 포털이므로), 폼 값, 쿠키 값, 본문, MAC·IPv4 모양의 문자열, 이 PC의 MAC과 IP(어떤 표기든). SSID는 남기고 BSSID는 읽지도 적지도 않는다. 주변 SSID는 `KTX`, `Korail`, `코레일`, `SRT`, `Public WiFi`가 들어간 이름만 적는다. 가리는 규칙은 모양으로 고르는 것이라 빠지는 값이 있을 수 있으니, 공유 전에 요약을 한 번 읽는다.

## 한계

- 이름 풀이(DNS)는 시스템 설정을 따르며 와이파이에 묶이지 않는다. 유선이 함께 연결돼 있으면 결과가 다를 수 있다. `summary`의 `other_adapters_up`에 기록된다.
- 브라우저의 User-Agent(Windows Edge)를 흉내 낸 요청이다. 실제 브라우저와 다르게 응답하는 포털이 있을 수 있으므로 HAR이 기준이다.
- HTTPS 인증서를 믿을 수 없으면 그 단계는 오류로 적고 따라가지 않는다.
- 스크립트를 실행하지 않는다. 스크립트로 만들어지는 이동이나 요청은 HAR에서 본다.

## 자체 점검

```
python tools\survey\selftest.py
```

모의 포털(`tools/mock-portal`)의 `kt-starbucks` 묶음으로, 수집기가 GET만 보내고 동의 폼에서 멈추는지, 요약에 표식 값(가짜 MAC, IP, 세션)이 없고 `raw\`에는 있는지, HAR 요약이 값을 가리는지 본다. 네트워크와 와이파이를 쓰지 않는다.
