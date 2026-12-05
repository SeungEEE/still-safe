# StillSafe-Fall — 팀 발표용 핵심 요약본 (Slide 1~6)

> **기준 코드:** `still-safe/fall` 최신 배포본 (`YOLO26n-pose INT8` + `LightweightSTGCN` + 듀얼 카메라 Pi B/Pi D OR-융합)  
> **구성:** PPT 5~6장 분량 (슬라이드당 핵심 메시지 · 표 · 도식 중심)

---

## Slide 1. 역할 및 최종 시스템 아키텍처

### 담당 역할
* **온디바이스 실시간 다중 인원 낙상 감지 모듈 (`Pi B` 메인 / `Pi D` 보조)**
* 작업 구역 내 **2인 1조 다중 작업자 추적**, **5.0초 지속 쓰러짐 확정**, **하드웨어 인터록(GPIO17)** 및 **중앙 관제(Pi C) MQTT·MJPEG 연동**

### 최종 듀얼 카메라 & 유선 LAN 시스템 아키텍처

```mermaid
flowchart LR
    subgraph PiD["Pi D (보조 카메라 / --role sub)"]
        D_CAM["Picamera2<br/>640x480"] --> D_AI["YOLO26n-pose INT8<br/>+ LightweightSTGCN"]
        D_AI --> D_MQTT["MQTT Pub<br/>stillsafe/fall_sub"]
    end

    subgraph PiB["Pi B (메인 카메라 / --role main)"]
        B_CAM["Picamera2<br/>640x480"] --> B_AI["YOLO26n-pose INT8<br/>+ LightweightSTGCN<br/>+ MultiPersonFallManager"]
        B_MOSQ["로컬 Mosquitto<br/>127.0.0.1:1883"] --> B_RX["SubCameraReceiver<br/>(1.5초 stale 차단)"]
        B_AI --> B_OR["OR 종합 판정<br/>lying / fall_confirmed = OR<br/>lying_sec = max<br/>people = Pi B 단독"]
        B_RX --> B_OR
    end

    subgraph PiC["Pi C (중앙 관제 / 유선 LAN 192.168.10.10)"]
        C_MQTT["MQTT Broker :1883<br/>stillsafe/fall<br/>stillsafe/status/fall"]
        C_UI["관제 대시보드<br/>MJPEG :8000 / :8001"]
        C_HW["Pi C GPIO22 &<br/>ESP32 GPIO26 인터록"]
    end

    D_MQTT -- "LAN MQTT" --> B_MOSQ
    B_OR -- "유선 LAN MQTT (10 FPS, QoS 0)" --> C_MQTT
    B_OR -- "Fail-Safe GPIO17<br/>(안전=HIGH / 확정=LOW)" --> C_HW
    B_OR -- "HTTP MJPEG<br/>:8000 원본 / :8001 HUD" --> C_UI
```

* **유선 LAN / Wi-Fi 무수정 전환:** `MQTT_HOST` 환경변수 주입 (`유선 192.168.10.10` / `Wi-Fi 192.168.20.18`, `deploy/main.py` + `configs/config.py`)
* **실시간 스레드 구조:** `_camera_worker`(Drop-Oldest 최신 프레임 유지) + `_inference_worker`(10 FPS 페이싱) + `SubCameraReceiver` + `FallMqttClient` + 이중 MJPEG 서버

---

## Slide 2. 데이터셋 및 2-Stage 모델 아키텍처

### 4대 데이터셋 통합 구성 (`stage3_dataset.npz`)
* **총 534개 시퀀스 통합:** `Le2i`(190) + `UR Fall`(94, 모호 ADL 정제) + `MCFD`(192, 24시나리오×8카메라 시나리오 단위 분할로 누수 차단) + `Custom`(58, 피험자 `p1~p3` 학습 / **`p4` 미지 피험자 Test 분리**)
* **윈도우 규모 (`T=20`, 2.0초 @ 10 FPS):** Train `53,120` (`36,850 / 1,870 / 14,400`) · Val `6,941` · Test(`p4`) `1,136`
* **38차원 불변 피처 (`core/preprocess.py` SSOT 공유):** 골반 원점·척추 길이 정규화 17관절(`34D`) + `torso_angle`, `aspect_ratio`, `vy`, `rel_height`(`4D`)

### 2-Stage 경량 파이프라인 (`YOLO26n-pose INT8` + `LightweightSTGCN`)

```text
[640x480 BGR] ─▶ letterbox ─▶ (1, 3, 320, 320)
   ─▶ Stage 1: yolo26n-pose_int8.onnx (3.44 MiB / 3.61 MB, Static INT8 QDQ, 말단 18노드 FP32 보호)
   ─▶ 디코딩 + 조건부 IoU/IoS NMS ─▶ 작업자별 (17, 3) ─▶ (38,) ─▶ 20프레임 버퍼 (1, 38, 20)
   ─▶ Stage 2: fall_stgcn_le.onnx (82.9 KB, 20,006 params, FP32 ONNX)
        ├─ [0:34] -> (1, 2, 20, 17) -> 3-Layer ST-GCN (고정 뼈대 A_base + 학습 엣지 A_learn) -> (1, 64)
        └─ [34:38] -> (1, 4, 20)    -> 2-Layer Conv1d (전역 기하·속도 스트림)              -> (1, 48)
        └─ Concat (1, 112) -> MLP(64 -> 3) -> Softmax [Normal, Falling, Fallen]
```

### Stage 2 아키텍처 3종 비교 (동일 `stage3_dataset.npz` · `eval_events.py` 실측)

| 아키텍처 | 파라미터 | ONNX 크기 | Test(`p4`) 3-Cls Acc | Test(`p4`) Macro-F1 | Test(`p4`) Binary F1 | 이벤트 Recall (`thr=0.65`) | 채택 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `ARFDNetLite` (1D-CNN+GRU) | 53,379 | 210.9 KB | 60.48% | 0.4732 | 69.42% | 93.33% (14/15) | 기존 |
| `MSTCNSE` (Dilated TCN+SE) | 48,867 | 197.5 KB | 61.97% | 0.4945 | 67.21% | 100.00% (15/15) | 후보 |
| **`LightweightSTGCN` (`stgcn_le`)** | **20,006** | **82.9 KB** | **67.78%** | **0.5324** | **77.38%** | **100.00% (15/15, FN=0)** | **최종 채택** |

---

## Slide 3. 핵심 판정 로직 및 현장 오탐 방어

### 3-State 상태 머신 (`NORMAL → FALLING → FALLEN`) + 5.0초 확정
1. **진입 경로 3중화 (급낙상·느린 낙상·초기 방치 모두 포착)**
   * **급낙상:** `Falling(1)` 2프레임(0.2초) 연속 → `FALLING` 진입 → 안정 누움 5프레임(0.5초) 유지 시 `FALLEN` 확정
   * **느린 낙상:** `Fallen(2)` + 안정 누움 5프레임(0.5초) 유지 시 `FALLEN` 직행 (1프레임 깜빡임 완만 감쇠)
   * **초기 방치 구제:** AI가 `Normal`이어도 완전 수평(`torso ≥ 68°`) + 정지(`motion < 0.05`) 3.0초 지속 시 `FALLEN` 직행
2. **최종 응급 경보:** `FALLEN` 상태에서 `lying_sec ≥ 5.0s` 지속 시 `fall_confirmed=True` & `GPIO17 LOW`
3. **복귀 히스테리시스:** 기립(`torso < 45°`, `H/W > 1.3`) 또는 의자 착석 회복(`torso < 45°`) 1.0초(10프레임) 연속 유지 시 해제

### 실제 현장 버그 대응 6대 오탐·미탐 방어 장치

| 현장 이슈 | 구현된 방어 로직 (`core/`) | 효과 |
| :--- | :--- | :--- |
| **학습 가중치 편향 과민 경보** | EMA 스무딩(`0.45*cur + 0.55*prev`) + `p(Fg)+p(Fn) < 0.65` 강제 Normal | 단발 스파이크 오경보 차단 |
| **의자에 앉아 상체 숙임 오탐** | 정강이 수직도(`shin_deg ≤ 38°`, `shin_drop ≥ 0.45`, `ankle_below_hip ≥ 0.60`) 착석 필터 | 사무·휴식 착석 오탐 차단 |
| **정면 엎드림 원근 축소·가림** | `motion_xy` 최소 스케일 분모(`max(torso, 0.35*diag, 30px)`) + AI 고확신(`p_fallen ≥ 0.85`) + 1.0초 가림 브리지 | 정면 낙상 미탐·전이 끊김 해결 |
| **2인 1조 겹침 & 조각 중복** | 자세별 조건부 2단계 IoU/IoS NMS (기립은 `-0.15` 엄격, 누움은 `+0.25` 적극 제거) | 2명→1명 소실 및 중복 카운트 방지 |
| **배경 유령 박스** | `PERSON_CONF_THRESH=0.5`, 면적 `< 0.5%` 제거, `hits ≥ 2` 확정 트랙만 집계 | 1프레임 유령 경보 원천 차단 |
| **ROI 경계 이탈** | 발목 기준 `WORK_ZONE_ROI` 판정 + 구역 내 쓰러짐 `fell_in_zone` 경보 유지 래치 | 관람객 차단 & 쓰러진 작업자 보호 |

---

## Slide 4. Raspberry Pi 4 실측 성능 요약표

> **측정 환경:** Raspberry Pi 4 (ARM Cortex-A72, CPUExecutionProvider, `640×480` → `320×320`, `runs=100`, `deploy/bench_pi.py`)  
> **참고:** 아래 RPi 4 실측 CSV(`bench_pi_results.csv`, `bench_pi_yolo26.csv`)는 INT8 도입·스레드 최적화 검증 당시 기준(`YOLO11n-pose INT8 3.30 MB` + `ARFDNetLite 125.7 KB`)이며, 최신 배포본은 동일 입력 해상도(`320×320`)의 `YOLO26n-pose INT8 (3.44 MiB / 3.61 MB)` + 2.67배 더 가벼운 `LightweightSTGCN (82.9 KB)`로 교체 완료됨.

### E2E 파이프라인 최적화 전후 비교 (`threads=2`, `ORT_ENABLE_ALL`)

| 지표 | 양자화 전 (FP32 ONNX) | 양자화 후 (INT8 ONNX) | 개선 효과 |
| :--- | :---: | :---: | :---: |
| **Stage 1 모델 용량** | 11.11 MB | **3.30 MB** *(최신 YOLO26n INT8: 3.44 MiB)* | **70.3% 압축 (3.37배 경량)** |
| **Stage 2 모델 용량** | 125.7 KB (`ARFDNetLite`) | **82.9 KB** *(최신 `LightweightSTGCN`)* | **파라미터 2.67배 경량** |
| **Stage 1 단독 지연 (`th=2, ALL`)** | 169.15 ms *(E2E 구간)* | **83.68 ~ 85.12 ms** | **약 50% 단축** |
| **전체 E2E 평균 지연 (`mean`)** | 177.85 ms | **93.84 ~ 94.08 ms** | **100 ms 실시간 예산 충족** |
| **전체 E2E 꼬리 지연 (`p95`)** | 179.11 ms | **94.50 ~ 94.52 ms** | 프레임 드롭 없는 안정성 |
| **실측 처리량 (`FPS`)** | 5.62 FPS | **10.63 ~ 10.66 FPS** | **목표 10 FPS 달성 (1.90배)** |

### 핵심 엔지니어링 검증 지표
* **최적 스레드 선정 (`threads=2`):** RPi 4 E2E 기준 `th=1` `152.04 ms(6.58 FPS)` / **`th=2` `93.84 ms(10.66 FPS)`** / `th=4` `115.38 ms, p95=167.91 ms(8.67 FPS)` → 4스레드는 OS·카메라 경합으로 꼬리 지연 악화
* **INT8 양자화 무결성 (Le2i 190영상 전수 비교):** 바운딩 박스 평균 IoU **`0.9489`**, 관절 평균 오차 **`2.79 px`**, **5초 최종 경보(`fall_confirmed`) 일치율 `99.71%`**

---

## Slide 5. Pi C 연동 인터페이스 규격 (실제 코드 구현 기준)

### 1) MQTT 통신 규격 (`deploy/mqtt_client.py`, `deploy/main.py`, `configs/config.py`)

| 항목 | 메인 송신 (`Pi B → Pi C`) | 보조 송신 (`Pi D → Pi B 로컬`) |
| :--- | :--- | :--- |
| **브로커 주소** | `MQTT_HOST` (기본 `192.168.20.18` / 유선 `192.168.10.10`), 포트 `1883` | `--main-host` (기본 `192.168.20.21`), Pi B는 `127.0.0.1:1883` 구독 |
| **데이터 토픽** | `stillsafe/fall` (`QoS=0`, `retain=False`, ~10 FPS) | `stillsafe/fall_sub` (`QoS=0`, `retain=False`, ~10 FPS, 1.5초 stale 타임아웃) |
| **상태(LWT) 토픽** | `stillsafe/status/fall` (`"online"` / `"offline"`, `QoS=1`, `retain=True`) | `stillsafe/status/fall_sub` (`"online"` / `"offline"`, `QoS=1`, `retain=True`) |
| **스키마 검증** | 발행 전 `common.messages.check(msg, SCHEMA[topic])` 자동 검사 | 동일 클라이언트(`FallMqttClient`) 사용 |

### 2) MQTT JSON 페이로드 스키마 (`stillsafe/fall`)

```json
{
  "v": 1,
  "seq": 142,
  "ts": 1733371200.415,
  "people": 2,
  "lying": true,
  "lying_sec": 5.21,
  "signal": {
    "fall": true
  },
  "conf": 0.874,
  "infer_ms": 94
}
```

* `people`(int): 구역 내 `hits ≥ 2` 활성 인원수 (Pi B 단독 기준, 중복 카운트 방지)
* `lying`(bool) / `lying_sec`(float): `FALLEN` 상태 여부 및 누적 초(`lying=False` 시 `0.0`)
* `signal.fall`(bool): 5.0초 지속 확정 응급 신호 (`lying and lying_sec >= 5.0`, Pi B/Pi D OR 종합)
* `conf`(float): 최위험 작업자 포즈 신뢰도(`lying=False` 시 `0.0`) / `infer_ms`(int): 프레임 처리 소요 ms

### 3) MJPEG 스트리밍 & 하드웨어 인터록 규격

| 인터페이스 | 주소 / 핀 | 출력 내용 및 동작 규칙 |
| :--- | :--- | :--- |
| **MJPEG 원본 스트림** | `http://<Pi_B_IP>:8000/stream.mjpg` | `deploy/main.py` 포트 `8000` (`self.latest_frame`, 원본 640×480) |
| **MJPEG 관제 HUD 스트림** | `http://<Pi_B_IP>:8001/stream.mjpg` | `deploy/main.py` 포트 `8001` (`draw_control_hud`: 1줄 상태 배너 + ROI + 박스/스켈레톤) |
| **하드웨어 인터록 GPIO** | **Pi B `GPIO17`** → Pi C `GPIO22` & ESP32 `GPIO26` | **Fail-Safe Active-High:** 정상 탐지=`HIGH(1)`, 5초 확정·부팅 중·크래시=`LOW(0)` (`sub` 모드는 비활성) |
