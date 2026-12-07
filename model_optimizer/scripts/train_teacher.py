
import yaml

from pathlib import Path
from ultralytics import YOLO


# ==========================================
# 01. Path Configuration
# ==========================================

ROOT = Path(__file__).resolve().parents[1]

CONFIG = ROOT / "configs/hand/teacher.yaml"


# ==========================================
# 02. Teacher Model Training
# ==========================================

def train_teacher():

    with CONFIG.open("r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    model_path = ROOT / config.pop("model")

    config["data"] = str(ROOT / config["data"])
    config["project"] = str(ROOT / config["project"])

    if not model_path.is_file():
        raise FileNotFoundError(model_path)

    model = YOLO(str(model_path))

    results = model.train(**config)

    return results


# ==========================================
# 03. Entry Point
# ==========================================

if __name__ == "__main__":
    train_teacher()
