# core/

PC 오프라인 학습과 Raspberry Pi 실시간 추론이 **동일한 수학적 연산과 상태 전이 규칙**을 공유하도록 분리한 공용 핵심 모듈입니다.

## 파일 설명
* `preprocess.py` — `letterbox` 리사이즈, `YOLOv11n-pose` 출력 디코딩(NMS), 17개 관절 정규화 및 38차원 기하·속도 피처(`extract_math_features`) 추출
* `state_tracker.py` — 모델 추론 결과와 기하 조건을 결합해 `NORMAL` / `FALLING` / `LYING` 상태를 추적하고 `lying_sec` 및 Debounce를 처리하는 상태 머신