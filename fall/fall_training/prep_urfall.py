import os
import re
import csv
import glob
import cv2
import numpy as np
import onnxruntime as ort
from tqdm import tqdm

from configs.config import (
    BASE_DIR,
    POSE_ONNX_PATH,
    PROCESSED_DIR,
    WINDOW_SIZE,
    TARGET_FPS,
    CONF_THRESH,
    IOU_THRESH,
)
from core.preprocess import preprocess_frame, decode_pose_yolo, extract_math_features

RAW_URFALL_DIR = os.path.join(BASE_DIR, "data", "raw_urfall")
IMG_DIR = os.path.join(RAW_URFALL_DIR, "rgb")
CSV_DIR = os.path.join(RAW_URFALL_DIR, "csv")
OUT_NPZ = os.path.join(PROCESSED_DIR, "urfall_3cls_10fps.npz")

URFALL_ORIG_FPS = 30.0  # UR Fall RGB 시퀀스 원본 FPS


def load_urfall_csv_labels(csv_dir: str) -> dict[str, dict[int, int]]:
    """
    urfall-cam0-falls.csv, urfall-cam0-adls.csv 파싱
    반환: { "fall-01": {frame_num(1-based): label_3cls(0/1/2), ...}, ... }
    """
    seq_labels: dict[str, dict[int, int]] = {}
    for fname in ("urfall-cam0-falls.csv", "urfall-cam0-adls.csv"):
        fpath = os.path.join(csv_dir, fname)
        if not os.path.exists(fpath):
            raise FileNotFoundError(f"라벨 CSV 없음: {fpath}")

        with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
            reader = csv.reader(f)
            for row in reader:
                if len(row) < 3:
                    continue
                seq_key = row[0].strip()
                try:
                    frame_num = int(row[1].strip())
                    raw_lbl = int(row[2].strip())
                except ValueError:
                    continue
                if raw_lbl not in (-1, 0, 1):
                    continue
                # UR Fall (-1, 0, 1) -> StillSafe 3클래스 (0: normal, 1: falling, 2: fallen)
                seq_labels.setdefault(seq_key, {})[frame_num] = raw_lbl + 1

    return seq_labels


def parse_frame_number(path: str) -> int:
    m = re.search(r"(\d+)\.png$", os.path.basename(path), flags=re.IGNORECASE)
    return int(m.group(1)) if m else -1


def map_label_for_frame(
    frame_idx_0based: int,
    total_frames: int,
    frame_map: dict[int, int],
    is_cam1: bool,
) -> int:
    """
    cam0: 1-based 프레임 번호로 직접 조회 (누락 시 가장 가까운 프레임 라벨 보간)
    cam1: cam0 프레임 길이에 비례 매칭하여 동기화
    """
    if not frame_map:
        return 0
    max_cam0_f = max(frame_map.keys())
    if is_cam1 and total_frames > 1:
        target_f = int(round(frame_idx_0based * (max_cam0_f - 1) / (total_frames - 1))) + 1
    else:
        target_f = frame_idx_0based + 1

    if target_f in frame_map:
        return frame_map[target_f]
    nearest_f = min(frame_map.keys(), key=lambda k: abs(k - target_f))
    return frame_map[nearest_f]


def extract_best_kpts_onnx(sess_yolo, yolo_in: str, frame: np.ndarray) -> np.ndarray:
    """배포용 yolo11n-pose.onnx로 가장 신뢰도 높은 1명의 관절 (17, 3) 추출"""
    _, ratio, (padl, padt), x = preprocess_frame(frame)
    raw_onnx = sess_yolo.run(None, {yolo_in: x})[0]
    boxes, scores, kpts = decode_pose_yolo(raw_onnx, conf_thr=CONF_THRESH, iou_thr=IOU_THRESH)
    if len(kpts) == 0:
        return np.zeros((17, 3), dtype=np.float32)

    best_idx = int(np.argmax(scores))
    best_kpts = kpts[best_idx].copy().astype(np.float32)
    best_kpts[:, 0] = (best_kpts[:, 0] - padl) / ratio
    best_kpts[:, 1] = (best_kpts[:, 1] - padt) / ratio
    return best_kpts


def main():
    os.makedirs(PROCESSED_DIR, exist_ok=True)
    csv_labels = load_urfall_csv_labels(CSV_DIR)
    print(f"[라벨 로드 완료] 총 {len(csv_labels)}개 이벤트 라벨 확보")

    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_yolo = ort.InferenceSession(POSE_ONNX_PATH, so, providers=["CPUExecutionProvider"])
    yolo_in = sess_yolo.get_inputs()[0].name

    seq_dirs = sorted(
        d for d in glob.glob(os.path.join(IMG_DIR, "*")) if os.path.isdir(d)
    )
    if not seq_dirs:
        raise RuntimeError(f"압축 해제된 RGB 폴더가 없습니다: {IMG_DIR}")

    step_ratio = URFALL_ORIG_FPS / float(TARGET_FPS)  # 30 / 10 = 3.0

    save_dict = {}
    seq_names, event_ids = [], []
    total_counts = np.zeros(3, dtype=np.int64)
    adl_with_lying = []
    valid_idx = 0

    for sdir in tqdm(seq_dirs, desc="UR Fall 10FPS 전처리 & 관절 추출"):
        seq_name = os.path.basename(sdir)  # 예: fall-01-cam0-rgb, adl-12-cam0-rgb
        m = re.match(r"^((?:fall|adl)-\d+)-cam([01])-rgb$", seq_name)
        if not m:
            continue
        event_id, cam_id = m.group(1), m.group(2)
        is_cam1 = (cam_id == "1")

        png_files = sorted(
            glob.glob(os.path.join(sdir, "**", "*.png"), recursive=True),
            key=parse_frame_number,
        )
        n_total = len(png_files)
        if n_total == 0:
            continue

        frame_map = csv_labels.get(event_id, {})

        # 30 FPS -> 10 FPS 균일 샘플링 인덱스 계산
        sampled_indices = []
        k = 0
        while True:
            orig_i = int(round(k * step_ratio))
            if orig_i >= n_total:
                break
            sampled_indices.append(orig_i)
            k += 1

        if len(sampled_indices) < WINDOW_SIZE:
            continue

        kpts_list, labels_list = [], []
        for orig_i in sampled_indices:
            frame = cv2.imread(png_files[orig_i])
            if frame is None:
                continue
            kpts = extract_best_kpts_onnx(sess_yolo, yolo_in, frame)
            lbl = map_label_for_frame(orig_i, n_total, frame_map, is_cam1=is_cam1)
            kpts_list.append(kpts)
            labels_list.append(lbl)

        if len(kpts_list) < WINDOW_SIZE:
            continue

        kpts_seq = np.asarray(kpts_list, dtype=np.float32)    # (T, 17, 3)
        feats_seq = extract_math_features(kpts_seq)           # (T, 38)
        y_seq = np.asarray(labels_list, dtype=np.int64)       # (T,)

        if event_id.startswith("adl-") and np.any(y_seq == 2):
            adl_with_lying.append((seq_name, int(np.sum(y_seq == 2))))

        save_dict[f"kpts_{valid_idx}"] = kpts_seq
        save_dict[f"X_{valid_idx}"] = feats_seq
        save_dict[f"y_{valid_idx}"] = y_seq
        seq_names.append(seq_name)
        event_ids.append(event_id)
        total_counts += np.bincount(y_seq, minlength=3)
        valid_idx += 1

    save_dict["n_videos"] = np.array(valid_idx, dtype=np.int64)
    save_dict["seq_names"] = np.array(seq_names)
    save_dict["event_ids"] = np.array(event_ids)
    np.savez_compressed(OUT_NPZ, **save_dict)

    print(f"\n[완료] {OUT_NPZ} 저장됨")
    print(f"  - 총 시퀀스 수: {valid_idx}개")
    print(f"  - 클래스별 10FPS 프레임 수: Normal(0)={total_counts[0]}, Falling(1)={total_counts[1]}, Fallen(2)={total_counts[2]}")
    if adl_with_lying:
        print(f"  - 참고(누움 라벨 2가 포함된 ADL): {adl_with_lying}")


if __name__ == "__main__":
    main()