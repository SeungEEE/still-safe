"""Still-Safe: benchmark three YOLO segmentation .pt models independently.
Run from model_optimizer or any directory; relative paths resolve from project root.
"""
import argparse
import hashlib
import json
import os
import platform
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("teacher", "student", "kd")
EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}


def resolve(value):
    return (ROOT / value).resolve()


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def save_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def role_paths(values):
    result = {}
    for item in values:
        role, sep, value = item.partition("=")
        if not sep or role not in ROLES or role in result or not value:
            raise ValueError(f"Expected unique ROLE=PATH ({', '.join(ROLES)}): {item}")
        path = resolve(value)
        if not path.is_file() or path.suffix.lower() != ".pt":
            raise ValueError(f"Expected existing .pt: {path}")
        result[role] = path
    if set(result) != set(ROLES):
        raise ValueError("Provide teacher, student and kd checkpoints.")
    return result


def summarize(values, np):
    return {"mean": float(np.mean(values)), "median": float(np.median(values)),
            "p95": float(np.percentile(values, 95)), "p99": float(np.percentile(values, 99)),
            "min": float(np.min(values)), "max": float(np.max(values)),
            "std": float(np.std(values, ddof=0))}


def cpu_name():
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.split(":", 1)[0].strip() == "model name":
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def worker(run_dir, role):
    # Each model runs in its own OS process so CUDA and RSS peaks do not carry over.
    import cv2
    import numpy as np
    import torch
    import ultralytics
    from ultralytics import YOLO
    from ultralytics.utils import DEFAULT_CFG_DICT
    try:
        import resource
    except ImportError:
        resource = None

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    cfg = manifest["settings"]
    model_path = Path(manifest["models"][role]["path"])
    if digest(model_path) != manifest["models"][role]["sha256"]:
        raise RuntimeError(f"Checkpoint changed: {model_path}")
    images = [(Path(manifest["source"]) / item["relative_path"], item["sha256"]) for item in manifest["images"]]
    torch.set_num_threads(cfg["threads"])
    torch.set_num_interop_threads(1)
    cv2.setNumThreads(cfg["threads"])
    use_cuda = cfg["device"] == "0"
    if use_cuda and not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable. Use --device cpu on a CPU-only system.")
    # Only one visible logical GPU is supported per run. Ultralytics selects device 0.
    if use_cuda:
        torch.cuda.set_device(0)
    def sync():