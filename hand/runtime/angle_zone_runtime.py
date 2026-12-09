"""구역 마스크와 손 마스크의 교차를 계산하고 관측·확정 신호를 관리한다.

운영은 정지 자세의 새 프레임을 확인하고, 시험은 이동 중 교차도 평가한다.
롤러 정지 잠금과 재가동 승인은 Pi C/MCU가 담당한다.
"""
import time

import cv2
import numpy as np

from hand.runtime.angle_zones import (
    AngleZones, ZoneResult, corrected_zones, correction_settings,
)
from hand.tools.angle_zone_preview import FRAME_SIZE, clip_polygon
# 기존 호출부와 회귀 테스트가 사용하던 읽기 함수 경로를 유지한다.
from hand.tools.angle_zone_preview import read_motion as read_motion


class AngleZoneTracker:
    """지령각의 구역을 원본 좌표계 bool 마스크로 만들고 프레임별 후보를 기록한다."""

    def __init__(self, interpolator=None):
        self.interpolator = interpolator if interpolator is not None else AngleZones()
        self.cache_hits = self.cache_misses = 0
        self.geometry_ms = self.mask_ms = None
        self.invalidate()

    def invalidate(self, mode="SOURCE STALE"):
        self._cache_key = None
        self._visuals = {}  # 같은 구역의 관제 스냅샷끼리만 공유한다.
        self.mode = mode
        self.zones = ZoneResult(False, reason=mode)
        self.danger = self.warning = None
        self.angles = None
        self.candidate = None

    def update(self, frame, motion, now=None):
        """640×480 프레임과 Motion의 지령각으로 마스크를 갱신하고 self를 반환한다."""
        # 구역 캐시는 재사용해도 교차 후보는 프레임마다 새로 계산한다.
        self.candidate = None
        self.geometry_ms = self.mask_ms = None
        if frame.shape != (480, 640, 3):
            self.invalidate("EXPECTED ORIGINAL 640x480")
            return self
        if motion.angles is None or motion.reason:
            self.invalidate(motion.reason or "ANGLE STATE UNAVAILABLE")
            return self
        self.angles = motion.angles
        if motion.state not in ("stationary", "moving"):
            self.invalidate("POSITION UNAVAILABLE")
            return self
        key = (motion.angles, frame.shape, correction_settings())
        mode = ("MOVING / EXPECTED ONLY - COMMAND ANGLES" if motion.state == "moving"
                else "STATIONARY / COMMAND ANGLES" if getattr(self, "operational", False)
                else "TEST ONLY - PHYSICAL ALIGNMENT UNVERIFIED")
        if self._cache_key == key:
            self.cache_hits += 1
            self.mode = mode
            return self
        self.cache_misses += 1
        self.invalidate("ANGLE STATE UNAVAILABLE")
        self.angles = motion.angles
        started = time.perf_counter()
        result = corrected_zones(self.interpolator.interpolate(*motion.angles), key[2])
        self.geometry_ms = (time.perf_counter() - started) * 1000
        if not result.valid:
            self.mode = result.reason
            return self
        inner, middle = result.inner, result.middle
        started = time.perf_counter()
        masks = []
        for quad in (inner, middle):
            clipped = clip_polygon(quad, *FRAME_SIZE)
            mask = np.zeros((480, 640), np.uint8)
            if len(clipped) >= 3:
                cv2.fillPoly(mask, [np.rint(clipped).astype(np.int32)], 1)
            if not cv2.countNonZero(mask):
                self.mode = "ZONE OUTSIDE IMAGE"
                return self
            masks.append(mask)
        self.zones = ZoneResult(True, inner, middle)
        self.danger = masks[0].view(np.bool_)
        # 픽셀화한 공유 변은 inner에 귀속시키고 경고 마스크에서는 뺀다.
        warning = cv2.subtract(masks[1], masks[0])
        self.warning = warning.view(np.bool_)
        if not cv2.countNonZero(warning):
            self.invalidate("EMPTY WARNING STRIP")
            return self
        self._cache_key = key
        self.mask_ms = (time.perf_counter() - started) * 1000
        self.mode = mode
        return self

    @property
    def applied_corrections(self):
        return self._cache_key[2] if self._cache_key is not None else None

    @property
    def overlay_mask(self):
        if "mask" not in self._visuals and self.danger is not None:
            self._visuals["mask"] = cv2.bitwise_or(self.danger.view(np.uint8),
                                                  self.warning.view(np.uint8))
        return self._visuals.get("mask")

    @property
    def overlay(self):
        # 관제에서 처음 요청할 때만 만든다. 갱신 시 배열을 교체하므로
        # 얕은 스냅샷에도 생성 당시의 구역 마스크가 그대로 남는다.
        if "overlay" not in self._visuals and self.danger is not None:
            self._visuals["overlay"] = cv2.merge((np.zeros(self.danger.shape, np.uint8),
                                                 cv2.multiply(self.warning.view(np.uint8), 255),
                                                 cv2.multiply(self.overlay_mask, 255)))
        return self._visuals.get("overlay")

    def classify(self, hand_mask):
        """원본 크기 bool 손 합집합과 구역의 교차 픽셀을 세어 candidate에 기록한다.

        한 픽셀부터 교차로 보고 손 전체에서 inner, middle, visible, none 순으로
        대표 구역을 고른다. 두 구역의 픽셀 수는 각각 보관한다. 반환값은 None이다.
        """
        self.candidate = None
        if self.danger is None:
            return None
        if hand_mask.shape != self.danger.shape or hand_mask.dtype != np.bool_:
            self.invalidate("INVALID HAND MASK")
            return None
        danger_pixels = int(np.count_nonzero(hand_mask & self.danger))
        warning_pixels = int(np.count_nonzero(hand_mask & self.warning))
        zone = ("inner" if danger_pixels else "middle" if warning_pixels else
                "visible" if hand_mask.any() else "none")
        self.candidate = (zone, danger_pixels, warning_pixels)
        return None


def draw_zones(frame, tracker):
    """교차 판정에 사용한 마스크로 원본의 구역을 칠한 복사본을 반환한다."""
    vis = frame.copy()
    if tracker.danger is not None:
        blended = cv2.addWeighted(frame, .8, tracker.overlay, .2, 0)
        cv2.copyTo(blended, tracker.overlay_mask, vis)
    return vis


class AngleDecisionRuntime:
    """관측 유효성과 연속 inner 검출을 관리하고 Pi C에 보낼 신호를 만든다."""
    SETTLE_SEC = 1.0  # 같은 정지 자세에서 필요한 시간(초)
    STABLE_FRAMES = 5  # 같은 자세에서 필요한 새 추론 프레임 수
    INNER_CONFIRM_FRAMES = 2  # inner 확정에 필요한 연속 교차 프레임 수
    SOURCE_TIMEOUT = 2.0  # 추론 수신 시각의 만료 기준(초)
    READY_REASON = "OBSERVATION VALID"

    def __init__(self):
        self.invalidate()

    def invalidate(self, reason="DECISION UNAVAILABLE"):
        self.reason = reason
        self.pose = None
        self.since = self.last_frame = None
        self.frames = self.inner_streak = 0
        self.signal = None
        self.observation = None
        self.observation_valid = False

    def evaluate_trial(self, tracker, motion, received_at, now):
        """시험에서 이동·정지의 유효 후보를 반환하고 연속 교차 신호를 갱신한다.

        지령각과 구역의 유효성, 추론 나이와 순번을 확인한다. 로컬 시험 또는
        롤러 구동 전원을 물리적으로 차단한 MQTT 시험에서 호출한다.
        """
        if (motion.state not in ("stationary", "moving") or motion.reason
                or motion.angles is None or not tracker.zones.valid
                or tracker.angles != motion.angles or tracker.candidate is None
                or not 0 <= now - received_at < self.SOURCE_TIMEOUT):
            self.invalidate("TRIAL / INVALID ZONES, ANGLES OR INFERENCE")
            return None
        if self.last_frame is not None:
            if received_at <= self.last_frame:
                self.invalidate("DUPLICATE / OUT OF ORDER INFERENCE")
                return None
            if received_at - self.last_frame >= self.SOURCE_TIMEOUT:
                self.invalidate("TRIAL / INFERENCE GAP")
        self.last_frame = received_at
        self.observation = tracker.candidate
        self.observation_valid = True
        _, danger_pixels, warning_pixels = self.observation
        self.inner_streak = self.inner_streak + 1 if danger_pixels else 0
        self.signal = {"inner": self.inner_streak >= self.INNER_CONFIRM_FRAMES,
                       "middle": warning_pixels > 0}
        self.reason = "TRIAL / PHYSICAL ALIGNMENT UNVERIFIED"
        return self.observation

    def evaluate(self, tracker, frame, motion, received_at, now):
        """유효한 정지 관측 후보를 반환한다. 대기 또는 무효 상태는 None이다.

        두 시각은 단조 시계의 초 단위다. 정지 자세와 설치 보정이 같은 상태로
        1초와 새 추론 5개를 모두 충족해야 확정을 시작한다. inner는 2프레임
        연속 교차를 요구하고 middle은 현재 프레임의 교차를 즉시 반영한다.
        """
        self.signal = None
        self.observation = None
        self.observation_valid = False
        if (motion.state != "stationary" or motion.reason
                or not tracker.zones.valid or tracker.candidate is None
                or not 0 <= now - received_at < self.SOURCE_TIMEOUT):
            self.invalidate("MOVING / INVALID ZONES, ANGLES OR INFERENCE")
            return None
        pose = (motion.angles, correction_settings())
        if (pose != self.pose or self.last_frame is None
                or now - self.last_frame >= self.SOURCE_TIMEOUT):
            self.invalidate("SETTLING")
            self.pose, self.since = pose, now
        # 중복·역순 프레임이 안정화나 연속 교차 횟수를 올리지 않게 한다.
        if self.last_frame is not None and received_at <= self.last_frame:
            self.invalidate("DUPLICATE / OUT OF ORDER INFERENCE")
            return None
        self.last_frame = received_at
        self.frames += 1
        if (self.frames < self.STABLE_FRAMES
                or received_at < self.since + self.SETTLE_SEC):
            self.reason = "SETTLING"
            self.inner_streak = 0
            return None
        self.observation = tracker.candidate
        self.observation_valid = True
        _, danger_pixels, warning_pixels = self.observation
        self.inner_streak = self.inner_streak + 1 if danger_pixels else 0
        self.signal = {"inner": self.inner_streak >= self.INNER_CONFIRM_FRAMES,
                       "middle": warning_pixels > 0}
        self.reason = self.READY_REASON
        return self.observation
