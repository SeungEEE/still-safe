import os
import sys
import argparse
import numpy as np
import onnxruntime as ort
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    average_precision_score,
    classification_report,
    confusion_matrix,
)

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from core.preprocess import extract_math_features

STAGE2_PATH = os.path.join(ROOT_DIR, "data", "processed", "stage2_keypoints.npz")
STAGE3_PATH = os.path.join(ROOT_DIR, "data", "processed", "stage3_dataset.npz")
ONNX_PATH = os.path.join(ROOT_DIR, "deploy", "models", "fall_arfdnet.onnx")


def softmax(logits: np.ndarray) -> np.ndarray:
    e = np.exp(logits - np.max(logits, axis=1, keepdims=True))
    return e / np.sum(e, axis=1, keepdims=True)


def run_onnx_batch1(sess, in_name: str, X: np.ndarray) -> np.ndarray:
    """batch_size=1 고정 ONNX 모델용 안전 추론 헬퍼"""
    expected_c = sess.get_inputs()[0].shape[1]
    if isinstance(expected_c, int) and X.shape[1] != expected_c:
        X = X[:, :expected_c, :]
    X = X.astype(np.float32)
    outs = [sess.run(None, {in_name: X[i : i + 1]})[0] for i in range(len(X))]
    return np.concatenate(outs, axis=0)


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


def evaluate_video_events(sess, in_name, feats, labels, thr=0.65, trigger_streak=2):
    in_shape = sess.get_inputs()[0].shape
    win_size = int(in_shape[2]) if isinstance(in_shape[2], int) else 20

    T = len(feats)
    if T < win_size:
        has_gt = bool(np.sum(labels) > 0)
        return has_gt, False, [], 0.0

    windows = np.stack(
        [feats[t - (win_size - 1) : t + 1].T for t in range(win_size - 1, T)],
        axis=0,
    ).astype(np.float32)

    logits = run_onnx_batch1(sess, in_name, windows)
    probs = softmax(logits)

    fall_probs = (1.0 - probs[:, 0]) if probs.shape[1] >= 3 else probs[:, 1]

    streak = 0
    detected_frames = []
    for idx, p in enumerate(fall_probs):
        t = idx + (win_size - 1)
        if p >= thr:
            streak += 1
        else:
            streak = 0
        if streak >= trigger_streak:
            detected_frames.append(t)

    has_gt_fall = bool(np.sum(labels) > 0)
    max_prob = float(np.max(fall_probs)) if len(fall_probs) > 0 else 0.0

    if has_gt_fall:
        fall_indices = np.where(labels > 0)[0]
        gt_start, gt_end = int(fall_indices[0]), int(fall_indices[-1])
        in_range = any((gt_start - 5) <= f <= (gt_end + 15) for f in detected_frames)
        return has_gt_fall, in_range, detected_frames, max_prob
    else:
        return has_gt_fall, (len(detected_frames) > 0), detected_frames, max_prob


def eval_stage3_windows(sess, in_name):
    if not os.path.exists(STAGE3_PATH):
        return

    d = np.load(STAGE3_PATH, allow_pickle=True)
    x_key = next((k for k in ("X_test", "x_test", "X_val", "X") if k in d), None)
    y_key = next((k for k in ("y_test", "y_val", "y") if k in d), None)
    if not x_key or not y_key:
        return

    X = d[x_key].astype(np.float32)
    y = d[y_key].astype(int)

    logits = run_onnx_batch1(sess, in_name, X)
    probs = softmax(logits)
    preds = np.argmax(probs, axis=1)

    print("============================================================")
    print(f"[1] 윈도우 샘플 단위 평가 ({x_key}, 총 {len(y)}개 샘플)")
    print("============================================================")
    if probs.shape[1] >= 3:
        target_names = ["Normal(0)", "Falling(1)", "Lying(2)"]
        print(classification_report(y, preds, target_names=target_names, digits=4, zero_division=0))
        y_bin = (y > 0).astype(int)
        p_bin = (preds > 0).astype(int)
        fall_score = 1.0 - probs[:, 0]
    else:
        print(classification_report(y, preds, digits=4, zero_division=0))
        y_bin = y
        p_bin = preds
        fall_score = probs[:, 1]

    tn, fp, fn, tp = confusion_matrix(y_bin, p_bin, labels=[0, 1]).ravel()
    print("[이진 낙상 감지 요약 (Falling+Lying vs Normal)]")
    print(f"  - Accuracy  : {accuracy_score(y_bin, p_bin)*100:.2f}%")
    print(f"  - Precision : {precision_score(y_bin, p_bin, zero_division=0)*100:.2f}%")
    print(f"  - Recall    : {recall_score(y_bin, p_bin, zero_division=0)*100:.2f}%")
    print(f"  - F1-Score  : {f1_score(y_bin, p_bin, zero_division=0)*100:.2f}%")
    print(f"  - PR-AUC    : {average_precision_score(y_bin, fall_score):.4f}")
    print(f"  - Confusion : TP={tp}, FP={fp}, FN={fn}, TN={tn}\n")


def main():
    parser = argparse.ArgumentParser(description="ARFDNetLite ONNX 이벤트 및 윈도우 정량 평가")
    parser.add_argument("--onnx", type=str, default=ONNX_PATH, help="평가할 ONNX 모델 경로")
    parser.add_argument("--streak", type=int, default=2, help="연속 양성 프레임 트리거 수")
    args = parser.parse_args()

    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    sess = ort.InferenceSession(args.onnx, so, providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name

    eval_stage3_windows(sess, in_name)

    if not os.path.exists(STAGE2_PATH):
        return

    s2 = np.load(STAGE2_PATH, allow_pickle=True)
    rel_paths = s2["rel_paths"]
    test_ids = get_test_video_ids(s2)

    print("============================================================")
    print(f"[2] 영상(이벤트) 단위 실시간 시뮬레이션 평가 (Test {len(test_ids)}개 영상, streak={args.streak})")
    print("============================================================")

    for thr in [0.55, 0.65, 0.75]:
        tp_vid = fn_vid = fp_vid = tn_vid = 0
        y_true_list, y_score_list = [], []
        missed_list, false_alarm_list = [], []

        for vid_id in test_ids:
            feats = extract_math_features(s2[f"kpts_{vid_id}"])
            labels = s2[f"y_{vid_id}"]
            name = str(rel_paths[vid_id])

            has_gt, hit, det_frames, max_prob = evaluate_video_events(
                sess, in_name, feats, labels, thr=thr, trigger_streak=args.streak
            )
            y_true_list.append(1 if has_gt else 0)
            y_score_list.append(max_prob)

            if has_gt:
                if hit:
                    tp_vid += 1
                else:
                    fn_vid += 1
                    missed_list.append(name)
            else:
                if hit:
                    fp_vid += 1
                    false_alarm_list.append((name, det_frames))
                else:
                    tn_vid += 1

        ev_acc = (tp_vid + tn_vid) / max(len(test_ids), 1) * 100
        ev_prec = tp_vid / max(tp_vid + fp_vid, 1) * 100
        ev_rec = tp_vid / max(tp_vid + fn_vid, 1) * 100
        ev_f1 = 2 * ev_prec * ev_rec / max(ev_prec + ev_rec, 1e-6)
        pr_auc = average_precision_score(y_true_list, y_score_list)

        print(f"\n[Threshold = {thr:.2f}]")
        print(f"  - Accuracy  : {ev_acc:.2f}%")
        print(f"  - Precision : {ev_prec:.2f}% (정상 오경보 {fp_vid}/{fp_vid + tn_vid}개)")
        print(f"  - Recall    : {ev_rec:.2f}% (낙상 감지 {tp_vid}/{tp_vid + fn_vid}개)")
        print(f"  - F1-Score  : {ev_f1:.2f}%")
        print(f"  - PR-AUC    : {pr_auc:.4f}")
        print(f"  - Confusion : TP={tp_vid}, FP={fp_vid}, FN={fn_vid}, TN={tn_vid}")
        if missed_list:
            print(f"    * 놓친 낙상 영상   : {missed_list}")
        if false_alarm_list:
            print(f"    * 오경보 정상 영상 : {[x[0] for x in false_alarm_list]}")


if __name__ == "__main__":
    main()