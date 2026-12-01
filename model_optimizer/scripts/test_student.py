
from ultralytics import YOLO

model = YOLO("models/hand/student/student_n_initial.pt")

metrics = model.val(
    data="datasets/hand/processed/data.yaml",
    split="test",
    imgsz=320,
    batch=1,
    device=0,
    plots=True,
    project="results/hand",
    name="student_n_initial"
)

print("\n========== Box Metrics ==========")
print(f"Precision : {metrics.box.mp:.4f}")
print(f"Recall    : {metrics.box.mr:.4f}")
print(f"mAP50     : {metrics.box.map50:.4f}")
print(f"mAP50-95  : {metrics.box.map:.4f}")

print("\n========== Mask Metrics ==========")
print(f"Precision : {metrics.seg.mp:.4f}")
print(f"Recall    : {metrics.seg.mr:.4f}")
print(f"mAP50     : {metrics.seg.map50:.4f}")
print(f"mAP50-95  : {metrics.seg.map:.4f}")

print("\n========== Inference Speed ==========")

for key, value in metrics.speed.items():
    print(f"{key}: {value:.3f} ms")

total_ms = sum(metrics.speed.values())

if total_ms > 0:
    print(f"Total latency: {total_ms:.3f} ms")
    print(f"Theoretical FPS: {1000 / total_ms:.2f}")
