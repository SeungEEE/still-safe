
from pathlib import Path

import torch
import yaml
import ultralytics

from ultralytics import YOLO
from ultralytics.utils import DEFAULT_CFG_DICT


ROOT = Path(__file__).resolve().parents[1]

TEACHER_PATH = ROOT / "models/hand/teacher/teacher_x_best.pt"
STUDENT_PATH = ROOT / "models/hand/student/student_n_initial.pt"
DATA_PATH = ROOT / "datasets/hand/processed/data.yaml"


def normalize_names(names):
    if isinstance(names, list):
        return dict(enumerate(names))

    return {int(k): str(v) for k, v in names.items()}


def main():

    # 1. Environment Check
    print("\n========== Environment ==========")

    print("Ultralytics:", ultralytics.__version__)
    print("PyTorch:", torch.__version__)
    print("CUDA:", torch.version.cuda)
    print("CUDA Available:", torch.cuda.is_available())

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available.")

    gpu = torch.cuda.get_device_properties(0)

    print("GPU:", gpu.name)
    print(f"VRAM: {gpu.total_memory / 1024**3:.2f} GB")


    # 2. File Check
    print("\n========== File Check ==========")

    for path in [TEACHER_PATH, STUDENT_PATH, DATA_PATH]:

        if not path.is_file():
            raise FileNotFoundError(path)

        print(f"[OK] {path}")


    # 3. Distillation Support
    print("\n========== KD Support ==========")

    kd_supported = all(
        key in DEFAULT_CFG_DICT
        for key in ["distill_model", "dis"]
    )

    print("Native KD Support:", kd_supported)

    if not kd_supported:
        raise RuntimeError(
            "Installed Ultralytics does not expose "
            "the required KD arguments."
        )


    # 4. Load Models
    print("\n========== Model Check ==========")

    teacher = YOLO(str(TEACHER_PATH))
    student = YOLO(str(STUDENT_PATH))

    print("Teacher Task:", teacher.task)
    print("Student Task:", student.task)

    print("Teacher Classes:", teacher.names)
    print("Student Classes:", student.names)

    if teacher.task != "segment" or student.task != "segment":
        raise ValueError("Both models must be segmentation models.")


    # 5. Dataset Configuration
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    data_names = normalize_names(data["names"])

    print("\n========== Dataset Classes ==========")

    print("Dataset:", data_names)

    if data.get("nc", len(data_names)) != len(data_names):
        raise ValueError("Dataset nc and names do not match.")

    if normalize_names(teacher.names) != data_names:
        raise ValueError("Teacher and dataset classes do not match.")

    if normalize_names(student.names) != data_names:
        raise ValueError("Student and dataset classes do not match.")

    print("[OK] Class configuration matched.")


    # 6. Dataset Split Paths
    print("\n========== Dataset Paths ==========")

    root = Path(data.get("path", DATA_PATH.parent))

    if not root.is_absolute():
        root = DATA_PATH.parent / root

    for split in ["train", "val", "test"]:

        paths = data[split]

        if isinstance(paths, str):
            paths = [paths]

        for item in paths:
            path = root / item

            if not path.exists():
                raise FileNotFoundError(path)

            print(f"[OK] {split}: {path}")


    # 7. Parameter Check
    print("\n========== Model Parameters ==========")

    teacher_params = sum(
        p.numel() for p in teacher.model.parameters()
    )

    student_params = sum(
        p.numel() for p in student.model.parameters()
    )

    print(f"Teacher: {teacher_params / 1e6:.3f} M")
    print(f"Student: {student_params / 1e6:.3f} M")
    print(f"Ratio: {teacher_params / student_params:.2f}x")

    print("\n[PASS] Basic KD preflight check completed.")


if __name__ == "__main__":
    main()
