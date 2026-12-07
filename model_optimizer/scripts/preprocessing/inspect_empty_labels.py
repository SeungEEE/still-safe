from inspect_yolo import (
    DATASETS,
    SPLITS,
    get_images,
    get_label_path,
    read_label,
    get_dataset_args
)


def inspect_empty_labels(dataset_id):

    total = 0

    for split in SPLITS:

        images = get_images(
            DATASETS[dataset_id][split]
        )

        empty_images = []

        for image_path in images:

            label_path = get_label_path(image_path)

            if not label_path.is_file():
                continue

            if not read_label(label_path):

                empty_images.append(image_path)

        print(f"\n[{split.upper()}]")
        print("Total images:", len(images))
        print("Empty labels:", len(empty_images))

        for image_path in empty_images:

            print(image_path)

        total += len(empty_images)

    print("\nTotal empty labels:", total)


if __name__ == "__main__":

    for dataset_id in get_dataset_args(["03"]):

        inspect_empty_labels(dataset_id)