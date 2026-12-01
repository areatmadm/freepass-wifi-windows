# freepass-wifi

스타벅스 와이파이(`KT_starbucks`)에 연결하면 와이파이 인증 페이지 없이 바로 인터넷을 쓸 수 있게 합니다. 인증 페이지의 "무료 인터넷 사용하기" 버튼을 대신 눌러 줍니다. macOS 전용입니다.

## 상태

인증 페이지의 각 단계는 매장에서 확인했으며, 이 코드는 아직 매장에서 실행해 보지 않았습니다.

분석 내용은 [docs/teardown.md](docs/teardown.md)에 있습니다.

## 설치

```
brew install kecan0406/freepass-wifi/freepass-wifi
freepass-wifi on
```

`freepass-wifi on`을 실행하기 전에 [동의 내용](#동의-내용)을 읽어 주세요.

## 동의 내용

이 도구가 보내는 요청은 인증 페이지의 "무료 인터넷 사용하기" 버튼과 같으며, 아래 두 가지에 대한 동의입니다.

- KT 무선인터넷 서비스 이용약관
- 개인정보 수집·이용: 단말 MAC 주소, 기기 종류(PC/모바일), 쿠키. 목적은 WiFi 인증과 서비스 제공이며, 3개월간 보유합니다.

약관 전문은 인증 페이지에 표시되며, 개인정보처리방침은 <https://first.wifi.olleh.com/starbucks/privacy_new.html>에서 볼 수 있습니다.

끄려면 `freepass-wifi off`를 실행합니다.

## 동작

`KT_starbucks`와 `KT_starbucks_Secure`에 연결하면 macOS의 인증 페이지가 뜨지 않습니다. 그동안 버튼과 같은 요청을 보내 인터넷을 연결합니다.

처리에 실패하면 기본 브라우저로 인증 페이지를 엽니다.

다른 와이파이에서는 아무 요청도 보내지 않습니다.

로그는 `$(brew --prefix)/var/log/freepass-wifi.log`에 남습니다.

## 하지 않는 것

버튼을 누를 때와 같은 요청만 보냅니다. MAC 주소 변조나 인증 우회는 다루지 않습니다.
