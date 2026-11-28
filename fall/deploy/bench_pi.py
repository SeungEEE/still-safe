import os
import csv
import time
import argparse
from collections import deque
import numpy as np
import onnxruntime as ort

from configs.config import (
    BASE_DIR,
    POSE_ONNX_PATH,
    FALL_ONNX_PATH,
    IMG_SIZE,
    WINDOW_SIZE,
    NUM_FEATURES,
)
import core.preprocess as proc
from core.state_tracker import FallStateTracker

OPT_LEVELS = {
    "DISABLE": ort.GraphOptimizationLevel.ORT_DISABLE_ALL,
    "ALL": ort.GraphOptimizationLevel.ORT_ENABLE_ALL,
}


def make_session(onnx_path: str, threads: int, level: str) -> ort.InferenceSession:
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    so.inter_op_num_threads = 1
    so.graph_optimization_level = OPT_LEVELS[level]
    return ort.InferenceSession(onnx_path, so, providers=["CPUExecutionProvider"])


def bench_model(onnx_path: str, dummy_input: np.ndarray, threads: int, level: str, warmup: int, runs: int):
    sess = make_session(onnx_path, threads, level)
    in_name = sess.get_inputs()[0].name

    for _ in range(warmup):
        sess.run(None, {in_name: dummy_input})

    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        sess.run(None, {in_name: dummy_input})
        times.append((time.perf_counter() - t0) * 1000.0)

    arr = np.array(times, dtype=np.float64)
    size_kb = os.path.getsize(onnx_path) / 1024.0
    return {
        "model": os.path.basename(onnx_path),
        "threads": threads,
        "level": level,
        "size_kb": round(size_kb, 1),
        "mean_ms": round(float(arr.mean()), 2),
        "p50_ms": round(float(np.percentile(arr, 50)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "fps": round(1000.0 / float(arr.mean()), 2),
    }


def bench_e2e_stages(threads: int, level: str, warmup: int, runs: int):
    """실제 640x480 프레임 기준 E2E 구간별 병목(ms) 측정"""
    sess_yolo = make_session(POSE_ONNX_PATH, threads, level)
    sess_fall = make_session(FALL_ONNX_PATH, threads, level)
    yolo_in = sess_yolo.get_inputs()[0].name
    fall_in = sess_fall.get_inputs()[0].name

    dummy_frame = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)
    dq = deque(maxlen=WINDOW_SIZE)
    tracker = FallStateTracker()
    prev_head_y = None
    sim_ts = 0.0

    # Warm-up (버퍼 20프레임 채우기 포함)
    for _ in range(max(warmup, WINDOW_SIZE)):
        sim_ts += 0.1
        _, ratio, (padl, padt), x = proc.preprocess_frame(dummy_frame)
        raw = sess_yolo.run(None, {yolo_in: x})[0]
        feat, _, _, geom, prev_head_y = proc.postprocess_pose(raw, padl, padt, ratio, dq, prev_head_y)
        if feat is not None:
            logits = sess_fall.run(None, {fall_in: feat.astype(np.float32)})[0]
            pred_cls = int(np.argmax(logits, axis=1)[0])
        else:
            pred_cls = 0
        tracker.update(pred_cls, geom, sim_ts)

    t_pre, t_yolo, t_post, t_fall, t_trk, t_tot = [], [], [], [], [], []
    for _ in range(runs):
        sim_ts += 0.1
        t0 = time.perf_counter()
        _, ratio, (padl, padt), x = proc.preprocess_frame(dummy_frame)
        t1 = time.perf_counter()
        raw = sess_yolo.run(None, {yolo_in: x})[0]
        t2 = time.perf_counter()
        feat, _, _, geom, prev_head_y = proc.postprocess_pose(raw, padl, padt, ratio, dq, prev_head_y)
        t3 = time.perf_counter()
        if feat is not None:
            logits = sess_fall.run(None, {fall_in: feat.astype(np.float32)})[0]
            pred_cls = int(np.argmax(logits, axis=1)[0])
        else:
            pred_cls = 0
        t4 = time.perf_counter()
        tracker.update(pred_cls, geom, sim_ts)
        t5 = time.perf_counter()

        t_pre.append((t1 - t0) * 1000.0)
        t_yolo.append((t2 - t1) * 1000.0)
        t_post.append((t3 - t2) * 1000.0)
        t_fall.append((t4 - t3) * 1000.0)
        t_trk.append((t5 - t4) * 1000.0)
        t_tot.append((t5 - t0) * 1000.0)

    tot = np.array(t_tot)
    print(f"\n[E2E 파이프라인 구간별 평균 (threads={threads}, level={level}, runs={runs})]")
    print(f"  1) 전처리(letterbox) : {np.mean(t_pre):6.2f} ms")
    print(f"  2) Stage 1 (YOLO)    : {np.mean(t_yolo):6.2f} ms")
    print(f"  3) 디코딩+38D 피처   : {np.mean(t_post):6.2f} ms")
    print(f"  4) Stage 2 (ARFDNet) : {np.mean(t_fall):6.2f} ms")
    print(f"  5) 상태머신(Tracker) : {np.mean(t_trk):6.2f} ms")
    print(f"  -----------------------------------------")
    print(f"  전체 E2E 합계        : mean={tot.mean():.2f} ms | p50={np.percentile(tot, 50):.2f} ms | p95={np.percentile(tot, 95):.2f} ms | {1000.0/tot.mean():.2f} FPS")


def append_csv(csv_path: str, row: dict):
    exists = os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description="Raspberry Pi 4 ONNX 벤치마크 및 E2E 프로파일러")
    parser.add_argument("--target", choices=["yolo", "fall", "e2e"], required=True)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--level", choices=["DISABLE", "ALL"], default="ALL")
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--csv", type=str, default=os.path.join(BASE_DIR, "bench_pi_results.csv"))
    args = parser.parse_args()

    if args.target == "yolo":
        dummy = np.random.rand(1, 3, IMG_SIZE, IMG_SIZE).astype(np.float32)
        res = bench_model(POSE_ONNX_PATH, dummy, args.threads, args.level, args.warmup, args.runs)
        append_csv(args.csv, res)
        print(res)
    elif args.target == "fall":
        dummy = np.random.randn(1, NUM_FEATURES, WINDOW_SIZE).astype(np.float32)
        res = bench_model(FALL_ONNX_PATH, dummy, args.threads, args.level, args.warmup, args.runs)
        append_csv(args.csv, res)
        print(res)
    else:
        bench_e2e_stages(args.threads, args.level, args.warmup, args.runs)


if __name__ == "__main__":
    main()