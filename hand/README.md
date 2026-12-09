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
camera_tilt.py → camera_motion.json ───────────────┐
                                                v
IMX500 → CameraWorker → 손 마스크 → AngleZoneTracker → AngleDecisionRuntime
             │                         ↑                     │
             │       보정 JSON + angle_zones.py               v
             ├─ RAW JPEG → :8000                   HandMQTT(test_mode=선택)
             └─ PreviewWorker → VIEW JPEG → :8001     시험: 로컬 / 운영: Pi C
```

촬영·추론 수신, 후처리·판정, 관제 생성, 포트별 JPEG pump를 분리하고 최신 결과만 사용한다. 동일 각도·영상 크기·보정 설정의 위험구역 마스크를 캐싱한다. 손별 작은 마스크를 합친 후 원본 크기로 한 번만 확대한다. 관제 색상 마스크는 필요한 시점에 생성한다. 8001 시청자가 없으면 관제 제출·렌더링을 생략하며 같은 프레임의 JPEG bytes는 재사용하고 시청자끼리 공유한다.

## 주요 파일

| 경로 | 역할 및 유지 이유 |
| --- | --- |
| `imx500_angle_integrated_320.py` | 각도 기반 실행, 손 마스크 복원, 관제·JPEG·성능 측정. 기본은 로컬 MQTT 시험 모드 |
| `runtime/angle_zone_runtime.py` | 구역 마스크 캐싱, 교차 후보, 입력 유효성·정지 안정화·연속 검출 확정. 물리 정합은 검증하지 않음 |
| `runtime/angle_zones.py` | JSON 검증, 비균등 격자 보간, 설치 보정 |
| `config/angle_zones_calibrated.json` | 기존 9개 보정점과 원본 좌표·확인 메타데이터 |
| `tools/angle_zone_preview.py` | 독립 미리보기와 런타임 공용 Motion·상태 읽기·클리핑. 런타임은 이 모듈을 명시적으로 import |
| `runtime/hand_mqtt_runtime.py` | 운영 MQTT 계약 및 네트워크 없는 시험 클라이언트 |
| `camera_tilt.py` | GPIO12/13 PWM 마운트, 키보드·웹 방향 제어, 상태 파일 발행 |
| `legacy/imx500_tape_integrated_320.py`, `legacy/tape_zones.py` | 기존 테이프 구현. 최상위 `imx500_tape_integrated_320.py`는 기존 모듈 명령을 연결하는 호환 실행 파일 |
| `requirements-pi.txt` | 기존 의존성 목록 보존 |
| `tools/` | 독립 미리보기, 좌표 수집, HTML 캘리브레이션, 벤치마크 |
| `tests/` | 기존 단위·통합·픽셀 회귀 테스트 |
| `20261207_095929/` | 사진 회귀 시험에 필요한 원본 JPEG 9장과 촬영 manifest. 현재 작업 공간에는 없음 |
| `archive/` | 이전 ONNX·IMX500·테이프 실험 21개 파일. 외부 사용이 불확실하여 보존 |
| `__init__.py` | 이전 hand.test_* 및 도구 모듈 명령 호환 검색 경로 |

이전 문서에 있던 저장소 루트의 별도 각도 모듈·JSON·`test_angle_zones.py`는 현재 작업 공간에 없다. 현재 보간 검증은 `hand/tests/test_angle_zones.py`에서 수행한다.

## 경로와 호환 실행

저장소 루트에서 다음 기존 명령을 그대로 사용한다.

```bash
python3 -m hand.camera_tilt
python3 -m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1
python3 -m hand.imx500_tape_integrated_320
```

위 명령은 각 실행 경로를 보여 주며, 각도 실행기와 테이프 실행기를 동시에 실행하지 않는다. 각도 실행기의 `--operational`을 생략하거나 `--test-mode`를 지정하면 실제 MQTT 접속 없이 이동·정지 모두 교차 판정과 inner 2프레임 확정을 로컬에서 확인한다. 롤러 구동 전원을 물리적으로 차단한 시험 환경에서만 사용한다. 카메라는 여전히 사용하므로 PC 검증에는 아래 회귀 테스트를 사용한다. [운영 문서](docs/ANGLE_OPERATION.md)의 첫 절에 시험 명령, 강제 inner 경로, 현장 검증 및 운영 정책 전환 조건을 정리했다. 기존 운영 MQTT 안전 정지와 systemd 실행 명령은 유지한다.

보정 JSON 기본값은 `hand/config/angle_zones_calibrated.json`이다. `camera_tilt`는 기존처럼 `hand/camera_motion.json`을 원자적으로 저장하며, 각도 실행기·독립 미리보기·테이프 실행기가 모두 같은 파일을 읽는다. 기본 경로는 작업 디렉터리와 무관하게 소스 위치에서 계산한다. 각도 실행기와 미리보기의 `--calibration`, `--motion-file`로 별도 파일을 지정할 수 있다.

실제 구현은 `hand/runtime/`, `hand/tools/`, `hand/legacy/`에서 import한다. 미리보기는 `python3 -m hand.tools.angle_zone_preview`를 권장하며 기존 `python3 -m hand.angle_zone_preview`도 유지한다. `common/mjpeg.py`와 `common/messages.py`는 저장소 루트의 공용 패키지로 유지한다.

## PC 회귀 검증

저장소 루트에서 실행한다. `archive/`의 장비 실험 스크립트는 테스트 탐색 대상에 포함하지 않는다.

```bash
python3 -m unittest discover -s hand/tests -t .
git diff --check
```

현재 원본 사진 폴더 `hand/20261207_095929/`가 없어 사진 회귀 메서드에서 9개 하위 테스트 오류가 발생한다. 실제 원본 JPEG 9장 복원이 필요하며, 합성 사진이나 검증 조건 완화로 대체하지 않는다. 장비·브로커는 테스트 대역을 사용하므로 이 결과는 실제 Pi 처리 속도나 구동 검증을 의미하지 않는다.

## 의존성과 보존 후보

- 실행기 → `runtime/` → 보정 JSON 및 `tools/angle_zone_preview.py`의 Motion·클리핑 공용 함수. `runtime`과 `tools` 사이 순환 import는 없다. 공용 함수를 별도 파일로 옮기는 작업은 후속 개선 후보로 남긴다.
- `tools/benchmark_angle_runtime.py`는 실행기와 런타임을 사용한다. 비교 기준인 `legacy_masks`, `legacy_draw`는 회귀·벤치마크용이므로 중복처럼 보여도 유지한다.
- `tools/capture_angle_grid.py`는 `camera_tilt.py`를 사용하며 실제 모터를 움직인다. `tools/angle_calibration.html`은 브라우저에서 여는 독립 좌표 편집 도구다.
- `legacy/`는 공용 MQTT·MJPEG를 사용하고, `tests/`는 현재 런타임과 legacy를 함께 검증한다. 최상위 테이프 실행 파일과 `__init__.py`의 도구·테스트 검색 경로는 호환성에 필요하다.
- `hand/angle_zones.py`는 `runtime/angle_zones.py`와 기본 JSON 경로만 다른 중복 구현이다. 전자는 현재 없는 `hand/angle_zones_calibrated.json`을 기본으로 찾는다. 내부 운영 경로는 `runtime`을 사용하지만 외부 호출 여부가 불명확하므로 삭제·통합 후보로만 기록한다.
- `archive/`의 21개 실험 파일과 `legacy/`는 보존한다. 일부 archive 파일도 현재 마운트·MQTT·MJPEG를 참조하므로 미사용으로 단정해 삭제하지 않는다.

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

## 판정과 역할 분담

손 마스크와 구역 교차로 inner → middle → visible → none 순서로 현재 관측을 정한다. 각도·구역과 신선한 정지 Motion, 2초 미만 추론이 필요하며, 같은 자세에서 1초와 새로운 추론 5프레임을 모두 충족해야 판정이 유효하다. inner는 연속 2프레임으로 확정한다. 정지 후 기존 좌표 보간 구역을 그대로 복원한다.

MQTT zone은 현재 관측, signal은 현재 교차와 연속 검출의 확정값이다. 손 제거·미탐은 none 및 false 신호로 복귀하고 장치 offline으로 취급하지 않는다. Pi A의 정렬/인터록 승인 콜백과 위험 해제 래치는 제거했다. signal=false는 재가동 승인이 아니다.

Pi C/MCU의 기존 정지·잠금·재가동 요청 로직은 변경하지 않았다. 기존 Pi C는 inner 뒤 none 관측에 단계 0으로 내려가고 새 재가동 요청을 허용할 수 있으므로, 실제 구동 재연결 전에 중앙의 위험 잠금/리셋 책임을 검증해야 한다. 연결/판정 무효 상태를 Pi C 화면에서 완전히 분리하려면 계약 확장이 필요하다. 상세한 담당자 전달 사항은 운영 문서를 참조한다.

관측/통신 실기 검증은 롤러 구동 전원과 제어 연결을 물리적으로 분리한 상태에서 진행한다. 기존 systemd 서비스와 --operational을 유지하며 별도 시험 브로커나 실행 파일을 추가하지 않는다.
