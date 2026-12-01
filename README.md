# freepass-wifi

스타벅스 와이파이(`KT_starbucks`)에 붙으면 포털 창 없이 바로 인터넷이 되게 한다. 포털의 동의 요청을 대신 보낸다. macOS 전용.

## 상태

**포털의 각 단계는 매장에서 확인했고, 이 코드는 아직 매장에서 돌려 보지 않았다.**

- 매장에서 확인한 것: 등록한 SSID에서는 포털 창이 뜨지 않는다. 새 기기로 붙어 보낸 동의 요청이 `0000`을 받는다. 실패하면 브라우저로 포털이 열린다.
- 동의 뒤 인터넷이 열리기까지 몇 초가 걸린다(Secure는 약 12초). 이 코드는 30초까지 기다린다.

분석 내용은 [docs/teardown.md](docs/teardown.md).

## 설치

```
brew tap kecan0406/freepass-wifi https://github.com/kecan0406/freepass-wifi
brew trust kecan0406/freepass-wifi
brew install --HEAD freepass-wifi
freepass-wifi on
```

`brew trust`는 Homebrew가 공식 탭이 아닌 곳의 포뮬러를 읽도록 허용하는 단계다.

`freepass-wifi on`으로 백그라운드 서비스를 켜 두면, 스타벅스 와이파이에 붙을 때마다 포털 버튼과 같은 동의 요청을 보낸다. 그 요청이 동의하는 내용은 아래 [무엇에 동의하는가](#무엇에-동의하는가)에 있다. 켠 뒤로는 할 일이 없고, 재부팅해도 유지된다.

## 무엇에 동의하는가

이 도구가 보내는 요청은 포털의 "무료 인터넷 사용하기" 버튼과 같고, 아래 두 가지에 대한 동의다.

- KT 무선인터넷 서비스 이용약관
- 개인정보 수집·이용: 단말 MAC 주소, 기기 종류(PC/모바일), 쿠키. 목적은 WiFi 인증과 서비스 제공. 보유 3개월

약관 전문은 포털 화면에 표시되고, 개인정보처리방침은 <https://first.wifi.olleh.com/starbucks/privacy_new.html>에 있다.
동의하지 않으면 `freepass-wifi on`을 실행하지 않는다. 켜지 않으면 아무 요청도 보내지 않는다.

끄려면 `freepass-wifi off`. 그 뒤로는 아무 요청도 보내지 않고 포털 창도 평소처럼 뜬다.

## 동작

`KT_starbucks`와 `KT_starbucks_Secure`에 붙으면 macOS의 포털 창이 뜨지 않는다. 그사이 동의 요청을 보내 인터넷을 연다.

처리에 실패하면 기본 브라우저로 포털을 연다. 포털이 예상과 다르면 바로, 인증 뒤 인터넷이 안 열리면 30초 뒤다. 그때는 평소처럼 직접 누르면 된다.

다른 와이파이에서는 아무 요청도 보내지 않는다. 포털 창도 평소대로 뜬다.

기록은 `$(brew --prefix)/var/log/freepass-wifi.log`에 남는다. IP와 MAC은 가려서 적는다.

## 하지 않는 것

버튼과 같은 요청을 보내는 것까지만 한다. MAC 위조나 인증 우회는 다루지 않는다.
