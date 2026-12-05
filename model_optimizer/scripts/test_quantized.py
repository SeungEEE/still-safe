from pathlib import Path
from ultralytics import YOLO
import json

# Project root
ROOT = Path(__file__).resolve().parents[1]

# Model directory (NOT the ONNX file)
MODEL_PATH = (
    ROOT / "models/hand/distillation/distillation_best_imx_model"
)

# Test dataset
DATA_PATH = (
    ROOT / "datasets/hand/processed/data.yaml"
)

# Output directory
OUTPUT_PATH = ROOT / "results/hand/evaluation"

# File validation
def main():
    assert MODEL_PATH.is_dir(), f"Missing: {MODEL_PATH}"
    assert DATA_PATH.is_file(), f"Missing: {DATA_PATH}"
    assert (MODEL_PATH / "model_imx.onnx").is_file()

    print("===== Quantized Model Test =====")
    print(f"Model: {MODEL_PATH}")
    print(f"Dataset: {DATA_PATH}")

    # Load IMX500 model
    model = YOLO(
        str(MODEL_PATH),
        task="segment",
    )

    # Evaluation
    metrics = model.val(
        data=str(DATA_PATH),
        split="test",
        imgsz=320,
        batch=1,
        device="cpu",
        conf=0.001,
        iou=0.7,
        max_det=10,
        plots=True,
        verbose=True,
        project=str(OUTPUT_PATH),
        name="quantized_imx",
    )

    # Metrics
    print("\n===== Box Metrics =====")
    print(f"Precision: {metrics.box.mp:.4f}")
    print(f"Recall:    {metrics.box.mr:.4f}")
    print(f"mAP50:     {metrics.box.map50:.4f}")
    print(f"mAP50-95:  {metrics.box.map:.4f}")

    print("\n===== Mask Metrics =====")
    print(f"Precision: {metrics.seg.mp:.4f}")
    print(f"Recall:    {metrics.seg.mr:.4f}")
    print(f"mAP50:     {metrics.seg.map50:.4f}")
    print(f"mAP50-95:  {metrics.seg.map:.4f}")

    # Inference speed
    print("\n===== Speed =====")
    for key, value in metrics.speed.items():
        print(f"{key}: {value:.3f} ms")

    # Save metrics
    save_dir = Path(metrics.save_dir)

    with open(save_dir / "metrics.json", "w") as f:
        json.dump(
            {
                "metrics": {
                    k: float(v)
                    for k, v in metrics.results_dict.items()
                },
                "speed": metrics.speed,
            },
            f,
            indent=4,
        )

    print(f"\nResults saved to: {save_dir}")
    

if __name__ == "__main__":
    main()