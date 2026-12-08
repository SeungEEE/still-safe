# central

Pi C 중앙통제: Pi A(손 끼임), Pi B(쓰러짐)의 탐지 결과를 받아 위험 단계(0~3)를 판단하고 ESP32에 명령한다.
메시지 형식과 규칙은 통신 약속 문서를 따른다.

## 실행
저장소 맨 위에서 실행한다 (`central.rules`, `common.messages`를 불러오기 때문).
```
python -m central.main       # 중앙 프로그램
python -m central.rules      # 판단 규칙 + 재가동 조건 시험
python -m central.test_core  # 장면 시험 (유지, 끊김, 재가동 확인 같은 시간 흐름)
python -m common.messages    # 메시지 형식 검사 시험
```
브로커 주소는 환경 변수 `MQTT_HOST`로 받는다. 없으면 `localhost`.
- Pi C에서 실행: 브로커가 자기 자신이라 그대로 실행 (`localhost`)
- 노트북에서 Pi C 브로커로 시험: `MQTT_HOST=<Pi C 주소> python -m central.main` (주소는 통신 약속 문서 참고)

ESP32 포트는 환경 변수 `ESP32_PORT`로 받는다. 없으면 `/dev/ttyUSB0`.
- Pi C에서 실행: 보드에 따라 `ESP32_PORT=/dev/ttyACM0`
- Windows에서 실물 ESP32: `COM3`처럼 장치 관리자에 보이는 이름

### 가짜 ESP32로 시험 (실물 없이)
`tools/fake_esp32.py`가 통신 약속 6장대로 ESP32인 척한다. 터미널 두 개를 쓴다.
```
# 터미널 1
python -m tools.fake_esp32

# 터미널 2 (Mac / Linux)
ESP32_PORT=socket://127.0.0.1:7000 python -m central.main

# 터미널 2 (Windows PowerShell, 두 줄을 따로 입력)
$env:ESP32_PORT="socket://127.0.0.1:7000"
python -m central.main
```
- 가짜 ESP32는 `PING` → `PONG`, `LEVEL:3` → 정지 + 잠금, `UNLOCK`, `START`(잠금 중이면 거부)를 처리하고, 0.5초마다 `MOTOR`, `LATCH`를 보고한다.
- 켜질 때 잠금 상태로 시작하고, `PING`이 0.5초 넘게 끊기면 스스로 정지 + 잠금한다.
- 부저·LED 패턴은 흉내 내지 않는다. USB 포트 특유의 문제(포트 이름 바뀜 등)도 재현하지 못하므로 실물 시험이 따로 필요하다.

## 파일
| 파일 | 하는 일 |
| --- | --- |
| `main.py` | 실행: MQTT 연결, ESP32 열기, 0.1초마다 `Central.step()` |
| `core.py` | 판단 흐름 `Central`: 메시지 받기·형식 검사, 장치 끊김 감지, 단계 판단, ESP32에 `PING`·`LEVEL` 전송, 재가동, 기록, 상태 발행. 설정값도 여기 |
| `test_core.py` | 장면 시험 33개 (가짜 ESP32, 가짜 시계로 시간 흐름 확인) |
| `rules.py` | 위험 단계 판단 `decide_level`, 겹친 이유 `active_reasons`, 재가동 조건 `restart_block` + 시험 90개 |
| `esp32.py` | ESP32 시리얼 연결 `Esp32` (열기, 한 줄 보내기, 받는 스레드, 끊김 처리) |
| `eventlog.py` | 사건 기록 `EventLog` (날짜별 CSV, 최근 기록과 오늘 요약) |
| `../tools/fake_esp32.py` | 시험용 가짜 ESP32 (TCP `127.0.0.1:7000`) |
| `../common/messages.py` | 메시지 형식 표 `SCHEMA`, 검사 함수 `check` + 시험 (Pi A·B도 같이 씀) |

## 흐름
```
[MQTT 수신 스레드]   Central.on_message: 메시지 -> 형식 검사 -> latest, last_seen 저장
                     상태 메시지(online/offline) -> offline 목록 갱신
                     재가동 명령(stillsafe/central/cmd) -> cmd_start 표시
[ESP32 받는 스레드]  한 줄씩 읽기 -> PONG 시각, MOTOR, LATCH 저장, SWITCH:START 표시
[메인 while, 0.1초]  Central.step:
                     _keep_esp32      ESP32 다시 열기 / PING / 응답 확인
                     _check_devices   장치 정상 여부
                     _short_sec       인원 부족 시간
                     _decide          decide_level -> 유지 규칙 -> 바뀌면 출력 + 기록
                     _send_level      LEVEL 전송
                     _restart         재가동 요청 확인 -> UNLOCK, START
                     _confirm_restart ESP32 확인 (MOTOR:1 / ERR / 1.5초)
                     _log_esp32       모터·잠금 변화, ESP32 오류 기록
                     _publish_state   상태 발행 (stillsafe/central/state)
                     _publish_log     기록 발행 (stillsafe/central/log)
```
`core.py`는 MQTT, 시리얼을 직접 쓰지 않는다. `main.py`가 ESP32, 발행 함수, 기록을 넣어 준다. 그래서 시험(`test_core.py`)은 가짜 ESP32와 가짜 시계를 넣어 MQTT, 시리얼 없이 몇 초짜리 장면을 바로 돌린다.

## 상태 발행 (화면, 웹용)
- 토픽 `stillsafe/central/state`, retain. 단계, 이유, 모터, 잠금, 장치 연결을 담는다. 형식은 `display/README.md`.
- 무엇이든 바뀌면 바로, 그대로면 1초마다(`STATE_SEC`) 발행한다.
- 중앙은 `stillsafe/hand`, `stillsafe/fall`, `stillsafe/status/#`만 구독한다. `stillsafe/#`로 다 구독하면 자기가 발행한 상태를 다시 받는다.

## ESP32 연결 (통신 약속 6장)
- 포트를 열면 ESP32가 재부팅될 수 있어서 2초 기다린 뒤, 그동안 들어온 글자는 버린다.
- `PING`을 0.2초마다 보낸다. ESP32 워치독(0.5초)에 걸리지 않게 하기 위해서다.
- `PONG`이 1초 넘게 없으면 `ESP32 응답 없음`을 출력한다 (단계는 바꾸지 않음).
- `LEVEL:n`은 단계가 바뀌면 바로, 그대로여도 0.2초(`LEVEL_SEC`)마다 다시 보낸다. 시리얼 글자가 깨져 `LEVEL:3`을 한 번 못 받아도 곧 바로잡힌다 (실제로 PONG 앞에 깨진 글자가 섞여 들어온 적이 있다). ESP32는 같은 단계를 다시 받아도 아무 일 없다.
- 보내기나 읽기가 실패하면 포트를 닫고, 메인 루프가 2초마다 다시 연다. 중앙 프로그램은 멈추지 않는다.
- 포트가 열려 있어도 PONG이 5초 넘게 없으면 닫고 다시 연다. Pi C 재부팅 뒤 ESP32 글자가 계속 깨져서 들어온 적이 있는데, 포트를 다시 열자(ESP32 재부팅) 정상이 됐다. 다시 열면 ESP32는 잠긴 상태로 시작하므로 안전한 쪽이다.
- 받는 스레드와 메인 루프가 같은 포트를 쓰므로, `close()`는 정리를 끝낸 뒤 마지막에 `alive = False`로 알리고, `send()`는 포트를 지역 변수에 먼저 담아 쓴다.

## 재가동 (8단계)
ESP32는 위험(3단계), 워치독 정지 때 **스스로 잠기고**, 잠긴 동안 `START`를 거부한다.
단계가 0으로 내려가도 모터는 저절로 다시 돌지 않는다. 사람이 재가동을 요청해야 한다.

**요청 방법**
- ESP32 시작 스위치: `SWITCH:START` (펌웨어 `SWITCH_COUNT`가 1 이상일 때)
- MQTT: 토픽 `stillsafe/central/cmd`에 글자 `start` (7인치 화면 재가동 버튼, 스위치가 없을 때 시험용)
  ```
  mosquitto_pub -h <Pi C 주소> -t stillsafe/central/cmd -m start
  ```

**조건** (`restart_block`, 위에서부터 검사해 처음 걸리는 이유로 거부)
| 거부 이유 | 뜻 |
| --- | --- |
| `esp32_no_response` | ESP32 `PONG`이 1초 넘게 없음 |
| `device_error` | Pi A 또는 Pi B 끊김 |
| `level_1` ~ `level_3` | 지금 단계가 0이 아님 (주의·경고에서도 시작하지 않음) |
| `not_two_people` | Pi B가 센 인원이 2명 미만 (2인 1조). 1명은 10초 전까지 0단계지만 시작은 2명일 때만 |
| `esp32_not_level_0` | ESP32에 아직 `LEVEL:0`을 못 보냄 |

- 통과하면 `UNLOCK` → `START`를 이어서 보낸다. ESP32가 받은 순서대로 처리하므로 `LATCH:0`을 기다리지 않는다.
- ESP32도 3단계거나 `PING`이 끊겼으면 거부한다 (이중 확인). 그래서 **성공은 ESP32가 확인한 뒤에** 알린다:

| ESP32 답 (보낸 뒤 1.5초 `CONFIRM_SEC` 안) | 결과 |
| --- | --- |
| `MOTOR:1` | 성공 (`ok: true`) |
| `ERR:still_danger` / `heartbeat_lost` / `start_blocked` / `switch_off` | 실패, `reason`은 앞에 `esp32_`를 붙인 첫 번째 이유 (예: `esp32_still_danger`) |
| 둘 다 없음 | 실패 `esp32_no_confirm` |

- 확인을 기다리는 동안 메인 루프는 멈추지 않는다. 그 사이 들어온 새 요청은 무시한다.
- 거부된 요청은 버린다. 조건이 나중에 풀려도 저절로 시작하지 않는다 (다시 요청해야 함).
- 결과는 `stillsafe/central/cmd_result`로 발행한다 (retain 아님). 화면이 성공/거부 이유를 보여 준다.
  ```
  {"v": 1, "ok": false, "reason": "level_3", "by": "mqtt", "ts": 1763452800.1}
  ```
  `by`: `mqtt`(화면 버튼, mosquitto_pub) / `switch`(ESP32 시작 스위치). 보내기 실패는 `reason`이 `send_failed`.

## 기록 (7단계)
중앙은 사건을 **날짜별 CSV 파일**로 남기고, 최근 기록과 오늘 요약을 화면에 보낸다 (`eventlog.py`).

**파일:** 레포 맨 위 `logs/2026-12-02.csv` (`LOG_DIR`로 바꿈, git에는 안 올라감). 엑셀로 바로 열린다 (UTF-8 BOM). 30일 지난 파일은 중앙이 켤 때 지운다.

| 열 | 뜻 |
| --- | --- |
| `time` | Pi C 시각 (`2026-12-02 14:03:11`) |
| `kind` | `start` 중앙 켜짐, `level` 단계 변화, `device` 장치 끊김·복구, `restart` 재가동 결과, `machine` 모터·잠금 변화, `esp32` ESP32 오류 |
| `level` | 그때 단계 (장치 기록은 비움) |
| `code` | `level`: 이유(`hand_inner` …), `device`: `hand_lost`/`hand_ok` …, `restart`: `ok` 또는 거부 이유, `machine`: `motor_on`/`motor_off`/`latched`/`unlatched`, `esp32`: `ERR:` 뒤의 이유 |
| `detail` | `level`: **겹친 이유 전부** (예: `hand_inner,fall,hand_middle`), `restart`: 누가 (`mqtt`/`switch`) |

- 켜자마자의 첫 판단은 `start`로 남기고 위험 횟수로 세지 않는다. 켜자마자 "장치 아직 안 옴"도 끊김으로 남기지 않는다.
- 같은 ESP32 오류는 10초(`ERR_LOG_SEC`) 안에 한 번만 남긴다 (잡음으로 쏟아질 때).
- 파일을 못 써도(SD 카드 문제 등) 출력만 하고 중앙은 계속 돈다.

**화면으로:** 기록이 생길 때마다 `stillsafe/central/log`(retain)로 최근 50개와 오늘 요약을 보낸다. 중앙이 다시 켜지면 오늘 파일을 읽어서 이어 간다.
```json
{"v": 1, "date": "2026-12-02",
 "counts": {"danger": 2, "warning": 1, "caution": 1, "restart_ok": 2, "restart_fail": 1, "device_lost": 2},
 "events": [{"time": "2026-12-02 10:34:17", "kind": "level", "level": 3, "code": "hand_inner", "detail": "hand_inner,fall,hand_middle"}]}
```
`counts`: 위험·경고·주의로 **올라간** 횟수, 재가동 성공·거부, 장치 끊김 (날짜가 바뀌면 0부터).

**받는 법**
- 휴대폰·노트북 웹의 **기록** 패널: 오른쪽 위에서 날짜를 고르고 **⤓** 버튼으로 그 날짜 CSV를 받는다 (7인치 화면에서는 패널째 숨김)
- 주소로: `http://<Pi C 주소>:8080/logs/2026-12-02.csv` (내려받기), `.../logs/index.json` (Pi C 날짜와 파일 목록). `deploy/web_server.py`가 제공한다. 목록 페이지는 따로 없다
- 노트북으로 한꺼번에: `scp linux@<Pi C 주소>:~/still-safe/still-safe/logs/*.csv .`

"오늘"은 Pi C 날짜다 (웹 서버가 `/logs/index.json`으로 알려 줌). 접속한 기기의 시간대가 달라도 중앙이 쓰는 파일과 같은 파일을 가리킨다. 웹 서버도 `LOG_DIR`을 중앙과 같게 써야 한다 (둘 다 기본 `logs`).

## 받는 메시지 처리 (통신 약속 3-4)
아래 중 하나면 **버리고 이유를 출력**한다. 버린 메시지는 "살아 있음"으로 치지 않는다.
1. 모르는 토픽 (`stillsafe/hand`, `stillsafe/fall`만 받음)
2. JSON으로 못 읽음 (깨진 바이트 포함)
3. `common/messages.py`의 `SCHEMA`와 맞지 않음
   - 필수 값이 빠짐 (`signal` 안쪽 값 포함)
   - 종류가 틀림 (예: `people`이 `"2"`, `signal.fall`이 `"false"`, `people`이 `true`)
   - `zone`이 `inner` / `middle` / `visible` / `none` 중 하나가 아님 (예전 이름 `outer`도 버림)

표에 없는 값(선택 값, 디버깅용)은 검사하지 않는다.

### 연결 상태 (Last Will)
- `stillsafe/status/hand`, `stillsafe/status/fall`로 `online` / `offline`(글자, JSON 아님)을 받는다.
- `offline`을 받으면 3초를 기다리지 않고 **바로** 장치 이상으로 본다. `online`이 오면 풀린다.

## 위험 단계 판단
높은 단계부터 검사하고, 처음 걸리는 것을 쓴다.

| 단계 | 이유 (`reason`) | 조건 |
| --- | --- | --- |
| 3 | `device_error` | 장치 하나라도 정상 메시지가 3초 넘게 없음 (한 번도 못 받은 것 포함), 또는 `offline` 수신 |
| 3 | `hand_inner` | 손 위험 구역 (`signal.inner`) |
| 3 | `fall` | 쓰러짐 확정 (`signal.fall`) |
| 3 | `one_person` | 작업자 1명 (`people == 1`)이 15초 이어짐. 10초부터 1단계 주의 (`two_people`) |
| 3 | `no_people` | 작업자 0명 (`people == 0`)이 5초 이어짐. 그 전 5초 동안은 1단계 주의 (`two_people`) |
| 2 | `hand_middle` | 손 경고 구역 (`signal.middle`) |
| 1 | `two_people` | 1명이 10초 이상 이어짐 (15초부터는 `one_person`), 또는 0명이 된 뒤 5초가 되기 전 |
| 0 | `safe` | 해당 없음 |

- 판단은 확정값 `signal`로만 한다. `zone`(한 프레임 값)이 `inner`여도 `signal.inner`가 `false`면 아직 안전이다.
- 위험끼리 겹치면 위에서 먼저 검사한 이유 하나만 나온다 (예: 위험 구역 + 쓰러짐 → `hand_inner`).
- 올라갈 때는 바로 바뀐다.
- 주의(1), 경고(2)에서 내려갈 때는 낮은 판단이 2초 이어져야 내려간다 (깜빡임 방지).
- 위험 신호는 MQTT 메시지의 `signal` 값으로만 받는다. Pi A·B와 Pi C, ESP32 사이에는 랜선(MQTT)과 USB 말고 GPIO 직통선(백업선)이 없다.

## 설정값
| 이름 | 값 | 뜻 |
| --- | --- | --- |
| `TIMEOUT_SEC` | 3 | 장치 끊김 기준 |
| `HOLD_SEC` | 2 | 주의·경고 유지 시간 |
| `ONE_PERSON_SEC` | 15 | 1명 지속 기준 (초). 이 시간이 이어지면 3단계로 멈춤 (주의가 뜬 뒤 5초 안에 2명이 돌아오지 않으면) |
| `TWO_PERSON_SEC` | 10 | 인원 부족 지속 기준 (초). 잠깐 가려지거나 자리를 비울 때 주의가 뜨지 않게 |
| `NO_PEOPLE_SEC` | 5 | 0명 지속 기준 (초). 0명이 되면 바로 주의, 이 시간이 이어지면 3단계로 멈춤 (잠깐 화면 밖으로 나가도 멈추지 않게) |
| `PING_SEC` | 0.2 | `PING` 보내는 간격 |
| `PONG_TIMEOUT_SEC` | 1 | 이 시간 넘게 `PONG`이 없으면 응답 없음 |
| `REOPEN_SEC` | 2 | 포트가 닫혔을 때 다시 열어 보는 간격 |
| `RESYNC_SEC` | 5 | 포트가 열려 있어도 PONG이 이 시간 없으면 닫고 다시 염 |
| `LEVEL_SEC` | 0.2 | 단계가 그대로여도 이 간격마다 `LEVEL` 다시 보냄 |
| `CONFIRM_SEC` | 1.5 | 재가동 뒤 이 시간 안에 ESP32 확인(`MOTOR:1`)이나 거부(`ERR`)가 없으면 실패 |
| `ERR_LOG_SEC` | 10 | 같은 ESP32 오류를 다시 기록하기까지 간격 |
| `LOG_DIR` (환경 변수) | `logs` | 기록 CSV 폴더 |
| `STATE_SEC` | 1 | 상태가 그대로일 때 발행 간격 |

## 진행 상황
| 단계 | 내용 | 상태 |
| --- | --- | --- |
| 1 | MQTT 수신 | 완료 |
| 2 | 형식 검사 (`SCHEMA`, 값 종류까지) | 완료 |
| 3 | 장치 끊김 감지 (3초, `offline` 즉시) | 완료 |
| 4 | 위험 단계 판단, 인원 부족 지속, 2초 유지 | 완료 |
| 5 | ESP32 시리얼 (`PING`, `LEVEL`, 끊기면 다시 열기) | 완료 (가짜 ESP32, 실물 ESP32 + Pi C에서 확인) |
| 6 | GPIO 위험 신호 읽기 | 안 함 (직통선 배선 없음, MQTT만 씀) |
| 7 | 로그 CSV, 화면 기록·오늘 요약 | 완료 (가짜 ESP32, 가짜 Pi A·B) |
| 8 | 재가동 (`SWITCH:START`, MQTT `start`), 잠금은 ESP32 | 완료 (가짜 ESP32) |

## 아직 안 된 것
- 모터가 돌 때만 경보 -> ESP32 모터 상태(`esp.motor`)를 받으므로 이제 넣을 수 있음
- ESP32 응답 없음을 장치 이상(3단계)으로 볼지 -> 팀 결정 필요
- `stillsafe/central/cmd`는 누구나 보낼 수 있음 (브로커 `allow_anonymous true`) -> 브로커 비밀번호 검토 (화면 버튼은 `?control=1`로 숨기기만 함. 카메라 방향 `stillsafe/mount/cmd`도 같음, `?admin=1`)
- Pi C에 ESP32를 꽂을 때마다 `ERR:line_too_long`이 한 번 나옴 -> 원인 확인 필요 (Pi C에 ModemManager는 없음)
- Pi C 재부팅 뒤 ESP32 글자가 깨져서 들어옴 (115200 은 맞음, 포트를 다시 열면 정상) -> 원인 모름. `RESYNC_SEC`로 스스로 복구하게 함