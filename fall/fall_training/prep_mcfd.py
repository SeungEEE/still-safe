"""
fall_training/prep_mcfd.py
--------------------------
[역할]
MCFD(Multiple Cameras Fall Dataset, 24시나리오 × 8대 다각도 카메라)의 `.avi` 영상에
공식 Technical Report 및 Erratum 기준 카메라 간 프레임 지연(delay)을 보정해 3클래스 라벨을 매핑하고,
`10 FPS` 균일 샘플링 + 배포용 Pose ONNX 관절·피처 추출 결과를 `data/processed/mcfd_3cls_10fps.npz`로 저장합니다.
"""

import os
import re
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

RAW_MCFD_DIR = os.path.join(BASE_DIR, "data", "raw_mcfd")
SCENARIOS_DIR = os.path.join(RAW_MCFD_DIR, "scenarios")
OUT_NPZ = os.path.join(PROCESSED_DIR, "mcfd_3cls_10fps.npz")

# Technical Report p.16 Fig.3 + Erratum (Scenario 5, Cam 5: 187 -> 18)
# key: scenario_num (1..24), value: [cam1, cam2, cam3, cam4, cam5, cam6, cam7, cam8]
MCFD_DELAYS: dict[int, list[int]] = {
    1:  [3, 3, 8, 4, 23, 6, 6, 0],
    2:  [25, 40, 0, 16, 18, 33, 33, 6],
    3:  [12, 16, 8, 16, 35, 20, 20, 0],
    4:  [72, 79, 78, 0, 68, 82, 83, 56],
    5:  [17, 24, 5, 11, 18, 26, 28, 0],   # Erratum: 187 -> 18
    6:  [0, 100, 106, 90, 89, 103, 104, 89],
    7:  [28, 14, 16, 0, 1, 17, 18, 20],
    8:  [92, 79, 0, 81, 64, 81, 82, 56],
    9:  [18, 9, 1, 19, 13, 11, 12, 0],
    10: [14, 15, 19, 33, 12, 17, 19, 0],
    11: [23, 4, 20, 14, 0, 6, 7, 12],
    12: [21, 6, 13, 8, 0, 3, 7, 0],
    13: [16, 33, 0, 7, 27, 27, 36, 13],
    14: [49, 36, 38, 0, 29, 29, 7, 14],
    15: [15, 19, 19, 15, 34, 40, 23, 0],
    16: [23, 29, 0, 2, 12, 9, 3, 3],
    17: [21, 26, 15, 0, 10, 0, 29, 18],
    18: [99, 105, 86, 0, 84, 108, 109, 77],
    19: [19, 27, 16, 19, 5, 29, 0, 20],
    20: [25, 9, 3, 10, 10, 4, 5, 0],
    21: [20, 30, 22, 3, 8, 33, 32, 0],
    22: [0, 46, 51, 41, 53, 46, 47, 34],
    23: [31, 52, 52, 45, 54, 60, 50, 0],
    24: [3, 36, 7, 0, 37, 10, 33, 1],
}

# Technical Report p.17-22 + Erratum-MCF.pdf (2025.11.28)
# key: scenario_num, value: (ref_cam_1based, [(start_f, end_f, orig_pos_code), ...])
# orig_pos_code: 2=Falling -> 1, 3=Lying on ground -> 2, others -> 0
MCFD_ANNOTATIONS: dict[int, tuple[int, list[tuple[int, int, int]]]] = {
    1:  (8, [(874, 1011, 1), (1012, 1079, 6), (1080, 1108, 2), (1109, 1285, 3)]),
    2:  (4, [(308, 394, 1), (395, 425, 2), (426, 600, 3)]),  # Erratum
    3:  (8, [(380, 590, 1), (591, 625, 2), (626, 784, 3)]),
    4:  (6, [(230, 287, 1), (288, 314, 2), (315, 380, 3), (381, 600, 6), (601, 638, 2), (639, 780, 3)]),
    5:  (8, [(288, 310, 1), (311, 336, 2), (337, 450, 3)]),
    6:  (1, [(325, 582, 1), (583, 629, 2), (630, 750, 3)]),
    7:  (6, [(330, 490, 1), (491, 520, 2), (521, 680, 3)]),  # Erratum
    8:  (4, [(144, 350, 1), (351, 380, 2), (381, 520, 3)]),  # Erratum
    9:  (8, [(310, 472, 1), (473, 505, 5), (506, 576, 7), (577, 627, 6), (628, 651, 2), (652, 760, 3)]),
    10: (8, [(315, 461, 1), (462, 511, 5), (512, 530, 2), (531, 680, 3)]),
    11: (7, [(378, 463, 1), (464, 489, 2), (490, 600, 3)]),
    12: (8, [(355, 604, 1), (605, 653, 2), (654, 770, 3)]),
    13: (4, [(301, 430, 1), (431, 476, 5), (477, 525, 7), (526, 636, 5), (637, 717, 8),
             (718, 822, 6), (823, 863, 2), (864, 960, 3)]),
    14: (6, [(372, 590, 1), (591, 620, 5), (621, 929, 8), (930, 1019, 6),
             (1020, 1060, 2), (1061, 1115, 3)]),  # Erratum
    15: (8, [(363, 486, 1), (487, 530, 5), (531, 630, 7), (631, 754, 6), (755, 787, 2), (788, 870, 3)]),
    16: (4, [(380, 455, 1), (456, 488, 5), (489, 530, 4), (531, 568, 6), (569, 629, 5),
             (630, 645, 4), (646, 670, 6), (671, 731, 5), (732, 817, 7), (818, 890, 6),
             (891, 940, 2), (941, 1000, 3)]),
    17: (6, [(251, 315, 1), (316, 340, 5), (341, 361, 4), (362, 388, 6), (389, 410, 5),
             (411, 430, 4), (431, 460, 6), (461, 531, 5), (532, 620, 7), (621, 729, 6),
             (730, 770, 2), (771, 860, 3)]),
    18: (6, [(301, 480, 1), (481, 520, 5), (521, 655, 7), (656, 684, 6),
             (685, 710, 2), (711, 740, 3)]),  # Erratum
    19: (7, [(255, 498, 1), (499, 600, 2), (601, 770, 3)]),
    20: (8, [(301, 544, 1), (545, 672, 2), (673, 800, 3)]),
    21: (8, [(408, 537, 1), (538, 608, 5), (609, 794, 7), (795, 863, 6), (864, 901, 2), (902, 1040, 3)]),
    22: (1, [(317, 586, 1), (587, 685, 5), (686, 737, 7), (738, 766, 6), (767, 808, 2), (809, 930, 3)]),
    23: (8, [(393, 662, 1), (663, 688, 5), (689, 710, 4), (711, 744, 6), (745, 1519, 1),
             (1520, 1595, 2), (1596, 1661, 6), (1662, 1730, 1), (1731, 1769, 5), (1770, 1839, 4),
             (1840, 1886, 6), (1887, 2645, 1), (2646, 2698, 5), (2699, 2958, 8), (2959, 3035, 6),
             (3036, 3156, 1), (3157, 3237, 5), (3238, 3416, 8), (3417, 3573, 6), (3574, 3614, 2),
             (3615, 3745, 6), (3746, 3795, 5), (3796, 4042, 4), (4043, 4105, 6), (4106, 4204, 1),
             (4205, 4264, 5), (4265, 4440, 7), (4441, 4527, 6), (4528, 5200, 1)]),
    24: (6, [(350, 3500, 1)]),  # 순수 일상 동작 시나리오 (낙상 없음)
}


def map_mcfd_frame_label(scen_id: int, cam_id: int, frame_idx_0based: int) -> int:
    """
    MCFD 카메라별 시작 지연(delay)을 기준 카메라(`ref_cam`) 타임라인으로 보정해 StillSafe 3클래스 라벨을 반환합니다.

    - 입력 (Input):
      * scen_id          : int — 시나리오 번호 (`1 ~ 24`)
      * cam_id           : int — 카메라 번호 (`1 ~ 8`)
      * frame_idx_0based : int — 해당 카메라 영상의 0-based 프레임 인덱스
    - 처리 역할: `f_ref = (frame_idx + 1) - delay[cam] + delay[ref_cam]` 변환 후 구간 코드(`2->Falling(1)`, `3->Fallen(2)`, 그 외 `Normal(0)`) 매핑
    - 출력 (Output): int — 3클래스 라벨 (`0=Normal, 1=Falling, 2=Fallen`)
    """
    ref_cam, segments = MCFD_ANNOTATIONS[scen_id]
    delays = MCFD_DELAYS[scen_id]
    f_cam_1based = frame_idx_0based + 1
    f_ref = f_cam_1based - delays[cam_id - 1] + delays[ref_cam - 1]

    for s_f, e_f, pos_code in segments:
        if s_f <= f_ref <= e_f:
            if pos_code == 2:
                return 1  # Falling
            if pos_code == 3:
                return 2  # Fallen
            return 0
    return 0


def extract_best_kpts_onnx(sess_yolo, yolo_in: str, frame: np.ndarray) -> np.ndarray:
    """
    배포용 Pose ONNX 모델로 단일 프레임에서 최고 신뢰도 1인의 관절 `(17, 3)`을 원본 픽셀 좌표계로 추출합니다.

    - 입력 (Input): sess_yolo (`ort.InferenceSession`), yolo_in (`str`), frame (`np.ndarray`)
    - 처리 역할: `preprocess_frame` -> ONNX 추론 -> `decode_pose_yolo` -> letterbox 역변환
    - 출력 (Output): np.ndarray, shape `(17, 3)`, dtype float32 (미검출 시 0-배열)
    """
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
    """
    `data/raw_mcfd/scenarios/` 하위 모든 `chuteXX/camY.avi`를 10 FPS 전처리해 `mcfd_3cls_10fps.npz`를 생성합니다.

    - 입력 (Input): 없음 (`data/raw_mcfd/scenarios/**/cam*.avi` 및 `POSE_ONNX_PATH` 참조)
    - 처리 역할:
      1) 경로에서 시나리오(`chuteXX`) 및 카메라(`camY`) 번호 파싱
      2) 원본 FPS(기본 30 FPS) -> `10 FPS` 균일 샘플링 시점마다 관절 추출 및 동기화 지연 보정 라벨 부여
      3) 시나리오 그룹 누수 차단 분할용 `scenario_ids` 메타데이터와 함께 압축 `.npz` 저장
    - 출력 (Output): None (`data/processed/mcfd_3cls_10fps.npz` 저장)
    """
    os.makedirs(PROCESSED_DIR, exist_ok=True)
    avi_files = sorted(glob.glob(os.path.join(SCENARIOS_DIR, "**", "cam*.avi"), recursive=True))
    if not avi_files:
        raise RuntimeError(f"MCFD avi 파일을 찾을 수 없습니다: {SCENARIOS_DIR}")

    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_yolo = ort.InferenceSession(POSE_ONNX_PATH, so, providers=["CPUExecutionProvider"])
    yolo_in = sess_yolo.get_inputs()[0].name

    save_dict = {}
    seq_names, scenario_ids = [], []
    total_counts = np.zeros(3, dtype=np.int64)
    valid_idx = 0

    for avi_path in tqdm(avi_files, desc="MCFD 10FPS 전처리 & 관절 추출"):
        norm_p = avi_path.replace(os.sep, "/")
        m_scen = re.search(r"chute(\d{2})", norm_p, flags=re.IGNORECASE)
        m_cam = re.search(r"cam(\d+)\.avi$", norm_p, flags=re.IGNORECASE)
        if not m_scen or not m_cam:
            continue

        scen_id = int(m_scen.group(1))
        cam_id = int(m_cam.group(1))
        if scen_id not in MCFD_ANNOTATIONS or not (1 <= cam_id <= 8):
            continue

        cap = cv2.VideoCapture(avi_path)
        if not cap.isOpened():
            continue

        orig_fps = cap.get(cv2.CAP_PROP_FPS)
        if orig_fps <= 1.0 or orig_fps > 120.0:
            orig_fps = 30.0  # MCFD 표준 30 FPS
        step_ratio = orig_fps / float(TARGET_FPS)

        kpts_list, labels_list = [], []
        frame_i = 0
        next_sample_k = 0
        next_target_i = 0

        while True:
            ret, frame = cap.read()
            if not ret:
                break
            if frame_i == next_target_i:
                kpts = extract_best_kpts_onnx(sess_yolo, yolo_in, frame)
                lbl = map_mcfd_frame_label(scen_id, cam_id, frame_i)
                kpts_list.append(kpts)
                labels_list.append(lbl)
                next_sample_k += 1
                next_target_i = int(round(next_sample_k * step_ratio))
            frame_i += 1
        cap.release()

        if len(kpts_list) < WINDOW_SIZE:
            continue

        kpts_seq = np.asarray(kpts_list, dtype=np.float32)    # (T, 17, 3)
        feats_seq = extract_math_features(kpts_seq)           # (T, 42)
        y_seq = np.asarray(labels_list, dtype=np.int64)       # (T,)

        save_dict[f"kpts_{valid_idx}"] = kpts_seq
        save_dict[f"X_{valid_idx}"] = feats_seq
        save_dict[f"y_{valid_idx}"] = y_seq
        seq_names.append(f"chute{scen_id:02d}_cam{cam_id}")
        scenario_ids.append(f"chute{scen_id:02d}")
        total_counts += np.bincount(y_seq, minlength=3)
        valid_idx += 1

    save_dict["n_videos"] = np.array(valid_idx, dtype=np.int64)
    save_dict["seq_names"] = np.array(seq_names)
    save_dict["scenario_ids"] = np.array(scenario_ids)
    np.savez_compressed(OUT_NPZ, **save_dict)

    print(f"\n[완료] {OUT_NPZ} 저장됨")
    print(f"  - 총 시퀀스 수: {valid_idx}개 (24 시나리오 × 8 카메라)")
    print(
        f"  - 클래스별 10FPS 프레임 수: Normal(0)={total_counts[0]}, "
        f"Falling(1)={total_counts[1]}, Fallen(2)={total_counts[2]}"
    )


if __name__ == "__main__":
    main()

# python -m train_pipeline.prep_mcfd