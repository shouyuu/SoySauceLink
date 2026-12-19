# SoySauce Link

[English](README.md) | **한국어**

PreSonus StudioLive CS18AI를 macOS와 (실험적으로) Windows의 Fender Studio Pro 8 컨트롤 서페이스로, 그리고 macOS의 Universal Audio LUNA에서도 (실험적으로) 쓰게 해 줍니다.

CS18AI는 DAW와 UCNet으로 통신하며 Studio One 7.2.3까지만 순정으로 연결됩니다. SoySauce Link는 네트워크에서 DAW 역할을
하면서 콘솔에는 Studio One 7.2.3으로 자신을 알리고, Studio Pro와는 전용 컨트롤 서페이스 장치와 가상 MIDI 포트로
통신합니다. 콘솔 펌웨어는 건드리지 않습니다. 양쪽이 어떻게 동작하는지는 [docs/how-it-works.ko.md](docs/how-it-works.ko.md)에
있습니다.

PreSonus, Fender와 관계없는 비공식 프로젝트입니다.

## 기능

- 페이더, 팬, 뮤트, 솔로, 셀렉트, 녹음 대기, 트랙 이름과 색, 레이어(트랙·FX·버스·출력)
- 트랜스포트, 마커, 센드 믹스(Mix 1–8), 오토메이션 모드
- Option + 뒤로 / 앞으로: 한 마디 이동, 길게 누르면 감기
- 인서트 목록, 플러그인 창, 플러그인 노브와 바이패스
- 레벨 미터와 게인 리덕션 미터

## 제한

- 큐 믹스(Mix 9–16), 센드 전체 끄기 버튼, 트랙당 9번 이후의 센드, 129번 이후의 트랙은 지원하지 않습니다.
- Touch 모드에서 페이더를 놓으면 콘솔 페이더가 약 0.8–1.0초 뒤에 돌아옵니다(Studio One은 약 0.1초).
- 콘솔은 보라색을 잘 표현하지 못해, 보라 계열 트랙은 콘솔이 낼 수 있는 가장 가까운 색으로 표시됩니다.
- Studio Pro가 비정상 종료하면 콘솔에 마지막 상태가 남을 수 있습니다.
- Windows 지원은 실험 단계이며, Windows 10 컴퓨터 한 대에서 확인했습니다. loopMIDI가 필요하고 Studio Pro의 장치 항목은 직접 추가해야 합니다(아래 참고). LUNA 연동은 macOS 전용입니다.

## LUNA (실험적, macOS 전용)

Studio Pro 대신 LUNA를 조작할 수 있습니다. LUNA에는 가상 Mackie Control 서페이스로 보이므로 LUNA에 설치되는 것은 없습니다.
설치 창에서 고르거나, 설치 뒤에는 메뉴 막대 아이콘의 **연결할 DAW**에서 트랙 수(8~48)와 함께 바꿀 수 있습니다.

그다음 한 번만 설정합니다.

1. LUNA > 설정 > Controllers에서 8트랙당 Mackie Control을 하나씩 추가하고, 입력과 출력을 `SoySauce MCU 1`,
   `SoySauce MCU 2` … 순서대로 지정합니다. 이 서페이스들의 "Extender"와 "Focus Module"은 체크하지 말고 "Bank to selected
   track"은 끕니다. LUNA는 이런 서페이스를 칸 순서대로 이어 붙여 하나의 긴 서페이스로 쓰며, 그래서 콘솔에 1~8, 9~16 …
   트랙이 차례로 올라옵니다.
   다른 컨트롤러(조그 휠이 있는 장치 등)는 "Focus Module"을 체크하거나 SoySauce보다 뒤 칸에 두어야 합니다. 그렇지 않으면
   중간의 8트랙을 가져갑니다. 칸은 모두 6개라 다른 컨트롤러 하나를 함께 쓰면 40트랙입니다.
2. 콘솔은 Mixer Control을 None으로 두고 Software Control에서 이 컴퓨터의 항목을 고릅니다.

LUNA의 메인 아웃풋 스트립("Show Main track")은 트랙이 아니라 콘솔의 Main 페이더가 됩니다.

되는 것: 트랙 이름, 페이더, 팬, 뮤트, 솔로, 셀렉트, 녹음 대기, 트랜스포트, 레벨 미터. Mackie Control로는 안 되는 것:
인서트와 플러그인 노브, 센드, 마커, 트랙 색, 게인 리덕션. 트랙 이름은 7글자까지만 표시됩니다. 콘솔 페이더의 맨 위(눈금 +10)가 LUNA의 +12 dB이며, +5 눈금까지는 눈금대로 맞습니다.

## 필요한 것

- StudioLive CS18AI. 컴퓨터와 같은 서브넷에 있어야 합니다.
- macOS(27.3에서 확인)와 Command Line Tools(`xcode-select --install`)
- Fender Studio Pro 8. 노브 배치는 `UCNET Remote` 서페이스 설정에서 복사합니다.

## Windows에서 필요한 것 (실험적)

- Windows 10 또는 11, 그리고 이름이 정확히 `CS18AI to DAW`, `CS18AI from DAW`인 포트 두 개를 만든
  [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html). Windows는 드라이버 없이는 가상 MIDI 포트를 만들 수 없고, loopMIDI는
  무료 드라이버이며 이 프로젝트에 포함되어 있지 않습니다.
- `SoySauceLink-Setup.exe`는 Python이 안에 들어 있습니다. 열면 설치와 제거 버튼이 있는 창이 나옵니다(winget으로 loopMIDI도 설치해 줍니다). `SoySauceLink-Setup.exe --cli`는 같은 것을 콘솔 메뉴로 열고, 점검도 여기에 있습니다. 서명되어 있지 않아
  처음에는 SmartScreen이 "알 수 없는 게시자"라고 하는데, 추가 정보 > 실행을 누르세요. 직접 만들려면 `py -3 tools\build_windows.py`입니다.
  .exe 없이 쓰려면 Python 3.8 이상과 `py -3 install.py install`입니다.
- 먼저 점검을 실행하세요(메뉴 4번 또는 `py -3 tools\win_selftest.py`). 폴더, 두 포트, 네트워크를 확인하고 보고서를 출력합니다.

## 설치

Studio Pro를 먼저 종료하세요.

**디스크 이미지로.** 이미지는 서명되어 있지 않아서 macOS가 내려받은 파일의 더블클릭을 막습니다. 열기 전에 한 번
`xattr -d com.apple.quarantine ~/Downloads/SoySauceLink-<버전>.dmg`를 실행하거나, macOS 14 이하라면 `SoySauce Link Setup.app`을
우클릭해서 열기를 고르세요. macOS 15 이후에는 서명되지 않은 앱에 우클릭 열기가 없으므로, 앱을 한 번 열어 메시지를 닫고 시스템 설정 >
개인정보 보호 및 보안에서 "그래도 열기"를 누르세요. 앱은 설치와 제거 버튼이 있는 창입니다(옆의 `Setup.command`는 같은 것을 터미널
메뉴로 엽니다). 모두 건너뛰고 터미널에서
`/usr/bin/python3 "/Volumes/SoySauce Link/SoySauce Link Setup.app/Contents/Resources/SoySauceLink/install.py" install`을
실행해도 됩니다.

**소스로.**

```bash
python3 install.py install      # --dry-run은 미리보기, `status`는 설치 상태 확인
```

Windows에서는 `SoySauceLink-Setup.exe`를 열어 설치를 고르거나, 압축을 푼 릴리스 폴더에서 `py -3 install.py install`을 실행합니다(디스크 이미지 없음). 두 loopMIDI 포트가
필요하고, 로그인할 때 브리지를 시작해 트레이 아이콘을 띄우며, Studio Pro의 외부 장치는 직접 추가합니다(받기 포트
`CS18AI to DAW`, 보내기 포트 `CS18AI from DAW`). macOS에서는 둘 다 장치 파일 복사, 노브 매핑 생성, Studio Pro 설정 파일을 백업한 뒤 외부 장치 `CS18AI`(받기·보내기 포트 모두 `CS18AI`)
추가, 메뉴 막대 앱과 로그인 항목 등록을 합니다. 그 뒤 직접 할 일:

1. 권한 창이 뜨면 로컬 네트워크(곡이 외장 디스크에 있으면 이동식 볼륨도)를 허용합니다.
2. Studio Pro를 켜고 환경설정 > 외부 장치에 `CS18AI`가 있는지 확인합니다.
3. 콘솔에서 DAW 목록에서 이 컴퓨터의 항목을 선택합니다. 이름을 바꾸지 않았다면 `SoySauce Mac` 또는 `SoySauce Windows`입니다. 설치 창의 "콘솔에 표시되는 이름" 칸에서 바꿀 수 있으며, 같은 종류의 컴퓨터에 브리지가 둘 이상이면 각각 다른 이름을 주세요(콘솔은 IP도 함께 보여 줍니다). 콘솔에는 한 번에 하나만 연결됩니다.

CS18AI를 가로채는 다른 브리지나 데몬이 있으면 끄세요. 단계별 설치와 개발자용 안내는
[mcu/README.ko.md](mcu/README.ko.md)를 보세요.

## 제거

Studio Pro를 종료한 뒤 `SoySauce Link Setup.app`을 열어 제거를 누르거나(또는 설치 후 `~/Applications`의 `Uninstall SoySauce Link.command`를 더블클릭하거나)
`python3 install.py uninstall`을 실행하세요. 한 번에 모두 지웁니다: 메뉴 막대 앱, 로그인 항목, 프로그램 복사본, 설정, 로그,
장치 파일과 매핑, Studio Pro 장치 목록의 `CS18AI` 항목. Studio Pro 설정 파일의 백업은 남겨 둡니다.

## 라이선스

MIT([LICENSE](LICENSE))입니다. 이름, 심볼, 아이콘의 사용 조건과 상표·프로토콜 고지는 [NOTICE.md](NOTICE.md)에 있습니다.
