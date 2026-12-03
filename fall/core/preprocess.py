"""
core/preprocess.py
------------------
[역할]
1. Stage 1 (YOLO Pose ONNX) 입출력 전·후처리 (letterbox, 디코딩, IoU/IoS NMS)
2. Stage 2 (ST-GCN / ARFDNet ONNX) 입력용 38차원 수학 피처 생성
3. FallStateTracker(상태 머신)용 기하학 정보(geom) 및 안정화 움직임 좌표(motion_xy) 산출

[핵심 설계 원칙]
- 학습 파이프라인(step3_build_dataset.py)과 실시간 추론(deploy/main.py)이
  반드시 동일한 `extract_math_features()`를 호출하도록 단일화하여
  Train-Inference Skew(학습-추론 입력 분포 불일치)를 원천 차단합니다.
"""

import cv2
import numpy as np
from configs.config import CONF_THRESH, PERSON_CONF_THRESH, IOU_THRESH, IMG_SIZE

# ---------------------------------------------------------------------------
# 후처리 / 안정화 튜닝 상수
# ---------------------------------------------------------------------------
# [선택 이유] 2인 1조 작업 시 두 기립 작업자가 앞뒤로 겹칠 때 뒤쪽 사람이 삭제되는
# 문제를 막기 위해, 큰 박스가 눕거나 웅크린 형태(H/W < 1.35)일 때만 관대한 IoS 억제를
# 적용하고, 기립 박스일 때는 신뢰도 격차가 뚜렷할 때만 중복 상반신 조각으로 간주합니다.
IOS_NON_STANDING_ASPECT_MAX = 1.35
IOS_SCORE_MARGIN_NON_STANDING = 0.25
IOS_SCORE_MARGIN_STANDING = 0.15

# [선택 이유] 정면 엎드림 등 원근 축소 상황에서 torso_len이 10~20px까지 줄어들면
# 관절 2~3px 떨림이 나눗셈으로 증폭되어 motion이 폭주합니다.
# 모델 입력(38D)은 건드리지 않고, 상태 머신의 motion 계산 전용 분모에만 최소 스케일 하한을 둡니다.
MIN_MOTION_SCALE_PX = 30.0
MOTION_DIAG_RATIO = 0.35


def get_joint_center(
    xy: np.ndarray,
    conf: np.ndarray,
    i1: int,
    i2: int,
    thr: float = CONF_THRESH,
):
    """
    좌/우 대칭 관절 쌍(어깨 5-6, 골반 11-12, 발목 15-16)의 중심점 계산.
    [선택 이유] 측면 촬영이나 가림(Occlusion)으로 한쪽 관절만 검출되어도
    무조건 (0, 0)과 평균 내지 않고 살아있는 쪽 좌표를 그대로 사용해 왜곡을 막습니다.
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
    kpts_seq: np.ndarray,
    prev_head_y=None,
    return_state: bool = False,
):
    """
    학습/추론 공용 38차원 특징 추출 (Stage 2 ONNX 입력 규격: (T, 38)).
      - [0:34]  : 17개 관절의 골반 원점·척추 길이 정규화 좌표 (x, y)
      - [34]    : torso_angle (라디안, 0=수직 기립, pi/2=수평 누움)
      - [35]    : aspect_ratio (유효 관절 바운딩박스 높이/너비 비율 H/W)
      - [36]    : vy (머리/어깨 y좌표 프레임 간 하강 속도, 척추 길이 정규화)
      - [37]    : rel_height ((발목 y - 어깨 y) / 척추 길이, 기립 시 큰 양수)

    [주의 — 수식 고정 이유]
    이미 학습 완료된 `fall_stgcn_le.onnx`가 이 수식 분포에 맞춰져 있으므로,
    재학습 없이 `vy` 소스 전환 처리나 `torso_angle`의 `-dy` 클램핑을 임의로 바꾸면
    Train-Inference Skew가 발생합니다. 따라서 38D 수식은 학습 시점과 100% 동일하게 유지합니다.
    """
    T = len(kpts_seq)
    feats = np.zeros((T, 38), dtype=np.float32)

    for t in range(T):
        kpts = kpts_seq[t]
        xy, conf = kpts[:, :2], kpts[:, 2]

        # 최소 4개 미만 관절만 잡힌 프레임은 노이즈로 간주하고 0-벡터 유지
        if np.sum(conf > CONF_THRESH) < 4:
            prev_head_y = None
            continue

        shoulder, ok_s = get_joint_center(xy, conf, 5, 6, CONF_THRESH)
        hip, ok_h = get_joint_center(xy, conf, 11, 12, CONF_THRESH)
        ankle, ok_a = get_joint_center(xy, conf, 15, 16, CONF_THRESH)

        # 좌표계 원점(골반)과 정규화 스케일(어깨-골반 척추 길이)이 없으면 계산 불가
        if not (ok_s and ok_h):
            prev_head_y = None
            continue

        torso_vec = shoulder - hip
        torso_len = float(np.linalg.norm(torso_vec))
        if torso_len < 1e-3:
            prev_head_y = None
            continue

        # 1) 카메라 거리·체격 불변화를 위한 골반 원점 / 척추 길이 정규화
        #    미검출 관절(conf <= thr)은 0.0 마스킹하여 (0,0) 좌표 폭발 방지
        norm_xy = (xy - hip) / torso_len
        norm_xy[conf <= CONF_THRESH] = 0.0
        feats[t, :34] = np.clip(norm_xy, -5.0, 5.0).flatten()

        # 2) 몸통 기울기 각도 (이미지 y축은 아래가 양수이므로 직립 시 dy < 0 -> -dy > 0)
        dx, dy = float(torso_vec[0]), float(torso_vec[1])
        torso_angle = float(np.arctan2(abs(dx), max(-dy, 1e-3)))

        # 3) 관절 분포 종횡비 (H/W)
        valid_xy = xy[conf > CONF_THRESH]
        w = float(np.max(valid_xy[:, 0]) - np.min(valid_xy[:, 0]))
        h = float(np.max(valid_xy[:, 1]) - np.min(valid_xy[:, 1]))
        aspect_ratio = float(np.clip(h / (w + 1e-6), 0.0, 10.0))

        # 4) 머리 하강 속도 (코 미검출 시 어깨 중심으로 폴백)
        head_y = float(xy[0, 1]) if conf[0] > CONF_THRESH else float(shoulder[1])
        vy = (
            float(np.clip((head_y - prev_head_y) / torso_len, -5.0, 5.0))
            if prev_head_y is not None
            else 0.0
        )
        prev_head_y = head_y

        # 5) 어깨 대비 발목 상대 높이 (쪼그려 앉기 vs 수평 누움 구분 보조 피처)
        rel_height = (
            float(np.clip((ankle[1] - shoulder[1]) / torso_len, -5.0, 5.0))
            if ok_a
            else 0.0
        )
        feats[t, 34:] = [torso_angle, aspect_ratio, vy, rel_height]

    if return_state:
        return feats, prev_head_y
    return feats


def iou(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """표준 Intersection over Union 계산"""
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
    """
    Intersection over Smaller box (작은 박스 면적 대비 교집합 비율).
    [선택 이유] 바닥에 누운 사람 1명에게 '전신 박스'와 '상반신 조각 박스'가 동시에 잡힐 때,
    면적 차이 때문에 일반 IoU는 낮게 나와 NMS를 통과하지만 IoS는 0.8~1.0으로 높게 잡힙니다.
    """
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
    """
    2단계 비최대 억제 (1단계: 표준 IoU NMS, 2단계: 조건부 IoS 중첩 조각 제거).

    [2단계 조건부 IoS 설계 이유]
    기존의 무조건적 `scores[rem] < scores[a] + 0.25` 조건은 신뢰도가 비슷한 2명이
    앞뒤로 겹쳐 서 있을 때 뒤쪽 작업자의 박스를 통째로 지워 people이 2 -> 1로 튀는
    원인이 됩니다. 이를 해결하기 위해:
      1) 큰 박스가 눕거나 웅크린 형태(H/W < 1.35): 전신+상반신 중복 조각이 잦으므로 기존처럼 관대하게 제거
      2) 큰 박스가 서 있는 형태(H/W >= 1.35): 뒤쪽 사람이 실제로 겹친 것일 수 있으므로
         작은 박스의 신뢰도가 큰 박스보다 0.15 이상 뚜렷하게 낮을 때만 조각 노이즈로 제거
    """
    boxes = np.asarray(boxes, dtype=float)
    scores = np.asarray(scores, dtype=float)
    if len(boxes) == 0:
        return np.array([], dtype=int)

    # 1단계: 표준 IoU NMS (높은 점수 박스 우선 보존)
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

    # 2단계: 면적이 큰 박스부터 순회하며 내부에 완전히 파묻힌 중복 조각 박스 제거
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
            # 누움/웅크림 자세: 전신 박스 안 상반신 중복 검출 적극 제거
            is_nested = (ov_ios > ios_thr) & (
                scores[keep[rem]] < scores[keep[a]] + IOS_SCORE_MARGIN_NON_STANDING
            )
        else:
            # 기립 자세: 2인 1조 앞뒤 겹침 보존을 위해 신뢰도가 확실히 낮은 중복 조각만 제거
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
    """
    YOLO Pose ONNX 출력 디코딩 + IoU/IoS NMS.

    [다중 출력 포맷 자동 호환 설계 이유]
    - YOLO11n-pose / YOLO26n-pose 기본(nms=None) Export: shape (1, 56, N) -> [cx, cy, w, h, conf, 51 kpts]
    - YOLO26n-pose End-to-End(nms=True/False one-to-one) Export: shape (1, N, 57) -> [x1, y1, x2, y2, score, cls, 51 kpts]
    두 형식을 shape로 자동 분기하여 라즈베리파이 Stage 1 모델 교체 시 디코더 크래시를 방지합니다.
    """
    arr = np.asarray(out)

    # Case 1: End-to-End 포맷 (1, N, 57) — 이미 xyxy 좌표 및 NMS가 반영된 출력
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

    # Case 2: 표준 원시 앵커 포맷 (1, 56, N)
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
    """원본 종횡비를 유지하며 정사각형(size x size) 회색 패딩 리사이즈"""
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nw, nh = round(w * r), round(h * r)
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    top, left = (size - nh) // 2, (size - nw) // 2
    out = np.full((size, size, 3), color, dtype=np.uint8)
    out[top:top + nh, left:left + nw] = resized
    return out, r, (left, top)


def preprocess_frame(frame: np.ndarray, size: int = IMG_SIZE):
    """BGR 원본 프레임 -> letterbox -> RGB CHW float32 [0, 1] 배치 텐서 변환"""
    lb, ratio, (padl, padt) = letterbox(frame, size=size)
    x = (lb[..., ::-1].transpose(2, 0, 1)[None] / 255.0).astype(np.float32)
    return lb, ratio, (padl, padt), x


def extract_person_step(kpts: np.ndarray, prev_head_y: float | None = None):
    """
    실시간 단일 인원 관절(17, 3) 1프레임 -> (38D 모델 입력 피처, 상태 머신용 geom, next_head_y).

    [motion_xy 별도 산출 이유]
    - `norm_xy` (= feat_38[:34])는 `torso_len`으로 나눈 값으로, Stage 2 모델 입력과 100% 일치해야 합니다.
    - 하지만 정면 엎드림처럼 원근 축소로 `torso_len`이 15~20px까지 짧아지면, 관절이 2~3px만
      미세하게 떨려도 `norm_xy` 스케일이 15~20%씩 요동쳐 상태 머신의 `is_settled_lying`이 깨집니다.
    - 따라서 상태 머신의 움직임(_calc_motion) 전용으로 `motion_scale = max(torso_len, 0.35 * kpt_diag, 30px)`
      분모를 적용한 `motion_xy`를 별도로 제공하여 재학습 없이 원근 축소 폭주만 안전하게 제거합니다.
    """
    feats, next_head_y = extract_math_features(
        kpts[None, ...],
        prev_head_y=prev_head_y,
        return_state=True,
    )
    feat_38 = feats[0]
    xy, conf = kpts[:, :2], kpts[:, 2]
    valid_joints = conf > CONF_THRESH
    is_valid_geom = bool(np.any(feat_38 != 0))
    norm_xy = feat_38[:34].reshape(17, 2)

    # 움직임 계산 전용 안정화 좌표(motion_xy) 산출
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

    # 하체·정강이 기하 정보 (선택적 의자 착석 필터 및 대각선 누움 보조 판정용)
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
        "torso_deg": float(np.degrees(feat_38[34])),
        "aspect_ratio": float(feat_38[35]),
        "rel_height": float(feat_38[37]),
        "has_ankle": has_ankle,
        "has_lower_body": has_lower_body,
        "ankle_below_hip": ankle_below_hip,
        "has_shin": has_shin,
        "shin_drop": shin_drop,
        "shin_deg": shin_deg,
    }
    return feat_38, geom, next_head_y


def decode_all_people(raw_onnx: np.ndarray, padl: float, padt: float, ratio: float):
    """
    YOLO Pose 출력에서 letterbox 패딩/스케일을 역변환하여 원본 해상도의 모든 사람 좌표 복원.
    [선택 이유] 관절 유효성 임계값(CONF_THRESH=0.3)은 학습과 동일하게 유지하되,
    사람 박스 자체는 PERSON_CONF_THRESH(0.5)로 걸러 유령 오검출 트랙 생성을 억제합니다.
    """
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