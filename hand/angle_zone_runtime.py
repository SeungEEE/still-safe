"""Angle-zone dry-run logic. Command positions are never physical feedback.

Only candidate decisions are available until physical alignment is validated on
the installed camera. There is deliberately no switch to publish SAFE.
"""
import cv2
import numpy as np

from hand.angle_zones import AngleZones, ZoneResult, zones_error
from hand.angle_zone_preview import (
    FRAME_SIZE, ZONE_Y_OFFSET, clip_polygon, read_motion,
)


class AngleZoneTracker:
    def __init__(self, interpolator=None):
        self.interpolator = interpolator if interpolator is not None else AngleZones()
        self.invalidate()

    def invalidate(self, mode="SOURCE STALE"):
        self.mode = mode
        self.zones = ZoneResult(False, reason=mode)
        self.danger = self.warning = None
        self.angles = None
        self.candidate = None

    def update(self, frame, motion, now=None):
        self.invalidate("ANGLE STATE UNAVAILABLE")
        if frame.shape != (480, 640, 3):
            self.mode = "EXPECTED ORIGINAL 640x480"
            return self
        if motion.angles is None or motion.reason:
            self.mode = motion.reason or self.mode
            return self
        self.angles = motion.angles
        if motion.state != "stationary":
            self.mode = "MOVING / POSITION UNAVAILABLE"
            return self
        result = self.interpolator.interpolate(*motion.angles)
        if not result.valid:
            self.mode = result.reason
            return self
        issue = zones_error(result.inner, result.middle)
        if issue:
            self.mode = issue
            return self
        # Translate BEFORE both rasterization and display. Out-of-frame vertices
        # are expected in calibration; clip polygon edges, never clamp vertices.
        inner, middle = (tuple((x, y + ZONE_Y_OFFSET) for x, y in quad)
                         for quad in (result.inner, result.middle))
        issue = zones_error(inner, middle)
        if issue:
            self.mode = issue
            return self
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
        self.mode = "TEST ONLY - PHYSICAL ALIGNMENT UNVERIFIED"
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
    for mask, color in ((tracker.danger, (0, 0, 255)),
                        (tracker.warning, (0, 255, 255))):
        if mask is not None:
            blended = cv2.addWeighted(vis, .8, np.full_like(vis, color), .2, 0)
            vis[mask] = blended[mask]
    text = f"TEST / MQTT OFFLINE | command={tracker.angles} | Y={ZONE_Y_OFFSET}"
    cv2.putText(vis, text, (8, 438), cv2.FONT_HERSHEY_SIMPLEX,
                .43, (255, 255, 255), 1, cv2.LINE_AA)
    candidate = tracker.candidate
    cv2.putText(vis, f"Candidate: {candidate} | {tracker.mode}"[:105],
                (8, 463), cv2.FONT_HERSHEY_SIMPLEX, .36,
                (255, 255, 255), 1, cv2.LINE_AA)
    return vis
