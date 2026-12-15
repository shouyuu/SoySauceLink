# CS18AI ↔ DAW (UCNet) 프로토콜 메모

작업 기록입니다(한국어, 시간순). 정리된 설명은 [how-it-works.ko.md](how-it-works.ko.md)와
[how-it-works.md](how-it-works.md)에 있습니다. 앞쪽 절은 초기 조사 기록이라 FaderPort/MCU 방식 등 지금은 쓰지 않는
내용이 섞여 있습니다.

출처: Studio One 7.2.3과 CS18AI 사이의 캡처를 `tools/ucnet_dump.py`로 재조립했고, 이후 항목은 실기 측정입니다.

## 1. 연결 순서

1. **디스커버리 (UDP 47809, 브로드캐스트)**
   - DAW가 `DA`를 보낸다: 이름 `Studio One/7.2.3.108761 macOS Arm64`, 종류 `DAW`, `<id>.studioapp7`, 호스트명.
   - 헤더의 2바이트는 TCP 서버 포트(LE)다.
   - 콘솔도 `DA`를 보낸다: 바이너리 필드 뒤에 `StudioLive CS18 AI`, 종류 `AUD`.
   - CS18AI는 `Studio Pro/8`, `studioapp8`을 무시한다.
   - 같은 호스트에서 두 번째로 알린 DAW는 무시한다(ID가 다르면 되는지는 미확인).
2. **TCP 접속**
   - 콘솔이 DAW의 TCP 포트로 접속한다.
3. **구독**
   - 콘솔 → DAW: `UM` + `JM {"id":"Subscribe","clientName":"StudioLive CS18 AI","clientInternalName":"professorx",...}`
   - DAW → 콘솔: `CK`(AdviseCommands), `ZM UpdateTimeContext`, `TC`, `BO` ×4, `ZM Synchronize`(초기값), `JM {"id":"SubscriptionReply"}`, `ZM Begin/EndProgress`, `ZM Synchronize`(전체 트리), `CK` 등.
4. **유지**
   - 콘솔이 약 1.5초마다 `KA`를 보낸다.
5. **UDP 데이터**
   - 미터(`MS`)와 일부 이벤트(`MB`, `TC`)는 DAW의 UCNET UDP 소켓에서 콘솔의 UDP 포트(53001)로 간다.
   - 보내는 포트는 디스커버리를 보낸 포트와 같아야 한다.
   - 헤더 포트 필드는 TCP 서버 포트와 같아야 한다.
   - 콘솔 → DAW 방향 UDP는 정상 세션에서 0개다.

## 2. TCP 프레이밍

```
"UC" 00 01 | length u16 LE (이 필드 뒤 바이트 수) | type 2바이트 ASCII | body
body = 4바이트 (j\0 m\0 또는 m\0 j\0, 방향 표시로 보임) + payload
```

| type | 내용 |
|---|---|
| `JM` | u32 LE 길이 + JSON |
| `ZM` | 헤더 + zlib JSON (`x^`로 시작) |
| `CK` | ZM을 조각낸 것. payload: `00 00` `ZM` offset(u32) total(u32) size(u32) data. offset 순으로 붙여서 zlib 해제 |
| `PV` | 경로\0 + 값. 예: `document/active` + float |
| `PS` | 경로\0 + 문자열값. 예: `mixer/focus/path` → `mixer/channel/ch2` |
| `PE` | 콘솔 → DAW 파라미터 편집(노브·페이더 조작). 형식은 추가 캡처로 확인 필요 |
| `KA` | keep-alive |
| `UM` | UDP 매핑(콘솔의 UDP 포트 정보) |
| `TC`, `BO` | 이벤트/타임코드 계열. 미해독 |

## 3. Synchronize 객체 트리 (DAW 상태 전체)

```
/ values:_channelColors
  transport   start stop record returnToZero fastForward rewind loop punch preroll precount tempo timeSignatureNum/Denom
  metronome   clickOn precountDisplay
  recordpanel recordMode loopRecordMode inputQuantize recordLayersEnabled
  mixer       anySolo anyMute
    focus     path
    input/chN, channel/chN, sub/chN, main/ch1, listen/ch1
      values: type input output label number color iconid selected edit macroEdit
              volume pan stereo clip mute solo monitor recordArmed automationMode identity
              hardwarePath isMixFxInput mixFxColor editGroup isGrouped groupColor
              speakerSetup speakerFormat meterFormat
      children: inserts sends cuemix inputfx hardware mixfx (종류마다 다름)
  cuemixrouter output1..8 label
  hardwaremixer global(mono dim mute talk), input
  controls    c0..c27, p0..p24 → value text title   ← p0..p24가 CS18AI 노브 16개 + 버튼 9개
  surface     focusDeviceName focusBypass focusPresetName ...
  document    active title type
  options     colorizeChannels channelColors hostApp*
  recorddiskspace, show
```

- 값은 대부분 0..1 정규화 float이다. 예: `volume` 0.76, `pan` 0.5, `mute` 1.0.
- 색은 ARGB 정수다.
- 단독 드라이버는 이 트리를 직접 만들어 `Synchronize`로 보내고, 변경분은 `PV`/`PS`로 보내면 된다.

## 4. 조작 메시지 (캡처 `s1-7-ops.pcap`, Studio One 7.2.3)

### 콘솔 → DAW
- `PE` path\0 + u16: 터치 시작 `02 00`, 끝 `00 00`. 보통 조작 하나에 한 쌍이지만, 페이더는 두 쌍이 겹쳐 오고
  두 번째 끝이 약 1초 뒤에 올 때가 있다(2026-12-15 실기, 순정 Studio One 7 캡처에도 같은 형태).
- `PV` path\0 + `00 00` + float32 LE: 값. 페이더는 움직이는 동안 연속으로 보낸다.

확인된 경로(정규화 0..1):

| 조작 | 경로 |
|---|---|
| 페이더 | `mixer/channel/chN/volume`, `mixer/main/ch1/volume` |
| 뮤트 | `mixer/channel/chN/mute` (1.0/0.0) |
| 솔로 | `mixer/channel/chN/solo` |
| 선택 | `mixer/channel/chN/selected` |
| 팬 | `mixer/channel/chN/pan` (0.5 = 센터) |
| 트랜스포트 | `transport/start`, `transport/stop` (누를 때 1.0) |

- 노브 레이어(`controls/p*`)는 이번 캡처에 없다. 다음 캡처에서 확인한다.
- 뱅크 이동 메시지도 없었다. 트랙이 3개뿐이어서일 수 있다.

### DAW → 콘솔
- 같은 `PV`/`PS` 형식으로 상태를 되돌려 보낸다. 콘솔 조작에 대한 에코와 DAW 쪽 변경이 둘 다 이 형식이다.
- 파생값도 같이 보낸다: `mixer/anyMute`, `mixer/anySolo`, `mixer/sub/chN/solo`, `mixer/main/ch1/mute|solo`, `…/clip`, `recorddiskspace/remainingPercent`.
- 트랜스포트 상태: `transport/start`·`transport/stop`이 상태값(1/0)으로 바뀐다.
- `PS mixer/channel/ch1/label`(이름 변경)의 문자열 인코딩은 추가 확인이 필요하다.
- `PS mixer/focus/path`: 선택된 채널 경로.

### UDP (DAW → 콘솔 53001)

| type | 설명 |
|---|---|
| `MS` | 미터. 약 30Hz, 187바이트. 헤더 포트 = DAW TCP 포트. body: `j\0 i\0` + 6바이트 + u16 개수(0x44 = 68) + u16 LE 값 68개. 무음 값은 `0x8ba2`. 채널 순서와 dB 매핑은 미확인 |
| `TC` | 재생 위치(타임코드)로 추정. 재생 중 연속 전송 |
| `MB` | `Actv` + 바이트열. 미터 뱅크나 활성 상태로 추정 |

## 5. 단독 드라이버 구현 가능성

가능하다. 필요한 부분과 난이도:

| 부분 | 난이도 | 비고 |
|---|---|---|
| 디스커버리 + TCP 서버 + 프레이밍 | 낮음 | 브리지에 이미 일부 구현돼 있음 |
| Subscribe 응답, Synchronize 트리 생성 | 중간 | 캡처된 트리를 골격으로 채널 수만큼 생성. `AdviseCommands`는 생략 가능한지 확인 필요 |
| 콘솔 조작 수신 (`PE`/`PV`) | 낮음 | 경로 → MIDI 매핑 |
| 상태 송신 (`PV`/`PS`) | 낮음 | MIDI → 경로 |
| 미터 `MS` | 중간 | 값 스케일, 채널 순서 해독 필요 |
| DAW 연동 (Mackie Control, 가상 MIDI) | 중간 | CoreMIDI 가상 포트 2개(in/out). MCU는 8채널 뱅크라 16채널은 MCU+확장(XT) 2대로 흉내 |

MCU로 옮길 수 없거나 제한되는 것:
- 채널 색
- 이름 7자 제한
- 플러그인 파라미터 매핑(노브 레이어)은 MCU V-Pot 할당 수준으로 축소
- 콘솔 쪽 하드웨어 믹서 경로(`input`, `hardware`)는 무시

미확인 위험:
- 같은 호스트에서 두 번째 DAW로 알릴 때 콘솔이 무시하는 문제. Studio Pro를 같이 켜 두면 생긴다. 단독 드라이버도 랜 포트 2개가 필요할 수 있다.
- 콘솔이 Synchronize 트리의 일부(예: `AdviseCommands`, `hardware` 노드)가 없으면 거부하는지 여부.

## 6. 서드파티 플러그인 노브 매핑 (Studio Pro surface data)

- CS18AI Fat Channel 노브 순서(콘솔 인쇄 기준): p0 Preamp, p1 HPF, p2–p5 Gate(Threshold, Range, Attack, Release), p6–p10 Comp(Threshold, Ratio, Attack, Release, Gain), p11 Limiter Threshold, p12–p15 EQ(Low, Low-Mid, High-Mid, High). p16–p24는 버튼이다.
- 노브가 p*로 동작하는 것은 콘솔이 플러그인 조작 모드(터치스크린 FX → Inserts → 플러그인 선택)일 때뿐이다. 믹서 모드에서 Preamp 노브는 선택 채널 팬을 움직인다.
- Control Link 학습: 플러그인 창 헤더 톱니 → Control Link 줄. 장치를 `UCNET Remote`로 선택하고, 플러그인 파라미터와 콘솔 노브를 하나씩 만진 뒤 ◀로 할당한다.
- 저장 위치: `~/Library/Application Support/Fender/Studio Pro 8/Surface Data[1]/PreSonus UCNET Remote.surfacedata`. Studio Pro를 종료할 때 기록된다.
- 형식(실측, bx_digital V3, VST3):
  ```
  <SurfaceDeviceAssignment deviceID="{56535462-7864-3362-785F-646967697461}" friendlyName="bx_digital V3">
    <Association key="p0.value" value="{56535462-7864-3362-785F-646967697461}/vstp1198410094"/>
  ```
  - deviceID = VST3 클래스 ID(이 플러그인은 VST2 호환 ID `VST` + `bxd3` + 이름 앞부분)
  - 파라미터 = `vstp` + VST3 ParamID(부호 없는 32비트 정수, 10진수)
- 자동 매핑기에 필요한 것: 설치된 VST3 플러그인마다 클래스 ID와 파라미터 목록(ParamID, 이름)을 뽑는 스캐너. 그런 다음 이름으로 위 노브 역할에 배정해 이 형식으로 써 넣는다. AU 플러그인의 형식은 미확인이다.

## 7. VST3 전체 스캔과 자동 매핑 초안 (2026-12-13)

- `tools/vst3scan`: 번들 하나를 호스트처럼 로드한다(컴포넌트·컨트롤러 연결, setupProcessing, setActive, 컴포넌트 상태 전달). 그 뒤 클래스 ID와 파라미터를 JSON으로 출력한다. 연결과 활성화를 하기 전에는 1027개 중 615개(UAD, iZotope, IK 등)가 파라미터 0개였다.
- `tools/scan_all.py`: 번들 998개, 클래스 1026개, 파라미터 약 110만 개. 실패 31개 = Intel 전용 15개 + 무출력·크래시 16개(Flux 계열 11개, Newfangled EQuivocate, Spire, WaveLab, UAD Fender 55, UAD AKG BX 20).
- `tools/automap.py`: 이름 기반 역할 배정 초안. 읽기 전용·숨김·on/off(step 1) 파라미터는 제외한다. 이름에서 기호와 접두어(`EQ Band`, `Band`, `Comp`)를 정리한 뒤 비교한다.
  - 예: Pro-C 2 6개, Pro-G 7개, Pro-Q 3 5개, UAD 1176AE 5개, UAD SSL E Channel Strip 9개.
- 개선할 점:
  - 붙여 쓴 약어 분리 (UAD bx: `InGain`, `HP1Frq`, `LF1Gain` → 0개로 나옴)
  - 빈티지 장비 고유 이름 (Pultec `Low Boost`/`Atten` 등)
  - 종류 판별 (Pro-G가 gate가 아니라 comp로 분류됨)
  - 플러그인별 수동 보정표
- 실기 검증(2026-12-13): `apply_map.py`로 Pro-C 2, Pro-G, Pro-Q 3, UAD SSL E Channel Strip, bx_digital V3에 매핑 29개를 써 넣었다. 콘솔 플러그인 모드에서 할당된 노브가 모두 정상 동작했다.

## 8. 인계 메모 2–4/4 (다른 세션의 cap7 분석, 2026-12-14)

전체 문서: https://claude.ai/artifact/MdAadL95Z9avqTnthZXLGL (8장이 DAW → CS18)

### 프레이밍 (보정)
```
"UC" 00 01 | LE16 x | type(2) | from(2) | to(2) | payload
```
- TCP: x = 뒤따르는 길이
- UDP: x = DAW의 TCP 대기 포트. 값이 틀리면 CS18이 버린다(브리지의 rewrite_port와 같은 이유).
- 태그: DAW `j\0`, CS18 `m\0`

### 디스커버리 (UDP 47809 브로드캐스트)
- `DA` = 여기 있음 + TCP 포트 (이름\0 DAW\0 앱ID\0 호스트\0)
- `DL` = 떠남 (4번 보냄)
- `NO` = 시작 시 질의
- 펌웨어는 Studio One 7까지만 받아들인다. 브리지가 `Studio One/7.2.3… / studioapp7`로 알리는 이유다.

### CS18 → DAW
- CS18AI는 항상 TCP 클라이언트다.
- 보내는 것: `UM`(자기 UDP 포트 LE16), `JM Subscribe`(`clientInternalName` = `professorx`), `KA`(약 1.5초 간격), `PE`(터치 on/off), `PV`(경로 + float32 LE)

### DAW → CS18
- UDP로 CS18 포트에 보내는 것: `MS` 미터(스케일 미상), `MB` 활동, `TC`
- `ZM` = LE32 압축 길이 + zlib JSON. 16256바이트를 넘으면 `CK` 조각으로 나눈다:
  ```
  00 00 "ZM" | LE32 offset | LE32 total | LE32 조각 길이 | data
  ```
- Subscribe 이후 순서:
  1. `AdviseCommands` (51개 카테고리, 약 178KB)
  2. `ZM UpdateTimeContext`
  3. `TC` (LpSt/LpEn 루프)
  4. `BO` ×4 (EvDL: Mark/Arng/Chrd/Lyrc)
  5. `ZM Synchronize`
  6. `JM SubscriptionReply` (맨 마지막)
  - 곡을 불러온 뒤 `Synchronize`를 한 번 더 보내고, 이후 `PS`/`PV`로 갱신한다.
- DAW는 받은 `PV`를 전부 되돌려 보낸다(에코). 모터 페이더가 제자리에 머무는 건 이 에코 때문이다.
- 미확인: 미터 스케일, `SynchronizePart`(부분 갱신)

### 캡처 팁
- 일반 `en0`에서 tcpdump를 돌리면 나가는 패킷이 모두 빠진다. `-i pktap,en0`을 쓴다.

### fakedaw 시제품 (`fakedaw/`)
- `fakedaw.py`(표준 라이브러리만 쓰는 Python)가 S1 7.2.3으로 알린다.
- 가짜 채널 8개(Kick, Snare, Bass, Gtr L, Gtr R, Vox, Pad, FX)로 Subscribe에 응답하고, `PV`를 에코한다.
- 옵션: `--wiggle`, `--channels`, `--muted`, `--soloed`, `--bind IP`, `--meters`, `--advise`, `--full-hex`
- Ctrl+C로 끄면 `DL`을 4번 보낸다.
- `test_replay.py`: cap7을 127.0.0.1에서 재생하는 검사 47개가 통과했다. 실기에서는 아직 안 돌렸다.
- 실행 전에 Studio One, Studio Pro, CS18AI Bridge를 모두 끈다. 켜 두면 CS18이 그쪽에 붙는다.
- 확인할 것: 이름·색 표시, 페이더가 제자리를 지키는지, 뮤트·솔로 LED

### 다음 계획
1. fakedaw 실기 테스트
2. UCNet → MCU/HUI 가상 MIDI 브리지 (단독 드라이버)
3. UART 콘솔, NOR 덤프

### fakedaw 실기 테스트 결과 (2026-12-14)
- CS18AI가 콘솔 부팅 후 약 2분 뒤 fakedaw에 자동으로 접속했다. 접속 대상을 따로 고르지 않았다.
- 이번 세션에서 콘솔 태그는 `m\0`이 아니라 `l\0`였다. 고정값으로 두지 말고, 받은 태그를 그대로 쓴다.
- 색: 채널 스트립에 파랑·노랑이 번갈아 표시됐다(가짜 팔레트 인덱스 그대로).
- 모터 페이더: `--wiggle` 값을 따라 움직였다. 손으로 잡으면 멈추고, 놓으면 다시 따라간다(PE touch 처리 정상).
- 뮤트·솔로: LED가 켜지고 꺼졌다. 콘솔은 `PE on` → `PV` → `PE off` 순서로 보낸다.
- 채널 선택: `mixer/channel/chN/selected`를 PE/PV로 보낸다.
- 종료: Ctrl+C로 DL을 보낸 뒤 콘솔이 바로 연결을 끊었다.
- 채널 이름: 스크리블 스트립에 8개 모두 표시됐다.
- PE 바이트 형식(실측): `path\0` 바로 뒤에 `02 00`(터치) 또는 `00 00`(놓음)이 온다. PV와 달리 `00 00` 구분자가 없다.

## 9. MCU 브리지 (`mcu/`, 2026-12-14)
- `mcu/cs18mcu.py`: fakedaw를 상속해서 UCNet 쪽을 그대로 쓰고, CoreMIDI 가상 포트 `CS18AI MCU`, `CS18AI MCU XT`로 Mackie Control을 흉내 낸다.
- `mcu/coremidi.py`: ctypes로 만든 CoreMIDI 래퍼(가상 소스·대상, SysEx 재조립)
- Studio One 7 캡처에서 콘솔이 보내는 경로: `mixer/channel/chN/{volume,pan,mute,solo,selected}`, `mixer/main/ch1/volume`, `transport/{start,stop}`. `selected`는 콘솔이 새 채널 1만 보내고, 이전 채널 0은 DAW가 보낸다(같은 버튼을 다시 누르면 콘솔이 0을 보낸다).
- 루프백 검사 24개 통과. 실기와 DAW 테스트는 아직 안 했다.

## 10. FaderPort 16 모드 실기 결과 (2026-12-14, Studio Pro 8)
- Mackie Control + XT로는 Studio Pro에서 XT 배치 위치를 정할 수 없었다(XT가 1–8에 겹침). 그래서 Studio Pro 내장 FaderPort 16 드라이버 프로토콜로 바꿨다.
- 확인된 것: 16채널 이름·페이더·뮤트·솔로·선택, 트랙 색, 팬 노브, FF/RW 길게 누르기, 정지(멈춘 상태에서 누르면 처음으로)
- 콘솔 색 값 형식은 `0xAABBGGRR`(빨강이 하위 바이트)다. Studio One 팔레트에서 가장 가까운 색으로 맞춰 보낸다.
- 콘솔은 정지를 누를 때마다 `transport/stop` 값을 1, 0으로 번갈아 보낸다. 값과 상관없이 한 번 누름으로 처리한다.
- FF/RW는 PE 터치 on/off 동안 누르고 있는 것으로 보낸다.
- 남은 것: 17번 이후(레이어 A–D), 리턴·믹스 마스터·그룹 마스터 레이어, 마스터 페이더, 레벨 미터

## 11. 콘솔 레이어 버튼 조사 (fakedaw --probe, 2026-12-14)
- 64채널(일반 트랙 50, 신스 4, FX 4, 버스 4, VCA 2) + 출력 4개를 보냈다.
- 레이어 A–D: `mixer/channel`에서 `AudioEffect`(FX)와 `AudioGroup`(버스)를 뺀 채널을 순서대로 보여 준다. 채널 번호 표시는 원래 번호(ch53 = VCA1)를 쓴다.
- 리턴 / 믹스 마스터 / 그룹 마스터: 각각 4개씩 보였다. FX 4, 출력(`sub`) 4, 버스 4로 추정한다(이름 확인 필요).
- 레이어를 바꿀 때 콘솔은 DAW로 아무것도 보내지 않는다. 레이어 전환은 콘솔 안에서만 일어난다.
- 호스트 이름이 바뀌면 콘솔이 자동으로 접속하지 않는다. 콘솔에서 DAW를 직접 골라야 한다.
- 브리지 대응: FP16 모드에서 64채널을 콘솔에 알리고, DAW 뱅크(16트랙 단위)를 시작할 때 한 번 훑어 사본을 채운다. 콘솔이 현재 뱅크 밖의 채널을 건드리면 그 뱅크로 DAW를 옮긴 뒤 메시지를 보낸다. FaderPort의 F4(뱅크 모드) + Next/Prev를 쓰고, 화면 1줄(트랙 번호)로 실제 뱅크를 확인한다.

## 12. 레이어별 구성 (Studio One 7 순정 연결의 캡처 + 콘솔 사진, 2026-12-14)
캡처: `captures/s1-7-layers.pcap`

| 콘솔 레이어 | 트리에서 가져오는 것 | 확인 |
|---|---|---|
| A–D | `mixer/channel` 중 `AudioGroup`, `AudioEffect`가 아닌 것 | probe 실기 |
| 그룹 마스터 | `mixer/channel` 중 `type = AudioGroup` (버스) | 사진 10개와 캡처 10개 일치 |
| 믹스 마스터 | `mixer/sub` (Main을 뺀 출력) | 사진 5개와 캡처 5개 일치 |
| 리턴 | `mixer/channel` 중 `type = AudioEffect` | probe 결과로 추정(이 프로젝트에는 FX 채널이 없음) |

- 어느 사진이 어느 버튼인지는 내용으로 판단했다(버스 = 그룹 마스터, 출력 = 믹스 마스터).
- 화면의 숫자는 `values.number × 10000`이다. 버스는 트랙 사이에 섞여 원래 번호를 유지한다.
- 출력 번호는 3부터 시작한다(Main = 1, Listen Bus = 2).

## 13. FP16 브리지의 레이어 구현 (2026-12-14, 실기 확인 전)
- 시작할 때 All → Bus → FX → Output 뱅크를 훑어 `mixer/channel`(종류 포함), `mixer/sub`, `mixer/main`을 만든다.
- All 뱅크는 채널 뒤에 Main, Listen Bus가 붙는다. 채널 번호가 다시 작아지는 지점으로 구분한다.
- Studio Pro는 마지막 페이지를 끝에 맞춰 당긴다(항목 43개 → 시작 위치 0, 16, 27). 시작 위치는 첫 스트립의 이름·번호로 찾는다.
- 콘솔이 DAW로 보내는 것 중 추가로 확인한 것(캡처 `s1-7-layers.pcap`): `mixer/main/ch1/selected`, `transport/returnToZero`, `InvokeCommand` (Marker: Goto Previous/Next Marker).
- 캡처 동안 마스터 레이어의 페이더는 만지지 않았다. `mixer/sub/...` 경로는 트리 구조에서 추정한 것이다.
- 실기에서 확인할 가정: 빈 스트립에는 빈 글자가 온다, 뱅크 전환과 F4·F8·Shift LED가 가짜 테스트와 같게 동작한다.

## 14. FP16 브리지 첫 실기 시험 (2026-12-14)
- 시작 직후 읽은 구성: 채널 41(버스 10, FX 0), 출력 5. 곡과 일치한다. 곡을 열기 전의 첫 읽기는 0채널이었고 자동으로 다시 읽었다.
- 콘솔의 Select 버튼은 녹음 대기 모드일 때 `selected` 대신 `recordArmed`를 보낸다(로그: PE/PV `mixer/channel/chN/recordArmed`).
- 페이더를 터치하면 Studio Pro가 스트립 1줄(번호)에 `Volume`을 쓴다. 번호로 읽으면 트랙 목록이 바뀐 것으로 오판하므로, 1줄은 숫자나 빈 글자만 받는다.
- FaderPort ARM 모드: 노트 0x00(버튼과 LED). 켜진 동안 Select 버튼과 LED는 녹음 대기를 뜻하고 색은 빨강이 된다. Shift + ARM은 전체 암이다. 드라이버 XML 기준이며 실기 확인 전이다.
- 순정 연결의 트리에서 출력·Main·Listen의 `pan`은 0.0이고 `states`에 `pan`이 있다. 버스의 `pan`은 0.5이고 `states`에 없다.
- Output 뱅크의 값 막대는 팬이 아니다(모드 0x02 fill, 2줄에 `0.0 dB`). 출력 팬은 읽지도 보내지도 않는다.
- Studio Pro에서 선택을 바꾸면 16스트립 밖의 이전 선택은 알림이 없으므로 브리지가 `selected = 0`을 보낸다.
- Select가 여러 개 켜지던 원인: 콘솔에서 누른 경우에도 이전 선택의 `selected = 0`을 DAW 쪽에서 보내야 하는데 브리지가 보내지 않았다. 녹음 대기 모드와는 관계없다. 순정 순서(`PS mixer/focus/path` → `PV` 새 채널 1 → `PV` 이전 채널 0, 캡처 `s1-7-layers.pcap`, `s1-7-ops.pcap`)대로 보내도록 고쳤다.
- 2026-12-14 실기 확인: 셀렉트 수정 정상 동작.

## 15. 인서트·마커 표시 사전 조사 (2026-12-14, 구현 전)
- 순정 Synchronize 트리: `mixer/channel/chN/inserts` 값 `count`(개수 × 0.001), `bypassAll`. 자식 `slot1`…의 값 `deviceName`, `edit`, `bypass`, `dsplink`, `states {dsplink}`.
- 마커: DAW → 콘솔 `BO`. `EvDL` + u32 길이 + `01 00` + `Mark\0` + 패딩 + u32 개수, 이후 항목마다 4글자 종류(`MSta`, `Mark`, `MEnd`) + 0 8바이트 + double 2개(위치, 초로 추정) + 이름\0. `s1-7-layers.pcap`에 12개(Start, #2–#11, End)가 있다.
- 콘솔에서 인서트·플러그인 조작 시의 메시지는 기존 캡처에 없다. 순정 연결에서 새로 캡처해야 한다.
- FaderPort 16 플러그인 모드(`FP16Component.js`): 개요 화면은 포커스 채널의 인서트 이름을 스트립 1줄에 표시하고, Select를 누르면 편집 화면(파라미터 이름·값, 페이더 = 파라미터)으로 들어간다. 플러그인 버튼은 노트 0x2B.
- 제약: 표시 글자 수가 최대 10자(큰 글꼴 6자)라 이름이 잘린다(`getMaxTextLength`). FaderPort 드라이버는 마커 이름을 보내지 않는다.

## 16. 인서트·마커 조작 메시지 (2026-12-14, 순정 캡처 `s1-7-plugins.pcap`)
- 플러그인 열기: 콘솔 → `PV mixer/{channel,main}/chN/inserts/slotK/edit = 1` + `JM InvokeCommand`(`url` = 슬롯 경로, `commandCategory` = `Select Client`).
- DAW 응답: `PV …/edit = 1`(이전 슬롯은 0), `PS surface/{focusDeviceName,focusDeviceFolder,focusPresetName,focusComponentPath,focusComponentClass}`, `PV surface/{focusBypass,focusAutomationMode}`, `controls/p*`·`controls/c*`의 `title`/`text`/`value`.
- 노브: 콘솔 → `PE`/`PV controls/pN/value`. 바이패스: `PV …/inserts/slotK/bypass`.
- 마커: 콘솔 → `JM InvokeCommand` `Recall Marker N`, `Goto Previous/Next Marker`. 목록은 DAW의 `BO EvDL…Mark`.
- Studio Pro에서 다른 채널을 선택하면 DAW가 새 채널 첫 슬롯의 `edit = 1`과 `surface/focus*`를 함께 보낸다. 콘솔에서 Select를 누른 경우에도 같은 묶음을 보내면 플러그인 화면이 따라갈 것으로 보인다(추정, 확인 필요).
- `mcu/probe_fp16_plug.py`: FaderPort 16 플러그인 모드의 화면 글자를 확인하는 시험 스크립트(가상 포트 `CS18AI FP16 Plug`).

- 실기 관찰(사진): 플러그인을 고르면 채널 스트립 N의 작은 화면 아래에 `controls/p(N-1)/title`이 표시된다(Pro-Q 4: 스트립 3–12 = p2–p11, 캡처의 title과 일치). 콘솔이 스스로 그리므로 `controls/p*`를 보내면 재현된다.

- 순정 연결에서 다른 슬롯을 열면 DAW가 이전 슬롯에 `edit = 0`을 보내고, 콘솔은 그 이전 슬롯에 `InvokeCommand Select Client`를 다시 보낸다. Studio Pro가 이를 따라 포커스가 이전 플러그인으로 되돌아간다(캡처 15:21:29, 15:23:47). 브리지는 `Select Client`를 무시한다.
- 순정 연결에서 콘솔 화면이 선택을 따라가는지는 확인하지 못했다.

## 17. FaderPort 16 플러그인 모드 시험 결과 (2026-12-14, `mcu/probe_fp16_plug.py`)
- Studio Pro는 두 번째 FaderPort 16(`CS18AI FP16 Plug`)을 받아들이고, 포트를 다시 만들면 바로 다시 붙는다.
- 채널 전환: Pan 버튼(0x2A, 믹서 모드) → Select → 플러그인 버튼(0x2B) = 그 채널의 인서트 개요.
- 개요: 스트립 0줄 = 채널 이름, 1줄 = 인서트 이름(최대 10자, 모음을 줄인 약어). Select = 플러그인 창을 열고 편집 화면으로 간다.
- 편집 화면: 1줄 = 버튼 파라미터 이름, 2줄 = 페이더 파라미터 이름, 3줄 = 값, 페이더 위치 = 정규화 값, 스트립 16의 0줄 = `Page n/8`.
- 매핑이 없는 플러그인은 편집 화면이 비어 있다. `tools/fp16_map.py`로 UCNET 노브 배치(p0–p24)를 FaderPort 16 매핑(fader[0–15], selectButton[0–8])으로 복사한다. 실제 적용 확인 전이다.

## 18. 플러그인 구현 (2026-12-14, `mcu/fp16plug.py`, 콘솔 실기 확인 전)
- `tools/fp16_map.py`를 실제 설정에 적용했다(675개 플러그인, 배정 2808개). Pro-DS에서 노브 1·2·7·11 자리에 파라미터가 표시되는 것을 확인했다. UCNET 매핑이 없는 플러그인(Chorus JUN-6)은 편집 화면이 빈다.
- 바이패스 = 편집 화면의 노트 0x03(버튼·LED). 편집 화면은 Studio Pro에서 포커스된 플러그인 창을 따른다.
- 실제 Studio Pro에서 개요 읽기, 인서트 열기, 개요 복귀를 확인했다.

## 19. 마커 구현 (2026-12-14, `mcu/songmarkers.py`, 콘솔 실기 확인 전)
- `.song`은 zip이다. `Song/song.xml`의 `MarkerEvent`(`markerType` 2 = Start, 3 = End, 그 외 일반, `timeFormat` 2 = 박 단위 `start`, 이름이 없으면 `#순번`)와 `TempoMapSegment`(`tempo` = 박당 초)를 읽는다.
- 생성한 `BO EvDL…Mark`가 순정 캡처(400바이트, 12개)와 바이트 단위로 같다.
- 열린 곡은 `RecentDocuments.settings`의 곡 중 `Devices/audiomixer.xml` 트랙 이름이 가장 잘 맞는 것으로 고른다.
- `Recall Marker N`은 처음으로 이동 후 마커 모드(F8)의 Next를 반복해 흉내 낸다. Studio Pro의 Next가 Start·End 마커에도 멈추는지는 실기 확인 필요.
- `TempoMapSegment`의 `start`·`end` 단위는 확인하지 못했다(템포가 바뀌는 곡이 최근 목록에 없음). 마커 시각 계산은 템포가 일정한 곡 기준이다.
- 실행 중이던 브리지의 실제 스트립 이름 41개가 모두 곡의 트랙 이름과 맞았다(점수 1.00, 다른 곡 0.23 이하).
- 2026-12-14 실기: 마커 목록 표시와 이동 동작 확인. 처음으로 간 뒤 Next를 반복하는 방식은 재생 위치가 눈에 띄게 움직여, `Recall Marker N` 명령을 묶은 XML 전용 장치(`mcu/studiopro-device/Markers/`, 노트 n = 마커 n+1)를 만들었다. Studio Pro는 사용자 장치 폴더의 XML 장치를 읽었고, 실기에서 마커로 바로 이동하는 것을 확인했다.

## 20. 전용 장치 `PreSonus CS18AI` (2026-12-14, Studio Pro 8.2 실측)
파일: `mcu/studiopro-device/make_device.py`(생성기) → `surface/`, Studio Pro `User Devices`에 복사. 브리지는 `mcu/cs18bridge.py`, 노브 매핑은 `tools/fp16_map.py --cs18ai`(`PreSonus CS18AI.surfacedata`, 키 `p0`–`p24`).

- 사용자 장치 폴더의 `JSControlSurfaceDevice`가 읽힌다. SDK는 `PlugIns/musicdevices.bundle/Contents/Resources/sdk/`.
- `PlacementBank target="RemoteAllBank" pagesize="128"`로 전 채널이 한 번에 온다. 이름은 잘리지 않는다. 연결 직후 1초 안에 전체가 온다.
- 채널 타입: `getProperty(kChannelType)`는 비어 있었다. `selectBank("Type:AudioGroup" 등)`을 건 뱅크를 따로 두어 판별한다.
- DAW → 브리지: 조작 항목마다 `이름=값`을 SysEx로 보낸다(UTF-16 코드 단위당 7비트 3바이트). 바뀐 값만 온다.
- 브리지 → DAW:
  - 스위치: CC 0/127 (채널 = 종류, 번호 = 스트립). 동작: CC 127, 0.
  - 노트는 MIDI 채널 1 정의만 맞는다. `Invoke`의 괄호 인자는 전달되지 않는다.
  - NRPN은 값이 0–1로 환산되지 않아 못 쓴다. SysEx는 파라미터에 닿지 않는다.
  - 연속값: 캐리어 파라미터 별칭을 대상에 연결한 뒤 피치벤드(채널 16)를 보낸다. 같은 값은 무시되므로 이웃 값을 먼저 보낸다.
- 인서트 이름과 노브 별칭은 채널·플러그인이 바뀐 뒤 다시 연결해야 값이 온다(`refresh` 동작).
- 노브: `GenericMapping`의 Strip 이름이 실제 조작 항목 이름(`p0`…)이어야 매핑이 붙는다. 포커스된 플러그인 창을 따른다.
- 미확인(실기): 노브 쓰기와 값 되받기, 바이패스, 페이더 터치, 마커·트랜스포트 CC, 브리지만 재시작했을 때의 전체 재전송.

- 2026-12-14 17:15 실기: 동작을 CC 127 직후 0으로 보내면 Studio Pro가 놓쳤다(새로고침이 실행되지 않아 인서트 목록이 비었고, 여러 페이더가 엉뚱한 대상으로 갔다). 동작은 값이 매번 다른 CC 하나로 보내고, 캐리어 16개(MIDI 채널별)를 손가락마다 하나씩 배정한다.
- Select는 콘솔의 녹음 대기 모드와 관계없이 선택으로 처리하고, 콘솔의 녹음 대기 불도 선택 상태를 따른다(`--console-arm`으로 되돌림).
- 2026-12-14 17:27 실기: 콘솔 조작이 전부 안 먹었다. 동작 파라미터를 `addParam`(켬/끔)으로 만들어 CC에 실은 번호가 0/1로 뭉개졌다. `addFloat`로 고치고 `studiopro-device/test_component.js`(파라미터 타입을 흉내 내는 검사)를 추가했다.
- 2026-12-14 17:33 콘솔에서 페이더·노브가 전부 안 먹은 원인: 생성기 편집 실수로 캐리어·터치 입력 32개가 장치 파일에서 빠졌다. 가짜 장치 검사는 XML을 읽지 않아 통과했다. `studiopro-device/test_surface.py`(브리지가 보내는 메시지마다 입력 항목이 있는지 검사)를 추가했다. 장치 파일을 바꾸면 이 검사와 `test_component.js`를 함께 돌린다.
- 2026-12-14 17:40 바이패스: 슬롯을 열지 않고 끄는 방법(`setParamValue`)은 동작하지 않는다. 포커스 플러그인 바이패스만 된다. 다른 슬롯은 콘솔 화면을 바꾸지 않고 DAW 포커스만 옮겼다 돌아온다. 창이 뜨기 전에 보내면 이전 플러그인이 바이패스되므로, 노브 이름이 바뀐 것을 확인한 뒤 보낸다(실측 6/6, 약 1.0초. 열린 슬롯은 0.03초). 고정 대기 0.45초 이하는 오작동했다. 콘솔은 DAW의 `edit = 0`에 반응해 이전 슬롯을 다시 열 수 있어, 새 슬롯 `edit = 1`을 먼저 보내고 0.7초 안의 되열기는 무시한다.
- 2026-12-14 17:55 플러그인 열기 지연: 고정 대기 0.7초에 요청이 줄을 서서 최대 12초였다. 콘솔에는 즉시 응답하고 DAW는 별도 스레드가 마지막 요청만 따라간다(실측 0.16–0.31초). 노브 이름·값이 바뀐 것을 확인하기 전에는 노브를 비우고 조작을 막는다.
- 동작 CC는 Studio Pro가 직전 값을 기억한다. 브리지를 새로 켠 뒤 첫 값이 같으면 무시되므로, 처음 쓰는 번호는 다른 값을 먼저 보낸다.
- 2026-12-14 18:15 바이패스 탭: 스레드마다 처리하니 줄이 생기고 늦은 결과가 콘솔 불을 되돌렸다. 플러그인 스레드 하나가 열기와 바이패스를 순서대로 처리하고, 슬롯마다 마지막 탭만 반영한다. 다른 슬롯에 간 뒤 2초 동안 머문다(그동안 노브 입력은 막고, 건드리면 바로 복귀). 실측: 열린 슬롯 0.04초, 다른 슬롯 첫 탭 0.28초, 이어지는 탭 0.05초. 콘솔은 인서트의 첫 터치를 선택(`edit`)으로, 다음 터치를 바이패스로 보낸다.
- 2026-12-14 18:34 시험용 장치 정리: External Devices의 FaderPort 16 두 개와 `CS18AI Markers`, 사용자 장치 파일, 앱의 `devices/CS18AI`, 관련 매핑 파일을 지우고 FaderPort 매핑을 원복했다(`fp16_map.py --restore`). 지운 파일은 `backups/removed-20261214-183418/`에 있다. FaderPort 방식(`cs18mcu.py`)을 다시 쓰려면 장치를 새로 추가해야 한다.

## 21. 레벨 미터 (2026-12-14)
- 콘솔 `MS` 본문: 이름 4바이트(`\0\0\0\0` = 레벨, `Redu` = 리덕션), 0 2바이트, u16 개수, u16 값, u8 구간 수, 구간마다 (u16 번호, u16 시작, u16 개수). 구간 0 = 하드웨어 입력, 1 = `mixer/channel`, 2 = `sub`, 3 = `main`, 4 = `listen`. 모노 스트립은 1칸, 스테레오는 2칸.
- 콘솔 상단 16칸 LED가 채널 1–16 미터다. LED는 패킷 값에 대해 일정 간격으로 켜진다(실측 16단계: `0x7000` 0칸, `0x7800` 1, `0x8400` 2, `0x9800` 3, `0xa000` 4, `0xac00` 5, `0xc000` 6, `0xca00` 7, `0xde00` 8, `0xe800` 9, `0xf800` 10, `0xffff` 11). 칸의 dB 눈금은 Selected Channel `Level` 미터(-72, -45, -20, -6, -2, OL, 한 칸 걸러 표시)와 같다(사용자 확인). Fat Channel 노브 옆 숫자는 미터 눈금이 아니다.
- Studio Pro 장치의 `level1`·`level2`는 진폭이 아니라 Studio Pro 자체 미터의 막대 높이(0–1)다. 앞서 선형 진폭으로 가정해 작은 신호가 약 40 dB 크게 표시됐다(2026-12-14 실기, Psy Pad 대기 잡음).
  - 출력(Main) 미터: -60~+6 dB 직선. Main 페이더 0 / -7.9 / -39.3 dB에서 값의 변화량이 일치했다.
  - 채널 미터: 아래로 갈수록 눌린 눈금(위 +10). 일정한 신호(PsyKick)의 페이더를 옮겨 잰 값(페이더 dB → 값): +10.0 → 15870, -0.3 → 11810, -6.8 → 9285, -18.1 → 6605, -29.3 → 4465, -46.0 → 1895, -54.6 → 1052. 절대값은 미터 상단 +10 dB에서 역산해 원신호 -1.3 dBFS로 두었다(±1–2 dB 추정).
  - 채널 값 700 미만은 끈다(-72 dB 지점으로 둔 추정치. 실측한 가장 낮은 점은 1052 ≈ -56 dB). 버스·FX·서브 출력·Listen의 눈금은 따로 재지 않았다.
  - Main은 전체 채널 뱅크에 있지만 값은 출력 눈금이다. `output_meter()`가 구분한다.
- 브리지의 `meter_db()`가 위 눈금으로 dB를 구하고 `console_level()`이 LED 눈금에 맞춘다. 장치는 값을 모아 30 ms마다 64칸 블록의 SysEx(`F0 7D 43 19`)로 보낸다.
- Main L/R 미터는 눈금이 다르게 표시된다(`0xc000`에서 3칸). 순정과 같은 값을 보내는 것으로 두었다.
- 2026-12-14 실기: 같은 포트 이름의 브리지를 두 개 켜면 Studio Pro는 한쪽에만 보낸다. 두 번째 실행은 잠금 파일로 거부한다.
- 2026-12-14 사용자 실기 확인: 수정한 눈금으로 콘솔 미터가 맞게 표시된다.
- 2026-12-14: `s1-7-reconnect.pcap`에서 Studio One은 재시작 뒤에도 같은 DAW id를 쓰고 TCP 포트만 바뀐다. 콘솔은 알림 약 2초 뒤 접속한다. 브리지는 id를 `~/Library/Application Support/CS18AI Studio Pro Bridge/<포트>.id`에 저장한다.
- 2026-12-14 21:0x 실기: 자동 접속이 멈춘 상태에서 콘솔의 DAW 선택 화면에서 브리지를 고르자 바로 접속했고 Studio Pro 조작이 정상이었다(사용자 확인).
- 2026-12-14 21:04 실기: 고정 ID를 쓰고 콘솔에서 한 번 선택한 상태에서 브리지를 정상 종료 후 다시 켜자 2.2초 만에 접속했다.
- 2026-12-14 콘솔 → DAW: 뮤트 그룹은 `mixer/{channel,sub}/chN/automationMode`(0 끔, 0.25 읽기, 0.5 터치,
  0.75 래치, 1.0 쓰기), Solo Clear는 `mixer/anySolo = 0`, 전원 버튼은 `chN/inserts/bypassAll`,
  Option + Select는 `chN/recordArmed`, 센드 믹스는 `chN/sends/slotM/level`. Mix 버튼 자체는 보내는 것이 없다.
- 2026-12-14 레이어(A–D) 전환 지연: 전환 때 콘솔과 DAW 사이에 오가는 메시지는 없다. 순정 연결과 비교해 브리지 쪽이 약간 더 빨랐다(사용자 확인). 콘솔 자체 속도다.

## 게인 리덕션 (2026-12-15 실측)

- 콘솔은 `MS` 패킷 `Redu` 로 스트립당 값 1개를 받는다. LED 1칸 = 1000 = 2 dB, 따라서 값 = 리덕션 dB × 500. 32768 이상은 표시되지 않는다.
- Studio Pro 의 `reduction` 파라미터는 dB 선형이다. 1 = 없음, 0 = 144 dB. 스톡 Compressor 표시값 1.03 / 5.59 / 16.53 dB 에서 확인했다.

## 트랙 구성이 바뀔 때

- 장치의 스트립 값은 트랙이 추가·삭제·이동되면 다른 트랙의 것으로 바뀐다. 브리지는 값을 30 ms 뒤에 보내고, 스트립의 이름·번호가 콘솔 트리를 만들 때와 다르면 보내지 않는다(새 트리에 실린다).
- 이전에는 옛 채널 경로로 값이 전달됐고, 직후 콘솔이 페이더 위치를 DAW 에 되쓰는 경우가 있었다(시험 곡에서 2회).
- Main 은 출력 뱅크에도 있는 1번 스트립으로 식별한다. 트랙이 없는 곡에서 Main·Listen Bus 가 채널로 잡히지 않게 하기 위함이다.

## DAW 가 사라질 때 (2026-12-15)

- Studio Pro 가 곡을 닫거나 종료하면 장치가 모든 스트립 이름을 빈 값으로 보낸다. 미터 블록은 더 오지 않아 브리지에 마지막 값이 남고, 콘솔은 그 GR 미터와 선택 채널 화면을 그대로 유지했다.
- 브리지는 스트립이 비면 곧바로 0 미터를 보내고, 2초 동안 그대로면 `DL` 4번을 보내고 연결을 끊는다. 스트립이 다시 보이면 `DA` 를 다시 보낸다.
- Studio Pro 가 비정상 종료해 빈 값을 보내지 못하는 경우는 처리하지 않는다.

## 스트립 목록의 순서와 선택 트랙 (2026-12-15)

- 장치의 전체 뱅크는 `트랙·FX·버스 → (경우에 따라 나머지 출력) → Main → Listen Bus` 순서다. 출력이 끼어 있는 목록은 Studio Pro 재시작 뒤에 관찰됐다.
- 트랙 구간은 번호가 다시 시작하거나 출력 뱅크에 있는 스트립이 나오기 전까지다. Main 은 출력 뱅크에도 있는 1번 스트립이다.
- 곡을 열 때 콘솔의 포커스 경로는 DAW 의 선택 트랙으로 맞춘다. 초기값 1번 트랙을 그대로 두면 터치 화면이 1번을 보여 준다.
- 포커스된 플러그인 이름은 `Editor` 장치의 `focusDeviceName` 으로 읽는다. 브리지는 창을 열어도 노브가 바뀌지 않을 때(이미 포커스된 상태) 이 이름으로 확인한다.

## 페이더를 놓은 직후 (2026-12-15 실측)

순정 Studio One 7.2.3(캡처 `captures/s1-7-touch.pcap`, 영상 60 fps):

- 콘솔의 `PE` 끝 뒤 약 0.05–0.08초부터 DAW가 복귀 구간 값을 0.016초 간격으로 6–8단계 보낸다. 마지막 값은 약
  0.13–0.16초다.
- 콘솔 페이더는 손을 뗀 뒤 약 0.1초에 움직이기 시작해 약 0.2초에 자리를 잡는다.

브리지(Studio Pro):

- DAW의 복귀 값을 `ECHO_HOLD` 때문에 붙잡고 있다가 마지막 값 하나만 보냈다. 놓고 0.2초·0.65초에 보낸 그 값은
  반영되지 않았고, 약 1초 뒤에 보낸 값은 반영됐다.
- "콘솔이 놓은 뒤 1초 동안 값을 버린다"는 앞선 설명은 틀렸다. 순정에서는 0.1초에 반영된다.
- 2026-12-15 14:40 시험: 순정과 같은 시점·크기의 복귀 값(Studio Pro 값을 그대로 전달, 또는 10단계 보간)을
  보냈다. 캡처(`captures/bridge-touch.pcap`(브리지 세션))에서 놓은 직후의 `PV`는 순정과 거의 같았지만 콘솔 페이더는 약 1초 뒤에
  움직였다. 값의 시점·분할은 원인이 아니다.
- 선택 트랙 여부도 원인이 아니다. 순정 시험에서도 만진 채널이 선택 상태였다.
- 2026-12-15 15:17 시험: 재생 중 UDP `TC`(분·초·ms·마디·박·16분·틱, 초당 60회)와 순정과 같은 에코 지연(약 25 ms,
  최신 값만), 복귀 값 즉시 전달을 모두 넣었다. 그래도 놓고 약 0.8초에 움직였다(안전망 재전송 시점과 같음).
- 네트워크 경로도 원인이 아니다. 브리지는 유선(콘솔까지 약 0.7 ms), 순정은 Wi-Fi(평균 약 9 ms)였다.
- 2026-12-15 15:27 시험(접속 전체 재현): 순정의 명령 목록 1,464개(21 KB, `CK` 두 조각), 입력 채널 30개와 빠진
  상태 항목을 채운 믹서 트리, 시간 정보, 에코 지연, 복귀 값 즉시 전달을 모두 적용했다. 그래도 놓고 약
  0.8–0.9초에 움직였다(영상 30 fps, 손 들림 시각을 로그의 `PE` 끝과 맞춤).
- 따라서 놓은 뒤 메시지, 접속 때 보내는 데이터, 트리, 전송 경로는 원인이 아니다.
- `MB Actv`(UDP, 33바이트)는 순정이 Studio One 화면 조작에 따라 약 0.5초 간격으로 바꿔 보내는 값(0x33·0x4c 번갈아,
  이벤트 때 플래그 `ff`)이며, 페이더를 잡았다 놓는 동안에는 바뀌지 않는다. 원인이 아니다.
- 미터 `MS` 패킷은 형식이 같고 항목 수만 다르다(순정 120/70개, 브리지 86/43개).

## 캡처 파일 이름 정정 (2026-12-15)

- Studio Pro 8에는 순정 UCNET 연결이 없다(지원 종료). 이전에 `sp8-`로 시작하던 캡처는 접속 알림(`DA`)을 보면
  전부 Studio One 7.2.3이다. 이름을 바로잡았다: `s1-7-layers.pcap`, `s1-7-plugins.pcap`. 같은 날 Touch 시험의
  순정 기준은 `s1-7-touch.pcap`, 브리지 쪽 기록은 `bridge-touch.pcap`이다.
- 앞의 "Studio Pro 8 원래 연결"이라는 표현은 모두 Studio One 7을 뜻한다.
