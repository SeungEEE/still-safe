"""Angle geometry and gated decisions. Commands are never physical feedback.

Geometry remains available during movement. Decisions require fresh inference
and stationary settling. Safe clearance additionally requires physical evidence.
"""
import cv2
import numpy as np

import time
from hand.runtime.angle_zones import (AngleZones, ZoneResult, corrected_zones,
                              correction_settings)
from hand.tools.angle_zone_preview import FRAME_SIZE, clip_polygon, read_motion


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
        """Calculate a local candidate; MQTT decisions remain unavailable."""
        self.candidate = None
        if self.danger is None:
            return None
        if hand_mask.shape != self.danger.shape or hand_mask.dtype != np.bool_:
            self.invalidate("INVALID HAND MASK")
            return None
        danger = int(np.count_nonzero(hand_mask & self.danger))
        warning = int(np.count_nonzero(hand_mask & self.warning))
        zone = ("inner" if danger else "middle" if warning else
                "visible" if hand_mask.any() else "none")
        self.candidate = (zone, danger, warning)
        return None


def draw_zones(frame, tracker):
    """Use exactly the masks used for candidate overlap; no second transform."""
    vis = frame.copy()
    if tracker.danger is not None:
        blended = cv2.addWeighted(frame, .8, tracker.overlay, .2, 0)
        cv2.copyTo(blended, tracker.overlay_mask, vis)
    return vis


class AngleDecisionRuntime:
    """Decision gate independent of geometry caching and transport.

    alignment_check(frame, motion, zones) must provide current physical evidence;
    command-angle stability alone never authorizes safe clearance. Without physical
    evidence confirmed hazard signals remain held on fresh valid frames.
    clearance_check(frame, motion, zones) additionally requires installation-
    validated independent interlock/reset approval; alignment alone cannot clear.
    Neither callback has a permissive default. zone always describes this frame.
    """
    SETTLE_SEC = 1.0
    STABLE_FRAMES = 5
    INNER_CONFIRM_FRAMES = 2  # archive/hand_video_mqtt.py contract
    SOURCE_TIMEOUT = 2.0
    READY_REASON = "VALIDATED"

    def __init__(self, alignment_check=None, *, clearance_check=None):
        self.alignment_check = alignment_check
        self.clearance_check = clearance_check
        self.invalidate()

    def invalidate(self, reason="DECISION UNAVAILABLE"):
        self.reason = reason
        self.pose = None
        self.since = self.last_frame = None
        self.frames = self.inner_streak = 0
        self.signal = None
        self.held_signal = {"inner": False, "middle": False}

    def evaluate(self, tracker, frame, motion, received_at, now):
        self.signal = None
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
        aligned = self._pose_evidence(frame, motion, tracker.zones)
        clearance = aligned and self._clearance_evidence(frame, motion, tracker.zones)
        zone, danger, warning = tracker.candidate
        self.inner_streak = self.inner_streak + 1 if danger else 0
        signal = {"inner": self.inner_streak >= self.INNER_CONFIRM_FRAMES,
                  "middle": warning > 0}
        if not clearance:
            # Pi C uses signal, not zone, for restart permission. With no
            # physical clearance, retain confirmed hazards on fresh frames.
            # A first inner hit must not become a new warning-only decision.
            if not (danger and not signal["inner"]):
                self.held_signal = {key: self.held_signal[key] or signal[key]
                                    for key in signal}
            if not any(self.held_signal.values()):
                self.reason = ("PHYSICAL ALIGNMENT UNVERIFIED / CLEARANCE BLOCKED" if not aligned
                               else "INTERLOCK APPROVAL UNVERIFIED / CLEARANCE BLOCKED")
                return None
            signal = dict(self.held_signal)
            self.reason = ("PHYSICAL ALIGNMENT UNVERIFIED / HAZARD ONLY" if not aligned
                           else "INTERLOCK APPROVAL UNVERIFIED / HAZARD ONLY")
        else:
            # Confirmation gates new hazards, never removal of an existing one
            # while its overlap remains (including after a missed detection).
            signal["inner"] |= self.held_signal["inner"] and danger > 0
            self.held_signal = dict(signal)
            self.reason = self.READY_REASON
        self.signal = signal
        return zone, danger, warning

    def _pose_evidence(self, frame, motion, zones):
        try:
            return (self.alignment_check is not None
                    and self.alignment_check(frame, motion, zones) is True)
        except Exception:
            return False

    def _clearance_evidence(self, frame, motion, zones):
        try:
            return (self.clearance_check is not None
                    and self.clearance_check(frame, motion, zones) is True)
        except Exception:
            return False
