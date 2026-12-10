# StillSafe-Fall — 코드 분석 및 개발 상세서 (Portfolio · README)

> **문서 기준:** `still-safe/fall` 최신 배포 아키텍처(`YOLO26n-pose INT8` + `LightweightSTGCN`) 및 `docs/노션내용/`에 기록된 최신 실측 벤치마크(`2026-12-02~04`)를 근거로 작성한 기술 상세서입니다.

---

## 1. 역할 및 최종 시스템 아키텍처

### 1.1 프로젝트 내 담당 역할 및 설계 원칙
* **담당 모듈:** Still-Safe 산업 안전 관제 시스템의 **온디바이스 실시간 다중 인원 낙상 감지 모듈 (`Pi B` 메인 / `Pi D` 보조)**
* **핵심 설계 목표:**
  1. GPU/NPU가 없는 **Raspberry Pi 4 (ARM Cortex-A72)** 단독 CPU 환경에서 **10 FPS (프레임당 100 ms 이내)** 실시간 추론 달성
  2. 2인 1조 작업 환경에서 개별 작업자를 독립 추적하고, **5.0초 지속 쓰러짐 확정** 시 유선 LAN(`eth0`)으로 중앙 관제(`Pi C`)에 MQTT JSON 경보 및 HTTP MJPEG 실시간 영상 송출
  3. **제어권 분리 원칙:** `Pi B`는 설비 가동/정지 제어권을 갖지 않고 매 프레임(10 FPS) 객관적 상태(`people`, `lying`, `lying_sec`, `signal.fall`)만 지속 발행하며, 2인→1인 전환 시 10초 대기 및 설비 인터록 판단은 중앙 관제(`Pi C`)가 전담

### 1.2 시간순 시스템 발전 과정

| 단계 | 기간 | 주요 마일스톤 | 핵심 성과 및 전환점 |
| :---: | :---: | :--- | :--- |
| **Phase 1** | 11/25~11/26 | E2E 파이프라인 우선 개통 | `yolo11n-pose.onnx` + 초기 `fall_conv1d.onnx` 연결, 10 FPS 버퍼·MQTT 개통, 카메라 케이블 불량 교체 |
| **Phase 2** | 11/26 | 현장 구도 시나리오 한계 도출 | "느린 낙상(앉았다 천천히 쓰러짐)" 및 "시작부터 이미 누워있는 상태" 미탐 식별 |
| **Phase 3** | 11/28~11/29 | 3클래스 분류기·다중 트래커·ADL 정제 | Le2i + UR Fall + Custom 통합, ADL 정제(`Normal→Fallen` 오탐 `-72.3%`), 2인 1조 다중 추적 구현 |
| **Phase 4** | 11/30~12/02 | 병목 진단·INT8 양자화·유선 LAN·MJPEG 확정 | Stage 1(YOLO)이 전체 지연의 대부분을 차지함을 확인 → Static INT8 도입, 유선 LAN MQTT 개통, `systemd` 자동 실행, MJPEG 해상도 `640×480`(`8.8 KB/f, 0.70 Mbps, 9.97 FPS`) 확정 |
| **Phase 5** | 12/03 | **Stage 1 `YOLO26n-pose INT8` 업그레이드 + 듀얼 카메라 개통** | `YOLO26n-pose INT8`(3.44 MB) 교체로 COCO `Kpt_AP75` 1.69배·Le2i 5초 경보 일치율 **99.91%**·관절 오차 **2.04 px** 달성; 정면 쓰러짐 깊이 소실 대응으로 **Pi B + Pi D 듀얼 카메라 OR-융합** 구축 |
| **Phase 6** | 12/03~12/04 | **4대 데이터셋(`MCFD`) + `LightweightSTGCN` 채택 + RPi 4 최종 실측** | 8대 다각도 카메라 `MCFD` 통합, 3종 Stage 2 비교 후 `LightweightSTGCN`(82.9 KB) 최종 채택; RPi 4 실측 **`95.15 ms (10.51 FPS, th=2)`** / **`67.90 ms (14.73 FPS, th=4)`** 달성 |

### 1.3 최종 듀얼 카메라·유선 LAN 및 멀티스레드 아키텍처 (`deploy/main.py`)

> **실제 하드웨어 통합 통신 기준:** 물리 점퍼선(`GPIO17`)을 연결하지 않고, **유선 LAN(`eth0`)**을 통한 **MQTT(`stillsafe/fall`, `stillsafe/status/fall`) + HTTP Pull MJPEG(`:8000`/`:8001`)** 통신만으로 Pi C 중앙 관제와 연동합니다. (코드 내 `FallGpioOutput` 클래스는 옵션으로 존재하나 실제 통합 환경에서는 유선 LAN MQTT의 `signal.fall`로 일원화합니다.)

```mermaid
flowchart TB
    subgraph PiD["Pi D (--role sub, 보조 카메라)"]
        D1["Picamera2 640x480<br/>_camera_worker"] -->|frame_lock| D2["_inference_worker (10 FPS)<br/>YOLO26n INT8 + LightweightSTGCN"]
        D2 -->|Wi-Fi wlan0 power_save off| D3["FallMqttClient<br/>stillsafe/fall_sub -> Pi B"]
    end

    subgraph PiB["Pi B (--role main, 메인 카메라 + 종합 판단)"]
        B1["Picamera2 640x480<br/>_camera_worker"] -->|frame_lock Drop-Oldest| B2["_inference_worker (10 FPS)<br/>YOLO26n INT8 + LightweightSTGCN"]
        B3["로컬 Mosquitto<br/>127.0.0.1:1883"] --> B4["SubCameraReceiver<br/>self.lock + 1.5s stale 만료"]
        B2 --> B5["듀얼 시점 OR 종합 판정<br/>lying / signal.fall = OR<br/>lying_sec = max / people = Pi B"]
        B4 --> B5
        B5 --> B6["FallMqttClient<br/>stillsafe/fall + LWT"]
        B1 --> B7["HTTP MJPEG :8000<br/>원본 latest_frame"]
        B5 --> B8["HTTP MJPEG :8001<br/>draw_control_hud view_frame"]
    end

    subgraph PiC["Pi C (중앙 관제 / 유선 LAN eth0 192.168.10.10)"]
        C1["Mosquitto Broker :1883<br/>stillsafe/fall, stillsafe/status/fall"]
        C2["관제 웹 대시보드 (HTTP Pull)<br/>640x480 ~0.70 Mbps"]
        C3["2인->1인 10초 대기 및<br/>중앙 안전 제어 로직"]
    end

    D3 --> B3
    B6 -- "유선 LAN (eth0)<br/>MQTT 10 FPS, QoS 0" --> C1
    C1 --> C3
    B7 -- "유선 LAN (eth0)" --> C2
    B8 -- "유선 LAN (eth0)" --> C2
```

#### 멀티스레드 동시성 및 통신 보호 설계 (`deploy/main.py`)
1. **Drop-Oldest 최신 프레임 슬롯 (`self.frame_lock`):** `_camera_worker`가 큐에 프레임을 쌓지 않고 단일 슬롯 `self.latest_frame`·`self.latest_frame_ts`를 덮어써, 순간 지연 발생 시에도 영상 지연(lag)이 누적되지 않습니다.
2. **중복 프레임 추론 방어:** `_inference_worker`는 `frame is None or frame_ts == last_processed_ts`이면 5 ms 대기 후 스킵해 동일 프레임 이중 추론으로 인한 상태 머신 카운터 왜곡을 방지합니다.
3. **Pi D 무선 단절 보호 (`SubCameraReceiver`, `SUB_STALE_SEC = 1.5`):** Pi D와 Pi B는 Wi-Fi(`wlan0`)로 통신하므로, 무선 지연 방지를 위해 `sudo iw dev wlan0 set power_save off`를 적용하고, 1.5초 이상 메시지가 끊기면 자동으로 `alive=False` 및 안전 초기 상태로 전환해 오경보 고착을 방지합니다. 콜백 스레드(`_on_message`)와 추론 스레드(`get_valid_state`)는 `self.lock`으로 보호되며 `dict(self.state)` 복사본을 반환합니다.
4. **Pull 방식 HTTP MJPEG 서버:** Pi B가 초경량 HTTP 서버(`8000` 원본, `8001` 관제 HUD)를 열어 두고, Pi C 관제 대시보드가 필요 시 접속해 받아가는(Pull) 구조로 불필요한 푸시 부하를 없앴습니다.

---

## 2. 데이터 및 모델 아키텍처 (`YOLO26n-pose` + `LightweightSTGCN`)

### 2.1 4대 데이터셋 통합 및 정제 전략 (`train_pipeline/step3_build_dataset.py`)

초기 3대 데이터셋(`Le2i` + `UR Fall` + `Custom`)은 수평 누움 비중이 높아 카메라 정면·대각선 축으로 쓰러지는 장면에 취약했습니다. 이를 해소하기 위해 8대 다각도 카메라 데이터셋 **MCFD**를 추가하고, 전 시퀀스를 `10 FPS`로 통일해 `stage3_dataset.npz`를 구축했습니다.

| 데이터셋 | 파일 (`data/processed/`) | 시퀀스 수 | 정제·분할 규칙 (Data Leakage 방지) |
| :--- | :--- | :---: | :--- |
| **Le2i** | `stage2_keypoints.npz` | 190개 영상 | `25/24 FPS → 10 FPS` 변환(깨진 오디오 스트림 제거), `seed=42` 영상 단위 82/18 계층 분할 |
| **UR Fall** | `urfall_3cls_10fps.npz` | 94개 (67이벤트) | `adl-*` 중 모호한 바닥 누움(`y==2`) 16개 제외, 잔여 ADL `y=0` 강제 정제, 이벤트 단위 82/18 분할 |
| **MCFD** | `mcfd_3cls_10fps.npz` | 192개 (24시나리오×8캠) | 공식 Erratum 반영(Scenario 5 Cam 5 지연 `187→18` 등), **시나리오 단위 그룹 분할**로 동일 사건의 8개 카메라가 Train/Val에 나뉘는 누수 원천 차단 |
| **Custom** | `custom_3cls_10fps.npz` | 58개 (4피험자) | `p1`(5), `p2`(20), `p3`(20) → Train(80%, `stride=1`, 좌우반전, **3배 오버샘플링**) / Val(20%); **`p4`(13개) → 완전 미지 피험자 Test 격리** |

> **공개 데이터셋 공식 출처 (References):**  
> - **Le2i:** I. Charfi, J. Miteran, J. Dubois, M. Atri, R. Tourki, *"Optimised spatio-temporal descriptors for real-time fall detection: comparison of SVM and Adaboost based classification"*, *Journal of Electronic Imaging (JEI)*, vol. 22, no. 4, pp. 043007, 2013.  
> - **UR Fall:** B. Kwolek, M. Kępski, *"Human fall detection on embedded platform using depth maps and wireless accelerometer"*, *Computer Methods and Programs in Biomedicine*, vol. 117, no. 3, pp. 489–501, 2014.  
> - **MCFD:** E. Auvinet, C. Rougier, J. Meunier, A. St-Arnaud, J. Rousseau, *"Multiple cameras fall dataset"*, Technical report 1350, DIRO - Université de Montréal, July 2010.

#### 최종 `stage3_dataset.npz` 규모 및 학습 설정
* **텐서 규격:** `(N, 38, 20)` (`C=38` 피처, `T=20` 프레임 = 2.0초 @ 10 FPS)
* **분할 분포:**
  * `Train`: **`53,120`** (`normal=36,850`, `falling=1,870`, `fallen=14,400`)
  * `Val`: **`6,941`** (`normal=5,693`, `falling=196`, `fallen=1,052`)
  * `Test(p4)`: **`1,136`** (`normal=371`, `falling=72`, `fallen=693`)
* **불균형 손실 가중치 & 증강 (`train_pipeline/train.py`):**
  * 역빈도 가중치 상한 `6.0` 클리핑 → **`[1.0, 6.0, 2.56]`** 적용 (`CrossEntropyLoss`, `AdamW`, `CosineAnnealingLR`, Val 3클래스 Macro-F1 기준 최적 체크포인트 저장)
  * `WindowDataset._augment`: 50% 확률 좌우 반전(`x` 부호 반전 + `FLIP_PAIRS` 좌/우 관절 스왑) + 유효 프레임(`valid_mask`) 한정 가우시안 노이즈(`std=0.015`) 주입
* **UR Fall ADL 정제 효과 (Phase 3 검증):** Accuracy `87.55% → 92.74%`(+5.19%p), Macro-F1 `0.6795 → 0.7250`, Fallen Precision `0.5081 → 0.6858`, **`Normal → Fallen` 오탐 `437건 → 121건` (-72.3% 감소)**

---

### 2.2 38차원 불변 피처 전처리 파이프라인 (`core/preprocess.py`, SSOT)

학습과 추론이 동일한 `extract_math_features()`를 호출하여 Train-Inference Skew를 차단합니다.

```text
[원본 프레임 (480, 640, 3) uint8 BGR]
  └─ preprocess_frame(): letterbox(320x320, 회색 114) -> BGR->RGB -> CHW -> [0, 1] float32
     ▶ (1, 3, 320, 320)

[Stage 1 ONNX 출력 (1, 56, 2100) 또는 End-to-End (1, N, 57)]
  └─ decode_all_people(): PERSON_CONF_THRESH(0.5) 필터 + 2단계 조건부 IoU/IoS NMS + 패딩/스케일 역변환
     ▶ boxes (M, 4), scores (M,), kpts_all (M, 17, 3)

[작업자 1명 1프레임 관절 (17, 3)]
  └─ extract_person_step() -> extract_math_features(kpts[None, ...])
     ├─ [예외 가드] 유효 관절 < 4개 / 어깨·골반 미검출 / torso_len < 1e-3 -> 0-벡터(valid=False), prev_head_y=None
     ├─ [0:34]  norm_xy = clip((xy - hip) / torso_len, -5, 5), 미검출 관절 0.0 마스킹
     ├─ [34]    torso_angle = arctan2(|dx|, max(-dy, 1e-3))  (0=직립, π/2=수평)
     ├─ [35]    aspect_ratio = clip(h / (w + 1e-6), 0, 10)
     ├─ [36]    vy = clip((head_y - prev_head_y) / torso_len, -5, 5)  (코 우선, 어깨 폴백)
     └─ [37]    rel_height = clip((ankle_y - shoulder_y) / torso_len, -5, 5)
     ▶ feat_38 (38,) -> deque(maxlen=20) -> .T[None, ...] -> (1, 38, 20)
```

---

### 2.3 Stage 1 & Stage 2 모델 아키텍처 상세

#### Stage 1: `YOLO26n-pose` Static INT8 (`deploy/models/yolo26n-pose_int8.onnx`)
* **업그레이드 근거 (`2026-12-03`):** Ultralytics 공식 640 스펙 기준 `YOLO26n-pose`는 `YOLO11n-pose`와 동일한 파라미터(`2.9M`)·유사 FLOPs(`7.6B` vs `7.5B`)이면서 COCO 포즈 `mAP50-95`가 **`50.0 → 57.2`**(+7.2%p) 높고 CPU ONNX 속도가 **`52.4 → 40.3 ms`**로 더 빠름.
* **정적 양자화 (`deploy/quantize_yolo26.py`):** Le2i `Coffee_room_01`, `Home_01` 120샘플 캘리브레이션 기반 QDQ Static INT8 (`per_channel=True`, `QUInt8` 활성 / `QInt8` 가중치). 좌표 왜곡을 막기 위해 출력 디코딩 말단 **18개 노드**(`--exclude-tail 18`)를 FP32로 보호.
* **용량 압축:** `11.36 MB (FP32 ONNX)` → **`3.44 MB (INT8 ONNX)`** (**69.7% 압축**).
* **다중 출력 자동 호환 (`decode_pose_yolo`):** 표준 `(1, 56, 2100)`과 End-to-End `(1, N, 57)`을 자동 분기.

#### Stage 2: `LightweightSTGCN` (`train_pipeline/model.py` → `deploy/models/fall_stgcn_le.onnx`)
* **Dual-Stream 구조:**
  1. **관절 그래프 스트림 (`x[:, :34, :]` → `(B, 2, 20, 17)`):** COCO 17관절 행 정규화 인접 행렬 `A_base = D^{-1}(A + I)`에 **학습 가능 엣지 `A_learn`**을 더한 `STGCNBlock` 3층(`2 → 16 → 32 → 32`, `temporal_k=3`) 통과 후 관절축 평균 → `[마지막 시점, 전체 2초 평균]` 결합 `(B, 64)`
  2. **전역 기하·속도 스트림 (`x[:, 34:, :]` → `(B, 4, 20)`):** 2층 `Conv1d(4 → 24 → 24, k=3)` 통과 후 `[마지막 시점, 전체 2초 평균]` 결합 `(B, 48)`
  3. **융합 분류 헤드:** `Concat (B, 112) → Linear(64) → ReLU → Dropout(0.3) → Linear(3)`
* **경량성 및 정합성:** 총 **`20,006` 파라미터**, ONNX 크기 **`82.9 KB`** (기존 `ARFDNetLite` 210.9 KB 대비 **60.7% 축소**), PyTorch vs ONNX 최대 수치 오차 **`1.49e-07`**.

---

## 3. 핵심 판정 로직 및 오탐 방어 (트러블슈팅 로그)

### 3.1 다중 인원 트래커 (`core/multi_tracker.py`) & 3-State 상태 머신 (`core/state_tracker.py`)
1. **5단계 프레임 추적 (`MultiPersonFallManager.update`):**
   * Step 1: 면적 `< 0.5%` 극소 박스 제거 + 발목 관절(15, 16) 기준 `WORK_ZONE_ROI` 판정
   * Step 2: `0.5 * IoU + 0.5 * dist_score` (`frame_diag * 0.35` 정규화) ≥ `0.25` Greedy 1:1 매칭 (급낙상 시 세로→가로 박스 변형에도 ID 유지)
   * Step 3: 미매칭 트랙에 `empty_geom(valid=False)` + **직전 `tr.pred_cls, tr.probs`** 전달로 엎드림 가림 브리지 유지 (`FALLEN` 유예 2.0초 / 정상 1.0초)
   * Step 4: 신규 트랙(`hits=0` 시작) 첫 유효 프레임에 `[feat_38] * 20` 워밍업 적재로 2초 콜드스타트 지연 제거
   * Step 5: 갱신·삭제·생성 완료 후 `hits >= 2` 확정 트랙만 집계해 1프레임 지연 및 유령 박스 차단; 다중 낙상 시 `lying_sec` 최댓값(`worst`) 반환
2. **3-State 상태 머신 (`FallStateTracker.update`):**
   * `NORMAL → FALLING`: `valid & !seated & pred==1` 2프레임(0.2초) 연속
   * `NORMAL → FALLEN`: `pred==2 & settled_lying` 5프레임(0.5초, 1프레임 불일치 완만 감쇠) OR 정적 수평 누움(`torso ≥ 68° & motion < 0.05`) 30프레임(3.0초)
   * `FALLING → FALLEN`: `settled_lying` 또는 `(occluded_bridge & pred==2)` 5프레임(0.5초)
   * `FALLING → NORMAL`: 직립+Normal 즉시 취소 / 비누움+Normal 0.5초 취소 / 누움 미확정 3.0초 타임아웃
   * `FALLEN → NORMAL`: 관절 유실 1.5초 초과 OR `(upright & pred==0)` / `(seated_legs & torso < 45°)` 1.0초(10프레임) 연속 유지

### 3.2 현장 검증 트러블슈팅 로그 (8건)

| # | 발견된 문제 / 버그 | 근본 원인 | 적용된 해결책 |
| :-: | :--- | :--- | :--- |
| **1** | **정면 쓰러짐 미탐 (2D 깊이 소실 & `motion` 폭주)** | 카메라 정면 축으로 엎어지면 원근 축소로 `torso_len`이 10~20 px까지 줄어 정규화 좌표가 서 있는 자세와 유사해지고 `motion`이 폭주함 | ① 상태 머신 전용 `motion_xy` 분모 `max(torso_len, 0.35*kpt_diag, 30px)` 적용 ② AI 고확신(`p_fallen ≥ 0.85`) 누움 경로 추가 ③ **Pi B + Pi D 듀얼 카메라 OR-융합**으로 직교 시점 보완 |
| **2** | **엎드림 직후 관절 유실로 `FALLING` 리셋** | 바닥 접촉 직후 자기 가림으로 0.3~1.0초간 관절 무효/미매칭 발생, 과거 미매칭 시 `pred_cls=0` 하드코딩 | 최근 누움 직후 최대 1.0초 `is_occluded_after_lying` 브리지 + 미매칭 시 직전 `tr.pred_cls, tr.probs` 전달 |
| **3** | **의자 착석·상체 숙임 오경보** | 의자에 앉아 숙이면 `torso_deg` 60~85°·낮은 종횡비로 누움과 유사 | 정강이 수직도 필터(`shin_deg ≤ 38°`, `shin_drop ≥ 0.45`, `ankle_below_hip ≥ 0.60`)로 의자 착석만 차단 |
| **4** | **2인 1조 앞뒤 겹침 시 뒤쪽 작업자 소실 (`people 2→1`)** | 무조건적 IoS 억제(`scores[rem] < scores[a] + 0.25`)가 겹쳐 선 두 사람을 중복 조각으로 삭제 | 큰 박스 종횡비 기준 조건부 IoS 분기: 비기립(`H/W < 1.35`) `+0.25`, 기립(`≥ 1.35`) `-0.15` 엄격 적용 |
| **5** | **Stage 2 ONNX 이중 추론 & 유령 박스 필터 무력화** | `_step_matched_track` 중복 추론 및 `PersonTrack.hits` 기본값 `1` 설정으로 첫 프레임부터 `hits=2` 통과 | ONNX 1회 추론 + EMA(`0.45*raw + 0.55*prev`) 통합, `PersonTrack.hits` 기본값 `0` 수정 |
| **6** | **클래스 가중치 편향 과민 경보** | `[1.0, 6.0, 2.56]` 가중치로 단순 `argmax`가 낮은 낙상 확률에서도 트리거 | `eval_events.py` 검증 기반 `DEFAULT_FALL_PROB_THRESH = 0.65` 적용 |
| **7** | **`people` 1프레임 지연 & ROI 경계 이탈** | 신규 트랙 생성 전 인원 집계 및 쓰러짐 반동으로 발목만 ROI 밖 이탈 시 경보 해제 | Step 5 사후 집계 이동 + 구역 내 낙상 시 `fell_in_zone` 래치로 경보 유지 |
| **8** | **Pi B ↔ Pi D 무선 연결·MJPEG 해상도 검증 이슈** | IP 오타(`21→31`), `systemd` 미재시작으로 해상도 설정 미반영, Wi-Fi 절전 지연 우려 | IP 정정·`systemctl restart stillsafe-fall` 재검증 완료, `wlan0 power_save off` 및 1.5초 stale 타임아웃 적용 |

---

## 4. 최신 정량 벤치마크 수치표 (`YOLO26n-pose INT8` + `LightweightSTGCN`)

### 4.1 Stage 1: `YOLO26n-pose` (`320×320`) COCO & Le2i 정량 평가 (`2026-12-03`)

#### (1) COCO `val2017` (5,000장, `320×320`, PC CPU 측정)

| 단계 | 모델 / 포맷 | 용량 (MB) | `Kpt_mAP50-95` | `Kpt_AP50` | `Kpt_AP75` | `Box_mAP50-95` | `Box_AP50` | PC 지연 (`mean / p95`) | PC `FPS` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 원본 PyTorch | `YOLO26_PyTorch_FP32` | 7.51 | 39.15% | 65.12% | 39.87% | 32.59% | 47.76% | 21.23 / 28.27 ms | 47.11 |
| ONNX 변환 | `YOLO26_ONNX_FP32` | 11.36 | 39.58% | 66.17% | 40.05% | 33.64% | 49.64% | 12.41 / 16.46 ms | 80.58 |
| **최종 INT8** | **`YOLO26_ONNX_INT8`** | **3.44** | **36.33%** | **64.49%** | **35.99%** | **32.53%** | **48.69%** | **9.23 / 11.42 ms** | **108.35** |

#### (2) Le2i 도메인 검출 (`320×320`, `5,629` 프레임) 및 190개 영상 양자화 정합성

| 모델 / 포맷 | 용량 (MB) | `AP50` | `AP75` | `mAP50_95` | `Prec@50` | `Rec@50` | `F1@50` | `Mean_IoU` | PC 지연 (`mean / p95`) | PC `FPS` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `YOLO26_PyTorch_FP32` | 7.51 | 67.70% | 6.05% | 21.86% | 77.96% | 67.37% | 72.28% | 0.6749 | 19.80 / 24.51 ms | 50.51 |
| `YOLO26_ONNX_FP32` | 11.36 | 68.90% | 5.91% | 22.19% | 76.20% | 68.67% | 72.24% | 0.6745 | 11.65 / 14.32 ms | 85.86 |
| **`YOLO26_ONNX_INT8`** | **3.44** | **65.75%** | **5.01%** | **20.57%** | **75.31%** | **65.62%** | **70.13%** | **0.6695** | **9.64 / 12.16 ms** | **103.72** |

* **Le2i 전체 190개 영상 `FP32` vs `INT8` 출력 정합성 (`YOLO26n-pose INT8`):**
  * **5초 최종 경보(`fall_confirmed`) 일치율:** **`99.91%`** (190개 영상 중 1개 외 전부 일치)
  * **쓰러짐 상태 일치율:** **`97.86%`** | **인원 검출 일치율:** **`95.95%`**
  * **바운딩 박스 평균 IoU:** **`0.9406`** (목표 ≥ 0.85 상회) | **17개 관절 평균 오차:** **`2.04 px`** (640×480 기준 0.4% 미만)

---

### 4.2 Stage 2: 3종 아키텍처 정량 비교 (`2026-12-03`, `eval_events.py` 실측)

#### (1) 미지 피험자(`p4`) 윈도우 샘플 단위 평가 (`X_test`, 1,136샘플)

| 아키텍처 (`deploy/models/`) | 파라미터 / ONNX | PC 지연 | 3-Cls Acc | Macro-F1 | Weighted F1 | `Normal` F1 | `Falling` F1 | `Fallen` F1 | Fallen 미탐 (693 중) | 이진 Prec / Rec / **F1** | PR-AUC |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ARFDNetLite` (`fall_arfdnet.onnx`) | 53,379 / 210.9 KB | 0.1160 ms | 60.48% | 0.4732 | 0.6100 | 0.5464 | 0.1849 | 0.6882 | 267건 | 79.56% / 61.57% / 69.42% | 0.8595 |
| `MSTCNSE` (`fall_mstcn_se.onnx`) | 48,867 / 197.5 KB | 0.1938 ms | 62.06% | 0.4997 | 0.6248 | 0.6074 | **0.2149** | 0.6768 | 309건 | **87.95%** / 54.38% / 67.21% | **0.8846** |
| **`LightweightSTGCN` (`fall_stgcn_le.onnx`)** | **20,006 / 82.9 KB** | **0.2416 ms** | **67.78%** | **0.5324** | **0.6794** | **0.6328** | 0.2114 | **0.7529** | **189건 (-29.2%)** | 84.87% / **71.11%** / **77.38%** | 0.8565 |

#### (2) 영상(이벤트) 단위 실시간 시뮬레이션 (`stage2_keypoints.npz` Test 30개 영상, `streak=2`, 순수 AI 기준)

| 아키텍처 | `thr` | Accuracy | Precision | **Recall** | **F1-Score** | PR-AUC | `TP / FP / FN / TN` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ARFDNetLite` | 0.65 / 0.75 | 73.33% | 66.67% | 93.33% *(1건 미탐)* | 77.78% | 0.8288 | 14 / 7 / 1 / 8 |
| `MSTCNSE` | 0.65 | 70.00% | 62.50% | **100.00%** | 76.92% | **0.9776** | 15 / 9 / 0 / 6 |
| `MSTCNSE` | 0.75 | 76.67% | 68.18% | **100.00%** | **81.08%** | **0.9776** | 15 / 7 / 0 / 8 |
| **`LightweightSTGCN`** | **0.65 / 0.75** | **73.33%** | **65.22%** | **100.00% (FN=0)** | **78.95%** | **0.8621** | **15 / 8 / 0 / 7** |

> **최종 채택 이유:** `MSTCNSE`는 공개 Le2i 영상에서는 강하나 실제 우리 카메라 화각(`p4`)에서 이진 Recall이 `54.38%`로 크게 떨어집니다. 반면 `LightweightSTGCN`은 뼈대 그래프 구조 덕분에 **현장 `p4` 이진 F1 `77.38%` (압도적 1위)**, **Le2i 이벤트 Recall `100.00%` (15/15)**, **가장 작은 용량(`82.9 KB`)**을 동시에 달성했습니다.

---

### 4.3 Raspberry Pi 4 최신 실측 벤치마크 (`2026-12-04`, `YOLO26n-pose INT8` + `LightweightSTGCN`, Clean, `runs=100`)

#### (1) 단일 모델 스윕 (`batch=1`)

| 최적화 레벨 (`level`) | 스레드 (`threads`) | Stage 1 (`yolo26n-pose_int8.onnx`, 3.44 MB) `mean / p95 / FPS` | Stage 2 (`fall_stgcn_le.onnx`, 82.9 KB) `mean / p95 / seq/s` |
| :---: | :---: | :---: | :---: |
| `DISABLE` | 1 | 362.37 ms / 362.86 ms (2.8 FPS) | 1.34 ms / 1.40 ms (746.3) |
| `DISABLE` | 2 | 249.04 ms / 249.61 ms (4.0 FPS) | 0.97 ms / 1.03 ms (1,030.9) |
| `DISABLE` | 4 | 199.63 ms / 200.67 ms (5.0 FPS) | 0.86 ms / 0.92 ms (1,162.8) |
| `ALL` | 1 | 143.35 ms / 143.50 ms (7.0 FPS) | 1.23 ms / 1.28 ms (813.0) |
| **`ALL`** | **`2` (운영 권장)** | **85.33 ms / 85.47 ms (11.7 FPS)** | **0.86 ms / 0.91 ms (1,162.8)** |
| `ALL` | `4` (단독 최대) | 57.66 ms / 58.05 ms (17.3 FPS) | 0.73 ms / 0.80 ms (1,369.9) |

#### (2) 전체 E2E 파이프라인 구간별 스레드 실측 (`level=ALL`, `640×480` 프레임)

| 스레드 (`threads`) | 1) 전처리 (`letterbox`) | 2) Stage 1 (`YOLO26 INT8`) | 3) 디코딩 + NMS | 4) 38D피처+ST-GCN+트래커 | 전체 평균 (`mean`) | 중앙값 (`p50`) | 꼬리 지연 (`p95`) | 실측 `FPS` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1` | 7.62 ms | 145.28 ms | 0.23 ms | 0.10 ms | 153.23 ms | 153.21 ms | 153.52 ms | 6.53 FPS |
| **`2` (운영 권장)** | **7.70 ms** | **87.12 ms** | **0.23 ms** | **0.10 ms** | **95.15 ms** | **95.15 ms** | **95.44 ms** | **10.51 FPS** |
| `4` (단독 최대) | 7.65 ms | 59.91 ms | 0.24 ms | 0.10 ms | 67.90 ms | 67.87 ms | 68.46 ms | 14.73 FPS |

* **해석:** `threads=4`는 백그라운드 부하가 없는 단독 측정에서 `67.90 ms (14.73 FPS)`까지 나오지만, 실제 `stillsafe-fall` 서비스에서는 카메라 캡처·MQTT·이중 MJPEG 서버가 동시 가동되므로 CPU 코어 경합과 `p95` 급등을 방지하는 **`threads=2` (`95.15 ms`, `p95 95.44 ms`, `10.51 FPS`)**를 운영 고정값으로 채택했습니다.

#### (3) HTTP Pull MJPEG 해상도별 전송 실측 (`2026-12-02`, Pi B 내부 루프백 10 FPS)

| 설정 해상도 | 평균 JPEG 크기 | 초당 데이터량 (10 FPS) | 전송 간격 | 실측 FPS | 채택 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| `(160, 120)` | 1.3 KB | ~13.0 KB/s (0.10 Mbps) | 100.2 ms | 9.98 FPS | — |
| `(320, 240)` | 2.9 KB | ~29.0 KB/s (0.23 Mbps) | 100.2 ms | 9.98 FPS | — |
| **`(640, 480)`** | **8.8 KB** | **~88.0 KB/s (0.70 Mbps)** | **100.3 ms** | **9.97 FPS** | **최종 채택** |
| `(1280, 960)` | 29.1 KB | ~291.0 KB/s (2.33 Mbps) | 100.1 ms | 9.99 FPS | — |

---

## 5. Pi C 연동 인터페이스 규격 및 운용 레퍼런스

### 5.1 유선 LAN (`eth0`) MQTT 프로토콜 (`deploy/mqtt_client.py`, `deploy/main.py`)
* **네트워크 설정:**
  * `Pi B → Pi C`: 유선 LAN(`eth0`) 환경변수 `MQTT_HOST=192.168.10.10` (Wi-Fi 테스트 기본값 `192.168.20.18`), `MQTT_PORT=1883`
  * `Pi D → Pi B`: `--role sub --main-host <Pi_B_IP>` (Pi B 로컬 Mosquitto `127.0.0.1:1883` 구독, 무선 구간 `wlan0 power_save off` 권장)
* **토픽 및 QoS:**
  * 메인 데이터: `stillsafe/fall` (`QoS=0`, `retain=False`, ~10 FPS)
  * 메인 상태(LWT): `stillsafe/status/fall` (`"online"` / 비정상·정상 종료 시 `"offline"`, `QoS=1`, `retain=True`, `keepalive=5`)
  * 보조 카메라(Pi D): `stillsafe/fall_sub` (`QoS=0`, 1.5초 stale 만료), `stillsafe/status/fall_sub` (`QoS=1`, `retain=True`)
* **발행 전 스키마 검증:** `common.messages.check(msg, SCHEMA[self.topic])` 통과 시에만 발행

#### MQTT JSON 페이로드 스키마 (`stillsafe/fall`)

| 필드 | 타입 | 필수 | 설명 및 생성 규칙 |
| :--- | :---: | :---: | :--- |
| `v` | `int` | 필수 | 프로토콜 버전 (`1`) |
| `seq` | `int` | 필수 | `0`부터 프레임마다 1씩 증가하는 시퀀스 번호 |
| `ts` | `float` | 필수 | 프레임 캡처 Unix timestamp (초, 소수점 3자리) |
| `people` | `int` | 필수 | 작업 구역 내 활성 인원수 (`in_zone` & `missed==0` & `hits>=2`, `Pi B` 단독 기준) |
| `lying` | `bool` | 필수 | `STATE_FALLEN` 진입 여부 (`Pi B` / `Pi D` OR 종합) |
| `lying_sec` | `float` | 필수 | `lying=True`일 때 최대 누적 누움 시간(초, 소수점 3자리), `False`면 `0.0` |
| `signal.fall` | `bool` | 필수 | 5.0초 지속 확정 응급 신호 (`lying and lying_sec >= 5.0`, OR 종합) |
| `conf` | `float` | 선택 | 최위험 작업자 포즈 신뢰도 (`0~1`, `lying=False`면 `0.0`) |
| `infer_ms` | `int` | 선택 | 프레임당 전체 추론·처리 소요 시간 (ms 정수) |

### 5.2 HTTP Pull MJPEG 스트리밍 규격 (`deploy/main.py:run`)
* **포트 `8000` (`http://<Pi_B_IP>:8000/stream.mjpg`):** 원본 카메라 영상(`self.latest_frame`, `640×480`, `~8.8 KB/frame`)
* **포트 `8001` (`http://<Pi_B_IP>:8001/stream.mjpg`):** 관제용 슬림 HUD(`draw_control_hud`: 상단 1줄 `SAFE / LYING / FALLEN` 배너 + ROI 경계 + 바운딩 박스·얇은 스켈레톤)

### 5.3 주요 운용·실행 명령어 (`fall/` 루트 기준)

```bash
# 1. Pi B (메인, 유선 LAN eth0 중앙 관제 192.168.10.10 연동)
MQTT_HOST=192.168.10.10 python -m deploy.main --role main

# 2. Pi D (보조 카메라 -> Pi B 로컬 Mosquitto 송신)
sudo iw dev wlan0 set power_save off
python -m deploy.main --role sub --main-host <Pi_B_IP>

# 3. systemd 자동 실행 서비스 제어 (Pi B)
sudo systemctl restart stillsafe-fall
journalctl -u stillsafe-fall -f
systemctl is-active stillsafe-fall

# 4. Stage 2 학습 및 ONNX 변환 / 정량 평가 (PC)
python -m train_pipeline.train --arch stgcn_le --epochs 40
python -m train_pipeline.eval_events --onnx deploy/models/fall_stgcn_le.onnx --streak 2

# 5. Raspberry Pi 4 E2E & 스윕 벤치마크
python -m deploy.bench_pi --target sweep --threads-list 1 2 4 --levels DISABLE ALL --warmup 10 --runs 100
python -m deploy.bench_pi --target e2e --threads 2 --level ALL --warmup 10 --runs 100
```
