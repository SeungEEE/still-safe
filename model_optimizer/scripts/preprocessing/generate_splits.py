
import json

from inspect_dataset import OUTPUT, SPLITS


# ==========================================
# 01. Generate Image Lists
# ==========================================

def generate_splits():

    report_path = OUTPUT / "conversion.json"

    if not report_path.is_file():
        raise FileNotFoundError(report_path)

    with report_path.open("r", encoding="utf-8") as f:
        report = json.load(f)

    for split in SPLITS:

        accepted = report[split]["accepted"]

        if not accepted:
            raise ValueError(f"Empty split: {split}")

        image_paths = []

        for item in accepted:

            filename = item["image"]

            image_path = OUTPUT / "images" / filename

            label_path = (
                OUTPUT / "labels" / filename
            ).with_suffix(".txt")

            if not image_path.is_file():
                raise FileNotFoundError(image_path)

            if not label_path.is_file():
                raise FileNotFoundError(label_path)

            # Preserve logical symlink path
            image_paths.append(
                f"./images/{filename}"
            )

        if len(image_paths) != len(set(image_paths)):
            raise ValueError(f"Duplicate paths: {split}")

        output_path = OUTPUT / f"{split}.txt"

        output_path.write_text(
            "\n".join(image_paths) + "\n",
            encoding="utf-8"
        )

        print(
            f"{split}.txt generated: "
            f"{len(image_paths)} images"
        )


if __name__ == "__main__":
    generate_splits()
