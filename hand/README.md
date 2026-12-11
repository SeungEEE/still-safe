# StillSafe Pi A 손 끼임 감지

Pi A는 롤러 주변 작업자의 손을 분할하고 위험구역과의 교차를 감지한다. Raspberry Pi 4에서 Sony IMX500 AI Camera의 추론 결과를 처리하고, Pan/Tilt 카메라의 지령각에 맞춰 위험구역을 갱신한다. Pi C는 MQTT 관측을 받아 위험 단계와 롤러 제어를 결정한다. 브라우저에서는 Pi A의 원본과 관제 영상을 볼 수 있다.

## 시스템 구조

```mermaid
flowchart LR
    Keys["터미널 방향키"] --> Tilt
    subgraph PiA["Pi A · Raspberry Pi 4"]
        Cam["Sony IMX500<br/>V5 YOLO11n-seg"] --> Worker["Picamera2<br/>영상과 추론 출력 수신"]
        Tilt["Pan/Tilt PWM 제어"] --> State["camera_motion.json"]
        State --> Zones["지령각 기반 위험구역"]
        Calibration["3×3 보정 JSON"] --> Zones
        Worker --> Mask["손 마스크 복원"]
        Mask --> Decision["손과 구역의 교차 · 연속 프레임 판정"]
        Zones --> Decision
        Worker --> Raw["원본 MJPEG :8000"]
        Decision --> View["관제 MJPEG :8001"]
    end
    Decision -->|"MQTT :1883"| PiC["Pi C · 브로커와 중앙통제"]
    PiC -->|"정지·재가동 제어"| MCU["MCU"]
    Raw --> Web["브라우저 · Pi C 웹 :8080"]
    View --> Web
    PiC -->|"MQTT 웹소켓 :9001"| Web
    Web -->|"카메라 방향·홈 명령"| PiC
    PiC -->|"stillsafe/mount/cmd"| Tilt
```

## 모델과 실행 환경

- 모델은 **V5 YOLO11n-seg**다. 입력은 **320×320**, 클래스는 **hand(0)** 하나이며, INT8 양자화 후 IMX500용 RPK로 배포한다. 운영 기본 신뢰도는 **0.75**, OpenCV 스레드는 **1개**다.
- Pi A에는 Raspberry Pi OS의 카메라·IMX500 지원 환경, Python 3.10 이상, `Picamera2`, NumPy, OpenCV, Paho MQTT 2.x가 필요하다. 카메라 마운트는 `rpi_hardware_pwm`, `pwm-2chan` 설정, GPIO12/13의 Pan/Tilt 서보를 사용한다. `threadpoolctl`은 BLAS 스레드 정보 출력용 선택 의존성이다. [기존 패키지 목록](requirements-pi.txt)
- `network.rpk`와 학습 가중치는 Git에 포함되어 있지 않다. 팀의 V5 배포본을 받아 Pi A의 **`/home/linux/models/imx500/v5_320/packaged/network.rpk`**에 배치한다. RPK를 다시 준비할 때는 팀 Drive의 `StillSafe_Hand/04_Deployment/IMX500/`에 기록된 V5 320 내보내기 결과의 `packerOut.zip`을 받아 기존 IMX500 패키징 환경에서 RPK를 생성한다. 런타임은 위 고정 경로를 읽는다. [V5 학습·양자화·내보내기 노트북](../hand/hand_training/27_v5_glove_replay_training_imx500_quantization_320.ipynb)

## 설치 및 실행

기존 Pi Python 환경에서 아래 명령으로 의존성과 모델을 확인한다. 명령은 저장소 루트 기준이다. 새 Python 환경을 준비할 때는 카메라·IMX500 시스템 환경과 PWM 구성을 먼저 갖추고, Pi에서 사용한 호환 Python에 `python3 -m pip install -r hand/requirements-pi.txt`로 목록을 설치한다. `Picamera2`와 `rpi_hardware_pwm`은 이 목록에 따로 포함되어 있지 않으므로 위 환경에서 가져올 수 있어야 한다. Pi C의 MQTT 브로커 기본 주소는 `192.168.10.10:1883`이다.

```bash
python3 -c "import cv2, numpy, paho.mqtt.client, rpi_hardware_pwm; from picamera2.devices import IMX500"
test -r /home/linux/models/imx500/v5_320/packaged/network.rpk
```

수동 운영은 별도 터미널에서 마운트와 감지를 하나씩 실행한다. 같은 카메라나 PWM을 쓰는 기존 서비스와 수동 실행의 중복 여부를 먼저 확인한다.

```bash
python3 -m hand.camera_tilt
python3 -m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1
```

`--operational`을 생략하거나 `--test-mode`를 쓰면 판정 결과를 로컬 MQTT 대역에 기록한다. 이 모드에서도 카메라와 영상 서버를 사용한다. 실제 Pi C까지 연결하는 전원 차단 시험과 PC 회귀 절차는 운영 문서에 있다. 마운트의 웹 명령 구독에만 `MQTT_HOST`를 지정할 수 있다. 손 판정 송신 주소는 `HandMQTT.HOST`에 고정되어 있다. 웹의 브로커·영상 주소는 `VITE_MQTT_URL`, `VITE_CAM_A_LAN`, `VITE_CAM_A_WIFI` 또는 URL 설정을 따른다. [운영·시험 절차](docs/ANGLE_OPERATION.md) · [웹 설정](../web/src/config.ts)

자동 실행은 Pi A에 설치된 `stillsafe-hand`, `stillsafe-tilt` 유닛을 확인한다. 저장소의 [deploy](../deploy/)에는 이 두 유닛의 원본이 없다. 설치 유닛의 `WorkingDirectory`와 `ExecStart`를 위 명령과 대조하고 `is-enabled`로 부팅 시 실행 설정을 확인한다. [systemd 확인·자동 실행 절차](docs/ANGLE_OPERATION.md#systemd)

```bash
systemctl cat stillsafe-hand stillsafe-tilt
systemctl is-enabled stillsafe-hand stillsafe-tilt
```

## 판정과 보정

1. 카메라의 영상 crop과 추론 ROI를 같은 센서 영역으로 맞춘다. 모델 마스크를 박스로 잘라 손 전체의 합집합을 구한 뒤 원본 **640×480**으로 확대한다.
2. **Pan 5~65°**, **Tilt 120~150°**, 홈 **(30°, 135°)**를 사용한다. [보정 JSON](config/angle_zones_calibrated.json)은 Pan **5·30·65°** × Tilt **120·135·150°**의 원본 픽셀 좌표를 담는다. 각도 사이에서는 주변 격자점의 대응 꼭짓점을 실제 각도 간격으로 이중선형 보간한다. 각 축의 변화가 중간 자세에도 이어지며 Pan의 25°·35° 구간을 각각 반영한다.
3. 설치 보정 후 다각형을 이미지 경계에 맞춰 마스크로 만든다. 손 합집합과 겹치는 픽셀을 두 구역에서 각각 세고 **inner → middle → visible → none** 순으로 대표 구역을 정한다. 공유 경계 픽셀은 inner에 속한다.
4. 운영에서는 같은 정지 자세에서 **1초와 새 추론 5프레임**이 모두 필요하다. 유효 관측에서 inner는 **연속 2프레임**으로 확정하며 middle은 현재 교차를 반영한다. 이동 중에는 유효한 교차를 표시하거나 전송할 수 있으며 운영 정지 신호 `signal.inner=true`를 유지한다. 자세 오류와 추론 만료에도 정지 신호를 보낸다.

마운트는 `camera_motion.json`에 `state`, Unix 초 `timestamp`, `angles.pan/tilt`를 기록한다. 지령각은 실측 자세와 차이가 날 수 있다. JSON 필드, 9개 자세 촬영, 꼭짓점 지정과 재보정 검증은 [각도 보정·미리보기](docs/ANGLE_ZONE_PREVIEW.md)를 따른다.

## MQTT와 웹 관제

| 토픽 | 내용 |
| --- | --- |
| `stillsafe/hand` | 손 관측 JSON. 구역·신호 변경 시 또는 1초 하트비트로 송신한다. QoS 0, 비보존 |
| `stillsafe/status/hand` | 문자열 `online` / `offline`. QoS 1, 보존. 비정상 연결 종료 유언은 `offline` |
| `stillsafe/mount/cmd` | 마운트가 구독하는 웹 방향 `{"x":-1,"y":0}` 또는 홈 `{"home":true}` |

```json
{"v":1,"seq":42,"ts":1796860800.125,"zone":"inner","signal":{"inner":false,"middle":true},"hands":2,"danger_pixels":18,"warning_pixels":7}
```

`v`는 규격 버전, `seq`는 발행 순번, `ts`는 메시지 생성 시각(Unix 초), `hands`는 유효 검출 수다. `danger_pixels`와 `warning_pixels`는 각 구역과 겹친 원본 영상의 픽셀 수다. `zone`은 현재 교차 관측이며 `signal`은 Pi C가 사용하는 경고·정지 신호다. 예시는 inner에 닿은 첫 유효 프레임이면서 middle에도 손이 닿은 경우다. 정지 잠금과 재가동 승인은 Pi C와 MCU가 맡는다. [공통 MQTT 스키마](../common/messages.py) · [Pi C 연동](../central/README.md)

| `zone` | Pi A 관제 배너 | 뜻 |
| --- | --- | --- |
| `none` | `NO HAZARD DETECTED` (SAFE에 해당) | 유효 추론에서 손 미검출 |
| `visible` | `NO HAZARD DETECTED` (SAFE에 해당) | 손 검출, 두 구역과 교차 없음 |
| `middle` | `WARNING` | 경고 띠 교차 |
| `inner` | `DANGER` | 위험구역 교차 |
| 표시할 관측 없음 | `UNAVAILABLE` | 초기 안정화, 유효하지 않은 자세 또는 추론 등 |

- 원본은 `http://<Pi-A-IP>:8000/`, 관제는 `http://<Pi-A-IP>:8001/`에서 본다. 스트림 주소는 각 포트의 `/stream.mjpg`다. Pi C 웹은 `http://<Pi-C-IP>:8080/`이고 브라우저가 Pi A에서 직접 영상을 받는다.
- Pi A 터미널에서 방향키 또는 `W A S D`로 움직이고, `C`로 홈, `Q`로 종료한다. Pi C 웹에서 `?admin=1`을 붙이면 방향 버튼·방향키·WASD·C를 쓸 수 있다. 웹 명령이 0.5초 동안 끊기면 방향 제어를 멈춘다. [웹 조작](../web/README.md#카메라-방향-버튼-관리자만-admin1)
- 관제는 교차 구역을, 중앙은 MQTT 신호를 표시한다. 이동 중 관제가 무위험 색이어도 중앙은 정지 상태를 표시할 수 있다.

## 폴더와 읽는 순서

```text
hand/
├── README.md, requirements-pi.txt, __init__.py
├── imx500_angle_integrated_320.py   # 각도 기반 운영 진입점
├── camera_tilt.py                  # PWM 마운트·상태 파일
├── angle_zones.py                  # 이전 보간 import 경로
├── imx500_tape_integrated_320.py    # 테이프 실행 호환 경로
├── runtime/                       # 보간, 교차·안정화, MQTT
├── config/                        # 확정된 3×3 보정 JSON
├── tools/                         # 보정 촬영·편집·미리보기, 벤치마크
├── tests/                         # PC 회귀
├── legacy/                        # 테이프 실행기·구역 판정
├── archive/                       # 초기 ONNX·IMX500·테이프·ArUco 실험
└── docs/                          # 운영·보정·파일 목록
```

[운영 진입점](imx500_angle_integrated_320.py)에서 영상·추론이 어떻게 흘러가는지 보고, [판정 런타임](runtime/angle_zone_runtime.py), [보간](runtime/angle_zones.py), [MQTT 송신기](runtime/hand_mqtt_runtime.py) 순으로 읽으면 된다. 전체 파일과 호환 경로는 [파일 목록](docs/FILE_INVENTORY.md)에 있다.

이전 테이프 구현의 호환 실행 명령은 `python3 -m hand.imx500_tape_integrated_320`이다. 테이프 시험은 같은 카메라와 포트를 쓰는 각도 실행기와 분리해 실행한다.

## 개발 과정과 검증

EgoHands로 초기 손 분할 모델을 학습하고 실제 작업환경 손 데이터로 학습 범위를 넓혔다. V4는 실제 환경 데이터에 EgoHands 표본을 다시 섞는 Replay를 사용했다. V5는 장갑 데이터를 추가하고 실제 환경·EgoHands Replay를 함께 사용했다. 640/320 입력과 IMX500 변환을 비교한 뒤 최종 운영에는 320 입력의 V5 INT8과 각도 기반 구역을 적용했다. 위험구역은 ArUco 표식 실험에서 테이프 검출로, 이후 3×3 지령각 보간 방식으로 발전했다. 최종 방식은 테이프가 손에 가려져도 보정과 지령각으로 구역을 복원한다. [초기 학습](../hand/hand_training/01_v1_egohands_preprocessing_training_640.ipynb) · [V4 Replay](../hand/hand_training/21_v4_replay_ab_experiments_final_training_640.ipynb) · [V5 학습](../hand/hand_training/27_v5_glove_replay_training_imx500_quantization_320.ipynb)

V5 320 INT8 변환 모델의 노트북 평가에서 Mask mAP50 / mAP50–95는 **Real_Test170 99.00% / 83.94%**, **New_Test46 95.82% / 81.46%**였다. 초기 Pi 4의 저장 영상 100프레임 ONNX 실측은 **1.56 FPS**였다. 최종 각도 운영 경로의 Pi 실측 로그는 확인하지 못했다. 카메라 설정값은 30 FPS다. 측정 조건과 PC 테스트 범위는 운영 문서에 있다. [V5 평가 기록](../hand/hand_training/28_v5_imx500_quantization_evaluation_real_glove_320.ipynb) · [성능과 검증](docs/ANGLE_OPERATION.md#성능과-검증)

```bash
python3 -m unittest discover -s hand/tests -t .
```

## 문제 해결과 한계

- **카메라를 열 수 없음** → 각도 실행기, 테이프 실행기, 실시간 독립 미리보기와 서비스 중복 실행을 확인한다.
- **관측이 오지 않음** → Pi A와 Pi C의 브로커 주소·네트워크·토픽을 확인한다. 로컬 시험의 MQTT 결과는 프로세스 안에만 기록된다.
- **구역이 표시되지 않음** → 모델 읽기 권한, `--calibration` 경로, 9개 자세의 확정 데이터, `camera_motion.json`의 갱신과 지령각 범위를 확인한다. [운영 문제 해결](docs/ANGLE_OPERATION.md#문제-해결)

PC 테스트는 합성 입력·장비 대역으로 코드를 검증한다. 설치 위치, 서보 지령과 실제 촬영 자세의 차이, 장갑·가림·조명에 따른 오탐·미탐, 실제 장치 정지 지연은 현장 검증이 필요하다. StillSafe Pi A는 산업용 안전 인증을 받지 않은 프로젝트 프로토타입이다.
