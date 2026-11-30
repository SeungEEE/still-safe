# train_pipeline/

개발 PC(또는 Colab)에서 데이터를 전처리하고, 시계열 낙상 분류 모델을 학습·평가한 뒤 라즈베리파이 배포용 `.onnx` 파일로 내보내는 오프라인 파이프라인입니다. (라즈베리파이 배포 시 이 폴더는 제외합니다.)

## 파일 설명
* `model.py` — `ARFDNetLite` (1D-CNN + GRU + Latent Feature Pooling) 시계열 분류 모델 정의
* `step1_clean_10fps.py` — 원본 데이터셋 오디오 제거 및 `10 FPS` `.mp4` 정제, 프레임별 라벨 매칭
* `step2_extract_pose.py` — `YOLOv11n-pose` 기반 17개 관절 좌표 추출 및 스켈레톤 시각화 영상 생성
* `step3_build_dataset.py` — 38차원 피처 변환 및 슬라이딩 윈도우(`T=20`) 적용 후 학습용 `.npz` 데이터셋 구축
* `train.py` — 영상/피험자 단위 분할 학습 및 Recall·F1 중심 성능 평가
* `eval_events.py` — 오프라인 영상 전체를 대상으로 `FallStateTracker` 이벤트 단위 최종 성능 검증
* `export_onnx.py` — 학습된 PyTorch 모델을 배치 1 고정 `.onnx`로 변환, `onnxslim` 단순화 및 `np.allclose` 일치 검증