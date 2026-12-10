# 그래도 지켰조 (still-safe)

롤러가 돌아가는 작업대에서 **손이 끼이거나 사람이 쓰러지면 카메라가 알아채고 기계를 멈추는** 안전 시스템이다.
손은 Pi A가, 쓰러짐과 작업 인원(2인 1조)은 Pi B가 보고, Pi C가 위험 단계를 정해 ESP32에게 모터를 멈추게 한다.

## 전체 구성

```
 [Pi A 손 감지]  AI 카메라 ──┐                      ┌── 7인치 터치 화면 (모니터링 웹)
   카메라 방향 서보 2개      │  랜선 MQTT (1883)     ├── 스피커 (음성 안내)
                            ├────────▶ [Pi C 중앙] ─┼── 블랙박스 녹화
 [Pi B 쓰러짐·인원] 카메라 ──┘   브로커 · 판단 · 웹  └── 웹 :8080 (휴대폰·노트북)
      ▲                                │
      │ 와이파이 MQTT                   │ USB 시리얼 (PING 0.2초 · LEVEL:0~3)
 [Pi D 보조 카메라]                     ▼
                              [ESP32 기계 제어] ── L293D ── TT 모터 (롤러)
                                       └── RGB LED 1개 · 부저
```

- Pi A·B와 중앙(Pi C)은 **랜선 MQTT로만** 연결된다. 중앙과 ESP32는 직접 꽂은 신호선을 쓰지 않는다.
- Pi D는 쓰러짐을 다른 각도에서 보는 보조 카메라다. 결과를 Pi B에 보내고, Pi B가 두 카메라 결과를 합쳐(하나라도 쓰러짐이면 쓰러짐) 중앙에 보낸다.
- 모터를 켜고 끄는 건 **ESP32뿐**이다. Pi C는 단계만 알려 준다.

## 위험 단계

중앙(`central/rules.py`)이 0.1초마다 정한다. 위에서부터 먼저 걸리는 것이 이유가 된다.

| 단계 | 언제 | 기계 | LED · 부저 (모터가 돌 때) |
| --- | --- | --- | --- |
| **3 위험** | 장치 이상 (3초 동안 소식 없음, offline) | **멈추고 잠금** | 빨강 빠르게 깜빡 · 부저 계속 |
| | 손이 위험 구역(inner) | | |
| | 쓰러짐 확정 (누운 자세 5초) | | |
| | 작업 구역에 아무도 없음 (0명이 5초 이어짐) | | |
| | 1명뿐인 상태가 15초 이어짐 (2인 1조) | | |
| **2 경고** | 손이 경고 구역(middle) | 계속 돔 | 노랑 깜빡 · 0.5초 간격 |
| **1 주의** | 1명뿐인 상태가 10초 이어짐 (2인 1조, 15초면 3단계), 0명이 된 순간부터 5초 동안 | 계속 돔 | 노랑 켜짐 · 0.5초 한 번 |
| **0 안전** | 위에 해당 없음 | 돔 | 초록 |

- LED는 RGB LED 하나로 색을 바꾼다 (노랑 = 빨강 + 초록). 잠긴 뒤에는 위험이 남아 있으면 빨강 깜빡, 위험이 풀려 재가동을 기다리면 **파랑 켜짐**, 중앙과 통신이 끊겼으면 **파랑 깜빡**이다.
- 주의·경고는 조건이 사라져도 **2초** 기다렸다 내려간다 (깜빡임 방지).
- 3단계로 잠긴 뒤에는 0단계가 되어도 저절로 다시 돌지 않는다. **7인치 화면의 재가동 버튼**을 눌러야 하고, 중앙이 0단계·장치 정상·**작업자 2명 이상**일 때만 받아 준다.
- 스피커는 이유별 한국어 안내를 하고, 3단계와 중앙 응답 없음은 풀릴 때까지 반복한다.

## 고장 나도 멈추게

| 무엇이 끊기면 | 어떻게 되나 |
| --- | --- |
| Pi A 또는 Pi B | 3초 동안 정상 메시지가 없거나 Last Will(offline)이 오면 중앙이 **3단계(장치 이상)** |
| Pi C 중앙 프로그램, USB 선 | ESP32가 PING을 0.5초 넘게 못 받으면 **스스로 멈추고 잠금** |
| ESP32 전원이 다시 켜짐 | 잠긴 상태로 시작한다 |
| 중앙이 죽었는데 화면은 켜져 있음 | 웹이 3초 동안 소식이 없으면 **"중앙 응답 없음"** 으로 덮는다 (옛 "안전"에 속지 않게) |
| 브라우저, 스피커, 녹화가 꺼짐 | 판단과 기계 제어에는 영향 없음 |

## 화면

| 주소 | 내용 |
| --- | --- |
| `http://<Pi C 주소>:8080/` | 모니터링 웹: 단계, 카메라 2개, 인원·손·쓰러짐, 장치 상태, 기록, 블랙박스 다시 보기 (보기 전용) |
| `http://<Pi C 주소>:8080/?admin=1` | 관리자: 위에 더해 손 카메라 방향 버튼 |
| `http://<Pi C 주소>:8080/3d/` | 3D 구조 보기: 장치·연결·판단 순서 설명용 시뮬레이션 (실제 상태와는 연결 안 함) |
| https://seungeee.github.io/still-safe/ | 같은 3D 구조 보기를 인터넷에서 (GitHub Pages, `main`의 `viz_3d/`가 바뀌면 자동으로 올라감) |
| Pi C 7인치 화면 | 켜지면 모니터링 웹을 화면 가득 띄움 (`?view=screen&control=1&admin=1`, 재가동·카메라 방향 버튼 있음) |
| `http://<Pi A·B 주소>:8000` · `:8001` | 카메라 원본 · 표시 영상 (`/stream.mjpg`) |

## 폴더

| 폴더 | 어디서 | 하는 일 |
| --- | --- | --- |
| [`central/`](central/README.md) | Pi C | 중앙 판단. 메시지 받기·검사, 단계 정하기, ESP32 제어, 상태 발행, 사건 기록 CSV |
| [`common/`](common/README.md) | 모두 | 같이 쓰는 코드: MQTT 메시지 형식(`messages.py`), 영상 서버(`mjpeg.py`). **각자 고치지 말고 같이 정한다** |
| [`hand/`](hand/README.md) | Pi A | 손 구역 판단 (IMX500 AI 카메라, 카메라 각도 기준 구역 `angle_zones.py`), MQTT 송신 (`runtime/`), 카메라 방향 서보 (`camera_tilt.py`) |
| [`fall/`](fall/README.md) | Pi B · Pi D | 쓰러짐 판단과 인원 세기 (YOLO26n-pose INT8 + LightweightSTGCN). `--role main`은 Pi B, `--role sub`는 Pi D 보조 카메라 |
| [`firmware/esp32_controller/`](firmware/esp32_controller/README.md) | ESP32 | 모터, RGB LED, 부저, PING 끊김 감시 |
| [`web/`](web/README.md) | Pi C | 모니터링 웹 (TypeScript + Vite) |
| [`viz_3d/`](viz_3d/README.md) | Pi C | 3D 구조 보기 (React + three.js) |
| [`recorder/`](recorder/README.md) | Pi C | 블랙박스: 3단계 순간 직전 10초 + 직후 10초 녹화, mp4 내보내기 |
| [`speaker/`](speaker/README.md) | Pi C | USB 스피커 음성 안내 |
| [`display/`](display/README.md) | Pi C | 예전 상태 화면 (지금 7인치 화면은 `web/`을 씀) |
| [`deploy/`](deploy/README.md) | Pi C | 자동 실행(systemd), 웹 서버, 7인치 화면 키오스크 |
| [`tools/`](tools/README.md) | 노트북 | 가짜 ESP32, 가짜 카메라 (장치 없이 시험) |
| [`model_optimizer/`](model_optimizer/README.md) | 노트북·Colab | 모델 경량화·지식 증류·파인튜닝 실험 (학습 코드는 `hand/hand_training/`, `fall/fall_training/`) |
| [`docs/`](docs/README.md) | | 팀 문서 |

## 주고받는 메시지

MQTT 브로커(Mosquitto)는 Pi C에 있다. TCP 1883 (Pi끼리), 웹소켓 9001 (브라우저).

| 토픽 | 보내는 쪽 → 받는 쪽 | 내용 |
| --- | --- | --- |
| `stillsafe/hand` | Pi A → 중앙 | 손 구역 `zone`, 확정값 `signal.inner` · `signal.middle` |
| `stillsafe/fall` | Pi B → 중앙 | 인원 `people`, 누운 시간 `lying_sec`, 확정값 `signal.fall` (초당 10번) |
| `stillsafe/status/hand` · `fall` | Pi A·B, 브로커(Last Will) → 중앙 | `online` / `offline` (Pi A는 탐지가 2초 넘게 멈춰도 스스로 `offline`) |
| `stillsafe/fall_sub` | Pi D → Pi B | 보조 카메라 쓰러짐 결과 (Pi B의 브로커로, 중앙은 받지 않음) |
| `stillsafe/central/state` | 중앙 → 웹·스피커·녹화 | 단계, 이유, 모터, 잠금, 장치 상태 (retain) |
| `stillsafe/central/log` | 중앙 → 웹 | 최근 기록, 오늘 요약 (retain) |
| `stillsafe/central/cmd` | 7인치 화면 → 중앙 | 재가동 요청 `start` |
| `stillsafe/central/cmd_result` | 중앙 → 화면·스피커 | 재가동 결과 (받아 줌 / 거부 이유) |
| `stillsafe/mount/cmd` | 웹 → Pi A | 카메라 방향 (누르는 동안 0.15초마다, 0.5초 없으면 멈춤) |

- Pi A·B 메시지 형식은 [`common/messages.py`](common/messages.py)가 기준이다. 형식이 틀린 메시지는 중앙이 버린다.
- ESP32와는 USB 시리얼(115200)로 한 줄에 명령 하나: Pi C → `PING` · `LEVEL:0~3` · `UNLOCK` · `START`, ESP32 → `PONG` · `MOTOR:0/1` · `LATCH:0/1` · `ERR:<이유>` ([`firmware/esp32_controller/README.md`](firmware/esp32_controller/README.md)).

## 노트북에서 장치 없이 돌려 보기

레포 맨 위에서, `.venv`를 켜고 터미널을 여러 개 연다. 노트북에 Mosquitto(1883, 웹소켓 9001)가 있어야 한다 ([`display/README.md`](display/README.md)의 브로커 설정).

```powershell
python -m tools.fake_esp32                      # 가짜 ESP32 (7000)
python -m tools.fake_cam 8000 "Pi A"            # 가짜 카메라 A
python -m tools.fake_cam 8001 "Pi B"            # 가짜 카메라 B
$env:ESP32_PORT="socket://127.0.0.1:7000"       # PowerShell, 다음 줄과 따로 입력
python -m central.main                          # 중앙
cd web; npm run dev                             # 웹 (http://localhost:5173)
```

Pi A·B 대신 메시지는 `mosquitto_pub -h 127.0.0.1`로 보낸다. 자세한 것은 [`web/README.md`](web/README.md)의 "노트북에서 전부 가짜로 돌려 보기".

## Pi에 설치

- **Pi C:** [`deploy/README.md`](deploy/README.md) (Mosquitto, 중앙·웹·스피커·녹화 자동 실행, 7인치 화면 키오스크). 코드를 받을 때는 `bash deploy/update.sh` 하나로 pull, 빌드, 다시 켜기까지 한다
- **Pi A:** [`hand/README.md`](hand/README.md)
- **Pi B · Pi D:** [`fall/README.md`](fall/README.md)
- **ESP32:** [`firmware/esp32_controller/README.md`](firmware/esp32_controller/README.md)

## 시험

장치 없이 노트북에서 돈다. 실패가 있으면 그 줄을 출력한다.

| 명령 | 무엇을 |
| --- | --- |
| `python -m central.test_core` | 중앙 흐름 장면 시험 (끊김, 유지 2초, 재가동, ESP32 응답 등) |
| `python -m central.rules` | 단계 판단, 재가동 막기 |
| `python -m common.messages` | 메시지 형식 검사 |
| `python -m recorder.blackbox` | 블랙박스 저장·정리 |
| `python -m unittest discover -s hand/tests -t .` | 손 각도 구역 판정, MQTT 송신 |
| `python -m hand.archive.test_camera_tilt` | 카메라 방향 (키보드·웹 버튼, 끊기면 멈춤) |
