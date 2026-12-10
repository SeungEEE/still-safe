# deploy/

Raspberry Pi 4(`Pi B` 메인 카메라 / `Pi D` 보조 카메라) 보드에서 실시간으로 동작하는 2-Stage 온디바이스 낙상 감지·통신·스트리밍 런타임과, PC/보드 겸용 INT8 양자화·지연시간 벤치마크·정량 평가 스크립트를 모아둔 폴더입니다.

> **배포 구성 안내**
> Raspberry Pi 4 배포 시 이 폴더는 `fall/configs/`, `fall/core/` 및 상위 레포지토리 공용 모듈 `common/`(`mjpeg.py`, `messages.py`)과 함께 동작하며, 모든 명령어는 **`fall/` 루트 디렉터리**에서 `python -m deploy.<모듈>` 형태로 실행합니다.

---

## 런타임 스레드 및 연동 구조 (`main.py`)

* **`_camera_worker`:** `Picamera2` (`OV5647` `640×480` / `IMX708` `640×360` 광각) 또는 `-v` 테스트 영상에서 최신 프레임을 지속 캡처 (`frame_lock` 보호)
* **`_inference_worker` (`10 FPS`):** `intra_op_num_threads=2`, `ORT_ENABLE_ALL` 세션으로 Stage 1(`YOLO26n-pose INT8`) → Stage 2(`LightweightSTGCN`) → `MultiPersonFallManager` 추론 후 듀얼 카메라 OR-융합, `GPIO17` 제어, MQTT 발행, 관제 HUD 렌더링 수행
* **`SubCameraReceiver` (`Pi B` `--role main` 전용):** 로컬 Mosquitto(`127.0.0.1:1883`)에서 보조 카메라 `Pi D`(`stillsafe/fall_sub`) 상태를 비동기 수신 (`SUB_STALE_SEC=1.5s` 초과 시 자동 무효화로 오경보 고착 방지)
* **`FallMqttClient`:** `Pi B`는 유선 LAN(`eth0`) 중앙 관제(`stillsafe/fall`)로, `Pi D`는 `Pi B` 로컬 브로커(`stillsafe/fall_sub`)로 `v=1` JSON 발행 및 LWT(`online`/`offline`) 유지
* **HTTP Pull MJPEG 서버 2종 (`common.mjpeg`):** 포트 `:8000`(원본 카메라 영상), 포트 `:8001`(관제용 슬림 HUD 오버레이 영상) 송출

---

## 폴더 및 파일 설명

### 1. 배포용 ONNX 모델 (`models/`)
* **실배포 기본 모델 (`configs/config.py` 참조):** `yolo26n-pose_field_ft_int8.onnx` (또는 `yolo26n-pose_int8.onnx`, Stage 1), `fall_stgcn_le.onnx` (Stage 2 `LightweightSTGCN`, `82.9 KB`)
* **비교 · 평가 · 백업용 모델:** Stage 2 대안 모델(`fall_mstcn_se.onnx`, `fall_arfdnet.onnx`) 및 Stage 1 버전별 FP32/INT8 ONNX(`yolo26n-pose*.onnx`, `yolo11n-pose*.onnx`)

### 2. 실시간 추론 · 카메라 · 통신 · HUD · 스트리밍
* `main.py` — `Pi B`(`--role main`) / `Pi D`(`--role sub`) 공용 멀티스레드 실시간 엔트리포인트 (`FallDetectionSystem`, `SubCameraReceiver`, `FallGpioOutput`). `main` 모드에서는 `Pi B`·`Pi D` 결과를 OR-융합(`lying`/`fall_confirmed`=OR, `lying_sec`/`conf`=max, `people`=`Pi B`)하고 5초 확정 시 `GPIO17`을 `HIGH → LOW`로 전환합니다.
* `camera.py` — `Picamera2` 센서 자동 판별 초기화(`init_camera`, `read_frame`). `IMX708`(Camera Module 3, `Pi D`)은 `2304×1296` 전체 센서 → `640×360`으로 광각 크롭을 방지하고, `OV5647`(`Pi B`)은 `640×480` 4:3으로 구성하며, 공통 `Transform(vflip=1, hflip=1)`을 적용합니다.
* `mqtt_client.py` — `FallMqttClient`. `paho-mqtt` v2 백그라운드 루프로 매 프레임 JSON(`QoS=0`)을 발행하고, `common.messages.check()` 스키마 검증, LWT(`"offline"` / 연결·재연결 시 `"online"`, `QoS=1`, `retain=True`), 초기 연결 실패 시 `connect_async()` 재연결 폴백을 처리합니다.
* `record_sample.py` — 중앙 관제 송출용 슬림 HUD(`draw_control_hud`, `:8001`), 디버그·검증용 상세 다중 인원 HUD(`draw_multi_hud`) 렌더링 모듈 및 로컬 테스트 영상 H.264 `.mp4` 시뮬레이션 녹화 CLI
* `stream.py` — 단독 디버그·브라우저 모니터링용 경량 HTTP MJPEG 서버(`LiveStreamServer`, `/` HTML 뷰어, `/stream` 멀티파트 스트림; 실운영 `main.py`는 상위 `common.mjpeg.start_mjpeg_server` 사용)

### 3. INT8 양자화 · CPU 벤치마크 · 정량 평가 도구
* `quantize_yolo26.py` — 최종 채택 Stage 1 `YOLO26n-pose` FP32 ONNX를 QDQ Static INT8(`QUInt8` 활성화, `QInt8` 가중치, `per_channel=True`)로 양자화. One2One 출력 헤드 말단 18노드(`--exclude-tail 18`)를 FP32로 보호합니다.
* `quantize_yolo.py` — `YOLO11n-pose` QDQ Static INT8 양자화 스크립트 및 Le2i 10 FPS 균등 샘플링 캘리브레이션 리더(`Le2iPoseCalibReader`, `quantize_yolo26.py` 공용) 제공
* `bench_pi.py` — Raspberry Pi 4 및 PC CPU에서 ONNX Runtime 단독 지연(`yolo`, `fall`), E2E 구간별 병목(`e2e`), 스레드×최적화 스윕(`sweep`), 배치 처리량(`batch`), 연산자 Top-K 커널 프로파일링(`profile`)을 측정하고 CSV(`bench_pi_results.csv`, `bench_pi_yolo26.csv`) 및 요약 그래프(`bench_summary.png`)로 저장
* `eval_coco_pose.py` — COCO `val2017`(5,000장 자동 다운로드) 기준 `.pt`/`.onnx` 포즈 모델의 Keypoint OKS `AP` / `AP50` / `AP75` 및 추론 지연 측정
* `eval_le2i.py` — Le2i 전 씬 영상에서 FP32 vs INT8 Stage 1 파이프라인의 인원·쓰러짐·5초 경보 일치율, 박스 평균 IoU, 관절 오차(px) 및 GT 정확도 비교
* `eval_metrics.py` — `eval_le2i.py` 출력 CSV와 Le2i GT 라벨을 집계해 씬별 정합성 요약, Precision/Recall/F1/PR-AUC 및 바운딩 박스 `AP50`/`mAP50-95` 산출
* `eval_yolo_single.py` — 단일 Stage 1 모델(`.pt`/`.onnx`, `320`/`640`)의 Le2i GT 박스 기준 `AP50`/`AP75`/`mAP50-95`, Precision/Recall/F1, 지연시간(ms)·FPS 단독 평가
* `eval_stage2_single.py` — 단일 Stage 2 모델(`.pth`/`.onnx`)의 `stage3_dataset.npz` 윈도우 단위 및 `stage2_keypoints.npz` Le2i Test 영상(이벤트) 단위 독립 정량 평가

---

## 주요 실행 예시 (`fall/` 루트 기준)

```bash
# 1. 실시간 추론 가동 (Pi B 메인 / Pi D 보조 / 로컬 테스트 영상)
MQTT_HOST=192.168.10.10 python -m deploy.main --role main
python -m deploy.main --role sub --main-host <Pi_B_IP>
python -m deploy.main -v "1-1_two.mp4" --save-vis AUTO --save-raw AUTO

# 2. 오프라인 테스트 영상 디버그 HUD(.mp4) 생성
python -m deploy.record_sample -v 1-1_two.mp4

# 3. YOLO26n-pose QDQ Static INT8 양자화 (말단 18노드 FP32 보호)
python -m deploy.quantize_yolo26 \
  --fp32-yolo deploy/models/yolo26n-pose.onnx \
  --out-int8 deploy/models/yolo26n-pose_int8.onnx

# 4. Raspberry Pi 4 E2E 지연 측정 및 스레드×최적화 스윕(+차트 저장)
python -m deploy.bench_pi --target e2e --threads 2 --level ALL --warmup 10 --runs 100
python -m deploy.bench_pi --target sweep --threads-list 1 2 4 --levels DISABLE ALL --plot

# 5. 모델 정량 평가 (COCO Keypoints / Le2i FP32 vs INT8 / Stage 1·2 단독)
python -m deploy.eval_coco_pose --model deploy/models/yolo26n-pose_int8.onnx --tag YOLO26_INT8
python -m deploy.eval_le2i --fp32-yolo deploy/models/yolo26n-pose.onnx --int8-yolo deploy/models/yolo26n-pose_int8.onnx
python -m deploy.eval_stage2_single --model deploy/models/fall_stgcn_le.onnx --tag STGCN_LE
```
