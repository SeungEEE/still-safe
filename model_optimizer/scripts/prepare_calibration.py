
import csv
import hashlib
import random
import shutil
from pathlib import Path

import yaml


# ==========================================
# 1. Configuration
# ==========================================

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "datasets/hand/processed"

SEED = 42

SOURCES = {
    "dataset_01": DATA_ROOT / "dataset_01_yolo/train.txt",
    "dataset_02": DATA_ROOT / "dataset_02/images/train",
    "dataset_03": DATA_ROOT / "dataset_03_splits/fold_01/train.txt",
}

QUOTAS = {
    "dataset_01": 30,
    "dataset_02": 135,
    "dataset_03": 135,
}

OUT = ROOT / "datasets/hand/calibration/calibration_300"

EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


# ==========================================
# 2. Read image paths
# ==========================================

def load_images(source):
    if not source.exists():
        raise FileNotFoundError(source)

    if source.is_dir():
        return sorted(
            p for p in source.rglob("*")
            if p.is_file()
            and p.suffix.lower() in EXTENSIONS
        )

    if source.suffix == ".txt":
        images = []

        for line in source.read_text(
            encoding="utf-8"
        ).splitlines():

            line = line.strip()

            if not line:
                continue

            path = Path(line).expanduser()

            if not path.is_absolute():
                if line.startswith("./"):
                    path = source.parent / path
                else:
                    candidates = [
                        source.parent / path,
                        DATA_ROOT / path,
                        ROOT / path,
                        Path.cwd() / path,
                    ]

                    matches = {
                        p.absolute()
                        for p in candidates
                        if p.is_file()
                    }

                    if len(matches) != 1:
                        raise ValueError(
                            f"Ambiguous or missing path: {line}"
                        )

                    path = matches.pop()

            if not path.is_file():
                raise FileNotFoundError(path)

            if path.suffix.lower() in EXTENSIONS:
                images.append(path)

        return sorted(set(images))

    raise ValueError(f"Unsupported source: {source}")


# ==========================================
# 3. Find corresponding YOLO label
# ==========================================

def get_label_path(image):
    parts = list(image.parts)

    indices = [
        i for i, part in enumerate(parts)
        if part == "images"
    ]

    if not indices:
        raise ValueError(
            f"No images directory in {image}"
        )

    parts[indices[-1]] = "labels"

    return Path(*parts).with_suffix(".txt")


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(
            f, "sha256"
        ).hexdigest()


# ==========================================
# 4. Exclude test images
# ==========================================

with (DATA_ROOT / "data.yaml").open() as f:
    original_cfg = yaml.safe_load(f)

test_sources = original_cfg["test"]

if isinstance(test_sources, str):
    test_sources = [test_sources]

test_hashes = set()

for source in test_sources:
    for image in load_images(DATA_ROOT / source):
        test_hashes.add(sha256(image))

print("Excluded test hashes:", len(test_hashes))


# ==========================================
# 5. Sample each dataset
# ==========================================

rng = random.Random(SEED)
seen = set(test_hashes)
selected = []

for name, source in SOURCES.items():

    images = load_images(source)
    rng.shuffle(images)

    count = 0

    for image in images:

        if count >= QUOTAS[name]:
            break

        label = get_label_path(image)

        # Missing labels are not assumed to be background.
        if not label.is_file():
            print("Missing label, skipped:", image)
            continue

        digest = sha256(image)

        if digest in seen:
            continue

        seen.add(digest)

        selected.append(
            (name, image, label, digest)
        )

        count += 1

    print(
        f"{name}: selected {count}"
        f" / requested {QUOTAS[name]}"
        f" / available {len(images)}"
    )

    if count < QUOTAS[name]:
        raise RuntimeError(
            f"{name}: insufficient eligible images. "
            "Adjust QUOTAS and retry."
        )


# ==========================================
# 6. Copy images and labels
# ==========================================

OUT.mkdir(parents=True, exist_ok=False)

manifest = []

for name, image, label, digest in selected:

    image_dir = OUT / "images" / name
    label_dir = OUT / "labels" / name

    image_dir.mkdir(parents=True, exist_ok=True)
    label_dir.mkdir(parents=True, exist_ok=True)

    # Full SHA256 filename prevents filename collisions.
    stem = f"{name}_{digest}"

    dst_image = image_dir / (
        stem + image.suffix.lower()
    )

    dst_label = label_dir / (
        stem + ".txt"
    )

    shutil.copy2(image, dst_image)
    shutil.copy2(label, dst_label)

    manifest.append({
        "dataset": name,
        "original_image": str(image),
        "original_label": str(label),
        "calibration_image": str(
            dst_image.relative_to(OUT)
        ),
        "calibration_label": str(
            dst_label.relative_to(OUT)
        ),
        "sha256": digest,
        "has_annotation": bool(
            label.read_text().strip()
        ),
    })


# ==========================================
# 7. Save manifest
# ==========================================

with (OUT / "manifest.csv").open(
    "w", newline="", encoding="utf-8"
) as f:

    writer = csv.DictWriter(
        f, fieldnames=list(manifest[0])
    )

    writer.writeheader()
    writer.writerows(manifest)


# ==========================================
# 8. Create calibration YAML
# ==========================================

splits = [
    f"images/{name}"
    for name in SOURCES
]

cfg = {
    "path": str(OUT),
    "train": splits,
    "val": splits,
    "nc": 1,
    "names": {0: "hand"},
}

with (OUT / "data.yaml").open("w") as f:
    yaml.safe_dump(
        cfg, f, sort_keys=False
    )

print("=" * 50)
print("Calibration dataset completed")
print("Total images:", len(manifest))
print("Output:", OUT)
