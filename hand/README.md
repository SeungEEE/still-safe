# Pi A — 손 감지 및 각도 기반 위험구역

Pi A는 IMX500 AI 카메라의 손 세그멘테이션 결과와 카메라 지령각에 대응하는 위험구역을 비교하고 원본·관제 영상을 제공한다. 기존 운영 경로에서는 Pi C에 MQTT로 상태를 전달하며 롤러 제어와 최종 대응은 중앙 장치 담당이다.

운영 대상은 `imx500_angle_integrated_320.py`다. 기존 `--operational`을 유지하며, Pi A는 현재 손 관측·구역 판정·MQTT 송신을 담당한다. 재가동 승인과 정지 잠금은 Pi C/MCU 책임이다. 정상 손 미검출도 none으로 송신하고 online을 유지한다. 이동·추론 만료 등 판정 불가 상태에서도 연결과 heartbeat를 유지하며 기존 `signal.inner=true`로 안전 정지한다. [ANGLE_OPERATION.md](docs/ANGLE_OPERATION.md)에 최종 동작, Pi C 연동 제약과 전원 자동 실행 확인 절차를 정리했다.

롤러 구동 전원을 물리적으로 차단한 상태에서 중앙까지 실제 교차 신호를 검증하려면 아래 별도 시험 옵션을 사용한다. 차단 확인 인자는 하드웨어 인터록이 아니며 중앙이 START/UNLOCK을 허용할 수 있으므로 시험 내내 전원 차단을 유지한다. `--operational` 또는 `--test-mode`와 병용할 수 없다.

```bash
python3 -m hand.imx500_angle_integrated_320 --isolated-mqtt-trial --confirm-roller-power-isolated --conf 0.75 --opencv-threads 1
```

기존 MQTT 규격·ONLINE/heartbeat·inner 2프레임 확정·오류 시 정지를 유지한다. 후처리/송신 사이 Motion 변경도 정지한다. [운영 문서 첫 절](docs/ANGLE_OPERATION.md)에 872df06의 모든 강제 위험 경로와 패킷·중앙 대조 절차를 정리했다. 운영 이동 정지는 유지하며 실제 각도/영상 동기화 검증 전 물리 구동을 허용하지 않는다.

## 시스템 구조

```text
camera_tilt.py → camera_motion.json → runtime/camera_motion.py
                                                ↓
IMX500 → CameraWorker → 손 마스크 → AngleZoneTracker → AngleDecisionRuntime
             │                         ↑                     │
             │       보정 JSON + runtime/angle_zones.py               v
             ├─ RAW JPEG → :8000                   HandMQTT(test_mode=선택)
             └─ PreviewWorker → VIEW JPEG → :8001     시험: 로컬 / 운영: Pi C
```

촬영·추론 수신, 후처리·판정, 관제 생성, 포트별 JPEG pump를 분리하고 최신 결과만 사용한다. 동일 각도·영상 크기·보정 설정의 위험구역 마스크를 캐싱한다. 손별 작은 마스크를 합친 후 원본 크기로 한 번만 확대한다. 관제 색상 마스크는 필요한 시점에 생성한다. 8001 시청자가 없으면 관제 제출·렌더링을 생략하며 같은 프레임의 JPEG bytes는 재사용하고 시청자끼리 공유한다.

## 주요 파일

| 경로 | 역할 및 유지 이유 |
| --- | --- |
| `imx500_angle_integrated_320.py` | 각도 기반 실행, 손 마스크 복원, 관제·JPEG·성능 측정. 기본은 로컬 MQTT 시험 모드 |
| `runtime/angle_zone_runtime.py` | 구역 마스크 캐싱, 교차 후보, 입력 유효성·정지 안정화·연속 검출 확정. 물리 정합은 검증하지 않음 |
| `runtime/angle_zones.py` | JSON 검증, 비균등 격자 보간, 설치 보정, 원본 픽셀 경계 클리핑 |
| `config/angle_zones_calibrated.json` | 기존 9개 보정점과 원본 좌표·확인 메타데이터 |
| `runtime/camera_motion.py` | 원자적으로 교체되는 마운트 상태 읽기, 파일 세대 캐시, 지령각·시각 검사 |
| `tools/angle_zone_preview.py` | 포트 8002의 독립 미리보기와 이전 Motion·클리핑 import 경로 |
| `runtime/hand_mqtt_runtime.py` | 운영 MQTT 계약 및 네트워크 없는 시험 클라이언트 |
| `camera_tilt.py` | GPIO12/13 PWM 마운트, 키보드·웹 방향 제어, 상태 파일 발행 |
| `legacy/imx500_tape_integrated_320.py`, `legacy/tape_zones.py` | 기존 테이프 구현. 최상위 `imx500_tape_integrated_320.py`는 기존 모듈 명령을 연결하는 호환 실행 파일 |
| `requirements-pi.txt` | 기존 의존성 목록 보존 |
| `tools/` | 독립 미리보기, 좌표 수집, HTML 캘리브레이션, 벤치마크 |
| `tests/` | 기존 단위·통합·픽셀 회귀 테스트 |
| `20261207_095929/` | 사진 회귀 시험에 필요한 원본 JPEG 9장과 촬영 manifest. 현재 작업 공간에는 없음 |
| `archive/` | 이전 ONNX·IMX500·테이프 실험 21개 파일. 외부 사용이 불확실하여 보존 |
| `angle_zones.py` | 보정 파일을 모듈 옆에서 찾는 이전 import 경로 |
| `__init__.py` | 이전 hand.test_* 및 도구 모듈 명령 호환 검색 경로 |
| `docs/` | 설치된 서비스 확인, 운영·시험 조건, 보정 도구 안내 |

이전 문서에 있던 저장소 루트의 별도 각도 모듈·JSON·`test_angle_zones.py`는 현재 작업 공간에 없다. 현재 보간 검증은 `hand/tests/test_angle_zones.py`에서 수행한다.

## 경로와 호환 실행

저장소 루트에서 다음 기존 명령을 그대로 사용한다.

```bash
python3 -m hand.camera_tilt
python3 -m hand.imx500_angle_integrated_320
python3 -m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1
python3 -m hand.imx500_tape_integrated_320
```

카메라 실행기는 위 세 명령 중 하나만 사용한다. 마운트는 별도 프로세스에서 실행한다. 각도 실행기의 `--operational`을 생략하거나 `--test-mode`를 지정하면 실제 MQTT 접속 없이 이동·정지 모두 교차 판정과 inner 2프레임 확정을 로컬에서 확인한다. 롤러 구동 전원을 물리적으로 차단한 시험 환경에서만 사용한다. 카메라는 여전히 사용하므로 PC 검증에는 아래 회귀 테스트를 사용한다. [운영 문서](docs/ANGLE_OPERATION.md)의 첫 절에 시험 명령, 강제 inner 경로, 현장 검증 및 운영 정책 전환 조건을 정리했다. 기존 운영 MQTT 안전 정지와 systemd 실행 명령은 유지한다.

보정 JSON 기본값은 `hand/config/angle_zones_calibrated.json`이다. `camera_tilt`는 기존처럼 `hand/camera_motion.json`을 원자적으로 저장하며, 각도 실행기·독립 미리보기·테이프 실행기가 모두 같은 파일을 읽는다. 기본 경로는 작업 디렉터리와 무관하게 소스 위치에서 계산한다. 각도 실행기와 미리보기의 `--calibration`, `--motion-file`로 별도 파일을 지정할 수 있다.

실제 구현은 `hand/runtime/`, `hand/tools/`, `hand/legacy/`에서 import한다. 미리보기는 `python3 -m hand.tools.angle_zone_preview`를 권장하며 기존 `python3 -m hand.angle_zone_preview`도 유지한다. `common/mjpeg.py`와 `common/messages.py`는 저장소 루트의 공용 패키지로 유지한다.

## 보정 및 성능 도구

`capture_angle_grid`로 원본 JPEG와 촬영 목록을 모으고 HTML 편집기에서 동일한 물리 꼭짓점 번호를 지정한다. 최종 JSON을 런타임에 적용하기 전에 독립 미리보기에서 보간 구역을 확인한다. 촬영 도구는 서보를 실제로 움직인다. 전원 차단과 촬영·편집·미리보기 절차는 [미리보기 및 보정 문서](docs/ANGLE_ZONE_PREVIEW.md)를 참조한다.

```bash
python3 -m hand.tools.benchmark_angle_runtime --iterations 300 --opencv-threads 1
python3 -m hand.imx500_angle_integrated_320 --thread-info
```

벤치마크는 합성 입력으로 전후처리 단계의 실행 시간을 측정한다. Pi에서의 하드웨어 추론·송신 지연을 확인하려면 실기 로그를 사용한다.

## PC 회귀 검증

저장소 루트에서 실행한다. `archive/`의 장비 실험 스크립트는 테스트 탐색 대상에 포함하지 않는다.

```bash
python3 -m unittest discover -s hand/tests -t .
git diff --check
```

| Windows PC 실행 | 전체 테스트 | 기존 실패 | 원본 JPEG 누락 오류 |
| --- | ---: | ---: | ---: |
| 변경 전 `accaf31` | 132 | 12 | 9 |
| 리팩토링 이후 | 135 | 12 | 9 |

실패 수는 하위 테스트를 포함한다. 기존 실패는 이동 관제의 UNAVAILABLE 및 무효 판정의 offline 기대 등 현재 정책과 다른 기대값에서 발생한다. 오류 9건은 `hand/20261207_095929/`에 원본 JPEG가 없어 발생한다. 원본 자료를 복원한 뒤 사진 회귀를 다시 실행한다. 장비·브로커 대신 테스트 대역을 사용했으며 Raspberry Pi의 처리 속도, 물리 정합, 정지 성능과 실제 재가동 판단은 현장에서 확인해야 한다.

## 의존성과 이전 구현

- 각도 실행기와 미리보기 모두 `runtime/camera_motion.py`의 상태 읽기와 `runtime/angle_zones.py`의 기하 함수를 사용한다. 기존 도구 경로에서 가져오는 `Motion`, `read_motion`, `clip_polygon`은 같은 객체를 가리킨다.
- `tools/benchmark_angle_runtime.py`는 실행기와 런타임을 사용한다. 비교 기준인 `legacy_masks`, `legacy_draw`는 회귀·벤치마크용이므로 중복처럼 보여도 유지한다.
- `tools/capture_angle_grid.py`는 `camera_tilt.py`를 사용하며 실제 모터를 움직인다. `tools/angle_calibration.html`은 브라우저에서 여는 독립 좌표 편집 도구다.
- `legacy/`는 공용 MQTT·MJPEG를 사용하고, `tests/`는 현재 런타임과 legacy를 함께 검증한다. 최상위 테이프 실행 파일과 `__init__.py`의 도구·테스트 검색 경로는 호환성에 필요하다.
- `hand/angle_zones.py`는 별도의 기본 JSON 경로인 `hand/angle_zones_calibrated.json`을 사용한다. 현재 체크아웃에 그 경로의 JSON이 없다. 외부 호출이 제공하는 폴더 배치나 설치 보정값을 확인할 수 있어야 두 보간 모듈의 통합을 검토할 수 있다.
- `archive/`의 21개 파일은 성능·판정 비교, 모의 제어 검증과 과거 실행 재현에 쓰인다. 일부는 import할 때 카메라·MQTT를 시작하므로 소스를 읽거나 구문 검사로만 검토한다. `test_camera_tilt.py`는 가상 PWM·시계·웹 명령으로 검증하는 독립 예외다.

| 보관 파일 | 역할 |
| --- | --- |
| `camera_web_test.py`, `red_line_preview.py`, `tape_zone_preview.py` | 영상 제공, 빨간 테이프 경계, 위험·경고 띠 표시 실험 |
| `hand_infer.py`, `hand_zone_test.py`, `hand_pipeline_test.py` | 저장 이미지 추론, 고정 구역 판정, 시험 토픽 송신 |
| `hand_video_test.py`, `hand_video_mqtt.py`, `hand_benchmark.py` | 영상 입력과 ONNX 관제, MQTT 송신, 구간별 성능 측정 |
| `imx500_benchmark.py`, `imx500_pipeline_benchmark.py`, `imx500_zone_rate_320.py` | IMX500 크기별·구간별 처리량과 교차 처리율 측정 |
| `imx500_seg_snapshot.py`, `imx500_seg_snapshot_320.py`, `imx500_zone_snapshot_320.py` | 단일 프레임 추론의 마스크와 교차 확인 |
| `imx500_zone_live_320.py`, `imx500_zone_stream_320.py`, `imx500_zone_overlay_320.py` | V4 고정 구역의 실시간 교차, 관제, MQTT 연동 |
| `make_aruco_markers.py`, `motor_smooth.py`, `test_camera_tilt.py` | 마커 생성, PWM·마운트 실험, 가상 장치 회귀 |

## 모델 및 환경

- V5 YOLO11n-seg INT8, 입력 320×320, 손 클래스 0. confidence 0.75, OpenCV threads 1.
- 기존 모델: `/home/linux/models/imx500/v5_320/packaged/network.rpk`.
- 원본: 640×480 RGB888, 설정 30 FPS, `buffer_count=4`.
- 센서 crop·추론 ROI: `(0, 0, 4056, 3040)` 유지.
- Pi에는 기존 Picamera2·IMX500 지원 환경, NumPy, OpenCV, paho-mqtt가 필요하다. 마운트에는 `rpi_hardware_pwm`와 기존 PWM 설정·배선이 필요하다.
- PC 시험은 NumPy·OpenCV를 사용하며 Pi 하드웨어와 브로커는 대체한다. `threadpoolctl` 설치 시 실제 BLAS pool 정보도 확인할 수 있다.

`requirements-pi.txt`는 기존 목록이며 Picamera2·PWM 시스템 의존성 전체를 설치하는 스크립트가 아니다. 기존 Pi 환경과 대조하고, 제출 정리를 위해 패키지 재설치나 모델 재변환을 하지 않는다.

## 위험구역 생성

JSON은 원본 640×480 픽셀 좌표의 pan `(5, 30, 65)` × tilt `(120, 135, 150)` 9개 조합을 저장한다. 실제 각도 간격에 따른 쌍선형 보간을 적용하며 범위 밖 외삽은 거부한다. inner는 위험구역, middle은 바깥 한쪽의 독립 경고 띠다.

물리 꼭짓점 번호와 공유 경계를 일관되게 유지해야 한다. 로딩 시 유한 좌표·꼭짓점 순서·볼록성·공유 경계·확인 메타데이터를 검사하고 보간·보정 후에도 도형을 검증한다. 원본 좌표는 보존하고 렌더링에서 화면 경계와 교차 클리핑한다. 공유 경계 픽셀은 inner에 우선 귀속한다.

설치 보정은 `runtime/angle_zones.py`에 유지한다: `ZONE_Y_OFFSET=-35`, `INNER_BACK_EXTRA=100`, `INNER_LEFT_EXTRA=30`, `INNER_RIGHT_EXTRA=0`, `MIDDLE_FRONT_EXTRA=10`, `BOUNDARY_LEFT_OFFSET=-25`, `BOUNDARY_RIGHT_OFFSET=0`. 이번 정리에서 JSON 및 보정값을 변경하지 않았다.

## MQTT와 판정 역할

| 경로 | 계약 |
| --- | --- |
| `stillsafe/hand` | `v`, `ts`, `seq`, `zone`, `signal`, `hands`, `danger_pixels`, `warning_pixels`. QoS 0, retain false, `zone`·`signal` 변경 또는 1초 하트비트 |
| `stillsafe/status/hand` | `online` / `offline`. QoS 1, retain true, Last Will은 `offline` |
| `stillsafe/mount/cmd` | 웹 방향 또는 중앙 복귀 명령. 오래된 명령·retain 명령은 마운트에서 처리하지 않는다 |

연결 중 유효한 계산이 없으면 강제 `signal.inner=true`를 유지한다. 운영 MQTT와 격리 시험은 실제 브로커를 사용하며 로컬 시험은 최근 100건을 프로세스 메모리에 보관한다. 현재 관제 배너는 화면의 교차와 손 개수를 보여 주고, MQTT 신호는 중앙의 정지 정책에 사용한다.

손 마스크와 구역 교차로 inner → middle → visible → none 순서로 현재 관측을 정한다. 각도·구역과 신선한 정지 Motion, 2초 미만 추론이 필요하며, 같은 자세에서 1초와 새로운 추론 5프레임을 모두 충족해야 판정이 유효하다. inner는 연속 2프레임으로 확정한다. 정지 후 기존 좌표 보간 구역을 그대로 복원한다.

MQTT zone은 현재 관측, signal은 현재 교차와 연속 검출의 확정값이다. 손 제거·미탐은 none 및 false 신호로 복귀하고 장치 offline으로 취급하지 않는다. Pi A의 정렬/인터록 승인 콜백과 위험 해제 래치는 제거했다. signal=false는 재가동 승인이 아니다.

Pi C/MCU의 기존 정지·잠금·재가동 요청 로직은 변경하지 않았다. 기존 Pi C는 inner 뒤 none 관측에 단계 0으로 내려가고 새 재가동 요청을 허용할 수 있으므로, 실제 구동 재연결 전에 중앙의 위험 잠금/리셋 책임을 검증해야 한다. 연결/판정 무효 상태를 Pi C 화면에서 완전히 분리하려면 계약 확장이 필요하다. 상세한 담당자 전달 사항은 운영 문서를 참조한다.

관측/통신 실기 검증은 롤러 구동 전원과 제어 연결을 물리적으로 분리한 상태에서 진행한다. 기존 systemd 서비스와 --operational을 유지하며 별도 시험 브로커나 실행 파일을 추가하지 않는다.
