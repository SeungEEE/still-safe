# esp32_controller

ESP32 펌웨어: Pi C 명령을 받아 모터, 부저, RGB LED를 제어한다. Pi C와는 USB 시리얼(115200)로 한 줄에 명령 하나를 주고받는다.

## 파일
| 파일 | 하는 일 |
| --- | --- |
| `esp32_controller.ino` | 펌웨어 |
| `test_pi.py` | ESP32 하나만 손으로 시험하는 도구 (PING 자동, 명령 직접 입력) |

Arduino IDE에서는 `esp32_controller` 폴더를 열면 된다 (스케치 파일 이름 = 폴더 이름).

## 명령
| 방향 | 명령 | 뜻 |
| --- | --- | --- |
| Pi C → ESP32 | `PING` | 0.2초마다. 0.5초 넘게 안 오면 정지 + 잠금 (`ERR:heartbeat_lost`) |
| Pi C → ESP32 | `LEVEL:0` ~ `LEVEL:3` | 단계. 부저·LED 패턴이 바뀐다. 3이면 정지 + 잠금 (`ERR:danger`) |
| Pi C → ESP32 | `UNLOCK` | 잠금 해제. 단계가 3이면(`ERR:still_danger`), PING이 끊겼으면(`ERR:heartbeat_lost`) 거부 |
| Pi C → ESP32 | `START` | 모터 가동. 잠금 중이면 거부 (`ERR:start_blocked`) |
| ESP32 → Pi C | `PONG` | PING 응답 |
| ESP32 → Pi C | `MOTOR:0/1`, `LATCH:0/1` | 바뀔 때 + 0.5초마다 |
| ESP32 → Pi C | `ERR:<이유>` | `danger`, `heartbeat_lost`, `still_danger`, `start_blocked`, `bad_level`, `unknown_command`, `line_too_long` |

재가동은 Pi C가 `LEVEL:0` → `UNLOCK` → `START` 순서로 보낸다. 시작 스위치는 없고, 7인치 화면의 재가동 버튼이 그 역할을 한다.

## 핀 (실제 배선 기준)
| ESP32 | 연결 | 비고 |
| --- | --- | --- |
| GPIO 23 | L293D EN | PWM 속도 (1kHz, 8비트) |
| GPIO 22 / 21 | L293D IN1 / IN2 | 돌 때 HIGH / LOW, 둘 다 HIGH = 브레이크 |
| GPIO 16 / 4 / 17 | RGB LED 빨강 / 초록 / 파랑 | 공통 캐소드 (`COMMON_ANODE = false`) |
| GPIO 18 | 부저 | 능동 부저 (HIGH = 소리) |

Pi A·B에서 오는 GPIO 직통선(백업선)은 없다. 위험 신호는 모두 Pi C를 거쳐 `LEVEL`로 받는다.

## 단계별 출력
| 상태 | LED | 부저 (모터가 돌 때만) |
| --- | --- | --- |
| 0 안전 | 초록 켜짐 | 꺼짐 |
| 1 주의 | 노랑 켜짐 | 단계가 바뀔 때 0.5초 1회 |
| 2 경고 | 노랑 깜빡임 (0.5초) | 0.5초 간격 반복 |
| 3 위험 | 빨강 빠르게 깜빡임 (0.1초) | 계속 |

노랑은 빨강과 초록을 같이 켜서 만든다. 초록이 더 밝아서 초록은 `YELLOW_G`(8%)만 켠다.

잠긴 뒤에는 LED가 잠금 상태를 보여 준다.

| 잠긴 상태 | LED | 부저 |
| --- | --- | --- |
| 단계 3이 남아 있음 | 빨강 빠르게 깜빡임 | 돌다가 잠겼으면 단계 3이 풀릴 때까지 계속, 서 있을 때 잠겼으면 울리지 않음 |
| PING이 끊김 (Pi C 꺼짐, USB 빠짐) | 파랑 깜빡임 | 울리지 않음 |
| 위험이 풀려 재가동 대기 (전원을 켠 직후 포함) | 파랑 켜짐 | 울리지 않음 |

**부저는 모터가 돌고 있을 때만 울린다.** 모터가 서 있으면 경보 없이 재가동만 막는다.

## 설정 (파일 위쪽)
| 이름 | 기본 | 뜻 |
| --- | --- | --- |
| `START_SPEED` / `SPEED` | `255` / `255` | 출발 직후 0.3초(`START_TIME`) 동안의 PWM / 그 뒤 PWM (0~255) |
| `WATCHDOG_MS` | `500` | 이 시간 동안 PING이 없으면 정지 + 잠금 |
| `REPORT_MS` | `500` | `MOTOR`, `LATCH` 주기 보고 간격 |
| `BRAKE_MS` | `300` | 멈출 때 브레이크를 거는 시간. 그 뒤 모터 전원을 끈다 |
| `MAX_LINE` | `32` | 한 줄 최대 글자 수. 넘으면 그 줄을 버리고 `ERR:line_too_long` |
| `COMMON_ANODE` | `false` | RGB LED의 긴 다리를 3.3V에 꽂았으면 `true` |
| `YELLOW_G` | `8` | 노랑을 만들 때 초록 밝기 (%) |

## ESP32가 스스로 멈추는 경우
- PING이 0.5초 넘게 안 올 때 (Pi C 프로그램이 죽거나 USB가 빠짐): 정지 + 잠금
- 전원을 켰을 때: 잠긴 상태로 시작한다. Pi C가 `UNLOCK`을 보내야 풀린다

## 손 시험 순서 (`test_pi.py`)
1. `LEVEL:0` → 파랑 켜짐 (잠금 상태). `UNLOCK` → `[ESP32] LATCH:0`, 초록
2. `LEVEL:1` → 노랑. `LEVEL:2` → 노랑 깜빡. `LEVEL:0`으로 되돌린다
3. `START` → `MOTOR:1`. 이 상태에서 `LEVEL:1`, `LEVEL:2`를 보내면 부저가 울린다
4. `LEVEL:3` → `MOTOR:0`, `LATCH:1`, `ERR:danger`, 빨강 깜빡 + 부저 계속. `LEVEL:0` → 부저 멈춤, 파랑 켜짐
5. 다시 `UNLOCK` → `START` → `p`로 PING 끄기 → 0.5초 뒤 `ERR:heartbeat_lost`, 정지 + 잠금, 파랑 깜빡
6. 잠긴 채로 `START` → `ERR:start_blocked`

## 컴파일
```
arduino-cli compile --fqbn esp32:esp32:esp32 firmware/esp32_controller
```
ESP32 보드 패키지 3.x 기준 (`ledcAttach` 사용).
