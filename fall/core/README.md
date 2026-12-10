# core/

PC 오프라인 학습 파이프라인(`fall_training/`)과 Raspberry Pi 4 실시간 추론(`deploy/`)이 **동일한 전처리·피처 수식, 관절 스무딩, 3-State 상태 머신, 다중 인원 추적 규칙**을 공유하도록 분리한 공용 핵심 모듈입니다. Raspberry Pi 4 배포 시 `configs/`, `deploy/`와 함께 복사하여 사용합니다.

---

## 내부 데이터 처리 흐름

```text
[Stage 1 ONNX 원시 출력: (1, 56, 2100) 또는 (1, N, 57)]
   │
   ▼  preprocess.py
1. decode_all_people() ──▶ PERSON_CONF_THRESH(0.5) 필터 + 2단계 조건부 IoU/IoS NMS + 원본 좌표 역투영
   │
   ▼  multi_tracker.py
2. MultiPersonFallManager.update()
   ├─ 극소 노이즈 박스 제거(< 0.5% 면적) & 발 접점 기반 작업 구역(WORK_ZONE_ROI) 판정
   ├─ IoU(50%) + 정규화 중심점 거리(50%) 혼합 Greedy 1:1 트랙 매칭
   ├─ kpt_smoother.py: 트랙별 KeypointOneEuroFilter로 17관절 지터 스무딩
   ├─ preprocess.py  : extract_person_step() ──▶ 38D 피처(feat_38) + 안정화 motion_xy + 하체·정강이 기하(geom)
   ├─ 20프레임 버퍼(dq) 적재 ──▶ Stage 2 ONNX 1회 추론 + EMA(α=0.45) 스무딩 + 문턱값(0.65)
   └─ state_tracker.py: FallStateTracker.update() ──▶ NORMAL / FALLING / FALLEN & lying_sec 산출
   │
   ▼
3. 구역 내 확정 인원(hits >= 2) 집계 및 최위험 1명(최장 lying_sec) 기준 MQTT/GPIO 요약 dict 반환
```

---

## 파일 설명

* `preprocess.py` — Stage 1 전·후처리 및 학습–추론 공용 38D 수학 피처 추출 모듈
  * **이미지 전처리:** `letterbox()`(종횡비 보존 `320×320` 회색 패딩 `114`), `preprocess_frame()`(BGR→RGB, CHW, `[0, 1]` float32 변환)
  * **포즈 디코딩 및 2단계 조건부 NMS:** `decode_pose_yolo()`·`decode_all_people()`는 표준 앵커 출력 `(1, 56, 2100)`과 YOLO26 End-to-End 출력 `(1, N, 57)`을 자동 분기합니다. `nms()`는 1단계 표준 `IoU(0.7)` 억제 후 2단계 자세별 조건부 `IoS(0.80)` 억제를 수행해, 누움·웅크림(`H/W < 1.35`)의 상반신 중복 조각은 제거하되 기립(`H/W >= 1.35`) 2인 앞뒤 겹침은 보존합니다.
  * **공용 38D 피처(`extract_math_features`):** `get_joint_center()`로 한쪽 관절 가림 시 단일 관절 폴백을 적용한 뒤, 골반 원점·척추 길이(`torso_len`) 정규화 17관절 좌표 `34D` + 전역 피처 `4D`(`torso_angle`, `aspect_ratio`, `vy`, `rel_height`)를 생성합니다. 학습(`step3_build_dataset.py`)과 추론이 동일 함수를 공유해 Train-Inference Skew를 차단합니다.
  * **실시간 기하·움직임 안정화(`extract_person_step`):** 정면 엎드림 원근 축소로 `torso_len`이 극소화될 때 움직임이 폭주하지 않도록 `motion_scale = max(torso_len, 0.35 * kpt_diag, 30px)` 기반 `motion_xy`를 별도 산출하고, 착석 필터용 하체·정강이 지표(`ankle_below_hip`, `shin_drop`, `shin_deg`)를 함께 계산합니다.

* `kpt_smoother.py` — 트랙별 COCO 17관절 좌표 One Euro Filter (`KeypointOneEuroFilter`, `_LowPassFilter`)
  * 정지·저속 구간(기립·누움)에서는 관절 지터(떨림)를 강하게 억제하고, 고속 낙상 하강 구간에서는 이동 속력에 비례해 차단 주파수(`min_cutoff + beta * speed`)를 높여 지연(Lag) 없이 궤적을 통과시킵니다. (기본값: `min_cutoff=1.2`, `beta=0.05`, `d_cutoff=1.0`)
  * 미검출 관절(`conf < CONF_THRESH`)은 개별 리셋해 `(0, 0)` 좌표 오염을 막고, `1.0초` 초과 단절 시 전체 필터 잔상을 초기화합니다.

* `state_tracker.py` — 단일 작업자 3-State 낙상 상태 머신 (`FallStateTracker`)
  * `[NORMAL → FALLING → FALLEN]` 전이와 누적 방치 시간(`lying_sec`), 중앙값 관절 변위(`motion`)를 관리합니다.
  * **의자 착석 · 숙임 오탐 필터(`ENABLE_SEATED_FILTER`):** 정강이 수직 하강량(`shin_drop >= 0.25`), 기울기(`shin_deg <= 46°`), 발목-골반 하강량(`ankle_below_hip`)을 결합해 의자 착석 및 서서·쪼그려 허리 숙이기를 누움 오탐에서 차단합니다.
  * **AI + 기하 다중 융합 판정:** 완전 수평 누움(`>= 68°`, `p_lying >= 0.15`), AI 고확신 누움(`p_lying >= 0.85`), 정면·대각선 누움(`52° <= deg < 68°`, `H/W < 0.82`)과 바닥 정착 조건(`motion < 0.15`)을 결합합니다.
  * **가림 브리지 및 히스테리시스:** 엎드림 직후 관절 일시 유실 브리지(`10프레임 / 1.0초`), `FALLEN` 유실 유예(`15프레임 / 1.5초`), 기립 복귀 확정(`10프레임 / 1.0초`)으로 경보 깜빡임을 방지합니다.

* `multi_tracker.py` — 다중 인원(2인 1조) 추적 및 최위험 집계 관리자 (`MultiPersonFallManager`, `PersonTrack`)
  * **혼합 매칭(`_match_score`):** `IoU(50%) + 정규화 중심점 거리(50%)` 유사도(임계값 `0.25`)로 급낙상 시 박스 종횡비가 급변해도 동일 `track_id`를 유지합니다.
  * **작업 구역(ROI) 및 경보 래치:** 발목 관절 우선 접점(`get_foot_point`)으로 `WORK_ZONE_ROI` 진입 여부를 판정합니다. 구역 밖 인원은 Stage 2 ONNX 추론을 생략해 CPU를 절약하며, 구역 내에서 쓰러진 뒤 발만 경계 밖으로 밀려난 작업자는 `fell_in_zone` 래치로 끝까지 경보를 유지합니다.
  * **추론 · 스무딩 · 노이즈 필터:** 첫 유효 프레임 수신 시 20프레임 버퍼(`dq`)를 즉시 복제해 콜드스타트 지연을 제거하고, Stage 2 ONNX 1회 추론 결과에 EMA(`α=0.45`)와 합산 확률 문턱값(`fall_prob_thresh=0.65`)을 적용합니다. `hits < 2`인 1프레임 유령 박스는 인원수 및 경보 대상에서 배제하며, 다중 낙상 시 최장 `lying_sec` 1명을 대표값으로 반환합니다.

* `__init__.py` — `core` 패키지 초기화 파일

---

## 상세 코드 문서

* 다중 인원 트래커: [../docs/core/01_multi_tracker.md](../docs/core/01_multi_tracker.md)
* 전처리 및 38D 피처: [../docs/core/02_preprocess.md](../docs/core/02_preprocess.md)
* 3-State 상태 머신: [../docs/core/03_state_tracker.md](../docs/core/03_state_tracker.md)
