"""
fall_training/prep_custom.py
----------------------------
[역할]
`label_custom.py`로 생성한 `data/processed/custom_labels.json`과 원본 커스텀 영상(`data/raw_custom/`)을 매칭해
`10 FPS` 균일 샘플링 후 배포용 Pose ONNX(`POSE_ONNX_PATH`)로 17관절과 38차원 피처를 추출하여
`data/processed/custom_3cls_10fps.npz`에 저장합니다.
"""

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
    """
    `label_custom.py`와 완전히 동일한 타임스탬프 규칙으로 영상을 `10 FPS` 균일 샘플링합니다.

    - 입력 (Input): vid_path (str — 영상 경로), target_fps (float, 기본 `TARGET_FPS=10.0`)
    - 처리 역할: 라벨링 시점과 프레임 인덱스가 1:1 일치하도록 동일한 `dt` 누적 방식 적용
    - 출력 (Output): `list[np.ndarray]` — 샘플링된 BGR 프레임 리스트
    """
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
    """
    배포용 Stage 1 Pose ONNX 모델로 단일 프레임에서 최고 신뢰도 1인의 관절 `(17, 3)`을 원본 좌표계로 추출합니다.

    - 입력 (Input):
      * sess_yolo : ort.InferenceSession — 로드된 Pose ONNX 세션
      * yolo_in   : str                  — 모델 입력 텐서 이름
      * frame     : np.ndarray           — BGR 프레임
    - 처리 역할: `preprocess_frame`(letterbox) -> ONNX 추론 -> `decode_pose_yolo` -> letterbox 패딩·비율 역변환
    - 출력 (Output): np.ndarray, shape `(17, 3)`, dtype float32 (미검출 시 0-배열)
    """
    _, ratio, (padl, padt), x = preprocess_frame(frame)
    raw_onnx = sess_yolo.run(None, {yolo_in: x})[0]
    boxes, scores, kpts = decode_pose_yolo(raw_onnx, conf_thr=CONF_THRESH, iou_thr=IOU_THRESH)
    if len(kpts) == 0:
        return np.zeros((17, 3), dtype=np.float32)

    best_idx = int(np.argmax(scores))
    best_kpts = kpts[best_idx].copy().astype(np.float32)
    # letterbox 320x320 좌표를 원본 프레임 픽셀 좌표계로 복원
    best_kpts[:, 0] = (best_kpts[:, 0] - padl) / ratio
    best_kpts[:, 1] = (best_kpts[:, 1] - padt) / ratio
    return best_kpts


def parse_subject_id(rel_key: str) -> str:
    """
    영상 상대 경로의 최상위 하위 폴더명(예: `p1/video.mp4` -> `"p1"`)을 피험자 ID로 추출합니다.

    - 입력 (Input): rel_key (str — `data/raw_custom` 기준 상대 경로)
    - 처리 역할: 피험자 단위 Train/Val(`p1~p3`) vs Test(`p4`) 격리 분할용 식별자 생성
    - 출력 (Output): str — 피험자 ID (하위 폴더가 없으면 `"unknown"`)
    """
    parts = rel_key.replace("\\", "/").split("/")
    return parts[0] if len(parts) > 1 else "unknown"


def main():
    """
    `custom_labels.json`에 저장된 모든 단일 인원 커스텀 영상을 전처리해 `custom_3cls_10fps.npz`를 생성합니다.

    - 입력 (Input): 없음 (`custom_labels.json`, `data/raw_custom/`, `POSE_ONNX_PATH` 참조)
    - 처리 역할:
      1) 다인원(`two`) 영상 및 `WINDOW_SIZE` 미만 영상 제외
      2) 프레임별 Pose ONNX 관절 `(T, 17, 3)` 및 38D 피처 `(T, 38)` 추출
      3) 피험자별 영상 수와 클래스별/마스킹(`-1`) 프레임 분포 요약 출력 및 압축 `.npz` 저장
    - 출력 (Output): None (`data/processed/custom_3cls_10fps.npz` 저장)
    """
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

        # 디코딩 프레임 수와 저장된 라벨 길이가 미세하게 다를 수 있으므로 짧은 쪽으로 정렬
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