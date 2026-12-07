
from pathlib import Path
import yaml

yaml_path = Path("datasets/hand/processed/data.yaml")

with open(yaml_path, "r", encoding="utf-8") as f:
    config = yaml.safe_load(f)

root = Path(config["path"])

for split in ["train", "val", "test"]:
    print(f"\n[{split.upper()}]")

    for item in config[split]:
        path = root / item

        if path.exists():
            print(f"[OK] {path}")
        else:
            print(f"[ERROR] {path}")
