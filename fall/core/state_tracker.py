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

DEEP_LYING_TORSO_DEG = 68.0    # 완전 수평 누움 최소 각도
DIAG_LYING_TORSO_DEG = 42.0    # 대각선 누움 최소 각도
UPRIGHT_RECOVER_DEG = 35.0     # 상체가 세워졌다고 보는 복귀 기준 각도

AI_CONFIDENT_LYING_PROB = 0.85

# 착석 / 쪼그려 숙이기 / 서서 허리 숙이기 필터
ENABLE_SEATED_FILTER = True
SEATED_TORSO_MIN_DEG = 45.0
SEATED_TORSO_MAX_DEG = 95.0
SEATED_ANKLE_DROP_MIN = 0.35
SEATED_SHIN_DROP_MIN = 0.25
SEATED_SHIN_MAX_DEG = 46.0
STANDING_ANKLE_DROP_MIN = 0.85


class FallStateTracker:
    """
    단일 작업자(PersonTrack 1명)의 낙상 상태 머신 [NORMAL -> FALLING -> FALLEN] 관리 클래스.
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
        p_lying = float(probs[2]) if (probs is not None and len(probs) >= 3) else 0.0

        # -------------------------------------------------------------------
        # 1. 의자 착석 / 쪼그려 숙이기 / 서서 허리 숙이기 필터
        # -------------------------------------------------------------------
        is_seated_legs = (
            self.enable_seated_filter
            and valid
            and has_shin
            and (ankle_below_hip >= SEATED_ANKLE_DROP_MIN)
            and (shin_drop >= SEATED_SHIN_DROP_MIN)
            and (shin_deg <= SEATED_SHIN_MAX_DEG)
        )
        is_standing_legs = (
            self.enable_seated_filter
            and valid
            and has_lower_body
            and (ankle_below_hip >= STANDING_ANKLE_DROP_MIN)
            and (shin_deg <= SEATED_SHIN_MAX_DEG)
        )
        is_upright_legs = is_seated_legs or is_standing_legs
        is_seated_vertical = (
            is_upright_legs
            and (SEATED_TORSO_MIN_DEG <= torso_deg <= SEATED_TORSO_MAX_DEG)
        )

        # -------------------------------------------------------------------
        # 2. 기립 / 누움 자세 판정 (AI 확률 + 신체 기하 다중 조건 융합)
        # -------------------------------------------------------------------
        is_standing_pose = valid and (
            (torso_deg < STAND_TORSO_DEG) and (aspect_ratio > STAND_ASPECT_RATIO)
        )

        # 완전 수평 누움 (>= 68°): 쪼그려 숙임(Fn: 0.01~0.08) 오탐 차단을 위해 p_lying >= 0.15 필수
        is_deep_lying = (
            valid
            and (not is_upright_legs)
            and (torso_deg >= DEEP_LYING_TORSO_DEG)
            and (p_lying >= 0.15)
        )

        # AI 고확신 누움 (p_fallen >= 0.85)
        is_ai_confident_lying = (
            valid
            and (not is_upright_legs)
            and (not is_standing_pose)
            and (pred_cls == 2)
            and (p_lying >= AI_CONFIDENT_LYING_PROB)
        )

        # 정면/대각선 천장 보고 누움 (52° <= D < 68°, R < 0.82, 움직임 안정)
        # [수정] D >= 68° 고개 숙인 쪼그려 앉기(01:08~01:12, D=82~86°)가 우회 통과하지 않도록 상한 제한
        is_supine_diag_lying = (
            valid
            and (not is_upright_legs)
            and (52.0 <= torso_deg < DEEP_LYING_TORSO_DEG)
            and (aspect_ratio < 0.82)
            and (motion < LYING_SETTLE_MOTION)
        )

        # 종합 누움 판정 (모든 혼합 경로에서 p_lying >= 0.15 확인)
        is_lying_pose = valid and (not is_upright_legs) and (
            is_deep_lying
            or is_ai_confident_lying
            or is_supine_diag_lying
            or (has_lower_body and torso_deg >= LYING_TORSO_DEG and p_lying >= 0.15)
            or (has_lower_body and torso_deg >= DIAG_LYING_TORSO_DEG and aspect_ratio < LYING_ASPECT_RATIO and p_lying >= 0.15)
            or (has_lower_body and pred_cls == 2 and p_lying >= 0.15 and torso_deg >= DIAG_LYING_TORSO_DEG)
        )
        is_settled_lying = is_lying_pose and (motion < LYING_SETTLE_MOTION)

        is_upright_pose = valid and (not is_lying_pose) and (
            is_standing_pose or is_seated_vertical or is_upright_legs or (torso_deg < UPRIGHT_RECOVER_DEG)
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
                if (valid and (not is_upright_legs) and pred_cls == 1 and p_lying >= 0.15)
                else 0
            )

            if valid and pred_cls == 2 and is_settled_lying and p_lying >= 0.15:
                self.fallen_streak += 1
            elif valid:
                self.fallen_streak = max(0, self.fallen_streak - 1)
            else:
                self.fallen_streak = 0

            self.static_lying_streak = (
                (self.static_lying_streak + 1)
                if ((is_deep_lying or is_supine_diag_lying) and motion < LYING_SETTLE_MOTION)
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
                or self.static_lying_streak >= min(10, self.static_lying_frames)
            ):
                self._enter_fallen(frame_ts)

        elif self.state == STATE_FALLING:
            self.falling_frames += 1

            if is_settled_lying or (is_occluded_after_lying and pred_cls == 2 and p_lying >= 0.15):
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
                is_clear_seated_recover = is_upright_legs and (torso_deg < 55.0)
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