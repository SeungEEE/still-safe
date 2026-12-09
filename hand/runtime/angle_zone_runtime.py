"""각도 기반 구역 마스크, 손 교차 관측 및 운영·시험 판정을 처리한다.

Pi A는 현재 관측과 정지 신호를 송신한다. 재가동 승인과 잠금은 Pi C/MCU가 담당한다.
"""
import time

import cv2
import numpy as np

from hand.runtime.angle_zones import (
    FRAME_SIZE, AngleZones, ZoneResult, clip_polygon, corrected_zones,
    correction_settings,
)
# 기존 런타임 경로에서 read_motion을 가져오는 호출자를 지원한다.
from hand.runtime.camera_motion import read_motion as read_motion


class AngleZoneTracker:
    """지령각·프레임 크기·보정값별 구역 마스크와 현재 프레임의 교차 후보를 관리한다."""
    def __init__(self, interpolator=None):
        self.interpolator = interpolator if interpolator is not None else AngleZones()
        self.cache_hits = self.cache_misses = 0
        self.geometry_ms = self.mask_ms = None
        self.invalidate()

    def invalidate(self, mode="SOURCE STALE"):
        self._cache_key = None
        self._visuals = {}  # shared only by snapshots of this geometry generation
        self.mode = mode
        self.zones = ZoneResult(False, reason=mode)
        self.danger = self.warning = None
        self.angles = None
        self.candidate = None

    def update(self, frame, motion, now=None):
        # 재사용하는 것은 구역 마스크이며 교차 후보는 프레임마다 다시 계산한다.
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
        # Shared rasterized edge belongs to inner; middle is a separate strip.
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
        # Called by the preview snapshot, never by the decision path. Arrays are
        # replaced on update; shallow snapshots keep the matching old masks.
        if "overlay" not in self._visuals and self.danger is not None:
            self._visuals["overlay"] = cv2.merge((np.zeros(self.danger.shape, np.uint8),
                                                 cv2.multiply(self.warning.view(np.uint8), 255),
                                                 cv2.multiply(self.overlay_mask, 255)))
        return self._visuals.get("overlay")

    def classify(self, hand_mask):
        """불리언 픽셀 마스크를 받아 (zone, 위험 픽셀 수, 경고 픽셀 수)를 저장한다."""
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
    """판정에 쓰인 픽셀과 표시 영역을 일치시키기 위해 동일한 마스크를 사용한다."""
    vis = frame.copy()
    if tracker.danger is not None:
        blended = cv2.addWeighted(frame, .8, tracker.overlay, .2, 0)
        cv2.copyTo(blended, tracker.overlay_mask, vis)
    return vis


class AngleDecisionRuntime:
    """관측의 유효성을 판단하고 연속 추론에서 위험 교차를 확정한다."""
    SETTLE_SEC = 1.0
    STABLE_FRAMES = 5
    INNER_CONFIRM_FRAMES = 2  # archive/hand_video_mqtt.py contract
    SOURCE_TIMEOUT = 2.0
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
        """이동·정지 모두 교차를 평가하고 입력과 추론 유효성을 확인한다.

        운영 안정화 대기가 없는 경로로, 로컬 시험 또는 롤러 전원 차단
        확인을 거친 MQTT 시험에서 사용한다. 시각 인자는 단조 시계의 초다.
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
        return self._record_observation(tracker.candidate, "TRIAL / PHYSICAL ALIGNMENT UNVERIFIED")

    def evaluate(self, tracker, frame, motion, received_at, now):
        """같은 자세에서 1초와 새 추론 5프레임을 모두 충족한 뒤 교차를 평가한다."""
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
        # Reusing a captured frame must never advance confirmation.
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
        return self._record_observation(tracker.candidate, self.READY_REASON)

    def _record_observation(self, candidate, reason):
        """유효한 후보의 현재 관측과 연속 프레임 확정 신호를 함께 기록한다."""
        self.observation = candidate
        self.observation_valid = True
        _, danger_pixels, warning_pixels = self.observation
        self.inner_streak = self.inner_streak + 1 if danger_pixels else 0
        self.signal = {"inner": self.inner_streak >= self.INNER_CONFIRM_FRAMES,
                       "middle": warning_pixels > 0}
        self.reason = reason
        return self.observation
