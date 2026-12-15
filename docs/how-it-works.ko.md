# 동작 원리

[English](how-it-works.md) | **한국어**

1부는 Studio One이 CS18AI와 어떻게 통신하는지, 2부는 SoySauce Link가 그것을 Studio Pro 8에서 어떻게 재현하는지
설명합니다. 내용은 모두 Studio One 7.2.3과 콘솔 사이의 네트워크 트래픽을 관찰하고 실기에서 측정해 얻었습니다.
원본 기록(한국어)은 [protocol-notes.md](protocol-notes.md)에 있습니다.

## 1. Studio One과 CS18AI의 통신

콘솔은 UCNet으로 통신합니다. DAW가 서버이고 콘솔이 클라이언트입니다.

### 디스커버리 (UDP 47809, 브로드캐스트)

- 양쪽이 `DA`로 자신을 알립니다: 이름, 종류, id. DAW는 `Studio One/7.2.3.108761 macOS Arm64`, 종류 `DAW`,
  `<id>.studioapp7`, 호스트 이름을 보냅니다. 헤더 2바이트에는 DAW의 TCP 포트가 들어 있습니다. 콘솔은
  `StudioLive CS18 AI`, 종류 `AUD`로 알립니다.
- `DL`은 "떠난다"는 뜻이며 4번 보냅니다. `NO`는 모두에게 다시 알리라는 질의입니다.
- 콘솔은 Studio One 7.2.3까지의 DAW를 받아들이고, Studio Pro 8의 알림은 무시합니다.
- 사용자가 콘솔에서 DAW를 한 번 고르면 이후에는 콘솔이 스스로 다시 붙습니다. DAW는 재시작해도 같은 id를 씁니다.

### 세션 (TCP)

콘솔이 DAW의 TCP 포트로 접속해 `UM`(자신의 UDP 포트)과 `JM Subscribe`(`clientInternalName`은 `professorx`)를 보내고,
약 1.5초마다 `KA`(keep-alive)를 보냅니다.

모든 프레임은 `"UC" 00 01 | 길이 u16 LE | 종류(ASCII 2자) | 본문`이고, 본문은 방향 표시 4바이트로 시작합니다.

| 종류 | 내용 |
|---|---|
| `JM` | u32 길이 + JSON (`Subscribe`, `SubscriptionReply`, `InvokeCommand`) |
| `ZM` | u32 길이 + zlib JSON (`Synchronize`, `AdviseCommands`, `UpdateTimeContext`) |
| `CK` | `ZM`을 16256바이트로 나눈 조각(offset, 전체 크기, 조각 크기, 데이터) |
| `PV` | 파라미터 경로, NUL, float(값) |
| `PS` | 파라미터 경로, NUL, 문자열 |
| `PE` | 콘솔이 컨트롤을 만지기 시작(`02 00`)·끝냄(`00 00`) |
| `TC`, `BO` | 루프 범위, 이벤트 목록(마커) |

DAW는 `Subscribe`에 명령 목록(`AdviseCommands`, 51개 분류), 시간 정보, `TC`, `BO` 4개, 첫 `Synchronize`, 마지막으로
`SubscriptionReply`를 순서대로 답합니다. 곡을 다 불러온 뒤에는 전체 `Synchronize`를 한 번 더 보냅니다.

### 상태와 조작

`Synchronize`는 DAW의 전체 상태를 하나의 트리로 보낸 것입니다: `transport`, `mixer`(`channel/chN`, `sub/chN`,
`main/ch1`, `listen/ch1`, `input/chN`, `focus`), `controls`(`p0`–`p24`: 콘솔의 노브 16개와 버튼 9개), `surface`(포커스된
플러그인), `document` 등입니다. 스트립마다 `label`, `color`, `volume`, `pan`, `mute`, `solo`, `selected`,
`recordArmed`, `automationMode`, `inserts/slotK`, `sends/slotM` 등이 있고 값은 0–1의 float입니다.

그 뒤에는 바뀐 것만 같은 경로의 `PV`와 `PS`로 양방향에 오갑니다.

- 콘솔에서 DAW로: `PE`로 터치가 시작되고 `PV`가 이어지다가 `PE`로 끝납니다. 예를 들어 페이더는
  `mixer/channel/ch3/volume`입니다. 트랜스포트 키는 `transport/start`, `transport/stop` 등입니다.
- DAW에서 콘솔로: DAW는 **받은 `PV`를 전부 그대로 되돌려 보냅니다**(에코). 모터 페이더가 손이 둔 자리에 머무는 것은 이
  에코 덕분입니다. DAW에서 바뀐 값도 같은 메시지로 갑니다.
- `automationMode`: 0 끔, 0.25 읽기, 0.5 터치, 0.75 래치, 1.0 쓰기.

### 플러그인, 마커, 명령

- 인서트 열기: 콘솔이 `PV …/inserts/slotK/edit = 1`과 `JM InvokeCommand`(`Select Client`)를 보냅니다. DAW는 플러그인을
  열고 `edit = 1`로 답하며, `PS surface/focusDeviceName` 등 `surface/focus*` 값과 `PV surface/focusBypass`를 설정하고
  `controls/pN`의 `title`, `text`, `value`를 채웁니다. 콘솔은 이 값으로 노브 화면을 그립니다.
- 노브는 `PE`/`PV controls/pN/value`, 바이패스는 `PV …/inserts/slotK/bypass`입니다.
- 마커: DAW가 `BO` 이벤트 목록으로 목록을 보내고, 콘솔은 `InvokeCommand`의 `Recall Marker N`,
  `Goto Previous/Next Marker`로 이동을 요청합니다.

### UDP (DAW에서 콘솔로)

DAW는 알림을 보내는 UDP 소켓과 같은 소켓으로 보내고, 헤더의 포트는 TCP 포트와 같습니다.

- `MS`(초당 약 30회): 레벨 미터(이름 `\0\0\0\0`)와 게인 리덕션(`Redu`), 스트립당 값 1개입니다. 리덕션 LED 한 칸은
  1000 = 2 dB입니다.
- `TC`: 재생 중의 곡 위치. `MB`: 활동 플래그.

## 2. SoySauce Link가 Studio Pro 8에서 하는 방법

Studio Pro 8에는 UCNet 지원이 없으므로, 브리지가 DAW 역할을 하고 Studio Pro가 제공하는 컨트롤 서페이스 장치와
MIDI로 번역합니다.

```
CS18AI <-- LAN의 UCNet --> 브리지(cs18bridge.py) <-- 가상 MIDI "CS18AI" --> Studio Pro 장치 "PreSonus > CS18AI"
```

### 콘솔 쪽

`cs18bridge.py`(`fakedaw/fakedaw.py` 위에 만들어짐)는 Studio One 7.2.3과 똑같이 자신을 알리고, Studio One의 순서대로
`Subscribe`에 답하며, Studio Pro가 알려 준 값으로 `Synchronize` 트리를 만들고, 받은 `PV`를 모두 에코합니다. 상태는
하나만 가지고 있습니다. 콘솔의 조작은 Studio Pro로, Studio Pro의 변화는 `PV`/`PS`로 콘솔에 갑니다. 미터는 UDP로
보냅니다.

### Studio Pro 쪽: 전용 장치

`mcu/studiopro-device/make_device.py`가 JavaScript 컨트롤 서페이스 장치(`PreSonus > CS18AI`, 파일 4개를 `User Devices`에
복사)를 만듭니다. 일반 MIDI 컨트롤러 매핑으로는 되지 않아서 다음과 같이 동작합니다.

- **Studio Pro에서 브리지로.** 모든 채널을 한 번에 담는 뱅크를 써서 트랙, FX 채널, 버스가 전체 이름과 함께 한꺼번에
  옵니다. 각 컨트롤은 바뀔 때만 SysEx로 `이름=값`을 보냅니다. 트랙 종류는 종류별로 거른 뱅크로 알아냅니다.
- **브리지에서 Studio Pro로.** 스위치는 MIDI CC(0 또는 127)입니다. 연속 값은 *캐리어*를 거칩니다. 캐리어는 MIDI 채널마다
  하나씩 16개의 장치 파라미터로, 장치가 대상(페이더, 노브)에 연결해 두고 브리지가 피치벤드로 움직입니다. Studio Pro는
  같은 값을 무시하므로 브리지가 이웃 값을 먼저 보냅니다. 동작은 매번 값이 다른 CC로 보냅니다.
- **다시 연결.** 채널이나 플러그인이 바뀌면 인서트 이름과 노브 별칭을 다시 연결해야 합니다. 브리지는 선택이 바뀔 때, 그리고
  인서트가 추가된 것을 알아채도록 1초마다 장치에 새로 고침을 요청합니다.

### 플러그인

포커스된 플러그인은 `Editor` 장치의 `focusDeviceName`으로 읽습니다. 콘솔의 노브 `p0`–`p24`는
`tools/fp16_map.py --cs18ai`가 매핑합니다. 이 도구는 콘솔이 플러그인마다 이미 가진 노브 배치를 Studio Pro의
`UCNET Remote` 서페이스 데이터에서 복사해 `PreSonus CS18AI.surfacedata`로 만듭니다. 슬롯을 열면 장치가 그 인서트에
포커스를 옮겨 파라미터가 노브에 나타나고, 바이패스는 포커스된 플러그인에 적용됩니다. Studio Pro는 인서트 이름을 10자로
자르므로, 브리지는 함께 배포하는 Studio Pro 내장 플러그인 목록(`mcu/builtin-plugins.json`, `tools/make_builtin_plugins.py`로
생성)과 컴퓨터에 설치된 플러그인의 선택 목록에서 전체 이름을 되살립니다.

### Windows

Windows에서는 프로그램이 가상 MIDI 포트를 만들 수 없어서, 사용자가 만든 loopMIDI 포트 두 개를 엽니다:
`CS18AI to DAW`(브리지가 쓰고 Studio Pro가 받음)와 `CS18AI from DAW`(Studio Pro가 보내고 브리지가 읽음). 브리지는
`ctypes`로 WinMM을 통해 이 포트들과 통신하고(`mcu/winmidi.py`), 그 위의 나머지는 macOS와 같습니다. 로그인할 때 사용자의
Run 키로 시작하며, `install.py uninstall`은 종료 파일로 브리지에게 나가라고 요청해서 콘솔에 작별 인사가 가게 합니다.

### 미터

장치가 Studio Pro의 미터 값을 30 ms마다 보내면, 브리지가 dB로, 다시 콘솔의 LED 단계로 바꿉니다(채널 미터는 눈금이
눌려 있고, 메인 미터는 -60에서 +6 dB까지 직선입니다). Studio Pro의 게인 리덕션은 144 dB에 걸친 dB 선형 값이고, 콘솔
값은 dB × 500입니다.

### 두 쪽을 일치시키는 방법

- 콘솔이 방금 움직인 값은 0.6초 동안 Studio Pro의 에코로 덮어쓰지 않습니다.
- 스트립 값은 30 ms 기다렸다가 보내고, 스트립이 더 이상 같은 트랙을 보여 주지 않으면 버립니다. 트랙을 추가, 삭제,
  이동해도 엉뚱한 페이더에 값이 가지 않게 하기 위해서입니다.
- Studio Pro의 스트립 순서는 트랙, FX, 버스, 그다음 출력(마지막이 Main)입니다. 브리지는 이 순서로 트랙이 어디서
  끝나는지 알아냅니다.
- Studio Pro가 곡을 닫거나 종료하면 스트립이 비어 버립니다. 브리지는 미터를 0으로 만들고, 2초 뒤 Studio One처럼 `DL`을
  4번 보내고 연결을 끊습니다.

### Studio One과 다른 점

Touch 모드에서 페이더를 놓으면 Studio One은 값 램프로 약 0.1초 만에 콘솔 페이더를 움직입니다. 브리지는 같은 메시지를
같은 시점에 보내는데도 약 0.8–1.0초 뒤에 움직입니다. 원인은 찾지 못했습니다. 무엇을 배제했는지는
[protocol-notes.md](protocol-notes.md)의 마지막 절에 있습니다.
