"""
fall_training/step2_extract_pose.py
-----------------------------------
[역할]
1단계(`step1_clean_10fps.py`)에서 정제한 Le2i 10 FPS `.mp4` 영상들로부터
Ultralytics YOLO Pose 모델로 프레임별 최고 신뢰도 1인의 COCO 17관절 `(x, y, conf)`을 추출해
`data/processed/stage2_keypoints.npz`에 저장합니다. (`SAVE_VIS=True` 시 스켈레톤 검증 영상도 생성)
"""

import os
import cv2
import numpy as np
from tqdm import tqdm
from ultralytics import YOLO

from configs.config import (
    BASE_DIR,
    PROCESSED_DIR,
    POSE_PT_PATH,
    IMG_SIZE,
    CONF_THRESH,
    IOU_THRESH,
    TARGET_FPS,
    CLASS_NAMES,
)

VIS_DIR = os.path.join(BASE_DIR, "data", "2_pose_vis")
os.makedirs(VIS_DIR, exist_ok=True)
SAVE_VIS = False  # 빠르게 관절 추출부터 하려면 False, 시각화 영상도 만들려면 True

# COCO 17관절 스켈레톤 연결 엣지 및 3클래스 시각화 색상(BGR)
SKELETON = [
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),
    (5, 11), (6, 12), (11, 12),
    (11, 13), (13, 15), (12, 14), (14, 16),
]
LABEL_COLORS = {
    0: (0, 220, 0),    # normal (초록)
    1: (0, 165, 255),  # falling (주황)
    2: (0, 0, 255),    # fallen (빨강)
}


def draw_pose_and_label(frame: np.ndarray, kpts: np.ndarray, label: int, frame_idx: int) -> np.ndarray:
    """
    단일 프레임 위에 17관절 스켈레톤과 현재 3클래스 정답 라벨 배너를 그려 시각화 이미지를 반환합니다.

    - 입력 (Input):
      * frame     : np.ndarray — BGR 프레임 이미지
      * kpts      : np.ndarray, shape `(17, 3)` — 관절 `(x, y, conf)`
      * label     : int — 프레임 정답 클래스 (`0=normal, 1=falling, 2=fallen`)
      * frame_idx : int — 현재 프레임 인덱스
    - 처리 역할: `CONF_THRESH` 초과 관절·뼈대 렌더링 및 좌상단 상태 텍스트 오버레이
    - 출력 (Output): np.ndarray — 시각화된 BGR 프레임 복사본
    """
    vis = frame.copy()
    color = LABEL_COLORS.get(label, (0, 220, 0))
    status_text = f"Frame {frame_idx:03d} | {CLASS_NAMES[label].upper()} ({label})"

    for i, j in SKELETON:
        if kpts[i, 2] > CONF_THRESH and kpts[j, 2] > CONF_THRESH:
            pt1 = (int(kpts[i, 0]), int(kpts[i, 1]))
            pt2 = (int(kpts[j, 0]), int(kpts[j, 1]))
            cv2.line(vis, pt1, pt2, color, 2)

    for k in range(17):
        if kpts[k, 2] > CONF_THRESH:
            cv2.circle(vis, (int(kpts[k, 0]), int(kpts[k, 1])), 3, (255, 255, 0), -1)

    cv2.rectangle(vis, (5, 5), (290, 32), (0, 0, 0), -1)
    cv2.putText(vis, status_text, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)
    return vis


def main():
    """
    `stage1_meta.npz`에 등록된 정제 영상 전체를 배치(16프레임) 추론해 관절 시퀀스를 `stage2_keypoints.npz`로 저장합니다.

    - 입력 (Input): 없음 (`data/processed/stage1_meta.npz` 및 `POSE_PT_PATH` 참조)
    - 처리 역할:
      1) 영상별 프레임을 16장 단위 미니배치로 YOLO Pose 추론해 신뢰도 최고 1인 관절 `(17, 3)` 추출
      2) 미검출 프레임은 0-배열 `(17, 3)`로 패딩해 라벨 시퀀스 길이를 정합 유지
      3) `SAVE_VIS=True`인 경우 `data/2_pose_vis/`에 스켈레톤 오버레이 `.mp4` 저장
    - 출력 (Output): None (`data/processed/stage2_keypoints.npz` 저장)
    """
    pt_src = POSE_PT_PATH if os.path.exists(POSE_PT_PATH) else "yolo11n-pose.pt"
    pose_model = YOLO(pt_src)

    s1 = np.load(os.path.join(PROCESSED_DIR, "stage1_meta.npz"), allow_pickle=True)
    n_videos = int(s1["n_videos"])
    clean_paths = s1["clean_paths"]
    rel_paths = s1["rel_paths"]

    stage2_dict = {}
    valid_rel_paths = []
    valid_idx = 0

    for i in tqdm(range(n_videos), desc="2단계: 관절 추출"):
        vid_path = str(clean_paths[i])
        rel_path = str(rel_paths[i])
        labels = s1[f"y_{i}"]

        cap = cv2.VideoCapture(vid_path)
        frames = []
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            frames.append(frame)
        cap.release()

        if len(frames) == 0:
            continue

        # 추론 속도 확보를 위해 16프레임 배치로 YOLO Pose 실행 후 박스 신뢰도 최고 1인 관절만 선택
        kpts_seq = []
        for b in range(0, len(frames), 16):
            results = pose_model(
                frames[b : b + 16], imgsz=IMG_SIZE, conf=CONF_THRESH, iou=IOU_THRESH, verbose=False
            )
            for res in results:
                if res.keypoints is None or res.boxes is None or len(res.boxes) == 0:
                    kpts_seq.append(np.zeros((17, 3), dtype=np.float32))
                    continue
                kpts = res.keypoints.data.cpu().numpy()
                best_idx = int(res.boxes.conf.argmax().item()) if len(kpts) > 1 else 0
                kpts_seq.append(kpts[best_idx] if len(kpts) > 0 else np.zeros((17, 3), dtype=np.float32))

        kpts_seq = np.array(kpts_seq, dtype=np.float32)
        stage2_dict[f"kpts_{valid_idx}"] = kpts_seq
        stage2_dict[f"y_{valid_idx}"] = labels[: len(kpts_seq)]
        valid_rel_paths.append(rel_path)
        valid_idx += 1

        if SAVE_VIS:
            vis_out_path = os.path.join(VIS_DIR, rel_path)
            os.makedirs(os.path.dirname(vis_out_path), exist_ok=True)
            h, w = frames[0].shape[:2]
            writer = cv2.VideoWriter(vis_out_path, cv2.VideoWriter_fourcc(*"mp4v"), float(TARGET_FPS), (w, h))
            for t, (frm, kpt, lbl) in enumerate(zip(frames, kpts_seq, labels)):
                writer.write(draw_pose_and_label(frm, kpt, int(lbl), t))
            writer.release()

    stage2_dict["n_videos"] = np.array(valid_idx)
    stage2_dict["rel_paths"] = np.array(valid_rel_paths)

    out_npz = os.path.join(PROCESSED_DIR, "stage2_keypoints.npz")
    np.savez_compressed(out_npz, **stage2_dict)
    print(f"2단계 완료 ({valid_idx}개): 관절 저장 완료 -> {out_npz}")


if __name__ == "__main__":
    main()