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

AI_CONFIDENT_LYING_PROB = 0.85

# 의자 착석 필터: 정강이가 아래로 서 있으면서 동시에 상체가 60도 이상 접힌 경우만 차단
ENABLE_SEATED_FILTER = True
SEATED_TORSO_MIN_DEG = 60.0
SEATED_TORSO_MAX_DEG = 91.0
SEATED_ASPECT_MAX = 1.40
SEATED_ANKLE_DROP_MIN = 0.60
SEATED_SHIN_DROP_MIN = 0.45
SEATED_SHIN_MAX_DEG = 38.0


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
        """
        상태 머신 하이퍼파라미터를 설정하고 내부 상태·카운터를 NORMAL로 초기화합니다.

        - 입력 (Input):
          * trigger_streak       : int  — NORMAL -> FALLING 진입 최소 연속 프레임 (기본 2 = 0.2초)
          * static_lying_frames  : int  — 정적 바닥 방치 직접 FALLEN 진입 프레임 (기본 30 = 3.0초)
          * recover_frames       : int  — FALLEN -> NORMAL 기립 복귀 확정 프레임 (기본 10 = 1.0초)
          * lost_grace_frames    : int  — FALLEN 중 관절 유실 허용 유예 프레임 (기본 15 = 1.5초)
          * enable_seated_filter : bool — 의자 착석 오탐 차단 필터 활성화 여부 (기본 True)
        - 처리 역할: 파라미터 바인딩 후 `_reset()`으로 모든 카운터 및 직전 프레임 캐시 초기화
        - 출력 (Output): None
        """
        self.trigger_streak = trigger_streak
        self.static_lying_frames = static_lying_frames
        self.recover_frames = recover_frames
        self.lost_grace_frames = lost_grace_frames
        self.enable_seated_filter = enable_seated_filter
        self._reset()

    def _calc_motion(self, geom: dict) -> float:
        """
        직전 프레임과 현재 프레임 모두에서 유효하게 검출된 관절들의 이동량 중앙값(motion)을 계산합니다.

        - 입력 (Input):
          * geom : dict — `"valid"`(bool), `"motion_xy"` 또는 `"norm_xy"` (17, 2), `"valid_joints"` (17,) 포함
        - 처리 역할:
          공통 유효 관절 마스크(`both_valid`)에 대해 프레임 간 유클리드 거리(L2)의 중앙값(median)을 계산하고
          현재 좌표/마스크를 다음 프레임 비교용 캐시에 저장합니다.
        - 출력 (Output):
          * motion : float — 정규화 좌표계 기준 프레임 간 관절 이동량 (무효/초기 프레임은 0.0)

        [설계 의도 / 방어 버그]
        1) `motion_xy` 우선 사용: 정면 엎드림 원근 축소로 `torso_len`이 짧아져도 스케일 폭발을 방지합니다.
        2) 평균(mean) 대신 중앙값(median) 사용: 손목·발목 등 말단 관절 1~2개가 순간 튀는 아웃라이어에도
           바닥에 정지해 누운 사람의 `motion`이 튀어 `is_settled_lying`이 깨지는 버그를 방어합니다.
        3) 무효 프레임(`valid=False`)에서 캐시를 `None`으로 초기화해, 재검출 시 누적 변위 스파이크를 막습니다.
        """
        motion = 0.0
        cur_xy = geom.get("motion_xy")
        if cur_xy is None:
            cur_xy = geom.get("norm_xy")

        # [예외 방어] geom["valid"]가 True이고 좌표 배열이 존재할 때만 프레임 간 차분 수행
        if geom.get("valid", False) and cur_xy is not None:
            cur_mask = geom.get("valid_joints", np.any(cur_xy != 0, axis=1))
            if self.prev_motion_xy is not None and self.prev_mask is not None:
                # 이전 프레임과 현재 프레임 모두에서 신뢰도를 통과한 관절만 비교 (가림 점프 왜곡 차단)
                both_valid = cur_mask & self.prev_mask
                if np.any(both_valid):
                    dists = np.linalg.norm(
                        cur_xy[both_valid] - self.prev_motion_xy[both_valid], axis=1
                    )
                    motion = float(np.median(dists))
            self.prev_motion_xy = cur_xy.copy()
            self.prev_mask = cur_mask.copy()
        else:
            # 무효 프레임 발생 시 이전 기준 좌표를 비워 재검출 직후 거대 이동량 오산 방지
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
        현재 프레임의 AI 예측과 기하 정보를 반영해 3-State 상태 머신을 1스텝 갱신합니다.

        - 입력 (Input):
          * pred_cls : int — 임계값(`fall_prob_thresh=0.65`) 필터를 거친 AI 클래스 (0=Normal, 1=Falling, 2=Fallen)
          * geom     : dict — `extract_person_step()` 출력 기하 정보 (무효/미매칭 시 `valid=False`)
          * frame_ts : float — 현재 프레임 타임스탬프 (초)
          * probs    : np.ndarray | None, shape (3,) — 스무딩된 클래스 확률 [N, Fg, Fn]
        - 처리 역할:
          1) 의자 착석 필터(`is_seated_vertical`) 판별
          2) 기립/수평누움/AI고확신누움/대각선누움/안정누움 기하 플래그 산출
          3) 엎드림 직후 관절 일시 유실 브리지(`is_occluded_after_lying`) 갱신
          4) `NORMAL <-> FALLING <-> FALLEN` 상태 전이 및 누움 지속 시간(`lying_sec`) 계산
        - 출력 (Output):
          * (is_lying: bool, lying_sec: float, motion: float)
            - `is_lying`: 현재 상태가 `STATE_FALLEN`일 때만 True
            - `lying_sec`: `STATE_FALLEN` 상태에서 `frame_ts - fall_start_ts` (초, 소수점 2자리)
            - `motion`: 현재 프레임 관절 이동량 중앙값 (소수점 4자리)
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
        # 1. 의자 착석 필터
        # [설계 의도 / 방어 버그]
        # 의자에 앉아 상체를 앞으로 숙이는 동작(업무·휴식)은 torso_deg가 60~85도까지 커지고
        # 종횡비도 낮아져 누움과 유사해 보입니다. 그러나 의자 착석은 정강이(무릎->발목)가
        # 바닥을 향해 수직으로 서 있고(`shin_deg <= 38°`, `shin_drop >= 0.45`, `ankle_below_hip >= 0.60`)
        # 바닥 누움은 정강이가 수평으로 눕는 결정적 기하 차이가 있으므로, 이 조합만 착석으로 차단합니다.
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
        # 명백한 직립 자세 (몸통 < 45° AND 세로 종횡비 > 1.3)
        is_standing_pose = valid and (
            (torso_deg < STAND_TORSO_DEG) and (aspect_ratio > STAND_ASPECT_RATIO)
        )
        # 완전 수평 누움 (>= 68°): AI가 일시적으로 Normal로 오판해도 기하학적으로 바닥 누움 인정
        is_deep_lying = valid and (not is_seated_vertical) and (torso_deg >= DEEP_LYING_TORSO_DEG)

        # AI 고확신 누움 (p_fallen >= 0.85):
        # [설계 의도] 카메라를 향해 정면으로 엎어질 때는 원근 축소로 2D `torso_deg`가 작게 측정될 수 있어
        # 직립/착석이 아닌 상태에서 Stage 2(ST-GCN)가 85% 이상 확신하면 누움으로 인정해 정면 낙상 미탐을 방어합니다.
        p_lying = float(probs[2]) if (probs is not None and len(probs) >= 3) else 0.0
        is_ai_confident_lying = (
            valid
            and (not is_seated_vertical)
            and (not is_standing_pose)
            and (pred_cls == 2)
            and (p_lying >= AI_CONFIDENT_LYING_PROB)
        )

        # 종합 누움 판정 (5가지 경로 중 하나 충족 시 True, 단 의자 착석이면 전면 차단):
        #  (1) 완전 수평 누움 (torso >= 68°)
        #  (2) AI 고확신 누움 (p_fallen >= 0.85, 비직립)
        #  (3) 하체 검출 + 몸통 >= 50° + AI 비정상(Falling/Fallen)
        #  (4) 하체 검출 + 대각선 누움(>= 42°) + 가로형 종횡비(< 1.0)
        #  (5) 하체 검출 + AI Fallen(2) + 대각선 누움(>= 42°)
        is_lying_pose = valid and (not is_seated_vertical) and (
            is_deep_lying
            or is_ai_confident_lying
            or (has_lower_body and torso_deg >= LYING_TORSO_DEG and pred_cls != 0)
            or (has_lower_body and torso_deg >= DIAG_LYING_TORSO_DEG and aspect_ratio < LYING_ASPECT_RATIO)
            or (has_lower_body and pred_cls == 2 and torso_deg >= DIAG_LYING_TORSO_DEG)
        )
        # 바닥에 가라앉아 움직임이 진정된 안정 누움 상태 (낙하 도중 공중 자세와 구분)
        is_settled_lying = is_lying_pose and (motion < LYING_SETTLE_MOTION)

        # 복귀 가능한 직립/상체 세움 자세 (완전 기립 / 의자 착석 / 상체 35° 미만)
        is_upright_pose = valid and (not is_lying_pose) and (
            is_standing_pose or is_seated_vertical or (torso_deg < UPRIGHT_RECOVER_DEG)
        )

        # -------------------------------------------------------------------
        # 3. 엎드림 직후 관절 일시 유실 브리지
        # [설계 의도 / 방어 버그]
        # 사람이 바닥에 엎어지면 어깨·골반이 겹쳐 YOLO 관절이 0.2~1.0초간 무효(valid=False)가 됩니다.
        # 이때 `FALLING` 상태의 `lying_confirm_streak`가 즉시 0으로 리셋되는 버그를 막기 위해,
        # 최근 누움 자세가 감지된 직후 최대 10프레임(1.0초)의 무효 구간을 `is_occluded_after_lying=True`로 이어 줍니다.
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
            # [경로 A: 급격한 낙상] 유효 프레임 + 비착석 + AI Falling(1)이 연속 2프레임(0.2초) 유지 시 FALLING 진입
            # - `valid` 가드가 있어 미매칭/무효 프레임의 직전 pred_cls 잔상으로 NORMAL->FALLING 오진입하는 버그를 차단합니다.
            self.fall_streak = (
                (self.fall_streak + 1)
                if (valid and (not is_seated_vertical) and pred_cls == 1)
                else 0
            )

            # [경로 B: 느린 낙상 / 슬라이딩 눕기] AI Fallen(2) + 안정 누움 유지 카운터
            # - 1프레임 깜빡임에도 카운터가 0으로 초기화되지 않도록 유효 프레임 불일치 시 1씩만 완만 감쇠(leaky decay)
            if valid and pred_cls == 2 and is_settled_lying:
                self.fallen_streak += 1
            elif valid:
                self.fallen_streak = max(0, self.fallen_streak - 1)
            else:
                self.fallen_streak = 0

            # [경로 C: 초기 바닥 방치 구제] 카메라 가동 시점부터 이미 바닥에 정지해 누워 있거나
            # AI가 Normal로 오판해도 완전 수평(>=68°) + 정지(motion < 0.05)가 3.0초(30프레임) 지속되면 FALLEN 진입
            self.static_lying_streak = (
                (self.static_lying_streak + 1)
                if (is_deep_lying and motion < STATIC_MOTION_THRESH)
                else 0
            )

            if self.fall_streak >= self.trigger_streak:
                self.state = STATE_FALLING
                # 쓰러짐 시작 시각을 FALLING 진입 시점부터 기록해 최종 5초 카운트에 낙하 시간 포함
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

            # 안정 누움 또는 엎드림 가림 브리지 + AI Fallen(2) 시 누움 확정 카운트 누적
            # - 브리지 구간 중에는 카운터를 0으로 깨지 않고 보존하여 가림으로 인한 전이 실패 방지
            if is_settled_lying or (is_occluded_after_lying and pred_cls == 2):
                self.lying_confirm_streak += 1
            elif not is_occluded_after_lying:
                self.lying_confirm_streak = 0

            if self.lying_confirm_streak >= LYING_CONFIRM_FRAMES:
                # 0.5초(5프레임) 안정 누움 확정 -> FALLING 시작 시각을 계승해 FALLEN 진입
                self._enter_fallen(self.fall_start_ts or frame_ts)
            elif is_standing_pose and pred_cls == 0:
                # 명백히 직립 + Normal로 판명되면 즉시 오진입 취소
                self._reset()
            elif valid and (not is_lying_pose) and pred_cls == 0:
                # 쭈그렸다 일어남 등 비누움+Normal이 0.5초(5프레임) 지속되면 오진입 취소
                self.falling_cancel_streak += 1
                if self.falling_cancel_streak >= FALLING_CANCEL_FRAMES:
                    self._reset()
            else:
                self.falling_cancel_streak = 0

            # [타임아웃 가드] FALLING 진입 후 3.0초(30프레임)가 지나도 누움 확정 기미(streak==0)가 없으면 강제 해제
            if (
                self.state == STATE_FALLING
                and self.lying_confirm_streak == 0
                and self.falling_frames >= FALLING_TIMEOUT_FRAMES
            ):
                self._reset()

        elif self.state == STATE_FALLEN:
            if not valid:
                # [가림 유예 가드] 쓰러진 뒤 관절이 일시 유실되어도 1.5초(15프레임)까지는 FALLEN 경보 유지
                self.lost_frames += 1
                if self.lost_frames > self.lost_grace_frames:
                    self._reset()
            else:
                self.lost_frames = 0
                # 의자에 앉아 상체를 세운 경우(정강이 수직 + 상체 < 45°)도 정상 복귀로 인정
                is_clear_seated_recover = is_seated_legs and (torso_deg < 45.0)
                if (is_upright_pose and pred_cls == 0) or is_clear_seated_recover:
                    # 1.0초(10프레임) 연속 정상 기립/착석 복귀 시에만 FALLEN 해제 (일시적 뒤척임 오해제 방지)
                    self.recover_streak += 1
                    if self.recover_streak >= self.recover_frames:
                        self._reset()
                else:
                    self.recover_streak = 0

        # 최종 출력: STATE_FALLEN일 때만 lying=True 및 경과 시간(lying_sec) 보고
        is_lying = self.state == STATE_FALLEN
        lying_sec = round(frame_ts - self.fall_start_ts, 2) if (is_lying and self.fall_start_ts) else 0.0
        return is_lying, lying_sec, round(motion, 4)

    def _enter_fallen(self, start_ts: float):
        """
        상태를 `STATE_FALLEN`으로 전환하고 전이 관련 보조 카운터를 일괄 초기화합니다.

        - 입력 (Input): start_ts (float) — 쓰러짐 지속 시간(lying_sec) 산출 기준 시작 시각
        - 처리 역할: `STATE_FALLEN` 진입 및 잔여 진입/취소/복귀 카운터 0 리셋
        - 출력 (Output): None
        """
        self.state = STATE_FALLEN
        self.fall_start_ts = start_ts
        self.falling_frames = 0
        self.recover_streak = 0
        self.lost_frames = 0
        self.static_lying_streak = 0
        self.lying_confirm_streak = 0
        self.falling_cancel_streak = 0

    def _reset(self):
        """
        상태 머신을 초기 `STATE_NORMAL`로 완전 초기화합니다.

        - 입력 (Input): 없음
        - 처리 역할: 모든 연속 프레임 카운터·가림 브리지·시작 시각·직전 관절 캐시를 원자적으로 리셋
        - 출력 (Output): None
        - [설계 의도] 복귀나 취소 후 이전 이벤트의 잔여 카운터가 남아 다음 프레임에서
          즉시 재트리거되는 상태 오염 버그를 원천 차단합니다.
        """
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