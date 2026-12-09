"""Angle observations: stationary operational gate and a separate local motion trial.

Pi A reports observations. Motor latching and restart authorization belong to Pi C/MCU.
"""
import time

import cv2
import numpy as np

from hand.runtime.angle_zones import (
    AngleZones, ZoneResult, corrected_zones, correction_settings,
)
from hand.tools.angle_zone_preview import FRAME_SIZE, clip_polygon
# Preserve the existing import path used by callers and regression tests.
from hand.tools.angle_zone_preview import read_motion as read_motion


class AngleZoneTracker:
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
        # Only geometry is reusable; each frame must produce its own candidate.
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
        """Calculate a local candidate; confirmation is handled separately."""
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
    """Use exactly the masks used for candidate overlap; no second transform."""
    vis = frame.copy()
    if tracker.danger is not None:
        blended = cv2.addWeighted(frame, .8, tracker.overlay, .2, 0)
        cv2.copyTo(blended, tracker.overlay_mask, vis)
    return vis


class AngleDecisionRuntime:
    """Observation validity and consecutive detection confirmation, never restart approval."""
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
        """Trial overlap across moving/changing command poses.

        This bypasses operational settling, never the source/geometry checks.
        The caller must use local transport or an explicitly power-isolated MQTT trial.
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
        self.observation = tracker.candidate
        self.observation_valid = True
        _, danger_pixels, warning_pixels = self.observation
        self.inner_streak = self.inner_streak + 1 if danger_pixels else 0
        self.signal = {"inner": self.inner_streak >= self.INNER_CONFIRM_FRAMES,
                       "middle": warning_pixels > 0}
        self.reason = self.READY_REASON
        return self.observation
