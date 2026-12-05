
import argparse
import hashlib

from collections import defaultdict, Counter
from PIL import Image, ImageOps

from inspect_yolo import (
    DATASETS,
    SPLITS,
    get_images
)


# ==========================================
# 01. Calculate File Hash
# ==========================================

def file_hash(image_path):

    sha256 = hashlib.sha256()

    with image_path.open("rb") as f:

        while True:

            chunk = f.read(1024 * 1024)

            if not chunk:
                break

            sha256.update(chunk)

    return sha256.hexdigest()


# ==========================================
# 02. Calculate Pixel Hash
# ==========================================

def pixel_hash(image_path):

    with Image.open(image_path) as image:

        image = ImageOps.exif_transpose(image)
        image = image.convert("RGB")

        sha256 = hashlib.sha256()

        sha256.update(
            str(image.size).encode("utf-8")
        )

        sha256.update(
            image.tobytes()
        )

        return sha256.hexdigest()


# ==========================================
# 03. Collect Image Hashes
# ==========================================

def collect_hashes(dataset_ids, mode):

    groups = defaultdict(list)
    hash_cache = {}
    errors = 0

    hash_function = (
        pixel_hash if mode == "pixel"
        else file_hash
    )

    for dataset_id in dataset_ids:

        for split in SPLITS:

            source = DATASETS[dataset_id][split]

            images = get_images(source)

            print(
                f"\nScanning Dataset {dataset_id} "
                f"/ {split}: {len(images)} images"
            )

            for image_path in images:

                try:

                    # Resolve symlink only for hash caching
                    actual_path = image_path.resolve(
                        strict=True
                    )

                    if actual_path not in hash_cache:

                        hash_cache[actual_path] = (
                            hash_function(actual_path)
                        )

                    digest = hash_cache[actual_path]

                    groups[digest].append({
                        "dataset": dataset_id,
                        "split": split,
                        "path": str(image_path)
                    })

                except (OSError, ValueError) as error:

                    print("Hash error:", image_path, error)

                    errors += 1

    return groups, errors


# ==========================================
# 04. Classify Duplicate Groups
# ==========================================

def classify_overlap(records):

    datasets = {
        record["dataset"]
        for record in records
    }

    splits = {
        record["split"]
        for record in records
    }

    # Different splits
    if len(splits) > 1:

        return "DATA LEAKAGE"

    # Different datasets, same split
    if len(datasets) > 1:

        return "CROSS-DATASET DUPLICATE"

    # Same dataset, same split
    return "INTERNAL DUPLICATE"


# ==========================================
# 05. Check Dataset Overlap
# ==========================================

def check_data_overlap(dataset_ids, mode):

    groups, errors = collect_hashes(
        dataset_ids,
        mode
    )

    duplicates = {
        digest: records
        for digest, records in groups.items()
        if len(records) > 1
    }

    stats = Counter()

    for digest, records in duplicates.items():

        kind = classify_overlap(records)

        stats[kind] += 1

        print("\n" + "=" * 50)
        print("Type:", kind)
        print("Hash:", digest)

        for record in records:

            print(
                f"Dataset {record['dataset']}",
                f"/ {record['split'].upper()}",
                "|",
                record["path"]
            )

    total_images = sum(
        len(records)
        for records in groups.values()
    )

    print("\n" + "=" * 50)
    print("OVERLAP CHECK RESULT")

    print("Hash mode:", mode)
    print("Total scanned records:", total_images)
    print("Unique hashes:", len(groups))

    print(
        "Duplicate groups:",
        len(duplicates)
    )

    print(
        "Internal duplicates:",
        stats["INTERNAL DUPLICATE"]
    )

    print(
        "Cross-dataset duplicates:",
        stats["CROSS-DATASET DUPLICATE"]
    )

    print(
        "Data leakage:",
        stats["DATA LEAKAGE"]
    )

    print("Hash errors:", errors)

    if not duplicates and errors == 0:

        print("PASSED")

    else:

        print("REVIEW REQUIRED")

    return len(duplicates) + errors


# ==========================================
# 06. CLI Configuration
# ==========================================

if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "datasets",
        nargs="*",
        metavar="DATASET"
    )

    parser.add_argument(
        "--mode",
        choices=["file", "pixel"],
        default="file"
    )

    args = parser.parse_args()

    selected = args.datasets or ["01", "02"]

    selected = list(dict.fromkeys(selected))

    for dataset_id in selected:

        if dataset_id not in DATASETS:

            parser.error(
                f"Unknown dataset: {dataset_id}"
            )

    problems = check_data_overlap(
        selected,
        args.mode
    )

    raise SystemExit(
        1 if problems else 0
    )
