"""
train_pipeline/eval_events.py
-----------------------------
[역할]
배포용 Stage 2 ONNX 모델(`fall_stgcn_le.onnx` 등)을 두 가지 관점에서 정량 평가하는 스크립트입니다.
1. 윈도우 샘플 단위 평가 (`stage3_dataset.npz`의 `X_test`, 1,136개 샘플): 3클래스 리포트 + 이진 낙상 요약(PR-AUC 포함)
2. 영상(이벤트) 단위 실시간 시뮬레이션 평가 (`stage2_keypoints.npz` Test 30개 영상):
   임계값(`[0.55, 0.65, 0.75]`)과 연속 트리거(`streak=2`) 조합으로 `DEFAULT_FALL_PROB_THRESH=0.65` 근거 검증
"""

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
    """
    2차원 로짓 배열 `(N, C)`에 수치 안정(max-shifted) Softmax를 적용해 확률 분포로 변환합니다.

    - 입력 (Input): `logits` — np.ndarray, shape `(N, C)`
    - 처리 역할: 행별 최댓값을 빼 `exp()` 오버플로를 방어한 뒤 합이 1인 확률로 정규화
    - 출력 (Output): np.ndarray, shape `(N, C)`
    """
    e = np.exp(logits - np.max(logits, axis=1, keepdims=True))
    return e / np.sum(e, axis=1, keepdims=True)


def run_onnx_batch1(sess, in_name: str, X: np.ndarray) -> np.ndarray:
    """
    고정 배치(`batch_size=1`)로 변환된 ONNX 모델에 대해 다수 샘플 `(N, C, T)`을 1개씩 안전 추론합니다.

    - 입력 (Input):
      * sess    : ort.InferenceSession — 로드된 Stage 2 ONNX 세션
      * in_name : str — 모델 입력 텐서 이름 (예: `"input"`)
      * X       : np.ndarray, shape `(N, C, T)` — 평가용 시계열 윈도우 배치
    - 처리 역할:
      모델 기대 채널 수(`expected_c`)에 맞춰 슬라이싱 호환성 보정 후, 1샘플 `(1, C, T)`씩 순회 추론해 결합
    - 출력 (Output): `logits` — np.ndarray, shape `(N, num_classes)`

    [설계 의도]
    실시간 배포 모델이 `batch=1` 고정 형상으로 내보내졌으므로 `X` 전체를 한 번에 넘기면 ORT shape 오류가 납니다.
    `X[i : i + 1]`로 슬라이싱해 배치 축을 유지한 채 안전하게 전체 테스트셋을 평가합니다.
    """
    expected_c = sess.get_inputs()[0].shape[1]
    # [채널 호환 방어] 과거 42D/38D 등 채널 수가 다른 데이터셋과 모델 조합 시 입력 채널 수를 안전 정렬
    if isinstance(expected_c, int) and X.shape[1] != expected_c:
        X = X[:, :expected_c, :]
    X = X.astype(np.float32)
    outs = [sess.run(None, {in_name: X[i : i + 1]})[0] for i in range(len(X))]
    return np.concatenate(outs, axis=0)


def get_test_video_ids(s2):
    """
    `step3_build_dataset.py`와 동일한 `seed=42` 계층 분할(70/15/15)로 Le2i Test 영상 ID 목록을 복원합니다.

    - 입력 (Input): `s2` — `stage2_keypoints.npz` NpzFile 객체 (`n_videos`, `y_0..y_{n-1}`)
    - 처리 역할: 낙상 영상과 정상 영상을 각각 `seed=42`로 셔플해 마지막 15%(Test 30개 영상) 인덱스 추출
    - 출력 (Output): `list[int]` — Test 분할에 속한 영상 ID 목록 (낙상 15 + 정상 15)
    """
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
    """
    단일 영상의 38D 피처 시퀀스에 대해 슬라이딩 윈도우 실시간 추론과 연속 트리거(streak)를 시뮬레이션합니다.

    - 입력 (Input):
      * sess, in_name  : ONNX 세션 및 입력 이름
      * feats          : np.ndarray, shape `(T, 38)` — 영상 전체 프레임의 38D 피처 시퀀스
      * labels         : np.ndarray, shape `(T,)`    — 프레임별 정답 라벨 (0=Normal, 1=Falling, 2=Fallen)
      * thr            : float — 낙상 합산 확률 `1 - p_normal` 판정 임계값 (기본 0.65)
      * trigger_streak : int   — 연속 양성 프레임 트리거 수 (기본 2 = 0.2초)
    - 처리 역할:
      1) 텐서 변화: `(T, 38)` -> 슬라이딩 윈도우 `(T-19, 38, 20)` -> ONNX `(T-19, 3)` -> `fall_probs (T-19,)`
      2) `fall_probs >= thr`가 `trigger_streak`회 연속 발생 시 감지 프레임 기록
      3) 낙상 영상은 GT 낙상 구간 `[gt_start - 5, gt_end + 15]`(-0.5초~+1.5초 허용) 내 감지 시 TP,
         정상 영상은 1회라도 감지 시 FP로 판정
    - 출력 (Output):
      * `(has_gt_fall: bool, hit: bool, detected_frames: list[int], max_prob: float)`
    """
    in_shape = sess.get_inputs()[0].shape
    win_size = int(in_shape[2]) if isinstance(in_shape[2], int) else 20

    T = len(feats)
    # [예외 방어] 영상 길이가 윈도우(20프레임)보다 짧으면 슬라이딩 윈도우 생성 불가 -> 미탐 처리 반환
    if T < win_size:
        has_gt = bool(np.sum(labels) > 0)
        return has_gt, False, [], 0.0

    # 텐서 차원 변화: (T, 38) -> 각 시점 t의 최근 20프레임 전치 (38, 20)을 스택 -> (T - win_size + 1, 38, 20)
    windows = np.stack(
        [feats[t - (win_size - 1) : t + 1].T for t in range(win_size - 1, T)],
        axis=0,
    ).astype(np.float32)

    logits = run_onnx_batch1(sess, in_name, windows)
    probs = softmax(logits)

    # 3클래스 모델은 Falling(1)+Fallen(2) 합산 확률 = 1 - p(Normal), 2클래스 모델은 p(class 1) 사용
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
        # [시간 허용 오차] 실제 낙상 전조(-0.5초) ~ 바닥 안착 직후(+1.5초) 구간 내 경보 발생을 정상 감지로 인정
        in_range = any((gt_start - 5) <= f <= (gt_end + 15) for f in detected_frames)
        return has_gt_fall, in_range, detected_frames, max_prob
    else:
        return has_gt_fall, (len(detected_frames) > 0), detected_frames, max_prob


def eval_stage3_windows(sess, in_name):
    """
    `stage3_dataset.npz`의 테스트 윈도우 샘플(`X_test`, 1,136개)에 대해 3클래스 및 이진 낙상 지표를 출력합니다.

    - 입력 (Input): sess (`ort.InferenceSession`), in_name (`str`)
    - 처리 역할: `X_test (1136, 38, 20)` 전체 추론 후 3클래스 Classification Report 및
                 이진 낙상(Falling+Lying vs Normal) Accuracy/Precision/Recall/F1/PR-AUC/혼동행렬 출력
    - 출력 (Output): None (콘솔 출력)
    """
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
    """
    CLI 인자를 파싱해 지정된 ONNX 모델의 윈도우 단위 평가 및 30개 영상 이벤트 시뮬레이션을 실행합니다.

    - 입력 (CLI): `--onnx` (평가할 ONNX 파일 경로), `--streak` (연속 트리거 프레임 수, 기본 2)
    - 처리 역할:
      1) `eval_stage3_windows()`로 미지 피험자 `p4` 윈도우 정량 평가
      2) `thr in [0.55, 0.65, 0.75]` 스윕으로 영상 단위 Recall/Precision/F1/PR-AUC 및 오경보·미탐 목록 출력
    - 출력 (Output): None (콘솔 출력)
    """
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