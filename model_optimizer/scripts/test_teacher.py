
from ultralytics import YOLO


def main():
    # ==========================================
    # Model Loading
    # ==========================================
    model = YOLO("models/hand/teacher/teacher_best.pt")

    # ==========================================
    # Model Evaluation
    # ==========================================
    metrics = model.val(
        data="datasets/hand/processed/data.yaml",
        split="test",
        imgsz=320,
        batch=1,
        device=0,
        plots=True,
        project="results/hand",
        name="teacher_x_test"
    )

    # ==========================================
    # Box Metrics
    # ==========================================
    print("\n========== Box Metrics ==========")
    print(f"Precision : {metrics.box.mp:.4f}")
    print(f"Recall    : {metrics.box.mr:.4f}")
    print(f"mAP50     : {metrics.box.map50:.4f}")
    print(f"mAP50-95  : {metrics.box.map:.4f}")

    # ==========================================
    # Mask Metrics
    # ==========================================
    print("\n========== Mask Metrics ==========")
    print(f"Precision : {metrics.seg.mp:.4f}")
    print(f"Recall    : {metrics.seg.mr:.4f}")
    print(f"mAP50     : {metrics.seg.map50:.4f}")
    print(f"mAP50-95  : {metrics.seg.map:.4f}")

    # ==========================================
    # Inference Speed
    # ==========================================
    print("\n========== Inference Speed ==========")

    for key, value in metrics.speed.items():
        print(f"{key}: {value:.3f} ms")

    total_ms = sum(metrics.speed.values())

    if total_ms > 0:
        print(f"Total latency: {total_ms:.3f} ms")
        print(f"Theoretical FPS: {1000 / total_ms:.2f}")


# ==========================================
# Entry Point
# ==========================================
if __name__ == "__main__":
    main()
