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
    좌/우 대칭 관절 쌍(어깨 5-6, 골반 11-12, 발목 15-16)의 대표 중심점을 계산합니다.

    - 입력 (Input):
      * xy   : np.ndarray, shape (17, 2) — COCO 17개 관절의 (x, y) 픽셀 좌표
      * conf : np.ndarray, shape (17,)   — 각 관절의 검출 신뢰도 [0, 1]
      * i1, i2 : int — 대칭 관절 인덱스 쌍 (예: 좌/우 어깨 5, 6)
      * thr  : float — 관절 유효 판정 최소 신뢰도 (기본 CONF_THRESH=0.3)
    - 처리 역할:
      두 관절이 모두 유효하면 중점을, 한쪽만 유효하면 살아있는 관절 좌표를 그대로 채택하고,
      둘 다 무효하면 계산 불가(None, False)를 반환합니다.
    - 출력 (Output):
      * (center_xy: np.ndarray shape (2,) | None, is_ok: bool)

    [설계 의도 / 방어 버그]
    측면 촬영이나 자기 가림(Self-Occlusion)으로 한쪽 관절이 미검출(0, 0)될 때
    단순 평균을 내면 중심점이 화면 원점 쪽으로 급격히 끌려가 척추 벡터가 왜곡됩니다.
    살아있는 단일 관절로 폴백(fallback)하여 측면 낙상에서도 좌표계 붕괴를 방어합니다.
    """
    # 각 관절의 신뢰도가 임계값 초과인지 유효성 마스크 생성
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
    학습/추론 공용 38차원 특징 추출 함수 (Stage 2 ONNX 입력 규격 생성).

    - 입력 (Input):
      * kpts_seq    : np.ndarray, shape (T, 17, 3) — T프레임 시퀀스의 관절 (x, y, conf)
                      (실시간 1프레임 추론 시에는 (1, 17, 3) 형태로 전달)
      * prev_head_y : float | None — 직전 프레임 머리(코 또는 어깨)의 y좌표 (실시간 스트리밍 연속성 유지용)
      * return_state: bool — True이면 갱신된 prev_head_y를 함께 반환
    - 처리 역할:
      프레임별로 (17, 3) 관절 좌표를 골반 원점·척추 길이(torso_len) 기준으로 정규화해
      카메라 거리·해상도·체격에 불변한 38차원 벡터로 변환합니다.
      * [0:34]  : 17개 관절의 골반 원점·척추 길이 정규화 좌표 (x, y) 펼침 (17, 2) -> (34,)
      * [34]    : torso_angle (라디안, 0=수직 기립, pi/2=수평 누움)
      * [35]    : aspect_ratio (유효 관절 바운딩박스 높이/너비 비율 H/W)
      * [36]    : vy (머리/어깨 y좌표 프레임 간 하강 속도, 척추 길이 정규화)
      * [37]    : rel_height ((발목 y - 어깨 y) / 척추 길이, 기립 시 큰 양수)
    - 출력 (Output):
      * return_state=False -> feats: np.ndarray, shape (T, 38), dtype float32
      * return_state=True  -> (feats: np.ndarray shape (T, 38), prev_head_y: float | None)

    [주의 — 수식 고정 이유]
    이미 학습 완료된 `fall_stgcn_le.onnx`가 이 수식 분포에 맞춰져 있으므로,
    재학습 없이 `vy` 소스 전환 처리나 `torso_angle`의 `-dy` 클램핑을 임의로 바꾸면
    Train-Inference Skew가 발생합니다. 따라서 38D 수식은 학습 시점과 100% 동일하게 유지합니다.
    """
    # 텐서 차원 변화: 입력 (T, 17, 3) -> 출력 버퍼 (T, 38), 무효 프레임은 0-벡터로 남김
    T = len(kpts_seq)
    feats = np.zeros((T, 38), dtype=np.float32)

    for t in range(T):
        kpts = kpts_seq[t]
        xy, conf = kpts[:, :2], kpts[:, 2]

        # [예외 방어 1] 유효 관절이 4개 미만인 프레임은 심한 가림/노이즈로 간주하고 0-벡터 유지
        # - prev_head_y를 None으로 끊어 주어야, 수 프레임 뒤 재검출 시 누적 위치 차가
        #   거대한 낙하 속도(vy 스파이크)로 오판되는 버그를 방어합니다.
        if np.sum(conf > CONF_THRESH) < 4:
            prev_head_y = None
            continue

        shoulder, ok_s = get_joint_center(xy, conf, 5, 6, CONF_THRESH)
        hip, ok_h = get_joint_center(xy, conf, 11, 12, CONF_THRESH)
        ankle, ok_a = get_joint_center(xy, conf, 15, 16, CONF_THRESH)

        # [예외 방어 2] 정규화 원점(골반)과 기준 스케일(어깨-골반 척추 길이) 중 하나라도 없으면 계산 불가
        if not (ok_s and ok_h):
            prev_head_y = None
            continue

        torso_vec = shoulder - hip
        torso_len = float(np.linalg.norm(torso_vec))
        # [예외 방어 3] 어깨와 골반이 1e-3 px 미만으로 겹치면 0 나눗셈(inf/NaN) 폭발 위험 -> 프레임 무효화
        if torso_len < 1e-3:
            prev_head_y = None
            continue

        # 1) 카메라 거리·체격 불변화를 위한 골반 원점 / 척추 길이 정규화
        #    - 미검출 관절(conf <= thr)은 0.0 마스킹하여 원점(0,0)이 거대한 음수 좌표로 폭발하는 버그 방지
        #    - [-5.0, 5.0] 클리핑으로 정면 엎드림 등 torso_len 축소 시 이상치(outlier) 억제
        #    - 차원 변화: (17, 2) -> flatten -> (34,)
        norm_xy = (xy - hip) / torso_len
        norm_xy[conf <= CONF_THRESH] = 0.0
        feats[t, :34] = np.clip(norm_xy, -5.0, 5.0).flatten()

        # 2) 몸통 기울기 각도 (라디안)
        #    - 이미지 좌표계는 아래 방향이 +y이므로 직립 시 shoulder.y < hip.y -> dy < 0 -> -dy > 0
        #    - max(-dy, 1e-3) 하한으로 머리가 골반보다 아래로 꺾인 극단 자세에서도 pi/2(~90도)로 안정 수렴
        dx, dy = float(torso_vec[0]), float(torso_vec[1])
        torso_angle = float(np.arctan2(abs(dx), max(-dy, 1e-3)))

        # 3) 유효 관절 바운딩 박스 종횡비 (H/W)
        #    - 1e-6 가산으로 0 나눗셈 방어, [0, 10] 클리핑으로 수직 일렬 관절 이상치 억제
        valid_xy = xy[conf > CONF_THRESH]
        w = float(np.max(valid_xy[:, 0]) - np.min(valid_xy[:, 0]))
        h = float(np.max(valid_xy[:, 1]) - np.min(valid_xy[:, 1]))
        aspect_ratio = float(np.clip(h / (w + 1e-6), 0.0, 10.0))

        # 4) 머리 하강 속도 (코(0) 우선 사용, 뒷모습/가림으로 코 미검출 시 어깨 중심으로 폴백)
        #    - +y가 하강 방향이므로 빠르게 쓰러질수록 양수 vy가 커짐
        head_y = float(xy[0, 1]) if conf[0] > CONF_THRESH else float(shoulder[1])
        vy = (
            float(np.clip((head_y - prev_head_y) / torso_len, -5.0, 5.0))
            if prev_head_y is not None
            else 0.0
        )
        prev_head_y = head_y

        # 5) 어깨 대비 발목 상대 높이 (쪼그려 앉기 vs 수평 누움 구분 보조 피처)
        #    - 발목 미검출(ok_a=False) 시 0.0으로 중립 패딩
        rel_height = (
            float(np.clip((ankle[1] - shoulder[1]) / torso_len, -5.0, 5.0))
            if ok_a
            else 0.0
        )
        # 최종 38차원 완성: [0:34] 정규화 관절 + [34:38] 전역 기하·속도 4종
        feats[t, 34:] = [torso_angle, aspect_ratio, vy, rel_height]

    if return_state:
        return feats, prev_head_y
    return feats


def iou(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """
    기준 박스 1개와 후보 박스 N개 간의 표준 IoU(Intersection over Union)를 벡터화 계산합니다.

    - 입력 (Input):
      * box   : np.ndarray, shape (4,)   — 기준 박스 [x1, y1, x2, y2]
      * boxes : np.ndarray, shape (N, 4) — 비교 대상 박스 배열
    - 처리 역할: 교집합 면적 / (합집합 면적 + 1e-6) 연산으로 중복도 산출 (1단계 NMS용)
    - 출력 (Output): np.ndarray, shape (N,), dtype float64 — 각 후보 박스와의 IoU [0, 1]
    """
    box = np.asarray(box, dtype=float)
    boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
    x1 = np.maximum(box[0], boxes[:, 0])
    y1 = np.maximum(box[1], boxes[:, 1])
    x2 = np.minimum(box[2], boxes[:, 2])
    y2 = np.minimum(box[3], boxes[:, 3])
    # 겹치지 않을 때 음수가 나오지 않도록 0 하한 클리핑
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area_box = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    area_boxes = np.clip(boxes[:, 2] - boxes[:, 0], 0, None) * np.clip(boxes[:, 3] - boxes[:, 1], 0, None)
    return inter / (area_box + area_boxes - inter + 1e-6)


def ios(box: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """
    Intersection over Smaller box (작은 박스 면적 대비 교집합 비율)를 벡터화 계산합니다.

    - 입력 (Input):
      * box   : np.ndarray, shape (4,)   — 큰 기준 박스 [x1, y1, x2, y2]
      * boxes : np.ndarray, shape (N, 4) — 내부 중첩 여부를 검사할 후보 박스 배열
    - 처리 역할: 교집합 면적 / (두 박스 중 작은 면적 + 1e-6) 산출 (2단계 중첩 조각 억제용)
    - 출력 (Output): np.ndarray, shape (N,), dtype float64 — 각 후보 박스의 IoS [0, 1]

    [설계 의도 / 방어 버그]
    바닥에 누운 사람 1명에게 '전신 박스'와 '상반신 조각 박스'가 동시에 잡힐 때,
    면적 차이 때문에 일반 IoU는 낮게 나와 NMS를 통과하지만 IoS는 0.8~1.0으로 높게 잡힙니다.
    이를 통해 1명이 2명으로 중복 카운트되거나 조각 박스가 별도 트랙을 생성하는 버그를 막습니다.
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
    2단계 비최대 억제 (1단계: 표준 IoU NMS, 2단계: 자세별 조건부 IoS 중첩 조각 제거).

    - 입력 (Input):
      * boxes   : np.ndarray, shape (N, 4) — 후보 바운딩 박스 [x1, y1, x2, y2]
      * scores  : np.ndarray, shape (N,)   — 각 박스의 검출 신뢰도
      * iou_thr : float — 1단계 표준 IoU 억제 임계값 (기본 0.7)
      * ios_thr : float — 2단계 IoS 내포 판정 임계값 (기본 0.80, <=0이면 2단계 비활성)
    - 처리 역할:
      1단계에서 동일 위치 중복 박스를 제거하고, 2단계에서 큰 박스 내부에 파묻힌
      상반신 조각 중복 검출을 큰 박스의 자세(누움/웅크림 vs 기립)에 따라 차등 제거합니다.
    - 출력 (Output):
      * keep_indices: np.ndarray, shape (K,), dtype int — 살아남은 박스의 원본 인덱스 (신뢰도 내림차순)

    [2단계 조건부 IoS 설계 의도 / 방어 버그]
    기존의 무조건적 `scores[rem] < scores[a] + 0.25` 조건은 신뢰도가 비슷한 2명이
    앞뒤로 겹쳐 서 있을 때 뒤쪽 작업자의 박스를 통째로 지워 people이 2 -> 1로 튀는
    원인이 됩니다. 이를 해결하기 위해:
      1) 큰 박스가 눕거나 웅크린 형태(H/W < 1.35): 전신+상반신 중복 조각이 잦으므로 기존처럼 관대하게 제거
      2) 큰 박스가 서 있는 형태(H/W >= 1.35): 뒤쪽 사람이 실제로 겹친 것일 수 있으므로
         작은 박스의 신뢰도가 큰 박스보다 0.15 이상 뚜렷하게 낮을 때만 조각 노이즈로 제거
    """
    boxes = np.asarray(boxes, dtype=float)
    scores = np.asarray(scores, dtype=float)
    # [예외 방어] 후보 박스가 비어 있으면 빈 정수 배열 즉시 반환
    if len(boxes) == 0:
        return np.array([], dtype=int)

    # 1단계: 표준 IoU NMS (높은 점수 박스 우선 보존, iou > iou_thr인 중복 후보 제거)
    order = np.argsort(-scores)
    keep = []
    while order.size > 0:
        i = order[0]
        keep.append(i)
        rest = order[1:]
        if rest.size == 0:
            break
        order = rest[iou(boxes[i], boxes[rest]) <= iou_thr]

    # 살아남은 박스가 1개 이하이거나 IoS 비활성화 시 2단계 스킵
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

        # 기준(큰) 박스의 종횡비(H/W)로 기립 vs 비기립(누움·웅크림) 구분
        large_box = boxes[keep[a]]
        large_w = max(float(large_box[2] - large_box[0]), 1e-6)
        large_h = max(float(large_box[3] - large_box[1]), 0.0)
        is_non_standing_large = (large_h / large_w) < IOS_NON_STANDING_ASPECT_MAX

        ov_ios = ios(large_box, boxes[keep[rem]])
        if is_non_standing_large:
            # 누움/웅크림 자세: 전신 박스 안 상반신 중복 검출 적극 제거 (점수 우위가 +0.25 미만이면 억제)
            is_nested = (ov_ios > ios_thr) & (
                scores[keep[rem]] < scores[keep[a]] + IOS_SCORE_MARGIN_NON_STANDING
            )
        else:
            # 기립 자세: 2인 1조 앞뒤 겹침 보존을 위해 신뢰도가 0.15 이상 확실히 낮은 조각만 제거
            is_nested = (ov_ios > ios_thr) & (
                scores[keep[rem]] < scores[keep[a]] - IOS_SCORE_MARGIN_STANDING
            )
        suppressed[rem[is_nested]] = True

    # 최종 인덱스를 다시 신뢰도 내림차순으로 정렬해 반환
    final_keep = np.array(final_keep, dtype=int)
    return final_keep[np.argsort(-scores[final_keep])]


def decode_pose_yolo(
    out: np.ndarray,
    conf_thr: float = CONF_THRESH,
    iou_thr: float = IOU_THRESH,
):
    """
    YOLO Pose ONNX 원시 출력 텐서를 디코딩하고 2단계 NMS(IoU+IoS)를 적용합니다.

    - 입력 (Input):
      * out      : np.ndarray — YOLO Pose ONNX 출력 텐서
                   - 표준 앵커 포맷: shape (1, 56, N) (320x320 기준 N=2100)
                   - End-to-End 포맷: shape (1, N, 57)
      * conf_thr : float — 사람 바운딩 박스 채택 최소 신뢰도
      * iou_thr  : float — NMS IoU 임계값
    - 처리 역할: 출력 텐서 형상(shape)을 자동 판별해 xyxy 박스·점수·17관절(17, 3)을 추출하고 NMS 적용
    - 출력 (Output):
      * boxes  : np.ndarray, shape (M, 4), dtype float32 — letterbox 좌표계 [x1, y1, x2, y2]
      * scores : np.ndarray, shape (M,), dtype float32   — 사람 검출 신뢰도
      * kpts   : np.ndarray, shape (M, 17, 3), dtype float32 — letterbox 좌표계 관절 (x, y, conf)

    [다중 출력 포맷 자동 호환 설계 의도]
    - YOLO11n-pose / YOLO26n-pose 기본(nms=None) Export: shape (1, 56, 2100) -> [cx, cy, w, h, conf, 51 kpts]
    - YOLO26n-pose End-to-End(one-to-one) Export: shape (1, N, 57) -> [x1, y1, x2, y2, score, cls, 51 kpts]
    두 형식을 shape로 자동 분기하여 라즈베리파이 Stage 1 모델 교체 시 디코더 크래시를 방지합니다.
    """
    arr = np.asarray(out)

    # Case 1: End-to-End 포맷 (1, N, 57) — 이미 xyxy 좌표 및 1차 NMS가 반영된 출력
    if arr.ndim == 3 and arr.shape[2] == 57:
        p = arr[0]
        conf = p[:, 4]
        m = conf > conf_thr
        # [예외 방어] 임계값 통과 검출이 없으면 일관된 빈 배열(shape 유지) 반환
        if not np.any(m):
            return (
                np.empty((0, 4), dtype=np.float32),
                np.empty((0,), dtype=np.float32),
                np.empty((0, 17, 3), dtype=np.float32),
            )
        boxes = p[m, :4].astype(np.float32)
        scores = conf[m].astype(np.float32)
        # 차원 변화: (M, 51) -> (M, 17, 3)
        kpts = p[m, 6:].reshape(-1, 17, 3).astype(np.float32)
        keep = nms(boxes, scores, iou_thr)
        return boxes[keep], scores[keep], kpts[keep]

    # Case 2: 표준 원시 앵커 포맷 (1, 56, 2100) -> 전치하여 (2100, 56)으로 변환
    p = arr[0].T
    boxes_c = p[:, :4]
    conf = p[:, 4]
    # 차원 변화: (2100, 51) -> (2100, 17, 3)
    kpts = p[:, 5:].reshape(-1, 17, 3)

    m = conf > conf_thr
    if not np.any(m):
        return (
            np.empty((0, 4), dtype=np.float32),
            np.empty((0,), dtype=np.float32),
            np.empty((0, 17, 3), dtype=np.float32),
        )

    # 중심좌표 기반 [cx, cy, w, h] -> 꼭짓점 기반 [x1, y1, x2, y2] 변환
    cx, cy, w, h = boxes_c[m].T
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1).astype(np.float32)
    scores = conf[m].astype(np.float32)
    kpts_m = kpts[m].astype(np.float32)
    keep = nms(boxes, scores, iou_thr)
    return boxes[keep], scores[keep], kpts_m[keep]


def letterbox(img: np.ndarray, size: int = IMG_SIZE, color: int = 114):
    """
    원본 이미지의 종횡비를 유지하면서 정사각형(size x size) 회색 패딩 이미지를 생성합니다.

    - 입력 (Input):
      * img   : np.ndarray, shape (H, W, 3), dtype uint8 — 원본 카메라/영상 프레임
      * size  : int — 출력 정사각형 한 변 크기 (기본 IMG_SIZE=320)
      * color : int — 패딩 영역 채움 픽셀 값 (YOLO 표준 회색 114)
    - 처리 역할: 가로/세로 축소 비율 중 작은 값 r로 리사이즈 후 중앙 배치해 종횡비 왜곡 방지
    - 출력 (Output):
      * (out: np.ndarray shape (size, size, 3) uint8, r: float, (left: int, top: int))

    [설계 의도]
    단순 강제 리사이즈(stretch)는 사람 체형과 종횡비(aspect_ratio)를 왜곡해
    포즈·낙상 정확도를 떨어뜨리므로, letterbox로 비율을 보존하고 역변환용 `(r, left, top)`을 함께 반환합니다.
    """
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nw, nh = round(w * r), round(h * r)
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    top, left = (size - nh) // 2, (size - nw) // 2
    out = np.full((size, size, 3), color, dtype=np.uint8)
    out[top:top + nh, left:left + nw] = resized
    return out, r, (left, top)


def preprocess_frame(frame: np.ndarray, size: int = IMG_SIZE):
    """
    카메라 원본 프레임을 YOLO Pose ONNX 입력 텐서 규격으로 전처리합니다.

    - 입력 (Input):
      * frame : np.ndarray, shape (H, W, 3), dtype uint8 — BGR 원본 프레임 (예: 480x640x3)
      * size  : int — 모델 입력 해상도 (기본 320)
    - 처리 역할:
      letterbox(320x320) -> 채널 반전(BGR->RGB) -> 축 전치(HWC->CHW) -> 배치 축 추가(1,3,320,320) -> [0,1] float32 정규화
    - 출력 (Output):
      * (lb: np.ndarray (320, 320, 3), ratio: float, (padl: int, padt: int), x: np.ndarray (1, 3, 320, 320) float32)
    """
    lb, ratio, (padl, padt) = letterbox(frame, size=size)
    # 텐서 차원 변화: (320, 320, 3) uint8 -> RGB 반전 -> (3, 320, 320) -> (1, 3, 320, 320) float32 [0, 1]
    x = (lb[..., ::-1].transpose(2, 0, 1)[None] / 255.0).astype(np.float32)
    return lb, ratio, (padl, padt), x


def extract_person_step(kpts: np.ndarray, prev_head_y: float | None = None):
    """
    실시간 단일 인원 관절 1프레임에서 Stage 2 입력 피처(38D)와 상태 머신용 기하 딕셔너리(geom)를 산출합니다.

    - 입력 (Input):
      * kpts        : np.ndarray, shape (17, 3) — 단일 인원의 원본 좌표계 관절 (x, y, conf)
      * prev_head_y : float | None — 직전 프레임 해당 트랙의 머리 y좌표
    - 처리 역할:
      1) `(17, 3) -> (1, 17, 3) -> (38,)` 38D 모델 입력 피처 추출 (`extract_math_features` 공용 호출)
      2) 원근 축소 떨림을 방어하는 움직임 전용 안정화 좌표 `motion_xy (17, 2)` 별도 계산
      3) 의자 착석 필터 및 대각선 누움 판정용 하체·정강이 기하 정보(shin_drop, shin_deg 등) 산출
    - 출력 (Output):
      * feat_38     : np.ndarray, shape (38,), dtype float32 — Stage 2 시계열 버퍼(dq)에 적재할 1스텝 벡터
      * geom        : dict — `FallStateTracker.update()`가 사용하는 자세·움직임·하체 기하 정보 묶음
      * next_head_y : float | None — 다음 프레임에 전달할 머리 y좌표

    [motion_xy 별도 산출 이유]
    - `norm_xy` (= feat_38[:34])는 `torso_len`으로 나눈 값으로, Stage 2 모델 입력과 100% 일치해야 합니다.
    - 하지만 정면 엎드림처럼 원근 축소로 `torso_len`이 15~20px까지 짧아지면, 관절이 2~3px만
      미세하게 떨려도 `norm_xy` 스케일이 15~20%씩 요동쳐 상태 머신의 `is_settled_lying`이 깨집니다.
    - 따라서 상태 머신의 움직임(_calc_motion) 전용으로 `motion_scale = max(torso_len, 0.35 * kpt_diag, 30px)`
      분모를 적용한 `motion_xy`를 별도로 제공하여 재학습 없이 원근 축소 폭주만 안전하게 제거합니다.
    """
    # 텐서 차원 변화: (17, 3) -> 배치/시간 축 추가 (1, 17, 3) -> (1, 38) -> (38,)
    feats, next_head_y = extract_math_features(
        kpts[None, ...],
        prev_head_y=prev_head_y,
        return_state=True,
    )
    feat_38 = feats[0]
    xy, conf = kpts[:, :2], kpts[:, 2]
    valid_joints = conf > CONF_THRESH
    # [유효성 가드] extract_math_features가 조건 미달로 0-벡터를 반환했다면 geom["valid"]=False
    is_valid_geom = bool(np.any(feat_38 != 0))
    # 차원 변화: (34,) -> (17, 2)
    norm_xy = feat_38[:34].reshape(17, 2)

    # 움직임 계산 전용 안정화 좌표(motion_xy, shape (17, 2)) 산출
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
            # [핵심 방어] 정면 엎드림 원근 축소로 torso_len이 극소화되어도 대각선·30px 하한으로 분모 보호
            motion_scale = max(torso_len, MOTION_DIAG_RATIO * kpt_diag, MIN_MOTION_SCALE_PX)
            raw_rel = (xy - hip) / motion_scale
            raw_rel[~valid_joints] = 0.0
            motion_xy = np.clip(raw_rel, -5.0, 5.0).astype(np.float32)

    # 하체·정강이 기하 정보 (의자 착석 오탐 차단 및 대각선 누움 보조 판정용)
    # COCO 인덱스: 13=좌무릎, 14=우무릎, 15=좌발목, 16=우발목
    has_ankle = bool(valid_joints[15] or valid_joints[16])
    has_lower_body = bool(np.any(valid_joints[13:17]))

    # 골반 원점(0, 0) 대비 발목이 아래(+y)로 얼마나 내려와 있는지 정규화 거리 계산
    if valid_joints[15] and valid_joints[16]:
        ankle_below_hip = float(0.5 * (norm_xy[15, 1] + norm_xy[16, 1]))
    elif valid_joints[15]:
        ankle_below_hip = float(norm_xy[15, 1])
    elif valid_joints[16]:
        ankle_below_hip = float(norm_xy[16, 1])
    else:
        ankle_below_hip = 0.0

    # 좌/우 정강이(무릎->발목) 수직 하강량(s_dy)과 수직선 기준 기울기(shin_deg) 계산
    # - 의자에 앉으면 정강이가 바닥 쪽으로 수직(shin_deg 작음, s_dy 큼)으로 서 있는 기하적 특성을 포착
    shin_drops = []
    shin_degs = []
    for k_idx, a_idx in ((13, 15), (14, 16)):
        if valid_joints[k_idx] and valid_joints[a_idx]:
            s_dx = abs(float(norm_xy[a_idx, 0] - norm_xy[k_idx, 0]))
            s_dy = float(norm_xy[a_idx, 1] - norm_xy[k_idx, 1])
            shin_drops.append(s_dy)
            # [예외 방어] 발목이 무릎과 같거나 위(s_dy <= 1e-3)이면 수직 착석이 아니므로 90도(수평) 처리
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
    YOLO Pose ONNX 출력에서 letterbox 패딩/스케일을 역변환하여 원본 해상도의 모든 사람 좌표를 복원합니다.

    - 입력 (Input):
      * raw_onnx   : np.ndarray, shape (1, 56, 2100) 또는 (1, N, 57) — Stage 1 ONNX 출력
      * padl, padt : float — letterbox 적용 시 추가된 좌측/상단 패딩 픽셀 수
      * ratio      : float — letterbox 리사이즈 배율
    - 처리 역할:
      PERSON_CONF_THRESH(0.5) 기준 사람 검출 디코딩 + 2단계 NMS 후, `(coord - pad) / ratio`로
      원본 카메라(640x480 등) 좌표계로 역투영합니다.
    - 출력 (Output):
      * boxes  : np.ndarray, shape (M, 4), dtype float32 — 원본 해상도 [x1, y1, x2, y2]
      * scores : np.ndarray, shape (M,), dtype float32   — 사람 신뢰도
      * kpts   : np.ndarray, shape (M, 17, 3), dtype float32 — 원본 해상도 관절 (x, y, conf)

    [설계 의도]
    관절 유효성 임계값(CONF_THRESH=0.3)은 학습과 동일하게 유지하되,
    사람 박스 자체는 PERSON_CONF_THRESH(0.5)로 걸러 배경 사물에 의한 유령 오검출 트랙 생성을 억제합니다.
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
    # letterbox 좌표 -> 원본 프레임 좌표 역변환 (x는 padl, y는 padt 제거 후 ratio로 나눔)
    boxes = (boxes - np.array([padl, padt, padl, padt], dtype=np.float32)) / ratio
    kpts = kpts.copy()
    kpts[..., 0] = (kpts[..., 0] - padl) / ratio
    kpts[..., 1] = (kpts[..., 1] - padt) / ratio
    return boxes, scores, kpts