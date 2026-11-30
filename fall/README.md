# StillSafe-Fall — 온디바이스 실시간 낙상 감지 모듈 (Pi B)

Raspberry Pi 4 환경에서 2-Stage 경량 AI(`YOLOv11n-pose` + `ARFDNetLite`)를 이용해 10 FPS로 작업자 낙상을 감지하고, 중앙 관제(Pi C)로 MQTT 상태를 송신하는 파이프라인입니다

## 폴더 구조
* `configs/` — 학습과 실시간 추론이 공유하는 전역 설정 상수
* `core/` — PC 학습과 Pi 추론이 100% 동일하게 사용하는 전처리·상태 판별 핵심 모듈
* `train_pipeline/` — [PC 전용] 데이터 정제, 관절 추출, 모델 학습 및 ONNX 변환 스크립트
* `deploy/` — [Raspberry Pi 4 전용] 실시간 카메라 추론, MQTT 전송, 벤치마크 스크립트

## 실행 규칙
모든 스크립트는 루트(`fall/`) 디렉터리에서 모듈 형태(`python -m`)로 실행합니다.

``` python
python -m 
```