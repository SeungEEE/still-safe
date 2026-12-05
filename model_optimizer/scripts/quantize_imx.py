"""
Still-Safe | IMX500 Model Quantization

Target: YOLO11n-seg
Method: Post-Training Quantization
Hardware: Sony IMX500
"""

import os

# Prevent GPU resource conflicts with KD training.
os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["OMP_NUM_THREADS"] = "4"
os.environ["MKL_NUM_THREADS"] = "4"

from pathlib import Path

import torch
import yaml
from ultralytics import YOLO

if __package__:
    from .imx_calibration import disk_backed_calibration
else:
    from imx_calibration import disk_backed_calibration


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/hand/quantization.yaml"


def main():
    torch.set_num_threads(4)

    with CONFIG.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    model_path = ROOT / cfg.pop("model")
    data_path = ROOT / cfg.pop("data")
    cfg["device"] = "cpu"  # This entry point hides CUDA before importing torch.
   
    if not model_path.is_file():
        raise FileNotFoundError(model_path)

    if not data_path.is_file():
        raise FileNotFoundError(data_path)

    print("=" * 50)
    print("Still-Safe | IMX500 Quantization")
    print("=" * 50)

    print(f"Model: {model_path}")
    print(f"Dataset: {data_path}")
    print(f"Configuration: {cfg}")

    model = YOLO(str(model_path))

    if model.task != "segment":
        raise ValueError("Expected a segmentation model.")

    with disk_backed_calibration(ROOT):
        export_path = model.export(data=str(data_path), **cfg)

    print("=" * 50)
    print("Export completed.")
    print(f"Output: {export_path}")
    print("=" * 50)


if __name__ == "__main__":
    main()
