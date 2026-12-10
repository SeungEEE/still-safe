# StillSafe-Fall — 온디바이스 실시간 다중 인원 낙상 감지 모듈 (`Pi B` / `Pi D`)

Raspberry Pi 4 (ARM Cortex-A72) CPU 환경에서 2-Stage 경량 AI(**`YOLO26n-pose` Static INT8 + `LightweightSTGCN`**)를 이용해 **10 FPS**로 다중 작업자 낙상을 감지하고, **유선 LAN(`eth0`)** 및 **물리적 GPIO17 Fail-Safe 직통선**을 통해 중앙 관제(`Pi C`)로 MQTT 상태(`stillsafe/fall`)와 HTTP Pull MJPEG 영상(`:8000` / `:8001`)을 송신하는 엣지 AI 파이프라인입니다.

- **듀얼 카메라 OR-융합:** 메인 카메라(`Pi B`, `--role main`)와 보조 카메라(`Pi D`, `--role sub`)를 직교 배치해 정면 쓰러짐 원근 소실 및 사각지대를 보완합니다.
- **이중 안전 인터록 (MQTT + GPIO17):** `Pi B`는 매 프레임 객관적 상태(`people`, `lying`, `lying_sec`, `signal.fall`)를 발행함과 동시에, 5초 낙상 확정 시 물리적 **`GPIO17` 핀을 `HIGH(3.3V) → LOW(0V)`**로 전환해 네트워크 단절 시에도 즉시 설비 비상 정지를 트리거합니다.
- **역할 분리:** 설비 가동 제어 및 2인→1인 대기(10초) 판단은 중앙 관제(`Pi C`)가 전담합니다.

---

## 시스템 아키텍처 및 데이터 흐름

```text
[Pi B 메인 카메라 (Picamera2 640x480, 10 FPS / 100ms 예산)]
   │
   ▼
1. 전처리 (letterbox 320x320) ─────────────────────────── ~7.70 ms
   │
   ▼
2. Stage 1: YOLO26n-pose (Static INT8 ONNX, 3.44 MB) ──── ~87.12 ms
   │  └─ 출력 헤드 말단 18노드 FP32 보호, 17관절 추출
   ▼
3. 디코딩 + 자세별 조건부 2단계 IoU/IoS NMS ───────────── ~0.23 ms
   │
   ▼
4. 38D/42D 기하·원근 피처 + Stage 2: LightweightSTGCN (82.9 KB) +
   다중 인원 트래커 & 3-State 상태 머신 ───────────────── ~0.10 ms
   │  └─ 시계열 그래프 분류 + 의자 착석/가림 방어 + 5.0초 확정
   │
   ├──◀ [Pi D 보조 카메라 (--role sub)] Wi-Fi MQTT (stillsafe/fall_sub, 1.5s stale 보호)
   │    └─ 듀얼 시점 OR 종합 (lying / signal.fall = OR, lying_sec = max, people = Pi B)
   │
   ├──▶ 유선 LAN(eth0) MQTT 발행 (`stillsafe/fall` 10 FPS / LWT `stillsafe/status/fall`)
   ├──▶ 물리적 안전 인터록 (`GPIO17`: 정상 HIGH 3.3V / 5초 낙상 확정 LOW 0V)
   ├──▶ HTTP Pull MJPEG 원본 (`http://<Pi_B_IP>:8000/stream.mjpg`, 640x480)
   └──▶ HTTP Pull MJPEG 관제 HUD (`http://<Pi_B_IP>:8001/stream.mjpg`, 640x480)

```

---

## 폴더 구조

```text
fall/
├── configs/                # 학습·추론 공용 전역 설정 상수 (SSOT)
│   └── config.py
├── core/                   # PC 학습과 Pi 4 추론이 동일하게 공유하는 핵심 모듈
│   ├── preprocess.py       # letterbox, YOLO 디코딩, 조건부 IoU/IoS NMS, 기하·원근 피처 & motion_xy
│   ├── state_tracker.py    # 3-State 상태 머신(NORMAL/FALLING/FALLEN), 착석 필터, 가림 브리지
│   └── multi_tracker.py    # 다중 인원 Greedy 추적, ROI(fell_in_zone), EMA 확률 스무딩
├── train_pipeline/         # [PC 전용] 4대 데이터셋(Le2i·UR Fall·MCFD·Custom) 구축·학습·평가
│   ├── model.py            # LightweightSTGCN(최종 채택), MSTCNSE, ARFDNetLite
│   ├── step1_clean_10fps.py
│   ├── step2_extract_pose.py
│   ├── step3_build_dataset.py
│   ├── train.py            # 아키텍처별 학습 및 ONNX(opset=17) 자동 변환·검증
│   └── eval_events.py      # 미지 피험자(p4) 윈도우 및 30개 영상 이벤트 정량 평가
├── deploy/                 # [Raspberry Pi 4 전용] 실시간 추론·통신·양자화·벤치마크
│   ├── models/             # 배포용 ONNX (`yolo26n-pose_int8.onnx`, `fall_stgcn_le.onnx`)
│   ├── main.py             # Pi B(main) / Pi D(sub) 공용 멀티스레드(4스레드) 실시간 파이프라인
│   ├── camera.py           # Picamera2 640x480 캡처 모듈
│   ├── mqtt_client.py      # paho-mqtt 비동기 발행, 스키마 검증 및 LWT 관리
│   ├── quantize_yolo26.py  # YOLO26n-pose QDQ Static INT8 양자화 (말단 18노드 FP32 보호)
│   ├── bench_pi.py         # 스레드×최적화 스윕, E2E 구간별 지연, 연산자 프로파일링
│   └── record_sample.py    # 관제용/디버그용 HUD 렌더링 및 테스트 영상 MP4 녹화
├── docs/                   # 발표 요약·상세 코드 분석·전체 개발 마스터 아카이브
│   ├── summary_A.md        # 팀 발표용 핵심 요약본
│   ├── detail_B.md         # 코드 분석 및 정량 벤치마크 상세서
│   └── master_C.md         # 노션 개발 기록 통합 마스터 아카이브
└── run_bench.sh            # 원클릭 벤치마크 실행 스크립트

```

---

## 핵심 성능 요약 (최신 배포 모델 기준)

| 평가 영역 | 지표 | 실측 결과 | 비고 |
| --- | --- | --- | --- |
| **RPi 4 실시간 E2E (`th=2`)** | 평균 / 꼬리 지연 (`p95`) · 처리량 | **95.15 ms / 95.44 ms · 10.51 FPS** | 운영 권장 (`100 ms` 예산 충족, 단독 `th=4` 최대 `67.90 ms / 14.73 FPS`) |
| **Stage 1 (`YOLO26n-pose INT8`)** | 모델 용량 · Le2i 190영상 정합성 | **3.44 MB · 5초 경보 일치율 99.91%** | 관절 오차 **`2.04 px`**, COCO `Kpt_AP50 64.49%` / `AP75 35.99%` |
| **Stage 2 (`LightweightSTGCN`)** | 모델 용량 · 파라미터 · RPi 4 지연 | **82.9 KB · 20,006개 · 0.85 ms** | 후단 통합 오버헤드(디코딩+NMS+피처+ST-GCN+트래커) **`0.33 ms`** |
| **낙상 분류 정확도** | 미지 피험자(`p4`) · Le2i 이벤트 | **이진 F1 77.38% · Recall 100.0% (15/15)** | 4대 정제 데이터셋(`stage3_dataset.npz`, Train 60,096) 학습, `FN=0` |
| **MJPEG 스트리밍 (`640×480`)** | 평균 프레임 크기 · 대역폭 · FPS | **8.8 KB · ~0.70 Mbps · 9.97 FPS** | HTTP Pull 방식 (`:8000` 원본 / `:8001` 관제 HUD) |

---

## 실행 및 운용 명령어

모든 스크립트는 **`fall/` 루트 디렉터리**에서 패키지 모듈 형태(`python -m`)로 실행합니다.

### 1. 실시간 추론 가동 (`Pi B` / `Pi D` / 로컬 PC)

```bash
# Pi B (메인): 유선 LAN(eth0) 중앙 관제 브로커(192.168.10.10) 연동
MQTT_HOST=192.168.10.10 python -m deploy.main --role main

# Pi D (보조): 무선 절전 해제 후 Pi B 로컬 Mosquitto로 송신
sudo iw dev wlan0 set power_save off
python -m deploy.main --role sub --main-host <Pi_B_IP>

# 로컬 PC 테스트 영상 시뮬레이션 (선택적 디버그 HUD 녹화: --save-vis AUTO)
python -m deploy.main -v "1-1_two.mp4" --save-vis AUTO

```

### 2. `systemd` 자동 실행 서비스 관리 (`Pi B` / `Pi D`)

```bash
sudo systemctl restart stillsafe-fall       # Pi B 메인 서비스 재시작
sudo systemctl restart stillsafe-fall-sub   # Pi D 보조 서비스 재시작
journalctl -u stillsafe-fall -f             # 실시간 로그 확인
sudo systemctl stop stillsafe-fall          # 수동 테스트 시 카메라 점유 해제
systemctl is-active stillsafe-fall          # 가동 상태 확인

```

### 3. 벤치마크 · 학습 · 평가

```bash
# Raspberry Pi 4 E2E 지연 및 스레드×최적화 스윕 측정
python -m deploy.bench_pi --target e2e --threads 2 --level ALL --warmup 10 --runs 100
python -m deploy.bench_pi --target sweep --threads-list 1 2 4 --levels DISABLE ALL --warmup 10 --runs 100

# PC 정제 데이터셋 구축 · LightweightSTGCN 학습/ONNX 변환 · 정량 평가
python -m train_pipeline.step3_build_dataset
python -m train_pipeline.train --arch stgcn_le --epochs 40
python -m train_pipeline.eval_events --onnx deploy/models/fall_stgcn_le.onnx --streak 2

```

---

## Pi C 연동 인터페이스 (유선 LAN `eth0` & GPIO)

* **MQTT 브로커:** `MQTT_HOST=192.168.10.10` (유선 LAN, 기본값 `192.168.20.18`), 포트 `1883`
* **토픽:** 데이터 `stillsafe/fall` (`QoS=0`, `retain=False`, ~10 FPS) / 생존 상태 LWT `stillsafe/status/fall` (`"online"` / `"offline"`, `QoS=1`, `retain=True`)
* **GPIO 안전 인터록 (`Pi B` 전용):** `GPIO17` 직통 출력 — 정상 대기/주의 상태 `HIGH (3.3V)`, 5.0초 낙상 확정(`signal.fall == true`) 시 `LOW (0V)` (단선·전원 차단 시 자동 안전 정지 Fail-Safe)


* **MJPEG 스트림 (HTTP Pull):** 원본 `http://<Pi_B_IP>:8000/stream.mjpg` · 관제 HUD `http://<Pi_B_IP>:8001/stream.mjpg`

```json
{
  "v": 1,
  "seq": 142,
  "ts": 1733371200.415,
  "people": 2,
  "lying": true,
  "lying_sec": 5.21,
  "signal": { "fall": true },
  "conf": 0.874,
  "infer_ms": 95
}

```

---

## 상세 문서 및 데이터셋 출처

- 발표 요약: [docs/summary_A.md](docs/summary_A.md) | 코드·벤치마크 상세: [docs/detail_B.md](docs/detail_B.md) | 전체 개발 아카이브: [docs/master_C.md](docs/master_C.md)

### Stage 1: 포즈 추정 (`YOLO26n-pose`) 파인튜닝 및 평가 데이터셋
- **COCO Keypoints (`val2017`):** T.-Y. Lin et al., *"Microsoft COCO: Common Objects in Context"*, *ECCV*, pp. 740–755, 2014. (표준 17관절 정밀도 벤치마크 및 파인튜닝 일상 자세 보존용)
- **Simuletic Elevated CCTV Pose Dataset:** Simuletic, *"CCTV Aggressive Poses and Fight Detection Dataset"* (Free sample, CC BY-NC-SA 4.0) — 상단 부각(Elevated Angle) CCTV 시점 및 다인원 관절 보강용

### Stage 2: 시계열 낙상 분류 (`LightweightSTGCN`) 학습 및 평가 데이터셋
- **Le2i Fall Detection Dataset:** I. Charfi, J. Miteran, J. Dubois, M. Atri, R. Tourki, *"Optimised spatio-temporal descriptors for real-time fall detection: comparison of SVM and Adaboost based classification"*, *Journal of Electronic Imaging (JEI)*, vol. 22, no. 4, pp. 043007, 2013.
- **UR Fall Detection Dataset:** B. Kwolek, M. Kępski, *"Human fall detection on embedded platform using depth maps and wireless accelerometer"*, *Computer Methods and Programs in Biomedicine*, vol. 117, no. 3, pp. 489–501, 2014.
- **Multiple Cameras Fall Dataset (MCFD):** E. Auvinet, C. Rougier, J. Meunier, A. St-Arnaud, J. Rousseau, *"Multiple cameras fall dataset"*, Technical report 1350, DIRO - Université de Montréal, July 2010.