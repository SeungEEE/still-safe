
import json
import math

from pathlib import Path
from itertools import combinations
from PIL import Image

from inspect_dataset import OUTPUT, SPLITS


# ==========================================
# 01. Validate YOLO Label
# ==========================================

def validate_label(label_path, expected_count):

    lines = label_path.read_text(
        encoding="utf-8"
    ).splitlines()

    if len(lines) != expected_count:
        raise ValueError("Instance count mismatch")

    for line in lines:

        values = line.split()

        # Class ID + at least 3 coordinate pairs
        if len(values) < 7:
            raise ValueError("Not a segmentation polygon")

        class_id = int(values[0])

        if class_id != 0:
            raise ValueError("Invalid class ID")

        coords = list(map(float, values[1:]))

        if len(coords) % 2 != 0:
            raise ValueError("Invalid coordinate pairs")

        if not all(
            math.isfinite(v) and 0 <= v <= 1
            for v in coords
        ):
            raise ValueError("Coordinates out of range")

        points = list(zip(coords[::2], coords[1::2]))

        if len(set(points)) < 3:
            raise ValueError("Insufficient unique points")

    return len(lines)


# ==========================================
# 02. Validate Dataset
# ==========================================

def validate_dataset():

    errors = []
    image_sets = {}

    report = json.loads(
        (OUTPUT / "conversion.json").read_text(
            encoding="utf-8"
        )
    )

    for split in SPLITS:

        list_path = OUTPUT / f"{split}.txt"

        if not list_path.is_file():
            raise FileNotFoundError(list_path)

        paths = list_path.read_text(
            encoding="utf-8"
        ).splitlines()

        expected = {
            f"./images/{item['image']}": item
            for item in report[split]["accepted"]
        }

        image_sets[split] = set()

        valid_images = 0
        valid_instances = 0

        if not paths:
            errors.append(f"Empty split: {split}")

        if set(paths) != set(expected):
            errors.append(f"Manifest mismatch: {split}")

        for path in paths:

            try:

                if path not in expected:
                    raise ValueError("Unregistered image")

                image_path = OUTPUT / path

                relative = image_path.relative_to(
                    OUTPUT / "images"
                )

                label_path = (
                    OUTPUT / "labels" / relative
                ).with_suffix(".txt")

                if not image_path.is_file():
                    raise FileNotFoundError(image_path)

                if not label_path.is_file():
                    raise FileNotFoundError(label_path)

                # Resolve only for duplicate detection
                actual_path = image_path.resolve()

                if actual_path in image_sets[split]:
                    raise ValueError("Duplicate image")

                image_sets[split].add(actual_path)

                # Check image size and integrity
                with Image.open(image_path) as img:

                    expected_size = (
                        expected[path]["width"],
                        expected[path]["height"]
                    )

                    if img.size != expected_size:
                        raise ValueError("Image size mismatch")

                    img.verify()

                count = validate_label(
                    label_path,
                    expected[path]["instances"]
                )

                valid_images += 1
                valid_instances += count

            except Exception as error:

                errors.append(
                    f"{split}: {path} - {error}"
                )

        print(f"\n[{split.upper()}]")
        print("Valid images:", valid_images)
        print("Valid instances:", valid_instances)

    # Check cross-split leakage
    print("\n[DATA OVERLAP]")

    for a, b in combinations(SPLITS, 2):

        overlap = image_sets[a] & image_sets[b]

        print(f"{a} / {b}: {len(overlap)}")

        if overlap:
            errors.append(f"Data leakage: {a} / {b}")

    # Final result
    print("\n[VALIDATION RESULT]")

    if errors:

        for error in errors:
            print(error)

        print("Total errors:", len(errors))

        raise SystemExit(1)

    print("Total errors: 0")
    print("Dataset is ready for YOLO training.")


if __name__ == "__main__":
    validate_dataset()
