# windows/csharp

freepass-wifi의 C# 포트(작업 묶음 D). 다른 포트와 코드를 공유하지 않는다. 사용하는 것은 `spec/`, `testdata/`, `tools/`뿐이다.

같은 소스(`src/*.cs`)로 빌드가 둘 있다. 로그의 `impl`은 둘 다 `csharp`이고 `ver`로 구분한다.

| 빌드 | 만드는 법 | 배포 exe | 로그 `ver` | 시나리오 로그 폴더 |
|---|---|---|---|---|
| netfx (.NET Framework 4.8, csc 7.3) | `build.ps1` | `bin\freepass-wifi.exe` | `0.1.0` | `out\scenarios\` |
| net11-aot (.NET 11 Native AOT, win-x64) | `build-aot.ps1` | `bin\net11-aot\freepass-wifi.exe` | `0.1.0+net11-aot` | `out\scenarios-net11-aot\` |

## 형태 1: .NET Framework 4.x 콘솔 exe (netfx)

이 PC의 .NET SDK는 2.1.202와 2.1.525뿐이다(.NET Core 2.1, 런타임 2.1.29와 2.0.9). 이 SDK로는 다음이 안 된다.

- **Native AOT**: .NET 7부터 있는 기능이고 MSVC 링커도 필요하다. 이 PC에는 둘 다 없다.
- **단일 파일 게시**: .NET Core 3.0부터 있다. 2.1에서는 런타임 설치가 필요한 `netcoreapp2.1`(수명 끝난 런타임)만 만들 수 있다.

그래서(당시) 계획 3절이 대안으로 적은 **.NET Framework 4.x 콘솔 exe**로 만든다. Windows 10/11에 이미 있는 Framework(이 PC는 4.8.1)만 쓰므로 런타임 설치가 없고 exe는 40 KB 아래다. SDK에 든 Roslyn(`csc.dll`, C# 7.3)으로 컴파일하고 참조는 Framework 폴더의 어셈블리를 직접 쓴다. NuGet과 네트워크가 필요 없다. 이 선택은 당시 도구 제약 때문이었다. 그 뒤 .NET 11 SDK와 MSVC Build Tools가 설치돼 아래 net11-aot 빌드를 더했고, 수치는 아래 비교표에 있다.

## 빌드 (netfx)

```
powershell -File build.ps1            배포 빌드와 시험 빌드 둘 다
powershell -File build.ps1 -Release   bin\freepass-wifi.exe 만
powershell -File build.ps1 -Test      bin\test\freepass-wifi-test.exe 만
```

배포 빌드 뒤에는 exe 바이트에서 `FREEPASS_TEST_MAP`을 ASCII와 UTF-16(C# 문자열 저장 형식) 둘로 찾고, 있으면 빌드를 실패시킨다.

## 형태 2: .NET 11 Native AOT 단일 exe (net11-aot)

`net11/freepass-wifi.csproj`(`net11.0-windows`, `win-x64`, `PublishAot`, 자체 포함)가 `..\src\*.cs`를 그대로 컴파일한다. 필요한 것은 .NET 11 SDK와 MSVC Build Tools(링커)다. netfx 빌드(`bin\freepass-wifi.exe`, `bin\test\`)는 건드리지 않는다.

```
powershell -File build-aot.ps1            배포 빌드와 시험 빌드 둘 다
powershell -File build-aot.ps1 -Release   bin\net11-aot\freepass-wifi.exe 만
powershell -File build-aot.ps1 -Test      bin\net11-aot-test\freepass-wifi-test.exe 만
python run-scenarios.py --aot             AOT 시험 빌드로 시나리오 전부 (out\scenarios-net11-aot\)
```

배포 빌드 뒤에는 exe에서 `FREEPASS_TEST` 접두를 UTF-16과 ASCII로 찾고, 있으면 실패시킨다. Native AOT는 문자열을 UTF-16으로 저장하면서 마지막 글자의 윗바이트를 다음 개체 머리말로 덮어써서 `FREEPASS_TEST_MAP` 전체로는 안 찾아지므로(시험 exe에서도), 접두로 찾는다. 시험 exe에서는 이 접두가 찾아지고(양성 대조), 배포 exe에서는 `FREEPASS_TEST`, `logfill`, `scenario` 어느 것도 없다.

### 소스 분기 (`#if NET`, 최소)

- `Native.cs` `Ncsi.State()`: **AOT에서는 `[ComImport]`와 `Activator.CreateInstance`(내장 COM 상호 운용)가 지원되지 않는다.** 대신 `CoInitializeEx`(MTA), `CoCreateInstance`를 P/Invoke로 부르고 `INetworkListManager::GetConnectivity`(vtable 13번)를 함수 포인터(`delegate* unmanaged[Stdcall]`)로 직접 호출하고 `Release`(2번)한다. 이 때문에 csproj에 `AllowUnsafeBlocks`가 있다. 분류(`Classify`)는 두 빌드가 공유한다. 이 PC에서 `ncsi-state`가 `internet`을 돌려주는 것을 확인했다. netfx 쪽 `[ComImport]` 코드는 그대로다.
- `Agent.cs`: `Assembly.GetExecutingAssembly().Location`은 AOT에서 빈 문자열이라 `Environment.ProcessPath`를 쓴다(자동 시작 등록 경로와 `off`의 프로세스 이름). `Marshal.PtrToStructure(ptr, typeof(T))`는 제네릭 `PtrToStructure<T>`로 바꿨고 두 빌드에서 같다.
- `Portals.cs`: 로그 `ver`를 AOT에서 `0.1.0+net11-aot`로 한다(스키마는 길이만 제한).
- 그 밖의 P/Invoke(`DllImport` wlanapi/iphlpapi/kernel32)와 `WlanCallback` 델리게이트의 역호출(콜백)은 고치지 않아도 AOT에서 동작했다. `wlan-info`가 `WlanOpenHandle`, 열거, `WlanRegisterNotification`(콜백 등록)까지 성공한다. 컴파일 경고는 없다(`TreatWarningsAsErrors`). `LibraryImport`로 바꾸지는 않았다(소스 공유와 C# 7.3 때문이며, 동작상 문제가 없었다). 레지스트리, `Mutex`, `EventWaitHandle`, `Regex`, 소켓은 그대로 쓴다.
- csproj의 TFM이 `net11.0-windows`인 것은 `Registry` 등의 플랫폼 분석기(CA1416) 때문이다.

### 크기 설정과 효과 (배포 exe 2,859,008 B 기준. 표는 그 설정을 반대로 했을 때 늘어나는 크기)

| 설정 | 바꾸면 |
|---|---|
| `EventSourceSupport=false` (켠 채) | +1.23 MB. 가장 크다 |
| `DebuggerSupport=false` (켠 채) | +0.39 MB |
| `StackTraceSupport=false`, `IlcGenerateStackTraceData=false` (켠 채) | +0.24 MB |
| `InvariantGlobalization=true` (끈 채) | +0.21 MB |
| `OptimizationPreference=Size` (`Speed`) | +0.60 MB |
| `UseSystemResourceKeys=true` (끈 채) | +0.03 MB |
| `IlcFoldIdenticalMethodBodies`, `MetadataUpdaterSupport` | 변화 없음, 넣지 않음 |

`DebugType=none`으로 pdb를 만들지 않는다. 별도 트리밍 설정은 없다(AOT는 항상 트리밍). 시험 exe(2.51 MB)가 더 작은 것은 시험 빌드가 `on/off/run`을 거부해 Agent와 Wlan, 레지스트리 코드가 빠지기 때문이다.

### 빌드 시간 (이 PC)

`dotnet publish`: 처음 한 번(복원과 ILCompiler 패키지 받기 포함) 약 34 s, 그 뒤 `obj`를 지운 전체 빌드 약 14-16 s. netfx(`csc`)는 수 초.

## netfx와 net11-aot 측정 비교 (이전 비순차 측정, 로그 변경 전)

같은 PC, 같은 날. 루프백 시나리오는 `kt-starbucks/normal`을 두 빌드가 번갈아 40회(가짜 서버, 시험 빌드). `status`는 번갈아 21회(배포 exe, 첫 회 포함 중앙값). 값은 중앙값이고 같은 PC에서도 실행마다 흔들린다(앞선 30회 시행에서는 auth_ms가 netfx 64.8, AOT 51.3이었다).

| 항목 | netfx | net11-aot |
|---|---|---|
| 배포 exe 크기 | 36,864 B | 2,859,008 B (77배) |
| `status` 실행 시간 (21회 중앙값 / 최솟값) | 69.4 ms / 64.2 ms | 43.4 ms / 39.8 ms |
| 접속 후 `resources` rss | 26,740 KB | 12,936 KB |
| 접속 후 `resources` handles | 290 | 164 |
| 접속 후 `resources` cpu_ms | 203 | 94 |
| 루프백 `auth_ms` | 70.8 ms | 47.8 ms |
| 루프백 `total_ms` | 100.2 ms | 60.3 ms |
| 프로그램이 쓴 시간 (auth_ms - 요청 total_ms) | 27.2 ms | 20.6 ms |
| 감지 지연 (joined - notify) | 3.9 ms | 0.0 ms |
| 시험 exe 크기 | 39,936 B | 2,506,752 B |

참고: `resources`는 scenario 한 번을 새 프로세스로 돌린 뒤의 값이다(상주 60초 값이 아니다). 프로그램이 쓴 시간에는 첫 요청의 소켓 초기화가 들어 있어 시작 직후 한 번의 접속에 가깝다. 감지 지연 0.0은 시험 진입점에서 `notify`와 `joined`가 JIT 없이 이어지기 때문이며, 실제 Wlan 알림 경로의 지연이 아니다. 실제 와이파이 접속, 24시간 상주 비용은 재지 못했다.

## 로그 파일 열어 두기 (Log.cs 변경, 2026-12-02)

`src/Log.cs`의 `Log.Append`만 바꿨다. 전에는 줄마다 `FileStream`을 열고 닫았다. 지금은 `FileStream`(버퍼 없음 `bufferSize 1`, `FileShare.ReadWrite | Delete`)을 열어 둔 채 줄마다 한 번 쓴다. Rust 포트가 같은 방식이라 측정을 맞추려는 변경이다. 회전(1 MB 이상이면 `.1`, `.2`, 세 개), `Log.Path` 바꿈(`--log`), JSON 줄 형식, 마스킹, 스키마는 그대로다. 회전할 때는 핸들을 닫고 돌린 뒤 다시 연다. 오류는 삼키고 핸들을 닫아 다음 줄에서 다시 연다. 두 빌드 모두 다시 빌드해 시나리오 23/23, `validate_log.py` 위반 0, `logfill`(2만 줄)로 `.log`/`.1`/`.2` 회전 확인.

변경 전후(같은 PC, 빌드를 번갈아 100회, `kt-starbucks` normal, 중앙값. 분포와 구간은 `docs/measurements.md`):

| 항목 | netfx 전 | netfx 후 | AOT 전 | AOT 후 |
|---|---|---|---|---|
| 프로그램이 쓴 시간 (auth_ms - 요청 total_ms 합) | 17.3 ms | 14.9 ms | 4.7 ms | 2.7 ms |
| `auth_ms` | 55.8 ms | 51.0 ms | 25.9 ms | 22.2 ms |
| `status` (로그 안 씀) | 63.1 ms | 62.9 ms | 39.1 ms | 38.7 ms |
| exe 크기 | 36,864 B | 37,376 B | 2,859,008 B | 2,859,520 B |

프로그램이 쓴 시간은 netfx 약 2.4 ms, AOT 약 2.0 ms 줄었고 95 % 구간이 0을 벗어난다. `status`는 로그를 안 쓰므로 차이가 없다(구분 안 됨). 아래 "netfx와 net11-aot 측정 비교" 표의 수치는 이 변경 전의 비순차 측정이다. 현재 값은 `docs/measurements.md`를 본다.

## 시험 빌드 (`-define:TEST`)

`src/TestHooks.cs` 전체와 `Session.Resolve`, `Portal.OpenBrowser`, `Program.Main`의 `#if TEST` 부분이 시험 빌드에만 들어간다.

- `FREEPASS_TEST_MAP=host=127.0.0.1:port,...`: 호스트 이름의 접속 대상만 바꾼다(루프백 주소만 받는다). `Host` 줄은 그대로다. 루프백이면 `IP_UNICAST_IF`를 건너뛴다.
- `scenario <portal-id> [--log <path>]`: 실제 `Portal.Handle`로 접속 한 번을 돌린다. Wlan, 자동 시작, 진짜 브라우저를 쓰지 않는다.
- `on`, `off`, `run`은 시험 빌드에서 거부한다(`error: disabled in the test build`).
- 읽기 전용 확인용: `wlan-info`, `ncsi-state`, `logpath`, `logfill <path> <lines>`(회전 확인).

```
python run-scenarios.py              testdata/ 시나리오 전부(느린 것 포함 약 2분)
python run-scenarios.py --skip-slow
```

`run-scenarios.py`는 시나리오마다 `tools/mock-portal/server.py`를 띄워 로그의 `outcome`과 `fallback`, 서버의 요청 순서, 금지 호스트, `selftest.py` 기준 모형과의 요청 바이트 일치를 확인하고, 끝에 `validate_log.py`와 `report.py`를 돌린다. 결과는 `out/scenarios/`에 남는다(커밋 대상 아님).

## 동작 메모

- 명령: `on`, `off`, `status`, 숨김 `run`. 자동 시작은 `HKCU\...\Run`의 `freepass-wifi`. 에이전트는 이름 있는 뮤텍스 `Local\freepass-wifi`로 사용자당 하나이고, `off`는 `Local\freepass-wifi-stop` 이벤트로 끝낸 뒤 안 끝나면 프로세스를 죽인다.
- 감지: `WlanRegisterNotification`(ACM)의 연결 완료 알림에서 SSID 바이트를 읽어 `KT_starbucks`, `KT_starbucks_Secure`와 바이트 단위로 비교한다. 시작할 때 이미 연결돼 있으면 `WlanQueryInterface`로 읽는다. 알림에 SSID가 없으면 같은 조회로 다시 읽는다.
- 바인딩: Wlan 인터페이스 GUID에서 인덱스를 구해 `IP_UNICAST_IF`(옵션 31, 네트워크 바이트 순서)를 `connect` 전에 건다. 실패하면 요청을 보내지 않는다.
- 로그: `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`. 파일 3개(`.log`, `.1`, `.2`), 1 MB를 넘기 전에 회전. `impl=csharp`(`ver`는 netfx `0.1.0`, AOT `0.1.0+net11-aot`), `resources`는 `run` 시작 60초 뒤와 매 `outcome` 뒤. `ncsi`는 접속 뒤 120초 동안 1초마다 `INetworkListManager.GetConnectivity`를 읽어 바뀔 때만 적는다.
- `mono_ms`는 `Main` 시작 기준이다(프로세스 생성 시각이 아님).
- 콘솔 exe라서 로그온 때 Run 키로 뜨면 콘솔 창이 잠깐 보일 수 있다. `run`은 곧바로 콘솔을 떼어 낸다.

## 확인하지 못한 것

실제 매장 시험, 위치 권한이 꺼진 상태에서 Wlan 알림의 SSID, 와이파이에 연결된 상태의 `WlanQueryInterface`와 알림 처리(이 PC는 시험 시점에 연결 안 됨), 유선 동시 연결에서 `IP_UNICAST_IF` 패킷 경로, `on`/`off`/`run`/자동 시작(시험 규칙상 실행하지 않음), 유선이 기본 경로일 때의 이름 풀이, `ncsi` 사건의 실제 값, 24시간 상주 비용.
