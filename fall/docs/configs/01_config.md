 # config.config

PC와 라즈베리파이가 같은 규칙을 공유하도록 기준값들을 모아둔 설정 파일

## 1. 프로젝트 루트 경로 자동 계산 (fall/)

### BASE_DIR

- 실행 위치와 관계 없이 프로젝트 최상위 루트 폴더 경로

## 2. 데이터 경로 (PC 학습 파이프라인용)

### PROCESSED_DIR

- 전처리가 완료된 최종 학습용 데이터셋(stage3_dataset.npz)를 저장할 폴더 경로

### PROCESSED_PATH

- 전처리가 완료된 최종 학습용 데이터셋인 stage3_dataset.npz의 경로

## 3. 모델 경로 (PC 원본 가중치 vs Pi 4 배포용 ONNX 분리)

### TRAIN_MODEL_DIR

- 학습된 모델 가중치 폴더 경로

### POSE_PT_PATH

- YOLOv11n의 가중치 경로

### FALL_PTH_PATH

- ARFDNet의 가중치 경로

### DEPLOY_MODEL_DIR

- ONNX 파일 보관하는 폴더 경로

### POSE_ONNX_PATH 

- YOLOv11n의 ONNX 경로

### FALL_ONNX_PATH

- ARFDNet의 ONNX 경로

## 4. 전처리 & ARFDNet 시계열 하이퍼파라미터 (SSOT)

### IMG_SIZE = 320

- 전처리와 yolo가 추론에 사용할 이미지의 정사각형 기준 한변 길이

### TARGET_FPS = 10

- 목표 FPS

### FRAME_INTERVAL = 1.0 / TARGET_FPS

- 목표 FPS를 위한 프레임당 대기 기준 초

### WINDOW_SIZE = 20

- ARFDNetLite 시퀀스 길이

- 2.0초 (10 FPS * 2초) 

### STRIDE = 2

- 학습 시 시계열로 뽑아낼 슬라이딩 프레임 간격 (0.2초)

### NUM_FEATURES = 38 

- YOLO에서 뽑아낸 정규화 관절 34 + 관절에서 뽑아낸 수학 피처 4

### CONF_THRESH = 0.3

- 관절 유효 신뢰도 임계값 (학습·추론 공용 유지)

### PERSON_CONF_THRESH = 0.5

- 사람 박스 검출 최소 신뢰도 (유령 박스 방지용 신규 추가)

### IOU_THRESH = 0.7

- YOLO 포즈 NMS IoU 임계값

### NUM_CLASSES = 3

- ARFDNet의 추론 클래스 개수

### CLASS_NAMES = ["normal", "falling", "fallen"]

- ARFDNet의 추론 클래스 이름