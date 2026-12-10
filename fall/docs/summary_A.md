# StillSafe-Fall — 팀 발표용 핵심 요약본 (Slide 1~5)

> **기준:** `still-safe/fall` 최신 배포본 (`YOLO26n-pose INT8` + `LightweightSTGCN`) 및 Raspberry Pi 4 최신 실측 벤치마크 (`2026-12-03~04`)  
> **구성:** PPT 5장 분량 (발표 대상에 맞춰 핵심 효용 · 구조 · 실측 결과 · 연동 규격 중심으로 압축)

---

## Slide 1. 역할 및 최종 시스템 아키텍처

### 담당 역할 및 설계 원칙
* **온디바이스 실시간 다중 인원 낙상 감지 모듈 (`Pi B` 메인 / `Pi D` 보조)**
* **명확한 책임 분리:** `Pi B`는 매 프레임(10 FPS) 작업 구역 내 인원수(`people`)·누움 지속 시간(`lying_sec`)·5초 확정 여부(`signal.fall`)만 객관적으로 발행하고, 설비 가동 제어 및 2인→1인 전환 대기(10초) 판단은 중앙 관제(`Pi C`)가 전담
* **실제 통합 통신 방식:** 물리 점퍼선(`GPIO`) 없이 **유선 LAN(`eth0`)**을 통한 **MQTT(`stillsafe/fall`) + HTTP Pull MJPEG(`:8000`/`:8001`)** 단독 연동

### 최종 듀얼 카메라 & 유선 LAN 아키텍처

```mermaid
flowchart LR
    subgraph PiD["Pi D (보조 카메라 / --role sub)"]
        D_CAM["Picamera2<br/>640x480"] --> D_AI["YOLO26n-pose INT8<br/>+ LightweightSTGCN"]
        D_AI --> D_MQTT["MQTT Pub<br/>stillsafe/fall_sub"]
    end

    subgraph PiB["Pi B (메인 카메라 / --role main)"]
        B_CAM["Picamera2<br/>640x480"] --> B_AI["YOLO26n-pose INT8<br/>+ LightweightSTGCN<br/>+ MultiPersonFallManager"]
        B_MOSQ["로컬 Mosquitto<br/>127.0.0.1:1883"] --> B_RX["SubCameraReceiver<br/>(1.5초 stale 차단)"]
        B_AI --> B_OR["듀얼 시점 OR 종합 판정<br/>lying / signal.fall = OR<br/>lying_sec = max<br/>people = Pi B 단독"]
        B_RX --> B_OR
    end

    subgraph PiC["Pi C (중앙 관제 / 유선 LAN eth0 192.168.10.10)"]
        C_MQTT["MQTT Broker :1883<br/>stillsafe/fall<br/>stillsafe/status/fall"]
        C_UI["관제 대시보드 (HTTP Pull)<br/>:8000 원본 / :8001 HUD"]
    end

    D_MQTT -- "Wi-Fi (power_save off)<br/>MQTT QoS 0" --> B_MOSQ
    B_OR -- "유선 LAN (eth0)<br/>MQTT 10 FPS, QoS 0" --> C_MQTT
    B_OR -- "유선 LAN (eth0)<br/>HTTP MJPEG 640x480 (~0.70 Mbps)" --> C_UI
```

* **유선 LAN / Wi-Fi 무수정 전환:** `MQTT_HOST` 환경변수 (`유선 eth0: 192.168.10.10` / `Wi-Fi 테스트: 192.168.20.18`)
* **자동 부팅 운용:** `systemd` 서비스(`stillsafe-fall`) 등록, Pi D 무선 지연 방지용 `wlan0 power_save off` 적용

---

## Slide 2. 데이터셋 및 2-Stage 모델 아키텍처

### 4대 데이터셋 통합 구성 (`stage3_dataset.npz`, 총 534개 시퀀스)
* **`Le2i`(190)** + **`UR Fall`(94, 모호 ADL 정제)** + **`MCFD`(192, 24시나리오×8카메라 시나리오 단위 분할로 누수 차단)** + **`Custom`(58, `p1~p3` 학습 / `p4` 미지 피험자 Test 격리)**
* **윈도우 규모 (`T=20`, 2.0초 @ 10 FPS):** Train `53,120` · Val `6,941` · Test(`p4`) `1,136` (클래스 가중치 `[1.0, 6.0, 2.56]`)
* **38차원 불변 피처 (학습·추론 SSOT 공유):** 골반 원점·척추 길이 정규화 17관절(`34D`) + `torso_angle`, `aspect_ratio`, `vy`, `rel_height`(`4D`)

### 2-Stage 경량 파이프라인 (`YOLO26n-pose INT8` + `LightweightSTGCN`)

```text
[640x480 BGR] ─▶ letterbox ─▶ (1, 3, 320, 320)
   ─▶ Stage 1: yolo26n-pose_int8.onnx (3.44 MB, Static INT8 QDQ, 말단 18노드 FP32 보호)
   ─▶ 디코딩 + 조건부 IoU/IoS NMS ─▶ 작업자별 (17, 3) ─▶ (38,) ─▶ 20프레임 버퍼 (1, 38, 20)
   ─▶ Stage 2: fall_stgcn_le.onnx (82.9 KB, 20,006 params, FP32 ONNX)
        ├─ [0:34]  -> (1, 2, 20, 17) -> 3-Layer ST-GCN (고정 뼈대 A_base + 학습 엣지 A_learn) -> (1, 64)
        └─ [34:38] -> (1, 4, 20)     -> 2-Layer Conv1d (전역 기하·속도 스트림)              -> (1, 48)
        └─ Concat (1, 112) -> MLP(64 -> 3) -> Softmax [Normal, Falling, Fallen]
```

### Stage 2 아키텍처 3종 비교 (동일 `stage3_dataset.npz` · `eval_events.py` 실측)

| 아키텍처 | 파라미터 / ONNX 용량 | Test(`p4`) 3-Cls Acc | Test(`p4`) Macro-F1 | Test(`p4`) 이진 F1 | Le2i 이벤트 Recall (`thr=0.65`) | 채택 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `ARFDNetLite` (1D-CNN+GRU) | 53,379 / 210.9 KB | 60.48% | 0.4732 | 69.42% | 93.33% (14/15) | 기존 |
| `MSTCNSE` (Dilated TCN+SE) | 48,867 / 197.5 KB | 62.06% | 0.4997 | 67.21% | 100.00% (15/15) | 후보 |
| **`LightweightSTGCN` (`stgcn_le`)** | **20,006 / 82.9 KB** | **67.78%** | **0.5324** | **77.38%** | **100.00% (15/15, FN=0)** | **최종 채택** |

---

## Slide 3. 핵심 판정 로직 및 현장 오탐·미탐 방어

### 3-State 상태 머신 (`NORMAL → FALLING → FALLEN`) + 5.0초 확정
1. **진입 경로 3중화 (급낙상·느린 낙상·초기 방치 전량 포착)**
   * **급낙상:** `Falling(1)` 2프레임(0.2초) 연속 → `FALLING` 진입 → 안정 누움 5프레임(0.5초) 유지 시 `FALLEN` 확정
   * **느린 낙상:** `Fallen(2)` + 안정 누움 5프레임(0.5초) 유지 시 `FALLEN` 직행 (1프레임 깜빡임 완만 감쇠)
   * **초기 방치 구제:** AI가 `Normal`이어도 완전 수평(`torso ≥ 68°`) + 정지(`motion < 0.05`) 3.0초 지속 시 `FALLEN` 직행
2. **최종 응급 경보:** `FALLEN` 상태에서 `lying_sec ≥ 5.0s` 지속 시 `signal.fall = true` 확정 (Pi B / Pi D OR 종합)
3. **복귀 히스테리시스:** 기립(`torso < 45°`, `H/W > 1.3`) 또는 의자 착석 회복(`torso < 45°`) 1.0초(10프레임) 연속 유지 시 해제

### 현장 트러블슈팅 기반 6대 방어 장치

| 현장 이슈 | 구현된 방어 로직 (`core/` · `deploy/`) | 효과 |
| :--- | :--- | :--- |
| **정면 엎드림 원근 축소·2D 깊이 소실** | `motion_xy` 최소 분모(`max(torso, 0.35*diag, 30px)`) + AI 고확신(`p_fallen ≥ 0.85`) + **Pi B/Pi D 듀얼 카메라 OR-융합** | 정면 낙상 미탐 및 사각지대 해소 |
| **엎드림 직후 관절 일시 유실** | 최근 누움 직후 최대 1.0초(10프레임) 가림 브리지 + 미매칭 시 직전 `pred_cls/probs` 유지 | `FALLING → FALLEN` 전이 끊김 방지 |
| **의자 착석·상체 숙임 오탐** | 정강이 수직도 필터(`shin_deg ≤ 38°`, `shin_drop ≥ 0.45`, `ankle_below_hip ≥ 0.60`) | 사무·휴식 착석 오경보 차단 |
| **학습 가중치 편향 과민 경보** | EMA 스무딩(`0.45*cur + 0.55*prev`) + 합산 확률 문턱값 `p(Fg)+p(Fn) < 0.65` 강제 Normal | 단발 스파이크 오경보 억제 |
| **2인 1조 겹침 & 조각 중복** | 자세별 조건부 2단계 IoU/IoS NMS (기립 `-0.15` 엄격, 누움 `+0.25` 적극 제거) | 2명→1명 소실 및 중복 카운트 방지 |
| **유령 박스 & ROI 경계 이탈** | `PERSON_CONF_THRESH=0.5`, 면적 `< 0.5%` 제거, `hits ≥ 2` 확정 트랙만 집계 + `fell_in_zone` 래치 | 유령 경보 차단 & 경계 낙상 보호 |

---

## Slide 4. Raspberry Pi 4 최신 실측 성능 요약표

> **측정 기준 (`2026-12-04`):** Raspberry Pi 4 (ARM Cortex-A72, Clean, `runs=100`, `level=ALL`) — **`yolo26n-pose_int8.onnx` (3.44 MB) + `fall_stgcn_le.onnx` (82.9 KB)**

### 1) Raspberry Pi 4 E2E 파이프라인 스레드별 실측 (`640×480` → `320×320`)

| 스레드 (`threads`) | 1) 전처리 (`letterbox`) | 2) Stage 1 (`YOLO26 INT8`) | 3) 디코딩 + NMS | 4) 38D피처+ST-GCN+트래커 | 전체 평균 (`mean`) | 꼬리 지연 (`p95`) | 실측 `FPS` | 비고 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `1` | 7.62 ms | 145.28 ms | 0.23 ms | 0.10 ms | 153.23 ms | 153.52 ms | 6.53 FPS | 100 ms 초과 |
| **`2` (운영 권장)** | **7.70 ms** | **87.12 ms** | **0.23 ms** | **0.10 ms** | **95.15 ms** | **95.44 ms** | **10.51 FPS** | **목표 10 FPS 달성 + 여유 코어 확보** |
| `4` (단독 최대) | 7.65 ms | 59.91 ms | 0.24 ms | 0.10 ms | 67.90 ms | 68.46 ms | 14.73 FPS | 백그라운드 부하 없는 단독 최대 |

* **후단 통합 오버헤드 단 `0.33 ms` (전체의 0.35%):** 디코딩·조건부 IoS NMS(`0.23 ms`) + 38D 피처·`LightweightSTGCN`·다중 트래커(`0.10 ms`)
* **단독 모델 스윕 (`threads=2, level=ALL`):** `yolo26n-pose_int8.onnx` **`85.33 ms` (`p95 85.47 ms`, `11.7 FPS`)** | `fall_stgcn_le.onnx` **`0.86 ms` (`p95 0.91 ms`, `1,162.8 seq/s`)**
* **`threads=2` 채택 근거:** 실제 운영 시 카메라 캡처·MQTT 발행·MJPEG 2포트 송출이 병행되므로 코어 경합과 `p95` 급등을 막고 100 ms 예산을 안정 통과하는 `threads=2` (`95.15 ms`, `10.51 FPS`) 고정

### 2) Stage 1 (`YOLO26n-pose INT8`) 정확도·양자화 무결성 핵심 요약 (`2026-12-03`)

| 평가 기준 | 측정 지표 | `YOLO26n-pose INT8` (3.44 MB) | 비고 |
| :--- | :--- | :---: | :--- |
| **COCO `val2017` (5,000장, 320)** | `Kpt_AP50` / `Kpt_AP75` / `Kpt_mAP50-95` | **64.49%** / **35.99%** / **36.33%** | 기존 v11 INT8 대비 `Kpt_AP75` **1.69배** 향상 |
| **Le2i 검출 (5,629 프레임, 320)** | `AP50` / `Precision@50` / `F1@50` | **65.75%** / **75.31%** / **70.13%** | 오검출 대폭 감소 (`Precision@50` +18.84%p) |
| **Le2i 190영상 FP32 vs INT8 정합성** | **5초 경보 일치율** / 관절 평균 오차 | **99.91%** / **2.04 px** | 190개 중 1개 외 전부 일치, 오차 26.9% 감소 |

---

## Slide 5. Pi C 연동 인터페이스 규격 (유선 LAN `eth0` 중심)

> 실제 하드웨어 통합에서는 **물리 점퍼선(`GPIO`)을 사용하지 않고**, **유선 LAN(`eth0`) 기반 MQTT JSON + HTTP Pull MJPEG 스트리밍**만으로 Pi C 중앙 관제와 연동합니다.

### 1) MQTT 통신 규격 (`deploy/mqtt_client.py`, `deploy/main.py`)

| 항목 | 메인 송신 (`Pi B → Pi C`, 유선 LAN `eth0`) | 보조 송신 (`Pi D → Pi B`, Wi-Fi `wlan0`) |
| :--- | :--- | :--- |
| **브로커 주소** | `MQTT_HOST=192.168.10.10` (유선 LAN, 기본값 `192.168.20.18`), 포트 `1883` | `--main-host <Pi_B_IP>` (Pi B 로컬 `127.0.0.1:1883` 구독) |
| **데이터 토픽** | `stillsafe/fall` (`QoS=0`, `retain=False`, ~10 FPS) | `stillsafe/fall_sub` (`QoS=0`, `retain=False`, 1.5초 stale 차단) |
| **상태(LWT) 토픽** | `stillsafe/status/fall` (`"online"` / `"offline"`, `QoS=1`, `retain=True`) | `stillsafe/status/fall_sub` (`"online"` / `"offline"`, `QoS=1`, `retain=True`) |
| **스키마 검증** | 발행 전 `common.messages.check(msg, SCHEMA[topic])` 자동 검증 | 동일 클라이언트(`FallMqttClient`) 사용 |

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
  "infer_ms": 95
}
```

* `people`(int): 구역 내 `hits ≥ 2` 활성 인원수 (`Pi B` 단독 기준 — 중복 카운트 방지)
* `lying`(bool) / `lying_sec`(float): `FALLEN` 상태 여부 및 누적 초(`lying=False` 시 `0.0`)
* `signal.fall`(bool): 5.0초 지속 확정 응급 신호 (`Pi B` / `Pi D` OR 종합 → Pi C 중앙 관제 경보·제어 트리거)
* `conf`(float): 최위험 작업자 포즈 신뢰도(`lying=False` 시 `0.0`) / `infer_ms`(int): 프레임 처리 소요 ms

### 3) HTTP Pull MJPEG 영상 스트리밍 규격 (유선 LAN `eth0`, `640×480`)

| 포트 / 엔드포인트 | 송출 방식 및 영상 내용 | 실측 대역폭 & FPS (`2026-12-02`) |
| :--- | :--- | :--- |
| `http://<Pi_B_IP>:8000/stream.mjpg` | HTTP Pull 방식 **원본 카메라 영상** (`self.latest_frame`, `640×480`) | 평균 `8.8 KB/frame` · `~0.70 Mbps` · **`9.97 FPS`** (`100.3 ms` 간격) |
| `http://<Pi_B_IP>:8001/stream.mjpg` | HTTP Pull 방식 **관제 HUD 영상** (`draw_control_hud`: 1줄 상태 배너 + ROI + 박스/스켈레톤) | 동일 `640×480` ~10 FPS 송출 (미생성 시 원본 폴백) |
