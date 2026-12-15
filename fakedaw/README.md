# 가짜 Studio One 7 (fakedaw.py) 실행법

CS18AI한테 "나 Studio One 7임" 하고 네트워크로만 말 거는 시제품이다.
UCNet(UDP 47809 알림 + TCP 접속)만 쓰고, 펌웨어·U-Boot·패널 MCU·DICE3 쪽은 건드리는 코드가 아예 없다.
파이썬 표준 라이브러리만 쓰니까 따로 설치할 건 없다 (macOS 기본 python3, 3.8 이상).

## 0. 돌리기 전에

- **Studio One, Studio Pro, CS18AI Bridge를 전부 끈다.** 켜져 있으면 CS18AI가 그쪽에 먼저 붙는다.
- Mac과 CS18AI가 같은 네트워크(같은 서브넷)에 있어야 한다. 알림이 255.255.255.255 브로드캐스트라서 라우터를 넘어가지 못한다.
- 처음 실행할 때 macOS가 "python3이 들어오는 연결을 받도록 허용할까요?"라고 물으면 **허용**. 거부하면 CS18AI가 접속을 못 한다.

## 1. 먼저 Mac에서 혼자 테스트

```
cd fakedaw
python3 test_replay.py --pcap /경로/cap7.pcap
```

cap7의 실제 바이트를 재생해서 47개 항목을 검사한다. 마지막 줄이 `ALL 47 CHECKS PASSED`면 OK.
CS18AI 없이 127.0.0.1에서만 돈다. cap7을 `../capture/` 아래에 두면 `--pcap`은 생략해도 된다.

## 2. 실제로 붙이기

```
python3 fakedaw.py
```

자주 쓰는 옵션:

- `--wiggle` : 모터 페이더가 혼자 천천히 움직인다. 손댄 페이더는 안 건드린다.
- `--channels "Kick,Snare,Bass,Vox"` : 트랙 이름과 개수를 바꾼다. 기본값은 8채널(Kick, Snare, Bass, Gtr L, Gtr R, Vox, Pad, FX).
- `--muted 3,5` / `--soloed 2` : 시작할 때 뮤트·솔로 상태로 둔다.
- `--bind <Mac의 IP>` : Mac에 네트워크가 여러 개일 때 CS18AI 쪽 인터페이스의 IP를 지정한다.
- `--meters` : 가짜 레벨 미터를 보낸다. 미터 값의 스케일을 모르는 상태라 실험용이다.
- `--full-hex` : 로그에 프레임을 통째로 hex로 남긴다.

## 3. CS18AI에서 볼 것

- 접속되면 트랙 이름(Kick, Snare…)과 색이 채널 스트립에 뜨는지.
- 페이더를 움직였다 놓았을 때 그 자리에 머무는지. 가짜 DAW가 받은 값을 그대로 돌려줘서 모터가 따라오게 되어 있다.
- 뮤트·솔로 버튼 불이 켜지고 꺼지는지.
- `--wiggle`이면 페이더가 혼자 움직이는지.

자동으로 안 붙으면 CS18AI의 DAW 모드나 연결 메뉴에서 "FakeDAW"(또는 `--host-name`으로 정한 이름)를 고르면 될 것으로 보인다. 이건 추정이다.

## 4. 끄기와 로그

- `Ctrl+C`로 끈다. 끌 때 DL(종료 알림)을 4번 보내서 CS18AI가 바로 연결을 놓는다.
- 주고받은 메시지는 전부 `fakedaw.log`에 시간·방향·타입·요약으로 쌓인다. 안 붙거나 화면이 이상하면 이 파일을 올려주면 된다.

## 5. 아직 모르는 것

- 실기에서 직접 돌려본 적은 없다. 검증은 cap7 바이트 재생으로만 했다.
- 미터 값의 dB 환산, TC 긴 형태, SynchronizePart(부분 갱신) 형식은 아직 모른다. 그래서 상태가 바뀌면 매번 전체 Synchronize를 다시 보낸다.
- 버튼 명령 목록(AdviseCommands)은 최소판만 보낸다. 진짜 목록이 필요하면 `--advise 파일.json`으로 넘긴다.
