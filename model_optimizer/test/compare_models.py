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
            for key in METRICS:
                value01(e[section][key])
        if not math.isfinite(b["latency_ms"]["mean"]) or b["latency_ms"]["mean"] <= 0:
            raise ValueError(f"Invalid latency ({role})")
        if b["sample_count"] < 100:
            warnings.append(f"{role}: fewer than 100 samples; P99 is unstable.")
    # Old evaluate.py did not capture split contents or all evaluator defaults.
    warnings.append("Accuracy reports match dataset YAML path, not a frozen hash of all image/label contents. Keep dataset and evaluator defaults unchanged.")
    if base_eval["evaluation"]["split"] != "test":
        warnings.append("Accuracy split is not test; report is not a final independent test comparison.")
    if base_eval["evaluation"]["imgsz"] != base_bench["settings"]["imgsz"]:
        warnings.append("Accuracy and speed use different nominal input sizes; interpret them separately.")
    if base_eval["evaluation"]["rect"] != base_bench["settings"]["rect"]:
        warnings.append("Accuracy uses different rect padding from benchmark; their latency numbers must not be mixed.")
    warnings.append("KD vs original Student includes the effect of extra training; it is not isolated causal KD gain without a matched fine-tuning control.")
    return warnings


def make_rows(evals, benches):
    rows = []
    for role in ROLES:
        e, b = evals[role], benches[role]
        row = {"role": role, "model": LABELS[role]}
        for section in ("box", "mask"):
            for key in METRICS:
                row[f"{section}_{key}_pct"] = 100 * value01(e[section][key])
        for key in ("mean", "median", "p95", "p99", "min", "max", "std"):
            row[f"latency_{key}_ms"] = float(b["latency_ms"][key])
        row.update(fps=float(b["sequential_fps"]), parameters=int(b["model"]["parameters"]),
                   size_mib=float(b["model"]["size_mib"]), samples=int(b["sample_count"]),
                   **b["memory"])
        rows.append(row)
    return rows


def improvement(before, after):
    out = {f"{k.removesuffix('_pct')}_delta_pp": after[k] - before[k]
           for k in before if k.endswith("_pct")}
    for metric in ("latency_mean_ms", "latency_p95_ms", "latency_p99_ms", "parameters", "size_mib"):
        out[f"{metric}_reduction_pct"] = (1 - after[metric] / before[metric]) * 100 if before[metric] > 0 else None
    out["speedup_x"] = before["latency_mean_ms"] / after["latency_mean_ms"]
    out["fps_change_pct"] = (after["fps"] / before["fps"] - 1) * 100
    return out


def plot(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    names = [r["model"] for r in rows]
    x = np.arange(len(rows))
    def chart(filename, specs, ylabel, title, ylim=None):
        fig, ax = plt.subplots(figsize=(9, 5), layout="constrained")
        w = 0.8 / len(specs)
        for i, (key, label) in enumerate(specs):
            bars = ax.bar(x + (i - (len(specs)-1)/2)*w, [r[key] for r in rows], w, label=label)
            ax.bar_label(bars, fmt="%.2f", padding=3, fontsize=8)
        ax.set_xticks(x, names)
        ax.set_ylabel(ylabel); ax.set_title(title)
        if ylim:
            ax.set_ylim(*ylim)
        else:
            ax.margins(y=0.18)
        ax.grid(axis="y", alpha=.2); ax.set_axisbelow(True)
        if len(specs)>1:
            ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=len(specs), frameon=False)
        fig.savefig(out / filename, dpi=180); plt.close(fig)
    chart("mask_accuracy.png", [("mask_precision_pct", "Precision"), ("mask_recall_pct", "Recall"), ("mask_map50_95_pct", "mAP50-95")], "%", "Mask accuracy (higher is better)", (0, 110))
    chart("box_accuracy.png", [("box_precision_pct", "Precision"), ("box_recall_pct", "Recall"), ("box_map50_95_pct", "mAP50-95")], "%", "Box accuracy (higher is better)", (0, 110))
    chart("latency.png", [("latency_mean_ms", "Mean"), ("latency_p95_ms", "P95"), ("latency_p99_ms", "P99")], "ms", "Predict wall latency (lower is better)")
    chart("fps.png", [("fps", "Sequential FPS")], "frames/s", "Sequential throughput (higher is better)")
    chart("model_size.png", [("size_mib", "Checkpoint size")], "MiB", "Checkpoint size (lower is smaller)")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--eval", action="append", required=True, metavar="ROLE=METRICS_JSON_OR_DIR")
    p.add_argument("--bench-dir", required=True, help="One benchmark run directory containing all three roles")
    p.add_argument("--no-plots", action="store_true")
    a = p.parse_args()
    eval_paths = parse_reports(a.eval)
    bench_dir = resolve(a.bench_dir)
    evals = {r: load(eval_paths[r]) for r in ROLES}
    benches = {r: load(bench_dir / r / "benchmark.json") for r in ROLES}
    warnings = check_reports(evals, benches)
    rows = make_rows(evals, benches)
    teacher, student, kd = rows
    deltas = {"kd_vs_student": improvement(student, kd), "kd_vs_teacher": improvement(teacher, kd)}
    out = ROOT / "results/hand/comparison" / ("run_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f"))
    out.mkdir(parents=True, exist_ok=False)
    with (out / "comparison.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    report = {"schema_version": 1, "models": rows, "deltas": deltas, "warnings": warnings,
              "accuracy_settings": evals["teacher"]["evaluation"], "accuracy_environment": evals["teacher"]["environment"],
              "benchmark_settings": benches["teacher"]["settings"], "benchmark_environment": benches["teacher"]["environment"],
              "image_set_sha256": benches["teacher"]["image_set_sha256"],
              "evaluation_reports": {k: str(v) for k,v in eval_paths.items()}, "benchmark_run": str(bench_dir)}
    (out / "comparison.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    if not a.no_plots:
        plot(rows, out)
    print(f"{'Model':<17} {'Mask mAP':>10} {'Recall':>9} {'Mean ms':>9} {'P95 ms':>9} {'FPS':>8} {'MiB':>9}")
    for r in rows:
        print(f"{r['model']:<17} {r['mask_map50_95_pct']:>9.2f}% {r['mask_recall_pct']:>8.2f}% {r['latency_mean_ms']:>9.2f} {r['latency_p95_ms']:>9.2f} {r['fps']:>8.2f} {r['size_mib']:>9.2f}")
    d = deltas["kd_vs_student"]
    print(f"\nKD vs original Student: Mask mAP50-95 {d['mask_map50_95_delta_pp']:+.2f} pp; Mask Recall {d['mask_recall_delta_pp']:+.2f} pp; mean latency reduction {d['latency_mean_ms_reduction_pct']:+.2f}%")
    print(f"KD vs Teacher: speedup {deltas['kd_vs_teacher']['speedup_x']:.2f}x")
    for warning in warnings:
        print("[NOTE]", warning)
    print("Results:", out)


if __name__ == "__main__":
    main()
