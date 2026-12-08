"""
core/preprocess.py
------------------
[역할]
1. Stage 1 (YOLO Pose ONNX) 입출력 전·후처리 (letterbox, 디코딩, IoU/IoS NMS)
2. Stage 2 (ST-GCN / ARFDNet ONNX) 입력용 42차원 수학·원근 피처 생성
3. FallStateTracker(상태 머신)용 기하학 정보(geom) 및 안정화 움직임 좌표(motion_xy) 산출
"""

import cv2
import numpy as np
from configs.config import CONF_THRESH, PERSON_CONF_THRESH, IOU_THRESH, IMG_SIZE, NUM_FEATURES

IOS_NON_STANDING_ASPECT_MAX = 1.35
IOS_SCORE_MARGIN_NON_STANDING = 0.25
IOS_SCORE_MARGIN_STANDING = 0.15

MIN_MOTION_SCALE_PX = 30.0
MOTION_DIAG_RATIO = 0.35


def get_joint_center(
    xy: np.ndarray,
    conf: np.ndarray,
    i1: int,
    i2: int,
    thr: float = CONF_THRESH,
):
    """좌/우 대칭 관절 쌍의 중심점 계산 (한쪽만 검출되면 살아있는 쪽 좌표 사용)"""
    v1, v2 = conf[i1] > thr, conf[i2] > thr
    if v1 and v2:
        return (xy[i1] + xy[i2]) * 0.5, True
    if v1:
        return xy[i1], True
    if v2:
        return xy[i2], True
    return None, False


def extract_math_features(
    kpts_seq: np.ndarray,
    prev_head_y=None,
    return_state: bool = False,
    frame_shape: tuple[int, int] = (368, 640),
):
    """
    학습/추론 공용 42차원 특징 추출 (Stage 2 ONNX 입력 규격: (T, 42)).
      - [0:34]  : 17개 관절의 골반 원점·척추 길이 정규화 좌표 (x, y)
      - [34]    : torso_angle (라디안, 0=수직 기립, pi/2=수평 누움)
      - [35]    : aspect_ratio (유효 관절 바운딩박스 높이/너비 비율 H/W)
      - [36]    : vy (머리/어깨 y좌표 프레임 간 하강 속도, 척추 길이 정규화)
      - [37]    : rel_height ((발목 y - 어깨 y) / 척추 길이, 기립 시 큰 양수)
      - [38]    : shoulder_ratio (어깨 너비 / 척추 길이 — 정면 축 누움 시 급증)
      - [39]    : torso_box_ratio (척추 길이 / 전체 관절 높이 — 상하 원근 압축 비율)
      - [40]    : box_aspect (전체 관절 박스 높이 / 너비)
      - [41]    : hip_y_norm (골반 y / 프레임 높이 — 바닥 근접 단서)
    """
    T = len(kpts_seq)
    feats = np.zeros((T, NUM_FEATURES), dtype=np.float32)
    frame_h = float(frame_shape[0]) if (frame_shape is not None and len(frame_shape) >= 2) else 368.0

    for t in range(T):
        kpts = kpts_seq[t]
        xy, conf = kpts[:, :2], kpts[:, 2]

        if np.sum(conf > CONF_THRESH) < 4:
            prev_head_y = None
            continue

        shoulder, ok_s = get_joint_center(xy, conf, 5, 6, CONF_THRESH)
        hip, ok_h = get_joint_center(xy, conf, 11, 12, CONF_THRESH)
        ankle, ok_a = get_joint_center(xy, conf, 15, 16, CONF_THRESH)

        if not (ok_s and ok_h):
            prev_head_y = None
            continue

        torso_vec = shoulder - hip
        torso_len = float(np.linalg.norm(torso_vec))
        if torso_len < 1e-3:
            prev_head_y = None
            continue

        # 1) 골반 원점 / 척추 길이 정규화 좌표 [0:34]
        norm_xy = (xy - hip) / torso_len
        norm_xy[conf <= CONF_THRESH] = 0.0
        feats[t, :34] = np.clip(norm_xy, -5.0, 5.0).flatten()

        # 2) 몸통 기울기 각도 [34]
        dx, dy = float(torso_vec[0]), float(torso_vec[1])
        torso_angle = float(np.arctan2(abs(dx), max(-dy, 1e-3)))

        # 3) 관절 분포 종횡비 [35]
        valid_xy = xy[conf > CONF_THRESH]
        w = float(np.max(valid_xy[:, 0]) - np.min(valid_xy[:, 0]))
        h = float(np.max(valid_xy[:, 1]) - np.min(valid_xy[:, 1]))
        aspect_ratio = float(np.clip(h / (w + 1e-6), 0.0, 10.0))

        # 4) 머리 하강 속도 [36]
        head_y = float(xy[0, 1]) if conf[0] > CONF_THRESH else float(shoulder[1])
        vy = (
            float(np.clip((head_y - prev_head_y) / torso_len, -5.0, 5.0))
            if prev_head_y is not None
            else 0.0
        )
        prev_head_y = head_y

        # 5) 어깨 대비 발목 상대 높이 [37]
        rel_height = (
            float(np.clip((ankle[1] - shoulder[1]) / torso_len, -5.0, 5.0))
            if ok_a
            else 0.0
        )

        # 6) 원근 요약 피처 4종 [38:42]
        if conf[5] > CONF_THRESH and conf[6] > CONF_THRESH:
            shoulder_w = float(np.linalg.norm(xy[5] - xy[6]))
            shoulder_ratio = float(np.clip(shoulder_w / (torso_len + 1e-6), 0.0, 4.0))
        else:
            shoulder_ratio = 0.0

        torso_box_ratio = float(np.clip(torso_len / (h + 1e-6), 0.0, 2.0))
        box_aspect = float(np.clip(h / (w + 1e-6), 0.0, 5.0))
        hip_y_norm = float(np.clip(hip[1] / (frame_h + 1e-6), 0.0, 1.0))

        feats[t, 34:] = [
            torso_angle,
            aspect_ratio,
            vy,
            rel_height,
            shoulder_ratio,
            torso_box_ratio,
            box_aspect,
            hip_y_norm,
        ]

    if return_state:
        return feats, prev_head_y
    return feats


def iou(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    box = np.asarray(box, dtype=float)
    boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
    x1 = np.maximum(box[0], boxes[:, 0])
    y1 = np.maximum(box[1], boxes[:, 1])
    x2 = np.minimum(box[2], boxes[:, 2])
    y2 = np.minimum(box[3], boxes[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area_box = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    area_boxes = np.clip(boxes[:, 2] - boxes[:, 0], 0, None) * np.clip(boxes[:, 3] - boxes[:, 1], 0, None)
    return inter / (area_box + area_boxes - inter + 1e-6)


def ios(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    box = np.asarray(box, dtype=float)
    boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
    x1 = np.maximum(box[0], boxes[:, 0])
    y1 = np.maximum(box[1], boxes[:, 1])
    x2 = np.minimum(box[2], boxes[:, 2])
    y2 = np.minimum(box[3], boxes[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area_box = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    area_boxes = np.clip(boxes[:, 2] - boxes[:, 0], 0, None) * np.clip(boxes[:, 3] - boxes[:, 1], 0, None)
    return inter / (np.minimum(area_box, area_boxes) + 1e-6)


def nms(
    boxes: np.ndarray,
    scores: np.ndarray,
    iou_thr: float = IOU_THRESH,
    ios_thr: float = 0.80,
) -> np.ndarray:
    boxes = np.asarray(boxes, dtype=float)
    scores = np.asarray(scores, dtype=float)
    if len(boxes) == 0:
        return np.array([], dtype=int)

    order = np.argsort(-scores)
    keep = []
    while order.size > 0:
        i = order[0]
        keep.append(i)
        rest = order[1:]
        if rest.size == 0:
            break
        order = rest[iou(boxes[i], boxes[rest]) <= iou_thr]

    if len(keep) <= 1 or ios_thr <= 0:
        return np.array(keep, dtype=int)

    keep = np.array(keep, dtype=int)
    areas = np.clip(boxes[keep, 2] - boxes[keep, 0], 0, None) * np.clip(
        boxes[keep, 3] - boxes[keep, 1], 0, None
    )
    area_order = np.argsort(-areas)
    final_keep = []
    suppressed = np.zeros(len(keep), dtype=bool)

    for idx in range(len(area_order)):
        a = area_order[idx]
        if suppressed[a]:
            continue
        final_keep.append(keep[a])
        rem = area_order[idx + 1:]
        rem = rem[~suppressed[rem]]
        if rem.size == 0:
            continue

        large_box = boxes[keep[a]]
        large_w = max(float(large_box[2] - large_box[0]), 1e-6)
        large_h = max(float(large_box[3] - large_box[1]), 0.0)
        is_non_standing_large = (large_h / large_w) < IOS_NON_STANDING_ASPECT_MAX

        ov_ios = ios(large_box, boxes[keep[rem]])
        if is_non_standing_large:
            is_nested = (ov_ios > ios_thr) & (
                scores[keep[rem]] < scores[keep[a]] + IOS_SCORE_MARGIN_NON_STANDING
            )
        else:
            is_nested = (ov_ios > ios_thr) & (
                scores[keep[rem]] < scores[keep[a]] - IOS_SCORE_MARGIN_STANDING
            )
        suppressed[rem[is_nested]] = True

    final_keep = np.array(final_keep, dtype=int)
    return final_keep[np.argsort(-scores[final_keep])]


def decode_pose_yolo(
    out: np.ndarray,
    conf_thr: float = CONF_THRESH,
    iou_thr: float = IOU_THRESH,
):
    arr = np.asarray(out)

    if arr.ndim == 3 and arr.shape[2] == 57:
        p = arr[0]
        conf = p[:, 4]
        m = conf > conf_thr
        if not np.any(m):
            return (
                np.empty((0, 4), dtype=np.float32),
                np.empty((0,), dtype=np.float32),
                np.empty((0, 17, 3), dtype=np.float32),
            )
        boxes = p[m, :4].astype(np.float32)
        scores = conf[m].astype(np.float32)
        kpts = p[m, 6:].reshape(-1, 17, 3).astype(np.float32)
        keep = nms(boxes, scores, iou_thr)
        return boxes[keep], scores[keep], kpts[keep]

    p = arr[0].T
    boxes_c = p[:, :4]
    conf = p[:, 4]
    kpts = p[:, 5:].reshape(-1, 17, 3)

    m = conf > conf_thr
    if not np.any(m):
        return (
            np.empty((0, 4), dtype=np.float32),
            np.empty((0,), dtype=np.float32),
            np.empty((0, 17, 3), dtype=np.float32),
        )

    cx, cy, w, h = boxes_c[m].T
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1).astype(np.float32)
    scores = conf[m].astype(np.float32)
    kpts_m = kpts[m].astype(np.float32)
    keep = nms(boxes, scores, iou_thr)
    return boxes[keep], scores[keep], kpts_m[keep]


def letterbox(img: np.ndarray, size: int = IMG_SIZE, color: int = 114):
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nw, nh = round(w * r), round(h * r)
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    top, left = (size - nh) // 2, (size - nw) // 2
    out = np.full((size, size, 3), color, dtype=np.uint8)
    out[top:top + nh, left:left + nw] = resized
    return out, r, (left, top)


def preprocess_frame(frame: np.ndarray, size: int = IMG_SIZE):
    lb, ratio, (padl, padt) = letterbox(frame, size=size)
    x = (lb[..., ::-1].transpose(2, 0, 1)[None] / 255.0).astype(np.float32)
    return lb, ratio, (padl, padt), x


def extract_person_step(
    kpts: np.ndarray,
    prev_head_y: float | None = None,
    frame_shape: tuple[int, int] = (368, 640),
):
    """실시간 단일 인원 관절(17, 3) 1프레임 -> (42D 모델 입력 피처, 상태 머신용 geom, next_head_y)"""
    feats, next_head_y = extract_math_features(
        kpts[None, ...],
        prev_head_y=prev_head_y,
        return_state=True,
        frame_shape=frame_shape,
    )
    feat_vec = feats[0]
    xy, conf = kpts[:, :2], kpts[:, 2]
    valid_joints = conf > CONF_THRESH
    is_valid_geom = bool(np.any(feat_vec != 0))
    norm_xy = feat_vec[:34].reshape(17, 2)

    motion_xy = np.zeros((17, 2), dtype=np.float32)
    if is_valid_geom:
        shoulder, ok_s = get_joint_center(xy, conf, 5, 6, CONF_THRESH)
        hip, ok_h = get_joint_center(xy, conf, 11, 12, CONF_THRESH)
        if ok_s and ok_h:
            torso_len = float(np.linalg.norm(shoulder - hip))
            valid_xy = xy[valid_joints]
            kpt_w = float(np.max(valid_xy[:, 0]) - np.min(valid_xy[:, 0]))
            kpt_h = float(np.max(valid_xy[:, 1]) - np.min(valid_xy[:, 1]))
            kpt_diag = float(np.hypot(kpt_w, kpt_h))
            motion_scale = max(torso_len, MOTION_DIAG_RATIO * kpt_diag, MIN_MOTION_SCALE_PX)
            raw_rel = (xy - hip) / motion_scale
            raw_rel[~valid_joints] = 0.0
            motion_xy = np.clip(raw_rel, -5.0, 5.0).astype(np.float32)

    has_ankle = bool(valid_joints[15] or valid_joints[16])
    has_lower_body = bool(np.any(valid_joints[13:17]))

    if valid_joints[15] and valid_joints[16]:
        ankle_below_hip = float(0.5 * (norm_xy[15, 1] + norm_xy[16, 1]))
    elif valid_joints[15]:
        ankle_below_hip = float(norm_xy[15, 1])
    elif valid_joints[16]:
        ankle_below_hip = float(norm_xy[16, 1])
    else:
        ankle_below_hip = 0.0

    shin_drops = []
    shin_degs = []
    for k_idx, a_idx in ((13, 15), (14, 16)):
        if valid_joints[k_idx] and valid_joints[a_idx]:
            s_dx = abs(float(norm_xy[a_idx, 0] - norm_xy[k_idx, 0]))
            s_dy = float(norm_xy[a_idx, 1] - norm_xy[k_idx, 1])
            shin_drops.append(s_dy)
            shin_degs.append(90.0 if s_dy <= 1e-3 else float(np.degrees(np.arctan2(s_dx, s_dy))))

    has_shin = len(shin_drops) > 0
    shin_drop = float(np.mean(shin_drops)) if has_shin else 0.0
    shin_deg = float(np.mean(shin_degs)) if has_shin else 90.0

    geom = {
        "valid": is_valid_geom,
        "valid_joints": valid_joints,
        "norm_xy": norm_xy,
        "motion_xy": motion_xy,
        "torso_deg": float(np.degrees(feat_vec[34])),
        "aspect_ratio": float(feat_vec[35]),
        "rel_height": float(feat_vec[37]),
        "has_ankle": has_ankle,
        "has_lower_body": has_lower_body,
        "ankle_below_hip": ankle_below_hip,
        "has_shin": has_shin,
        "shin_drop": shin_drop,
        "shin_deg": shin_deg,
    }
    return feat_vec, geom, next_head_y


def decode_all_people(raw_onnx: np.ndarray, padl: float, padt: float, ratio: float):
    boxes, scores, kpts = decode_pose_yolo(
        raw_onnx,
        conf_thr=PERSON_CONF_THRESH,
        iou_thr=IOU_THRESH,
    )
    if len(boxes) == 0:
        return (
            np.empty((0, 4), dtype=np.float32),
            np.empty((0,), dtype=np.float32),
            np.empty((0, 17, 3), dtype=np.float32),
        )
    boxes = (boxes - np.array([padl, padt, padl, padt], dtype=np.float32)) / ratio
    kpts = kpts.copy()
    kpts[..., 0] = (kpts[..., 0] - padl) / ratio
    kpts[..., 1] = (kpts[..., 1] - padt) / ratio
    return boxes, scores, kpts