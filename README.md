<p align="center"><img src="docs/banner.png" alt="freepass-wifi"></p>

스타벅스 와이파이(`KT_starbucks`, `KT_starbucks_Secure`)에 연결하면 인증 페이지의 "무료 인터넷 사용하기" 버튼을 대신 눌러 주는 Windows용 도구입니다.

**실험 단계입니다.** 아직 매장에서 시험하지 않았고, winget이나 Scoop 등 배포 경로도 정해지지 않았습니다. 설치 프로그램이나 내려받을 실행 파일이 없어 지금은 소스에서 직접 빌드해야 합니다. [한계와 확인하지 못한 것](#한계와-확인하지-못한-것)을 먼저 읽어 주세요.

이 저장소는 [kecan0406/homebrew-freepass-wifi](https://github.com/kecan0406/homebrew-freepass-wifi)의 포크로, 원작자의 허가를 받아 Windows 판을 개발하는 곳입니다. macOS 판은 원작자 저장소에서 관리하므로, macOS 설치와 동의 안내는 그쪽 문서를 봐 주세요.

## 동의 내용

`freepass-wifi on`을 실행하면 아래 와이파이에 연결할 때마다 도구가 사용자를 대신해 이용약관과 개인정보 수집·이용에 대한 동의 요청을 보냅니다. 켜기 전에 이용약관과 개인정보 수집·이용 안내를 읽어 주세요.

| 와이파이 | 운영 | 약관 | 개인정보 |
|---|---|---|---|
| `KT_starbucks`, `KT_starbucks_Secure` | KT | 인증 페이지에 표시 | <https://first.wifi.olleh.com/starbucks/privacy_new.html> |

이 와이파이에서 동의하게 되는 것은 KT의 다음 두 항목입니다.

- KT 무선인터넷 서비스 이용약관
- KT의 개인정보 수집·이용: 단말 MAC 주소, 기기 종류(PC/모바일), 쿠키. 목적은 WiFi 인증과 서비스 제공이며, KT가 3개월간 보유합니다.

**정보를 수집하는 곳은 각 와이파이의 운영자입니다.**
**이 도구는 개인정보를 따로 모으지 않으며, 각 와이파이의 인증 페이지 외의 곳으로 보내지도 않습니다.**

**동의하지 않는 와이파이가 하나라도 있으면 이 도구를 켜지 마세요.** 와이파이별로 켜고 끄는 기능은 없습니다.

동의 요청이 사용자와 와이파이 운영자 사이에서 어떤 법적 효력을 갖는지는 이 문서에서 판단하지 않습니다.

끄려면 `freepass-wifi off`를 실행합니다. 켜져 있는지는 `freepass-wifi status`로 확인할 수 있습니다.

## 빌드

포트 하나를 골라 소스에서 빌드합니다. 필요한 도구와 빌드 방법은 포트별 문서에 있습니다.

- [windows/rust/README.md](windows/rust/README.md)
- [windows/csharp/README.md](windows/csharp/README.md)

각 포트의 `build.ps1 -Release`가 `bin\freepass-wifi.exe`를 만듭니다(C# Native AOT는 `build-aot.ps1 -Release`, `bin\net11-aot\freepass-wifi.exe`). 서명되지 않은 실행 파일입니다.

`win-v*` 태그를 올리면 GitHub Actions가 Rust와 C++ 빌드를 만들어 **초안(draft) 릴리스**로 올립니다. 쓸 것은 Rust 빌드이고, C++ 빌드는 같은 동작을 하는 두 번째 구현으로 비교용으로 함께 붙입니다. 서명되지 않았으며, 한 번에 하나만 켭니다.

## 명령

| 명령 | 동작 |
|---|---|
| `freepass-wifi on` | 로그온 때 자동 시작하도록 등록하고(`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`의 `freepass-wifi` 값) 에이전트를 띄운 뒤 상태를 출력합니다. |
| `freepass-wifi off` | 에이전트를 끝내고 자동 시작 등록을 지운 뒤 상태를 출력합니다. |
| `freepass-wifi status` | 상태만 출력합니다. 아무것도 바꾸지 않습니다. |

관리자 권한은 필요하지 않습니다. 에이전트는 사용자 계정당 하나만 실행됩니다. Rust, C#, C++, Python 구현이 같은 뮤텍스 이름과 자동 시작 레지스트리 값을 사용하므로 한 계정에서는 한 가지 구현만 켜세요.

지우려면 `freepass-wifi off`를 실행한 뒤 실행 파일과 로그 폴더를 지웁니다.

## 동작

- 에이전트는 로그인한 사용자의 세션에서 실행됩니다.
- Windows에서 와이파이 연결 알림을 받으면 연결된 와이파이의 이름을 확인합니다. 이름이 `KT_starbucks` 또는 `KT_starbucks_Secure`와 정확히 일치할 때만 요청을 보냅니다.
- 이름이 일치하면 와이파이를 통해 확인 요청을 보냅니다. 요청이 KT 인증 페이지로 연결될 때만 버튼을 누른 것과 같은 요청을 보냅니다. 동의 정보는 `first.wifi.olleh.com/starbucks/` 아래의 주소로만 보내며, 응답 형식이 예상과 다르면 처리를 중단합니다.
- **인증 창이 열릴 수 있습니다.** Windows에서는 특정 와이파이의 인증 창을 앱이 제어하는 방법을 찾지 못했습니다. 그래서 Windows가 브라우저를 열기 전에 인증을 마치려고 합니다. 브라우저가 열리지 않거나, 열렸다가 일반 페이지로 이동하거나, 인증 페이지가 그대로 표시될 수 있습니다. 각 경우가 얼마나 자주 발생하는지는 아직 확인하지 못했습니다.
- 자동 인증에 실패하고 인터넷 접속도 여전히 차단된 경우, 기본 브라우저에서 인증 페이지를 엽니다. Windows가 이미 브라우저를 열었다면 탭이 두 개 열릴 수 있습니다.

## 로그

로그는 `%LOCALAPPDATA%\freepass-wifi\freepass-wifi.log`에 JSON Lines 형식으로 기록합니다. 한 줄에 이벤트 하나를 기록하며, 파일 크기가 1 MB에 이르면 새 파일에 이어 씁니다. 보관하는 로그 파일은 최대 세 개입니다. 각 항목의 형식은 [spec/log-schema.json](spec/log-schema.json)에 있습니다.

와이파이 이름, 요청 주소, 걸린 시간, 결과를 적습니다. 주소에 든 IP, MAC, 기기 ID 값은 가려서 적고, 요청·응답 본문, 쿠키 값, AP의 MAC(BSSID)은 적지 않습니다.

## 포트 현황

같은 일을 하는 구현을 언어별로 따로 만들어 비교하고 있습니다. 어느 것을 배포할지는 정하지 않았습니다.

| 포트 | 위치 | 상태 |
|---|---|---|
| Rust | [windows/rust](windows/rust/README.md) | 모의 포털 시나리오 23개 통과 |
| C# (.NET Framework 4.8) | [windows/csharp](windows/csharp/README.md) | 모의 포털 시나리오 23개 통과 |
| C# (.NET 11 Native AOT) | [windows/csharp](windows/csharp/README.md) | 같은 소스. 모의 포털 시나리오 23개 통과 |
| C++ | [windows/cpp](windows/cpp/README.md) | 모의 포털 시나리오 23개 통과 |
| Python (PyInstaller) | [windows/python](windows/python/README.md) | 모의 포털 시나리오 23개 통과(onedir, onefile 둘 다) |

크기, 시작 시간, 메모리 비교는 [docs/measurements.md](docs/measurements.md)에 있습니다. 모두 모의 포털을 상대로 잰 값입니다.

## 한계와 확인하지 못한 것

지금까지의 검증은 한 대의 PC에서, 손으로 만든 응답을 재생하는 모의 포털을 상대로 한 것뿐입니다.

- **매장 시험을 하지 않았습니다.** 실제 `KT_starbucks`, `KT_starbucks_Secure`에서 인증이 되는지, 인증 페이지 창이 뜨는지 모릅니다.
- 시나리오에 쓴 응답은 매장에서 받은 것이 아니라 [포털 분석](docs/teardown.md)과 원작(macOS 판)의 코드에 맞춰 손으로 만든 것입니다.
- 실제 와이파이에 연결된 상태에서 연결 알림이 와이파이 이름을 주는지 확인하지 못했습니다. Windows의 위치 접근 권한이 꺼져 있을 때의 동작도 모릅니다.
- 요청이 실제로 와이파이로 나가는지(`IP_UNICAST_IF`, 유선과 함께 연결된 경우 포함) 확인하지 못했습니다. 모의 포털 시험은 이 부분을 건너뜁니다.
- `on`, `off`와 에이전트 본체, 자동 시작 등록과 삭제, 실패했을 때 브라우저를 여는 동작은 **한 번도 실행해 보지 않았습니다.** 지금까지 실행한 것은 `status`와 시험 빌드의 시험용 명령뿐입니다.
- 요청은 원작과 같은 바이트로 보냅니다(macOS Safari의 User-Agent 포함). 포털이 Windows 기기에서 온 이 요청을 받아들이는지 모릅니다.
- 콘솔 프로그램이라 로그온 때 자동 시작되면 콘솔 창이 잠깐 보일 수 있습니다.
- 서명하지 않은 실행 파일입니다.

포트별로 확인하지 못한 항목은 각 포트 문서의 끝에 있습니다.

## 계획

공공와이파이(`Public WiFi Free`)와 KTX 열차 와이파이로 넓히는 것을 검토하고 있습니다. 지금은 둘 다 대상이 아닙니다.

- 인증 페이지가 어떤 요청으로 이뤄지는지, 약관과 개인정보 안내가 어디에 있는지를 확인하지 못했습니다. 약관 링크를 확인하지 못한 와이파이는 넣지 않습니다. 읽을 수 없는 약관에 대신 동의하게 만들 수 없기 때문입니다.
- KTX 열차 와이파이는 와이파이 이름의 정확한 철자부터 현장에서 확인해야 합니다.
- `Public WiFi Secure`는 대상에서 뺐습니다. 공식 안내에 따르면 접속 화면을 거치지 않으므로 대신 누를 버튼이 없습니다.

조사 내용과 남은 항목은 [docs/porting-plan.md](docs/porting-plan.md)에 있습니다.

## 문서

- [docs/teardown.md](docs/teardown.md): KT_starbucks 인증 페이지 분석(원작 문서)
- [docs/porting-plan.md](docs/porting-plan.md): Windows 포팅 설계
- [docs/measurements.md](docs/measurements.md): 포트 측정 결과

## 라이선스

MIT. [LICENSE](LICENSE)를 따릅니다(Copyright (c) 2026 kecan0406).

원작은 kecan0406의 [freepass-wifi](https://github.com/kecan0406/homebrew-freepass-wifi)입니다.
