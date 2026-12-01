
import json
import re

from collections import Counter
from sklearn.model_selection import GroupKFold

from inspect_yolo import (
    DATA_ROOT,
    get_images,
    get_label_path
)


# ==========================================
# 01. Path Configuration
# ==========================================

SOURCE = DATA_ROOT / "dataset_03"

YOLO_ROOT = SOURCE / "yolo"

MANIFEST = SOURCE / "metadata/split_manifest.json"

OUTPUT = DATA_ROOT / "dataset_03_splits"

DEVELOPMENT = YOLO_ROOT / "images/development"

TEST = YOLO_ROOT / "images/test"

N_SPLITS = 5


# ==========================================
# 02. Extract Video ID
# ==========================================

def get_video_id(image_path):

    pattern = (
        r"^(\d+)_mp4-\d+"
        r"(?:_[0-9a-fA-F]{8})?"
        r"\.[^.]+$"
    )

    match = re.fullmatch(
        pattern,
        image_path.name
    )

    if not match:

        raise ValueError(
            f"Unknown filename: {image_path.name}"
        )

    return int(match.group(1))


# ==========================================
# 03. Read Original Manifest
# ==========================================

def load_manifest():

    with MANIFEST.open(
        "r", encoding="utf-8"
    ) as f:

        return json.load(f)


# ==========================================
# 04. Validate Original Split
# ==========================================

def check_original_split(
    development_images,
    test_images,
    manifest
):

    development_videos = {
        get_video_id(path)
        for path in development_images
    }

    test_videos = {
        get_video_id(path)
        for path in test_images
    }

    expected_test_videos = set(
        manifest["test_videos"]
    )

    # Verify original test video groups
    if test_videos != expected_test_videos:

        raise ValueError(
            "Test videos differ from original manifest"
        )

    # Prevent video-level data leakage
    overlap = development_videos & test_videos

    if overlap:

        raise ValueError(
            f"Video leakage detected: {overlap}"
        )

    # Check image counts by partition and video
    expected_counts = Counter(
        (item["partition"], int(item["video"]))
        for item in manifest["images"]
    )

    actual_counts = Counter(
        ("development", get_video_id(path))
        for path in development_images
    )

    actual_counts.update(
        ("test", get_video_id(path))
        for path in test_images
    )

    if actual_counts != expected_counts:

        raise ValueError(
            "Image counts differ from original manifest"
        )

    if len(development_videos) < N_SPLITS:

        raise ValueError(
            "Not enough video groups for GroupKFold"
        )

    print("\n[ORIGINAL SPLIT]")

    print(
        "Development images:",
        len(development_images)
    )

    print(
        "Development videos:",
        sorted(development_videos)
    )

    print("Test images:", len(test_images))
    print("Test videos:", sorted(test_videos))
    print("Video overlap:", len(overlap))


# ==========================================
# 05. Check Image and Label Pairs
# ==========================================

def check_labels(images):

    for image_path in images:

        label_path = get_label_path(image_path)

        if not label_path.is_file():

            raise FileNotFoundError(label_path)


# ==========================================
# 06. Save Image Manifest
# ==========================================

def save_image_list(path, images):

    # Preserve logical symlink paths
    paths = [
        str(image_path)
        for image_path in images
    ]

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    path.write_text(
        "\n".join(paths) + "\n",
        encoding="utf-8"
    )


# ==========================================
# 07. Generate Grouped Folds
# ==========================================

def generate_group_folds():

    manifest = load_manifest()

    development_images = sorted(
        get_images(DEVELOPMENT)
    )

    test_images = sorted(
        get_images(TEST)
    )

    check_original_split(
        development_images,
        test_images,
        manifest
    )

    check_labels(development_images)
    check_labels(test_images)

    groups = [
        get_video_id(path)
        for path in development_images
    ]

    splitter = GroupKFold(
        n_splits=N_SPLITS
    )

    if OUTPUT.exists() or OUTPUT.is_symlink():

        raise FileExistsError(OUTPUT)

    OUTPUT.mkdir(parents=True)

    report = {}

    for fold, (train_idx, val_idx) in enumerate(

        splitter.split(
            development_images,
            groups=groups
        ),

        start=1
    ):

        train_images = [
            development_images[i]
            for i in train_idx
        ]

        val_images = [
            development_images[i]
            for i in val_idx
        ]

        train_videos = {
            get_video_id(path)
            for path in train_images
        }

        val_videos = {
            get_video_id(path)
            for path in val_images
        }

        if train_videos & val_videos:

            raise ValueError(
                f"Video leakage in Fold {fold}"
            )

        fold_name = f"fold_{fold:02d}"

        fold_dir = OUTPUT / fold_name

        save_image_list(
            fold_dir / "train.txt",
            train_images
        )

        save_image_list(
            fold_dir / "val.txt",
            val_images
        )

        report[fold_name] = {

            "train_images": len(train_images),

            "val_images": len(val_images),

            "train_videos": sorted(train_videos),

            "val_videos": sorted(val_videos),

            "video_overlap": 0

        }

        print(f"\n[{fold_name.upper()}]")

        for key, value in report[fold_name].items():

            print(f"{key}: {value}")

    # Shared test manifest
    save_image_list(
        OUTPUT / "test.txt",
        test_images
    )

    report["test"] = {

        "images": len(test_images),

        "videos": sorted({
            get_video_id(path)
            for path in test_images
        })

    }

    # Save fold generation report
    (OUTPUT / "fold_report.json").write_text(

        json.dumps(
            report,
            indent=2,
            ensure_ascii=False
        ),

        encoding="utf-8"
    )

    print("\nGroup fold generation completed.")
    print("Output:", OUTPUT)


# ==========================================
# 08. Entry Point
# ==========================================

if __name__ == "__main__":

    generate_group_folds()
