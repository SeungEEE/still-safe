"""Angle-zone dry-run logic. Command positions are never physical feedback.

Only candidate decisions are available until physical alignment is validated on
the installed camera. There is deliberately no switch to publish SAFE.
"""
import cv2
import numpy as np

import time
from hand.angle_zones import (AngleZones, ZoneResult, corrected_zones,
                              correction_settings)
from hand.angle_zone_preview import FRAME_SIZE, clip_polygon, read_motion


class AngleZoneTracker:
    def __init__(self, interpolator=None):
        self.interpolator = interpolator if interpolator is not None else AngleZones()
        self.cache_hits = self.cache_misses = 0
        self.geometry_ms = self.mask_ms = None
        self.invalidate()

    def invalidate(self, mode="SOURCE STALE"):
        self._cache_key = None
        self.overlay = self.overlay_mask = None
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
            if not mask.any():
                self.mode = "ZONE OUTSIDE IMAGE"
                return self
            masks.append(mask.astype(bool))
        self.zones = ZoneResult(True, inner, middle)
        self.danger = masks[0]
        # Shared rasterized edge belongs to inner; middle is a separate strip.
        self.warning = masks[1] & ~self.danger
        if not self.warning.any():
            self.invalidate("EMPTY WARNING STRIP")
            return self
        self.overlay = np.zeros_like(frame)
        self.overlay[self.danger] = (0, 0, 255)
        self.overlay[self.warning] = (0, 255, 255)
        self.overlay_mask = (self.danger | self.warning).astype(np.uint8)
        self._cache_key = key
        self.mask_ms = (time.perf_counter() - started) * 1000
        self.mode = mode
        return self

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
    text = f"TEST / MQTT OFFLINE | command={tracker.angles} | Y={correction_settings()[0]}"
    cv2.putText(vis, text, (8, 438), cv2.FONT_HERSHEY_SIMPLEX,
                .43, (255, 255, 255), 1, cv2.LINE_AA)
    candidate = tracker.candidate
    cv2.putText(vis, f"Candidate: {candidate} | {tracker.mode}"[:105],
                (8, 463), cv2.FONT_HERSHEY_SIMPLEX, .36,
                (255, 255, 255), 1, cv2.LINE_AA)
    return vis
