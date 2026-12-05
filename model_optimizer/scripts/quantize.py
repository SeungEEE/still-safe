# ==================================================
# Still-Safe | IMX500 Hand Segmentation Quantization
# ==================================================
# Quantizes the distilled YOLO11n-seg model for IMX500.
# Includes runtime diagnostics and environment validation.

import argparse
import os
import sys
import time
import platform
import traceback

from pathlib import Path
from importlib.metadata import version, PackageNotFoundError

import yaml
import torch
import ultralytics

from ultralytics import YOLO
from ultralytics.engine import exporter

if __package__:
    from .imx_calibration import disk_backed_calibration
else:
    from imx_calibration import disk_backed_calibration


# ==================================================
# Project Root
# ==================================================

ROOT = Path(__file__).resolve().parents[1]


# ==================================================
# Argument Parser
# ==================================================

def parse_args():
    parser = argparse.ArgumentParser(
        description="IMX500 INT8 Quantization"
    )

    parser.add_argument(
        "--config",
        type=str,
        default="configs/hand/quantization.yaml",
        help="Path to quantization configuration"
    )

    parser.add_argument(
        "--device",
        metavar="INDEX",
        help="Visible CUDA GPU to use, e.g. 0 or cuda:1 (overrides the YAML device)"
    )

    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run with 10 percent of calibration data"
    )

    return parser.parse_args()


# ==================================================
# Configuration
# ==================================================

def load_config(config_path):
    config_path = ROOT / config_path

    if not config_path.is_file():
        raise FileNotFoundError(
            f"Config not found: {config_path}"
        )

    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if not isinstance(config, dict):
        raise ValueError("Invalid YAML configuration")

    return config


# ==================================================
# Environment Check
# ==================================================

def check_environment(config):
    print("\n===== System Environment =====")

    print("OS:", platform.system())
    print("Python:", sys.version)
    print("Executable:", sys.executable)
    print("Virtual Environment:", sys.prefix)

    print("\n===== Library Environment =====")

    print("PyTorch:", torch.__version__)
    print("Ultralytics:", ultralytics.__version__)
    print("Ultralytics Path:", ultralytics.__file__)
    print("Exporter Path:", exporter.__file__)

    print("\n===== Python Compatibility =====")

    min_python = getattr(
        exporter,
        "IS_PYTHON_MINIMUM_3_10",
        sys.version_info >= (3, 10)
    )

    max_python = getattr(
        exporter,
        "IS_PYTHON_MINIMUM_3_13",
        sys.version_info >= (3, 13)
    )

    print("Python >= 3.10:", min_python)
    print("Python >= 3.13:", max_python)

    if not min_python or max_python:
        raise RuntimeError(
            "IMX export requires Python >= 3.10 and < 3.13"
        )

    if platform.system() != "Linux":
        raise RuntimeError("IMX export requires Linux")

    print("Python Compatibility: PASS")

    print("\n===== CUDA Environment =====")

    print("CUDA Version:", torch.version.cuda)
    requested = str(config.get("device", 0)).strip().lower()
    print("Requested Device:", requested)
    print(
        "CUDA_VISIBLE_DEVICES:",
        os.environ.get("CUDA_VISIBLE_DEVICES", "Not set")
    )

    index = "0" if requested == "cuda" else requested.removeprefix("cuda:")
    if not index.isascii() or not index.isdecimal():
        raise ValueError(f"Expected a single CUDA GPU index (e.g. 0 or cuda:1), got {requested!r}")

    if torch.version.cuda is None:
        raise RuntimeError(
            f"PyTorch {torch.__version__} in {sys.executable} has no CUDA support. "
            "Install a CUDA-enabled PyTorch build compatible with IMX export in this environment."
        )
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable. Check the NVIDIA driver and CUDA_VISIBLE_DEVICES.")

    device = int(index)
    count = torch.cuda.device_count()
    if device >= count:
        raise ValueError(f"Requested cuda:{device}, but only {count} CUDA device(s) are visible.")

    torch.cuda.set_device(device)
    config["device"] = device
    props = torch.cuda.get_device_properties(device)
    print(f"Selected GPU: cuda:{device} ({props.name}, {props.total_memory / 1024**3:.2f} GiB)")

    print("\n===== Quantization Dependencies =====")

    packages = [
        "onnx",
        "onnxruntime",
        "onnxslim",
        "imx500-converter",
        "model-compression-toolkit",
        "edge-mdt-cl",
        "edge-mdt-tpc",
        "pydantic",
        "pulp",
    ]

    for package in packages:
        try:
            print(f"{package}: {version(package)}")

        except PackageNotFoundError:
            print(f"{package}: NOT INSTALLED")


# ==================================================
# File Validation
# ==================================================

def validate_paths(config):
    print("\n===== File Validation =====")

    model_path = (ROOT / config.pop("model")).resolve()
    data_path = (ROOT / config["data"]).resolve()

    if not model_path.is_file():
        raise FileNotFoundError(
            f"Model not found: {model_path}"
        )

    if not data_path.is_file():
        raise FileNotFoundError(
            f"Calibration YAML not found: {data_path}"
        )

    config["data"] = str(data_path)

    print("Model:", model_path)
    print("Calibration YAML:", data_path)

    return model_path


# ==================================================
# Quantization
# ==================================================

def quantize(model_path, config):
    print("\n===== Model Loading =====")

    model = YOLO(str(model_path))

    print("Model:", model_path.name)
    print("Task:", model.task)
    print("Classes:", model.names)

    if model.task != "segment":
        raise ValueError(
            f"Expected segmentation model, got {model.task}"
        )

    print("\n===== Export Configuration =====")

    for key, value in config.items():
        print(f"{key}: {value}")

    print("\n===== Runtime Debug =====")

    print("Python:", sys.version)
    print("Executable:", sys.executable)

    print(
        "Python >= 3.10:",
        getattr(
            exporter,
            "IS_PYTHON_MINIMUM_3_10",
            sys.version_info >= (3, 10)
        )
    )

    print(
        "Python >= 3.13:",
        getattr(
            exporter,
            "IS_PYTHON_MINIMUM_3_13",
            sys.version_info >= (3, 13)
        )
    )

    sys.stdout.flush()

    print("\n===== IMX500 Quantization Started =====")

    start_time = time.perf_counter()

    if config.get("format") == "imx":
        with disk_backed_calibration(ROOT):
            result = model.export(**config)
    else:
        result = model.export(**config)

    elapsed = time.perf_counter() - start_time

    print("\n===== Quantization Completed =====")

    print("Output:", result)
    print(f"Elapsed Time: {elapsed:.2f} seconds")
    print(f"Elapsed Time: {elapsed / 60:.2f} minutes")

    return result


# ==================================================
# Main
# ==================================================

def main():
    args = parse_args()

    config = load_config(args.config)

    if args.device is not None:
        config["device"] = args.device

    if args.smoke:
        print("\n===== SMOKE TEST MODE =====")
        config["fraction"] = 0.1

    check_environment(config)

    model_path = validate_paths(config)

    quantize(model_path, config)


# ==================================================
# Entry Point
# ==================================================

if __name__ == "__main__":
    try:
        main()

    except KeyboardInterrupt:
        print("\nQuantization interrupted by user.")
        sys.exit(130)

    except Exception as error:
        print("\n===== Quantization Failed =====")
        print("Error Type:", type(error).__name__)
        print("Error:", error)

        traceback.print_exc()

        sys.exit(1)
