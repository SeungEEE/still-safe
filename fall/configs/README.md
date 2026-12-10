# configs/

개발 PC 오프라인 학습 파이프라인(`fall_training/`)과 Raspberry Pi 4 실시간 추론(`deploy/`)이 **100% 동일한 하이퍼파라미터·임계값·통신 규격**을 참조하도록 관리하는 단일 설정(Single Source of Truth, SSOT) 폴더입니다. Raspberry Pi 4 배포 시 `core/`, `deploy/`와 함께 복사하여 사용합니다.

---

## 파일 설명

* `config.py` — 프로젝트 경로, Stage 1/2 모델 경로, 전처리·시계열 하이퍼파라미터, MQTT/GPIO 통신 규격, 3-State 상태 머신 임계값 및 작업 구역(ROI)·다중 인원 트래커 설정 상수 정의 (실행 로직 없음)
* `__init__.py` — `configs` 패키지 초기화 파일

---

## 주요 설정 그룹 (`config.py`)

| 설정 그룹 | 주요 상수 | 기본값 / 규격 | 역할 |
| :--- | :--- | :--- | :--- |
| **경로 (SSOT)** | `BASE_DIR`, `PROCESSED_PATH` | `fall/`, `data/processed/stage3_dataset.npz` | 프로젝트 루트 자동 계산 및 통합 학습 데이터셋 경로 |
| **모델 경로** | `POSE_ONNX_PATH`, `FALL_ONNX_PATH` | `deploy/models/yolo26n-pose_field_ft_int8.onnx`, `deploy/models/fall_stgcn_le.onnx` | Raspberry Pi 4 실배포용 Stage 1/2 ONNX 경로 (PC 학습 가중치 경로 `TRAIN_MODEL_DIR`과 분리) |
| **전처리 · 시계열** | `IMG_SIZE`, `TARGET_FPS`, `WINDOW_SIZE`, `STRIDE`, `NUM_FEATURES` | `320`, `10 FPS`, `20` (`2.0s`), `2`, `38` | YOLO 입력 해상도, Stage 2 입력 텐서 규격 `(B, 38, 20)` 및 슬라이딩 간격 |
| **검출 · 클래스** | `CONF_THRESH`, `PERSON_CONF_THRESH`, `IOU_THRESH`, `CLASS_NAMES` | `0.3`, `0.5`, `0.7`, `["normal", "falling", "fallen"]` | 관절 유효 신뢰도(학습·추론 공용), 사람 박스 최소 신뢰도, 1단계 IoU NMS 임계값 |
| **MQTT · GPIO** | `MQTT_HOST`, `MQTT_PORT`, `TOPIC_FALL`, `TOPIC_STATUS`, `GPIO_FALL_PIN`, `FALL_CONFIRM_SEC` | `192.168.20.18` (환경변수 `MQTT_HOST`, 유선 `192.168.10.10`), `1883`, `stillsafe/fall`, `stillsafe/status/fall`, `GPIO17`, `5.0s` | 중앙 관제(`Pi C`) 연동 토픽 및 물리적 안전 인터록 (`HIGH`=안전, `5.0s` 확정 시 `LOW`=위험) |
| **상태 머신** | `TRIGGER_STREAK`, `STATIC_LYING_FRAMES`, `RECOVER_FRAMES`, `LOST_GRACE_FRAMES` | `2` (`0.2s`), `30` (`3.0s`), `10` (`1.0s`), `15` (`1.5s`) | `FallStateTracker` (`NORMAL` / `FALLING` / `FALLEN`) 전이·복귀·가림 유예 프레임 수 |
| **자세 기하 임계값** | `LYING_TORSO_DEG`, `LYING_ASPECT_RATIO`, `STAND_TORSO_DEG`, `STAND_ASPECT_RATIO`, `STATIC_MOTION_THRESH` | `50.0°`, `1.0`, `45.0°`, `1.3`, `0.05` | 누움/기립 판정 몸통 각도·종횡비(H/W) 및 정적 방치 움직임 상한 |
| **ROI · 다중 트래커** | `WORK_ZONE_ROI`, `MIN_BOX_AREA_RATIO`, `TRACK_MATCH_THRESH`, `TRACK_MAX_MISSED` | `(0.0, 0.0, 1.0, 1.0)`, `0.005`, `0.25`, `10` (`1.0s`) | 정규화 작업 구역 좌표, `0.5%` 미만 노이즈 박스 제거, 혼합 매칭 임계값 및 미검출 트랙 유예 |

---

## 환경변수 및 주의사항

* **MQTT 브로커 전환:** `MQTT_HOST`·`MQTT_PORT` 환경변수로 런타임에 브로커 주소를 덮어쓸 수 있습니다. (예: 유선 LAN `eth0` 운용 시 `MQTT_HOST=192.168.10.10`)
* **Train-Inference Skew 방지:** `IMG_SIZE`, `WINDOW_SIZE`, `NUM_FEATURES`, `CONF_THRESH`를 임의로 변경하면 학습된 Stage 2 ONNX 모델과 입력 분포가 어긋나므로, 수정 시 반드시 학습 데이터 구축과 재학습을 함께 수행해야 합니다.
* **상세 코드 문서:** [../docs/configs/01_config.md](../docs/configs/01_config.md)
