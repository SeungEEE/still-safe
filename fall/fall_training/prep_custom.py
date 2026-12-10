import os
import json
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

DEFAULT_RAW_DIR = os.path.join(BASE_DIR, "data", "raw_custom")
LABELS_JSON_PATH = os.path.join(PROCESSED_DIR, "custom_labels.json")
OUT_NPZ = os.path.join(PROCESSED_DIR, "custom_3cls_10fps.npz")


def load_frames_10fps(vid_path: str, target_fps: float = float(TARGET_FPS)) -> list[np.ndarray]:
    cap = cv2.VideoCapture(vid_path)
    if not cap.isOpened():
        return []

    raw_fps = cap.get(cv2.CAP_PROP_FPS)
    src_fps = float(raw_fps) if (raw_fps and raw_fps > 0) else 15.0
    dt = 1.0 / target_fps
    next_sec = 0.0
    raw_idx = 0
    frames = []

    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        vid_sec = raw_idx / src_fps
        raw_idx += 1
        if vid_sec + 1e-6 < next_sec:
            continue
        while next_sec <= vid_sec + 1e-6:
            next_sec += dt
        frames.append(frame)

    cap.release()
    return frames


def extract_best_kpts_onnx(sess_yolo, yolo_in: str, frame: np.ndarray) -> np.ndarray:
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


def parse_subject_id(rel_key: str) -> str:
    parts = rel_key.replace("\\", "/").split("/")
    return parts[0] if len(parts) > 1 else "unknown"


def main():
    if not os.path.exists(LABELS_JSON_PATH):
        raise FileNotFoundError(f"라벨 파일이 없습니다: {LABELS_JSON_PATH}")

    with open(LABELS_JSON_PATH, "r", encoding="utf-8") as f:
        saved_labels = json.load(f)

    if not saved_labels:
        raise RuntimeError("저장된 라벨 항목이 비어 있습니다.")

    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_yolo = ort.InferenceSession(POSE_ONNX_PATH, so, providers=["CPUExecutionProvider"])
    yolo_in = sess_yolo.get_inputs()[0].name

    os.makedirs(PROCESSED_DIR, exist_ok=True)
    save_dict = {}
    rel_keys, subjects = [], []
    total_counts = np.zeros(3, dtype=np.int64)
    masked_frames = 0
    valid_idx = 0

    for rel_key, item in tqdm(sorted(saved_labels.items()), desc="커스텀 10FPS 관절 & 피처 추출"):
        if "two" in rel_key.lower():
            continue

        vid_path = os.path.join(DEFAULT_RAW_DIR, rel_key.replace("/", os.sep))
        if not os.path.exists(vid_path):
            print(f"[경고] 영상 파일 없음 (건너뜀): {vid_path}")
            continue

        frames = load_frames_10fps(vid_path, target_fps=float(TARGET_FPS))
        raw_lbls = np.asarray(item.get("labels", []), dtype=np.int64)
        n_len = min(len(frames), len(raw_lbls))
        if n_len < WINDOW_SIZE:
            continue

        frames = frames[:n_len]
        y_seq = raw_lbls[:n_len]

        kpts_list = [extract_best_kpts_onnx(sess_yolo, yolo_in, frm) for frm in frames]
        kpts_seq = np.asarray(kpts_list, dtype=np.float32)  # (T, 17, 3)
        feats_seq = extract_math_features(kpts_seq)         # (T, 38)

        save_dict[f"kpts_{valid_idx}"] = kpts_seq
        save_dict[f"X_{valid_idx}"] = feats_seq
        save_dict[f"y_{valid_idx}"] = y_seq
        rel_keys.append(rel_key)
        subjects.append(parse_subject_id(rel_key))

        masked_frames += int(np.sum(y_seq < 0))
        valid_y = y_seq[y_seq >= 0]
        if len(valid_y) > 0:
            total_counts += np.bincount(valid_y, minlength=3)
        valid_idx += 1

    save_dict["n_videos"] = np.array(valid_idx, dtype=np.int64)
    save_dict["rel_keys"] = np.array(rel_keys)
    save_dict["subjects"] = np.array(subjects)
    np.savez_compressed(OUT_NPZ, **save_dict)

    print(f"\n[완료] {OUT_NPZ} 저장됨")
    print(f"  - 유효 커스텀 영상 수: {valid_idx}개")
    print(f"  - 피험자별 영상 수: { {s: subjects.count(s) for s in sorted(set(subjects))} }")
    print(
        f"  - 클래스별 프레임 수: Normal(0)={total_counts[0]}, "
        f"Falling(1)={total_counts[1]}, Fallen(2)={total_counts[2]} (마스킹 제외={masked_frames})"
    )


if __name__ == "__main__":
    main()