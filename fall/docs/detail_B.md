# StillSafe-Fall — 전체 개발 진행 과정 및 코드 분석 상세본

> **문서 목적:** 포트폴리오 및 프로젝트 README 기준 상세 기술 문서입니다. `still-safe/fall` 워크스페이스의 실제 최신 코드(`configs/`, `core/`, `deploy/`, `train_pipeline/`)와 벤치마크 실측 데이터(`deploy/bench_pi_results.csv`, `deploy/bench_pi_yolo26.csv`, `docs/BENCH.md`, `eval_events.py` 실행 결과)만을 근거로 작성되었습니다.

---

## 1. 역할 및 최종 시스템 아키텍처

### 1.1 프로젝트 내 담당 역할
* **Still-Safe** 산업 안전 관제 시스템에서 **온디바이스 실시간 다중 인원 낙상 감지 모듈(Pi B 메인 / Pi D 보조)** 설계·학습·경량화·배포 전 과정 담당
* **핵심 목표:**
  1. Raspberry Pi 4 (ARM Cortex-A72, GPU/NPU 없음) 단독 CPU 환경에서 **10 FPS (프레임당 100 ms 이내)** 실시간 추론 달성
  2. 2인 1조 작업 환경에서 개별 작업자 추적 및 **5.0초 지속 쓰러짐 확정** 시 중앙 관제(Pi C) MQTT 경보 + 하드웨어 인터록(GPIO17 LOW) + 실시간 MJPEG 송출
  3. 정면 엎드림·의자 착석·2인 겹침·사각지대 가림 등 실제 현장 오탐/미탐 요인을 알고리즘과 듀얼 카메라 OR-융합으로 구조적 해결

### 1.2 시간순 시스템 아키텍처 발전 과정

| 단계 | 주요 변경 사항 | 해결한 문제 / 달성 성과 |
| :---: | :--- | :--- |
| **Phase 1** | E2E 파이프라인 개통 (`yolo11n-pose.onnx` + 더미 `fall_conv1d.onnx`) | Picamera2 → 전처리 → ONNX → 10 FPS 버퍼 → MQTT 전 구간 우선 관통 |
| **Phase 2** | 현장 시나리오 촬영 및 초기 모델 한계 분석 | 느린 낙상(앉았다 천천히 쓰러짐) 및 초기 바닥 누움 미탐 문제 식별 |
| **Phase 3** | `ARFDNetLite` + `FallStateTracker` + `MultiPersonFallManager` 구축 | 3클래스(`Normal/Falling/Fallen`) + 다중 인원 추적 + 3-State 상태 머신 결합 |
| **Phase 4** | `deploy/bench_pi.py` 구축 및 RPi 4 병목 진단 | PC 51.92 FPS vs RPi 4 5.62 FPS 확인 → Stage 1 YOLO가 전체 지연의 95.1% 점유 규명 |
| **Phase 5** | Stage 1 Static INT8 양자화 + 스레드(`th=2`) 최적화 | 모델 용량 70.3% 압축(`11.11→3.30 MB`), RPi 4 E2E **`93.84 ms (10.66 FPS)`** 돌파 |
| **Phase 6** | 관제 연동 고도화 (이중 MJPEG `8000/8001`, 유선 LAN, 듀얼 카메라 `main`/`sub`) | Wi-Fi 지연 제거(유선 `192.168.10.10`), Pi B + Pi D OR-융합으로 정면/가림 사각지대 보완 |
| **Phase 7** | **최신 코드 업그레이드:** 4대 데이터셋(`MCFD` 추가) + `YOLO26n-pose INT8` + `LightweightSTGCN` + 6대 버그 수정 | Stage 2 파라미터 2.67배 경량화(`82.9 KB`), 미지 피험자(`p4`) Binary F1 `77.38%`, 이벤트 Recall `100%` |

### 1.3 최종 듀얼 카메라·유선 LAN 및 멀티스레드 아키텍처 (`deploy/main.py`)

```mermaid
flowchart TB
    subgraph PiD["Pi D (--role sub, 보조 카메라)"]
        D1["Picamera2 640x480<br/>_camera_worker"] -->|frame_lock| D2["_inference_worker (10 FPS)<br/>YOLO26n INT8 + ST-GCN + Tracker"]
        D2 -->|MQTT QoS 0| D3["FallMqttClient<br/>topic: stillsafe/fall_sub<br/>host: --main-host (Pi B)"]
    end

    subgraph PiB["Pi B (--role main, 메인 카메라 + 종합 판단)"]
        B1["Picamera2 640x480<br/>_camera_worker"] -->|frame_lock Drop-Oldest| B2["_inference_worker (10 FPS)<br/>YOLO26n INT8 + ST-GCN + Tracker"]
        B3["로컬 Mosquitto<br/>127.0.0.1:1883"] --> B4["SubCameraReceiver<br/>self.lock + 1.5s stale 만료"]
        B2 --> B5["듀얼 시점 OR 종합 판정<br/>lying / fall_confirmed = OR<br/>lying_sec = max / people = Pi B"]
        B4 --> B5
        B5 --> B6["FallGpioOutput (GPIO17)<br/>안전=HIGH / 5초확정·예외=LOW"]
        B5 --> B7["FallMqttClient<br/>stillsafe/fall + LWT"]
        B1 --> B8["MJPEG Server :8000<br/>원본 latest_frame"]
        B5 --> B9["MJPEG Server :8001<br/>draw_control_hud view_frame"]
    end

    subgraph PiC["Pi C (중앙 관제 서버 / 유선 LAN 192.168.10.10)"]
        C1["Mosquitto Broker :1883"]
        C2["관제 웹/대시보드"]
        C3["Pi C GPIO22 & ESP32 GPIO26"]
    end

    D3 -->|유선 LAN| B3
    B7 -->|유선 LAN MQTT| C1
    B8 -->|HTTP MJPEG| C2
    B9 -->|HTTP MJPEG| C2
    B6 -->|물리 신호선| C3
```

#### 실제 코드 기반 동시성·안정성 설계 (`deploy/main.py`)
1. **Drop-Oldest 최신 프레임 정책 (`self.frame_lock`):** `_camera_worker`가 `Queue`에 프레임을 쌓지 않고 단일 슬롯 `self.latest_frame`과 `self.latest_frame_ts`를 덮어씁니다. 추론이 순간 100 ms를 넘겨도 지연이 누적되지 않습니다.
2. **중복 프레임 추론 차단:** `_inference_worker`는 `frame is None or frame_ts == last_processed_ts`이면 5 ms 대기 후 스킵하여 동일 프레임 이중 추론으로 인한 상태 머신 카운터 왜곡을 방지합니다.
3. **Pi D 단절 시 경보 고착 방지 (`SubCameraReceiver`, `SUB_STALE_SEC = 1.5`):** Pi D가 `fall_confirmed=True` 발행 직후 전원이 꺼져도 1.5초 경과 시 자동으로 `alive=False` 및 안전 초기 상태로 전환합니다. 콜백 스레드(`_on_message`)와 추론 스레드(`get_valid_state`)는 `self.lock`으로 보호되며 `dict(self.state)` 복사본을 반환합니다.
4. **Fail-Safe GPIO17 (`FallGpioOutput`):** `initial_value=False(LOW)`로 부팅하고 실제 첫 프레임 처리 시점에 `HIGH`로 전환하며, 5초 쓰러짐 확정·`KeyboardInterrupt` 종료·`_inference_worker` 예외 발생 시 즉시 `LOW`로 강하합니다.

---

## 2. 데이터 및 모델 아키텍처 (`YOLO26n-pose` + `LightweightSTGCN`)

### 2.1 데이터셋 구축 및 정제 발전 과정 (`train_pipeline/step3_build_dataset.py`)

#### 1) 4대 데이터셋 통합 구성
과거 3대 데이터셋(Le2i + UR Fall + Custom)에서 카메라 시점 다양성(특히 정면/대각선 쓰러짐)을 확보하기 위해 **MCFD (Multiple Cameras Fall Dataset, 24시나리오 × 8대 카메라)**를 추가해 4대 데이터셋 통합 파이프라인을 구축했습니다.

| 데이터셋 | 파일 (`data/processed/`) | 원본 시퀀스 수 | 정제 및 분할 전략 (Data Leakage 원천 차단) |
| :--- | :--- | :---: | :--- |
| **Le2i** | `stage2_keypoints.npz` | 190개 영상 | `seed=42`, 낙상/정상 계층 82% Train / 18% Val 분할 |
| **UR Fall** | `urfall_3cls_10fps.npz` | 94개 (67이벤트) | `adl-*` 중 `y==2`(모호한 바닥 누움) 포함 시퀀스 제외, 잔여 ADL 전체 `y=0` 강제 정제, 이벤트 단위 82/18 분할 |
| **MCFD** | `mcfd_3cls_10fps.npz` | 192개 (24시나리오×8캠) | 논문 Erratum 반영(Scenario 5 Cam 5 지연 `187→18` 등), **시나리오 단위 그룹 분할**로 동일 낙상의 8개 카메라가 Train/Val에 갈라지는 누수 방지 |
| **Custom** | `custom_3cls_10fps.npz` | 58개 (4피험자) | `p1`(5), `p2`(20), `p3`(20) → Train(80%, `stride=1`, 좌우반전, **3배 오버샘플링**) / Val(20%), **`p4`(13개) → 완전 미지 피험자 Test 격리** |

#### 2) 최종 `stage3_dataset.npz` 텐서 규격 및 클래스 분포
* **공통 텐서 형상:** `(N, 38, 20)` (`C=38` 피처, `T=20` 프레임 = 10 FPS × 2.0초)

| Split | Shape | `Normal (0)` | `Falling (1)` | `Fallen (2)` | 합계 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Train** | `(53120, 38, 20)` | 36,850 (69.4%) | 1,870 (3.5%) | 14,400 (27.1%) | **53,120** |
| **Val** | `(6941, 38, 20)` | 5,693 (82.0%) | 196 (2.8%) | 1,052 (15.2%) | **6,941** |
| **Test (`p4` 미지 피험자)** | `(1136, 38, 20)` | 371 (32.7%) | 72 (6.3%) | 693 (61.0%) | **1,136** |

* **클래스 불균형 손실 가중치 (`train_pipeline/train.py`):** 역빈도 가중치 `raw_w / raw_w[0]`을 `[1.0, 6.0]` 범위로 클리핑해 **`[1.0, 6.0, 2.56]`** 적용 (`Falling` 극소수 클래스 가중치 폭주 19.7→6.0 억제).
* **온라인 증강 (`WindowDataset._augment`):** 50% 좌우 반전(`xy[:,:,0] *= -1` + `FLIP_PAIRS` 좌/우 관절 스왑) + 유효 프레임 마스크(`valid_mask`) 한정 가우시안 노이즈(`std=0.015`) 주입으로 YOLO 관절 떨림 및 INT8 반올림 오차 내성 강화.

#### 3) 과거 ADL 정제 & 가중치 튜닝 개선 기록 (Phase 3, `docs/DEVLOG.md`)

| 평가 지표 | 정제 전 (가중치 5.4) | 정제 후 (가중치 2.44) | 개선 효과 |
| :--- | :---: | :---: | :---: |
| **Accuracy** | 87.55% | **92.74%** | **+5.19%p** |
| **Macro-F1** | 0.6795 | **0.7250** | **+0.0455** |
| **Fallen Precision / F1** | 0.5081 / 0.6286 | **0.6858 / 0.7016** | **+0.1777 / +0.0730** |
| **Normal → Fallen 오탐** | 437건 | **121건** | **-72.3% 감소** |

---

### 2.2 전처리 및 38차원 불변 피처 파이프라인 (`core/preprocess.py`)

학습(`step3_build_dataset.py`)과 실시간 추론(`deploy/main.py`) 모두 동일한 `extract_math_features()`를 호출하는 **SSOT(Single Source of Truth)** 구조로 Train-Inference Skew를 원천 차단합니다.

```text
[원본 프레임 (480, 640, 3) uint8 BGR]
  └─ preprocess_frame(): letterbox(320x320, 회색 114) -> RGB -> CHW -> [0, 1] float32
     ▶ 출력 텐서: x (1, 3, 320, 320)

[Stage 1 ONNX 출력 (1, 56, 2100) 또는 End-to-End (1, N, 57)]
  └─ decode_all_people(): PERSON_CONF_THRESH(0.5) 필터 + 2단계 IoU/IoS NMS + 패딩/배율 역변환
     ▶ 출력: boxes (M, 4), scores (M,), kpts_all (M, 17, 3)

[단일 작업자 1프레임 관절 (17, 3)]
  └─ extract_person_step() -> extract_math_features(kpts[None, ...])
     ├─ 유효 관절 < 4개 / 어깨·골반 미검출 / torso_len < 1e-3 -> 0-벡터(valid=False), prev_head_y=None 리셋
     ├─ [0:34]  norm_xy = clip((xy - hip) / torso_len, -5, 5), 미검출 관절 0.0 마스킹
     ├─ [34]    torso_angle = arctan2(|dx|, max(-dy, 1e-3))  (0=직립, π/2=수평)
     ├─ [35]    aspect_ratio = clip(h / (w + 1e-6), 0, 10)   (유효 관절 H/W)
     ├─ [36]    vy = clip((head_y - prev_head_y) / torso_len, -5, 5)  (코 우선, 어깨 폴백)
     └─ [37]    rel_height = clip((ankle_y - shoulder_y) / torso_len, -5, 5)
     ▶ 출력: feat_38 (38,) -> deque(maxlen=20) 적재 -> .T[None, ...] -> (1, 38, 20)
```

---

### 2.3 Stage 1 & Stage 2 모델 아키텍처 상세

#### Stage 1: `YOLO26n-pose` Static INT8 (`deploy/models/yolo26n-pose_int8.onnx`)
* **업그레이드 경위:** `yolo11n-pose_int8.onnx`(3.30 MB)에서 최신 `yolo26n-pose`로 교체, `deploy/quantize_yolo26.py`로 Le2i `Coffee_room_01`, `Home_01` 120샘플 캘리브레이션 기반 **QDQ Static INT8 (`per_channel=True`, `QUInt8` 활성 / `QInt8` 가중치)** 양자화 적용.
* **좌표 정밀도 보호:** 출력 디코딩 말단 노드 **18개**(`find_yolo26_head_nodes`, `--exclude-tail 18`)를 FP32로 유지(`nodes_to_exclude`)해 바운딩 박스·관절 좌표 왜곡을 억제.
* **용량 압축:** `yolo26n-pose.onnx` `11.36 MiB (11,910,042 B)` → `yolo26n-pose_int8.onnx` **`3.44 MiB (3,605,114 B)`** (**69.7% 압축**).
* **디코더 다중 포맷 호환 (`decode_pose_yolo`):** 표준 `(1, 56, 2100)`과 End-to-End `(1, N, 57)` 출력을 `arr.shape[2] == 57` 조건으로 자동 분기하여 Stage 1 교체 시 런타임 호환성 보장.

#### Stage 2: `LightweightSTGCN` (`train_pipeline/model.py` → `deploy/models/fall_stgcn_le.onnx`)
`train_pipeline/model.py`에 3종 아키텍처를 구현·동일 데이터셋 비교 후 최종 채택:

1. **관절 그래프 스트림 (앞 34채널):**
   * `(B, 34, 20) → view(B, 17, 2, 20) → permute(0, 2, 3, 1) → (B, 2, 20, 17)`
   * **3-Layer `STGCNBlock` (`2 → 16 → 32 → 32`, `temporal_k=3`, `dropout=0.15`):**
     * COCO 17관절 행 정규화 인접 행렬 `A_base = D^{-1}(A + I)`(고정 버퍼)에 **학습 가능 잔차 엣지 `A_learn`**(0 초기화 `nn.Parameter`)을 더해 `A = A_base + A_learn` 구성
     * `torch.einsum("bctv,vw->bctw", x, A)`로 인접 뼈대뿐 아니라 낙상 시 강하게 연동되는 원거리 관절(예: 머리-골반-발목) 관계까지 학습
     * 공간 1×1 Conv + 시간 `(3, 1)` Conv + Residual 통과 후, 관절 축 평균 `(B, 32, 20)`에서 `[마지막 시점(현재 자세), 전체 2초 평균]` 결합 → `(B, 64)`
2. **전역 기하·속도 스트림 (뒤 4채널):**
   * `(B, 4, 20) → math_net(Conv1d 4→24→24, k=3)` → `[마지막 시점, 전체 평균]` 결합 → `(B, 48)`
3. **융합 분류 헤드:**
   * `Concat [(B, 64), (B, 48)] → (B, 112) → Linear(64) → ReLU → Dropout(0.3) → Linear(3)`
   * 총 파라미터 **`20,006`개**, ONNX 크기 **`82.91 KB (84,904 B)`** (기존 `ARFDNetLite` 53,379개 / 210.9 KB 대비 **2.67배 경량**).

---

## 3. 핵심 판정 로직 및 오탐 방어 (코드 분석 & 트러블슈팅 로그)

### 3.1 다중 인원 트래커 (`core/multi_tracker.py`) 동작 흐름
매 프레임 `MultiPersonFallManager.update()`는 5단계 파이프라인으로 동작합니다.
1. **Step 1 (노이즈 제거 & ROI):** 화면 면적 대비 `MIN_BOX_AREA_RATIO(0.5%)` 미만 박스 제거. 발목 관절(15, 16) 우선(미검출 시 박스 하단 중앙 폴백)으로 `WORK_ZONE_ROI` 내부 여부(`in_zone`) 판정.
2. **Step 2 (Greedy 매칭):** 기존 트랙과 현재 검출 간 `0.5 * IoU + 0.5 * dist_score` (`frame_diag * 0.35` 정규화) ≥ `0.25`인 쌍을 점수 내림차순 1:1 매칭. 급낙상으로 박스가 세로→가로 변형되어 IoU가 급락해도 중심점 거리로 ID를 유지.
3. **Step 3 (미매칭 유예 및 삭제):** 미매칭 트랙에 `empty_geom(valid=False)`과 **직전 `tr.pred_cls, tr.probs`**를 전달해 엎드림 가림 브리지를 가동. `STATE_FALLEN`은 `LOST_GRACE_FRAMES + 5 = 20프레임(2.0초)`, 정상은 `TRACK_MAX_MISSED = 10프레임(1.0초)` 초과 시 삭제.
4. **Step 4 (신규 트랙 생성):** `PersonTrack(hits=0)` 생성 직후 `_step_matched_track()` 호출(`hits=1`). 첫 유효 프레임 수신 시 `dq.extend([feat_38] * 20)`으로 버퍼를 즉시 채워 2초 콜드스타트 지연을 제거.
5. **Step 5 (최신 상태 요약 집계):** Step 2~4 완료 후 집계해 1프레임 지연 제거. `hits >= 2` 확정 트랙만 `people` 카운트 및 `lying_tracks` 후보에 포함하고, 여러 명이 동시에 쓰러지면 `lying_sec` 최댓값(`worst`)을 대표값으로 반환.

### 3.2 3-State 상태 머신 (`core/state_tracker.py`) 상태 전이도

```mermaid
stateDiagram-v2
    [*] --> NORMAL
    NORMAL --> FALLING : fall_streak >= 2 (0.2s)<br/>valid & !seated & pred==1
    NORMAL --> FALLEN : fallen_streak >= 5 (0.5s, pred==2 & settled_lying)<br/>OR static_lying_streak >= 30 (3.0s, torso>=68° & motion<0.05)

    FALLING --> FALLEN : lying_confirm_streak >= 5 (0.5s)<br/>settled_lying OR (occluded_bridge & pred==2)
    FALLING --> NORMAL : (standing & pred==0)<br/>OR falling_cancel >= 5 (0.5s)<br/>OR timeout >= 30 (3.0s, confirm==0)

    FALLEN --> NORMAL : lost_frames > 15 (1.5s)<br/>OR recover_streak >= 10 (1.0s)<br/>[(upright & pred==0) OR (seated_legs & torso<45°)]
```

### 3.3 현장 검증 기반 주요 트러블슈팅 로그 (8건)

| # | 발견된 버그 / 현장 문제 | 원인 분석 | 코드 해결책 (실제 구현 위치) |
| :-: | :--- | :--- | :--- |
| **1** | **정면 엎드림 시 `motion` 폭주 및 `FALLEN` 전이 실패** | 카메라 정면으로 엎어지면 원근 축소로 `torso_len`이 10~20 px까지 줄어 2~3 px 떨림이 `norm_xy` 나눗셈에서 15~20% 증폭됨 | 38D 모델 입력(`norm_xy`)은 유지하고, 상태 머신 전용 `motion_xy`에 `max(torso_len, 0.35*kpt_diag, 30px)` 최소 분모 적용 + `is_ai_confident_lying (p_fallen ≥ 0.85)` 추가 (`preprocess.py`, `state_tracker.py`) |
| **2** | **엎드림 직후 관절 유실로 `FALLING` 카운터 리셋** | 바닥에 엎어지는 순간 어깨·골반이 겹쳐 `valid=False` 또는 박스 미매칭이 0.3~1.0초 발생. 과거 미매칭 시 `pred_cls=0` 하드코딩으로 브리지 미작동 | 최근 누움 직후 최대 10프레임(1.0초) `is_occluded_after_lying` 브리지 구현 + 미매칭 트랙에 직전 `tr.pred_cls, tr.probs` 전달 (`multi_tracker.py` Step 3, `state_tracker.py`) |
| **3** | **의자 착석·상체 숙임 오탐** | 의자에 앉아 숙이면 `torso_deg`가 60~85°, `aspect_ratio < 1.4`로 누움과 유사 | 무릎→발목 정강이 수직도 필터(`shin_deg ≤ 38°`, `shin_drop ≥ 0.45`, `ankle_below_hip ≥ 0.60`)로 의자 착석만 정밀 차단 (`state_tracker.py`) |
| **4** | **2인 1조 앞뒤 겹침 시 뒤쪽 작업자 삭제 (`people 2→1`)** | 기존 무조건적 IoS 억제(`scores[rem] < scores[a] + 0.25`)가 서 있는 앞뒤 2명을 중복 조각으로 오인 삭제 | 큰 박스 종횡비 기준 2단계 조건부 IoS 분기: 비기립(`H/W < 1.35`)은 `+0.25` 관대 제거, 기립(`≥ 1.35`)은 `-0.15` 엄격 제거 (`preprocess.py:nms`) |
| **5** | **Stage 2 ONNX 이중 추론 버그** | `_step_matched_track` 내 중복 추론 호출로 CPU 낭비 | 단일 `_predict_fall()` 호출 + EMA 스무딩(`0.45*raw + 0.55*prev`)으로 통합해 Stage 2 부하 50% 절감 (`multi_tracker.py`) |
| **6** | **1프레임 유령 박스 필터(`hits >= 2`) 무력화 버그** | `PersonTrack.hits` 기본값이 `1`이어서 생성 직후 `hits += 1`로 첫 프레임부터 `hits=2`가 됨 | 기본값을 `0`으로 수정해 2프레임 연속 검출 시에만 `hits >= 2` 통과 (`multi_tracker.py:PersonTrack`) |
| **7** | **`people_in_zone` 1프레임 지연 및 ROI 경계 이탈** | 신규 트랙 생성 전에 인원을 세어 1프레임 늦게 반영되고, 쓰러진 반동으로 발만 ROI 밖으로 나가면 경보가 꺼짐 | 집계를 Step 5(갱신·삭제·생성 완료 후)로 이동 + 구역 내 낙상 시 `fell_in_zone=True` 래치로 경보 유지 (`multi_tracker.py`) |
| **8** | **클래스 가중치 편향 과민 오경보** | 학습 시 `[1.0, 6.0, 2.56]` 가중치로 인해 단순 `argmax`가 낮은 낙상 확률에서도 트리거 | `eval_events.py` 검증 기반 `DEFAULT_FALL_PROB_THRESH = 0.65` 적용 (`p_falling + p_fallen < 0.65`이면 강제 Normal) (`multi_tracker.py`) |

---

## 4. 전체 정량 벤치마크 수치표

### 4.1 Stage 1: COCO `val2017` (5,000장) 및 RPi 4 실측 비교 (`docs/BENCH.md`, `YOLO11n-pose` 기준)

| 단계 | 해상도 | 모델 / 포맷 | 용량 (MB) | `Kpt_mAP50-95` | `Kpt_AP50` | `Box_AP50` | PC 지연 (mean / p95) | RPi 4 E2E (mean / FPS) |
| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Baseline | `640×640` | `PyTorch_FP32_640` | 5.97 | 48.50% | 78.10% | 57.08% | 38.28 / 48.55 ms | — |
| ONNX 변환 | `640×640` | `ONNX_FP32_640` | 11.30 | 49.16% | 79.52% | 59.93% | 58.24 / 62.82 ms | — |
| 640 양자화 | `640×640` | `ONNX_INT8_640` | 3.43 | 32.89% | 71.09% | 58.76% | 35.26 / 41.04 ms | — |
| 해상도 축소 | `320×320` | `PyTorch_FP32` | 5.97 | 33.12% | 60.03% | 45.55% | 23.57 / 35.62 ms | — |
| ONNX 변환 | `320×320` | `ONNX_FP32` | 11.11 | 34.23% | 62.76% | 49.43% | 13.16 / 16.42 ms | 177.85 ms (5.62 FPS) |
| **INT8 배포** | **`320×320`** | **`ONNX_INT8`** | **3.30** | **26.51%** | **58.28%** | **49.64%** | **10.55 / 12.54 ms** | **93.84 ms (10.66 FPS)** |

* **Le2i 전체 190개 영상 양자화 무결성 (`320×320`, `FP32` vs `INT8`):**
  * 바운딩 박스 평균 IoU **`0.9489`** | 관절 평균 좌표 오차 **`2.79 px`** (640×480 대비 0.44%)
  * 인원 검출 일치율 **`96.31%`** | 프레임별 `lying` 일치율 **`97.18%`** | **5초 최종 경보(`fall_confirmed`) 일치율 `99.71%`**
* **최신 Stage 1 교체 (`YOLO26n-pose`):** `yolo26n-pose.onnx` (`11.36 MiB`) → `yolo26n-pose_int8.onnx` (`3.44 MiB`, 말단 18노드 FP32 보호, 입력 `(1,3,320,320)` → 출력 `(1,56,2100)` 동일 규격).

### 4.2 Raspberry Pi 4 실측 E2E 및 스레드×최적화 Sweep 전체표 (`deploy/bench_pi_results.csv`, `bench_pi_yolo26.csv`)

#### (1) RPi 4 E2E 파이프라인 구간별 및 스레드 비교 (`level=ALL`, `runs=100`)

| 측정 조건 | 총 용량 (KB) | 스레드 | `mean_ms` | `p50_ms` | `p95_ms` | `FPS` | 비고 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| FP32 E2E (`yolo11n FP32 + arfdnet`) | 11,504.4 | 1 | 283.41 | 283.47 | 284.14 | 3.53 | 단일 스레드 |
| FP32 E2E (`yolo11n FP32 + arfdnet`) | 11,504.4 | 2 | 177.85 | 177.99 | 179.11 | 5.62 | YOLO 169.15 ms (95.1%) |
| FP32 E2E (`yolo11n FP32 + arfdnet`) | 11,504.4 | 4 | 199.52 | 193.13 | 238.48 | 5.01 | OS 경합으로 p95 악화 |
| INT8 E2E (`bench_pi_yolo26.csv`) | 3,501.0 | 1 | 152.04 | 152.15 | 152.54 | 6.58 | 100 ms 초과 |
| **INT8 E2E (`bench_pi_results.csv`)** | **3,501.0** | **2** | **93.84** | **93.91** | **94.52** | **10.66** | **최적 설정 (배포 고정)** |
| **INT8 E2E (`bench_pi_yolo26.csv`)** | **3,501.0** | **2** | **94.08** | **94.08** | **94.50** | **10.63** | 재측정 일관성 확인 |
| INT8 E2E (`bench_pi_results.csv`) | 3,501.0 | 4 | 115.38 | 118.35 | 167.91 | 8.67 | 멀티스레드 경합·발열 |

* **E2E 구간별 세부 소요 (`INT8, threads=2, level=ALL`, `docs/DEVLOG.md`):** 전처리(letterbox) `7.55 ms` + Stage 1 YOLO `85.12 ms` + 디코딩·38D 피처 `0.43 ms` + Stage 2 `0.63 ms` + 상태 머신 `0.10 ms` = **`93.84 ms`**

#### (2) RPi 4 그래프 최적화(`DISABLE` vs `ALL`) × 스레드 단독 Sweep (`bench_pi_yolo26.csv`)

| 최적화 레벨 | 스레드 | Stage 1 단독 `mean / p95` (FPS) | Stage 2 단독 `mean / p95` (seq/s) | 핵심 해석 |
| :---: | :---: | :---: | :---: | :--- |
| `DISABLE` | 1 | 366.09 / 366.78 ms (2.73) | 0.26 / 0.28 ms (3,902) | 그래프 미최적화 |
| `DISABLE` | 2 | 250.02 / 250.59 ms (4.00) | 0.24 / 0.27 ms (4,155) | — |
| `DISABLE` | 4 | 197.82 / 198.53 ms (5.06) | 0.23 / 0.25 ms (4,352) | — |
| `ALL` | 1 | 141.63 / 141.81 ms (7.06) | 0.24 / 0.25 ms (4,205) | `ALL`로 2.58배 가속 |
| **`ALL`** | **2** | **83.68 / 83.81 ms (11.95)** | **0.22 / 0.24 ms (4,644)** | **실배포 E2E 최적 (카메라·MJPEG 여유 코어 확보)** |
| `ALL` | 4 | 55.89 / 56.03 ms (17.89) | 0.20 / 0.22 ms (4,913) | 단독 최대이나 E2E/실시간 구동 시 4코어 포화 경합 |

> **투명성 주석:** 위 CSV 실측 기록은 `yolo11n-pose_int8.onnx`(3,375.4 KB) + `fall_arfdnet.onnx`(125.7 KB) 측정본이며, 최신 배포 조합(`yolo26n-pose_int8.onnx` 3,520.6 KB + `fall_stgcn_le.onnx` 82.9 KB)의 최신 RPi 4 수치는 보드에서 `python -m deploy.bench_pi --target e2e --threads 2 --level ALL` 실행으로 즉시 갱신할 수 있습니다.

### 4.3 Stage 2: 3종 아키텍처 실측 정량 비교 (`train_pipeline/eval_events.py` 실행 결과)

#### (1) 미지 피험자(`p4`) 윈도우 샘플 단위 평가 (`X_test`, 1,136샘플)

| 아키텍처 (`deploy/models/`) | 파라미터 | ONNX 크기 | 3-Cls Acc | Macro-F1 | `Normal` F1 | `Falling` F1 | `Lying` F1 | 이진 Acc | 이진 Prec | 이진 Rec | **이진 F1** | PR-AUC |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ARFDNetLite` (`fall_arfdnet.onnx`) | 53,379 | 210.9 KB | 60.48% | 0.4732 | 0.5464 | 0.1849 | 0.6882 | 63.47% | 79.56% | 61.57% | 69.42% | 0.8595 |
| `MSTCNSE` (`fall_mstcn_se.onnx`) | 48,867 | 197.5 KB | 61.97% | 0.4945 | 0.6074 | 0.2000 | 0.6762 | 64.26% | **87.95%** | 54.38% | 67.21% | **0.8846** |
| **`LightweightSTGCN` (`fall_stgcn_le.onnx`)** | **20,006** | **82.9 KB** | **67.78%** | **0.5324** | **0.6328** | **0.2114** | **0.7529** | **72.01%** | 84.87% | **71.11%** | **77.38%** | 0.8565 |

#### (2) 영상(이벤트) 단위 실시간 시뮬레이션 평가 (`stage2_keypoints.npz` Test 30개 영상, `streak=2`, 상태 머신 미결합 순수 AI 기준)

| 아키텍처 | `thr` | Accuracy | Precision | **Recall** | **F1-Score** | PR-AUC | `TP / FP / FN / TN` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ARFDNetLite` | 0.65 | 73.33% | 66.67% | 93.33% *(1건 미탐)* | 77.78% | 0.8288 | 14 / 7 / 1 / 8 |
| `MSTCNSE` | 0.65 | 70.00% | 62.50% | **100.00%** | 76.92% | 0.9776 | 15 / 9 / 0 / 6 |
| `MSTCNSE` | 0.75 | 76.67% | 68.18% | **100.00%** | 81.08% | **0.9776** | 15 / 7 / 0 / 8 |
| **`LightweightSTGCN`** | **0.65** | **73.33%** | **65.22%** | **100.00%** | **78.95%** | **0.8621** | **15 / 8 / 0 / 7** |

> **설계 시사점:** 순수 Stage 2 AI만(`streak=2`, 0.2초)으로는 의자 착석·몸 숙임 정상 영상(`Office`, `Lecture_room`, `Coffee_room_02`)에서 단발성 `FP=8`이 발생합니다. 따라서 **AI 계층에서는 `LightweightSTGCN + thr=0.65`로 미탐 0건(`Recall 100%`)과 최고 일반화 성능(`p4` Binary F1 `77.38%`)을 확보**하고, **후단 `FallStateTracker`(의자 착석 정강이 필터 + 안정 누움 + 5.0초 확정)에서 정상 오경보를 구조적으로 제거**하는 2중 안전 아키텍처를 완성했습니다.

---

## 5. Pi C 연동 인터페이스 규격 및 운용 레퍼런스

### 5.1 MQTT 통신 프로토콜 (`deploy/mqtt_client.py`, `deploy/main.py`)
* **환경변수 및 CLI:**
  * `MQTT_HOST`: 중앙 관제 브로커 IP (기본 `192.168.20.18` Wi-Fi / 유선 LAN 운영 시 `192.168.10.10`)
  * `MQTT_PORT`: `1883`
  * `FALL_ROLE` / `--role`: `"main"`(Pi B) 또는 `"sub"`(Pi D)
  * `MAIN_PI_HOST` / `--main-host`: `sub` 모드 시 접속할 Pi B IP (기본 `192.168.20.21`)
* **토픽 및 QoS 정책:**
  * 메인 실시간 데이터: `stillsafe/fall` (`QoS=0`, `retain=False`, ~10 FPS)
  * 메인 생존 상태(LWT): `stillsafe/status/fall` (`"online"` / 비정상·정상 종료 시 `"offline"`, `QoS=1`, `retain=True`, `keepalive=5`)
  * 보조 카메라(Pi D → Pi B 로컬 `127.0.0.1:1883`): `stillsafe/fall_sub` (`QoS=0`), `stillsafe/status/fall_sub` (`QoS=1`, `retain=True`), 수신 만료 `SUB_STALE_SEC = 1.5s`
* **발행 전 스키마 검증:** `common.messages.check(msg, SCHEMA[self.topic])`를 통과한 메시지만 발행하며, 형식 불일치 시 발행을 중단하고 오류를 1회 로깅합니다.

#### 정확한 JSON 페이로드 스키마 (`FallMqttClient.publish_frame`)

| 필드 | 타입 | 필수 | 값 범위 및 생성 규칙 |
| :--- | :---: | :---: | :--- |
| `v` | `int` | 필수 | 프로토콜 버전 (`1` 고정) |
| `seq` | `int` | 필수 | `0`부터 프레임마다 1씩 단조 증가하는 시퀀스 번호 |
| `ts` | `float` | 필수 | 카메라 프레임 캡처 Unix timestamp (초, 소수점 3자리 반올림) |
| `people` | `int` | 필수 | 작업 구역 내 활성 인원수 (`in_zone` & `missed == 0` & `hits >= 2`, Pi B 기준) |
| `lying` | `bool` | 필수 | `STATE_FALLEN` 진입 여부 (Pi B/Pi D OR 종합) |
| `lying_sec` | `float` | 필수 | `lying=True`일 때 최대 누적 누움 시간(초, 소수점 3자리), `False`면 `0.0` |
| `signal.fall` | `bool` | 필수 | 5.0초 지속 최종 쓰러짐 확정 경보 (`lying and lying_sec >= 5.0`, OR 종합) |
| `conf` | `float` | 선택 | 최위험 작업자의 포즈 신뢰도 (`0.0 ~ 1.0`, `lying=False`면 `0.0`) |
| `infer_ms` | `int` | 선택 | 전처리~판정 완료 프레임 처리 시간 (밀리초 정수) |

### 5.2 MJPEG 영상 스트리밍 & 하드웨어 인터록 규격
* **MJPEG HTTP 서버 (`deploy/main.py:run`, `common.mjpeg.start_mjpeg_server`):**
  * **포트 `8000` (`http://<Pi_B_IP>:8000/stream.mjpg`):** 원본 카메라 프레임(`self.latest_frame`) 송출
  * **포트 `8001` (`http://<Pi_B_IP>:8001/stream.mjpg`):** 관제용 미니멀 HUD(`draw_control_hud`: 상단 1줄 `SAFE / LYING / FALLEN` 배너 + ROI 경계 + 바운딩 박스·얇은 스켈레톤) 송출 (`view_frame` 생성 전에는 `latest_frame` 폴백)
* **하드웨어 인터록 (`FallGpioOutput`):**
  * 핀: **Pi B `GPIO17` (BCM)** → Pi C `GPIO22` 및 ESP32 `GPIO26`
  * 레벨: `HIGH (1)` = 정상 가동 및 안전 / `LOW (0)` = 5초 쓰러짐 확정, 부팅 초기화 중, 추론 스레드 예외, 프로세스 종료 (`sub` 모드 Pi D에서는 자동 비활성)

### 5.3 주요 실행 명령어 (`fall/` 루트 기준)

```bash
# 1. Pi B (메인, 유선 LAN 중앙 관제 192.168.10.10 연동)
MQTT_HOST=192.168.10.10 python -m deploy.main --role main

# 2. Pi D (보조 카메라 -> Pi B 로컬 브로커로 송신)
python -m deploy.main --role sub --main-host <Pi_B_IP>

# 3. PC 테스트 영상 시뮬레이션 및 디버그 HUD MP4 녹화
python -m deploy.main -v "1-1_two.mp4" --save-vis AUTO

# 4. Stage 2 아키텍처별 학습 및 ONNX 변환 (PC)
python -m train_pipeline.train --arch stgcn_le --epochs 40

# 5. Stage 2 윈도우·이벤트 정량 평가 (PC)
python -m train_pipeline.eval_events --onnx deploy/models/fall_stgcn_le.onnx --streak 2

# 6. Raspberry Pi 4 E2E 구간별 벤치마크
python -m deploy.bench_pi --target e2e --threads 2 --level ALL --warmup 10 --runs 100
```
