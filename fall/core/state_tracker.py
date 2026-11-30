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

LYING_CONFIRM_FRAMES = 5    # 누운 자세 확정 최소 유지 프레임 (0.5초)
LYING_SETTLE_MOTION = 0.15  # 바닥에 닿아 움직임이 가라앉았다고 보는 상한


class FallStateTracker:
    def __init__(
        self,
        trigger_streak: int = TRIGGER_STREAK,
        static_lying_frames: int = STATIC_LYING_FRAMES,
        recover_frames: int = RECOVER_FRAMES,
        lost_grace_frames: int = LOST_GRACE_FRAMES,
    ):
        self.state = STATE_NORMAL
        self.fall_streak = 0
        self.fallen_streak = 0
        self.static_lying_streak = 0
        self.lying_confirm_streak = 0
        self.falling_cancel_streak = 0
        self.recover_streak = 0
        self.lost_frames = 0
        self.fall_start_ts = None
        self.prev_norm_xy = None
        self.prev_mask = None

        self.trigger_streak = trigger_streak
        self.static_lying_frames = static_lying_frames
        self.recover_frames = recover_frames
        self.lost_grace_frames = lost_grace_frames

    def update(self, pred_cls: int, geom: dict, frame_ts: float):
        # 1. 양 프레임 모두 유효한 관절만 골라 중앙값 이동량(motion) 계산
        motion = 0.0
        cur_xy = geom["norm_xy"]
        cur_mask = geom.get("valid_joints", np.any(cur_xy != 0, axis=1))
        if geom["valid"] and self.prev_norm_xy is not None and self.prev_mask is not None:
            both_valid = cur_mask & self.prev_mask
            if np.any(both_valid):
                dists = np.linalg.norm(cur_xy[both_valid] - self.prev_norm_xy[both_valid], axis=1)
                motion = float(np.median(dists))

        if geom["valid"]:
            self.prev_norm_xy = cur_xy.copy()
            self.prev_mask = cur_mask.copy()
        else:
            self.prev_norm_xy = None
            self.prev_mask = None

        # 2. 기하학적 누움/기립 판정
        is_lying_pose = geom["valid"] and (
            (geom["torso_deg"] >= LYING_TORSO_DEG)
            or (geom["torso_deg"] >= 38.0 and geom["aspect_ratio"] < LYING_ASPECT_RATIO)
            or (pred_cls == 2 and geom["torso_deg"] >= 35.0)
        )
        is_settled_lying = is_lying_pose and (motion < LYING_SETTLE_MOTION)
        is_standing_pose = geom["valid"] and (
            (geom["torso_deg"] < STAND_TORSO_DEG) and (geom["aspect_ratio"] > STAND_ASPECT_RATIO)
        )

        # 3. 3-State 상태 머신 분기
        if self.state == STATE_NORMAL:
            self.fall_streak = (self.fall_streak + 1) if pred_cls == 1 else 0
            self.fallen_streak = (self.fallen_streak + 1) if (pred_cls == 2 and is_settled_lying) else 0

            # 정적 바닥 방치: (AI가 정상이 아니라고 보며 누운 자세) OR (몸통이 65도 이상 완전히 수평)
            is_deep_lying = geom["valid"] and (geom["torso_deg"] >= 65.0)
            if ((pred_cls != 0 and is_lying_pose) or is_deep_lying) and motion < STATIC_MOTION_THRESH:
                self.static_lying_streak += 1
            else:
                self.static_lying_streak = 0

            if self.fall_streak >= self.trigger_streak:
                self.state = STATE_FALLING
                self.fall_start_ts = frame_ts
                self.lying_confirm_streak = 0
                self.falling_cancel_streak = 0

            elif (
                self.fallen_streak >= LYING_CONFIRM_FRAMES
                or self.static_lying_streak >= self.static_lying_frames
            ):
                self._enter_fallen(frame_ts)

        elif self.state == STATE_FALLING:
            # 바닥에 누워 움직임이 가라앉은 상태가 0.5초(5프레임) 연속 유지될 때만 FALLEN 확정
            if is_settled_lying:
                self.lying_confirm_streak += 1
            else:
                self.lying_confirm_streak = 0

            if self.lying_confirm_streak >= LYING_CONFIRM_FRAMES:
                self._enter_fallen(self.fall_start_ts or frame_ts)
            elif is_standing_pose and pred_cls == 0:
                self._reset()
            elif geom["valid"] and geom["torso_deg"] < 35.0 and pred_cls != 1:
                # 쪼그려 앉기·바닥 앉기처럼 상체가 세워진 상태가 0.5초 유지되면 FALLING 취소
                self.falling_cancel_streak += 1
                if self.falling_cancel_streak >= 5:
                    self._reset()
            else:
                self.falling_cancel_streak = 0

        elif self.state == STATE_FALLEN:
            if not geom["valid"]:
                self.lost_frames += 1
                if self.lost_frames > self.lost_grace_frames:
                    self._reset()
            else:
                self.lost_frames = 0
                if is_standing_pose and not is_lying_pose and pred_cls == 0:
                    self.recover_streak += 1
                    if self.recover_streak >= self.recover_frames:
                        self._reset()
                else:
                    self.recover_streak = 0

        is_lying = (self.state == STATE_FALLEN)
        lying_sec = round(frame_ts - self.fall_start_ts, 2) if (is_lying and self.fall_start_ts) else 0.0
        return is_lying, lying_sec, round(motion, 4)

    def _enter_fallen(self, start_ts: float):
        self.state = STATE_FALLEN
        self.fall_start_ts = start_ts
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
        self.lying_confirm_streak = 0
        self.falling_cancel_streak = 0
        self.recover_streak = 0
        self.lost_frames = 0
        self.fall_start_ts = None
        self.prev_norm_xy = None
        self.prev_mask = None