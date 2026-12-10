"""
deploy/bench_pi.py
------------------
[역할]
Raspberry Pi 4 및 PC CPU 환경에서 Stage 1(YOLO Pose ONNX)과 Stage 2(낙상 분류 ONNX)의
단독 지연시간, 스레드×그래프 최적화 스윕, 배치 처리량, E2E 파이프라인 구간별 병목(ms),
그리고 ONNX Runtime 연산자(op_name) Top-K 커널 프로파일링을 측정하고 CSV/차트로 기록합니다.
"""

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
from core.multi_tracker import MultiPersonFallManager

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
    """
    지정된 스레드 수와 그래프 최적화 레벨로 CPU ONNX Runtime 추론 세션을 생성합니다.

    - 입력 (Input):
      * onnx_path : str  — ONNX 모델 파일 경로
      * threads   : int  — 연산자 내부 병렬 스레드 수 (`intra_op_num_threads`, Pi 4 최적=2)
      * level     : str  — `"DISABLE"`(최적화 비활성) 또는 `"ALL"`(Conv+BN Folding 등 전체 최적화)
      * profile   : bool — True이면 연산자별 커널 프로파일링 JSON 기록 활성화
    - 처리 역할: `inter_op_num_threads=1`로 고정해 단일 추론 스트림에서 스레드 스위칭 경합을 제거하고 세션 반환
    - 출력 (Output): ort.InferenceSession
    """
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    # 순차 실행 그래프이므로 inter_op을 1로 고정해 불필요한 스레드 풀 생성·컨텍스트 스위치 오버헤드 방지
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
    """
    단일 ONNX 모델의 워밍업 후 반복 추론 지연시간(mean/p50/p95)과 처리량(FPS, imgs/s)을 측정합니다.

    - 입력 (Input):
      * onnx_path   : str — 벤치마크 대상 ONNX 모델 경로
      * dummy_input : np.ndarray — YOLO `(B, 3, 320, 320)` 또는 Stage 2 `(B, 38, 20)` float32 더미 텐서
      * threads     : int — intra-op 스레드 수
      * level       : str — 그래프 최적화 레벨 (`"DISABLE"` | `"ALL"`)
      * warmup      : int — 초기 메모리 할당·캐시 워밍업용 제외 횟수
      * runs        : int — 본 측정 반복 횟수
      * mode        : str — CSV 기록용 모드 태그 (`"single"` | `"sweep"` | `"batch"`)
    - 처리 역할: `warmup`회 사전 실행 후 `runs`회 `time.perf_counter()` 측정 및 분위수(p50, p95) 집계
    - 출력 (Output): dict — CSV 스키마와 1:1 대응하는 벤치마크 결과 레코드
    """
    sess = make_session(onnx_path, threads=threads, level=level, profile=False)
    in_name = sess.get_inputs()[0].name
    batch_size = int(dummy_input.shape[0])

    # [측정 왜곡 방지] 첫 수 회 실행에 포함되는 메모리 아레나 초기화·캐시 미스 지연을 본 측정에서 배제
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
    """
    실제 640x480 카메라 프레임 기준 전체 E2E 파이프라인의 4개 구간별 병목(ms)과 종합 FPS를 측정합니다.

    - 입력 (Input):
      * threads  : int — ORT intra-op 스레드 수
      * level    : str — 그래프 최적화 레벨 (`"DISABLE"` | `"ALL"`)
      * warmup   : int — 워밍업 반복 횟수 (최소 `WINDOW_SIZE=20`회 보장)
      * runs     : int — 본 측정 반복 횟수
      * csv_path : str | None — 지정 시 `mode="e2e"` 행을 CSV에 추가 저장
    - 처리 역할:
      랜덤 640x480x3 uint8 프레임에 대해
      `[1) 전처리(letterbox) -> 2) Stage 1 YOLO -> 3) 디코딩+NMS -> 4) 38D피처+Stage 2+다중트래커]`
      각 구간의 평균 소요 시간과 전체 E2E mean/p50/p95/FPS를 출력·기록합니다.
    - 출력 (Output): None (콘솔 요약 출력 및 선택적 CSV 행 추가)
    """
    sess_yolo = make_session(POSE_ONNX_PATH, threads=threads, level=level, profile=False)
    sess_fall = make_session(FALL_ONNX_PATH, threads=threads, level=level, profile=False)
    yolo_in = sess_yolo.get_inputs()[0].name
    fall_in = sess_fall.get_inputs()[0].name

    dummy_frame = np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)
    manager = MultiPersonFallManager(
        sess_fall=sess_fall,
        fall_in_name=fall_in,
        feature_fn=proc.extract_person_step,
    )
    sim_ts = 0.0

    # [워밍업 가드] 최소 WINDOW_SIZE(20)회 이상 사전 실행해 시계열 버퍼·세션 모두 정상 가동 상태 도달 보장
    for _ in range(max(warmup, WINDOW_SIZE)):
        sim_ts += 0.1
        _, ratio, (padl, padt), x = proc.preprocess_frame(dummy_frame)
        raw = sess_yolo.run(None, {yolo_in: x})[0]
        boxes, scores, kpts_all = proc.decode_all_people(raw, padl, padt, ratio)
        manager.update(boxes, scores, kpts_all, dummy_frame.shape[:2], sim_ts)

    t_pre, t_yolo, t_dec, t_trk, t_tot = [], [], [], [], []
    for _ in range(runs):
        sim_ts += 0.1
        t0 = time.perf_counter()
        # 구간 1: (480, 640, 3) -> letterbox -> (1, 3, 320, 320) float32
        _, ratio, (padl, padt), x = proc.preprocess_frame(dummy_frame)
        t1 = time.perf_counter()
        # 구간 2: Stage 1 YOLO Pose ONNX 추론 -> (1, 56, 2100)
        raw = sess_yolo.run(None, {yolo_in: x})[0]
        t2 = time.perf_counter()
        # 구간 3: 디코딩 + 2단계 IoU/IoS NMS + 원본 해상도 역변환
        boxes, scores, kpts_all = proc.decode_all_people(raw, padl, padt, ratio)
        t3 = time.perf_counter()
        # 구간 4: 다중 트랙 매칭 + 38D 피처 + Stage 2 ST-GCN + 상태 머신 갱신
        manager.update(boxes, scores, kpts_all, dummy_frame.shape[:2], sim_ts)
        t4 = time.perf_counter()

        t_pre.append((t1 - t0) * 1000.0)
        t_yolo.append((t2 - t1) * 1000.0)
        t_dec.append((t3 - t2) * 1000.0)
        t_trk.append((t4 - t3) * 1000.0)
        t_tot.append((t4 - t0) * 1000.0)

    tot = np.array(t_tot, dtype=np.float64)
    mean_ms = float(tot.mean())
    p50_ms = float(np.percentile(tot, 50))
    p95_ms = float(np.percentile(tot, 95))
    fps = 1000.0 / mean_ms

    print(f"\n[E2E 파이프라인 구간별 평균 (threads={threads}, level={level}, runs={runs})]")
    print(f"  1) 전처리(letterbox)      : {np.mean(t_pre):6.2f} ms")
    print(f"  2) Stage 1 (YOLO)         : {np.mean(t_yolo):6.2f} ms")
    print(f"  3) 디코딩 + NMS           : {np.mean(t_dec):6.2f} ms")
    print(f"  4) 38D피처+Stage2+트래커  : {np.mean(t_trk):6.2f} ms")
    print(f"  -----------------------------------------")
    print(f"  전체 E2E 합계             : mean={mean_ms:.2f} ms | p50={p50_ms:.2f} ms | p95={p95_ms:.2f} ms | {fps:.2f} FPS")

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
    """
    ONNX Runtime 프로파일러(`enable_profiling`)로 연산자(`op_name`)별 커널 누적 시간 Top-K를 분석합니다.

    - 입력 (Input):
      * onnx_path, dummy_input, threads, level, warmup, runs — 대상 모델 및 측정 설정
      * top_k : int — 상위 출력 연산자 개수 (기본 5)
    - 처리 역할: Chrome Trace JSON 프로파일 파일에서 `cat=="Node"` 이벤트를 연산자별로 합산·정렬 출력 후 임시 파일 삭제
    - 출력 (Output): None (콘솔에 Top-K 병목 연산자 및 점유율 % 출력)
    """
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

    # [자원 정리 가드] 파싱 도중 예외가 발생해도 ORT가 생성한 임시 프로파일 JSON 파일이 디스크에 남지 않도록 finally 삭제
    try:
        with open(prof_file, "r", encoding="utf-8") as f:
            events = json.load(f)
        for ev in events:
            if ev.get("cat") == "Node":
                # ORT Chrome Trace의 dur 필드는 마이크로초(us) 단위이므로 1000으로 나눠 ms 변환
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
    """
    스레드 수 목록 × 그래프 최적화 레벨 조합에 대해 Stage 1/2 단독 추론 성능을 일괄 측정합니다.

    - 입력 (Input):
      * threads_list : list[int] — 테스트할 intra-op 스레드 목록 (예: `[1, 2, 4]`)
      * levels       : list[str] — 테스트할 최적화 레벨 목록 (예: `["DISABLE", "ALL"]`)
      * warmup, runs : int       — 워밍업 및 측정 반복 횟수
      * csv_path     : str       — 결과를 누적 저장할 CSV 파일 경로
    - 처리 역할: 모든 `(level, threads)` 조합에 대해 YOLO`(1,3,320,320)`과 FALL`(1,38,20)` 측정 및 CSV 기록
    - 출력 (Output): None
    """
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
    """
    배치 크기별 지연시간(mean_ms) vs 초당 처리량(imgs/s, seq/s) 트레이드오프를 측정합니다.

    - 입력 (Input):
      * batches : list[int] — 테스트할 배치 크기 목록 (예: `[1, 4, 8]`)
      * threads, level, warmup, runs, csv_path — 측정 및 저장 설정
    - 처리 역할: Stage 2 및 (동적 배치 지원 시) Stage 1을 배치별로 측정해 CSV 기록
    - 출력 (Output): None
    """
    print(f"\n[Batch 벤치마크 시작] batches={batches}, threads={threads}, level={level}, runs={runs}")
    sess_y_tmp = make_session(POSE_ONNX_PATH, threads, level, profile=False)
    y_b_dim = sess_y_tmp.get_inputs()[0].shape[0]

    for b in batches:
        dummy_fall = np.random.randn(b, NUM_FEATURES, WINDOW_SIZE).astype(np.float32)
        r_fall = bench_model(FALL_ONNX_PATH, dummy_fall, threads, level, warmup, runs, mode="batch")
        append_csv(csv_path, r_fall)

        # [예외 방어] YOLO ONNX가 고정 배치(예: batch=1)로 export된 경우 다른 배치 크기 실행 시 ORT shape 오류 방지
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
    """
    벤치마크 CSV 결과를 읽어 2패널 요약 그래프(Sweep p95 막대 + Batch 지연/처리량)를 PNG로 저장합니다.

    - 입력 (Input):
      * csv_path : str — 읽을 벤치마크 결과 CSV 경로
      * out_png  : str — 저장할 그래프 PNG 출력 경로
    - 처리 역할: `matplotlib` 사용 가능 시 `mode=="sweep"` 및 `mode=="batch"` 행을 시각화해 파일로 저장
    - 출력 (Output): None (PNG 파일 생성; 파일/라이브러리 부재 시 안전하게 건너뜀)
    """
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
    """
    벤치마크 결과 1행을 CSV 파일 끝에 추가합니다(최초 생성 시 헤더 자동 작성).

    - 입력 (Input): csv_path (str), row (dict — 컬럼명:값 쌍)
    - 처리 역할: 파일 존재 여부 확인 후 append 모드로 1행 기록
    - 출력 (Output): None
    """
    exists = os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def main():
    """
    CLI 인자를 파싱해 지정된 벤치마크 타겟(`yolo`, `fall`, `e2e`, `sweep`, `profile`, `batch`)을 실행합니다.

    - 입력 (CLI): `--target`, `--model`, `--threads`, `--threads-list`, `--level`, `--levels`, `--batches`, `--warmup`, `--runs`, `--csv`, `--plot`
    - 처리 역할: 타겟별 측정 루틴 디스패치 및 `--plot` 활성화 시 요약 그래프 생성
    - 출력 (Output): None (콘솔 출력 및 CSV/PNG 파일 저장)
    """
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