
"""
Still-Safe Model Optimizer

Unified Model Evaluation
- Teacher Model
- Original Student Model
- Distilled Student Model
- Optimized Student Model (.pt)
"""

from pathlib import Path
from datetime import datetime

import argparse
import json
import torch
import ultralytics

from ultralytics import YOLO


# ==================================================
# 1. Default Paths
# ==================================================

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_DATA = ROOT / "datasets/hand/processed/data.yaml"
OUTPUT_DIR = ROOT / "results/hand/evaluation"


# ==================================================
# 2. Evaluation Metrics
# ==================================================

def collect_metrics(metric):

    return {
        "precision": float(metric.mp),
        "recall": float(metric.mr),
        "map50": float(metric.map50),
        "map50_95": float(metric.map)
    }


# ==================================================
# 3. Main
# ==================================================

def main():

    # Argument Parser
    parser = argparse.ArgumentParser(
        description="Evaluate YOLO segmentation models."
    )

    parser.add_argument(
        "--model",
        type=str,
        required=True,
        help="Path to model weights."
    )

    parser.add_argument(
        "--data",
        type=str,
        default=str(DEFAULT_DATA),
        help="Path to dataset YAML."
    )

    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Evaluation experiment name."
    )

    parser.add_argument(
        "--split",
        choices=["train", "val", "test"],
        default="test"
    )

    parser.add_argument(
        "--imgsz",
        type=int,
        default=320
    )

    parser.add_argument(
        "--batch",
        type=int,
        default=1
    )

    parser.add_argument(
        "--device",
        type=str,
        default="0"
    )

    args = parser.parse_args()


    # ==================================================
    # 4. Resolve Paths
    # ==================================================

    model_path = (ROOT / args.model).resolve()
    data_path = (ROOT / args.data).resolve()

    if not model_path.is_file():
        raise FileNotFoundError(
            f"Model not found: {model_path}"
        )

    if model_path.suffix.lower() != ".pt":
        raise ValueError(
            "This evaluator currently supports .pt models."
        )

    if not data_path.is_file():
        raise FileNotFoundError(
            f"Dataset not found: {data_path}"
        )

    model_name = args.name or model_path.stem

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    run_name = f"{model_name}_{args.split}_{timestamp}"

    save_dir = OUTPUT_DIR / run_name

    save_dir.mkdir(parents=True, exist_ok=False)


    # ==================================================
    # 5. Load Model
    # ==================================================

    model = YOLO(str(model_path))

    if model.task != "segment":
        raise ValueError(
            "Model must be an instance segmentation model."
        )

    params = sum(
        p.numel() for p in model.model.parameters()
    )

    model_size = model_path.stat().st_size / 1024**2


    # ==================================================
    # 6. Print Model Information
    # ==================================================

    print("\n========== Model Information ==========")

    print("Model:", model_path)
    print("Task:", model.task)
    print("Classes:", model.names)
    print("Parameters:", f"{params:,}")
    print("Model Size:", f"{model_size:.3f} MiB")

    print("\n========== Evaluation Settings ==========")

    print("Dataset:", data_path)
    print("Split:", args.split)
    print("Image Size:", args.imgsz)
    print("Batch Size:", args.batch)
    print("Device:", args.device)


    # ==================================================
    # 7. Model Evaluation
    # ==================================================

    metrics = model.val(
        data=str(data_path),
        split=args.split,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        rect=True,
        plots=True,
        project=str(OUTPUT_DIR),
        name=run_name,
        exist_ok=True,
        workers=2,
        verbose=True
    )


    # ==================================================
    # 8. Accuracy Metrics
    # ==================================================

    box_metrics = collect_metrics(metrics.box)
    mask_metrics = collect_metrics(metrics.seg)

    print("\n========== Box Metrics ==========")

    for key, value in box_metrics.items():
        print(f"{key:15}: {value:.4f}")

    print("\n========== Mask Metrics ==========")

    for key, value in mask_metrics.items():
        print(f"{key:15}: {value:.4f}")


    # ==================================================
    # 9. Inference Speed
    # ==================================================

    speed = {
        key: float(value)
        for key, value in metrics.speed.items()
    }

    # Exclude validation loss from inference latency
    total_ms = sum(
        speed.get(key, 0.0)
        for key in [
            "preprocess",
            "inference",
            "postprocess"
        ]
    )

    validation_total_ms = sum(speed.values())

    fps = 1000 / total_ms if total_ms > 0 else 0.0

    print("\n========== Inference Speed ==========")

    for key, value in speed.items():
        print(f"{key:15}: {value:.3f} ms")

    print(f"Total Latency  : {total_ms:.3f} ms")
    print(f"Theoretical FPS: {fps:.2f}")


    # ==================================================
    # 10. Environment Information
    # ==================================================

    environment = {
        "ultralytics": ultralytics.__version__,
        "pytorch": str(torch.__version__),
        "cuda_version": torch.version.cuda,
        "device": args.device
    }

    if args.device == "cpu":
        environment["hardware"] = "CPU"

    elif torch.cuda.is_available():
        environment["hardware"] = [
            torch.cuda.get_device_name(i)
            for i in range(torch.cuda.device_count())
        ]


    # ==================================================
    # 11. Evaluation Report
    # ==================================================

    report = {
        "model": {
            "name": model_name,
            "path": str(model_path),
            "task": model.task,
            "classes": model.names,
            "parameters": params,
            "size_mib": model_size
        },

        "evaluation": {
            "dataset": str(data_path),
            "split": args.split,
            "imgsz": args.imgsz,
            "batch": args.batch,
            "rect": True,
            "timestamp": timestamp
        },

        "box": box_metrics,

        "mask": mask_metrics,

        "speed": {
            **speed,
            "total_latency_ms": total_ms,
            "validation_total_ms": validation_total_ms,
            "theoretical_fps": fps
        },

        "environment": environment
    }


    # ==================================================
    # 12. Save JSON
    # ==================================================

    report_path = save_dir / "metrics.json"

    with open(report_path, "w", encoding="utf-8") as f:

        json.dump(
            report,
            f,
            indent=4,
            ensure_ascii=False
        )


    print("\n========== Evaluation Completed ==========")

    print("Report:", report_path)
    print("Results:", save_dir)


if __name__ == "__main__":
    main()
