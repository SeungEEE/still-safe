"""
fall_training/step1_clean_10fps.py
----------------------------------
[역할]
Le2i Fall Detection 원본 `.avi` 영상에서 오디오를 제거하고 목표 프레임률(`10 FPS`) `.mp4`로 정제한 뒤,
원본 어노테이션(`.txt`)의 낙상 시작/종료 프레임 번호를 10 FPS 인덱스에 매칭해
3클래스 라벨(`0=Normal, 1=Falling, 2=Fallen`)을 `data/processed/stage1_meta.npz`에 저장합니다.
"""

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
    """
    `ffmpeg` 메타데이터 출력(stderr)에서 원본 `.avi` 영상의 FPS 값을 정규식으로 파싱합니다.

    - 입력 (Input): vid_path (str — 원본 영상 경로)
    - 처리 역할: OpenCV 헤더 오독 방지를 위해 `ffmpeg -i`의 `... fps` 문자열 직접 추출
    - 출력 (Output): float — 원본 FPS (파싱 실패 시 `0.0`)
    """
    res = subprocess.run(
        [FFMPEG_EXE, "-hide_banner", "-i", vid_path],
        capture_output=True, text=True, encoding="utf-8", errors="ignore"
    )
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", res.stderr)
    return float(m.group(1)) if m else 0.0


def get_fall_range(vid_path: str) -> tuple[int, int]:
    """
    Le2i 영상 경로에 대응하는 어노테이션 `.txt` 파일에서 낙상 시작/종료 원본 프레임 번호(1-based)를 읽습니다.

    - 입력 (Input): vid_path (str — 원본 `.avi` 영상 경로)
    - 처리 역할: 폴더명 변형(`Annotation_files` / `Annotations_files`)을 모두 탐색해 첫 2줄 정수를 파싱
    - 출력 (Output): `(fall_start: int, fall_end: int)` — 정상 전용 영상이거나 파일 부재 시 `(0, 0)`
    """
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
    """
    Le2i 전체 `.avi` 영상을 `10 FPS` `.mp4`로 일괄 변환하고 프레임별 3클래스 라벨을 `stage1_meta.npz`로 저장합니다.

    - 입력 (Input): 없음 (`data/raw_le2i/**/*.avi` 및 대응 `.txt` 어노테이션 참조)
    - 처리 역할:
      1) `ffmpeg`로 오디오 제거(`-an`) + `10 FPS` H.264(`libx264`, `yuv420p`) 재인코딩 (기존 정상 파일은 재사용)
      2) 10 FPS 프레임 인덱스 `t_idx`를 원본 프레임 번호 `orig_idx`로 역산해 `Normal(0)`/`Falling(1)`/`Fallen(2)` 부여
      3) 윈도우 최소 길이(`20프레임`) 미만 영상 제외 후 압축 `.npz` 저장
    - 출력 (Output): None (`data/1_clean_10fps/**/*.mp4`, `data/processed/stage1_meta.npz`)
    """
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

        # 10 FPS 정제 영상이 없거나 0바이트일 때만 ffmpeg 트랜스코딩 수행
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
            # 10 FPS 프레임 인덱스(0-based)를 원본 FPS 기준 1-based 프레임 번호로 환산해 구간 매핑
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