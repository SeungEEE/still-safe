# StillSafe-Fall — 온디바이스 실시간 낙상 감지 모듈 (Pi B)

Raspberry Pi 4 환경에서 2-Stage 경량 AI(`YOLOv11n-pose` INT8 + `ARFDNetLite`)를 이용해 **10 FPS**로 작업자 낙상을 감지하고, 중앙 관제(Pi C)로 MQTT 상태(`stillsafe/fall`) 및 실시간 영상(MJPEG)을 송신하는 엣지 AI 파이프라인입니다.

---

## 시스템 아키텍처 및 데이터 흐름

```text
[Pi B 카메라 (10 FPS / 100ms 예산)]
   │
   ▼
1. 전처리 (letterbox 320×320) ─────────────────────── ~7.55 ms
   │
   ▼
2. Stage 1: YOLOv11n-pose (INT8 ONNX) ─────────────── ~85.12 ms
   │  └─ 17개 관절 좌표 추출 및 다중 인원 트래킹 (MultiPersonFallManager)
   ▼
3. 디코딩 + 38D 기하·속도 피처 변환 ───────────────── ~0.43 ms
   │  └─ 20프레임 슬라이딩 윈도우 버퍼 구성 (1 × 38 × 20)
   ▼
4. Stage 2: ARFDNetLite (ONNX) ────────────────────── ~0.63 ms
   │  └─ 3-Class 시계열 분류 (Normal / Falling / Fallen)
   ▼
5. 상태 머신 (3-State Tracker) ────────────────────── ~0.10 ms
   │  └─ 누움 지속 시간(lying_sec ≥ 5.0s) 확정 시 응급 경보
   ├──▶ MQTT 발행 (`stillsafe/fall`, 10 FPS) & LWT (`stillsafe/status/fall`)
   ├──▶ 하드웨어 인터록 (`GPIO17`: 안전 HIGH / 5초 낙상 확정 LOW)
   └──▶ 실시간 관제 영상 스트리밍 (`http://<Pi_B_IP>:8000/stream.mjpg`)

```

---

## 폴더 구조

```text
fall/
├── configs/             # 학습과 실시간 추론이 공유하는 전역 설정 상수 (SSOT)
│   └── config.py
├── core/                # PC 학습과 Pi 추론이 100% 동일하게 사용하는 핵심 연산 모듈
│   ├── preprocess.py    # letterbox, 포즈 디코딩(NMS), 38차원 기하·속도 피처 추출
│   ├── state_tracker.py # 단일 인원 3-State 상태 머신 및 lying_sec 추적
│   └── multi_tracker.py # 다중 인원 ID 매칭 및 작업 구역(ROI) 필터링
├── train_pipeline/      # [PC 전용] 데이터 정제, 관절 추출, 모델 학습 및 ONNX 변환
│   ├── model.py         # ARFDNetLite (1D-CNN + GRU + Latent Feature Pooling)
│   ├── step1_clean_10fps.py
│   ├── step2_extract_pose.py
│   ├── step3_build_dataset.py
│   ├── train.py
│   ├── eval_events.py
│   └── export_onnx.py
├── deploy/              # [Raspberry Pi 4 전용] 실시간 추론, MQTT/GPIO 제어, 벤치마크
│   ├── models/          # 배포용 경량 ONNX 모델 (`yolo11n-pose_int8.onnx`, `fall_arfdnet.onnx`)
│   ├── main.py          # 4스레드(카메라·추론·MQTT·MJPEG) 실시간 메인 파이프라인
│   ├── camera.py        # Picamera2 / OpenCV 비디오 입력 캡처 모듈
│   ├── mqtt_client.py   # paho-mqtt 비동기 송신 및 LWT(Last Will) 관리
│   ├── quantize_yolo.py # YOLOv11n-pose INT8 정적 양자화(PTQ) 스크립트
│   ├── bench_pi.py      # 구간별 지연시간(mean, p95) 및 연산자 프로파일링
│   └── record_sample.py # 현장 테스트 영상 녹화 및 추론 결과 시각화(.mp4)
├── docs/                # 모듈별 설계 분석 및 벤치마크 정리 문서
└── run_bench.sh         # 원클릭 벤치마크 실행 셸 스크립트

```

---

## 실행 규칙 및 주요 명령어

모든 스크립트는 **루트(`fall/`) 디렉터리**에서 패키지 모듈 형태(`python -m`)로 실행합니다.

### 1. 실시간 추론 가동 (Raspberry Pi 4 & 로컬 테스트)

```bash
# 라즈베리파이 카메라 실시간 가동 (기본 브로커: 192.168.20.18 / 유선 허브: 192.168.10.10)
MQTT_HOST=192.168.10.10 python -m deploy.main

# 로컬 PC에서 테스트 영상으로 시뮬레이션 실행 (GPIO/MQTT 자동 폴백)
python -m deploy.main -v "1-1.mp4"

```

### 2. 테스트 영상 시각화 녹화 (`output/*_vis.mp4`)

```bash
python -m deploy.record_sample -v "1-1_two.mp4"

```

### 3. 추론 성능 벤치마크 및 프로파일링

```bash
# 전체 스윕 및 구간별 E2E 지연 측정
bash run_bench.sh

# Raspberry Pi 4 실측 E2E 지연 측정 (threads=2 권장)
python -m deploy.bench_pi --target e2e --threads 2 --level ALL --warmup 10 --runs 100

```

### 4. 데이터셋 구축 · 학습 · ONNX 변환 (PC 전용)

```bash
python -m train_pipeline.step1_clean_10fps
python -m train_pipeline.step2_extract_pose
python -m train_pipeline.step3_build_dataset
python -m train_pipeline.train
python -m train_pipeline.export_onnx

```

---

## 핵심 성능 지표 (Raspberry Pi 4 실측 기준)

| 평가 영역 | 지표 | 측정 결과 | 비고 |
| --- | --- | --- | --- |
| **임베디드 실시간성** | 전체 E2E 지연 (mean / p95) | **93.84 ms** / **94.52 ms** | `threads=2`, INT8 양자화 적용 |
| **실측 처리량** | 온디바이스 추론 속도 | **10.66 FPS** | 목표 실시간 예산(100 ms) 충족 |
| **양자화 무결성** | `YOLOv11n-pose` INT8 정합성 | **5초 경보 일치율 99.71%** | 모델 용량 3.37배 압축 (`11.11 MB → 3.30 MB`) |
| **낙상 감지 성능** | 이벤트 단위 평가 (`Test 30개`) | **Recall 100.0% (15/15)** | PR-AUC **0.9476**, F1-Score **81.08%** |

---

## 시스템 서비스 자동 실행 (`systemd`)

Raspberry Pi 4 부팅 시 백그라운드에서 자동 실행되도록 `stillsafe-fall.service`로 등록되어 있습니다.

```bash
# 서비스 상태 및 실시간 로그 확인
sudo systemctl status stillsafe-fall
journalctl -u stillsafe-fall -f

# 수동 테스트 시 카메라 점유 해제를 위해 서비스 일시 중지
sudo systemctl stop stillsafe-fall

```