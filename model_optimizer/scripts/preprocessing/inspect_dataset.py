
import json

from pathlib import Path
from itertools import combinations
from collections import defaultdict
from PIL import Image


# ==========================================
# 01. Path Configuration
# ==========================================

ROOT = Path(__file__).resolve().parents[2]

SOURCE = (
    ROOT / "datasets/hand/processed/dataset_01"
)

OUTPUT = (
    ROOT / "datasets/hand/processed/dataset_01_yolo"
)

SPLITS = ("train", "val", "test")

TARGET_IMAGE = "camera_198243.png"


# ==========================================
# 02. Load COCO JSON
# ==========================================

def load_coco(split):

    path = SOURCE / "labels" / f"{split}_coco_hands.json"

    if not path.is_file():
        raise FileNotFoundError(path)

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


# ==========================================
# 03. Inspect Dataset
# ==========================================

def inspect_dataset():

    print("\n" + "=" * 50)
    print("DATASET INSPECTION")
    print("=" * 50)

    for split in SPLITS:

        data = load_coco(split)

        images = data["images"]
        annotations = data["annotations"]
        categories = data["categories"]

        missing = [
            ann for ann in annotations
            if not ann.get("segmentation")
        ]

        affected_images = {
            ann["image_id"]
            for ann in missing
        }

        formats = {
            type(ann["segmentation"]).__name__
            for ann in annotations
            if ann.get("segmentation")
        }

        ratio = (
            len(missing) / len(annotations) * 100
            if annotations else 0
        )

        print(f"\n[{split.upper()}]")

        print("Images:", len(images))
        print("Annotations:", len(annotations))

        print("Categories:", [
            (c["id"], c["name"])
            for c in categories
        ])

        print("Bounding boxes:", sum(
            bool(a.get("bbox"))
            for a in annotations
        ))

        print("Keypoints:", sum(
            bool(a.get("keypoints"))
            for a in annotations
        ))

        print("Segmentation:", sum(
            bool(a.get("segmentation"))
            for a in annotations
        ))

        print("Segmentation formats:", formats)
        print("Missing segmentation:", len(missing))
        print("Affected images:", len(affected_images))
        print(f"Missing ratio: {ratio:.3f}%")


# ==========================================
# 04. Cross-Split Overlap
# ==========================================

def inspect_split_overlap():

    print("\n" + "=" * 50)
    print("CROSS-SPLIT OVERLAP")
    print("=" * 50)

    image_sets = {}

    for split in SPLITS:

        data = load_coco(split)

        image_sets[split] = {
            img["file_name"]
            for img in data["images"]
        }

    for a, b in combinations(SPLITS, 2):

        overlap = image_sets[a] & image_sets[b]

        print(f"\n{a} / {b}: {len(overlap)}")

        for filename in sorted(overlap):
            print("Duplicated image:", filename)


# ==========================================
# 05. Internal Label Collision
# ==========================================

def inspect_internal_duplicates():

    print("\n" + "=" * 50)
    print("INTERNAL LABEL COLLISIONS")
    print("=" * 50)

    for split in SPLITS:

        data = load_coco(split)

        groups = defaultdict(list)

        for img in data["images"]:

            label_name = str(
                Path(img["file_name"]).with_suffix(".txt")
            )

            groups[label_name].append(img)

        duplicates = {
            name: images
            for name, images in groups.items()
            if len(images) > 1
        }

        print(f"\n[{split.upper()}]")
        print("Label collisions:", len(duplicates))

        for name, images in duplicates.items():

            print(f"\nCollision: {name}")

            for img in images:

                print(
                    "ID:", img["id"],
                    "| File:", img["file_name"],
                    "| Width:", img["width"],
                    "| Height:", img["height"]
                )


# ==========================================
# 06. Inspect Specific Duplicate Image
# ==========================================

def inspect_duplicate_image(target=TARGET_IMAGE):

    print("\n" + "=" * 50)
    print("DUPLICATE IMAGE INSPECTION")
    print("=" * 50)

    print("Target:", target)

    for split in SPLITS:

        data = load_coco(split)

        images = [
            img for img in data["images"]
            if img["file_name"] == target
        ]

        if not images:
            continue

        print(f"\n[{split.upper()}]")
        print("Registered images:", len(images))

        annotation_groups = []

        for img in images:

            image_id = img["id"]

            annotations = [
                ann for ann in data["annotations"]
                if ann["image_id"] == image_id
            ]

            annotation_groups.append(annotations)

            print("\nImage ID:", image_id)
            print("File name:", img["file_name"])
            print("Width:", img["width"])
            print("Height:", img["height"])
            print("Annotations:", len(annotations))

            for ann in annotations:

                print("Annotation ID:", ann["id"])
                print("Category:", ann["category_id"])
                print("Bounding box:", ann.get("bbox"))
                print("Area:", ann.get("area"))

                print(
                    "Has segmentation:",
                    bool(ann.get("segmentation"))
                )

        # Compare duplicate annotations
        for i, j in combinations(range(len(images)), 2):

            print("\n[ANNOTATION COMPARISON]")

            print(
                "Image IDs:",
                images[i]["id"],
                images[j]["id"]
            )

            group1 = annotation_groups[i]
            group2 = annotation_groups[j]

            print(
                "Annotation count match:",
                len(group1) == len(group2)
            )

            if len(group1) == 1 and len(group2) == 1:

                ann1 = group1[0]
                ann2 = group2[0]

                fields = (
                    "category_id",
                    "bbox",
                    "segmentation",
                    "area",
                    "keypoints"
                )

                for field in fields:

                    match = (
                        ann1.get(field) == ann2.get(field)
                    )

                    print(f"{field} match:", match)

            else:
                print(
                    "Multiple or missing annotations: "
                    "manual comparison required."
                )


# ==========================================
# 07. Actual Image Dimension Inspection
# ==========================================

def inspect_image_dimensions(target=TARGET_IMAGE):

    print("\n" + "=" * 50)
    print("IMAGE DIMENSION INSPECTION")
    print("=" * 50)

    image_path = SOURCE / "images" / target

    if not image_path.is_file():

        print("Image not found:", image_path)
        return

    # Read actual PNG dimensions
    with Image.open(image_path) as image:

        actual_width, actual_height = image.size

    print("\n[ACTUAL IMAGE]")
    print("File:", target)
    print("Width:", actual_width)
    print("Height:", actual_height)

    for split in SPLITS:

        data = load_coco(split)

        for img in data["images"]:

            if img["file_name"] != target:
                continue

            width = img["width"]
            height = img["height"]

            match = (
                width == actual_width
                and height == actual_height
            )

            print(f"\n[{split.upper()}]")
            print("Image ID:", img["id"])
            print("JSON Width:", width)
            print("JSON Height:", height)
            print("Dimension match:", match)

            if match:
                print("Status: DIMENSIONS MATCH")

            else:
                print("Status: DIMENSIONS MISMATCH")


# ==========================================
# 08. Main Function
# ==========================================

def main():

    inspect_dataset()

    inspect_split_overlap()

    inspect_internal_duplicates()

    inspect_duplicate_image()

    inspect_image_dimensions()

    print("\n" + "=" * 50)
    print("INSPECTION COMPLETED")
    print("=" * 50)


# ==========================================
# 09. Entry Point
# ==========================================

if __name__ == "__main__":
    main()
