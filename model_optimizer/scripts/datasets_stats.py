from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "datasets/hand/processed/data.yaml"

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".bmp",
    ".webp", ".tif", ".tiff"
}

with CONFIG.open(encoding="utf-8") as f:
    config = yaml.safe_load(f)

dataset_root = Path(config["path"])


def count_images(path):
    if path.is_file() and path.suffix == ".txt":
        return sum(
            1 for line in path.read_text().splitlines()
            if line.strip()
            and Path(line.strip()).suffix.lower()
            in IMAGE_EXTS
        )

    if path.is_dir():
        return sum(
            1 for file in path.rglob("*")
            if file.is_file()
            and file.suffix.lower() in IMAGE_EXTS
        )

    raise FileNotFoundError(path)


stats = {}

for split in ["train", "val", "test"]:
    sources = config[split]

    if isinstance(sources, str):
        sources = [sources]

    counts = [
        (source, count_images(dataset_root / source))
        for source in sources
    ]

    total = sum(count for _, count in counts)
    stats[split] = total

    print(f"\n[{split.upper()}]")

    for source, count in counts:
        ratio = count / total * 100 if total else 0

        print(
            f"{source}: "
            f"{count:,} images ({ratio:.2f}%)"
        )

    print(f"Total: {total:,}")


grand_total = sum(stats.values())

print("\n[OVERALL DATASET RATIO]")

for split, count in stats.items():
    ratio = count / grand_total * 100 if grand_total else 0

    print(
        f"{split.upper()}: "
        f"{count:,} images ({ratio:.2f}%)"
    )

print(f"\nTotal images: {grand_total:,}")