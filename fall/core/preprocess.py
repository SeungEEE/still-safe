import cv2
import numpy as np
from configs.config import WINDOW_SIZE, CONF_THRESH, PERSON_CONF_THRESH, IOU_THRESH, IMG_SIZE
from collections import deque


def get_joint_center(
        xy: np.ndarray,
        conf: np.ndarray,
        i1: int,
        i2: int,
        thr: float = CONF_THRESH
        ):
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
        return_state: bool = False
        ):
    T = len(kpts_seq)
    feats = np.zeros((T, 38), dtype=np.float32)

    for t in range(T):
        kpts = kpts_seq[t]
        xy, conf = kpts[:, :2], kpts[:, 2]

        if np.sum(conf > CONF_THRESH) < 4:
            prev_head_y = None
            continue

        shoulder, ok_s = get_joint_center(xy, conf, 5, 6, CONF_THRESH)
        hip, ok_h      = get_joint_center(xy, conf, 11, 12, CONF_THRESH)
        ankle, ok_a    = get_joint_center(xy, conf, 15, 16, CONF_THRESH)

        if not (ok_s and ok_h):
            prev_head_y = None
            continue

        torso_vec = shoulder - hip
        torso_len = float(np.linalg.norm(torso_vec))
        if torso_len < 1e-3:
            prev_head_y = None
            continue

        norm_xy = (xy - hip) / torso_len
        norm_xy[conf <= CONF_THRESH] = 0.0
        feats[t, :34] = np.clip(norm_xy, -5.0, 5.0).flatten()

        dx, dy = float(torso_vec[0]), float(torso_vec[1])
        torso_angle = float(np.arctan2(abs(dx), max(-dy, 1e-3)))

        valid_xy = xy[conf > CONF_THRESH]
        w = float(np.max(valid_xy[:, 0]) - np.min(valid_xy[:, 0]))
        h = float(np.max(valid_xy[:, 1]) - np.min(valid_xy[:, 1]))
        aspect_ratio = float(np.clip(h / (w + 1e-6), 0.0, 10.0))

        head_y = float(xy[0, 1]) if conf[0] > CONF_THRESH else float(shoulder[1])
        vy = float(np.clip((head_y - prev_head_y) / torso_len, -5.0, 5.0)) if prev_head_y is not None else 0.0
        prev_head_y = head_y

        rel_height = float(np.clip((ankle[1] - shoulder[1]) / torso_len, -5.0, 5.0)) if ok_a else 0.0
        feats[t, 34:] = [torso_angle, aspect_ratio, vy, rel_height]

    if return_state:
        return feats, prev_head_y
    return feats


def iou(
        box: np.ndarray,    # (4, )
        boxes: np.ndarray   # (N, 4)
    ):
    """
        box를 기준으로 boxes들의 iou를 계산
        nms에서 중복 박스 거르는 기준값으로 반환
    """
    box = np.asarray(box, float)
    boxes = np.asarray(boxes, float).reshape(-1, 4)
    x1 = np.maximum(box[0], boxes[:, 0])
    y1 = np.maximum(box[1], boxes[:, 1])
    x2 = np.minimum(box[2], boxes[:, 2])
    y2 = np.minimum(box[3], boxes[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area = lambda b: (b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])
    return inter / (area(box) + area(boxes) - inter + 1e-6)


def nms(
        boxes: np.ndarray,          # (N, 4)
        scores: np.ndarray,         # (N, )
        iou_thr: float = IOU_THRESH # float
    ):
    """
        boxes들에서 scores(신뢰도)높은 박스부터 선택
        해당 박스와 iou_thr초과로 겹치는 박스 제거
    """
    boxes = np.asarray(boxes, float)
    scores = np.asarray(scores, float)
    order = np.argsort(-scores)
    keep = []
    while order.size > 0:
        i = order[0]
        keep.append(i)
        rest = order[1:]
        order = rest[iou(boxes[i], boxes[rest]) <= iou_thr]

    return np.array(keep, dtype=int)


def decode_pose_yolo(
        out: np.ndarray,                # (1, 56, 2100)
        conf_thr: float = CONF_THRESH,  # float
        iou_thr: float = IOU_THRESH     # float
    ):
    """
        YOLO모델의 원시 출력을 후처리해서 반환
    """
    p = np.asarray(out)[0].T  # (2100, 56)
    boxes_c = p[:, :4]
    conf = p[:, 4]
    kpts = p[:, 5:].reshape(-1, 17, 3)

    m = conf > conf_thr
    if not np.any(m):
        return np.empty((0, 4)), np.empty((0,)), np.empty((0, 17, 3))

    cx, cy, w, h = boxes_c[m].T
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
    keep = nms(boxes, conf[m], iou_thr)
    return boxes[keep], conf[m][keep], kpts[m][keep]


def decode_pose_yolo26(out, conf_thr=CONF_THRESH):
    """YOLO26n-pose (NMS-free) 전용 디코더: (1, 300, 57) -> (boxes_xyxy, scores, kpts)"""
    p = np.asarray(out)[0]  # (300, 57): [x1, y1, x2, y2, conf, cls, kpts(51)]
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
    kpts = p[m, 6:57].reshape(-1, 17, 3).astype(np.float32)
    return boxes, scores, kpts


def letterbox(
        img: np.ndarray,        # (H, W, 3)
        size: int = IMG_SIZE,   # int
        color: int = 114        # int
    ):
    """
        img를 한변의 길이가 size인 정사각형으로 맞춘 뒤
        남는 여백은 회색 color로 채우기
    """
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nw, nh = round(w * r), round(h * r)
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    top, left = (size - nh) // 2, (size - nw) // 2
    out = np.full((size, size, 3), color, dtype=np.uint8)
    out[top:top + nh, left:left + nw] = resized
    return out, r, (left, top)


def preprocess_frame(
        frame: np.ndarray,      # (H, W, 3)
        size: int = IMG_SIZE    # int
    ):
    """
        원본 frame에 letterbox를 적용한 뒤 
        (NCHW, RGB, 정규화, float32)를 적용
    """
    lb, ratio, (padl, padt) = letterbox(frame, size=size)
    x = (lb[..., ::-1].transpose(2, 0, 1)[None] / 255.0).astype(np.float32)
    return lb, ratio, (padl, padt), x


def extract_person_step(
        kpts: np.ndarray,                   # (17, 3)
        prev_head_y: float | None = None    # float | None
    ):
    """
        단일 인간 관절(17, 3)에서 (38, )차원의 특징을 뽑고 
        state_tracker가 사용할 geom과 
        다음 프레임에 넘길 next_head_y반환
    """
    feats, next_head_y = extract_math_features(
        kpts[None, ...], 
        prev_head_y=prev_head_y, 
        return_state=True
    )
    feat_38 = feats[0]
    valid_joints = kpts[:, 2] > CONF_THRESH
    is_valid_geom = float(np.sum(feat_38 != 0)) > 0

    geom = {
        "valid": is_valid_geom,
        "valid_joints": valid_joints,
        "norm_xy": feat_38[:34].reshape(17, 2),
        "torso_deg": float(np.degrees(feat_38[34])),
        "aspect_ratio": float(feat_38[35]),
    }
    return feat_38, geom, next_head_y


def postprocess_pose(
        raw_onnx: np.ndarray,           # (1, 56, 2100)
        padl: int,                      # int
        padt: int,                      # int
        ratio: float,                   # float
        dq: deque,                      # deque
        prev_head_y: float = None,      # float | None
        window_size: int = WINDOW_SIZE  # int
        ):
    """
        단일 인원 기준 ARFDNet모델 입력 텐서로 후처리
    """
    boxes, scores, kpts = decode_pose_yolo(raw_onnx)
    people = int(len(boxes))

    if people > 0:
        boxes = (boxes - [padl, padt, padl, padt]) / ratio
        kpts[..., :2] = (kpts[..., :2] - [padl, padt]) / ratio
        best_idx = int(np.argmax(scores))
        best_kpts = kpts[best_idx]
        pose_conf = round(float(scores[best_idx]), 3)
    else:
        best_kpts = np.zeros((17, 3), dtype=np.float32)
        pose_conf = 0.0

    feat_38, geom, next_head_y = extract_person_step(best_kpts, prev_head_y=prev_head_y)
    if people == 0:
        geom["valid"] = False
        geom["valid_joints"] = np.zeros(17, dtype=bool)

    if len(dq) == 0 and geom["valid"]:
        for _ in range(window_size):
            dq.append(feat_38)
    else:
        dq.append(feat_38)

    if len(dq) < window_size:
        return None, people, pose_conf, geom, next_head_y

    feature = np.array(dq, dtype=np.float32).T[None, ...]
    return feature, people, pose_conf, geom, next_head_y


def decode_all_people(
        raw_onnx: np.ndarray,   # (1, 56, 2100)
        padl: float,            # float
        padt: float,            # float
        ratio: float            # float
    ):
    """
        decode_pose_yolo에서 나온 값에서 패딩을 제거하고 원본 해상도 복원
    """
    boxes, scores, kpts = decode_pose_yolo(raw_onnx, conf_thr=PERSON_CONF_THRESH, iou_thr=IOU_THRESH)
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