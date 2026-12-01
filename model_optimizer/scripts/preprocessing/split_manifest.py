import json
from pathlib import Path

ROOT = Path(
    "/home/erencha/still-safe/model_optimizer/"
    "datasets/hand/processed/dataset_03"
)

TARGET_FILES = [
    "conversion.json",
    "handoff.json",
    "split_manifest.json",
    "validation_report.json"
]

for filename in TARGET_FILES:

    for path in ROOT.rglob(filename):

        print("\n" + "=" * 60)
        print("FILE:", path.name)
        print("PATH:", path)
        print("=" * 60)

        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)

        print("Data type:", type(data).__name__)

        if isinstance(data, dict):

            for key, value in data.items():

                print(f"\nKey: {key}")
                print("Type:", type(value).__name__)

                if isinstance(value, list):

                    print("Count:", len(value))
                    print("Sample:", str(value[:2])[:500])

                elif isinstance(value, dict):

                    print("Subkeys:", list(value.keys())[:20])
                    print("Sample:", str(value)[:500])

                else:

                    print("Value:", str(value)[:500])

        elif isinstance(data, list):

            print("Count:", len(data))
            print("Sample:", str(data[:2])[:500])