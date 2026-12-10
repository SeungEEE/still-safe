import os
import re
import glob
import subprocess
import cv2
import numpy as np
import imageio_ffmpeg
from tqdm import tqdm

from configs.config import BASE_DIR, PROCESSED_DIR, TARGET_FPS

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
LE2I_DIR = os.path.join(BASE_DIR, "data", "raw_le2i")
CLEAN_DIR = os.path.join(BASE_DIR, "data", "1_clean_10fps")
os.makedirs(CLEAN_DIR, exist_ok=True)
os.makedirs(PROCESSED_DIR, exist_ok=True)


def get_orig_fps(vid_path: str) -> float:
    res = subprocess.run(
        [FFMPEG_EXE, "-hide_banner", "-i", vid_path],
        capture_output=True, text=True, encoding="utf-8", errors="ignore"
    )
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", res.stderr)
    return float(m.group(1)) if m else 0.0


def get_fall_range(vid_path: str) -> tuple[int, int]:
    norm_path = vid_path.replace(os.sep, "/")
    candidates = [
        norm_path.replace("/Videos/", "/Annotation_files/").replace(".avi", ".txt"),
        norm_path.replace("/Videos/", "/Annotations_files/").replace(".avi", ".txt"),
    ]
    ann_path = next((p for p in candidates if os.path.exists(p)), None)
    if ann_path is None:
        return 0, 0
    with open(ann_path, encoding="utf-8", errors="ignore") as f:
        lines = [line.strip() for line in f if line.strip()]
    if len(lines) < 2:
        return 0, 0
    try:
        return int(lines[0]), int(lines[1])
    except ValueError:
        return 0, 0


def main():
    if not os.path.exists(LE2I_DIR):
        raise FileNotFoundError(f"데이터 폴더가 없습니다: {LE2I_DIR}")

    vid_files = sorted(glob.glob(os.path.join(LE2I_DIR, "**", "*.avi"), recursive=True))
    print(f"원본 영상 발견: {len(vid_files)}개")

    stage1_dict = {}
    clean_paths, rel_paths = [], []
    idx = 0
    fall_vid_count = 0

    for vid_path in tqdm(vid_files, desc="1단계: 10FPS 정제 및 3클래스 라벨 매칭"):
        orig_fps = get_orig_fps(vid_path)
        if orig_fps <= 0:
            continue

        rel_path = os.path.relpath(vid_path, LE2I_DIR).replace(".avi", ".mp4")
        out_path = os.path.join(CLEAN_DIR, rel_path)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)

        if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
            subprocess.run(
                [FFMPEG_EXE, "-y", "-loglevel", "error", "-i", vid_path,
                 "-an", "-r", str(TARGET_FPS), "-c:v", "libx264", "-pix_fmt", "yuv420p", out_path],
                check=False
            )

        fall_start, fall_end = get_fall_range(vid_path)
        cap = cv2.VideoCapture(out_path)
        labels = []
        t_idx = 0
        while True:
            ret, _ = cap.read()
            if not ret:
                break
            orig_idx = int(round(t_idx * (orig_fps / float(TARGET_FPS)))) + 1
            if fall_start <= 0 or orig_idx < fall_start:
                labels.append(0)  # Normal
            elif orig_idx <= fall_end:
                labels.append(1)  # Falling
            else:
                labels.append(2)  # Fallen (쓰러진 뒤 바닥에 누워 있는 구간)
            t_idx += 1
        cap.release()

        if len(labels) < 20:
            continue

        y_arr = np.array(labels, dtype=np.int64)
        if np.any(y_arr > 0):
            fall_vid_count += 1

        stage1_dict[f"y_{idx}"] = y_arr
        clean_paths.append(out_path)
        rel_paths.append(rel_path)
        idx += 1

    stage1_dict["n_videos"] = np.array(idx)
    stage1_dict["clean_paths"] = np.array(clean_paths)
    stage1_dict["rel_paths"] = np.array(rel_paths)

    out_npz = os.path.join(PROCESSED_DIR, "stage1_meta.npz")
    np.savez_compressed(out_npz, **stage1_dict)
    print(f"1단계 완료: 총 {idx}개 (낙상 포함 {fall_vid_count}개 / 정상 전용 {idx - fall_vid_count}개) -> {out_npz}")


if __name__ == "__main__":
    main()