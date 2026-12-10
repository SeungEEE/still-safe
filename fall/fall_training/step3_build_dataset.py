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

LE2I_NPZ = os.path.join(PROCESSED_DIR, "stage2_keypoints.npz")
URFALL_NPZ = os.path.join(PROCESSED_DIR, "urfall_3cls_10fps.npz")
CUSTOM_NPZ = os.path.join(PROCESSED_DIR, "custom_3cls_10fps.npz")
MCFD_NPZ = os.path.join(PROCESSED_DIR, "mcfd_3cls_10fps.npz")

FLIP_PAIRS = [(1, 2), (3, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 16)]


def flip_keypoints(kpts_seq: np.ndarray) -> np.ndarray:
    """관절 시퀀스 (T, 17, 3) 좌우 반전 증강"""
    flipped = kpts_seq.copy()
    valid = flipped[:, :, 2] > 0
    flipped[:, :, 0] = np.where(valid, -flipped[:, :, 0], 0.0)
    for l_idx, r_idx in FLIP_PAIRS:
        flipped[:, [l_idx, r_idx]] = flipped[:, [r_idx, l_idx]]
    return flipped


def load_le2i_groups(npz_path: str) -> dict[str, list[tuple[np.ndarray, np.ndarray]]]:
    data = np.load(npz_path, allow_pickle=True)
    n_videos = int(data["n_videos"])
    return {f"le2i_{i:04d}": [(data[f"kpts_{i}"], data[f"y_{i}"])] for i in range(n_videos)}


def load_urfall_groups(npz_path: str) -> dict[str, list[tuple[np.ndarray, np.ndarray]]]:
    data = np.load(npz_path, allow_pickle=True)
    n_videos = int(data["n_videos"])
    event_ids = data["event_ids"]
    groups: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
    skipped_adl = 0

    for i in range(n_videos):
        eid = str(event_ids[i])
        kpts = data[f"kpts_{i}"]
        y = data[f"y_{i}"].copy()
        if eid.startswith("adl-"):
            if np.any(y == 2):
                skipped_adl += 1
                continue
            y[:] = 0
        groups.setdefault(f"urfall_{eid}", []).append((kpts, y))

    print(f"  [UR Fall 정제] 모호한 ADL {skipped_adl}개 제외, 유효 이벤트 그룹 {len(groups)}개 로드")
    return groups


def load_mcfd_groups(npz_path: str) -> dict[str, list[tuple[np.ndarray, np.ndarray]]]:
    """MCFD mcfd_3cls_10fps.npz -> 시나리오(chute01~24) 단위 그룹화 (8대 카메라 동시 배정)"""
    data = np.load(npz_path, allow_pickle=True)
    n_videos = int(data["n_videos"])
    scenario_ids = data["scenario_ids"]
    groups: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
    for i in range(n_videos):
        sid = f"mcfd_{str(scenario_ids[i])}"
        groups.setdefault(sid, []).append((data[f"kpts_{i}"], data[f"y_{i}"]))
    print(f"  [MCFD 로드] 시나리오 그룹 {len(groups)}개 (총 {n_videos}개 카메라 시퀀스) 로드")
    return groups


def load_custom_by_subject(
    npz_path: str,
    trainval_subjects: tuple[str, ...] = ("p1", "p2", "p3"),
    test_subjects: tuple[str, ...] = ("p4",),
):
    data = np.load(npz_path, allow_pickle=True)
    n_videos = int(data["n_videos"])
    subjects = data["subjects"]

    tv_seqs, te_seqs = [], []
    for i in range(n_videos):
        subj = str(subjects[i])
        item = (data[f"kpts_{i}"], data[f"y_{i}"])
        if subj in test_subjects:
            te_seqs.append(item)
        elif subj in trainval_subjects:
            tv_seqs.append(item)

    print(f"  [커스텀 분리] Train/Val({','.join(trainval_subjects)})={len(tv_seqs)}개 | Test({','.join(test_subjects)})={len(te_seqs)}개")
    return tv_seqs, te_seqs


def split_groups_stratified(
    groups: dict[str, list[tuple[np.ndarray, np.ndarray]]],
    train_ratio: float = 0.82,
    seed: int = 42,
):
    fall_keys, norm_keys = [], []
    for gid, seqs in sorted(groups.items()):
        has_fall = any(np.any(y > 0) for _, y in seqs)
        (fall_keys if has_fall else norm_keys).append(gid)

    rng = np.random.default_rng(seed)
    rng.shuffle(fall_keys)
    rng.shuffle(norm_keys)

    def _split_tv(keys):
        n_tr = int(len(keys) * train_ratio)
        return keys[:n_tr], keys[n_tr:]

    f_tr, f_va = _split_tv(fall_keys)
    n_tr, n_va = _split_tv(norm_keys)

    def _collect(keys):
        out = []
        for k in keys:
            out.extend(groups[k])
        return out

    return _collect(f_tr + n_tr), _collect(f_va + n_va)


def split_custom_train_val(custom_tv_seqs, val_ratio: float = 0.2, seed: int = 42):
    fall_items, norm_items = [], []
    for item in custom_tv_seqs:
        _, y = item
        (fall_items if np.any(y > 0) else norm_items).append(item)

    rng = np.random.default_rng(seed)
    rng.shuffle(fall_items)
    rng.shuffle(norm_items)

    def _cut(items):
        n_va = max(1, int(round(len(items) * val_ratio))) if len(items) >= 3 else 0
        return items[:-n_va] if n_va > 0 else items, items[-n_va:] if n_va > 0 else []

    tr_f, va_f = _cut(fall_items)
    tr_n, va_n = _cut(norm_items)
    return tr_f + tr_n, va_f + va_n


def build_sliding_windows(
    seq_pairs,
    window_size: int = WINDOW_SIZE,
    stride: int = STRIDE,
    augment_flip: bool = False,
    repeat: int = 1,
):
    X_win, y_win = [], []
    for _ in range(max(1, repeat)):
        for kpts, y in seq_pairs:
            if len(kpts) < window_size:
                continue
            variants = [kpts, flip_keypoints(kpts)] if augment_flip else [kpts]
            for k_var in variants:
                X = extract_math_features(k_var)  # (T, 42)
                for s in range(0, len(X) - window_size + 1, stride):
                    wx = X[s : s + window_size]
                    wy = y[s : s + window_size]
                    X_win.append(wx.T)
                    y_win.append(int(wy[-1]))
    return np.asarray(X_win, dtype=np.float32), np.asarray(y_win, dtype=np.int64)


def concat_splits(splits: list[tuple[np.ndarray, np.ndarray]]):
    Xs = [x for x, _ in splits if len(x) > 0]
    ys = [y for _, y in splits if len(y) > 0]
    return np.concatenate(Xs, axis=0), np.concatenate(ys, axis=0)


def main():
    for path, name in [(LE2I_NPZ, "Le2i"), (URFALL_NPZ, "UR Fall"), (CUSTOM_NPZ, "Custom"), (MCFD_NPZ, "MCFD")]:
        if not os.path.exists(path):
            raise FileNotFoundError(f"{name} 관절 파일 없음: {path}")

    le2i_groups = load_le2i_groups(LE2I_NPZ)
    ur_groups = load_urfall_groups(URFALL_NPZ)
    mcfd_groups = load_mcfd_groups(MCFD_NPZ)
    custom_tv, custom_te = load_custom_by_subject(
        CUSTOM_NPZ, trainval_subjects=("p1", "p2", "p3"), test_subjects=("p4",)
    )

    le_tr, le_va = split_groups_stratified(le2i_groups, train_ratio=0.82, seed=42)
    ur_tr, ur_va = split_groups_stratified(ur_groups, train_ratio=0.82, seed=42)
    mc_tr, mc_va = split_groups_stratified(mcfd_groups, train_ratio=0.82, seed=42)
    cu_tr, cu_va = split_custom_train_val(custom_tv, val_ratio=0.2, seed=42)

    print(
        f"[시퀀스 배정 완료]\n"
        f"  Le2i   : Train={len(le_tr)}, Val={len(le_va)}\n"
        f"  UR Fall: Train={len(ur_tr)}, Val={len(ur_va)}\n"
        f"  MCFD   : Train={len(mc_tr)}, Val={len(mc_va)}\n"
        f"  Custom : Train={len(cu_tr)}, Val={len(cu_va)}, Test(p4)={len(custom_te)}"
    )

    # 공개 3대 데이터셋(Le2i + UR Fall + MCFD) 윈도우 생성
    pub_tr = build_sliding_windows(le_tr + ur_tr + mc_tr, stride=STRIDE, augment_flip=True, repeat=1)
    pub_va = build_sliding_windows(le_va + ur_va + mc_va, stride=STRIDE, augment_flip=False, repeat=1)

    # 커스텀 데이터셋 윈도우 생성 (현장 각도/자세 유지 위해 stride=1 + 3배 오버샘플링)
    cu_tr_win = build_sliding_windows(cu_tr, stride=1, augment_flip=True, repeat=3)
    cu_va_win = build_sliding_windows(cu_va, stride=1, augment_flip=False, repeat=1)
    cu_te_win = build_sliding_windows(custom_te, stride=1, augment_flip=False, repeat=1)

    X_train, y_train = concat_splits([pub_tr, cu_tr_win])
    X_val, y_val = concat_splits([pub_va, cu_va_win])
    X_test, y_test = cu_te_win

    np.savez_compressed(
        PROCESSED_PATH,
        X_train=X_train, y_train=y_train,
        X_val=X_val,     y_val=y_val,
        X_test=X_test,   y_test=y_test,
    )

    print(f"\n[완료] 4대 데이터셋 통합(T={WINDOW_SIZE}) 저장 -> {PROCESSED_PATH}")
    for name, X_arr, y_arr in [("Train", X_train, y_train), ("Val", X_val, y_val), ("Test(p4)", X_test, y_test)]:
        counts = np.bincount(y_arr, minlength=NUM_CLASSES)
        dist_str = ", ".join(f"{CLASS_NAMES[c]}={counts[c]}" for c in range(NUM_CLASSES))
        print(f"  [{name:8s}] X={X_arr.shape}, y={y_arr.shape} | {dist_str}")


if __name__ == "__main__":
    main()