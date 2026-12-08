# 각도 실행기 운영 전환 준비

2026-12-07: 소프트웨어 구현·모의 검증 단계. 실제 systemd, 롤러, Git commit/push는 변경하지 않았다. 설치용 물리 정합 검증기는 제공되지 않으며, 이 문서의 운영 ExecStart는 해당 검증기 구현·실기 검증 후에만 사용한다. 검증 없이 운영 판정을 활성화하는 옵션은 없다.

## 변경 범위

| 파일 | 변경 이유 |
| --- | --- |
| `imx500_angle_integrated_320.py` | 기본 시험 모드, 명시적 운영 선택, 물리 검증기 CLI 연결, 실제 HandMQTT 선택, 후처리 후 추론 유효기간 확인 |
| `runtime/angle_zone_runtime.py` | 운영 화면과 시험 화면 문구 구분; 보간·마스크·위험 확정 알고리즘 유지 |
| `tests/test_angle_integrated.py` | 강제 시험 모드 검사를 기본 시험/명시적 운영/동시 선택 거부 검사로 대체 |
| `tests/test_angle_operational.py` | 운영 정상·이상 및 실제 Pi C 코드와 메시지 호환 시험 |
| [README.md](../README.md), 이 문서 | 실행, 물리 검증 및 systemd 전환·복구 안내 |

각도 JSON, `runtime/angle_zones.py`의 보간·보정값, 손 마스크 판정, 모델, 카메라 ROI, 8000/8001, HandMQTT 및 Pi C 구현은 유지한다. 테이프 실행기와 보조 모듈도 보존한다. Confidence 기본값 0.7은 유지하고, 실기 확인값 0.75는 명령에서 지정한다.

## Raspberry Pi 실행

기존 서비스와 수동 실행기가 카메라·포트·MQTT client ID를 동시에 사용하면 안 된다. 유지보수 중 롤러를 물리적으로 비가동 상태로 확보한 뒤 한 실행기만 사용한다. 마운트 상태를 발행하는 기존 `hand.camera_tilt` 프로세스가 필요하다. 상태 파일이 없거나 1초를 넘으면 판정은 차단된다. 이 실행기는 마운트를 자동으로 시작하거나 움직이지 않는다.

```bash
cd /home/linux/stillsafe-team
# 기본도 시험 모드. 실제 MQTT client/loop를 만들지 않는다.
/usr/bin/python3 -m hand.imx500_angle_integrated_320 --test-mode --conf 0.75 --opencv-threads 1
```

운영 연결·차단 확인용 명령(검증기 없음):

```bash
/usr/bin/python3 -m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1
```

이 명령은 Pi C `192.168.10.10:1883`에 연결하지만 물리 검증기가 없어 `offline`을 유지하고 `stillsafe/hand` 판정을 발행하지 않는다. Pi C가 device_error로 판단하는 것이 정상이다.

설치 검증기 구현 및 실기 검증 후 명령 형식:

```bash
/usr/bin/python3 -m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1 --alignment-check installation_alignment:check_physical_alignment
```

`installation_alignment:check_physical_alignment`는 **아직 존재하지 않는 설치 모듈의 예시 이름**이다. 검증된 실제 모듈명으로 교체해야 한다. 없는 모듈·함수나 잘못된 설정은 시작 오류이며 허용적으로 대체하지 않는다. `--test-mode`와 `--operational` 동시 선택은 오류다. 원본은 `http://<Pi-A-IP>:8000/`, 관제는 `http://<Pi-A-IP>:8001/`이다.

## 롤러 전원 차단 시험

롤러 구동 전원을 물리적으로 차단한 상태에서 `--test-mode --test-broker`를 사용한다. Pi A는 자체 브로커의 `127.0.0.1:1883`에만 접속해 실제 IMX500 결과를 기존 `stillsafe/hand`와 `stillsafe/status/hand`로 보낸다. 시험 브로커는 Pi C 운영 브로커와 연결하지 않는다. Pi C의 시험 중앙 프로세스는 TCP 가짜 ESP32에만 연결한다. 시험 옵션을 `--operational` 또는 `--alignment-check`와 조합하면 실행이 거부된다.

### Pi A 설정

Pi A(`192.168.10.11`)의 기존 서비스가 읽는 작업 트리에 세 Python 런타임 변경을 반영한다. `systemctl cat stillsafe-hand stillsafe-tilt`로 실제 작업 경로와 기존 설정을 확인한다. 아래 명령은 Mosquitto가 설치되어 있고 Pi A의 1883과 9001이 비어 있는 시험 LAN을 기준으로 한다. 포트는 `sudo ss -ltnp`로 먼저 확인한다. Pi C의 기존 Mosquitto 설정은 그대로 둔다.

```sh
sudo tee /etc/mosquitto/stillsafe-bench.conf >/dev/null <<'EOF'
allow_anonymous true
persistence false
listener 1883 127.0.0.1
listener 1883 192.168.10.11
listener 9001 192.168.10.11
protocol websockets
EOF

sudo tee /etc/systemd/system/stillsafe-bench-broker.service >/dev/null <<'EOF'
[Unit]
Wants=network-online.target
After=network-online.target

[Service]
User=mosquitto
ExecStart=/usr/sbin/mosquitto -c /etc/mosquitto/stillsafe-bench.conf
Restart=on-failure
RestartSec=2
EOF

sudo install -d /etc/systemd/system/stillsafe-hand.service.d /etc/systemd/system/stillsafe-tilt.service.d
sudo tee /etc/systemd/system/stillsafe-hand.service.d/90-bench.conf >/dev/null <<'EOF'
[Unit]
Requires=stillsafe-bench-broker.service
Wants=stillsafe-tilt.service
After=stillsafe-bench-broker.service stillsafe-tilt.service

[Service]
ExecStart=
ExecStart=/usr/bin/python3 -u -m hand.imx500_angle_integrated_320 --test-mode --test-broker --conf 0.75 --opencv-threads 1
EOF

sudo tee /etc/systemd/system/stillsafe-tilt.service.d/90-bench.conf >/dev/null <<'EOF'
[Unit]
After=stillsafe-bench-broker.service

[Service]
Environment=MQTT_HOST=127.0.0.1
EOF

sudo systemctl daemon-reload
sudo systemctl stop stillsafe-hand
sudo systemctl start stillsafe-bench-broker
sudo systemctl restart stillsafe-tilt
sudo systemctl start stillsafe-hand
sudo systemctl status stillsafe-bench-broker stillsafe-tilt stillsafe-hand
journalctl -u stillsafe-hand -f
```

기존 hand/tilt의 enabled 설정을 유지한다. 재부팅하면 hand의 의존성으로 시험 브로커가 시작된다. tilt가 중앙 지령각 `(30, 135)`로 초기화하고 정지 상태를 발행하면 hand가 구역을 자동 생성한다. 정지 중 구역 마스크를 재사용하고, 이동 시 판정을 보류한다. 정지 후 동일 자세 1초 및 새 추론 5프레임을 충족해야 발행을 재개한다. `signal.inner`는 유효한 위험 교차가 2프레임 연속일 때 켜진다.

### Pi C 확인

Pi C(`192.168.10.10`)의 기존 웹 서비스는 그대로 사용한다. Pi C 저장소 루트에서 다음 두 명령을 별도 터미널로 실행한다.

```sh
.venv/bin/python -m tools.fake_esp32
```

```sh
MQTT_HOST=192.168.10.11 ESP32_PORT=socket://127.0.0.1:7000 LOG_DIR="${XDG_RUNTIME_DIR:-/tmp}/stillsafe-bench-logs" .venv/bin/python -m central.main
```

브라우저에서 아래 주소를 연다. 운영 키오스크 URL의 `control=1`은 붙이지 않는다. 방향 버튼은 `admin=1`로 사용한다.

```text
http://192.168.10.10:8080/?view=screen&admin=1&mqtt=ws://192.168.10.11:9001&cam_a=http://192.168.10.11:8000/stream.mjpg&cam_a_view=http://192.168.10.11:8001/stream.mjpg
```

Pi B 없이도 손 카드와 8001 영상으로 손 위치를 확인할 수 있다. Pi B 입력이 없으면 중앙 배너는 기존 규칙에 따라 장치 이상을 표시한다. 이동·안정화 중에는 8001 영상이 `UNAVAILABLE`을 표시하고 MQTT 판정이 중단된다. 기존 웹 손 카드는 최대 3초의 수신 타임아웃을 적용한다. 시험 브로커의 실제 데이터는 다음 명령으로 확인한다.

```sh
mosquitto_sub -h 192.168.10.11 -v -t stillsafe/hand -t stillsafe/status/hand
```

### 복구

Pi C에서 시험 중앙과 가짜 ESP32를 각각 Ctrl+C로 종료한 뒤 기존 관제 URL을 다시 연다. Pi A에서는 이 절차로 만든 drop-in만 제거한다.

```sh
sudo systemctl stop stillsafe-hand
sudo rm -f /etc/systemd/system/stillsafe-hand.service.d/90-bench.conf /etc/systemd/system/stillsafe-tilt.service.d/90-bench.conf
sudo systemctl daemon-reload
sudo systemctl stop stillsafe-bench-broker
sudo systemctl restart stillsafe-tilt
sudo systemctl start stillsafe-hand
systemctl show stillsafe-hand -p ExecStart
```

복구한 `--operational` 실행은 물리 정렬 검증기 없이는 계속 offline이다.

## alignment_check 분석과 구현 계약

호출 관계는 `main → AngleDecisionRuntime.evaluate → alignment_check(frame, motion, zones)`다. 기존 코드는 Python 호출 인자로만 검증기를 주입할 수 있었고 CLI에는 연결 경로가 없었다. 이제 운영 모드에서 `--alignment-check MODULE:FUNCTION`을 import하여 같은 게이트에 전달한다. 시험 모드는 검증기를 전달해도 사용하지 않는다.

`evaluate`는 유효한 정지 자세·구역·새로운 추론을 확인하고, 동일 자세 최소 1초 및 5프레임 안정화 후 검증기를 호출한다. 입력은 현재 원본 640×480 영상, 신선한 Motion, 설치 보정이 적용된 ZoneResult다. 정확한 Python `True`만 승인하며 False/None/숫자 1/예외는 차단한다. 검증기는 승인 후에도 매 유효 추론에 호출된다. 통과한 위험 교차 2프레임 연속에서만 `signal.inner=True`이며 `signal.middle`은 독립적인 경고 교차다.

검증기 코드는 신뢰된 설치 코드다. 임의 모듈의 반환값이 물리 증거인지를 이 로더가 인증할 수는 없다. 상수 True, 지령각 비교만 하는 함수, 수동 승인 파일, 검증 결과의 무기한 캐시는 사용하지 않는다. 관제 영상을 사람이 한 번 확인한 것만으로 실시간 검증기를 대체하지 않는다.

검증기는 현재 영상에서 작업대에 고정된 식별 가능한 기준점/마커를 관측하고, 승인된 물리 경계와 해당 프레임의 위험·경고 영역이 맞는지 판정해야 한다. 카메라에 함께 붙은 마커는 작업대와의 상대 이동을 검출하지 못한다. 기준점 식별 불가·가림·조명 문제·불확실한 대응·허용 오차 초과는 False여야 한다. 기존 손 검출 결과나 지령각만으로 정합성을 추정하지 않는다. 허용 픽셀/각도 오차는 여기서 임의로 정하지 않는다.

실측 절차:

1. 롤러 동력을 차단하고 기존 설치·렌즈·모델·JSON·보정값·원본 640×480과 전체 센서 crop을 기록한다. 작업대에 실제 위험 경계와 물리 꼭짓점 번호를 표시한다. 실제 손 대신 시험용 모형을 사용한다.
2. pan `(5,30,65)` × tilt `(120,135,150)` 9점 및 각 셀의 중간·경계 위치를 촬영한다. 왕복 이동과 양방향 접근을 반복하여 백래시·처짐·정착 편차를 측정한다. 지령값 외에 독립 각도 측정 또는 작업대 기준 영상 대응을 기록한다.
3. 원본 프레임에서 마커/꼭짓점을 독립 측정한다. 원본 보간 좌표의 대응과 **보정 후 최종 안전 영역**의 물리적 포함 관계를 각각 평가한다. 확장 보정된 구역을 원본 테이프선과 단순 일치 비교하지 않는다. 화면 밖 좌표의 기존 클리핑은 유지하되, 필수 물리 경계를 볼 수 없는 자세는 승인하지 않는다.
4. 실제 거리 단위의 요구 안전 여유, 최대 정합 오차, 마커 품질·가림 기준을 설치 책임자가 정하고 기록한다. 모든 검증 자세에서 요구 여유를 만족하는 검증기를 구현한다. 검증용 영상과 승인/거부 기대값을 보관한다.
5. 카메라를 미세하게 틀거나 마운트를 느슨하게 하는 시험, 서보 오차·미정착·기준점 가림·조명 변경을 재현하여 False가 나오는지 확인한다. 최악 이동/정착 시간이 기존 1초 안정화로 충분한지 측정한다. 부족하면 운영 승인을 보류한다.
6. 시험 모드에서 관제·손 마스크를 확인한 다음, 롤러 동력 차단 상태에서 검증기 포함 운영 모드를 시험한다. 검증기 통과 시 정상 메시지, 실패 시 데이터 중단·offline, Pi C `LEVEL:3` 및 재가동 차단을 확인한다.

지령각은 PWM 목표값이며 실제 축 피드백이 아니다. 1초·5프레임 안정화로 정착 완료를 증명할 수 없다. 서보 영점, 비선형성, 하중, 백래시, 기어 유격, 진동, 카메라 고정 변화가 같은 지령각에서 다른 화면을 만들 수 있다. 9점 보간 오차와 중간 각도에서의 비선형성도 실측해야 한다. 영상 기준점만 맞아도 렌즈/crop 변경이나 물리 위험물 이동을 놓치지 않도록 검증 범위에 포함한다.

## 이상 상태 및 Pi C 호환

| 조건 | Pi A 동작 | Pi C 동작 |
| --- | --- | --- |
| 이동, 각도/상태 누락·1초 초과·미래 시각, 각도 범위 초과, 잘못된 구역 | 판정 무효화, 이전 SAFE 재발행 차단 | offline 수신 시 device_error |
| 후처리 중 자세 변경 | 이전 자세의 후보 제거, 재안정화 | 동일 |
| 물리 검증기 없음/실패/예외 | 판정 데이터 없음; online이었다면 offline | 동일 |
| 추론 대기 timeout, 추론 2초 이상, 중복·역순 | 판정 차단/확정 초기화 | offline 또는 데이터 timeout |
| 캘리브레이션 로딩 오류, 카메라 예외 | 오류 종료; 생성된 sender 정리 | offline/LWT 또는 마지막 데이터 후 3초 초과 시 device_error |
| MQTT 단절/프로세스 강제 종료 | 기존 retained LWT offline, 재연결 후 새 추론 필요 | offline 또는 3초 데이터 timeout |

데이터 토픽 `stillsafe/hand`는 QoS 0, retain false이고 v/seq/ts/zone/signal/hands/danger_pixels/warning_pixels를 유지한다. 상태 토픽 `stillsafe/status/hand`와 LWT는 QoS 1, retain true다. 최초 연결·재연결은 offline이며 유효 데이터 제출 성공 후 online이다. heartbeat는 1초, 추론 유효기간은 2초 미만이다. 발행 스레드가 매번 추론 나이와 최신 Motion의 정지·동일 자세 여부를 재확인한다. 판정 불가를 none/safe로 대체하지 않는다. none은 모든 게이트를 통과한 추론에서 손이 없을 때만 허용된다. zone=inner와 signal.inner=False가 첫 위험 프레임에 함께 나오는 것은 기존 2프레임 확정 계약이다.

Pi C는 `central/core.py`의 `_check_devices`에서 offline 또는 데이터 3초 초과를 장치 이상으로 보고 `central/rules.py`에서 `(3, device_error)`를 선택한다. 정상 signal.inner는 hand_inner, signal.middle은 hand_middle로 처리한다. 자동 재가동을 요청하지 않는다. 통신 장애 시 실제 정지까지의 시간은 네트워크·LWT 전달·중앙 루프·ESP32/릴레이 지연을 포함해 실측해야 한다.

## 소프트웨어 검증

검증 결과: 변경 전 기존 116개 통과. 변경 후 기존 116개(운영 선택 요구에 맞춰 모드 검사 1개 수정) + 신규 운영 11개 = **127개 통과**. Pi C 기존 시나리오 **30/30**, 규칙 검사 **65/65** 통과. `git diff --check`도 통과했다. Windows PC에서 수행한 소프트웨어 검증이며 실제 Pi 장비 시험은 별도다.

재실행 명령:

```bash
python3 -m unittest hand.tests.test_angle_integrated hand.tests.test_angle_zone_preview hand.tests.test_angle_zones hand.tests.test_angle_decisions hand.tests.test_runtime hand.tests.test_retained_zones test_angle_zones hand.tests.test_angle_performance hand.tests.test_angle_operational
python3 -m central.test_core
python3 -m central.rules
```

새 시험은 실제 카메라/네트워크 대신 합성 영상·모의 transport를 사용한다. 기존 HandMQTT의 메시지를 그대로 실제 Central.on_message/step에 전달하여 정상·경고·위험, offline 후 이전 SAFE 무효화·재가동 차단, 2초 추론 만료, 재연결, 3초 데이터 timeout을 검사한다. 시험 모드의 MQTT 네트워크 client 미생성과 주입된 검증기 무시도 검사한다. 이는 실제 브로커·PWM·전원·릴레이·실제 물리 정합의 검증 결과가 아니다.

## 검증 완료 후 적용할 systemd 설정

아래는 준비용이며 이번 작업에서는 실행하지 않는다. 설치 검증기 이름을 실제 검증된 모듈로 바꾸고, 서비스 User가 import 및 calibration/motion 파일 읽기를 할 수 있는지 확인한다. 재부팅 후에도 마운트 상태 발행기가 동작하는지 확인한다. 다른 drop-in이 ExecStart를 다시 덮는지는 `systemctl cat`으로 확인한다.

현재 설정과 백업:

```bash
sudo systemctl cat stillsafe-hand.service
sudo cp -a /etc/systemd/system/stillsafe-hand.service.d/override.conf /etc/systemd/system/stillsafe-hand.service.d/override.conf.pre-angle
sudo systemctl edit stillsafe-hand.service
```

`override.conf`의 설정(기타 기존 환경 설정은 보존):

```ini
[Service]
WorkingDirectory=/home/linux/stillsafe-team
ExecStart=
ExecStart=/usr/bin/python3 -m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1 --alignment-check installation_alignment:check_physical_alignment
Restart=always
RestartSec=3
```

검증 및 적용:

```bash
sudo systemctl daemon-reload
sudo systemctl show stillsafe-hand.service -p ExecStart -p WorkingDirectory -p Restart -p RestartUSec
sudo systemctl restart stillsafe-hand.service
sudo systemctl status stillsafe-hand.service --no-pager
sudo journalctl -u stillsafe-hand.service -n 100 --no-pager
```

서비스 재시작은 카메라 실행만 전환한다. 롤러 시작 명령은 포함하지 않는다. 검증기/모션 오류가 Restart=always로 반복되면 롤러 동력 차단을 유지하고 복구한다.

## 기존 테이프 방식 복구

이전 override 백업을 복원하는 명령:

```bash
sudo systemctl stop stillsafe-hand.service
sudo cp -a /etc/systemd/system/stillsafe-hand.service.d/override.conf.pre-angle /etc/systemd/system/stillsafe-hand.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl show stillsafe-hand.service -p ExecStart
sudo systemctl start stillsafe-hand.service
sudo systemctl status stillsafe-hand.service --no-pager
sudo journalctl -u stillsafe-hand.service -n 100 --no-pager
```

백업이 없으면 `sudo systemctl edit stillsafe-hand.service`로 아래를 복원한 뒤 daemon-reload/restart한다:

```ini
[Service]
WorkingDirectory=/home/linux/stillsafe-team
ExecStart=
ExecStart=/usr/bin/python3 -m hand.imx500_tape_integrated_320
Restart=always
RestartSec=3
```

복구 후 테이프 재검출·정지 자세 잠금·두 스트림·Pi C 상태를 확인한다. 테이프 실행기는 기존 실제 MQTT 동작을 사용한다.

## 남은 실기 승인 항목

- 설치용 물리 정합 검증기 구현, 독립 기준점 관측 및 승인 오차 실측.
- 9점·중간 각도·왕복 이동·오차/가림 시험과 최종 보정 영역의 물리 안전 여유.
- 모델 metadata가 새로운 추론을 뜻하는지, 동일/지연 AI 출력 반복 여부 및 센서 촬영부터 결정까지 지연. 현재 received_at은 호스트의 출력 수신 시각이며 센서 추론 완료/노출 시각을 증명하지 않는다.
- 실제 Pi C 브로커에서 토픽/QoS/retain/LWT/재연결, offline 및 데이터 timeout에 따른 ESP32·릴레이 정지와 재가동 차단 실측.
- 실제 카메라/PWM 상태 발행기의 시작 순서·권한·장애·재부팅, 추론 중단·프로세스 종료 및 네트워크 장애 복구.
- 검증기를 포함한 CPU 부하·FPS·P95 재측정. 기존 카메라 29.80 FPS/출력 14.80 FPS·구역 0.86ms/P95 1.74ms·위험 판정 0.76ms는 사용자 제공 실기 기준이며 새 검증기의 성능을 보장하지 않는다.
- 실제 systemd 전환·테이프 복구 연습. 모든 승인 항목 완료 전 롤러 운영 전환은 보류한다.
