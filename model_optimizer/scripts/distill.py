from ultralytics import YOLO
import yaml

# 1. 지식 증류 설정 불러오기
with open("configs/hand/distillation.yaml", "r") as f:
    config = yaml.safe_load(f)

# 2. Student 모델 불러오기
model = YOLO(config.pop("model"))

# 3. 지식 증류 학습
model.train(**config)