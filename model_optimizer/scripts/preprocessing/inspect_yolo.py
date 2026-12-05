
import argparse

from pathlib import Path
from collections import Counter


# ==========================================
# 01. Path Configuration
# ==========================================

ROOT = Path(__file__).resolve().parents[2]

DATA_ROOT = ROOT / "datasets/hand/processed"

SPLITS = ("train", "val", "test")

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".bmp",
    ".webp", ".tif", ".tiff"
}

CLASS_NAMES = {
    0: "hand"
}


# ==========================================
# 02. Dataset Configuration
# ==========================================

DATASETS = {

    "01": {
        split: DATA_ROOT / "dataset_01_yolo" / f"{split}.txt"
        for split in SPLITS
    },

    "02": {
        split: DATA_ROOT / "dataset_02/images" / split
        for split in SPLITS
    },
    
    "03": {

        "train": (
            DATA_ROOT
            / "dataset_03_splits/fold_01/train.txt"
        ),

        "val": (
            DATA_ROOT
            / "dataset_03_splits/fold_01/val.txt"
        ),

        "test": (
            DATA_ROOT
            / "dataset_03_splits/test.txt"
        )
        
    },
    
}


# ==========================================
# 03. Get Image Paths
# ==========================================

def get_images(source):

    source = Path(source)

    # Directory-based dataset
    if source.is_dir():

        images = sorted(
            p for p in source.rglob("*")
            if p.is_file()
            and p.suffix.lower() in IMAGE_EXTENSIONS
        )

    # Manifest-based dataset
    elif source.is_file() and source.suffix == ".txt":

        images = []

        for line in source.read_text(
            encoding="utf-8"
        ).splitlines():

            line = line.strip()

            if not line:
                continue

            path = Path(line)

            if line.startswith("./"):
                path = source.parent / path

            elif not path.is_absolute():
                raise ValueError(
                    f"Use ./ or absolute path: {line}"
                )

            images.append(path)

    else:

        raise FileNotFoundError(source)

    if not images:
        raise ValueError(f"No images found: {source}")

    return images


# ==========================================
# 04. Get Corresponding Label Path
# ==========================================

def get_label_path(image_path):

    parts = list(image_path.parts)

    if "images" not in parts:

        raise ValueError(
            f"Invalid image path: {image_path}"
        )

    index = (
        len(parts) - 1
        - parts[::-1].index("images")
    )

    parts[index] = "labels"

    return Path(*parts).with_suffix(".txt")


# ==========================================
# 05. Read Label
# ==========================================

def read_label(label_path):

    return [
        line.split()
        for line in label_path.read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip()
    ]


# ==========================================
# 06. Inspect Dataset
# ==========================================

def inspect_yolo(dataset_id):

    for split in SPLITS:

        source = DATASETS[dataset_id][split]

        images = get_images(source)

        stats = Counter()
        classes = Counter()
        formats = Counter()

        for image_path in images:

            if not image_path.is_file():
                stats["missing_images"] += 1
                continue

            label_path = get_label_path(image_path)

            if not label_path.is_file():
                stats["missing_labels"] += 1
                continue

            stats["matched_labels"] += 1

            rows = read_label(label_path)

            if not rows:
                stats["empty_labels"] += 1
                continue

            for row in rows:

                stats["instances"] += 1

                try:

                    class_id = int(row[0])
                    classes[class_id] += 1

                except ValueError:

                    stats["invalid_class"] += 1

                # Detect label format by row length
                if len(row) == 5:

                    formats["detection"] += 1

                elif (
                    len(row) >= 7
                    and (len(row) - 1) % 2 == 0
                ):

                    formats["polygon_candidate"] += 1

                else:

                    formats["unknown"] += 1

        print(f"\n[DATASET {dataset_id} / {split.upper()}]")

        print("Total images:", len(images))
        print("Matched labels:", stats["matched_labels"])
        print("Missing images:", stats["missing_images"])
        print("Missing labels:", stats["missing_labels"])
        print("Empty labels:", stats["empty_labels"])
        print("Total instances:", stats["instances"])
        print("Invalid class:", stats["invalid_class"])

        print("\nLabel formats:", dict(formats))

        print("\nClass distribution:")

        for class_id, count in sorted(classes.items()):

            name = CLASS_NAMES.get(
                class_id, "UNKNOWN"
            )

            print(
                f"  Class {class_id} ({name}): {count}"
            )


# ==========================================
# 07. CLI Configuration
# ==========================================

def get_dataset_args(default):

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "datasets",
        nargs="*",
        metavar="DATASET"
    )

    args = parser.parse_args()

    selected = args.datasets or default

    for dataset_id in selected:

        if dataset_id not in DATASETS:

            parser.error(
                f"Unknown dataset: {dataset_id}"
            )

    return list(dict.fromkeys(selected))


# ==========================================
# 08. Entry Point
# ==========================================

if __name__ == "__main__":

    for dataset_id in get_dataset_args(["02"]):

        inspect_yolo(dataset_id)
