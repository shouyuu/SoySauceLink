# SoySauce Link 브리지 (cs18bridge.py)

[English](README.md) | **한국어**

브리지 프로그램입니다. 동작 원리는 [../docs/how-it-works.ko.md](../docs/how-it-works.ko.md), 기능과 제한은
[../README.ko.md](../README.ko.md)에 있습니다.

## 구성

| 파일 | 역할 |
|---|---|
| `cs18bridge.py` | 브리지 본체: 콘솔과 UCNet으로, Studio Pro 장치와 MIDI로 통신 |
| `../fakedaw/fakedaw.py` | UCNet 프레임 처리와 상태 트리(브리지가 이 위에 만들어짐) |
| `studiopro-device/` | Studio Pro 장치. `make_device.py`가 `surface/`의 파일 4개를 생성 |
| `app.m`, `app-assets/` | 메뉴 막대 앱 `SoySauce Link`(브리지 실행, 켜기·끄기, 설명 창) |
| `autostart.py` | 앱 빌드와 로그인 항목 등록 |
| `coremidi.py`, `fp16plug.py`, `songmarkers.py` | 가상 MIDI 포트(macOS), 플러그인 이름, 곡 파일의 마커 |
| `midiport.py`, `midiparse.py`, `sysdirs.py`, `filelock.py` | MIDI 포트의 플랫폼 선택, MIDI 바이트 해석, 폴더 위치, 파일 잠금 |
| `winmidi.py`, `winservice.py` | Windows: loopMIDI 포트 두 개 위의 WinMM, 로그인 시 시작 |
| `builtin-plugins.json` | Studio Pro 내장 플러그인(80개)의 이름과 클래스 ID. 잘린 인서트 이름을 되살리는 데 씁니다 |
| `test_cs18.py`, `testkit.py` | 가짜 콘솔과 가짜 DAW로 하는 검사 |

## 단계별 설치

`python3 ../install.py install`이 아래를 한꺼번에 합니다(3번의 장치 등록과 Studio Pro 설정 파일 백업 포함). 직접 하려면
Studio Pro를 끈 상태에서:

1. `python3 studiopro-device/make_device.py`를 실행하고 `studiopro-device/surface/`의 파일 4개를
   `~/Library/Application Support/Fender/Studio Pro 8/User Devices/`에 복사합니다.
2. `python3 ../tools/fp16_map.py --cs18ai`(노브 매핑)를 실행합니다.
3. `python3 cs18bridge.py`를 켜고, Studio Pro에서 `PreSonus → CS18AI`를 추가해 받기·보내기 포트를 모두 `CS18AI`로 둡니다.
4. 콘솔에서 DAW `SoySauce Mac`(Windows는 `SoySauce Windows`)을 선택합니다. 한 네트워크에 브리지가 둘 이상이어도 구분되도록 이 이름은 설정입니다(install.py의 `--name` 또는 설치 창의 입력칸). 브리지의 `--host-name`이 이 설정보다 우선합니다.

옵션: `--no-plugin-follow`, `--no-markers`, `--recent 파일`, `--port-name 이름`, `--select-only`, `--meter-log`,
`--trace`(모든 프레임 기록).

## 로그인 항목

```
python3 autostart.py install | status | restart | uninstall
```

- 메뉴 막대 앱 `SoySauce Link`(`~/Applications`)가 로그인할 때 브리지를 시작합니다. 아이콘은 회색이 꺼짐, 노랑이 대기,
  컬러가 작동 중입니다.
- `install`은 실행 파일을 복사하므로 소스를 고친 뒤에는 다시 실행해야 합니다. 앱을 빌드하려면 Command Line Tools가
  필요합니다.
- `python3 ../install.py uninstall`이 로그인 항목, 앱, 설정, 로그, 장치 파일, Studio Pro 항목을 모두 지웁니다. 설치 후에는
  제거 프로그램의 복사본이 `~/Library/Application Support/SoySauce Link/app/`에 남습니다.
- 로그인 항목이 도는 동안에는 손으로 띄운 두 번째 브리지가 거부됩니다. 옵션을 쓰려면 먼저 `uninstall` 하세요.
- 로그: `~/Library/Logs/SoySauce Link/cs18bridge.log`(5 MB에서 교체, 시작 오류는 `agent.log`). 주기 신호는 `--trace`일
  때만 기록합니다.

## 검사

```
python3 test_cs18.py                          # 브리지 전체, 74개, 약 2분, 하드웨어 불필요
python3 studiopro-device/test_surface.py      # 브리지가 보내는 메시지마다 장치에 입력 항목이 있는지
python3 test_winmidi.py                       # Windows MIDI 포트 클래스, Windows 호출을 흉내 내서(14개)
python3 test_windows_flow.py                  # Windows 설치·제거 흐름, 흉내 내서(19개)
node studiopro-device/test_device.js
node studiopro-device/test_component.js
```

장치 파일을 바꾼 뒤에는 `test_surface.py`와 JS 검사도 함께 돌리세요.

## 릴리스

`python3 ../tools/make_release.py`가 허용 목록으로 GitHub용 폴더를 만들고 개인 값이 있으면 실패합니다.
`python3 ../tools/make_dmg.py`는 그 결과로 디스크 이미지를 만듭니다.
