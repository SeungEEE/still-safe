"""
fall_training/step3_build_dataset.py
------------------------------------
[역할]
4대 데이터셋(`Le2i`, `UR Fall`, `MCFD`, `Custom`)의 10 FPS 관절 `.npz` 파일을 통합하고,
영상·이벤트·시나리오·피험자(`p1~p3` Train/Val vs `p4` 미지 피험자 Test) 단위로 누수(Data Leakage) 없이 분할한 뒤
공용 `extract_math_features()`(38D)와 슬라이딩 윈도우(`T=20`)를 적용해 `data/processed/stage3_dataset.npz`를 구축합니다.
"""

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

# COCO 17관절 좌/우 대칭 쌍 (좌우 반전 증강 시 인덱스 스왑 대상)
FLIP_PAIRS = [(1, 2), (3, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 16)]


def flip_keypoints(kpts_seq: np.ndarray) -> np.ndarray:
    """
    관절 시퀀스 `(T, 17, 3)`의 유효 관절 x좌표 부호를 반전하고 좌/우 대칭 관절 인덱스를 스왑합니다.

    - 입력 (Input): kpts_seq — np.ndarray, shape `(T, 17, 3)` (`[x, y, conf]`)
    - 처리 역할: `conf > 0`인 유효 관절만 `-x` 반전(미검출 0좌표 보존) 후 `FLIP_PAIRS` 교환
    - 출력 (Output): np.ndarray, shape `(T, 17, 3)` — 좌우 반전된 복사본
    """
    flipped = kpts_seq.copy()
    valid = flipped[:, :, 2] > 0
    flipped[:, :, 0] = np.where(valid, -flipped[:, :, 0], 0.0)
    for l_idx, r_idx in FLIP_PAIRS:
        flipped[:, [l_idx, r_idx]] = flipped[:, [r_idx, l_idx]]
    return flipped


def load_le2i_groups(npz_path: str) -> dict[str, list[tuple[np.ndarray, np.ndarray]]]:
    """
    Le2i `stage2_keypoints.npz`를 개별 영상 단위 그룹 딕셔너리로 로드합니다.

    - 입력 (Input): npz_path (str)
    - 출력 (Output): `dict[str, list[tuple[kpts, y]]]` — `{ "le2i_0000": [(kpts, y)], ... }`
    """
    data = np.load(npz_path, allow_pickle=True)
    n_videos = int(data["n_videos"])
    return {f"le2i_{i:04d}": [(data[f"kpts_{i}"], data[f"y_{i}"])] for i in range(n_videos)}


def load_urfall_groups(npz_path: str) -> dict[str, list[tuple[np.ndarray, np.ndarray]]]:
    """
    UR Fall `urfall_3cls_10fps.npz`를 이벤트 단위(`cam0`+`cam1` 묶음)로 로드하고 모호한 ADL을 정제합니다.

    - 입력 (Input): npz_path (str)
    - 처리 역할: `adl-*` 중 바닥에 눕는 동작(`label==2`)이 섞인 모호 시퀀스는 오탐 유발 방지를 위해 제외하고,
                 나머지 ADL은 전체 `Normal(0)`으로 정규화해 동일 이벤트의 다중 카메라를 한 그룹에 배정
    - 출력 (Output): `dict[str, list[tuple[kpts, y]]]`
    """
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
    """
    MCFD `mcfd_3cls_10fps.npz`를 시나리오(`chute01~24`) 단위 그룹으로 묶어 8대 카메라를 동일 분할에 배정합니다.

    - 입력 (Input): npz_path (str)
    - 처리 역할: 같은 시나리오의 서로 다른 카메라가 Train과 Val에 갈라지는 데이터 누수 원천 차단
    - 출력 (Output): `dict[str, list[tuple[kpts, y]]]`
    """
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
    """
    커스텀 데이터셋을 피험자 ID 기준으로 Train/Val 풀(`p1~p3`)과 미지 피험자 Test(`p4`)로 분리합니다.

    - 입력 (Input):
      * npz_path          : str             — `custom_3cls_10fps.npz` 경로
      * trainval_subjects : tuple[str, ...] — 학습·검증에 사용할 피험자 ID 목록
      * test_subjects     : tuple[str, ...] — 최종 평가 전용 격리 피험자 ID 목록
    - 출력 (Output): `(tv_seqs: list[tuple], te_seqs: list[tuple])`
    """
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
    """
    낙상 포함 그룹과 정상 전용 그룹을 각각 계층(Stratified) 셔플해 Train/Val 시퀀스 리스트로 분할합니다.

    - 입력 (Input): groups (`dict`), train_ratio (float, 기본 0.82), seed (int, 기본 42)
    - 처리 역할: 그룹 경계를 유지한 채 낙상/정상 비율을 보존해 Train과 Val에 분배
    - 출력 (Output): `(train_seqs: list[tuple], val_seqs: list[tuple])`
    """
    fall_keys, norm_keys = [], []
    for gid, seqs in sorted(groups.items()):
        has_fall = any(np.any(y > 0) for _, y in seqs)
        (fall_keys if has_fall else norm_keys).append(gid)

    rng = np.random.default_rng(seed)
    rng.shuffle(fall_keys)
    rng.shuffle(norm_keys)

    def _split_tv(keys):
        """셔플된 키 목록을 `train_ratio` 기준으로 Train/Val 슬라이스로 분리합니다."""
        n_tr = int(len(keys) * train_ratio)
        return keys[:n_tr], keys[n_tr:]

    f_tr, f_va = _split_tv(fall_keys)
    n_tr, n_va = _split_tv(norm_keys)

    def _collect(keys):
        """선택된 그룹 키에 속한 모든 시퀀스 튜플을 단일 리스트로 펼칩니다."""
        out = []
        for k in keys:
            out.extend(groups[k])
        return out

    return _collect(f_tr + n_tr), _collect(f_va + n_va)


def split_custom_train_val(custom_tv_seqs, val_ratio: float = 0.2, seed: int = 42):
    """
    커스텀 Train/Val 풀(`p1~p3`)을 낙상/정상 계층 비율을 유지해 Train과 Val로 분리합니다.

    - 입력 (Input): custom_tv_seqs (`list[tuple]`), val_ratio (float, 기본 0.2), seed (int, 기본 42)
    - 출력 (Output): `(train_seqs: list[tuple], val_seqs: list[tuple])`
    """
    fall_items, norm_items = [], []
    for item in custom_tv_seqs:
        _, y = item
        (fall_items if np.any(y > 0) else norm_items).append(item)

    rng = np.random.default_rng(seed)
    rng.shuffle(fall_items)
    rng.shuffle(norm_items)

    def _cut(items):
        """항목 수가 3개 이상일 때 최소 1개 이상을 검증 셋으로 절단합니다."""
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
    """
    관절 시퀀스 목록에서 38D 피처를 추출하고 길이 `window_size`의 시계열 윈도우 배열 `(N, 38, T)`를 생성합니다.

    - 입력 (Input):
      * seq_pairs    : list[tuple[kpts, y]] — 관절 시퀀스와 프레임 라벨 쌍 목록
      * window_size  : int  — 슬라이딩 윈도우 프레임 길이 (기본 `WINDOW_SIZE=20`)
      * stride       : int  — 윈도우 이동 보폭 (공개셋 기본 2, 커스텀 1)
      * augment_flip : bool — True이면 좌우 반전 시퀀스도 함께 윈도우 생성
      * repeat       : int  — 도메인 비중 보정을 위한 오버샘플링 반복 횟수 (커스텀 Train=3)
    - 처리 역할: 각 윈도우를 `(C, T)` 형상으로 전치하고 마지막 프레임 라벨 `wy[-1]`을 윈도우 정답으로 할당
    - 출력 (Output): `(X_win: np.ndarray (N, C, T) float32, y_win: np.ndarray (N,) int64)`
    """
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
    """
    비어 있지 않은 여러 `(X, y)` 분할 튜플을 배치 축(`axis=0`)으로 병합합니다.

    - 입력 (Input): splits — `list[tuple[np.ndarray, np.ndarray]]`
    - 출력 (Output): `(X_cat: np.ndarray, y_cat: np.ndarray)`
    """
    Xs = [x for x, _ in splits if len(x) > 0]
    ys = [y for _, y in splits if len(y) > 0]
    return np.concatenate(Xs, axis=0), np.concatenate(ys, axis=0)


def main():
    """
    4대 데이터셋 `.npz`를 로드·분할·윈도우화해 최종 통합 학습 데이터셋(`stage3_dataset.npz`)을 생성합니다.

    - 입력 (Input): 없음 (`stage2_keypoints.npz`, `urfall_3cls_10fps.npz`, `mcfd_3cls_10fps.npz`, `custom_3cls_10fps.npz`)
    - 처리 역할: 공개 3대셋(`train_ratio=0.82`) + 커스텀(`p1~p3` Train/Val 8:2, `p4` Test) 분할 후 윈도우 구축 및 클래스 분포 출력
    - 출력 (Output): None (`PROCESSED_PATH` 저장)
    """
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