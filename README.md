<p align="center"><img src="docs/banner.png" alt="freepass-wifi"></p>

스타벅스 와이파이(`KT_starbucks`)에 연결하면 와이파이 인증 페이지 없이 바로 인터넷을 쓸 수 있게 합니다. 인증 페이지의 "무료 인터넷 사용하기" 버튼을 대신 눌러 줍니다. macOS 전용입니다.

## 설치

```
brew install kecan0406/freepass-wifi/freepass-wifi
freepass-wifi on
```

`freepass-wifi on`을 실행하기 전에 [동의 내용](#동의-내용)을 읽어 주세요.

## 동의 내용

이 도구는 인증 페이지의 "무료 인터넷 사용하기" 버튼을 대신 누를 뿐이므로, 켜 두면 버튼을 직접 누를 때와 같이 KT의 아래 두 항목에 동의하게 됩니다.

- KT 무선인터넷 서비스 이용약관
- KT의 개인정보 수집·이용: 단말 MAC 주소, 기기 종류(PC/모바일), 쿠키. 목적은 WiFi 인증과 서비스 제공이며, KT가 3개월간 보유합니다.

**정보를 수집하는 곳은 KT입니다.** **이 도구는 개인정보를 따로 모으지 않으며, KT 인증 페이지 외의 곳으로 보내지도 않습니다.**

약관 전문은 인증 페이지에 표시되며, KT 개인정보처리방침은 <https://first.wifi.olleh.com/starbucks/privacy_new.html>에서 볼 수 있습니다.

끄려면 `freepass-wifi off`를 실행합니다. 켜져 있는지는 `freepass-wifi status`로 확인할 수 있습니다.

## 동작

`KT_starbucks`와 `KT_starbucks_Secure`에 연결하면 macOS의 인증 페이지가 뜨지 않습니다. 그동안 버튼과 같은 요청을 보내 인터넷을 연결합니다.

처리에 실패하면 기본 브라우저로 인증 페이지를 엽니다.

다른 와이파이에서는 아무 요청도 보내지 않습니다.

로그는 `$(brew --prefix)/var/log/freepass-wifi.log`에 남습니다.

## 업데이트

```
brew upgrade freepass-wifi
freepass-wifi on
```

## 삭제

```
freepass-wifi off
brew uninstall freepass-wifi
```
