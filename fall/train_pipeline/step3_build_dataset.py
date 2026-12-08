import os
import re
import numpy as np

from configs.config import (
    PROCESSED_DIR,
    PROCESSED_PATH,
    WINDOW_SIZE,
    STRIDE,
    NUM_FEATURES,
    NUM_CLASSES,
    CLASS_NAMES,
)
from core.preprocess import extract_math_features

FLIP_PAIRS = [(1, 2), (3, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 16)]


def flip_keypoints(kpts_seq: np.ndarray, width: float = 640.0) -> np.ndarray:
    """관절 시퀀스 (T, 17, 3) 좌우 반전 증강"""
    flipped = kpts_seq.copy()
    valid = flipped[:, :, 2] > 0
    flipped[:, :, 0] = np.where(valid, width - flipped[:, :, 0], 0.0)
    for l_idx, r_idx in FLIP_PAIRS:
        flipped[:, [l_idx, r_idx]] = flipped[:, [r_idx, l_idx]]
    return flipped


def perspective_compress_keypoints(kpts_seq: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """
    [2D 원근 압축 증강 (Foreshortening Augmentation)]
    카메라 설치 높이·부각 변경 및 정면 축 투영을 시뮬레이션하기 위해
    중심점을 기준으로 Y축을 0.45~0.80배 압축하고 ±18도 회전시킵니다.
    """
    aug = kpts_seq.copy()
    valid = aug[:, :, 2] > 0
    if not np.any(valid):
        return aug

    y_scale = float(rng.uniform(0.45, 0.80))
    theta = np.deg2rad(float(rng.uniform(-18.0, 18.0)))
    cos_t, sin_t = np.cos(theta), np.sin(theta)

    cx = float(np.median(aug[:, :, 0][valid]))
    cy = float(np.median(aug[:, :, 1][valid]))

    dx = aug[:, :, 0] - cx
    dy = (aug[:, :, 1] - cy) * y_scale

    rot_x = dx * cos_t - dy * sin_t + cx
    rot_y = dx * sin_t + dy * cos_t + cy

    aug[:, :, 0] = np.where(valid, rot_x, 0.0)
    aug[:, :, 1] = np.where(valid, rot_y, 0.0)
    return aug


def build_sliding_windows(X_list, y_list, window_size=WINDOW_SIZE, stride=STRIDE):
    X_win, y_win = [], []
    skipped_masked = 0
    for X, y in zip(X_list, y_list):
        if len(X) < window_size:
            continue
        for s in range(0, len(X) - window_size + 1, stride):
            wx = X[s : s + window_size]   # (20, 42)
            wy = y[s : s + window_size]   # (20,)
            label = int(wy[-1])
            if label < 0:                 # 마스킹(-1) 구간 제외
                skipped_masked += 1
                continue
            X_win.append(wx.T)            # (42, 20)
            y_win.append(label)
    return np.array(X_win, dtype=np.float32), np.array(y_win, dtype=np.int64), skipped_masked


def load_npz_records(npz_path: str):
    if not os.path.exists(npz_path):
        return []
    data = np.load(npz_path, allow_pickle=True)
    n = int(data["n_videos"])
    records = []
    for i in range(n):
        kpts = data[f"kpts_{i}"].astype(np.float32)
        y = data[f"y_{i}"].astype(np.int64)
        name = str(data[f"name_{i}"]) if f"name_{i}" in data else f"seq_{i}"
        event_id = str(data[f"event_id_{i}"]) if f"event_id_{i}" in data else name
        records.append({"kpts": kpts, "y": y, "name": name, "event_id": event_id})
    return records


def split_by_group(records, rng, val_ratio=0.18):
    """event_id 단위로 묶어 데이터 누수 없이 Train / Val 층화 분할"""
    groups = {}
    for idx, rec in enumerate(records):
        groups.setdefault(rec["event_id"], []).append(idx)

    fall_g, norm_g = [], []
    for gid, idxs in groups.items():
        has_fall = any(np.any(records[i]["y"] > 0) for i in idxs)
        (fall_g if has_fall else norm_g).append(gid)

    rng.shuffle(fall_g)
    rng.shuffle(norm_g)

    def _pick(glist):
        n_va = max(1, int(round(len(glist) * val_ratio))) if len(glist) > 1 else 0
        return glist[n_va:], glist[:n_va]

    f_tr, f_va = _pick(fall_g)
    n_tr, n_va = _pick(norm_g)

    tr_idxs = [i for g in (f_tr + n_tr) for i in groups[g]]
    va_idxs = [i for g in (f_va + n_va) for i in groups[g]]
    return tr_idxs, va_idxs


def main():
    rng = np.random.default_rng(42)

    # 1) Le2i 로드
    le2i_recs = load_npz_records(os.path.join(PROCESSED_DIR, "stage2_keypoints.npz"))
    le2i_tr, le2i_va = split_by_group(le2i_recs, rng, val_ratio=0.18)

    # 2) UR Fall 로드 (모호한 ADL 제외)
    ur_raw = load_npz_records(os.path.join(PROCESSED_DIR, "urfall_keypoints.npz"))
    ur_recs = [
        r for r in ur_raw
        if not (not np.any(r["y"] > 0) and any(k in r["name"].lower() for k in ("adl-01", "adl-02", "adl-10", "adl-11")))
    ]
    ur_tr, ur_va = split_by_group(ur_recs, rng, val_ratio=0.18) if ur_recs else ([], [])

    # 3) MCFD 로드 (소파 눕기 code 8 마스킹)
    mcfd_recs = load_npz_records(os.path.join(PROCESSED_DIR, "mcfd_keypoints.npz"))
    mcfd_tr, mcfd_va = split_by_group(mcfd_recs, rng, val_ratio=0.25) if mcfd_recs else ([], [])

    # 4) Custom 로드 (p1~p3: Train/Val, p4: Test)
    custom_recs = load_npz_records(os.path.join(PROCESSED_DIR, "custom_keypoints.npz"))
    c_trainval, c_test = [], []
    for r in custom_recs:
        if re.search(r"(^|[_-])p4([_.-]|$)", r["name"].lower()):
            c_test.append(r)
        else:
            c_trainval.append(r)
    c_tr, c_va = split_by_group(c_trainval, rng, val_ratio=0.20) if c_trainval else ([], [])

    print(
        f"[시퀀스 배정 완료] Le2i: Tr={len(le2i_tr)}/Va={len(le2i_va)} | "
        f"UR: Tr={len(ur_tr)}/Va={len(ur_va)} | MCFD: Tr={len(mcfd_tr)}/Va={len(mcfd_va)} | "
        f"Custom: Tr={len(c_tr)}/Va={len(c_va)}/Test(p4)={len(c_test)}"
    )

    tr_records = (
        [le2i_recs[i] for i in le2i_tr]
        + [ur_recs[i] for i in ur_tr]
        + [mcfd_recs[i] for i in mcfd_tr]
        + [c_trainval[i] for i in c_tr]
    )
    va_records = (
        [le2i_recs[i] for i in le2i_va]
        + [ur_recs[i] for i in ur_va]
        + [mcfd_recs[i] for i in mcfd_va]
        + [c_trainval[i] for i in c_va]
    )

    # Train: 원본 + 좌우반전 + 2D 원근 압축 증강 (총 3배)
    tr_X_seqs, tr_y_seqs = [], []
    for rec in tr_records:
        kpts, y = rec["kpts"], rec["y"]
        # 원본
        tr_X_seqs.append(extract_math_features(kpts))
        tr_y_seqs.append(y)
        # 좌우 반전
        tr_X_seqs.append(extract_math_features(flip_keypoints(kpts)))
        tr_y_seqs.append(y)
        # 2D 원근 압축 + 회전 시뮬레이션
        tr_X_seqs.append(extract_math_features(perspective_compress_keypoints(kpts, rng)))
        tr_y_seqs.append(y)

    va_X_seqs = [extract_math_features(r["kpts"]) for r in va_records]
    va_y_seqs = [r["y"] for r in va_records]

    te_X_seqs = [extract_math_features(r["kpts"]) for r in c_test]
    te_y_seqs = [r["y"] for r in c_test]

    X_train, y_train, sk_tr = build_sliding_windows(tr_X_seqs, tr_y_seqs, stride=STRIDE)
    X_val, y_val, sk_va = build_sliding_windows(va_X_seqs, va_y_seqs, stride=STRIDE)
    X_test, y_test, _ = build_sliding_windows(te_X_seqs, te_y_seqs, stride=1)

    os.makedirs(PROCESSED_DIR, exist_ok=True)
    np.savez_compressed(
        PROCESSED_PATH,
        X_train=X_train, y_train=y_train,
        X_val=X_val, y_val=y_val,
        X_test=X_test, y_test=y_test,
    )

    print(f"\n[완료] 42D 원근 증강 데이터셋 저장 -> {PROCESSED_PATH}")
    print(f"  (마스킹 제외 윈도우: Train={sk_tr}, Val={sk_va})")
    for name, X_arr, y_arr in [("Train", X_train, y_train), ("Val", X_val, y_val), ("Test(p4)", X_test, y_test)]:
        if len(y_arr) == 0:
            continue
        counts = np.bincount(y_arr, minlength=NUM_CLASSES)
        dist_str = ", ".join(f"{CLASS_NAMES[c]}={counts[c]}" for c in range(NUM_CLASSES))
        print(f"  [{name:8s}] X={X_arr.shape}, y={y_arr.shape} | {dist_str}")


if __name__ == "__main__":
    main()