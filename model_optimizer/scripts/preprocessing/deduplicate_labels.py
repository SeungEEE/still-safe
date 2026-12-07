
import argparse
import shutil

from inspect_yolo import (
    DATASETS,
    SPLITS,
    get_images,
    get_label_path
)


# ==========================================
# 01. Remove Duplicate Instances
# ==========================================

def deduplicate_label(label_path, apply=False):

    lines = label_path.read_text(
        encoding="utf-8"
    ).splitlines()

    unique_lines = []
    seen = set()
    duplicates = 0

    for line in lines:

        if not line.strip():
            continue

        row = line.split()

        # Same signature as validate_yolo.py
        signature = (
            int(row[0]),
            tuple(map(float, row[1:]))
        )

        if signature in seen:

            duplicates += 1
            continue

        seen.add(signature)
        unique_lines.append(line)

    if duplicates:

        print(f"\nLabel: {label_path}")
        print("Original instances:", len(seen) + duplicates)
        print("Duplicate instances:", duplicates)
        print("Unique instances:", len(unique_lines))

        if apply:

            # Preserve original label
            backup_path = label_path.with_suffix(
                ".txt.bak"
            )

            if not backup_path.exists():
                shutil.copy2(label_path, backup_path)

            label_path.write_text(
                "\n".join(unique_lines) + "\n",
                encoding="utf-8"
            )

            print("Status: FIXED")

        else:

            print("Status: REVIEW ONLY")

    return duplicates


# ==========================================
# 02. Process Dataset
# ==========================================

def deduplicate_dataset(dataset_id, apply=False):

    total_duplicates = 0
    checked_labels = set()

    for split in SPLITS:

        source = DATASETS[dataset_id][split]

        images = get_images(source)

        split_duplicates = 0

        for image_path in images:

            label_path = get_label_path(image_path)

            if not label_path.is_file():
                continue

            actual_path = label_path.resolve()

            if actual_path in checked_labels:
                continue

            checked_labels.add(actual_path)

            count = deduplicate_label(
                label_path,
                apply
            )

            split_duplicates += count

        total_duplicates += split_duplicates

        print(f"\n[{split.upper()}]")
        print("Duplicate instances:", split_duplicates)

    print("\n[FINAL RESULT]")
    print("Total duplicates:", total_duplicates)


# ==========================================
# 03. Entry Point
# ==========================================

if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "dataset",
        choices=DATASETS.keys()
    )

    parser.add_argument(
        "--apply",
        action="store_true"
    )

    args = parser.parse_args()

    deduplicate_dataset(
        args.dataset,
        args.apply
    )
