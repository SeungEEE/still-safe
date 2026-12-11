# Pi A 운영 및 검증

## 운영 판정

각도 실행기는 원본 640×480 RGB888 영상과 IMX500 출력을 같은 Picamera2 요청에서 읽는다. 추론이 포함된 최신 요청을 판정에 쓰며, 원본 스트림은 추론 없는 영상도 사용한다. 영상 crop과 추론 ROI는 `(0, 0, 4056, 3040)`이다. 카메라 설정은 30 FPS, 버퍼 4개다.

V5의 박스 네 좌표는 320×320 모델의 `xyxy` 픽셀이다. 클래스 0, 신뢰도 0.75 이상, 유한 박스를 선택한다. 손별 계수와 공유 프로토타입을 곱한 로짓 맵을 모델 크기로 확대한다. 로짓이 0보다 큰 박스 내부를 마스크에 합친다. **손 마스크 합집합**을 최근접으로 한 번만 확대하고, 관제 박스는 x와 y를 원본 너비와 높이에 각각 맞춘다. 합집합과 두 구역의 교차 픽셀을 각각 센다. 여러 손이나 하나의 손이 양쪽 구역에 있으면 대표 `zone`은 inner가 우선이고, 경고 교차 수도 함께 남는다.

| 운영 입력 | 판정과 송신 |
| --- | --- |
| 같은 정지 자세, 유효 마스크·추론 | 1초와 새 추론 5프레임을 충족하면 현재 관측을 사용한다. inner 교차가 연속 2프레임이면 `signal.inner=true`, middle은 현재 교차 여부를 보낸다. |
| 이동 중이며 유효한 교차 후보가 있음 | 지령각에 대응하는 교차를 `zone`과 픽셀 수에 기록하고, 운영 정지를 위해 `signal.inner=true`를 유지한다. 관제는 교차 구역을 표시할 수 있다. |
| 자세 변경, 안정화 중, Motion·구역·추론 오류 | 운영 판정을 무효화한다. MQTT에 2초 미만 관측이 남으면 `zone`, 손 수, 픽셀 수와 middle을 보존하며 inner를 true로 보낸다. 새 유효 관측으로만 복원한다. |
| 시작·재접속·관측 없음·만료 | 새 입력을 기다리는 동안 `zone=inner`, `signal.inner=true`, 손 수와 교차 수 0인 정지 패킷을 보낸다. |
| 연결 끊김·정상 종료 | 정상 종료는 `offline`을 발행하고, 비정상 연결 종료는 MQTT 유언과 Pi C 수신 만료로 처리한다. |

Motion은 상태와 지령각이 같은지 기준으로 비교한다. 파일의 heartbeat 갱신만으로 자세가 바뀌었다고 판단하지 않는다. 운영은 후처리 전후 및 송신 직전에 자세를 재확인한다. 추론 유효기간은 **2초 미만**이며 카메라 수신의 1초 대기와 별개다. 중복·역순 추론은 연속 프레임 수를 늘리지 못한다.

MQTT는 공통 스키마로 형식을 검사하고 구역 또는 신호 변경 시, 그 외 1초 간격으로 송신한다. 연결된 동안 유효 관측과 대체 정지 패킷 모두 `online`으로 표시될 수 있다. 웹의 손 위치와 중앙 위험 원인이 동시에 다르게 보일 수 있다. Pi C는 `signal.inner`에 단계 3, `signal.middle`에 단계 2 규칙을 적용하며 다른 센서·유지 상태도 함께 반영한다. 일시적 미탐으로 신호가 내려갔을 때의 잠금과 새 재가동 요청 처리는 Pi C/MCU 인수인계에서 확인한다. [Pi C 규칙](../../central/rules.py) · [공통 포맷](../../common/messages.py)

## 실행 모드와 현장 점검

| 실행기 인자 | 교차 판정 | MQTT |
| --- | --- | --- |
| `--operational` | 정지 자세 안정화 적용, 이동 시 정지 유지 | Pi C |
| 기본 또는 `--test-mode` | 이동·정지에서 유효 구역의 실제 교차를 시험 | 로컬 기록 |
| `--isolated-mqtt-trial --confirm-roller-power-isolated` | 수신 직후 표본으로 이동·정지 교차를 시험 | Pi C |

전원 차단 MQTT 시험은 **롤러 구동 전원과 제어 연결을 물리적으로 분리한 상태**에서 수행한다. 확인 인자는 작업자가 차단을 확인했다는 입력이다. 시험 중 Pi C가 START/UNLOCK을 보낼 수 있다. 운영 또는 로컬 시험 인자와 병용하지 않으며 자동 실행 유닛에 등록하지 않는다.

```bash
python3 -m hand.camera_tilt
python3 -m hand.imx500_angle_integrated_320 --isolated-mqtt-trial --confirm-roller-power-isolated --conf 0.75 --opencv-threads 1
mosquitto_sub -h 192.168.10.10 -v -t stillsafe/hand -t stillsafe/status/hand
```

1. 원본과 관제 영상, 손 수, MQTT `seq/ts/zone/signal`, Pi C 위험 단계·MCU 전송 로그를 같은 시험 동안 기록한다. 수신한 MQTT 패킷으로 신호를 확인한다. 송신 시점 유효성 검사는 콘솔의 교차 결과를 무효화할 수 있다.
2. 두 구역 각각의 경계, 양쪽 동시 교차, 복수 손, 손 제거 후 재진입, 정지·이동·방향 반전, 중간 각도, 가림과 장갑을 확인한다. 첫 inner 프레임은 영상에서 DANGER이고 두 번째 연속 프레임에서 정상 inner 신호가 확정된다.
3. 별도로 운영 모드의 이동 강제 정지, 정지 후 1초·새 추론 5프레임, Motion 파일 단절, 추론 만료에 따른 대체 패킷, MQTT 재연결과 웹 모터 조작을 대조한다.
4. 서보 지령각은 촬영 순간 피드백이 아니다. 실제 각도와 영상의 정합, 지연과 오탐·미탐, Pi C/MCU의 정지 잠금·복구 조건을 실기 결과로 확인한다. 시험이 끝날 때까지 물리적 차단을 유지한다.

## systemd

Pi A에 설치한 기존 유닛을 아래 명령으로 확인한다. 이 저장소의 `deploy/`는 Pi C용 유닛을 제공한다. Pi A의 Python 경로, 실행 사용자, 작업 디렉터리는 설치 유닛을 기준으로 한다. `stillsafe-hand`에는 `-m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1`, `stillsafe-tilt`에는 `-m hand.camera_tilt`가 들어간다. 마운트는 TTY 없는 서비스 환경에서도 웹 명령을 받는다.

```bash
systemctl cat stillsafe-hand stillsafe-tilt
systemctl show stillsafe-hand stillsafe-tilt -p ExecStart -p WorkingDirectory -p Restart
systemctl is-enabled stillsafe-hand stillsafe-tilt
systemctl is-active stillsafe-hand stillsafe-tilt
journalctl -u stillsafe-hand -u stillsafe-tilt -n 100 --no-pager
```

기존 유닛이 설치된 Pi에서 자동 실행을 설정할 때는 `sudo systemctl enable stillsafe-hand stillsafe-tilt`를 사용한다. 수동 프로세스가 없는 현장 시험에서 설치 유닛을 시작하려면 `sudo systemctl start stillsafe-tilt stillsafe-hand`를 쓴다. 부팅 후 두 유닛, Motion 파일, 포트, MQTT 하트비트와 웹 제어를 확인한다. 설치·활성화 상태와 전원 복귀 동작은 Pi에서 확인해야 한다.

## 성능과 검증

| 근거 | 조건 | 확인된 수치 |
| --- | --- | --- |
| [V5 평가 노트북](../../hand/hand_training/28_v5_imx500_quantization_evaluation_real_glove_320.ipynb) | Real_Test170, V5 320 변환 ONNX 평가 | Mask mAP50 99.00%, mAP50–95 83.94%, Precision 98.77%, Recall 99.64% |
| [V5 평가 노트북](../../hand/hand_training/28_v5_imx500_quantization_evaluation_real_glove_320.ipynb) | New_Test46, 같은 형식의 변환 모델 평가 | Mask mAP50 95.82%, mAP50–95 81.46%, Precision 96.12%, Recall 92.42% |
| Git 이력 `d10775e`의 `hand/README.md` | Pi 4 CPU, 초기 ONNX 저장 영상 100프레임, 워밍업 5회 제외, 웹·MQTT 제외 | 모델 622.47 ms, 전체 641.43 ms, 1.56 FPS |

최종 V5 각도 운영의 Pi FPS·지연 실측 로그와 설치 RPK의 파일 해시는 확인하지 못했다. 카메라와 두 통합 스트림의 30 FPS는 설정값이다. 카메라 요청·OpenCV 후처리·구역 계산·관제·JPEG와 MQTT 송신을 분리해 속도를 확보한다. 각도·영상 크기·보정이 같으면 구역 마스크를 재사용한다. 관제 포트에 시청자가 없으면 관제 렌더링을 생략하고, 포트별로 한 번 압축한 최신 JPEG를 여러 시청자가 공유한다. `[CAMERA]`, `[PERF]`, `[CACHE]`, `[PREVIEW]`, `[MOTION]`, `[HANDS]`, `[STAGE]`, `[JPEG:RAW]`/`[JPEG:VIEW]` 로그로 단계별 처리량과 지연을 확인할 수 있다.

```bash
python3 -m unittest discover -s hand/tests -t .
python3 -m hand.tools.benchmark_angle_runtime --iterations 300 --opencv-threads 1
python3 -m common.messages
python3 -m central.test_core
python3 -m central.rules
```

회귀 테스트는 보간·기하, 마스크와 픽셀 교차, 이동·안정화·만료, MQTT 계약·재접속, 관제 표시와 JPEG 재사용을 합성 입력·대역·로컬 HTTP로 검사한다. 사진 회귀는 보정 JSON에 적힌 파일명으로 `hand/20261207_095929/`의 원본 JPEG 9장을 읽는다. 원본 촬영 자료는 현재 체크아웃에서 별도로 확보해야 한다. 벤치마크의 합성 입력 시간은 구역 계산과 압축을 비교하는 데 쓴다.

2026-12-10 제출 정리에서 Windows Python 3.12로 수정 전·후 132개를 각각 실행했다. 두 실행에서 121개가 통과했고, 실패 12건(하위 테스트 포함)과 사진 누락 오류 9건이 일치했다. 기존 실패의 주요 원인은 이동·판정 불가에서 `offline` 또는 `UNAVAILABLE`을 기대하는 이전 정책과 현재 운영 코드의 차이다. 공통 MQTT 스키마 12/12, Pi C 시나리오 33/33, 중앙 규칙 90/90과 가짜 PWM 마운트 시험 11/11을 별도로 확인했다.

## 문제 해결

| 증상 | 확인 항목 |
| --- | --- |
| 카메라 점유 또는 포트 충돌 | 각도 실행기, 이전 테이프 실행기, 실시간 미리보기의 동시 실행 여부와 기존 systemd 유닛을 확인한다. 이미 촬영한 파일로 보정 구역만 확인할 때는 미리보기의 `--image`를 사용한다. |
| MQTT 관측 누락 | 실행 모드, `192.168.10.10:1883` 연결, 동일 client ID의 중복 실행, 두 토픽의 실제 수신을 확인한다. 웹 방향만 실패하면 `MQTT_HOST`와 `?admin=1`을 확인한다. |
| 모델이나 보정 로딩 실패 | RPK 고정 경로와 읽기 권한, 기본 또는 `--calibration` JSON의 9개 자세, `--motion-file`과 마운트의 쓰기 경로를 확인한다. |
| 화면에 손이 없는데 중앙에서 정지 | 이동·안정화·만료가 강제한 `signal.inner`인지 확인한다. 관제 배너는 교차 정보이고 중앙 위험 단계는 수신 신호를 따른다. |

통합 실행기가 정상 종료할 때는 MQTT 관측을 무효화한 뒤 송신기, HTTP 서버, 관제·카메라 워커와 Pi 카메라를 정리한다. [공용 MJPEG](../../common/mjpeg.py)의 JPEG 작업 스레드는 daemon이며 프로세스 수명에 따른다. 마운트는 종료 시 `unavailable`을 기록하고 홈 복귀 후 PWM을 해제한다.
