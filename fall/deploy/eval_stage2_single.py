import os
import sys
import csv
import time
import argparse
import numpy as np
import onnxruntime as ort
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    average_precision_score,
)

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from configs.config import NUM_FEATURES, WINDOW_SIZE
from core.preprocess import extract_math_features

STAGE2_PATH = os.path.join(ROOT_DIR, "data", "processed", "stage2_keypoints.npz")
STAGE3_PATH = os.path.join(ROOT_DIR, "data", "processed", "stage3_dataset.npz")


def softmax(logits: np.ndarray) -> np.ndarray:
    e = np.exp(logits - np.max(logits, axis=1, keepdims=True))
    return e / np.sum(e, axis=1, keepdims=True)


def get_test_video_ids(s2):
    """step3_build_dataset.py와 동일한 seed=42 분할로 Test 영상 ID 복원"""
    n_videos = int(s2["n_videos"])
    y_seqs = [s2[f"y_{i}"] for i in range(n_videos)]

    fall_ids = [i for i in range(n_videos) if np.sum(y_seqs[i]) > 0]
    norm_ids = [i for i in range(n_videos) if np.sum(y_seqs[i]) == 0]
    rng = np.random.default_rng(42)
    rng.shuffle(fall_ids)
    rng.shuffle(norm_ids)

    def _test_slice(ids):
        n_tr, n_va = int(len(ids) * 0.7), int(len(ids) * 0.15)
        return ids[n_tr + n_va :]

    return _test_slice(fall_ids) + _test_slice(norm_ids)


def load_stage2_predictor(model_path: str, threads: int = 2):
    """확장자(.pth/.pt vs .onnx)에 맞춰 동일한 (logits, lat_ms_list) 반환 함수 생성"""
    ext = os.path.splitext(model_path)[1].lower()

    if ext in (".pth", ".pt"):
        import torch
        from train_pipeline.model import ARFDNetLite

        torch.set_num_threads(threads)
        model = ARFDNetLite(in_channels=NUM_FEATURES, num_classes=3)
        model.load_state_dict(torch.load(model_path, map_location="cpu"))
        model.eval()

        def predict_fn(X: np.ndarray):
            outs, lat_ms = [], []
            with torch.no_grad():
                for i in range(len(X)):
                    inp = torch.from_numpy(X[i : i + 1])
                    t0 = time.perf_counter()
                    out = model(inp).numpy()
                    lat_ms.append((time.perf_counter() - t0) * 1000.0)
                    outs.append(out)
            return np.concatenate(outs, axis=0), lat_ms

        return predict_fn

    elif ext == ".onnx":
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess = ort.InferenceSession(model_path, so, providers=["CPUExecutionProvider"])
        in_name = sess.get_inputs()[0].name

        def predict_fn(X: np.ndarray):
            outs, lat_ms = [], []
            for i in range(len(X)):
                inp = X[i : i + 1]
                t0 = time.perf_counter()
                out = sess.run(None, {in_name: inp})[0]
                lat_ms.append((time.perf_counter() - t0) * 1000.0)
                outs.append(out)
            return np.concatenate(outs, axis=0), lat_ms

        return predict_fn

    else:
        raise ValueError(f"지원하지 않는 모델 확장자입니다: {ext} (.pth, .pt, .onnx만 가능)")


def eval_window_metrics(tag, model_path, predict_fn, X_test, y_test):
    size_kb = round(os.path.getsize(model_path) / 1024.0, 2)

    # 워밍업 20회
    _ = predict_fn(X_test[: min(20, len(X_test))])

    logits, lat_ms = predict_fn(X_test)
    probs = softmax(logits)
    preds = np.argmax(probs, axis=1)

    acc_3cls = accuracy_score(y_test, preds) * 100
    macro_f1 = f1_score(y_test, preds, average="macro", zero_division=0) * 100

    y_bin = (y_test > 0).astype(int)
    p_bin = (preds > 0).astype(int)
    fall_score = 1.0 - probs[:, 0]

    bin_acc = accuracy_score(y_bin, p_bin) * 100
    bin_prec = precision_score(y_bin, p_bin, zero_division=0) * 100
    bin_rec = recall_score(y_bin, p_bin, zero_division=0) * 100
    bin_f1 = f1_score(y_bin, p_bin, zero_division=0) * 100
    pr_auc = average_precision_score(y_bin, fall_score)

    mean_ms = float(np.mean(lat_ms))
    p95_ms = float(np.percentile(lat_ms, 95))
    seq_per_s = 1000.0 / mean_ms if mean_ms > 0 else 0.0

    return {
        "tag": tag,
        "model_path": model_path,
        "size_kb": size_kb,
        "samples": len(y_test),
        "3cls_Acc": round(acc_3cls, 2),
        "3cls_MacroF1": round(macro_f1, 2),
        "Bin_Acc": round(bin_acc, 2),
        "Bin_Prec": round(bin_prec, 2),
        "Bin_Rec": round(bin_rec, 2),
        "Bin_F1": round(bin_f1, 2),
        "PR_AUC": round(pr_auc, 4),
        "mean_ms": round(mean_ms, 4),
        "p95_ms": round(p95_ms, 4),
        "seq_per_s": round(seq_per_s, 1),
    }


def eval_video_events(tag, model_path, predict_fn, s2, test_ids, thr=0.75, streak_req=2):
    tp = fn = fp = tn = 0
    y_true_list, y_score_list = [], []

    for vid_id in test_ids:
        feats = extract_math_features(s2[f"kpts_{vid_id}"])
        labels = s2[f"y_{vid_id}"]
        T = len(feats)
        has_gt = bool(np.sum(labels) > 0)

        if T < WINDOW_SIZE:
            y_true_list.append(int(has_gt))
            y_score_list.append(0.0)
            if has_gt:
                fn += 1
            else:
                tn += 1
            continue

        windows = np.stack(
            [feats[t - (WINDOW_SIZE - 1) : t + 1].T for t in range(WINDOW_SIZE - 1, T)],
            axis=0,
        ).astype(np.float32)

        logits, _ = predict_fn(windows)
        probs = softmax(logits)
        fall_probs = 1.0 - probs[:, 0]

        streak = 0
        det_frames = []
        for idx, p in enumerate(fall_probs):
            t = idx + (WINDOW_SIZE - 1)
            streak = (streak + 1) if p >= thr else 0
            if streak >= streak_req:
                det_frames.append(t)

        max_prob = float(np.max(fall_probs))
        y_true_list.append(int(has_gt))
        y_score_list.append(max_prob)

        if has_gt:
            fall_idx = np.where(labels > 0)[0]
            hit = any((int(fall_idx[0]) - 5) <= f <= (int(fall_idx[-1]) + 15) for f in det_frames)
            if hit:
                tp += 1
            else:
                fn += 1
        else:
            if len(det_frames) > 0:
                fp += 1
            else:
                tn += 1

    acc = (tp + tn) / max(len(test_ids), 1) * 100
    prec = tp / max(tp + fp, 1) * 100
    rec = tp / max(tp + fn, 1) * 100
    f1 = 2 * prec * rec / max(prec + rec, 1e-6)
    pr_auc = average_precision_score(y_true_list, y_score_list)

    return {
        "tag": tag,
        "model_path": model_path,
        "videos": len(test_ids),
        "thr": thr,
        "Acc": round(acc, 2),
        "Prec": round(prec, 2),
        "Rec": round(rec, 2),
        "F1": round(f1, 2),
        "PR_AUC": round(pr_auc, 4),
        "TP": tp,
        "FP": fp,
        "FN": fn,
        "TN": tn,
    }


def append_csv(csv_path: str, row: dict):
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    exists = os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description="단일 Stage 2 모델(.pth / .onnx) 독립 정량 평가")
    parser.add_argument("--model", type=str, required=True, help="평가할 모델 경로 (.pth 또는 .onnx)")
    parser.add_argument("--tag", type=str, default=None, help="CSV 기록용 모델 이름 태그")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--thr", type=float, default=0.75)
    parser.add_argument("--out-dir", type=str, default=os.path.join(ROOT_DIR, "output"))
    args = parser.parse_args()

    tag = args.tag or os.path.basename(args.model)
    predict_fn = load_stage2_predictor(args.model, threads=args.threads)

    print(f"=== Stage 2 단일 모델 평가 시작: {tag} ===")

    # 1. 윈도우 샘플 단위 평가
    d = np.load(STAGE3_PATH, allow_pickle=True)
    X_test = d["X_test"].astype(np.float32)
    y_test = d["y_test"].astype(int)

    win_row = eval_window_metrics(tag, args.model, predict_fn, X_test, y_test)
    print("\n[1] 윈도우 단위 성능 (X_test)")
    for k, v in win_row.items():
        if k != "model_path":
            print(f"  - {k:<14s}: {v}")
    append_csv(os.path.join(args.out_dir, "stage2_window_bench.csv"), win_row)

    # 2. 영상(이벤트) 단위 평가
    if os.path.exists(STAGE2_PATH):
        s2 = np.load(STAGE2_PATH, allow_pickle=True)
        test_ids = get_test_video_ids(s2)
        ev_row = eval_video_events(tag, args.model, predict_fn, s2, test_ids, thr=args.thr)
        print(f"\n[2] 영상(이벤트) 단위 성능 (Test {len(test_ids)}개, thr={args.thr})")
        for k, v in ev_row.items():
            if k != "model_path":
                print(f"  - {k:<14s}: {v}")
        append_csv(os.path.join(args.out_dir, "stage2_event_bench.csv"), ev_row)

    print(f"\n결과 누적 저장 완료 -> {args.out_dir}")


if __name__ == "__main__":
    main()


"""

# 1. 원본 PyTorch (.pth) 단독 평가
python -m deploy.eval_stage2_single --model train_pipeline/models/fall_arfdnet.pth --tag "PyTorch_FP32"

# 2. 변환된 ONNX (.onnx) 단독 평가
python -m deploy.eval_stage2_single --model deploy/models/fall_arfdnet.onnx --tag "ONNX_FP32"

"""