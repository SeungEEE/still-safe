
"""
Still-Safe Model Optimizer

Knowledge Distillation
Teacher: YOLO11x-seg
Student: YOLO11n-seg
"""

from pathlib import Path
import argparse
import yaml

from ultralytics import YOLO


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "configs/hand/distillation.yaml"


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run a one-epoch KD compatibility test."
    )

    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Train without knowledge distillation."
    )

    args = parser.parse_args()


    # 1. Load Configuration
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)


    # 2. Resolve Paths
    student_path = ROOT / config.pop("model")
    teacher_path = ROOT / config.pop("distill_model")

    config["data"] = str(ROOT / config["data"])
    config["project"] = str(ROOT / config["project"])


    # 3. Select Experiment
    if args.baseline:

        config.pop("dis", None)
        config["distill_model"] = None
        config["name"] = "student_baseline"

    else:

        config["distill_model"] = str(teacher_path)
        config["name"] = "kd_x_to_n"


    # 4. Smoke Test
    if args.smoke:

        config["epochs"] = 1
        config["batch"] = 1
        config["workers"] = 0

        config["name"] += "_smoke_test"


    # 5. Load Student
    student = YOLO(str(student_path))


    # 6. Print Experiment Settings
    print("\n========== Experiment ==========")

    print("Student:", student_path)
    print("Teacher:", config.get("distill_model"))
    print("Epochs:", config["epochs"])
    print("Batch:", config["batch"])
    print("KD Weight:", config.get("dis", 0))
    print("Output:", config["name"])


    # 7. Training
    results = student.train(**config)


    # 8. Finish
    print("\n========== Training Completed ==========")
    print("Save Directory:", results.save_dir)


if __name__ == "__main__":
    main()
