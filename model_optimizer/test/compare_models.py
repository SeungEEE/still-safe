"""Still-Safe: merge evaluate.py metrics.json and benchmark.py reports.
Requires explicit report paths; does not run inference or retrain models.
"""
import argparse
import csv
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("teacher", "student", "kd")
LABELS = {"teacher": "Teacher x", "student": "Student n", "kd": "KD Student n"}
METRICS = ("precision", "recall", "map50", "map50_95")


def resolve(value):
    return (ROOT / value).resolve()


def load(path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_reports(items):
    result = {}
    for item in items:
        role, sep, value = item.partition("=")
        if not sep or role not in ROLES or role in result or not value:
            raise ValueError(f"Expected unique ROLE=PATH: {item}")
        path = resolve(value)
        if path.is_dir():
            path = path / "metrics.json"
        result[role] = path
    if set(result) != set(ROLES):
        raise ValueError("Provide --eval for teacher, student and kd.")
    return result


def classes(value):
    if isinstance(value, list):
        return dict(enumerate(value))
    return {int(k): str(v) for k, v in value.items()}


def require_equal(a, b, description):
    if a != b:
        raise ValueError(f"Incompatible {description}: {a!r} != {b!r}")


def value01(value):
    val = float(value)
    if not math.isfinite(val) or not 0 <= val <= 1:
        raise ValueError(f"Expected finite accuracy in [0,1], got {val}")
    return val


def check_reports(evals, benches):
    warnings = []
    base_eval, base_bench = evals["teacher"], benches["teacher"]
    keys = ("dataset", "split", "imgsz", "batch", "rect")
    for role in ROLES:
        e, b = evals[role], benches[role]
        require_equal(b["role"], role, "benchmark role")
        require_equal(b["schema_version"], 1, "benchmark schema")
        require_equal(e["model"]["task"], "segment", "evaluation task")
        for key in keys:
            require_equal(e["evaluation"][key], base_eval["evaluation"][key], f"accuracy {key} ({role})")
        require_equal(e["environment"], base_eval["environment"], f"accuracy environment ({role})")
        for key in ("settings", "image_set_sha256", "image_count", "sample_count", "environment"):
            require_equal(b[key], base_bench[key], f"benchmark {key} ({role})")
        require_equal(classes(e["model"]["classes"]), classes(base_eval["model"]["classes"]), "evaluation class mapping")
        require_equal(classes(e["model"]["classes"]), classes(b["model"]["classes"]), f"benchmark class mapping ({role})")
        require_equal(e["model"]["parameters"], b["model"]["parameters"], f"checkpoint parameter count ({role})")
        if not math.isclose(float(e["model"]["size_mib"]), float(b["model"]["size_mib"]), abs_tol=1e-6, rel_tol=1e-8):
            raise ValueError(f"Checkpoint file sizes differ ({role})")
        eval_hash = e["model"].get("sha256")
        if not eval_hash:
            # Compatibility with the earlier evaluate.py, which did not store a hash.
            path = resolve(e["model"]["path"])
            if not path.is_file():
                raise ValueError(f"Cannot verify legacy evaluation checkpoint ({role}): {path}. Restore original file or regenerate evaluation with a stored SHA256.")
            eval_hash = digest(path)
            warnings.append(f"{role}: legacy metrics.json lacks evaluation-time checkpoint SHA256; checked current checkpoint bytes only.")
        require_equal(eval_hash, b["model"]["sha256"], f"checkpoint SHA256 ({role})")
        for section in ("box", "mask"):