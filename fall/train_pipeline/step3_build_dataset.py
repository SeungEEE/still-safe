import os
import numpy as np

from configs.config import (
    PROCESSED_DIR,
    PROCESSED_PATH,
    WINDOW_SIZE,
    STRIDE,
    NUM_CLASSES,
    CLASS_NAMES,
)
from core.preprocess import extract_math_features

# 좌우 반전 증강 시 17개 관절 좌우 대칭 인덱스 매핑
FLIP_PAIRS = [(1, 2), (3, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 16)]


def flip_keypoints(kpts_seq: np.ndarray) -> np.ndarray:
    """관절 시퀀스 (T, 17, 3) 좌우 반전 증강"""
    flipped = kpts_seq.copy()
    valid = flipped[:, :, 2] > 0
    flipped[:, :, 0] = np.where(valid, -flipped[:, :, 0], 0.0)
    for l_idx, r_idx in FLIP_PAIRS:
        flipped[:, [l_idx, r_idx]] = flipped[:, [r_idx, l_idx]]
    return flipped


def build_sliding_windows(X_list, y_list, window_size=WINDOW_SIZE, stride=STRIDE):
    X_win, y_win = [], []
    for X, y in zip(X_list, y_list):
        if len(X) < window_size:
            continue
        for s in range(0, len(X) - window_size + 1, stride):
            wx = X[s : s + window_size]       # (20, 38)
            wy = y[s : s + window_size]       # (20,)
            # 현재 시점(윈도우 마지막 프레임) 상태를 정답 라벨(0: Normal, 1: Falling, 2: Fallen)로 사용
            label = int(wy[-1])
            X_win.append(wx.T)                # (38, 20)
            y_win.append(label)
    return np.array(X_win, dtype=np.float32), np.array(y_win, dtype=np.int64)


def main():
    s2 = np.load(os.path.join(PROCESSED_DIR, "stage2_keypoints.npz"), allow_pickle=True)
    n_videos = int(s2["n_videos"])

    kpts_list = [s2[f"kpts_{i}"] for i in range(n_videos)]
    y_seqs = [s2[f"y_{i}"] for i in range(n_videos)]

    fall_ids = [i for i in range(n_videos) if np.any(y_seqs[i] > 0)]
    norm_ids = [i for i in range(n_videos) if not np.any(y_seqs[i] > 0)]
    rng = np.random.default_rng(42)
    rng.shuffle(fall_ids)
    rng.shuffle(norm_ids)

    def _split(ids):
        n_tr, n_va = int(len(ids) * 0.7), int(len(ids) * 0.15)
        return ids[:n_tr], ids[n_tr : n_tr + n_va], ids[n_tr + n_va :]

    f_tr, f_va, f_te = _split(fall_ids)
    n_tr, n_va, n_te = _split(norm_ids)
    tr_ids, va_ids, te_ids = f_tr + n_tr, f_va + n_va, f_te + n_te

    # Train: 원본 + 좌우 반전 증강 포함
    tr_X_seqs, tr_y_seqs = [], []
    for i in tr_ids:
        tr_X_seqs.append(extract_math_features(kpts_list[i]))
        tr_y_seqs.append(y_seqs[i])
        tr_X_seqs.append(extract_math_features(flip_keypoints(kpts_list[i])))
        tr_y_seqs.append(y_seqs[i])

    va_X_seqs = [extract_math_features(kpts_list[i]) for i in va_ids]
    va_y_seqs = [y_seqs[i] for i in va_ids]
    te_X_seqs = [extract_math_features(kpts_list[i]) for i in te_ids]
    te_y_seqs = [y_seqs[i] for i in te_ids]

    X_train, y_train = build_sliding_windows(tr_X_seqs, tr_y_seqs, stride=STRIDE)
    X_val,   y_val   = build_sliding_windows(va_X_seqs, va_y_seqs, stride=STRIDE)
    X_test,  y_test  = build_sliding_windows(te_X_seqs, te_y_seqs, stride=1)

    np.savez_compressed(
        PROCESSED_PATH,
        X_train=X_train, y_train=y_train,
        X_val=X_val,     y_val=y_val,
        X_test=X_test,   y_test=y_test,
    )

    print(f"3단계 완료: 최종 3클래스(T={WINDOW_SIZE}) 데이터셋 저장 -> {PROCESSED_PATH}")
    for name, X_arr, y_arr in [("Train", X_train, y_train), ("Val", X_val, y_val), ("Test", X_test, y_test)]:
        counts = np.bincount(y_arr, minlength=NUM_CLASSES)
        dist_str = ", ".join(f"{CLASS_NAMES[c]}={counts[c]}" for c in range(NUM_CLASSES))
        print(f"  [{name:5s}] X={X_arr.shape}, y={y_arr.shape} | {dist_str}")


if __name__ == "__main__":
    main()