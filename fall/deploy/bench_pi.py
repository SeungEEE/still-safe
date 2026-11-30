import os
import csv
import json
import time
import argparse
from collections import deque, defaultdict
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


def make_session(
    onnx_path: str,
    threads: int = 2,
    level: str = "ALL",
    profile: bool = False,
) -> ort.InferenceSession:
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    so.inter_op_num_threads = 1
    so.graph_optimization_level = OPT_LEVELS[level]
    if profile:
        so.enable_profiling = True
    return ort.InferenceSession(onnx_path, so, providers=["CPUExecutionProvider"])


def bench_model(
    onnx_path: str,
    dummy_input: np.ndarray,
    threads: int,
    level: str,
    warmup: int,
    runs: int,
    mode: str = "single",
) -> dict:
    sess = make_session(onnx_path, threads=threads, level=level, profile=False)
    in_name = sess.get_inputs()[0].name
    batch_size = int(dummy_input.shape[0])

    for _ in range(warmup):
        sess.run(None, {in_name: dummy_input})

    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        sess.run(None, {in_name: dummy_input})
        times.append((time.perf_counter() - t0) * 1000.0)

    arr = np.array(times, dtype=np.float64)
    mean_ms = float(arr.mean())
    size_kb = round(os.path.getsize(onnx_path) / 1024.0, 1)

    return {
        "mode": mode,
        "model": os.path.basename(onnx_path),
        "batch": batch_size,
        "threads": threads,
        "level": level,
        "size_kb": size_kb,
        "mean_ms": round(mean_ms, 2),
        "p50_ms": round(float(np.percentile(arr, 50)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "fps": round(1000.0 / mean_ms, 2),
        "imgs_per_s": round((1000.0 / mean_ms) * batch_size, 2),
    }


def bench_e2e_stages(threads: int, level: str, warmup: int, runs: int, csv_path: str | None = None):
    """실제 640x480 프레임 기준 E2E 구간별 병목(ms) 측정"""
    sess_yolo = make_session(POSE_ONNX_PATH, threads=threads, level=level, profile=False)
    sess_fall = make_session(FALL_ONNX_PATH, threads=threads, level=level, profile=False)
    yolo_in = sess_yolo.get_inputs()[0].name
    fall_in = sess_fall.get_inputs()[0].name

    dummy_frame = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)
    dq = deque(maxlen=WINDOW_SIZE)
    tracker = FallStateTracker()
    prev_head_y = None
    sim_ts = 0.0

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

    tot = np.array(t_tot, dtype=np.float64)
    mean_ms = float(tot.mean())
    p50_ms = float(np.percentile(tot, 50))
    p95_ms = float(np.percentile(tot, 95))
    fps = 1000.0 / mean_ms

    print(f"\n[E2E 파이프라인 구간별 평균 (threads={threads}, level={level}, runs={runs})]")
    print(f"  1) 전처리(letterbox) : {np.mean(t_pre):6.2f} ms")
    print(f"  2) Stage 1 (YOLO)    : {np.mean(t_yolo):6.2f} ms")
    print(f"  3) 디코딩+38D 피처   : {np.mean(t_post):6.2f} ms")
    print(f"  4) Stage 2 (ARFDNet) : {np.mean(t_fall):6.2f} ms")
    print(f"  5) 상태머신(Tracker) : {np.mean(t_trk):6.2f} ms")
    print(f"  -----------------------------------------")
    print(f"  전체 E2E 합계        : mean={mean_ms:.2f} ms | p50={p50_ms:.2f} ms | p95={p95_ms:.2f} ms | {fps:.2f} FPS")

    if csv_path:
        append_csv(csv_path, {
            "mode": "e2e",
            "model": "e2e_pipeline",
            "batch": 1,
            "threads": threads,
            "level": level,
            "size_kb": round((os.path.getsize(POSE_ONNX_PATH) + os.path.getsize(FALL_ONNX_PATH)) / 1024.0, 1),
            "mean_ms": round(mean_ms, 2),
            "p50_ms": round(p50_ms, 2),
            "p95_ms": round(p95_ms, 2),
            "fps": round(fps, 2),
            "imgs_per_s": round(fps, 2),
        })


def profile_model(onnx_path: str, dummy_input: np.ndarray, threads: int, level: str, warmup: int, runs: int, top_k: int = 5):
    """enable_profiling으로 연산(op_name)별 커널 시간 Top-K 집계"""
    sess = make_session(onnx_path, threads=threads, level=level, profile=True)
    in_name = sess.get_inputs()[0].name

    for _ in range(warmup):
        sess.run(None, {in_name: dummy_input})

    prof_times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        sess.run(None, {in_name: dummy_input})
        prof_times.append((time.perf_counter() - t0) * 1000.0)

    prof_file = sess.end_profiling()
    op_dur_ms = defaultdict(float)
    total_kernel_ms = 0.0

    try:
        with open(prof_file, "r", encoding="utf-8") as f:
            events = json.load(f)
        for ev in events:
            if ev.get("cat") == "Node":
                dur_ms = float(ev.get("dur", 0.0)) / 1000.0
                op_name = ev.get("args", {}).get("op_name") or ev.get("name", "unknown")
                op_dur_ms[op_name] += dur_ms
                total_kernel_ms += dur_ms
    finally:
        if os.path.exists(prof_file):
            os.remove(prof_file)

    ranked = sorted(op_dur_ms.items(), key=lambda item: item[1], reverse=True)
    print(f"\n[연산 프로파일링 Top-{top_k}] {os.path.basename(onnx_path)} (threads={threads}, level={level}, runs={runs})")
    print(f"  - 프로필 활성 루프 평균 : {np.mean(prof_times):.2f} ms (참고용: 프로필 로깅 오버헤드 포함)")
    print(f"  - 노드 커널 누적 합계  : {total_kernel_ms:.2f} ms")
    for rank, (op_name, dur) in enumerate(ranked[:top_k], start=1):
        share = (dur / total_kernel_ms * 100.0) if total_kernel_ms > 0 else 0.0
        print(f"    {rank}. {op_name:<16s} : {dur:7.2f} ms ({share:5.1f}%)")


def run_sweep(threads_list: list[int], levels: list[str], warmup: int, runs: int, csv_path: str):
    """스레드 × 최적화 레벨 조합 일괄 측정"""
    dummy_yolo = np.random.rand(1, 3, IMG_SIZE, IMG_SIZE).astype(np.float32)
    dummy_fall = np.random.randn(1, NUM_FEATURES, WINDOW_SIZE).astype(np.float32)

    print(f"\n[Sweep 시작] levels={levels}, threads={threads_list}, warmup={warmup}, runs={runs}")
    for lv in levels:
        for th in threads_list:
            r_yolo = bench_model(POSE_ONNX_PATH, dummy_yolo, th, lv, warmup, runs, mode="sweep")
            r_fall = bench_model(FALL_ONNX_PATH, dummy_fall, th, lv, warmup, runs, mode="sweep")
            append_csv(csv_path, r_yolo)
            append_csv(csv_path, r_fall)
            print(
                f"  lv={lv:<7s} th={th} | "
                f"YOLO mean={r_yolo['mean_ms']:6.2f}ms p95={r_yolo['p95_ms']:6.2f}ms ({r_yolo['fps']:5.1f} FPS) | "
                f"FALL mean={r_fall['mean_ms']:5.2f}ms p95={r_fall['p95_ms']:5.2f}ms"
            )
    print(f"[Sweep 완료] 결과 저장 -> {csv_path}")


def run_batch_bench(batches: list[int], threads: int, level: str, warmup: int, runs: int, csv_path: str):
    """배치 크기별 latency vs imgs/s 처리량 측정 (실시간 단일 스트림은 batch=1 기준)"""
    print(f"\n[Batch 벤치마크 시작] batches={batches}, threads={threads}, level={level}, runs={runs}")
    sess_y_tmp = make_session(POSE_ONNX_PATH, threads, level, profile=False)
    y_b_dim = sess_y_tmp.get_inputs()[0].shape[0]

    for b in batches:
        dummy_fall = np.random.randn(b, NUM_FEATURES, WINDOW_SIZE).astype(np.float32)
        r_fall = bench_model(FALL_ONNX_PATH, dummy_fall, threads, level, warmup, runs, mode="batch")
        append_csv(csv_path, r_fall)

        if isinstance(y_b_dim, int) and y_b_dim != b:
            print(f"  batch={b:2d} | YOLO 고정배치({y_b_dim}) 스킵 | FALL lat={r_fall['mean_ms']:5.2f}ms -> {r_fall['imgs_per_s']:7.1f} seq/s")
            continue

        dummy_yolo = np.random.rand(b, 3, IMG_SIZE, IMG_SIZE).astype(np.float32)
        r_yolo = bench_model(POSE_ONNX_PATH, dummy_yolo, threads, level, warmup, runs, mode="batch")
        append_csv(csv_path, r_yolo)
        print(
            f"  batch={b:2d} | "
            f"YOLO lat={r_yolo['mean_ms']:6.2f}ms (p95={r_yolo['p95_ms']:6.2f}ms) -> {r_yolo['imgs_per_s']:6.1f} img/s | "
            f"FALL lat={r_fall['mean_ms']:5.2f}ms -> {r_fall['imgs_per_s']:7.1f} seq/s"
        )
    print(f"[Batch 완료] 결과 저장 -> {csv_path}")


def save_plots(csv_path: str, out_png: str):
    """CSV 결과 기반 요약 차트 생성 (matplotlib 설치 시 동작)"""
    if not os.path.exists(csv_path):
        print(f"[Plot 건너뜀] CSV 파일이 없습니다: {csv_path}")
        return
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        print("[Plot 건너뜀] matplotlib가 설치되어 있지 않습니다. (`pip install matplotlib`)")
        return

    rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(r)

    sweep_yolo = [r for r in rows if r.get("mode") == "sweep" and r.get("model") == os.path.basename(POSE_ONNX_PATH)]
    batch_yolo = [r for r in rows if r.get("mode") == "batch" and r.get("model") == os.path.basename(POSE_ONNX_PATH)]

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))

    if sweep_yolo:
        labels = [f"{r['level'][:3]}-t{r['threads']}" for r in sweep_yolo]
        p95_vals = [float(r["p95_ms"]) for r in sweep_yolo]
        axes[0].bar(labels, p95_vals)
        axes[0].set_title("YOLO p95 Latency by Level & Threads")
        axes[0].set_ylabel("p95 (ms)")
        axes[0].tick_params(axis="x", rotation=30)
        axes[0].grid(axis="y", alpha=0.3)
    else:
        axes[0].set_title("No YOLO sweep data yet")

    if batch_yolo:
        b_vals = [int(r["batch"]) for r in batch_yolo]
        lat_vals = [float(r["mean_ms"]) for r in batch_yolo]
        thr_vals = [float(r["imgs_per_s"]) for r in batch_yolo]
        ax_lat = axes[1]
        ax_thr = ax_lat.twinx()
        ax_lat.plot(b_vals, lat_vals, marker="o", label="mean_ms")
        ax_thr.plot(b_vals, thr_vals, marker="s", linestyle="--", label="imgs/s")
        ax_lat.set_title("YOLO Batch: Latency vs Throughput")
        ax_lat.set_xlabel("batch size")
        ax_lat.set_ylabel("mean latency (ms)")
        ax_thr.set_ylabel("throughput (imgs/s)")
        ax_lat.grid(alpha=0.3)
    else:
        axes[1].set_title("No YOLO batch data yet")

    plt.tight_layout()
    plt.savefig(out_png, dpi=150)
    plt.close(fig)
    print(f"[Plot 저장 완료] -> {out_png}")


def append_csv(csv_path: str, row: dict):
    exists = os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description="ONNX 벤치마크·프로파일링·스윕 도구")
    parser.add_argument("--target", choices=["yolo", "fall", "e2e", "sweep", "profile", "batch"], required=True)
    parser.add_argument("--model", choices=["yolo", "fall"], default="yolo", help="profile 모드 대상 모델")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--threads-list", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--level", choices=["DISABLE", "ALL"], default="ALL")
    parser.add_argument("--levels", choices=["DISABLE", "ALL"], nargs="+", default=["DISABLE", "ALL"])
    parser.add_argument("--batches", type=int, nargs="+", default=[1, 4, 8])
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--csv", type=str, default=os.path.join(BASE_DIR, "bench_pi_results.csv"))
    parser.add_argument("--plot", action="store_true", help="측정 후 요약 그래프 PNG 저장")
    parser.add_argument("--out-png", type=str, default=os.path.join(BASE_DIR, "bench_summary.png"))
    args = parser.parse_args()

    if args.target == "yolo":
        dummy = np.random.rand(1, 3, IMG_SIZE, IMG_SIZE).astype(np.float32)
        res = bench_model(POSE_ONNX_PATH, dummy, args.threads, args.level, args.warmup, args.runs, mode="single")
        append_csv(args.csv, res)
        print(res)
    elif args.target == "fall":
        dummy = np.random.randn(1, NUM_FEATURES, WINDOW_SIZE).astype(np.float32)
        res = bench_model(FALL_ONNX_PATH, dummy, args.threads, args.level, args.warmup, args.runs, mode="single")
        append_csv(args.csv, res)
        print(res)
    elif args.target == "e2e":
        bench_e2e_stages(args.threads, args.level, args.warmup, args.runs, csv_path=args.csv)
    elif args.target == "sweep":
        run_sweep(args.threads_list, args.levels, args.warmup, args.runs, args.csv)
    elif args.target == "profile":
        if args.model == "yolo":
            dummy = np.random.rand(1, 3, IMG_SIZE, IMG_SIZE).astype(np.float32)
            profile_model(POSE_ONNX_PATH, dummy, args.threads, args.level, args.warmup, args.runs, top_k=args.top_k)
        else:
            dummy = np.random.randn(1, NUM_FEATURES, WINDOW_SIZE).astype(np.float32)
            profile_model(FALL_ONNX_PATH, dummy, args.threads, args.level, args.warmup, args.runs, top_k=args.top_k)
    elif args.target == "batch":
        run_batch_bench(args.batches, args.threads, args.level, args.warmup, args.runs, args.csv)

    if args.plot:
        save_plots(args.csv, args.out_png)


if __name__ == "__main__":
    main()