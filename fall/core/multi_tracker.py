"""
core/multi_tracker.py
---------------------
[역할]
1. 다중 인원(2인 1조 작업자)을 독립적인 `track_id`로 추적 (IoU + 중심점 거리 혼합 매칭)
2. 각 작업자별 20프레임 시계열 버퍼(dq) 유지 + Stage 2 ONNX 추론 + FallStateTracker 실행
3. 작업 구역(WORK_ZONE_ROI) 내 인원수 집계 및 가장 위험한 1명 기준 MQTT/GPIO 요약 반환

[이번 통합 수정에서 해결된 버그 및 구조적 이유]
1. ONNX 이중 추론 버그 제거: `_step_matched_track` 내 중복 호출을 제거해 CPU 부하 50% 절감
2. 1프레임 유령 박스 필터 정상화: `PersonTrack.hits` 기본값을 1 -> 0으로 수정 (hits >= 2 정상 동작)
3. 학습 가중치 편향 보정: 단순 argmax 대신 `eval_events.py` 검증 임계값(`fall_prob_thresh=0.65`) 적용
4. 작업 구역(ROI) 경계 안전화: 구역 밖 관람객 오경보는 차단하되, 구역 안에서 쓰러져 발이 경계 밖으로
   밀려난 작업자는 `fell_in_zone` 플래그로 끝까지 경보를 유지
5. 미매칭/무효 프레임 브리지 연결: 직전 `pred_cls`, `probs`를 유지 전달해 엎드림 직후 유실 브리지 작동
6. 1프레임 지연 제거: `people_in_zone` 집계를 트랙 갱신·삭제·신규 생성 이후(Step 5)로 이동
"""

from collections import deque
from dataclasses import dataclass, field
import numpy as np

from configs.config import (
    WINDOW_SIZE,
    CONF_THRESH,
    LOST_GRACE_FRAMES,
    FALL_CONFIRM_SEC,
    WORK_ZONE_ROI,
    MIN_BOX_AREA_RATIO,
    TRACK_MATCH_THRESH,
    TRACK_MAX_MISSED,
    STATE_NORMAL,
    STATE_FALLEN,
)
from core.state_tracker import FallStateTracker

# [선택 이유] 학습 시 클래스 불균형 가중치 [1.0, 6.0, 2.56]을 부여했기 때문에
# 단순 argmax를 쓰면 (p_falling + p_fallen)이 0.40 미만일 때도 낙상으로 튀어 오경보가 잦습니다.
# eval_events.py 검증에서 Recall 100%(15/15)를 유지하면서 오탐을 억제한 0.65를 기본 문턱값으로 둡니다.
DEFAULT_FALL_PROB_THRESH = 0.65


def _compute_iou(box_a: np.ndarray, box_b: np.ndarray) -> float:
    """두 바운딩 박스 [x1, y1, x2, y2] 간 IoU 반환"""
    x1 = max(float(box_a[0]), float(box_b[0]))
    y1 = max(float(box_a[1]), float(box_b[1]))
    x2 = min(float(box_a[2]), float(box_b[2]))
    y2 = min(float(box_a[3]), float(box_b[3]))
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, float(box_a[2] - box_a[0])) * max(0.0, float(box_a[3] - box_a[1]))
    area_b = max(0.0, float(box_b[2] - box_b[0])) * max(0.0, float(box_b[3] - box_b[1]))
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def _match_score(prev_box: np.ndarray, curr_box: np.ndarray, frame_diag: float) -> float:
    """
    IoU(50%) + 정규화 중심점 거리(50%) 혼합 매칭 점수.
    [선택 이유] 급격히 쓰러질 때 박스가 세로에서 가로로 변형되며 IoU가 순간 급감해도
    중심점 거리 점수가 보완해 주어 동일 작업자 ID가 끊기지 않도록 설계했습니다.
    """
    iou = _compute_iou(prev_box, curr_box)
    ca_x, ca_y = 0.5 * (prev_box[0] + prev_box[2]), 0.5 * (prev_box[1] + prev_box[3])
    cb_x, cb_y = 0.5 * (curr_box[0] + curr_box[2]), 0.5 * (curr_box[1] + curr_box[3])
    dist = float(np.hypot(ca_x - cb_x, ca_y - cb_y))
    dist_score = max(0.0, 1.0 - dist / max(frame_diag * 0.35, 1.0))
    return 0.5 * iou + 0.5 * dist_score


def get_foot_point(
    box: np.ndarray,
    kpts: np.ndarray,
    conf_thresh: float = CONF_THRESH,
) -> tuple[float, float]:
    """
    작업 구역 진입 판정용 발 위치 반환.
    [선택 이유] 카메라를 위에서 비스듬히 내려다볼 때 박스 중심은 바닥 실제 위치보다
    위쪽에 찍히므로, 바닥 접점인 발목 관절(15, 16)을 우선 사용하고 미검출 시 박스 하단 중앙으로 폴백합니다.
    """
    l_ok = kpts[15, 2] >= conf_thresh
    r_ok = kpts[16, 2] >= conf_thresh
    if l_ok and r_ok:
        return float(0.5 * (kpts[15, 0] + kpts[16, 0])), float(0.5 * (kpts[15, 1] + kpts[16, 1]))
    if l_ok:
        return float(kpts[15, 0]), float(kpts[15, 1])
    if r_ok:
        return float(kpts[16, 0]), float(kpts[16, 1])
    return float(0.5 * (box[0] + box[2])), float(box[3])


def is_in_work_zone(
    box: np.ndarray,
    kpts: np.ndarray,
    frame_w: int,
    frame_h: int,
    roi: tuple[float, float, float, float] = WORK_ZONE_ROI,
) -> bool:
    """발 위치 정규화 좌표 (nx, ny)가 작업 구역 WORK_ZONE_ROI 내부인지 판정"""
    fx, fy = get_foot_point(box, kpts)
    nx = fx / max(frame_w, 1)
    ny = fy / max(frame_h, 1)
    xmin, ymin, xmax, ymax = roi
    return (xmin <= nx <= xmax) and (ymin <= ny <= ymax)


@dataclass
class PersonTrack:
    """화면에 추적 중인 작업자 1명당 할당되는 상태 컨테이너"""
    track_id: int
    box: np.ndarray
    dq: deque = field(default_factory=lambda: deque(maxlen=WINDOW_SIZE))
    tracker: FallStateTracker = field(default_factory=FallStateTracker)
    prev_head_y: float | None = None
    missed: int = 0
    # [버그 수정] 신규 트랙 생성 직후 `_step_matched_track`에서 `hits += 1`이 호출되므로
    # 기본값이 0이어야 첫 프레임 hits=1, 2프레임 연속 검출 시 hits=2가 되어
    # `hits >= 2` 유령 박스 필터가 원래 의도대로 작동합니다.
    hits: int = 0
    pose_conf: float = 0.0
    in_zone: bool = True
    # [설계 추가] 작업 구역 안에서 낙상/누움(FALLING/FALLEN)에 진입했는지 기록.
    # 쓰러지는 반동으로 발목만 ROI 경계 밖으로 밀려나도 진행 중인 응급 경보가 꺼지지 않게 보호합니다.
    fell_in_zone: bool = False
    is_lying: bool = False
    lying_sec: float = 0.0
    motion: float = 0.0
    probs: np.ndarray = field(default_factory=lambda: np.array([1.0, 0.0, 0.0], dtype=np.float32))
    pred_cls: int = 0
    torso_deg: float = 0.0
    aspect_ratio: float = 0.0


class MultiPersonFallManager:
    """
    다중 인원(2인 1조) 독립 추적 + Stage 2 ONNX 추론 + FallStateTracker 실행 + 최위험 요약 집계
    """

    def __init__(
        self,
        sess_fall,
        fall_in_name: str,
        feature_fn,
        fall_prob_thresh: float = DEFAULT_FALL_PROB_THRESH,
    ):
        self.sess_fall = sess_fall
        self.fall_in_name = fall_in_name
        self.feature_fn = feature_fn
        self.fall_prob_thresh = float(fall_prob_thresh)
        self.tracks: dict[int, PersonTrack] = {}
        self.next_id = 1

    def _predict_fall(self, dq: deque) -> tuple[int, np.ndarray]:
        """
        20프레임(2.0초) 시퀀스 버퍼 -> Stage 2 ONNX 추론 -> 확률 임계값 기반 3클래스 판정.
        [선택 이유] Falling(1) + Fallen(2) 합산 확률이 `fall_prob_thresh` 미만이면
        강제 Normal(0)로 눌러 학습 시 클래스 가중치에 의한 과민 오경보를 방지합니다.
        """
        if len(dq) < WINDOW_SIZE:
            return 0, np.array([1.0, 0.0, 0.0], dtype=np.float32)

        x_seq = np.ascontiguousarray(np.asarray(dq, dtype=np.float32).T[None, ...])  # (1, 38, 20)
        logits = self.sess_fall.run(None, {self.fall_in_name: x_seq})[0]
        exp_l = np.exp(logits - np.max(logits, axis=1, keepdims=True))
        probs = (exp_l / np.sum(exp_l, axis=1, keepdims=True))[0]

        if float(probs[1] + probs[2]) < self.fall_prob_thresh:
            pred_cls = 0
        else:
            pred_cls = 1 if probs[1] > probs[2] else 2
        return pred_cls, probs

    def update(
        self,
        boxes: np.ndarray,
        scores: np.ndarray,
        kpts_all: np.ndarray,
        frame_shape: tuple[int, int],
        frame_ts: float,
    ) -> dict:
        frame_h, frame_w = frame_shape
        frame_area = float(max(frame_w * frame_h, 1))
        frame_diag = float(np.hypot(frame_w, frame_h))

        # -------------------------------------------------------------------
        # Step 1. 극소 노이즈 박스 제거 및 작업 구역(ROI) 판정
        # -------------------------------------------------------------------
        dets = []
        for i in range(len(boxes)):
            b = boxes[i]
            area = max(0.0, float(b[2] - b[0])) * max(0.0, float(b[3] - b[1]))
            if (area / frame_area) < MIN_BOX_AREA_RATIO:
                continue
            in_zone = is_in_work_zone(b, kpts_all[i], frame_w, frame_h)
            dets.append((b, float(scores[i]), kpts_all[i], in_zone))

        # -------------------------------------------------------------------
        # Step 2. 기존 트랙과 현재 검출 간 Greedy 매칭 (IoU + 중심점 거리)
        # -------------------------------------------------------------------
        track_ids = list(self.tracks.keys())
        pairs = []
        for tid in track_ids:
            t_box = self.tracks[tid].box
            for di, (d_box, _, _, _) in enumerate(dets):
                sc = _match_score(t_box, d_box, frame_diag)
                if sc >= TRACK_MATCH_THRESH:
                    pairs.append((sc, tid, di))
        pairs.sort(key=lambda x: x[0], reverse=True)

        matched_tracks = set()
        matched_dets = set()
        for _, tid, di in pairs:
            if tid in matched_tracks or di in matched_dets:
                continue
            matched_tracks.add(tid)
            matched_dets.add(di)
            self._step_matched_track(self.tracks[tid], dets[di], frame_ts)

        # -------------------------------------------------------------------
        # Step 3. 미매칭 기존 트랙 유예 업데이트 및 만료 삭제
        # [버그 수정] 미매칭 시 `pred_cls=0`을 하드코딩하지 않고 직전 `tr.pred_cls, tr.probs`를
        # 전달해야 바닥에 엎드린 직후 박스 자체가 유실되었을 때 state_tracker의
        # `is_occluded_after_lying and pred_cls == 2` 브리지 조건이 정상 동작합니다.
        # (단, state_tracker의 `fall_streak`에 `valid` 가드가 있으므로 NORMAL 오진입은 차단됩니다.)
        # -------------------------------------------------------------------
        empty_geom = {
            "valid": False,
            "valid_joints": np.zeros(17, dtype=bool),
            "norm_xy": np.zeros((17, 2), dtype=np.float32),
            "motion_xy": np.zeros((17, 2), dtype=np.float32),
            "torso_deg": 0.0,
            "aspect_ratio": 0.0,
        }
        to_delete = []
        for tid in track_ids:
            if tid in matched_tracks:
                continue
            tr = self.tracks[tid]
            tr.missed += 1

            is_lying, lying_sec, motion = tr.tracker.update(
                tr.pred_cls, empty_geom, frame_ts, probs=tr.probs
            )
            tr.is_lying = is_lying
            tr.lying_sec = lying_sec
            tr.motion = motion
            if tr.tracker.state == STATE_NORMAL:
                tr.fell_in_zone = False

            max_miss = (
                (LOST_GRACE_FRAMES + 5)
                if tr.tracker.state == STATE_FALLEN
                else TRACK_MAX_MISSED
            )
            if tr.missed > max_miss:
                to_delete.append(tid)

        for tid in to_delete:
            del self.tracks[tid]

        # -------------------------------------------------------------------
        # Step 4. 미매칭 신규 검출 -> 새 트랙 생성
        # -------------------------------------------------------------------
        for di, det in enumerate(dets):
            if di in matched_dets:
                continue
            d_box, _, _, _ = det
            tr = PersonTrack(track_id=self.next_id, box=d_box.copy())
            self.tracks[self.next_id] = tr
            self.next_id += 1
            self._step_matched_track(tr, det, frame_ts)

        # -------------------------------------------------------------------
        # Step 5. 최신 트랙 상태 기준 요약 집계 (Pi C MQTT / GPIO17 전송용)
        # [버그 수정] Step 2~4(매칭·삭제·생성)가 모두 끝난 시점에 집계해야
        # people_in_zone이 1프레임 지연되지 않고 현재 프레임 인원을 정확히 반영합니다.
        # -------------------------------------------------------------------
        people_in_zone = sum(
            1 for t in self.tracks.values()
            if t.in_zone and t.missed == 0 and t.hits >= 2
        )

        # 작업 구역 내 인원 또는 구역 내에서 쓰러진 뒤 발만 경계 밖으로 밀려난 인원만 경보 대상 포함
        lying_tracks = [
            t for t in self.tracks.values()
            if t.is_lying and (t.in_zone or t.fell_in_zone)
        ]
        if lying_tracks:
            worst = max(lying_tracks, key=lambda t: t.lying_sec)
            any_lying = True
            max_lying_sec = worst.lying_sec
            rep_conf = worst.pose_conf
            rep_state = worst.tracker.state
            worst_id = worst.track_id
        else:
            any_lying = False
            max_lying_sec = 0.0
            rep_conf = 0.0
            rep_state = STATE_NORMAL
            worst_id = None

        fall_confirmed = bool(any_lying and max_lying_sec >= FALL_CONFIRM_SEC)

        return {
            "people": int(people_in_zone),
            "lying": any_lying,
            "lying_sec": round(float(max_lying_sec), 3),
            "fall_confirmed": fall_confirmed,
            "conf": round(float(rep_conf), 3),
            "state": rep_state,
            "worst_id": worst_id,
            "active_tracks": list(self.tracks.values()),
        }

    def _step_matched_track(self, tr: PersonTrack, det: tuple, frame_ts: float):
        """매칭된(또는 방금 생성된) 단일 트랙의 1프레임 피처·추론·상태 갱신"""
        d_box, d_score, d_kpts, d_in_zone = det
        tr.box = d_box.copy()
        tr.pose_conf = d_score
        tr.in_zone = d_in_zone
        tr.missed = 0
        tr.hits += 1

        # 1) 38D 피처 및 기하 정보 추출
        feat_38, geom, tr.prev_head_y = self.feature_fn(d_kpts, tr.prev_head_y)

        # 2) 유효 관절 프레임만 시계열 버퍼(dq)에 반영 (0-벡터 오염 방지)
        #    작업 구역 밖에 있더라도 버퍼는 미리 채워 두어, 구역 진입 직후 2초 블라인드 구간을 없앱니다.
        if geom["valid"]:
            if len(tr.dq) == 0:
                tr.dq.extend([feat_38] * WINDOW_SIZE)
            else:
                tr.dq.append(feat_38)

        # 3) 작업 구역(ROI) 진입 제어
        # [선택 이유] 구역 밖 관람객이 NORMAL 상태에서 책상에 엎드리거나 앉아도
        # Stage 2 ONNX 추론과 낙상 상태 전이를 아예 건너뛰어 CPU 절약 + ROI 밖 오경보 원천 차단.
        # 반대로 이미 구역 안에서 FALLING/FALLEN에 들어간 작업자는 발이 밖으로 밀려나도 계속 추적합니다.
        prev_state = tr.tracker.state
        should_track_fall = tr.in_zone or tr.fell_in_zone or (prev_state != STATE_NORMAL)

        if not should_track_fall:
            pred_cls = 0
            probs = np.array([1.0, 0.0, 0.0], dtype=np.float32)
            tr.tracker._reset()
            is_lying, lying_sec, motion = False, 0.0, 0.0
            tr.fell_in_zone = False
        else:
            # [버그 수정] ONNX 이중 추론 제거:
            # - geom["valid"] == True : 새로 갱신된 dq로 ONNX 추론 1회만 수행
            # - geom["valid"] == False: dq가 변하지 않았으므로 재추론 생략하고 직전 pred_cls/probs 유지
            if geom["valid"]:
                pred_cls, probs = self._predict_fall(tr.dq)
            else:
                pred_cls, probs = tr.pred_cls, tr.probs

            is_lying, lying_sec, motion = tr.tracker.update(
                pred_cls, geom, frame_ts, probs=probs
            )

            # 구역 내에서 NORMAL -> FALLING/FALLEN 진입 시 플래그 고정, NORMAL 복귀 시 해제
            if tr.tracker.state == STATE_NORMAL:
                tr.fell_in_zone = False
            elif prev_state == STATE_NORMAL and tr.in_zone:
                tr.fell_in_zone = True

        tr.is_lying = is_lying
        tr.lying_sec = lying_sec
        tr.motion = motion
        tr.pred_cls = pred_cls
        tr.probs = probs
        tr.torso_deg = float(geom.get("torso_deg", 0.0))
        tr.aspect_ratio = float(geom.get("aspect_ratio", 0.0))