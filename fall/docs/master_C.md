# StillSafe-Fall — 전체 개발 여정 & 마스터 기술 아카이브

> **문서 성격:** 초기 설계 기획(`2026.11.25`)부터 현장 트러블슈팅, `YOLO26n-pose INT8` · `LightweightSTGCN` 모델 업그레이드, 듀얼 카메라·유선 LAN 통합, 최종 Raspberry Pi 4 실측 벤치마크(`2026.12.04`)까지 **노션 개발 기록과 최신 코드·발표 자료를 하나로 통합한 완결판 아카이브**입니다.

---

## 목차
1. [프로젝트 개요 및 최종 시스템 스펙](#1-프로젝트-개요-및-최종-시스템-스펙)
2. [초기 설계와 첫 E2E 파이프라인 개통 (11/25 ~ 11/26)](#2-초기-설계와-첫-e2e-파이프라인-개통-1125--1126)
3. [데이터 정제·4대 데이터셋 확장 및 다중 인원 추적 (11/28 ~ 12/03)](#3-데이터-정제4대-데이터셋-확장-및-다중-인원-추적-1128--1203)
4. [온디바이스 경량화와 2-Stage 모델 업그레이드 여정 (11/30 ~ 12/03)](#4-온디바이스-경량화와-2-stage-모델-업그레이드-여정-1130--1203)
5. [핵심 추론 파이프라인과 현장 트러블슈팅 아카이브](#5-핵심-추론-파이프라인과-현장-트러블슈팅-아카이브)
6. [듀얼 카메라·네트워크 통합 및 Pi C 연동 규격 (12/02 ~ 12/04)](#6-듀얼-카메라네트워크-통합-및-pi-c-연동-규격-1202--1204)
7. [최종 Raspberry Pi 4 실측 벤치마크 리포트 (12/04)](#7-최종-raspberry-pi-4-실측-벤치마크-리포트-1204)
8. [한계점, 발표 전략 메모 및 운용 치트시트 (12/04 ~ 12/05)](#8-한계점-발표-전략-메모-및-운용-치트시트-1204--1205)

---

## 1. 프로젝트 개요 및 최종 시스템 스펙

**StillSafe-Fall**은 GPU/NPU가 없는 **Raspberry Pi 4 (ARM Cortex-A72)** 단독 CPU 위에서 작업 구역 내 **2인 1조 다중 작업자**를 `10 FPS`로 실시간 감시하고, **5.0초 이상 바닥 쓰러짐 확정** 시 **유선 LAN(`eth0`)**을 통해 중앙 관제(`Pi C`)로 MQTT 경보(`stillsafe/fall`)와 실시간 영상(HTTP MJPEG `:8000`/`:8001`)을 제공하는 온디바이스 낙상 감지 시스템입니다.

### 최종 확정 시스템 스펙 한눈에 보기

| 항목 | 최종 배포 사양 | 핵심 달성 수치 / 근거 |
| :--- | :--- | :--- |
| **하드웨어 구성** | `Pi B` (메인, `--role main`) + `Pi D` (보조, `--role sub`) | 직교 2대 카메라 OR-융합으로 2D 정면 깊이 소실·사각지대 보완 |
| **Stage 1 (포즈 추출)** | `yolo26n-pose_int8.onnx` (`320×320`, Static INT8 QDQ, **3.44 MB**) | COCO `Kpt_AP50 64.49%` · Le2i 5초 경보 일치율 **`99.91%`** · 관절 오차 **`2.04 px`** |
| **Stage 2 (시계열 분류)** | `fall_stgcn_le.onnx` (`LightweightSTGCN`, 20,006 params, **82.9 KB**) | 미지 피험자(`p4`) 이진 F1 **`77.38%`** · Le2i 이벤트 Recall **`100.00%` (15/15, FN=0)** |
| **RPi 4 실측 성능 (`th=2`)** | E2E **`95.15 ms`** (`p95 95.44 ms`, **`10.51 FPS`**) | `100 ms / 10 FPS` 실시간 예산 충족 (단독 `th=4` 최대 `67.90 ms / 14.73 FPS`) |
| **Pi C 연동 통신** | **유선 LAN (`eth0`)** MQTT(`192.168.10.10:1883`) + HTTP Pull MJPEG | 물리 `GPIO` 점퍼선 미사용, `640×480` MJPEG `8.8 KB/f (~0.70 Mbps, 9.97 FPS)` |
| **책임 분리 원칙** | `Pi B` = 상태 감지·발행 / `Pi C` = 설비 제어·2인→1인 10초 대기 | 2인 1조 감지를 위해 YOLO는 상시 가동, 설비 통제권은 중앙 관제 전담 |

---

## 2. 초기 설계와 첫 E2E 파이프라인 개통 (11/25 ~ 11/26)

### 2.1 초기 기획과 핵심 설계 의사결정 (`초기 계획`)
프로젝트 시작 시 가장 먼저 정한 4가지 설계 원칙은 끝까지 시스템의 뼈대가 되었습니다.
1. **학습·추론 FPS 통일 (`10 FPS`):** Le2i 원본 영상 190개는 `25 FPS`(130개)와 `24 FPS`(60개)가 혼재되어 있었고, 일부 `.avi` 파일은 오디오 스트림 헤더 손상(`mp3float Header missing`, `malloc invalid size`)으로 커널 크래시를 일으켰습니다. 오디오를 제거한 `.mp4` 변환과 `10 FPS` 리샘플링으로 데이터셋과 실시간 카메라 주기를 통일했습니다.
2. **영상·피험자 단위 분할 원칙:** 프레임 단위로 랜덤 분할하면 같은 영상의 인접 프레임이 Train/Test에 섞여 가짜 고성능이 나오므로, 반드시 **영상·이벤트·피험자 단위 분할**을 적용하기로 확정했습니다.
3. **체격·카메라 거리 불변 38차원 피처 설계:** 원본 픽셀 좌표는 키와 카메라 거리에 따라 달라지므로, 골반 중심·척추 길이 정규화 17관절(`34D`)에 `torso_angle`, `aspect_ratio`, `vy`, `rel_height` 4개 기하·속도 피처를 결합한 `(T, 38)` 입력 규격을 정의했습니다.
4. **3클래스(`Normal`, `Falling`, `Fallen`) + Recall 최우선 평가:** 낙상 프레임이 전체의 소수인 불균형 환경에서는 단순 Accuracy가 무의미하므로, 실제 사고를 놓치지 않는 **Recall**을 최우선으로 두고 Precision·F1·PR-AUC를 함께 검증하기로 했습니다.

### 2.2 "모델보다 파이프라인 먼저" — E2E 개통과 현장 한계 발견 (11/25 ~ 11/26)
* **E2E 우선 개통 전략:** 완벽한 가중치를 기다리지 않고 초기 ONNX(`yolo11n-pose.onnx` + 더미 `fall_conv1d.onnx`)로 `[카메라 입력 → 전처리 → YOLO → 특징 추출 → 분류 → 10 FPS 루프(perf_counter) → MQTT 발행]` 전 구간을 먼저 연결했습니다.
* **초기 하드웨어/운영 이슈:** 카메라 케이블 접촉 불량으로 오류가 발생해 다른 팀 케이블로 교체해 정상화했고, `mosquitto_pub`으로 `stillsafe/fall` JSON 페이로드 송수신을 개통했습니다.
* **직접 촬영한 현장 구도 테스트에서 발견한 2가지 치명적 한계:**
  * 앞·뒤·대각선·측면 구도에서 `[바로 쓰러짐 / 쓰러졌다 기립 / 앉았다가 천천히 쓰러짐 / 앉았다 기립 / 비틀거림]` 시나리오를 직접 촬영해 검증했습니다.
  * **한계 1 — 느린 낙상 미탐:** `[일어남 → 앉음 → 천천히 넘어짐]` 동작에서 빠른 낙하 속도에만 반응하던 초기 모델이 `Falling` 단계를 밟지 못해 `Fallen`으로 전이되지 않았습니다.
  * **한계 2 — 초기 누움 미탐:** 영상 시작 시점부터 이미 바닥에 누워 있는 경우 `Falling` 전이 이벤트가 없어 쓰러짐을 감지하지 못했습니다.
* **해결 방향 전환:** 단순 2단계 전이에서 벗어나 **3클래스 시계열 분류 모델(`ARFDNet` 논문 분석 → 직접 구현) + 정적 바닥 방치 직접 진입을 지원하는 3-State 상태 머신**으로 아키텍처를 확장했습니다.

---

## 3. 데이터 정제·4대 데이터셋 확장 및 다중 인원 추적 (11/28 ~ 12/03)

### 3.1 UR Fall ADL 정제와 오탐 -72.3% 감축 (11/28 ~ 11/29)
2명이 동시에 등장하는 테스트 영상에서 오탐이 잦아 원인을 추적한 결과, **UR Fall의 `adl-*` 일상 동작 중 바닥에 누운 모호한 구간(`y==2`)**이 라벨을 오염시키고 과도한 클래스 가중치(`5.4`)가 오경보를 유발하고 있었습니다. 모호한 ADL 16개를 제거하고 잔여 ADL을 `y=0`으로 정제한 뒤 가중치를 조정하자 극적인 개선이 확인되었습니다.

| 평가 지표 | 정제 전 (ADL 미정제 · 가중치 5.4) | 정제 후 (ADL 정제 · 가중치 2.44) | 변화 |
| :--- | :---: | :---: | :---: |
| **Accuracy** | 87.55% | **92.74%** | **+5.19%p** |
| **Macro-F1** | 0.6795 | **0.7250** | **+0.0455** |
| **`fallen` Precision / F1** | 0.5081 / 0.6286 | **0.6858 / 0.7016** | **+0.1777 / +0.0730** |
| **`normal → fallen` 오탐** | 437건 | **121건** | **-72.3% 감소** |

### 3.2 4대 데이터셋 통합 (`MCFD` 추가) 및 최종 규모 (12/03)
기존 3대 데이터셋(`Le2i` + `UR Fall` + `Custom`)은 측면·수평 누움 비중이 높아 정면·대각선 축으로 웅크려 쓰러지는 자세에 약했습니다. 이를 보완하기 위해 **8대 다각도 카메라 데이터셋 MCFD**를 통합하고(공식 Erratum의 Scenario 5 Cam 5 지연 `187 → 18` 등 반영), 시나리오 단위 그룹 분할로 카메라 간 데이터 누수를 원천 차단했습니다.

| 데이터셋 | 파일 (`data/processed/`) | 시퀀스 수 | 분할·정제 규칙 |
| :--- | :--- | :---: | :--- |
| **Le2i** | `stage2_keypoints.npz` | 190개 영상 | `seed=42`, 영상 단위 82/18 계층 분할 |
| **UR Fall** | `urfall_3cls_10fps.npz` | 94개 (67이벤트) | 모호한 ADL 16개 제외, 이벤트 단위 82/18 분할 |
| **MCFD** | `mcfd_3cls_10fps.npz` | 192개 (24시나리오×8캠) | **시나리오 단위 그룹 분할** (8대 카메라 동일 분할 배정) |
| **Custom** | `custom_3cls_10fps.npz` | 58개 (4피험자) | `p1`(5)·`p2`(20)·`p3`(20) Train(`stride=1`, 좌우반전, 3배 오버샘플링)/Val · **`p4`(13) 미지 피험자 Test 격리** |

> **공개 데이터셋 공식 출처 (References):**  
> - **Le2i:** I. Charfi, J. Miteran, J. Dubois, M. Atri, R. Tourki, *"Optimised spatio-temporal descriptors for real-time fall detection: comparison of SVM and Adaboost based classification"*, *Journal of Electronic Imaging (JEI)*, vol. 22, no. 4, pp. 043007, 2013.  
> - **UR Fall:** B. Kwolek, M. Kępski, *"Human fall detection on embedded platform using depth maps and wireless accelerometer"*, *Computer Methods and Programs in Biomedicine*, vol. 117, no. 3, pp. 489–501, 2014.  
> - **MCFD:** E. Auvinet, C. Rougier, J. Meunier, A. St-Arnaud, J. Rousseau, *"Multiple cameras fall dataset"*, Technical report 1350, DIRO - Université de Montréal, July 2010.

* **최종 `stage3_dataset.npz` (`(N, 38, 20)`):**
  * `Train`: **53,120** (`normal=36,850`, `falling=1,870`, `fallen=14,400`) → 손실 가중치 `[1.0, 6.0, 2.56]` (상한 6.0 클리핑)
  * `Val`: **6,941** (`normal=5,693`, `falling=196`, `fallen=1,052`)
  * `Test(p4)`: **1,136** (`normal=371`, `falling=72`, `fallen=693`)

---

## 4. 온디바이스 경량화와 2-Stage 모델 업그레이드 여정 (11/30 ~ 12/03)

### 4.1 병목 진단과 경량화 원리 정리
1. **PC 연산자 프로파일링(`bench_pi.py --target profile`) 결과:**
   * 전체 E2E 시간의 **약 89% 이상이 Stage 1(YOLO Pose)**에 집중되어 있고, YOLO 내부 노드 커널 시간의 **70.1%가 `Conv` 연산**임을 확인했습니다. (`QuickGelu 10.4%`, `Softmax 4.3%`, `Concat 3.5%`)
   * 따라서 실시간 10 FPS 달성의 핵심은 `320×320` 해상도 축소 + **Stage 1 Static INT8 양자화** + **ONNX Runtime 그래프 최적화(`ORT_ENABLE_ALL`)**였습니다.
2. **포맷별 파일 크기 및 지표 해석 정리 (`벤치마크 원시 데이터`):**
   * `.pt`(PyTorch)는 내부 압축을 적용하는 반면 `.onnx` FP32는 비압축 가중치와 그래프 메타데이터를 포함해 용량이 커지지만, INT8 양자화를 거치면 `.onnx` FP32 대비 **약 70% 압축(3.44 MB)**됩니다.
   * **`OKS` (Object Keypoint Similarity)와 `Kpt_AP75` 하락의 이해:** OKS는 `(관절 오차 d) / (사람 크기 s) / (관절 허용치 k)`를 가우시안으로 변환한 `[0, 1]` 유사도입니다. INT8 양자화의 미세 반올림 오차(`~2 px`)는 초정밀 임계(`OKS ≥ 0.75`)에는 민감하지만, Stage 2는 골반 원점·척추 길이 정규화와 20프레임 시계열·5초 상태 머신을 거치므로 최종 경보 일치율은 **99.91%**로 완벽하게 방어됩니다.

### 4.2 Stage 1 업그레이드: `YOLOv11n-pose` → `YOLO26n-pose INT8` (12/03)
* **교체 이유:** Ultralytics 640 공식 문서 기준 `YOLO26n-pose`는 `YOLO11n-pose`와 동일한 파라미터(`2.9M`)·유사 FLOPs(`7.6B` vs `7.5B`)로 COCO `mAP포즈50-95`가 **`50.0 → 57.2`** 높고 CPU ONNX 속도가 **`52.4 → 40.3 ms`**로 더 빠릅니다.
* **양자화 설계 (`deploy/quantize_yolo26.py`):** Le2i `Coffee_room_01`, `Home_01` 120샘플 캘리브레이션 기반 QDQ Static INT8 (`per_channel=True`) 적용 시, 좌표 왜곡을 막기 위해 **출력 헤드 말단 18개 노드를 FP32로 보호**했습니다.

#### `YOLO26n-pose` (`320×320`) COCO & Le2i 실측 성능표

| 벤치마크 | 모델 / 포맷 | 용량 (MB) | 핵심 정확도 지표 | PC 지연 (`mean / p95`) | PC `FPS` |
| :--- | :--- | :---: | :--- | :---: | :---: |
| **COCO `val2017`** (5,000장) | `YOLO26_PyTorch_FP32` | 7.51 | `Kpt_AP50 65.12%` / `AP75 39.87%` / `mAP 39.15%` / `Box_AP50 47.76%` | 21.23 / 28.27 ms | 47.11 |
| **COCO `val2017`** (5,000장) | `YOLO26_ONNX_FP32` | 11.36 | `Kpt_AP50 66.17%` / `AP75 40.05%` / `mAP 39.58%` / `Box_AP50 49.64%` | 12.41 / 16.46 ms | 80.58 |
| **COCO `val2017`** (5,000장) | **`YOLO26_ONNX_INT8`** | **3.44** | **`Kpt_AP50 64.49%` / `AP75 35.99%` / `mAP 36.33%` / `Box_AP50 48.69%`** | **9.23 / 11.42 ms** | **108.35** |
| **Le2i 검출** (5,629 프레임) | `YOLO26_PyTorch_FP32` | 7.51 | `AP50 67.70%` / `Prec@50 77.96%` / `Rec@50 67.37%` / `F1@50 72.28%` | 19.80 / 24.51 ms | 50.51 |
| **Le2i 검출** (5,629 프레임) | `YOLO26_ONNX_FP32` | 11.36 | `AP50 68.90%` / `Prec@50 76.20%` / `Rec@50 68.67%` / `F1@50 72.24%` | 11.65 / 14.32 ms | 85.86 |
| **Le2i 검출** (5,629 프레임) | **`YOLO26_ONNX_INT8`** | **3.44** | **`AP50 65.75%` / `Prec@50 75.31%` / `Rec@50 65.62%` / `F1@50 70.13%`** | **9.64 / 12.16 ms** | **103.72** |

* **구버전(`YOLOv11n-pose INT8`) 대비 `YOLO26n-pose INT8` 품질 향상 폭:**
  * **COCO:** `Kpt_AP50` `+6.21%p` (`58.28 → 64.49%`), `Kpt_AP75` **`+14.74%p` (1.69배)** (`21.25 → 35.99%`), `Kpt_mAP50-95` `+9.82%p` (`26.51 → 36.33%` — 기존 v11 PyTorch FP32 `33.12%` 추월!)
  * **Le2i 검출:** `AP50` `+2.30%p`, **`Precision@50` `+18.84%p`** (`56.47 → 75.31%`), `F1@50` `+9.15%p` (`60.98 → 70.13%`)
  * **Le2i 190영상 양자화 정합성 (`FP32` vs `INT8`):** **5초 경보 일치율 `99.91%`** (190개 중 1개 외 전부 일치), 쓰러짐 상태 일치율 **`97.86%`**, 인원 일치율 **`95.95%`**, 박스 평균 IoU **`0.9406`**, **관절 평균 오차 `2.04 px`** (기존 2.79 px 대비 `-26.9%` 오차 감소)

### 4.3 Stage 2 업그레이드: `ARFDNetLite` → `MSTCNSE` → `LightweightSTGCN` (12/03)
1D 평면 합성곱(`ARFDNetLite`)은 관절 간 인체 뼈대 연결 구조를 명시적으로 활용하지 못해 카메라 화각 변화에 취약했습니다. 이에 `train_pipeline/model.py`에 3종 아키텍처를 구현하고 동일한 4대 통합 데이터셋(`stage3_dataset.npz`)으로 공정 비교했습니다.

* **최종 채택 모델 — `LightweightSTGCN` (`fall_stgcn_le.onnx`):**
  * **관절 스트림 (`x[:, :34, :]` → `(B, 2, 20, 17)`):** COCO 17관절 정규화 인접 행렬 `A_base` + 학습 가능 잔차 엣지 `A_learn`을 결합한 `STGCNBlock` 3층(`2→16→32→32`) → 관절 평균 후 `[마지막 시점, 2초 평균]` 결합 `(B, 64)`
  * **전역 기하 스트림 (`x[:, 34:, :]` → `(B, 4, 20)`):** 2층 `Conv1d(4→24→24)` → `[마지막 시점, 2초 평균]` 결합 `(B, 48)`
  * **융합 분류:** `(B, 112) → Linear(64) → ReLU → Dropout(0.3) → Linear(3)` | **파라미터 20,006개 · ONNX `82.9 KB` · PyTorch↔ONNX 최대 오차 `1.49e-07`**

#### Stage 2 아키텍처 3종 정량 비교표 (`Test(p4)` 1,136샘플 & Le2i 30영상 이벤트, `2026-12-03`)

| 평가 지표 | `ARFDNetLite` (1D-CNN+GRU) | `MSTCNSE` (Dilated TCN+SE) | **`LightweightSTGCN` (최종 채택)** |
| :--- | :---: | :---: | :---: |
| **파라미터 / ONNX 용량** | 53,379개 / 210.9 KB | 48,867개 / 197.5 KB | **20,006개 (62% ↓) / 82.9 KB** |
| **PC Batch=1 지연 (PyTorch↔ONNX 오차)** | 0.1160 ms (`1.19e-06`) | 0.1938 ms (`1.43e-06`) | **0.2416 ms (`1.49e-07`)** |
| **현장 Test(`p4`) 3-Cls Accuracy** | 60.48% | 62.06% | **67.78% (+7.30%p)** |
| **현장 Test(`p4`) Macro-F1 / Weighted F1** | 0.4732 / 0.6100 | 0.4997 / 0.6248 | **0.5324 / 0.6794** |
| **현장 Test(`p4`) Normal / Falling / Fallen F1** | 0.5464 / 0.1849 / 0.6882 | 0.6074 / **0.2149** / 0.6768 | **0.6328** / 0.2114 / **0.7529** |
| **현장 Test(`p4`) Fallen 미탐 (693건 중)** | 267건 누락 | 309건 누락 | **189건 누락 (-29.2% 감소)** |
| **현장 Test(`p4`) 이진 Prec / Rec / F1** | 79.56% / 61.57% / 69.42% | **87.95%** / 54.38% / 67.21% | 84.87% / **71.11%** / **77.38%** |
| **Le2i 이벤트 Recall (`thr=0.65 / 0.75`, `streak=2`)** | 93.33% (14/15, 1건 미탐) | **100.00% (15/15, FN=0)** | **100.00% (15/15, FN=0)** |
| **Le2i 이벤트 F1 / PR-AUC (`thr=0.65 / 0.75`)** | 77.78% / 0.8288 | 76.92~81.08% / **0.9776** | **78.95% / 0.8621** |

* **채택 결론:** `MSTCNSE`는 공개 Le2i 영상에서는 강하나 실제 우리 카메라 화각(`p4`)에서 이진 Recall이 `54.38%`로 급락했습니다. 반면 `LightweightSTGCN`은 **현장 `p4` 이진 F1 `77.38%` 1위**, **Le2i 이벤트 미탐 0건(`Recall 100%`)**, **가장 작은 용량(`82.9 KB`)**으로 실전 일반화 성능과 경량성을 모두 잡았습니다.

---

## 5. 핵심 추론 파이프라인과 현장 트러블슈팅 아카이브

### 5.1 실시간 텐서 흐름 및 3-State 상태 머신
```text
[Picamera2 640x480 BGR]
  ─▶ letterbox(320x320) ─▶ (1, 3, 320, 320) float32
  ─▶ YOLO26n-pose INT8  ─▶ (1, 56, 2100) [또는 End-to-End (1, N, 57)]
  ─▶ PERSON_CONF_THRESH(0.5) + 조건부 2단계 IoU/IoS NMS ─▶ 작업자별 (17, 3)
  ─▶ Greedy 매칭 (0.5*IoU + 0.5*중심점 거리 >= 0.25) + 38D 피처 ─▶ 버퍼 (1, 38, 20)
  ─▶ LightweightSTGCN (1회 추론) + EMA(0.45*raw + 0.55*prev) + 문턱값(0.65)
  ─▶ FallStateTracker (NORMAL -> FALLING -> FALLEN, 5.0초 확정)
  ─▶ Pi B + Pi D OR 종합 판정 ─▶ 유선 LAN MQTT 발행 & HTTP MJPEG(:8000/:8001)
```

### 5.2 현장 트러블슈팅 전체 로그 (8건)

| # | 문제 상황 | 원인 규명 | 적용된 해결책 |
| :-: | :--- | :--- | :--- |
| **1** | **정면 쓰러짐 미탐 (2D 깊이 소실 & `motion` 폭주)** | 카메라를 향해 정면으로 엎어지면 원근 축소로 `torso_len`이 짧아져 정규화 좌표가 직립과 유사해지고, 2~3 px 관절 떨림이 나눗셈에서 폭주함 | ① 상태 머신 전용 `motion_xy` 분모 `max(torso, 0.35*diag, 30px)` 분리 ② `is_ai_confident_lying (p_fallen ≥ 0.85)` 추가 ③ **Pi B + Pi D 2대 카메라 교차 시점 OR-융합**으로 근본 해결 |
| **2** | **엎드림 직후 관절 일시 유실로 전이 끊김** | 바닥 접촉 직후 자기 가림으로 0.3~1.0초간 관절 무효/미매칭 발생, 과거 미매칭 시 `pred_cls=0` 하드코딩 | 최근 누움 직후 최대 1.0초 `is_occluded_after_lying` 브리지 + 미매칭 트랙에 직전 `tr.pred_cls, tr.probs` 전달 |
| **3** | **의자 착석·상체 숙임 오탐** | 의자에 앉아 숙이면 `torso_deg` 60~85°·낮은 종횡비로 누움과 유사 | 정강이 수직도 필터(`shin_deg ≤ 38°`, `shin_drop ≥ 0.45`, `ankle_below_hip ≥ 0.60`)로 의자 착석만 차단 |
| **4** | **2인 1조 앞뒤 겹침 시 뒤쪽 작업자 소실 (`2→1`)** | 무조건적 IoS 억제(`scores[rem] < scores[a] + 0.25`)가 서 있는 2명을 중복 조각으로 삭제 | 큰 박스 종횡비 기준 조건부 IoS 분기: 비기립(`H/W < 1.35`) `+0.25`, 기립(`≥ 1.35`) `-0.15` 엄격 적용 |
| **5** | **Stage 2 ONNX 이중 추론 & 유령 박스 필터 버그** | `_step_matched_track` 내 중복 호출 및 `PersonTrack.hits` 기본값 `1` 설정으로 첫 프레임부터 `hits=2` 통과 | ONNX 1회 추론 + EMA 스무딩 통합, `hits` 기본값 `0` 수정(`hits >= 2` 정상 작동) |
| **6** | **학습 가중치 편향 과민 경보** | `[1.0, 6.0, 2.56]` 가중치로 단순 `argmax`가 낮은 확률에서도 낙상 트리거 | `eval_events.py` 검증 기반 `DEFAULT_FALL_PROB_THRESH = 0.65` 적용 |
| **7** | **`people` 1프레임 지연 & ROI 경계 이탈** | 신규 트랙 생성 전 집계 + 쓰러짐 반동으로 발목만 ROI 밖 이탈 시 경보 해제 | Step 5 사후 집계 이동 + 구역 내 쓰러짐 `fell_in_zone` 경보 유지 래치 |
| **8** | **네트워크·서비스 운영 이슈** | MJPEG 해상도 테스트 시 `systemd` 미재시작으로 설정 미반영, Pi D 접속 IP 오타(`21→31`), 무선 절전 지연 우려 | `systemctl restart stillsafe-fall` 재검증, IP 정정, `wlan0 power_save off` 및 `1.5s stale` 보호 적용 |

---

## 6. 듀얼 카메라·네트워크 통합 및 Pi C 연동 규격 (12/02 ~ 12/04)

### 6.1 시스템 제어권 분담 의사결정 (11/30 ~ 12/02)
* 2인 1조 감지를 위해 YOLO는 매 순간 가동되어야 하며, `Pi B`는 매 프레임 상태를 중앙 관제(`Pi C`)로 발행해야 합니다.
* 논의 결과 **"설비 가동 통제권은 `Pi B`가 아니라 중앙 관제(`Pi C`)가 갖는 것이 구조적으로 맞다"**고 결론 내렸고, **2인 → 1인 전환 시 10초 대기 판단도 `Pi C`에서 처리**하도록 역할을 명확히 분리했습니다.

### 6.2 HTTP Pull MJPEG 해상도 실측 및 `640×480` 채택 (12/02)
Pi B 내부에 초경량 HTTP 웹 서버(`8000` 원본 / `8001` HUD)를 열어 두고, 외부 관제 기기가 접속해 받아가는 **Pull 방식**으로 구현했습니다. 최초 측정에서 `systemctl restart stillsafe-fall`을 누락해 모든 해상도가 `43.8 KB`로 동일하게 찍히는 실수를 잡아낸 뒤, 재시작 후 정확히 재측정해 화질과 대역폭 균형이 최적인 **`(640, 480)`**을 최종 확정했습니다.

| 설정 해상도 | 평균 JPEG 크기 | 초당 데이터량 (10 FPS) | 전송 간격 | 실측 FPS | 결정 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| `(160, 120)` | 1.3 KB | ~13.0 KB/s (0.10 Mbps) | 100.2 ms | 9.98 FPS | 저화질 |
| `(320, 240)` | 2.9 KB | ~29.0 KB/s (0.23 Mbps) | 100.2 ms | 9.98 FPS | — |
| **`(640, 480)`** | **8.8 KB** | **~88.0 KB/s (0.70 Mbps)** | **100.3 ms** | **9.97 FPS** | **최종 채택** |
| `(1280, 960)` | 29.1 KB | ~291.0 KB/s (2.33 Mbps) | 100.1 ms | 9.99 FPS | 고대역폭 |

### 6.3 유선 LAN (`eth0`) + Wi-Fi (`wlan0`) 하이브리드 듀얼 카메라 네트워크 구성
* **실제 하드웨어 통합 방식:** 물리 점퍼선(`GPIO17`)은 연결하지 않고, **유선 LAN(`eth0`)**을 통한 **MQTT(`stillsafe/fall`) + HTTP Pull MJPEG(`:8000`/`:8001`)**만으로 `Pi C` 중앙 관제와 연동합니다.
* **`Pi B ↔ Pi C` (유선 LAN `eth0`):** `MQTT_HOST=192.168.10.10` (포트 `1883`, Wi-Fi 테스트 기본값 `192.168.20.18`). 무선 지연을 배제하고 10 FPS JSON 및 `0.70 Mbps` MJPEG를 안정 송신합니다.
* **`Pi D → Pi B` (Wi-Fi `wlan0` / 핫스팟):** 보조 카메라 `Pi D`는 `--role sub --main-host <Pi_B_IP>`로 `Pi B`의 로컬 Mosquitto(`127.0.0.1:1883`, 토픽 `stillsafe/fall_sub`)에 발행합니다. 무선 절전 지연 방지를 위해 `sudo iw dev wlan0 set power_save off`를 적용하고, `SubCameraReceiver`의 **`1.5초 stale 타임아웃`**으로 Pi D 단절 시 오경보 고착을 방어합니다.
* **듀얼 시점 OR 종합 규칙 (`deploy/main.py`):**
  * `lying = Pi B lying OR Pi D lying` / `signal.fall = Pi B confirmed OR Pi D confirmed`
  * `lying_sec = max(Pi B, Pi D)` / `conf = max(Pi B, Pi D)` (누움 시)
  * `people = Pi B 단독 기준` (동일 구역 2배 중복 카운트 방지)

### 6.4 Pi C 연동 MQTT JSON & MJPEG 인터페이스 규격 요약

| 구분 | 항목 / 엔드포인트 | 규격 |
| :--- | :--- | :--- |
| **MQTT 메인 데이터** | `stillsafe/fall` (`QoS=0`, `retain=False`) | `{"v":1, "seq":int, "ts":float, "people":int, "lying":bool, "lying_sec":float, "signal":{"fall":bool}, "conf":float, "infer_ms":int}` (~10 FPS, `common.messages.check` 사전 검증) |
| **MQTT 생존 상태(LWT)** | `stillsafe/status/fall` (`QoS=1`, `retain=True`) | `"online"` / 정상·비정상 종료 시 `"offline"` (`keepalive=5`) |
| **MJPEG 원본 스트림** | `http://<Pi_B_IP>:8000/stream.mjpg` | HTTP Pull, `640×480` 원본 카메라 영상 (`self.latest_frame`) |
| **MJPEG 관제 HUD** | `http://<Pi_B_IP>:8001/stream.mjpg` | HTTP Pull, `640×480` 슬림 관제 HUD (`draw_control_hud`) |

---

## 7. 최종 Raspberry Pi 4 실측 벤치마크 리포트 (12/04)

> **측정 대상:** `yolo26n-pose_int8.onnx` (3.44 MB) + `fall_stgcn_le.onnx` (82.9 KB)  
> **측정 환경:** Raspberry Pi 4 (ARM Cortex-A72, 4코어, Clean 상태, `batch=1`, `warmup=10`, `runs=100`, `deploy/bench_pi.py`)

### 7.1 단일 모델 스윕 (`threads: 1, 2, 4` × `level: DISABLE, ALL`)

| 최적화 레벨 (`level`) | 스레드 (`threads`) | Stage 1 (`yolo26n-pose_int8.onnx`, 3.44 MB) `mean / p95 / FPS` | Stage 2 (`fall_stgcn_le.onnx`, 82.9 KB) `mean / p95 / seq/s` |
| :---: | :---: | :---: | :---: |
| `DISABLE` | 1 | 362.37 ms / 362.86 ms (2.8 FPS) | 1.34 ms / 1.40 ms (746.3) |
| `DISABLE` | 2 | 249.04 ms / 249.61 ms (4.0 FPS) | 0.97 ms / 1.03 ms (1,030.9) |
| `DISABLE` | 4 | 199.63 ms / 200.67 ms (5.0 FPS) | 0.86 ms / 0.92 ms (1,162.8) |
| `ALL` | 1 | 143.35 ms / 143.50 ms (7.0 FPS) | 1.23 ms / 1.28 ms (813.0) |
| **`ALL`** | **`2` (운영 권장)** | **85.33 ms / 85.47 ms (11.7 FPS)** | **0.86 ms / 0.91 ms (1,162.8)** |
| `ALL` | `4` (단독 최대) | 57.66 ms / 58.05 ms (17.3 FPS) | 0.73 ms / 0.80 ms (1,369.9) |

### 7.2 전체 E2E 파이프라인 구간별 실측 (`level=ALL`, `640×480` 프레임)

| 스레드 (`threads`) | 1) 전처리 (`letterbox`) | 2) Stage 1 (`YOLO26 INT8`) | 3) 디코딩 + NMS | 4) 38D피처+ST-GCN+트래커 | 전체 평균 (`mean`) | 중앙값 (`p50`) | 꼬리 지연 (`p95`) | 실측 `FPS` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `1` | 7.62 ms | 145.28 ms | 0.23 ms | 0.10 ms | 153.23 ms | 153.21 ms | 153.52 ms | 6.53 FPS |
| **`2` (운영 권장)** | **7.70 ms** | **87.12 ms** | **0.23 ms** | **0.10 ms** | **95.15 ms** | **95.15 ms** | **95.44 ms** | **10.51 FPS** |
| `4` (단독 최대) | 7.65 ms | 59.91 ms | 0.24 ms | 0.10 ms | 67.90 ms | 67.87 ms | 68.46 ms | 14.73 FPS |

### 7.3 핵심 분석
1. **후단 통합 오버헤드 `0.33 ms` (전체의 0.35%):** 디코딩·조건부 IoS NMS(`0.23 ms`)와 38D 피처·`fall_stgcn_le.onnx`·다중 트래커(`0.10 ms`)를 모두 합쳐도 1 ms 미만이며, Stage 2 용량도 `82.9 KB`로 초경량입니다.
2. **왜 `threads=4`가 아닌 `threads=2`를 운영값으로 고정했는가:**
   * 백그라운드 부하가 전혀 없는 Clean 단독 측정에서는 `threads=4`가 `67.90 ms (14.73 FPS)`까지 나오지만, 과거 카메라가 백그라운드에서 가동 중일 때 측정한 경험처럼 실제 운영(`stillsafe-fall`)에서는 Picamera2 캡처·MQTT·이중 MJPEG 인코딩·OS 프로세스가 4개 코어를 함께 사용합니다.
   * 따라서 나머지 2코어의 여유를 남겨 `p95` 꼬리 지연 급등을 막으면서 `100 ms` 예산을 안정적으로 통과하는 **`threads=2` (`95.15 ms`, `p95 95.44 ms`, `10.51 FPS`)**가 최적 운영 설정입니다.

---

## 8. 한계점, 발표 전략 메모 및 운용 치트시트 (12/04 ~ 12/05)

### 8.1 인지하고 있는 한계점 및 현장 운영 유의사항
* **2D 단일 카메라의 깊이 소실 한계:** 모델(`LightweightSTGCN`)과 데이터(`MCFD`)를 크게 보강했더라도 단일 2D 스켈레톤에는 Z축 깊이가 없으므로, 극단적 정면 겹침 사각지대는 **Pi B + Pi D 듀얼 카메라 직교 배치(삼각대/테이블 거치)**와 **5.0초 지속 상태 머신**의 상호 보완으로 운영합니다.
* **무선 구간(Pi D ↔ Pi B) 안정성 관리:** Pi D가 Wi-Fi로 연결될 때 절전 모드에 의한 지연 스파이크를 막기 위해 `wlan0 power_save off`를 유지하며, 부팅 시 자동 적용되도록 `systemd`에 함께 등록하는 것이 권장됩니다.

### 8.2 발표 준비 핵심 원칙 메모 (`2026-12-04~05` 노션 기록)
* **청중(대상)을 명확히 파악하라:** 듣는 사람이 이미 아는 배경 설명이나 팀 구성·역할 분담 나열은 과감히 생략하고, **시스템의 효용 · 정량 결과 · 핵심 트러블슈팅**에 집중한다.
* **대본을 보지 말고 청중 반응을 보며 전달한다:** 청중의 이해도에 따라 기술 세부의 깊이를 즉석에서 조절한다.

### 8.3 현장 운용 & 벤치마크 커맨드 치트시트 (`fall/` 루트 기준)

```bash
# [Pi B 메인] 유선 LAN(eth0) 중앙 관제 연동 실행
MQTT_HOST=192.168.10.10 python -m deploy.main --role main

# [Pi D 보조] Wi-Fi 절전 해제 + Pi B 로컬 브로커로 송신
sudo iw dev wlan0 set power_save off
python -m deploy.main --role sub --main-host <Pi_B_IP>

# [Pi B 서비스 관리] 부팅 자동 실행 systemd 제어
sudo systemctl restart stillsafe-fall
journalctl -u stillsafe-fall -f
sudo systemctl stop stillsafe-fall
systemctl is-active stillsafe-fall

# [RPi 4 벤치마크] 스윕 & E2E 구간별 지연 측정
python -m deploy.bench_pi --target sweep --threads-list 1 2 4 --levels DISABLE ALL --warmup 10 --runs 100
for th in 1 2 4; do
  python -m deploy.bench_pi --target e2e --threads $th --level ALL --warmup 10 --runs 100
done

# [PC 학습 & 평가] 4대 데이터셋 빌드 -> Stage 2 학습/ONNX 변환 -> 이벤트 정량 평가
python -m train_pipeline.step3_build_dataset
python -m train_pipeline.train --arch stgcn_le --epochs 40
python -m train_pipeline.eval_events --onnx deploy/models/fall_stgcn_le.onnx --streak 2
```
