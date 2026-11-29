from ultralytics import YOLO
import yaml

# 1. 학습 설정 파일 불러오기
with open("configs/hand/teacher.yaml", "r") as f:
    config = yaml.safe_load(f)

# 2. Teacher 모델 불러오기
model = YOLO(config.pop("model"))

# 3. 모델 학습
model.train(**config)