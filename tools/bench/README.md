# tools/bench

포트가 쓰는 JSON Lines 로그(`spec/log-schema.json`)를 읽는 도구 모음이다. Python 3 표준 라이브러리만 쓴다.

| 파일 | 역할 |
|---|---|
| `report.py` | 로그에서 `docs/porting-plan.md` 4절의 지표 표를 마크다운으로 만든다 |
| `validate_log.py` | 로그를 스키마로 검증하고, 표식 값이 로그에 없는지 찾는다 |
| `compare.py` | 네 빌드(C#은 로그 방식 둘 포함 6개 exe: C# netfx·AOT, Rust, C++)를 번갈아 재는 비교 측정. `status`, 루프백 시나리오, 콜드 근사, Rust·C++ idle. C++는 `--snapshot cpp`로 exe를 `out/bench/bin/cpp/`에 복사한 뒤 쓴다. Python 포트는 `py-onefile`, `py-onedir` 두 빌드이고 `--snapshot py-onefile`, `--snapshot py-onedir`로 복사한다(onedir는 exe 옆의 `_internal/`, `_internal-test/` 폴더까지 복사하고, 콜드 근사도 폴더째 새 경로에 복사해 잰다). onefile은 부트로더와 Python 두 프로세스라 `peak_ws_kb`와 `cpu_*`(외부에서 잰 값)는 부트로더의 것이고, Python 프로세스 자신의 값은 `resources` 사건에 있다. 원시 결과는 `out/bench/<시각>/`(`raw.json`, `raw.csv`, `summary.md`). 쓰는 법은 파일 머리 설명 |
| `make_sample_logs.py` | 시험용 가짜 로그를 만든다. 결과는 `samples/`에 들어 있다 |
| `samples/` | 가짜 로그: `synthetic-rust.jsonl`, `synthetic-csharp.jsonl`(정상), `synthetic-invalid.jsonl`(스키마 위반), `synthetic-leak.jsonl`(표식 값 포함), `synthetic-expected.json` |

가짜 로그의 숫자는 지어낸 값이다. 어떤 포트의 성능도 말해 주지 않는다.

## 지표 표 만들기

```
python report.py %LOCALAPPDATA%\freepass-wifi\freepass-wifi.log
python report.py rust.jsonl csharp.jsonl --out report.md
python report.py "logs\*.jsonl"
```

글롭은 스크립트가 직접 풀므로 PowerShell에서도 된다. 줄이 JSON 객체가 아니면 세어서 건너뛴다(왜 그런지는 `validate_log.py`로 본다). 행은 `impl`과 포털로 나뉜다. 포털은 같은 접속의 `joined` 사건에서 가져온다.

| 표 | 내용 |
|---|---|
| Success and fallback | 접속 수, 성공률(`ok`가 참인 `outcome`), 브라우저 대체 비율(`fallback`/`joined`), `attempts > 1` 비율 |
| Result and step distribution | `result`(와 `step`)별 건수 |
| Attempts | `attempts` 분포 |
| Timing per join | `auth_ms`, `open_ms`, `total_ms`의 n, 중앙값, 최댓값. 프로그램이 쓴 시간, 감지 지연, OS 인식 지연 |
| Per-request timing | 요청 종류(메서드와 경로)별 `dns_ms`, `connect_ms`, `ttfb_ms`, `total_ms` 중앙값/최댓값. 실패한 요청 수 |
| Resident cost | `resources`의 `rss_kb`, `cpu_ms`, `handles`. 시작 60초 뒤 표본(`join` 없음)과 `outcome` 뒤 표본(`join` 있음)을 나눔 |

계산 방식과 가정:

- **프로그램이 쓴 시간** = `auth_ms` − (그 접속에서 `/starbucks/auth_issue.php` 요청까지 `request`의 `total_ms` 합). `attempts`가 1이 아니거나 `auth_issue.php` 요청이 없는 접속은 뺀다(이유: 재시도가 낀 `auth_ms`는 요청 번호로 구간을 자를 수 없다). 요청 번호 `seq`는 접속 안에서 재시도를 가로질러 이어진다고 본다.
- **감지 지연** = `joined`의 `mono_ms` − `notify_mono_ms`. 후자는 이 작업에서 `spec/log-schema.json`에 더한 **선택 필드**다. 계획의 `joined` 필드 목록에는 알림 수신 시각이 없어서 계산할 수 없기 때문이다. 없으면 행의 n이 0이다.
- **OS 인식 지연** = 성공한 `outcome` 뒤 처음 나오는 `ncsi` 중 `state`가 `internet`인 것의 `mono_ms` − `outcome`의 `mono_ms`. 같은 `run` 안에서 다음 `joined` 전까지만 본다. `state`의 값 집합은 계획에서 아직 정해지지 않았다. 다르면 `--ncsi-online-state`로 지정한다.
- 포털 창 발생 여부는 로그로 알 수 없어 표에 없다(수기 입력).

## 로그 검증

```
python validate_log.py rust.jsonl
python validate_log.py "logs\*.jsonl" --markers ..\..\testdata\kt-starbucks\markers.json
```

줄마다 확인하는 것:

1. JSON 객체인가, UTF-8인가, 줄 끝이 `\n`인가(BOM과 `\r\n`은 위반).
2. `spec/log-schema.json`에 맞는가. 사건별 필수 필드, 허용하지 않는 필드, `result`의 허용 값, `unrecognized portal`일 때만 `step`, `ok`와 `result`의 일치, `consent rejected`의 `code`, URL이 `http`이고 `ID`/`ip`/`mac`/`ap_mac` 값이 `<masked>`인지.
3. 표식 값(`testdata/*/markers.json`)이 없는가. 기본은 `testdata/*/markers.json` 전부를 읽는다. 값 그대로, 퍼센트 인코딩을 푼 형태, 대소문자 무시, MAC은 구분자를 뺀 형태로 찾는다. 위반 줄은 줄 번호와 표식 이름만 출력하고 줄 내용은 출력하지 않는다.

여러 줄에 걸친 확인(`--no-consistency`로 끔): 같은 `run`에서 `mono_ms`가 줄어들지 않는가, 접속의 사건이 그 `joined` 뒤에 오는가, 접속마다 `outcome`이 하나인가.

종료 코드: 0 문제 없음, 1 위반 있음, 2 사용법 또는 파일 오류.

스키마 검증기는 이 도구에 내장된 부분 구현이다(스키마가 쓰는 키워드만). 모르는 키워드를 만나면 조용히 넘기지 않고 오류를 낸다. 외부 검증기(예: Python `jsonschema`)와의 대조는 하지 않았다.

찾지 못하는 것: 표식 값을 인코딩(base64, 해시 등)한 형태, 마스킹 키 목록에 없는 쿼리 이름에 실린 임의의 값(스키마가 알 수 없는 키). 새 포털의 URL은 쿼리 값을 전부 가려야 한다는 규칙은 기계로 검사하지 않는다.

## 시험용 가짜 로그

```
python make_sample_logs.py            samples/를 다시 만든다 (결정적)
```

`synthetic-invalid.jsonl`은 줄마다 위반 한 가지(`unrecognized portal`인데 `step` 없음, `ok`와 `result` 불일치, 마스킹 안 된 URL, 모르는 필드, 시각 형식 등), `synthetic-leak.jsonl`은 스키마는 통과하지만 표식 값이 든 줄을 담고 있다(그중 한 줄은 `192.0.2.1234`로, 걸리면 안 된다). `synthetic-expected.json`은 정상 로그를 만들 때 넣은 프로그램 시간과 감지 지연의 중앙값으로, `report.py`의 결과와 맞춰 볼 수 있다.
