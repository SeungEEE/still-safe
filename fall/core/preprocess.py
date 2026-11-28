import cv2
import numpy as np
from configs.config import WINDOW_SIZE, CONF_THRESH, IOU_THRESH, IMG_SIZE
from collections import deque


def get_joint_center(
        xy: np.ndarray,             # 사람 한명 17개 관절 좌표 배열 (17, 2)
        conf: np.ndarray,           # 17개 관절 검출 신뢰도 배열 (17, )
        i1: int,                    # 중점을 구할 첫 번째 관절 인덱스
        i2: int,                    # 중점을 구할 두 번째 관절 인덱스
        thr: float = CONF_THRESH    # 관절이 유효하다 인정할 최소 신뢰도 임계값 (CONF_THRESH == 0.3)
        ): 
    """
        양쪽 관절이 모두 보이면 중점, 한쪽만 보이면 해당 관절 좌표 반환
        척추, 양발 중심을 잡을때만 이용
    """
    v1, v2 = conf[i1] > thr, conf[i2] > thr
    if v1 and v2:
        return (xy[i1] + xy[i2]) * 0.5, True
    if v1:
        return xy[i1], True
    if v2:
        return xy[i2], True
    return None, False


def extract_math_features(
        kpts_seq: np.ndarray,       # 연속된 T프레임 동안 추출된 17개 관절 [x, y, 신뢰도] 배열 (T, 17, 3)
        prev_head_y=None,           # 직전 프레임 머리 y 좌표
        return_state: bool = False  # 피처 행렬만 반환할지(False, 학습), 다음 프레임으로 넘길 prev_head_y도 반환할지(True, 실시간 추론)
        ):
    """
        [PC 학습 & 라즈베리파이 실시간 추론 100% 공용]
        YOLO가 뽑은 픽셀 관절 좌표를 ARFDNet에 넣을 (T, 38)의 피처로 변환
    """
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

        # [0:34] 골반 중심 & 척추 길이 정규화 좌표 (미검출 관절 0 마스킹 + 이상치 클리핑)
        norm_xy = (xy - hip) / torso_len
        norm_xy[conf <= CONF_THRESH] = 0.0
        feats[t, :34] = np.clip(norm_xy, -5.0, 5.0).flatten()

        # [34:38] 몸통 각도, 종횡비(H/W), 하강 속도(vy), 상대 높이 비율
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


# -------------------------------------------------------------------------
# Stage 1 (YOLOv11n-pose ONNX) 입출력 전·후처리
# -------------------------------------------------------------------------

def iou(
        box: np.ndarray, 
        boxes: np.ndarray
        ):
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
        boxes: np.ndarray, 
        scores: np.ndarray, 
        iou_thr: float = IOU_THRESH
        ):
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
        out: np.ndarray,                # YOLO가 뱉어낸 날것의 추론 배열 (1, 56, 2100) (2,100개 후보 칸 각각의 박스 4개 + 사람 점수 1개 + 17개 관절×3 값)
        conf_thr: float = CONF_THRESH,  # '진짜 사람이다'라 인정할 최소 신뢰도 기준 (CONF_THRESH == 0.3)
        iou_thr: float = IOU_THRESH     # 겹쳐서 잡힌 중복 박스들 지울때 사용할 겹침 허용 비율 기준 (IOU_THRESH == 0.7)
        ):
    """
        YOLO가 뱉어낸 날것의 추론 배열을 사람별 [박스 좌표, 신뢰도 점수, 17개 관절 좌표]로 반환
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


def letterbox(
        img: np.ndarray,        # 영상에서 읽어온 BGR 이미지 (H, W, 3)
        size: int = IMG_SIZE,   # 맞출 정사각형 한변 길이 (IMG_SIZE = 320)
        color: int = 114        # 비율 유지하고 남는 여백 채울 회색 픽셀 값 (114 = YOLO 학습 표준 회색)
        ):
    """
        원본 이미지를 한변이 size길이인 이미지로 반환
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
        frame: np.ndarray,      # 영상에서 읽어온 BGR 이미지 (H, W, 3)
        size: int = IMG_SIZE    # 맞출 정사각형 한변 길이 (IMG_SIZE = 320)
        ):
    """
        BGR이미지를 한변이 size길이인 정사각형 크기로 바꾸고 정규화 및 RGB이미지로 변환해 반환
    """
    lb, ratio, (padl, padt) = letterbox(frame, size=size)
    x = (lb[..., ::-1].transpose(2, 0, 1)[None] / 255.0).astype(np.float32)
    return lb, ratio, (padl, padt), x


def postprocess_pose(
        raw_onnx: np.ndarray,           # YOLO가 뱉어낸 날것의 추론 배열 (1, 56, 2100)
        padl: int,                      # letterbox에서 이미지 왼쪽에 채운 회색 패딩 픽셀 수
        padt: int,                      # letterbox에서 이미지 위쪽에 채운 회색 패딩 픽셀 수
        ratio: float,                   # letterbox에서 원본 이미지 축소한 비율
        dq: deque,                      # 슬라이딩 윈도우 버퍼
        prev_head_y: float = None,      # 직전 프레임 머리 y좌표
        window_size: int = WINDOW_SIZE  # ARFDNet에 넣기 위한 최소 프레임 수
        ):
    """
        YOLO가 뱉어낸 날것의 추론 배열을 ARFDNet에 넣을 (1, 38, 20) 텐서로 변환해 반환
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

    feats, next_head_y = extract_math_features(
        best_kpts[None, ...], prev_head_y=prev_head_y, return_state=True
    )
    feat_38 = feats[0]

    valid_joints = (best_kpts[:, 2] > CONF_THRESH) if people > 0 else np.zeros(17, dtype=bool)
    is_valid_geom = people > 0 and float(np.sum(feat_38 != 0)) > 0

    # 첫 유효 프레임 유입 시 버퍼가 비어 있으면 초기 패딩 (초반 2초 블라인드 구간 제거)
    if len(dq) == 0 and is_valid_geom:
        for _ in range(window_size):
            dq.append(feat_38)
    else:
        dq.append(feat_38)

    geom = {
        "valid": is_valid_geom,
        "valid_joints": valid_joints,
        "norm_xy": feat_38[:34].reshape(17, 2),
        "torso_deg": float(np.degrees(feat_38[34])),
        "aspect_ratio": float(feat_38[35]),
    }

    if len(dq) < window_size:
        return None, people, pose_conf, geom, next_head_y

    feature = np.array(dq, dtype=np.float32).T[None, ...]  # (1, 38, window_size)
    return feature, people, pose_conf, geom, next_head_y