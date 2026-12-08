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
from core.kpt_smoother import KeypointOneEuroFilter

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
    """
    두 바운딩 박스 간의 IoU(Intersection over Union)를 스칼라로 계산합니다.

    - 입력 (Input):
      * box_a, box_b : np.ndarray, shape (4,) — [x1, y1, x2, y2] 픽셀 좌표
    - 처리 역할: 트랙 간 프레임 매칭 시 공간 중첩 비율 계산
    - 출력 (Output): float — [0.0, 1.0] 범위의 IoU (겹치지 않으면 0.0)
    """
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
    기존 트랙 박스와 현재 프레임 검출 박스 간 IoU(50%) + 정규화 중심점 거리(50%) 혼합 유사도를 계산합니다.

    - 입력 (Input):
      * prev_box   : np.ndarray, shape (4,) — 이전 프레임 트랙 박스 [x1, y1, x2, y2]
      * curr_box   : np.ndarray, shape (4,) — 현재 프레임 검출 박스 [x1, y1, x2, y2]
      * frame_diag : float — 프레임 대각선 길이 `hypot(W, H)` (해상도 독립 거리 정규화 분모)
    - 처리 역할: IoU와 중심점 거리 점수(`frame_diag * 0.35` 이내 선형 감쇠)를 50:50 평균
    - 출력 (Output): float — [0.0, 1.0] 매칭 유사도 점수

    [설계 의도 / 방어 버그]
    작업자가 급격히 쓰러질 때 박스가 세로형에서 가로형으로 급변하면서 IoU가 순간 0.1 이하로 급락합니다.
    순수 IoU 매칭만 쓰면 ID가 끊기고 새 트랙이 생성되어 20프레임 버퍼와 FALLING 상태가 리셋되므로,
    중심점 거리 점수를 50% 결합해 낙상 순간에도 동일 작업자 ID를 끝까지 유지합니다.
    """
    iou = _compute_iou(prev_box, curr_box)
    ca_x, ca_y = 0.5 * (prev_box[0] + prev_box[2]), 0.5 * (prev_box[1] + prev_box[3])
    cb_x, cb_y = 0.5 * (curr_box[0] + curr_box[2]), 0.5 * (curr_box[1] + curr_box[3])
    dist = float(np.hypot(ca_x - cb_x, ca_y - cb_y))
    # 프레임 대각선의 35% 이상 이동하면 거리 점수 0.0으로 포화 (서로 다른 원거리 인원 오매칭 방지)
    dist_score = max(0.0, 1.0 - dist / max(frame_diag * 0.35, 1.0))
    return 0.5 * iou + 0.5 * dist_score


def get_foot_point(
    box: np.ndarray,
    kpts: np.ndarray,
    conf_thresh: float = CONF_THRESH,
) -> tuple[float, float]:
    """
    작업 구역(ROI) 진입 판정용 발 접점 좌표 (fx, fy)를 산출합니다.

    - 입력 (Input):
      * box         : np.ndarray, shape (4,)    — 사람 바운딩 박스 [x1, y1, x2, y2]
      * kpts        : np.ndarray, shape (17, 3) — COCO 관절 (x, y, conf)
      * conf_thresh : float — 발목 관절 유효 판정 임계값 (기본 0.3)
    - 처리 역할:
      좌/우 발목(15, 16)이 모두 유효하면 중점, 한쪽만 유효하면 해당 발목,
      둘 다 미검출이면 바운딩 박스 하단 중앙으로 폴백합니다.
    - 출력 (Output): tuple[float, float] — 원본 프레임 기준 발 위치 (fx, fy)

    [설계 의도]
    천장/벽면 비스듬한 카메라 시점에서는 박스 중심점이 바닥 접지 위치보다 위쪽에 찍혀
    작업 구역 경계 판정이 어긋나므로, 실제 바닥 접점인 발목 관절을 최우선으로 사용합니다.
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
    """
    발 위치 정규화 좌표 (nx, ny)가 작업 구역 `WORK_ZONE_ROI` 내부에 있는지 판정합니다.

    - 입력 (Input):
      * box, kpts        : np.ndarray (4,), (17, 3) — 사람 박스 및 17관절
      * frame_w, frame_h : int — 원본 프레임 너비·높이 (픽셀)
      * roi              : tuple[float, float, float, float] — 정규화 구역 (xmin, ymin, xmax, ymax)
    - 처리 역할: 발 위치를 [0, 1] 정규화한 뒤 ROI 사각형 내부 포함 여부 검사
    - 출력 (Output): bool — 작업 구역 내부이면 True
    """
    fx, fy = get_foot_point(box, kpts)
    nx = fx / max(frame_w, 1)
    ny = fy / max(frame_h, 1)
    xmin, ymin, xmax, ymax = roi
    return (xmin <= nx <= xmax) and (ymin <= ny <= ymax)


@dataclass
class PersonTrack:
    """
    화면에 추적 중인 작업자 1명당 독립적으로 할당되는 상태·시계열 버퍼 컨테이너.

    - 구성 역할:
      * 공간 추적 상태: `track_id`, `box (4,)`, `missed`, `hits`, `pose_conf`, `in_zone`, `fell_in_zone`
      * 시계열 추론 버퍼: `dq` (길이 20, 각 원소 38D float32), `prev_head_y`
      * 낙상 판정 상태: `tracker` (`FallStateTracker`), `is_lying`, `lying_sec`, `motion`, `probs (3,)`, `pred_cls`
      * 디버그 HUD 표시용 스냅샷: `torso_deg`, `aspect_ratio`
    """
    track_id: int
    box: np.ndarray
    dq: deque = field(default_factory=lambda: deque(maxlen=WINDOW_SIZE))
    tracker: FallStateTracker = field(default_factory=FallStateTracker)
    smoother: KeypointOneEuroFilter = field(default_factory=KeypointOneEuroFilter)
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
    다중 인원(2인 1조) 독립 추적 + Stage 2 ONNX 추론 + FallStateTracker 실행 + 최위험 요약 집계 클래스.

    - 입력 (매 프레임 `update()`):
      * boxes (M, 4), scores (M,), kpts_all (M, 17, 3), frame_shape (H, W), frame_ts (float)
    - 처리 역할:
      노이즈 필터링 -> Greedy 트랙 매칭 -> 미매칭 유예/삭제 -> 신규 트랙 생성 ->
      구역 내 활성 인원수 및 최위험 1명 기준 MQTT/GPIO 요약 dict 산출
    - 출력 (`update()` 반환):
      * dict — `people`, `lying`, `lying_sec`, `fall_confirmed`, `conf`, `state`, `worst_id`, `active_tracks`
    """

    def __init__(
        self,
        sess_fall,
        fall_in_name: str,
        feature_fn,
        fall_prob_thresh: float = DEFAULT_FALL_PROB_THRESH,
    ):
        """
        Stage 2 ONNX 세션과 38D 피처 추출 함수를 주입받아 다중 트랙 관리자를 초기화합니다.

        - 입력 (Input):
          * sess_fall        : ort.InferenceSession — Stage 2 ONNX 세션 (`fall_stgcn_le.onnx`)
          * fall_in_name     : str — ONNX 입력 텐서 이름 (예: `"input"`)
          * feature_fn       : Callable — 단일 인원 `(kpts, prev_head_y) -> (feat_38, geom, next_head_y)` 함수
          * fall_prob_thresh : float — 낙상 합산 확률 `p(Falling)+p(Fallen)` 최소 문턱값 (기본 0.65)
        - 처리 역할: 세션·함수 바인딩 및 활성 트랙 딕셔너리(`self.tracks`) 초기화
        - 출력 (Output): None
        """
        self.sess_fall = sess_fall
        self.fall_in_name = fall_in_name
        self.feature_fn = feature_fn
        self.fall_prob_thresh = float(fall_prob_thresh)
        self.tracks: dict[int, PersonTrack] = {}
        self.next_id = 1

    def _predict_fall(self, dq: deque) -> tuple[int, np.ndarray]:
        """
        20프레임(2.0초) 시계열 버퍼로 Stage 2 ONNX 모델을 1회 추론해 3클래스 예측과 확률을 반환합니다.

        - 입력 (Input):
          * dq : deque — 최대 길이 20, 각 원소 shape (38,) float32 피처 벡터
        - 처리 역할:
          1) 텐서 변환: `list[(38,)] (len=20)` -> `(20, 38)` -> `.T[None, ...]` -> `(1, 38, 20)` contiguous float32
          2) ONNX 추론: `(1, 38, 20)` -> `logits (1, 3)` -> 수치 안정 Softmax -> `probs (3,)`
          3) 합산 확률 임계값 필터: `probs[1] + probs[2] < fall_prob_thresh`이면 강제 Normal(0) 판정
        - 출력 (Output):
          * (pred_cls: int, probs: np.ndarray shape (3,) float32)

        [설계 의도 / 방어 버그]
        학습 시 클래스 불균형 가중치 `[1.0, 6.0, 2.56]`을 부여했기 때문에 단순 `argmax`를 쓰면
        `(p_falling + p_fallen)`이 낮을 때도 낙상으로 튀는 과민 오경보가 발생합니다.
        `fall_prob_thresh(0.65)` 필터로 정상 동작 오탐을 억제하면서 낙상 Recall을 보존합니다.
        """
        # [예외 방어] 버퍼가 20프레임 미만이면 추론 불가 -> 안전 기본값(Normal, p=[1,0,0]) 반환
        if len(dq) < WINDOW_SIZE:
            return 0, np.array([1.0, 0.0, 0.0], dtype=np.float32)

        # 텐서 차원 변화: deque(20 x (38,)) -> (20, 38) -> transpose (38, 20) -> 배치 축 추가 (1, 38, 20)
        x_seq = np.ascontiguousarray(np.asarray(dq, dtype=np.float32).T[None, ...])  # (1, 38, 20)
        logits = self.sess_fall.run(None, {self.fall_in_name: x_seq})[0]
        # 오버플로 방지를 위해 행별 최댓값을 빼는 수치 안정 Softmax 적용: (1, 3) -> (3,)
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
        """
        현재 프레임의 전체 사람 검출 결과를 기존 트랙들과 매칭·갱신하고 시스템 요약 상태를 반환합니다.

        - 입력 (Input):
          * boxes       : np.ndarray, shape (M, 4)     — 원본 해상도 사람 바운딩 박스 [x1, y1, x2, y2]
          * scores      : np.ndarray, shape (M,)       — 각 사람 검출 신뢰도
          * kpts_all    : np.ndarray, shape (M, 17, 3) — 각 사람의 COCO 17관절 (x, y, conf)
          * frame_shape : tuple[int, int]              — 원본 프레임 (H, W)
          * frame_ts    : float                        — 현재 프레임 타임스탬프 (초)
        - 처리 역할:
          Step 1(노이즈 필터 & ROI) -> Step 2(Greedy 매칭 & 갱신) -> Step 3(미매칭 유예/삭제) ->
          Step 4(신규 트랙 생성) -> Step 5(최신 트랙 기준 최위험 1명 및 구역 인원수 집계)
        - 출력 (Output):
          * dict: `people`(int), `lying`(bool), `lying_sec`(float), `fall_confirmed`(bool),
            `conf`(float), `state`(str), `worst_id`(int|None), `active_tracks`(list[PersonTrack])
        """
        frame_h, frame_w = frame_shape
        frame_area = float(max(frame_w * frame_h, 1))
        frame_diag = float(np.hypot(frame_w, frame_h))

        # -------------------------------------------------------------------
        # Step 1. 극소 노이즈 박스 제거 및 작업 구역(ROI) 판정
        # - 화면 면적의 0.5% 미만인 원거리/배경 오검출 조각은 트랙 생성 전에 조기 차단합니다.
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
        # - 모든 (기존 트랙, 현재 검출) 쌍 중 임계값(0.25) 이상인 후보를 점수 내림차순 정렬해 1:1 매칭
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
            # 이미 매칭된 트랙 또는 검출은 중복 배정 방지
            if tid in matched_tracks or di in matched_dets:
                continue
            matched_tracks.add(tid)
            matched_dets.add(di)
            self._step_matched_track(self.tracks[tid], dets[di], frame_ts)

        # -------------------------------------------------------------------
        # Step 3. 미매칭 기존 트랙 유예 업데이트 및 만료 삭제
        # [설계 의도 / 방어 버그]
        # 미매칭 시 `pred_cls=0`을 하드코딩하지 않고 직전 `tr.pred_cls, tr.probs`를 전달해야
        # 바닥에 엎드린 직후 박스 자체가 유실되었을 때 state_tracker의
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

            # [트랙 삭제 유예 차등화] FALLEN 상태 트랙은 가림 복구 기회를 더 주도록 LOST_GRACE_FRAMES+5(2.0초) 유지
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
        # Step 4. 미매칭 신규 검출 -> 새 트랙 생성 및 첫 프레임 스텝 실행
        # - PersonTrack.hits 기본값이 0이므로 아래 `_step_matched_track` 호출 직후 hits=1이 됩니다.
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
        # [설계 의도 / 방어 버그]
        # 1) Step 2~4(매칭·삭제·생성)가 모두 끝난 시점에 집계해야 `people_in_zone`이 1프레임 지연되지 않습니다.
        # 2) `t.hits >= 2` 조건으로 1프레임만 깜빡인 유령 오검출 박스를 인원 집계와 경보 대상에서 배제합니다.
        # -------------------------------------------------------------------
        people_in_zone = sum(
            1 for t in self.tracks.values()
            if t.in_zone and t.missed == 0 and t.hits >= 2
        )

        # 작업 구역 내 인원 또는 구역 내에서 쓰러진 뒤 발만 경계 밖으로 밀려난 인원(`fell_in_zone`)만 경보 대상 포함
        # 단 1프레임만 검출된 미확정 트랙(hits < 2)은 절대 응급 경보 대상에 올리지 않음
        lying_tracks = [
            t for t in self.tracks.values()
            if t.is_lying and t.hits >= 2 and (t.in_zone or t.fell_in_zone)
        ]
        if lying_tracks:
            # 다중 인원 중 동시에 2명 이상 쓰러져도 가장 오래 방치된(가장 위험한) 1명을 대표값으로 보고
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

        # 최종 응급 경보(GPIO17 LOW / MQTT signal.fall=True): 쓰러짐 상태가 5.0초 이상 지속될 때만 확정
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
        """
        매칭된(또는 방금 생성된) 단일 트랙의 1프레임 피처 추출·ONNX 추론·상태 머신 갱신을 수행합니다.

        - 입력 (Input):
          * tr       : PersonTrack — 갱신 대상 작업자 트랙 객체 (in-place 수정)
          * det      : tuple(box (4,), score float, kpts (17, 3), in_zone bool) — 현재 프레임 검출 정보
          * frame_ts : float — 현재 프레임 타임스탬프 (초)
        - 처리 역할:
          1) `(17, 3) -> (38,)` 38D 피처 및 기하 정보 산출
          2) 유효 프레임만 20프레임 버퍼(`tr.dq`)에 적재 (첫 유효 프레임은 20회 복제해 콜드스타트 지연 제거)
          3) 작업 구역(`in_zone` 또는 `fell_in_zone`) 대상만 Stage 2 ONNX 1회 추론 + EMA 스무딩 후 상태 갱신
        - 출력 (Output): None (`tr` 객체의 필드들을 직접 갱신)
        """
        d_box, d_score, d_kpts, d_in_zone = det
        tr.box = d_box.copy()
        tr.pose_conf = d_score
        tr.in_zone = d_in_zone
        tr.missed = 0
        tr.hits += 1

        # 0) 트랙별 One Euro Filter로 관절 지터(팍팍 튀는 현상) 스무딩
        smooth_kpts = tr.smoother(d_kpts, frame_ts)

        # 1) 피처 및 기하 정보 추출 (스무딩된 관절 좌표 사용)
        feat_38, geom, tr.prev_head_y = self.feature_fn(smooth_kpts, tr.prev_head_y)

        # 2) 유효 관절 프레임만 시계열 버퍼(dq)에 반영
        # [설계 의도]
        # - 무효(0-벡터) 프레임을 dq에 넣으면 시계열 버퍼가 0으로 오염되어 ST-GCN 추론이 흔들립니다.
        # - 첫 유효 프레임 수신 시 `[feat_38] * 20`으로 버퍼를 즉시 채워, 신규 진입 후 2.0초를 기다리지 않고
        #   바로 Stage 2 추론을 가동할 수 있게 합니다(초기 바닥 방치/즉시 낙상 대응).
        if geom["valid"]:
            if len(tr.dq) == 0:
                tr.dq.extend([feat_38] * WINDOW_SIZE)
            else:
                tr.dq.append(feat_38)

        # 3) 작업 구역(ROI) 진입 제어
        # - 구역 밖 행인(`in_zone=False`)은 ONNX 추론을 생략해 CPU를 절약하고 오경보를 원천 차단합니다.
        # - 단, 이미 구역 안에서 쓰러지기 시작한 작업자(`fell_in_zone` 또는 `prev_state != NORMAL`)는
        #   발이 경계 밖으로 밀려나도 추론과 상태 추적을 계속 유지합니다.
        prev_state = tr.tracker.state
        should_track_fall = tr.in_zone or tr.fell_in_zone or (prev_state != STATE_NORMAL)

        if not should_track_fall:
            pred_cls = 0
            probs = np.array([1.0, 0.0, 0.0], dtype=np.float32)
            tr.tracker._reset()
            is_lying, lying_sec, motion = False, 0.0, 0.0
            tr.fell_in_zone = False
        else:
            # ONNX 1회 추론 + EMA(지수이동평균, α=0.45) 확률 스무딩
            # [설계 의도] 1프레임 단발 확률 스파이크를 완화(0.45*현재 + 0.55*직전)한 뒤
            # `fall_prob_thresh(0.65)`를 적용해 안정적인 `pred_cls`를 상태 머신에 전달합니다.
            if geom["valid"]:
                _, raw_probs = self._predict_fall(tr.dq)
                probs = raw_probs if tr.hits <= 1 else (0.45 * raw_probs + 0.55 * tr.probs)
                if float(probs[1] + probs[2]) < self.fall_prob_thresh:
                    pred_cls = 0
                else:
                    pred_cls = 1 if probs[1] > probs[2] else 2
            else:
                # 관절 무효 프레임은 직전 추론 결과를 유지해 상태 머신의 엎드림 가림 브리지와 연동
                pred_cls, probs = tr.pred_cls, tr.probs

            is_lying, lying_sec, motion = tr.tracker.update(
                pred_cls, geom, frame_ts, probs=probs
            )

            # 구역 내에서 NORMAL -> FALLING/FALLEN 진입 시 경보 유지 래치(`fell_in_zone`) 설정, NORMAL 복귀 시 해제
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