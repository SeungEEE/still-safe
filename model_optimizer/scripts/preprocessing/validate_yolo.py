
import math

from collections import Counter
from PIL import Image

from inspect_yolo import (
    DATASETS,
    SPLITS,
    CLASS_NAMES,
    get_images,
    get_label_path,
    read_label,
    get_dataset_args
)


# ==========================================
# 01. Validation Policy
# ==========================================

# Enable only after verifying negative images
ALLOW_EMPTY_LABELS = True


# ==========================================
# 02. Validate Image
# ==========================================

def validate_image(image_path):

    if not image_path.is_file():

        raise FileNotFoundError(image_path)

    # Check file integrity
    with Image.open(image_path) as image:

        width, height = image.size

        if width < 10 or height < 10:

            raise ValueError("Image is too small")

        image.verify()

    # Check whether pixels can be decoded
    with Image.open(image_path) as image:

        image.load()

    return width, height


# ==========================================
# 03. Calculate Polygon Area
# ==========================================

def polygon_area(points):

    area = 0.0

    for i in range(len(points)):

        x1, y1 = points[i]

        x2, y2 = points[
            (i + 1) % len(points)
        ]

        area += x1 * y2 - x2 * y1

    return abs(area) / 2


# ==========================================
# 04. Validate Label
# ==========================================

def validate_label(label_path):

    if not label_path.is_file():

        raise ValueError("Missing label")

    rows = read_label(label_path)

    if not rows:

        if ALLOW_EMPTY_LABELS:
            return 0

        raise ValueError("Empty label requires review")

    seen_instances = set()

    for line_number, row in enumerate(rows, 1):

        # Check segmentation structure
        if (
            len(row) < 7
            or (len(row) - 1) % 2 != 0
        ):

            raise ValueError(
                f"Invalid polygon at line {line_number}"
            )

        # Check class ID
        class_id = int(row[0])

        if class_id not in CLASS_NAMES:

            raise ValueError(
                f"Invalid class ID: {class_id}"
            )

        # Convert coordinates to float
        coords = list(map(float, row[1:]))

        # Check coordinate range
        if not all(
            math.isfinite(v) and 0 <= v <= 1
            for v in coords
        ):

            raise ValueError(
                "Coordinates outside valid range"
            )

        # Create coordinate pairs
        points = list(zip(
            coords[::2],
            coords[1::2]
        ))

        # Check unique vertices
        if len(set(points)) < 3:

            raise ValueError(
                "Insufficient unique polygon points"
            )

        # Check polygon area
        if polygon_area(points) <= 1e-12:

            raise ValueError("Zero-area polygon")

        # Check duplicate instance
        signature = (
            class_id,
            tuple(coords)
        )

        if signature in seen_instances:

            raise ValueError(
                "Duplicate instance annotation"
            )

        seen_instances.add(signature)

    return len(rows)


# ==========================================
# 05. Validate Dataset
# ==========================================

def validate_yolo(dataset_id):

    total_errors = 0
    label_owners = {}

    for split in SPLITS:

        source = DATASETS[dataset_id][split]

        images = get_images(source)

        stats = Counter()
        errors = []
        expected_labels = set()

        for image_path in images:

            try:

                label_path = get_label_path(image_path)

                expected_labels.add(label_path)

                # Check label collision
                if label_path in label_owners:

                    previous = label_owners[label_path]

                    if previous != image_path:

                        raise ValueError(
                            f"Label collision with {previous}"
                        )

                    raise ValueError(
                        "Duplicate image path"
                    )

                label_owners[label_path] = image_path

                # Image validation
                validate_image(image_path)

                # Label validation
                instances = validate_label(label_path)

                stats["valid_images"] += 1
                stats["instances"] += instances

                if instances == 0:
                    stats["negative_images"] += 1

            except (ValueError, OSError) as error:

                errors.append({
                    "image": str(image_path),
                    "reason": str(error)
                })

        # Check labels without matching images
        # Only for directory-based datasets
        if source.is_dir():

            label_dir = get_label_path(
                source / "placeholder.jpg"
            ).parent

            actual_labels = set(
                label_dir.rglob("*.txt")
            )

            orphan_labels = (
                actual_labels - expected_labels
            )

            for path in sorted(orphan_labels):

                errors.append({
                    "image": str(path),
                    "reason": "Label without image"
                })

        print(f"\n[DATASET {dataset_id} / {split.upper()}]")

        print("Total images:", len(images))
        print("Valid images:", stats["valid_images"])
        print("Valid instances:", stats["instances"])
        print("Negative images:", stats["negative_images"])
        print("Errors:", len(errors))

        if stats["instances"] == 0:

            errors.append({
                "image": str(source),
                "reason": "No valid hand instances"
            })

        total_errors += len(errors)

        if errors:

            print("\n[ERROR DETAILS]")

            for error in errors:

                print(
                    error["image"],
                    "|",
                    error["reason"]
                )

    print("\n" + "=" * 50)
    print("VALIDATION RESULT")
    print("Dataset:", dataset_id)
    print("Total errors:", total_errors)

    if total_errors == 0:

        print("PASSED")

    else:

        print("FAILED")

    return total_errors


# ==========================================
# 06. Entry Point
# ==========================================

if __name__ == "__main__":

    total_errors = 0

    for dataset_id in get_dataset_args(["02"]):

        total_errors += validate_yolo(dataset_id)

    raise SystemExit(
        1 if total_errors else 0
    )
