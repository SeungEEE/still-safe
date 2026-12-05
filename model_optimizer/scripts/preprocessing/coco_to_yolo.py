
import json
import numpy as np

from pathlib import Path
from collections import defaultdict, Counter
from ultralytics.data.converter import merge_multi_segment

from inspect_dataset import (
    SOURCE,
    OUTPUT,
    SPLITS,
    load_coco
)


# ==========================================
# 01. Class Configuration
# ==========================================

CLASS_MAP = {
    1: 0
}


# ==========================================
# 02. Convert Polygon
# ==========================================

def convert_polygon(ann, width, height):

    segmentation = ann.get("segmentation")

    if not segmentation:
        raise ValueError("Missing segmentation")

    if not isinstance(segmentation, list):
        raise ValueError("Unsupported segmentation format")

    if ann.get("iscrowd", 0):
        raise ValueError("Crowd annotation")

    if ann["category_id"] not in CLASS_MAP:
        raise ValueError("Unknown class ID")

    polygons = []

    for polygon in segmentation:

        points = np.asarray(polygon, dtype=float)

        if (
            points.ndim != 1
            or points.size < 6
            or points.size % 2 != 0
        ):
            raise ValueError("Invalid polygon length")

        points = points.reshape(-1, 2)

        if not np.isfinite(points).all():
            raise ValueError("Invalid coordinates")

        if (
            (points[:, 0] < 0).any()
            or (points[:, 0] > width).any()
            or (points[:, 1] < 0).any()
            or (points[:, 1] > height).any()
        ):
            raise ValueError("Coordinates outside image")

        # Polygon area check
        x = points[:, 0]
        y = points[:, 1]

        area = abs(
            np.dot(x, np.roll(y, -1))
            - np.dot(y, np.roll(x, -1))
        ) / 2

        if area <= 0:
            raise ValueError("Zero-area polygon")

        polygons.append(points)

    # Merge multiple polygons of one instance
    if len(polygons) > 1:

        segments = merge_multi_segment([
            p.reshape(-1).tolist()
            for p in polygons
        ])

        points = np.concatenate(segments, axis=0)

    else:
        points = polygons[0]

    # Normalize coordinates
    points = points / np.array([width, height])

    class_id = CLASS_MAP[ann["category_id"]]

    coords = " ".join(
        f"{value:.8f}"
        for value in points.reshape(-1)
    )

    return f"{class_id} {coords}"



# ==========================================
# 03. Convert Dataset (Improved)
# ==========================================

def convert_dataset():

    from PIL import Image

    datasets = {
        split: load_coco(split)
        for split in SPLITS
    }

    # ------------------------------------------
    # 01. Detect Label Collisions
    # ------------------------------------------

    collision_labels = set()
    global_groups = defaultdict(set)

    for split, data in datasets.items():

        groups = defaultdict(list)

        for img in data["images"]:

            filename = img["file_name"]

            label_name = str(
                Path(filename).with_suffix(".txt")
            )

            groups[label_name].append(img)
            global_groups[label_name].add(filename)

        # Detect collisions within each split
        for label_name, images in groups.items():

            if len(images) > 1:

                collision_labels.add(label_name)

                print(
                    f"Collision [{split}]: "
                    f"{label_name}"
                )

    # Detect same label names with different
    # image extensions across all splits
    for label_name, filenames in global_groups.items():

        if len(filenames) > 1:
            collision_labels.add(label_name)

    print(
        "\nTotal collision groups:",
        len(collision_labels)
    )

    # ------------------------------------------
    # 02. Detect Cross-Split Overlap
    # ------------------------------------------

    image_sets = {
        split: {
            img["file_name"]
            for img in data["images"]
        }
        for split, data in datasets.items()
    }

    if image_sets["train"] & (
        image_sets["val"] | image_sets["test"]
    ):
        raise ValueError("Train data leakage detected")

    # ------------------------------------------
    # 03. Prepare Output Directory
    # ------------------------------------------

    if not (SOURCE / "images").is_dir():
        raise FileNotFoundError(SOURCE / "images")

    if OUTPUT.exists() or OUTPUT.is_symlink():
        raise FileExistsError(
            f"Output already exists: {OUTPUT}"
        )

    OUTPUT.mkdir(parents=True)

    (OUTPUT / "labels").mkdir()

    (OUTPUT / "images").symlink_to(
        SOURCE / "images",
        target_is_directory=True
    )

    report = {}
    used_labels = set()

    # ------------------------------------------
    # 04. Process Each Split
    # ------------------------------------------

    for split, data in datasets.items():

        annotations = defaultdict(list)

        for ann in data["annotations"]:

            annotations[ann["image_id"]].append(ann)

        accepted = []
        rejected = []
        reasons = Counter()

        for img in data["images"]:

            image_id = img["id"]
            filename = img["file_name"]

            width = img["width"]
            height = img["height"]

            relative = Path(filename)

            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(
                    f"Unsafe image path: {filename}"
                )

            source_image = SOURCE / "images" / relative

            label_name = str(
                relative.with_suffix(".txt")
            )

            instances = annotations[image_id]

            try:

                # ----------------------------------
                # Image Existence Check
                # ----------------------------------

                if not source_image.is_file():
                    raise ValueError("Image not found")

                # ----------------------------------
                # Actual Dimension Check
                # ----------------------------------

                with Image.open(source_image) as image:

                    actual_width, actual_height = image.size

                if (width, height) != (
                    actual_width, actual_height
                ):
                    raise ValueError(
                        "Image dimension mismatch"
                    )

                if width <= 0 or height <= 0:
                    raise ValueError(
                        "Invalid image dimensions"
                    )

                # ----------------------------------
                # Label Collision Check
                # ----------------------------------

                if label_name in collision_labels:
                    raise ValueError(
                        "Duplicate label collision"
                    )

                # ----------------------------------
                # Val / Test Overlap Check
                # ----------------------------------

                if (
                    split == "val"
                    and filename in image_sets["test"]
                ):
                    raise ValueError(
                        "Val/Test overlap"
                    )

                # ----------------------------------
                # Annotation Check
                # ----------------------------------

                if not instances:
                    raise ValueError(
                        "No verified annotations"
                    )

                # ----------------------------------
                # Polygon Conversion
                # ----------------------------------

                lines = [
                    convert_polygon(ann, width, height)
                    for ann in instances
                ]

            except (ValueError, TypeError, OSError) as error:

                reason = str(error)

                rejected.append({
                    "image": filename,
                    "image_id": image_id,
                    "reason": reason
                })

                reasons[reason] += 1

                continue

            # --------------------------------------
            # 05. Generate YOLO Label
            # --------------------------------------

            label_path = (
                OUTPUT / "labels" / relative
            ).with_suffix(".txt")

            # Final safety check
            if label_path in used_labels:

                raise ValueError(
                    f"Unexpected label collision: "
                    f"{label_path}"
                )

            used_labels.add(label_path)

            label_path.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            label_path.write_text(
                "\n".join(lines) + "\n",
                encoding="utf-8"
            )

            accepted.append({
                "image": filename,
                "image_id": image_id,
                "instances": len(lines),
                "width": width,
                "height": height
            })

        # ------------------------------------------
        # 06. Record Conversion Results
        # ------------------------------------------

        report[split] = {
            "accepted": accepted,
            "rejected": rejected
        }

        print(f"\n[{split.upper()}]")

        print(
            "Converted images:",
            len(accepted)
        )

        print(
            "Excluded records:",
            len(rejected)
        )

        print("Exclusion reasons:")

        for reason, count in reasons.items():

            print(f"  {reason}: {count}")

    # ------------------------------------------
    # 07. Save Conversion Report
    # ------------------------------------------

    report_path = OUTPUT / "conversion.json"

    report_path.write_text(
        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    print("\nConversion completed.")
    print("Output:", OUTPUT)


# ==========================================
# 04. Entry Point
# ==========================================

if __name__ == "__main__":
    convert_dataset()
