# Pi A 파일 목록

운영 명령은 `hand.imx500_angle_integrated_320`과 `hand.camera_tilt`다. 현재 디렉터리와 실행 경로는 이전 스크립트, 웹과 공통 모듈의 참조를 유지한다.

## 운영, 구성 및 호환 경로

| 파일 | 역할 |
| --- | --- |
| [imx500_angle_integrated_320.py](../imx500_angle_integrated_320.py) | 운영 진입점, IMX500 수신, V5 손 마스크 복원, MQTT 갱신 요청, 원본·관제 MJPEG |
| [camera_tilt.py](../camera_tilt.py) | Pi A 마운트 PWM, 키보드 및 Pi C 웹 MQTT 명령, Motion JSON 원자 저장 |
| [runtime/angle_zone_runtime.py](../runtime/angle_zone_runtime.py) | 교차용 마스크, 교차 우선순위, 관측 유효성과 연속 확정 |
| [runtime/angle_zones.py](../runtime/angle_zones.py) | 보정 로딩과 검증, 각도 보간, 설치 보정 |
| [runtime/hand_mqtt_runtime.py](../runtime/hand_mqtt_runtime.py) | Pi C 데이터·상태 송신 및 로컬 시험 대역 |
| [config/angle_zones_calibrated.json](../config/angle_zones_calibrated.json) | 9개 지령각 조합의 원본 영상 좌표와 검증 메타데이터 |
| [requirements-pi.txt](../requirements-pi.txt) | Pi Python 패키지 목록 |
| [__init__.py](../__init__.py), [runtime/__init__.py](../runtime/__init__.py), [tools/__init__.py](../tools/__init__.py), [tests/__init__.py](../tests/__init__.py), [legacy/__init__.py](../legacy/__init__.py) | 패키지 정의. 최상위 패키지는 이전 도구·테스트 명령의 모듈 검색 경로를 유지 |
| [angle_zones.py](../angle_zones.py) | 최상위의 이전 보간 구현. 기본 보정 경로는 이 파일 옆의 `angle_zones_calibrated.json`이며, 현재 운영 경로는 `runtime` 및 `config/`를 쓴다. 외부 호출 가능성이 있어 보존 |
| [imx500_tape_integrated_320.py](../imx500_tape_integrated_320.py) | 이전 모듈 명령과 import를 `legacy` 실행기로 연결 |

각도 실행기는 `runtime`과 [tools/angle_zone_preview.py](../tools/angle_zone_preview.py)를 호출한다. 판정 런타임도 이 도구의 Motion 읽기와 폴리곤 클리핑을 재사용한다. [common/mjpeg.py](../../common/mjpeg.py), [common/messages.py](../../common/messages.py)는 각 포트의 영상과 MQTT 규격을 제공하며, [Pi C](../../central/core.py) 및 [웹](../../web/src/config.ts)은 해당 토픽·스트림을 구독한다.

## 보정, 성능 및 테스트

| 파일 | 역할 |
| --- | --- |
| [tools/angle_zone_preview.py](../tools/angle_zone_preview.py) | 독립 읽기 전용 미리보기와 공용 Motion 읽기·다각형 클리핑 |
| [tools/capture_angle_grid.py](../tools/capture_angle_grid.py) | 서보를 9개 기준 자세로 이동해 원본 JPEG와 보정 초안 수집 |
| [tools/angle_calibration.html](../tools/angle_calibration.html) | 브라우저에서 좌표 편집·확정 후 검증용 JSON 내보내기 |
| [tools/benchmark_angle_runtime.py](../tools/benchmark_angle_runtime.py) | 합성 프레임으로 구역, 마스크, 오버레이, JPEG 단계별 시간 측정. 이전 구현 함수는 성능·픽셀 비교에 사용 |
| [tests/test_angle_zones.py](../tests/test_angle_zones.py) | 보정 JSON 검증, 비균일 격자 보간 및 기하 |
| [tests/test_angle_decisions.py](../tests/test_angle_decisions.py) | 교차 판정, 안정화·연속 신호 및 MQTT 실패 처리 |
| [tests/test_angle_integrated.py](../tests/test_angle_integrated.py) | 손 마스크 복원, 관제 표기, 카메라·판정 연결 |
| [tests/test_angle_operational.py](../tests/test_angle_operational.py) | 운영·시험 모드, Pi C 규칙과 재가동 요청 연동 |
| [tests/test_angle_performance.py](../tests/test_angle_performance.py) | 구역 픽셀 동일성, 스냅샷, JPEG 캐시와 시청자 조건 |
| [tests/test_angle_zone_preview.py](../tests/test_angle_zone_preview.py) | Motion 읽기, 클리핑, 9개 원본 사진 회귀 |
| [tests/test_retained_zones.py](../tests/test_retained_zones.py) | 이전 테이프 구역 유지 옵션 |
| [tests/test_runtime.py](../tests/test_runtime.py) | 장비·통신 대역 및 로컬 HTTP로 실행 경로, MJPEG, MQTT 계약 검증 |
| [archive/test_camera_tilt.py](../archive/test_camera_tilt.py) | 기존 루트 README가 안내하는 마운트 테스트. 가짜 PWM과 시계로 웹 명령·시간 제한·홈 복귀 검증 |

## 이전 구현과 실험

아래 파일은 개발 이력과 예전 실행 경로를 보존한다. `archive/`에는 실행 시 카메라를 열거나 MQTT를 발행하는 실험도 있다. 운영 실행기와 함께 실행하기 전에 스크립트의 입력 경로, 포트와 장비 사용을 확인한다.

| 파일 | 역할 |
| --- | --- |
| [legacy/imx500_tape_integrated_320.py](../legacy/imx500_tape_integrated_320.py), [legacy/tape_zones.py](../legacy/tape_zones.py) | 테이프 경계 기반 V5 실행기와 구역 추적기 |
| [archive/camera_web_test.py](../archive/camera_web_test.py) | 초기 Picamera2·MJPEG 실험 |
| [archive/hand_infer.py](../archive/hand_infer.py), [archive/hand_zone_test.py](../archive/hand_zone_test.py) | ONNX 이미지 분할과 고정 구역 교차 실험 |
| [archive/hand_video_test.py](../archive/hand_video_test.py), [archive/hand_video_mqtt.py](../archive/hand_video_mqtt.py), [archive/hand_pipeline_test.py](../archive/hand_pipeline_test.py) | 저장 영상 기반 ONNX 추론·MQTT 실험 |
| [archive/hand_benchmark.py](../archive/hand_benchmark.py) | CPU ONNX 저장 영상 추론과 전체 처리 시간 측정 |
| [archive/imx500_benchmark.py](../archive/imx500_benchmark.py), [archive/imx500_pipeline_benchmark.py](../archive/imx500_pipeline_benchmark.py) | IMX500 320·640 출력 수신과 V4 단계별 파이프라인 측정 |
| [archive/imx500_seg_snapshot.py](../archive/imx500_seg_snapshot.py), [archive/imx500_seg_snapshot_320.py](../archive/imx500_seg_snapshot_320.py) | IMX500 손 분할 스냅샷 |
| [archive/imx500_zone_live_320.py](../archive/imx500_zone_live_320.py), [archive/imx500_zone_overlay_320.py](../archive/imx500_zone_overlay_320.py), [archive/imx500_zone_rate_320.py](../archive/imx500_zone_rate_320.py), [archive/imx500_zone_snapshot_320.py](../archive/imx500_zone_snapshot_320.py), [archive/imx500_zone_stream_320.py](../archive/imx500_zone_stream_320.py) | IMX500 V4 고정 구역의 실시간 교차, 표시, 빈도 측정, 정지 이미지 및 웹 송신 |
| [archive/make_aruco_markers.py](../archive/make_aruco_markers.py) | 초기 표식 검토용 ArUco 마커 생성 |
| [archive/motor_smooth.py](../archive/motor_smooth.py) | 이전 PWM 키보드 구동과 각도 저장 |
| [archive/red_line_preview.py](../archive/red_line_preview.py), [archive/tape_zone_preview.py](../archive/tape_zone_preview.py) | 영상의 빨간선·테이프 검출과 미리보기 |

## 문서와 로컬 생성물

- [README.md](../README.md)는 실행·구조·연동 안내다. [ANGLE_OPERATION.md](ANGLE_OPERATION.md)는 운영과 시험, [ANGLE_ZONE_PREVIEW.md](ANGLE_ZONE_PREVIEW.md)는 재보정과 미리보기를 설명한다.
- `__pycache__/`, `*.pyc`, `camera_motion.json`, `camera_motion_*.tmp`, `hand/calibration/`은 캐시 또는 로컬 실행 산출물이다. 보정 완료본은 `hand/config/angle_zones_calibrated.json`에 있다.
- 사진 회귀용 `hand/20261207_095929/`의 JPEG·매니페스트와 운영 RPK는 별도 확보가 필요하다. 보정 촬영 도구의 새 촬영 결과는 `hand/calibration/<촬영시각>/`에 생성된다.
