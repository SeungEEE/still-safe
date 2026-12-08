"""
core/state_tracker.py
---------------------
[역할]
단일 작업자(PersonTrack 1명)의 프레임별 AI 예측(pred_cls, probs)과 기하 정보(geom)를 결합해
3단계 상태 머신 [NORMAL -> FALLING -> FALLEN]을 관리하고,
최종 바닥 방치 시간(lying_sec) 및 기립 복귀를 판정합니다.
"""

import numpy as np
from configs.config import (
    STATE_NORMAL,
    STATE_FALLING,
    STATE_FALLEN,
    TRIGGER_STREAK,
    STATIC_LYING_FRAMES,
    RECOVER_FRAMES,
    LOST_GRACE_FRAMES,
    LYING_TORSO_DEG,
    LYING_ASPECT_RATIO,
    STAND_TORSO_DEG,
    STAND_ASPECT_RATIO,
    STATIC_MOTION_THRESH,
)

# ---------------------------------------------------------------------------
# 상태 전이 내부 타이밍 / 각도 / 확률 상수 (10 FPS 기준)
# ---------------------------------------------------------------------------
LYING_CONFIRM_FRAMES = 5       # 누운 자세 확정 최소 유지 프레임 (0.5초)
LYING_SETTLE_MOTION = 0.15     # 바닥 접촉 후 움직임이 가라앉았다고 보는 상한
FALLING_CANCEL_FRAMES = 5      # FALLING 중 정상 자세 유지 시 오진입 취소 프레임 (0.5초)
FALLING_TIMEOUT_FRAMES = 30    # FALLING 후 누움 미확정 시 자동 해제 타임아웃 (3.0초)
OCCLUSION_BRIDGE_FRAMES = 10   # 누움 직후 관절 일시 유실(엎드림) 브리지 유지 길이 (1.0초)

DEEP_LYING_TORSO_DEG = 68.0    # AI가 Normal이어도 완전 수평 누움으로 인정하는 최소 각도
DIAG_LYING_TORSO_DEG = 42.0    # 하체 검출 + AI Fallen/낮은 종횡비일 때 대각선 누움 최소 각도
UPRIGHT_RECOVER_DEG = 35.0     # 상체가 세워졌다고 보는 복귀 기준 각도

AI_CONFIDENT_LYING_PROB = 0.88 # 모델 고확신 누움 기준 (정면 축 원근 압축 보완)

# 의자 착석 필터: 정강이가 아래로 서 있으면서 상체가 40~91도 숙여진 경우(의자 앉기·테이블 기대기) 차단
ENABLE_SEATED_FILTER = True
SEATED_TORSO_MIN_DEG = 40.0
SEATED_TORSO_MAX_DEG = 91.0
SEATED_ASPECT_MAX = 1.45
SEATED_ANKLE_DROP_MIN = 0.55
SEATED_SHIN_DROP_MIN = 0.40
SEATED_SHIN_MAX_DEG = 42.0


class FallStateTracker:
    """
    단일 작업자(PersonTrack 1명)의 낙상 상태 머신 [NORMAL -> FALLING -> FALLEN] 관리 클래스.

    - 입력 (매 프레임 `update()` 호출):
      * pred_cls : int — Stage 2 시계열 모델의 3클래스 판정 (0=Normal, 1=Falling, 2=Fallen)
      * geom     : dict — `extract_person_step()`이 반환한 기하·움직임·하체 정보 딕셔너리
      * frame_ts : float — 현재 프레임 타임스탬프 (초)
      * probs    : np.ndarray | None, shape (3,) — EMA 스무딩된 클래스 확률 [p_normal, p_falling, p_fallen]
    - 처리 역할:
      AI 확률 예측과 신체 기하 규칙(몸통 각도·종횡비·움직임·정강이 수직도·가림 브리지)을 융합해
      단발 오탐·의자 착석·정면 엎드림 가림을 방어하면서 최종 `FALLEN` 상태와 지속 시간(`lying_sec`)을 판정합니다.
    - 출력 (`update()` 반환):
      * (is_lying: bool, lying_sec: float, motion: float)
    """

    def __init__(
        self,
        trigger_streak: int = TRIGGER_STREAK,
        static_lying_frames: int = STATIC_LYING_FRAMES,
        recover_frames: int = RECOVER_FRAMES,
        lost_grace_frames: int = LOST_GRACE_FRAMES,
        enable_seated_filter: bool = ENABLE_SEATED_FILTER,
    ):
        self.trigger_streak = trigger_streak
        self.static_lying_frames = static_lying_frames
        self.recover_frames = recover_frames
        self.lost_grace_frames = lost_grace_frames
        self.enable_seated_filter = enable_seated_filter
        self._reset()

    def _calc_motion(self, geom: dict) -> float:
        """
        직전 프레임과 현재 프레임 모두에서 유효하게 검출된 관절들의 이동량 중앙값(motion)을 계산합니다.
        """
        motion = 0.0
        cur_xy = geom.get("motion_xy")
        if cur_xy is None:
            cur_xy = geom.get("norm_xy")

        if geom.get("valid", False) and cur_xy is not None:
            cur_mask = geom.get("valid_joints", np.any(cur_xy != 0, axis=1))
            if self.prev_motion_xy is not None and self.prev_mask is not None:
                both_valid = cur_mask & self.prev_mask
                if np.any(both_valid):
                    dists = np.linalg.norm(
                        cur_xy[both_valid] - self.prev_motion_xy[both_valid], axis=1
                    )
                    motion = float(np.median(dists))
            self.prev_motion_xy = cur_xy.copy()
            self.prev_mask = cur_mask.copy()
        else:
            self.prev_motion_xy = None
            self.prev_mask = None
        return motion

    def update(
        self,
        pred_cls: int,
        geom: dict,
        frame_ts: float,
        probs: np.ndarray | None = None,
    ):
        valid = bool(geom.get("valid", False))
        motion = self._calc_motion(geom)

        torso_deg = float(geom.get("torso_deg", 0.0))
        aspect_ratio = float(geom.get("aspect_ratio", 0.0))
        has_lower_body = bool(geom.get("has_lower_body", False))
        ankle_below_hip = float(geom.get("ankle_below_hip", 0.0))
        has_shin = bool(geom.get("has_shin", False))
        shin_drop = float(geom.get("shin_drop", 0.0))
        shin_deg = float(geom.get("shin_deg", 90.0))

        # -------------------------------------------------------------------
        # 1. 의자 착석 필터 (의자 앉기 · 테이블 기대기 오탐 차단)
        # -------------------------------------------------------------------
        is_seated_legs = (
            self.enable_seated_filter
            and valid
            and has_shin
            and (ankle_below_hip >= SEATED_ANKLE_DROP_MIN)
            and (shin_drop >= SEATED_SHIN_DROP_MIN)
            and (shin_deg <= SEATED_SHIN_MAX_DEG)
        )
        is_seated_vertical = (
            is_seated_legs
            and (SEATED_TORSO_MIN_DEG <= torso_deg < SEATED_TORSO_MAX_DEG)
            and (aspect_ratio < SEATED_ASPECT_MAX)
        )

        # -------------------------------------------------------------------
        # 2. 기립 / 누움 자세 판정 (AI 확률 + 신체 기하 다중 조건 융합)
        # -------------------------------------------------------------------
        p_lying = float(probs[2]) if (probs is not None and len(probs) >= 3) else 0.0

        # 명백한 직립 자세 (AI가 누움(pred_cls == 2)을 강하게 보지 않을 때만 직립으로 인정)
        is_standing_pose = valid and (p_lying < 0.60) and (
            (torso_deg < STAND_TORSO_DEG) and (aspect_ratio > STAND_ASPECT_RATIO)
        )

        # 완전 수평 누움 (>= 68°)
        is_deep_lying = valid and (not is_seated_vertical) and (torso_deg >= DEEP_LYING_TORSO_DEG)

        # AI 고확신 누움 (p_fallen >= 0.88):
        # 의자에 앉아 있는 경우(is_seated_legs)만 제외하고, 정면 축 누움으로 D가 작게 나와도 누움 인정
        is_ai_confident_lying = (
            valid
            and (not is_seated_legs)
            and (pred_cls == 2)
            and (p_lying >= AI_CONFIDENT_LYING_PROB)
        )

        # 종합 누움 판정
        is_lying_pose = valid and (not is_seated_vertical) and (
            is_deep_lying
            or is_ai_confident_lying
            or (has_lower_body and torso_deg >= LYING_TORSO_DEG and pred_cls != 0)
            or (has_lower_body and torso_deg >= DIAG_LYING_TORSO_DEG and aspect_ratio < LYING_ASPECT_RATIO)
            or (has_lower_body and pred_cls == 2 and torso_deg >= DIAG_LYING_TORSO_DEG)
        )
        is_settled_lying = is_lying_pose and (motion < LYING_SETTLE_MOTION)

        # 복귀 가능한 직립/상체 세움 자세
        is_upright_pose = valid and (not is_lying_pose) and (p_lying < 0.50) and (
            is_standing_pose or is_seated_vertical or (torso_deg < UPRIGHT_RECOVER_DEG)
        )

        # -------------------------------------------------------------------
        # 3. 엎드림 직후 관절 일시 유실 브리지
        # -------------------------------------------------------------------
        if valid:
            self.invalid_frames = 0
            if is_lying_pose:
                self.recent_lying_frames = OCCLUSION_BRIDGE_FRAMES
            elif is_upright_pose:
                self.recent_lying_frames = 0
            else:
                self.recent_lying_frames = max(0, self.recent_lying_frames - 1)
            is_occluded_after_lying = False
        else:
            self.invalid_frames += 1
            had_recent_lying = self.recent_lying_frames > 0
            self.recent_lying_frames = max(0, self.recent_lying_frames - 1)
            is_occluded_after_lying = (
                had_recent_lying and (self.invalid_frames <= OCCLUSION_BRIDGE_FRAMES)
            )

        # -------------------------------------------------------------------
        # 4. 3-State 상태 머신 (NORMAL / FALLING / FALLEN)
        # -------------------------------------------------------------------
        if self.state == STATE_NORMAL:
            self.fall_streak = (
                (self.fall_streak + 1)
                if (valid and (not is_seated_vertical) and pred_cls == 1)
                else 0
            )

            if valid and pred_cls == 2 and is_settled_lying:
                self.fallen_streak += 1
            elif valid:
                self.fallen_streak = max(0, self.fallen_streak - 1)
            else:
                self.fallen_streak = 0

            self.static_lying_streak = (
                (self.static_lying_streak + 1)
                if (is_deep_lying and motion < STATIC_MOTION_THRESH)
                else 0
            )

            if self.fall_streak >= self.trigger_streak:
                self.state = STATE_FALLING
                self.fall_start_ts = frame_ts
                self.falling_frames = 0
                self.lying_confirm_streak = 0
                self.falling_cancel_streak = 0
            elif (
                self.fallen_streak >= LYING_CONFIRM_FRAMES
                or self.static_lying_streak >= self.static_lying_frames
            ):
                self._enter_fallen(frame_ts)

        elif self.state == STATE_FALLING:
            self.falling_frames += 1

            if is_settled_lying or (is_occluded_after_lying and pred_cls == 2):
                self.lying_confirm_streak += 1
            elif not is_occluded_after_lying:
                self.lying_confirm_streak = 0

            if self.lying_confirm_streak >= LYING_CONFIRM_FRAMES:
                self._enter_fallen(self.fall_start_ts or frame_ts)
            elif is_standing_pose and pred_cls == 0:
                self._reset()
            elif valid and (not is_lying_pose) and pred_cls == 0:
                self.falling_cancel_streak += 1
                if self.falling_cancel_streak >= FALLING_CANCEL_FRAMES:
                    self._reset()
            else:
                self.falling_cancel_streak = 0

            if (
                self.state == STATE_FALLING
                and self.lying_confirm_streak == 0
                and self.falling_frames >= FALLING_TIMEOUT_FRAMES
            ):
                self._reset()

        elif self.state == STATE_FALLEN:
            if not valid:
                self.lost_frames += 1
                if self.lost_frames > self.lost_grace_frames:
                    self._reset()
            else:
                self.lost_frames = 0
                is_clear_seated_recover = is_seated_legs and (torso_deg < 45.0)
                if (is_upright_pose and pred_cls == 0) or is_clear_seated_recover:
                    self.recover_streak += 1
                    if self.recover_streak >= self.recover_frames:
                        self._reset()
                else:
                    self.recover_streak = 0

        is_lying = self.state == STATE_FALLEN
        lying_sec = round(frame_ts - self.fall_start_ts, 2) if (is_lying and self.fall_start_ts) else 0.0
        return is_lying, lying_sec, round(motion, 4)

    def _enter_fallen(self, start_ts: float):
        self.state = STATE_FALLEN
        self.fall_start_ts = start_ts
        self.falling_frames = 0
        self.recover_streak = 0
        self.lost_frames = 0
        self.static_lying_streak = 0
        self.lying_confirm_streak = 0
        self.falling_cancel_streak = 0

    def _reset(self):
        self.state = STATE_NORMAL
        self.fall_streak = 0
        self.fallen_streak = 0
        self.static_lying_streak = 0
        self.falling_frames = 0
        self.lying_confirm_streak = 0
        self.falling_cancel_streak = 0
        self.recover_streak = 0
        self.lost_frames = 0
        self.recent_lying_frames = 0
        self.invalid_frames = 0
        self.fall_start_ts = None
        self.prev_motion_xy = None
        self.prev_mask = None