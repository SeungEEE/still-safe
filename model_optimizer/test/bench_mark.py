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
        if use_cuda:
            torch.cuda.synchronize(0)

    def read_image(item, check=True):
        path, expected = item
        raw = path.read_bytes()
        if check and hashlib.sha256(raw).hexdigest() != expected:
            raise RuntimeError(f"Image changed since manifest creation: {path}")
        image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"Cannot decode image: {path}")
        return image

    model = YOLO(str(model_path))
    if model.task != "segment":
        raise ValueError(f"Not an instance segmentation model: {model_path}")
    params = sum(p.numel() for p in model.model.parameters())
    options = dict(imgsz=cfg["imgsz"], batch=1, device=cfg["device"], rect=False,
                   conf=cfg["conf"], iou=cfg["iou"], max_det=cfg["max_det"],
                   retina_masks=False, verbose=False, save=False, show=False, augment=False)
    # Older Ultralytics uses half; newer releases default to no quantization.
    if "half" in DEFAULT_CFG_DICT:
        options["half"] = False
    elif "quantize" in DEFAULT_CFG_DICT:
        options["quantize"] = DEFAULT_CFG_DICT["quantize"]

    def infer(image):
        return model.predict(source=image, **options)[0]

    with torch.inference_mode():
        for i in range(cfg["warmup"]):
            result = infer(read_image(images[i % len(images)]))
            sync()
            del result
        # Confirm actual predictor precision instead of trusting an argument alone.
        predictor_backend = model.predictor.model
        if bool(getattr(predictor_backend, "fp16", False)):
            raise RuntimeError("FP16 predictor detected; this benchmark is FP32 only.")
        actual_dtype = str(next(model.model.parameters()).dtype)
        if actual_dtype != "torch.float32":
            raise RuntimeError(f"Expected FP32 model, got {actual_dtype}")
        if use_cuda:
            sync()
            torch.cuda.reset_peak_memory_stats(0)
        timings = []
        stages = {"preprocess": [], "inference": [], "postprocess": []}
        raw_samples = []
        for repeat in range(cfg["repeats"]):
            for item in images:
                # File I/O, hashing and decoding deliberately outside timer.
                image = read_image(item)
                sync()
                start = perf_counter_ns()
                result = infer(image)
                sync()
                elapsed = (perf_counter_ns() - start) / 1e6
                timings.append(elapsed)
                stage = {k: float(result.speed[k]) for k in stages}
                for k, v in stage.items():
                    stages[k].append(v)
                raw_samples.append({"repeat": repeat + 1, "image": str(item[0].relative_to(manifest["source"])),
                                    "wall_ms": elapsed, **{f"{k}_ms": v for k, v in stage.items()},
                                    "detections": len(result.boxes) if result.boxes is not None else 0})
                del result
    memory = {"cuda_peak_allocated_mib": None, "cuda_peak_reserved_mib": None, "process_peak_rss_mib": None}
    if use_cuda:
        memory.update(cuda_peak_allocated_mib=torch.cuda.max_memory_allocated(0) / 1024**2,
                      cuda_peak_reserved_mib=torch.cuda.max_memory_reserved(0) / 1024**2)
    if resource is not None and sys.platform.startswith("linux"):
        memory["process_peak_rss_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    info = {"ultralytics": ultralytics.__version__, "pytorch": str(torch.__version__),
            "cuda_version": torch.version.cuda, "device": cfg["device"],
            "hardware": torch.cuda.get_device_name(0) if use_cuda else cpu_name(),
            "platform": platform.platform(), "machine": platform.machine(), "opencv": cv2.__version__,
            "numpy": np.__version__, "torch_threads": torch.get_num_threads(), "opencv_threads": cv2.getNumThreads(),
            "dtype": actual_dtype}
    report = {"schema_version": 1, "role": role,
              "model": {**manifest["models"][role], "classes": model.names, "parameters": params,
                        "size_mib": model_path.stat().st_size / 1024**2},
              "settings": cfg, "image_set_sha256": manifest["image_set_sha256"], "image_count": len(images),
              "sample_count": len(timings), "environment": info,
              "latency_ms": summarize(timings, np),
              "stage_mean_ms": {k: float(np.mean(v)) for k, v in stages.items()},
              "sequential_fps": 1000 / float(np.mean(timings)), "memory": memory}
    out = run_dir / role
    out.mkdir(exist_ok=False)
    save_json(out / "benchmark.json", report)
    import csv
    with (out / "samples.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(raw_samples[0]))
        writer.writeheader(); writer.writerows(raw_samples)
    print(f"{role}: mean={report['latency_ms']['mean']:.2f} ms, P95={report['latency_ms']['p95']:.2f} ms, FPS={report['sequential_fps']:.2f}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", action="append", default=[], metavar="ROLE=PATH")
    p.add_argument("--source", default="test/samples", help="Directory containing benchmark images")
    p.add_argument("--device", choices=["0", "cpu"], default="0")
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--warmup", type=int, default=10)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--conf", type=float, default=0.25)
    p.add_argument("--iou", type=float, default=0.7)
    p.add_argument("--max-det", type=int, default=100)
    p.add_argument("--worker", nargs=2, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.worker:
        worker(Path(a.worker[0]), a.worker[1]); return
    if a.imgsz <= 0 or a.imgsz % 32 or min(a.warmup, a.repeats, a.threads, a.max_det) < 1:
        p.error("imgsz must be a positive multiple of 32; other counts must be positive")
    if not 0 <= a.conf <= 1 or not 0 <= a.iou <= 1:
        p.error("conf and iou must be between 0 and 1")
    models = role_paths(a.model)
    source = resolve(a.source)
    if not source.is_dir():
        raise FileNotFoundError(source)
    images = [{"relative_path": x.relative_to(source).as_posix(), "sha256": digest(x)}
              for x in sorted(source.rglob("*")) if x.is_file() and x.suffix.lower() in EXTS]
    if not images:
        raise ValueError("No benchmark images found")
    image_hash = hashlib.sha256(json.dumps(images, sort_keys=True).encode()).hexdigest()
    cfg = {"device": a.device, "imgsz": a.imgsz, "batch": 1, "rect": False, "precision": "fp32",
           "warmup": a.warmup, "repeats": a.repeats, "threads": a.threads, "conf": a.conf, "iou": a.iou,
           "max_det": a.max_det, "retina_masks": False, "timing_scope": "predict_wall_excluding_decode_and_render"}
    run_dir = ROOT / "results/hand/benchmark" / ("run_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f"))
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = {"source": str(source), "images": images, "image_set_sha256": image_hash, "settings": cfg,
                "models": {k: {"path": str(v), "sha256": digest(v)} for k, v in models.items()}}
    save_json(run_dir / "manifest.json", manifest)
    print(f"Benchmark run: {run_dir}\nImages: {len(images)}; samples/model: {len(images)*a.repeats}", flush=True)
    env = dict(os.environ)
    env["OMP_NUM_THREADS"] = str(a.threads)
    env["MKL_NUM_THREADS"] = str(a.threads)
    if a.device == "0":
        # Pin GPU 0 consistently for this single-GPU benchmark.
        env["CUDA_VISIBLE_DEVICES"] = "0"
    for role in ROLES:
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", str(run_dir), role], env=env, check=True)
    print(f"Completed: {run_dir}", flush=True)


if __name__ == "__main__":
    main()