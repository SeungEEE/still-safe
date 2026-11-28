# deploy/

Raspberry Pi 4 (Pi B) 보드 위에서 단독으로 동작하는 실시간 추론 및 관제 연동 런타임 폴더입니다. 보드 배포 시 루트의 `configs/`, `core/`와 함께 복사하여 사용합니다.

## 폴더 및 파일 설명
* `models/` — 배포용 ONNX 엔진 보관 (`yolo11n-pose.onnx`, `fall_arfdnet.onnx`)
* `camera.py` — 보드 카메라 모듈에서 `10 FPS` 주기로 프레임을 수신하는 캡처 모듈
* `main.py` — 실시간 추론 메인 루프 (전처리 → Stage 1 포즈 추출 → 20프레임 버퍼 → Stage 2 낙상 추론 → 상태 판정 → MQTT 송신)
* `mqtt_client.py` — 중앙 관제(`ss-central.local:1883`)의 `stillsafe/fall` 토픽으로 JSON 페이로드를 발행하는 클라이언트
* `bench.py` — 전처리·Stage 1·후처리·Stage 2 구간별 지연시간(`mean_ms`, `p95_ms`) 및 실시간 예산(100ms) 측정 스크립트
* `record_sample.py` — 현장 카메라 구도 확인 및 재학습용 테스트 영상(`.mp4`) 녹화 스크립트