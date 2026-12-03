"""
core/state_tracker.py
---------------------
[역할]
단일 작업자(PersonTrack 1명)의 프레임별 AI 예측(pred_cls, probs)과 기하 정보(geom)를 결합해
3단계 상태 머신 [NORMAL -> FALLING -> FALLEN]을 관리하고,
최종 바닥 방치 시간(lying_sec) 및 기립 복귀를 판정합니다.

[핵심 설계 원칙]
1. 단발성 AI 오탐(0.1~0.2초 튐)이나 쪼그려 작업하기를 기하 조건 + 연속 프레임으로 억제
2. MCFD + 경량 ST-GCN(stgcn_le) 업그레이드로 개선된 정면·대각선·웅크림 누움 예측을
   기하 각도 하드 게이트가 부당하게 기각하지 않도록 '고신뢰 AI 우회 경로' 허용
   (단, 명백한 기립 자세에는 안전장치 `not is_standing_pose` 적용)
3. 바닥에 엎드린 직후 YOLO가 일시적으로 관절/박스를 놓쳐도 1.0초(정확히 10프레임) 브리지 유지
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
OCCLUSION_BRIDGE_FRAMES = 10   # 누움 직후 관절 일시 유실(엎드림) 브리지 유지 길이 (정확히 10프레임 = 1.0초)

DEEP_LYING_TORSO_DEG = 68.0    # AI가 Normal이어도 완전 수평 누움으로 인정하는 최소 각도
DIAG_LYING_TORSO_DEG = 42.0    # 하체 검출 + AI Fallen/낮은 종횡비일 때 대각선 누움 최소 각도
UPRIGHT_RECOVER_DEG = 35.0     # 상체가 세워졌다고 보는 복귀 기준 각도

# [선택 이유] 정면 축 엎드림(torso_deg 0~25°)이나 하체 가림 웅크림(has_lower_body=False)에서
# stgcn_le가 Lying(2)을 매우 높은 확신도로 예측할 때 각도 조건을 우회할 수 있는 문턱값.
# 현장 Test(p4)에서 Normal의 일부가 Fallen으로 오분류될 수 있으므로 보수적으로 0.85를 두고,
# 반드시 `not is_standing_pose` 조건과 결합해 서 있는 작업자 오경보를 차단합니다.
AI_CONFIDENT_LYING_PROB = 0.85

# 작업 바닥 구도에서는 옆으로 웅크려 눕는 실제 낙상을 보존하기 위해 기본 False 권장.
# 의자에 앉아 깊게 숙이는 작업자가 ROI 안에 고정 배치된 환경에서만 True로 전환합니다.
ENABLE_SEATED_FILTER = False
SEATED_TORSO_MAX_DEG = 82.0
SEATED_ANKLE_DROP_MIN = 0.75
SEATED_SHIN_DROP_MIN = 0.50
SEATED_SHIN_MAX_DEG = 32.0


class FallStateTracker:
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
        직전 프레임 대비 유효 관절 이동량의 중앙값(median) 계산.
        [선택 이유]
        1) `motion_xy` 우선 사용: 원근 축소 시 torso_len 급감으로 인한 motion 폭주 방지
        2) 양 프레임 모두 검출된 관절(`both_valid`)만 비교: 특정 관절 1개의 conf 깜빡임 노이즈 차단
        3) 평균(mean) 대신 중앙값(median): 손끝/발끝 1개 관절이 순간 튈 때의 이상치 영향 제거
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
            # 관절이 유실된 프레임 뒤 재검출될 때 순간 이동량이 튀지 않도록 직전 좌표 초기화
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
        """
        매 프레임(10 FPS) 호출되어 내부 상태를 갱신하고 (is_lying, lying_sec, motion) 반환.
        - pred_cls : Stage 2 최종 클래스 (0: Normal, 1: Falling, 2: Fallen)
        - geom     : core/preprocess.py의 extract_person_step()이 반환한 기하 딕셔너리
        - frame_ts : 프레임 캡처 타임스탬프 (초)
        - probs    : Stage 2 Softmax 확률 벡터 [p_normal, p_falling, p_fallen] (선택)
        """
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
        # 1. 선택적 의자 착석 필터 (정강이가 수직으로 내려온 의자 자세 제외)
        # -------------------------------------------------------------------
        is_seated_vertical = (
            self.enable_seated_filter
            and valid
            and has_shin
            and (ankle_below_hip >= SEATED_ANKLE_DROP_MIN)
            and (shin_drop >= SEATED_SHIN_DROP_MIN)
            and (shin_deg <= SEATED_SHIN_MAX_DEG)
            and (torso_deg < SEATED_TORSO_MAX_DEG)
        )

        # -------------------------------------------------------------------
        # 2. 기립 / 누움 자세 판정 (기립 판정을 먼저 계산해 AI 우회 안전장치로 사용)
        # -------------------------------------------------------------------
        # 명백한 직립 자세: 상체가 곧게 서고(STAND_TORSO_DEG 미만) 세로로 긴 형태(STAND_ASPECT_RATIO 초과)
        is_standing_pose = valid and (
            (torso_deg < STAND_TORSO_DEG) and (aspect_ratio > STAND_ASPECT_RATIO)
        )

        # 완전 수평 누움: 몸통이 68° 이상 누우면 AI가 일시 Normal이어도 기하학적으로 누움 인정
        is_deep_lying = valid and (not is_seated_vertical) and (torso_deg >= DEEP_LYING_TORSO_DEG)

        # [핵심 개선] 고신뢰 AI(stgcn_le) 누움 우회 경로:
        # 정면 축 엎드림(torso_deg 작음)이나 다리 가림 웅크림(has_lower_body=False)은
        # 기존 각도 조건을 통과하지 못하므로, probs[2] >= 0.85이면서 명백한 직립/착석이 아닐 때
        # stgcn_le의 뼈대 그래프 판단을 신뢰하여 누움으로 인정합니다.
        p_lying = float(probs[2]) if (probs is not None and len(probs) >= 3) else 0.0
        is_ai_confident_lying = (
            valid
            and (not is_seated_vertical)
            and (not is_standing_pose)
            and (pred_cls == 2)
            and (p_lying >= AI_CONFIDENT_LYING_PROB)
        )

        is_lying_pose = valid and (not is_seated_vertical) and (
            is_deep_lying
            or is_ai_confident_lying
            or (has_lower_body and torso_deg >= LYING_TORSO_DEG and pred_cls != 0)
            or (has_lower_body and torso_deg >= DIAG_LYING_TORSO_DEG and aspect_ratio < LYING_ASPECT_RATIO)
            or (has_lower_body and pred_cls == 2 and torso_deg >= DIAG_LYING_TORSO_DEG)
        )
        # 바닥에 완전히 닿아 움직임이 가라앉은 상태 (낙하 중 흔들림과 바닥 방치 구분)
        is_settled_lying = is_lying_pose and (motion < LYING_SETTLE_MOTION)

        # 기립/상체 세움 복귀 판정: 누움 자세가 아니면서 직립·착석·상체 < 35° 중 하나 충족
        is_upright_pose = valid and (not is_lying_pose) and (
            is_standing_pose or is_seated_vertical or (torso_deg < UPRIGHT_RECOVER_DEG)
        )

        # -------------------------------------------------------------------
        # 3. 엎드림 직후 관절 일시 유실 브리지 갱신
        # [버그 수정] 기존에는 감소(-1) 후 `> 0`을 검사해 10번째 무효 프레임에서 False가 되어
        # 실제 유지 길이가 9프레임(0.9초)뿐이었습니다. 감소 전 값(`had_recent_lying`)을 먼저
        # 확인하도록 수정해 정확히 OCCLUSION_BRIDGE_FRAMES(10프레임 = 1.0초)를 보장합니다.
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
        # 4. 3-State 상태 머신 분기 (NORMAL / FALLING / FALLEN)
        # -------------------------------------------------------------------
        if self.state == STATE_NORMAL:
            # [안전 가드] multi_tracker가 관절 유실 시 직전 pred_cls를 유지해서 넘기므로,
            # `valid` 조건을 반드시 걸어야 Falling(1) 1프레임 오판 직후 화면 이탈로
            # 빈 프레임만으로 fall_streak가 폭주해 STATE_FALLING에 진입하는 버그를 막을 수 있습니다.
            self.fall_streak = (self.fall_streak + 1) if (valid and pred_cls == 1) else 0

            # 처음부터 바닥에 누워 있거나 천천히 눕는 경우 (0 -> 2 직행 경로)
            self.fallen_streak = (
                (self.fallen_streak + 1)
                if (pred_cls == 2 and (is_settled_lying or is_occluded_after_lying))
                else 0
            )

            # AI가 놓치더라도 완전 수평(>= 68°)으로 미동 없이 오래 방치되면 구제 진입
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

            # 낙하 후 바닥 정착(is_settled_lying) 또는 엎드림 직후 가림 브리지 유지 시 확정 카운트 누적
            if is_settled_lying or (is_occluded_after_lying and pred_cls == 2):
                self.lying_confirm_streak += 1
            elif not is_occluded_after_lying:
                self.lying_confirm_streak = 0

            if self.lying_confirm_streak >= LYING_CONFIRM_FRAMES:
                # 쓰러지기 시작한 시점(fall_start_ts)부터 바닥 방치 시간(lying_sec)을 연속 계산
                self._enter_fallen(self.fall_start_ts or frame_ts)
            elif is_standing_pose and pred_cls == 0:
                # 중심을 잡고 곧바로 일어선 경우 즉시 해제
                self._reset()
            elif valid and (not is_lying_pose) and pred_cls == 0:
                # 쪼그려 앉기·숙이기 등으로 FALLING에 오진입한 뒤 정상 자세 유지 시 0.5초 만에 자동 취소
                self.falling_cancel_streak += 1
                if self.falling_cancel_streak >= FALLING_CANCEL_FRAMES:
                    self._reset()
            else:
                self.falling_cancel_streak = 0

            # 3.0초 동안 누움 확정으로 이어지지 않으면 무한 FALLING 고착 방지를 위해 타임아웃 해제
            if (
                self.state == STATE_FALLING
                and self.lying_confirm_streak == 0
                and self.falling_frames >= FALLING_TIMEOUT_FRAMES
            ):
                self._reset()

        elif self.state == STATE_FALLEN:
            if not valid:
                # 쓰러진 사람이 다른 작업자·구조물에 잠시 가려져도 lost_grace_frames 동안 경보 유지
                self.lost_frames += 1
                if self.lost_frames > self.lost_grace_frames:
                    self._reset()
            else:
                self.lost_frames = 0
                is_clear_seated_recover = is_seated_vertical and (torso_deg < 45.0)
                if (is_upright_pose and pred_cls == 0) or is_clear_seated_recover:
                    # 스스로 일어나 정상 자세를 recover_frames(1.0초) 유지하면 경보 해제
                    self.recover_streak += 1
                    if self.recover_streak >= self.recover_frames:
                        self._reset()
                else:
                    self.recover_streak = 0

        is_lying = self.state == STATE_FALLEN
        lying_sec = round(frame_ts - self.fall_start_ts, 2) if (is_lying and self.fall_start_ts) else 0.0
        return is_lying, lying_sec, round(motion, 4)

    def _enter_fallen(self, start_ts: float):
        """STATE_FALLEN 진입 및 내부 카운터 정리"""
        self.state = STATE_FALLEN
        self.fall_start_ts = start_ts
        self.falling_frames = 0
        self.recover_streak = 0
        self.lost_frames = 0
        self.static_lying_streak = 0
        self.lying_confirm_streak = 0
        self.falling_cancel_streak = 0

    def _reset(self):
        """STATE_NORMAL 초기화 (상태 복귀 또는 장기 유실 만료 시 호출)"""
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