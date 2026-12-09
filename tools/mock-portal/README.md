# tools/mock-portal

`testdata/`의 응답 묶음을 재생하는 루프백 로컬 HTTP 서버다. Python 3 표준 라이브러리만 쓰며 Windows에서 돈다. 받은 요청을 바이트 그대로 파일에 저장한다. 포트(Rust, C# 등)의 흐름 시험에 쓰고, 포트 코드는 들어 있지 않다.

## 실행

```
python server.py --list
python server.py --portal kt-starbucks --scenario normal --port 8080
python server.py --portal kt-starbucks-secure --scenario empty-secure-id --port 8080 --out C:\tmp\mock-out
```

| 옵션 | 뜻 |
|---|---|
| `--portal`, `--scenario` | 묶음 이름과 시나리오 이름. 프로세스 하나가 시나리오 하나를 맡는다 |
| `--port` | 기본 8080. 원본 포털의 포트는 80이다 |
| `--bind` | 루프백 주소만 받는다. 그 밖의 주소는 거부하고 끝낸다 |
| `--out` | 요청 저장 위치. 기본 `./mock-out` |
| `--hang-seconds` | `net-hang`이 연결을 붙잡는 시간. 기본 30. 포트의 HTTP 제한 시간(Swift는 8초)보다 길게 |
| `--testdata` | 응답 묶음 위치. 기본은 저장소의 `testdata/` |

시나리오가 바뀌면 서버를 다시 띄운다. 서버 상태(인증됨 여부)는 프로세스 안에만 있으므로 다시 띄우면 처음 상태다. `net-refused`는 "아무것도 듣지 않는" 경우이므로 서버가 시작을 거부한다. 그 시나리오에서는 서버를 띄우지 않고 포트를 돌린다.

## 저장되는 것

`--out`/`<portal>/<scenario>/` 아래에 시작할 때 지난 기록(`*.req`, `index.jsonl`)을 지우고 새로 쓴다.

| 파일 | 내용 |
|---|---|
| `NNN-<METHOD>-<host>-<path>.req` | 받은 요청 한 개. 요청줄부터 본문 끝까지 **받은 바이트 그대로**. 1부터 세는 번호 순서다 |
| `index.jsonl` | 요청마다 한 줄: `seq`, `ts`, `method`, `host`, `path`, `bytes`, `file`, 맞은 경로 번호, 보낸 응답 이름, 서버 상태 전후, 쿠키 검사 결과 |
| `meta.json` | 포털, 시나리오, 시작 시각, 기대값(`expect`) |

`.req`와 `index.jsonl`에는 표식 값(가짜 MAC, IP, ID)이 들어 있다. 요청 자체가 그 값을 싣기 때문이다. 포트의 **로그**에 이 값이 없는지는 `tools/bench/validate_log.py`가 본다.

시험 한 번의 판정은 `index.jsonl`의 `method host path` 순서를 시나리오의 `expect.requests`와 비교하고, `expect.forbidden_hosts`에 있는 호스트가 `host` 열에 없는지 보는 것이다. 포털 밖 호스트로 가는 폼의 경우 그 호스트로 POST가 하나도 오지 않아야 한다.

### 요청 바이트 정답 파일

`docs/porting-plan.md` 6절의 "요청 바이트 대조"에 쓸 정답 파일(`testdata/*/expected-requests/`)은 **아직 없다.** macOS 구현이 이 서버에 보낸 요청으로 만들기로 되어 있고, 이 작업은 macOS에서 해야 한다. 방법: macOS에서 이 서버를 돌리고(Swift 쪽은 포트 80 고정이므로 포트 80과 `/etc/hosts` 매핑이 필요하다), `.req` 파일을 정답으로 복사한다. 쿠키 값이나 `Content-Length` 같은 동적 부분은 표식 값이 고정이라 시나리오마다 같게 나온다.

## 포털 호스트를 루프백으로 돌리기 (테스트 전용)

서버는 `Host` 헤더로 가상 호스트를 가른다. 처리하는 호스트는 `captive.apple.com`(탐지), `first.wifi.olleh.com`(포털), `offportal.test`(포털 밖 호스트. 접속되면 안 된다). 포트가 이 이름을 루프백으로 풀게 하는 방법은 둘이다.

**방법 A. hosts 파일 (포트 코드 수정 없음).** 관리자 권한이 필요하다. 시험이 끝나면 지운다.

```
127.0.0.1 captive.apple.com first.wifi.olleh.com offportal.test
```

파일은 `C:\Windows\System32\drivers\etc\hosts`다. 포트가 포트 번호 80으로 접속하므로 서버를 `--port 80`으로 띄운다. 이 기기(관리자 아닌 계정)에서 `127.0.0.1:80` 바인딩은 되는 것을 확인했다. 80을 이미 쓰는 프로그램(IIS, 일부 개발 서버)이 있으면 안 된다. 이 방법은 `captive.apple.com`을 가로채므로 같은 기기의 다른 프로그램에도 영향이 있다. 시험할 때만 쓴다.

**방법 B. 포트의 시험 전용 설정 (제안).** 포트가 이름 풀이와 포트 번호를 바꾸는 시험 전용 입구를 갖는다. 규약은 포트마다 달라도 되지만 맞추면 도구를 같이 쓸 수 있으므로 다음을 제안한다.

- 환경변수 `FREEPASS_TEST_MAP=captive.apple.com=127.0.0.1:8080,first.wifi.olleh.com=127.0.0.1:8080,offportal.test=127.0.0.1:8080`
- 읽는 코드는 시험 빌드에만 넣는다(Rust는 cargo feature, C#은 조건부 컴파일 기호). **배포 빌드에는 이 코드도, 환경변수 이름 문자열도 없어야 한다.** "범용 URL 기능을 넣지 않는다"는 규칙 때문이다. 배포 빌드 실행 파일에서 `FREEPASS_TEST_MAP` 문자열을 검색해 없는지 확인하는 것을 빌드 점검에 넣는다.
- 요청의 `Host` 줄은 원래 호스트 이름 그대로(포트 번호 없이) 보내야 한다. 정답 파일 대조가 그 바이트를 보기 때문이다. 접속 대상만 바뀐다.
- 루프백 접속은 와이파이 인터페이스에 묶을 수 없다. 시험 빌드는 바인딩 호출을 건너뛰거나 루프백 인터페이스 번호를 써야 한다. 어느 쪽이 되는지는 아직 확인하지 않았다(`docs/porting-plan.md` 2절 인터페이스 바인딩, A 묶음). 바인딩 자체의 시험(요청이 와이파이로 나가는지)은 이 서버로 할 수 없고 패킷 캡처로 한다.

## 서버가 하는 일, 하지 않는 일

- 하는 일: 경로와 메서드로 응답 고르기, `Set-Cookie` 보내기, 인증 요청 뒤 "인증됨" 상태로 바꾸기(그 뒤 탐지는 `Success`), `auth_issue.php`에서 쿠키 확인, 연결 끊기(RST), 무응답, 응답 중 끊기, 응답 안 하고 붙잡기.
- 하지 않는 일: 요청 본문 검증(폼 필드 값 비교), `Referer`와 헤더 순서 검사, keep-alive(응답마다 `Connection: close`), chunked 요청. 헤더와 본문 대조는 저장된 `.req`를 정답 파일과 비교해서 한다.
- 모든 시나리오 정의는 `testdata/*/scenarios.json`에 있다. 시나리오를 늘릴 때는 거기만 고친다.

## 묶음 점검 (selftest.py)

```
python selftest.py                 전부. 느린 시나리오(net-hang, authorized-still-offline)가 있어 20초쯤 걸린다
python selftest.py --skip-slow
python selftest.py kt-starbucks-secure
```

시나리오마다 서버를 띄우고, macOS 판 저장소 [freepass-wifi-macos](https://github.com/freepass-wifi/freepass-wifi-macos)의 `Sources/freepass-wifi.swift` 판정(같은 정규식, 같은 검사, 같은 요청 구성)을 따라 하는 작은 기준 모형으로 흐름을 끝까지 돌려 `expect`와 비교한다. 비교하는 것: `result`, `step`, `code`, `ok`, 브라우저 대체 여부, 요청 순서, 금지 호스트 접속 여부, 저장된 요청 바이트와 모형이 보낸 바이트의 일치. 표식 값이 응답에 실제로 들어 있는지도 본다.

이것은 **응답 묶음과 모의 서버의 점검 도구이지 포트가 아니다.** 인터페이스 바인딩, 재시도, 로그, 시간 제한이 없고 접속 대상이 고정이다. 모형이 Swift와 다르게 동작할 수 있는 부분(예: 정규식 엔진 차이)은 macOS에서 Swift로 같은 묶음을 돌려 대조하기 전까지 확인되지 않았다.
