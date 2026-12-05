"""Time alignment and bounded pose corrections for the read-only preview."""
from collections import deque
from dataclasses import dataclass
import json

import numpy as np

from .geometry import inverse


@dataclass(frozen=True)
class Motion:
    at: float
    angles: tuple[float, float]
    stationary: bool


class MotionHistory:
    def __init__(self, max_age=0.35):
        self.records = deque(maxlen=1024)
        self.max_age = max_age
        self.last_offset = None

    def poll(self, path, wall, monotonic):
        offset = wall - monotonic
        clock_stepped = self.last_offset is not None and abs(offset - self.last_offset) > 0.05
        if clock_stepped:
            self.records.clear()
        self.last_offset = offset
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            stamp = float(data["timestamp"])
            angles = tuple(float(data["angles"][key]) for key in ("pan", "tilt"))
            if (not np.isfinite(angles).all() or not 0 <= wall - stamp <= self.max_age
                    or data["state"] not in ("moving", "stationary")):
                raise ValueError("invalid motion")
            sample = Motion(stamp - offset, angles, data["state"] == "stationary")
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            self.records.clear()
            return False
        if not self.records or sample.at - self.records[-1].at > 0.001:
            self.records.append(sample)
        return not clock_stepped

    def at(self, frame_at):
        sample = next((record for record in reversed(self.records)
                       if record.at <= frame_at), None)
        if sample is None or frame_at - sample.at > self.max_age:
            return None
        return sample

    def stable(self, frame_at, received_at):
        """Require stationary commands throughout the assumed stream delay."""
        start = self.at(frame_at)
        end = self.at(received_at)
        if start is None or end is None:
            return False
        window = [start, *(item for item in self.records
                           if frame_at < item.at <= received_at)]
        return (all(item.stationary and item.angles == start.angles for item in window)
                and all(b.at - a.at <= self.max_age for a, b in zip(window, window[1:])))


@dataclass(frozen=True)
class Observation:
    frame_at: float
    angles: tuple[float, float]
    predicted: np.ndarray
    observed: np.ndarray
    rms_px: float


class Corrections:
    def __init__(self, max_age=3.0, max_travel_deg=8.0, max_shift_mm=80.0,
                 max_turn_deg=10.0):
        self.latest = None
        self.delta = None
        self.max_age = max_age
        self.max_travel_deg = max_travel_deg
        self.max_shift_mm = max_shift_mm
        self.max_turn_deg = max_turn_deg

    def accept(self, result, frame_at, angles):
        if (not 0 <= frame_at - result.frame_at <= self.max_age
                or self.travel(result, angles) > self.max_travel_deg
                or (self.latest is not None and result.frame_at <= self.latest.frame_at)):
            return False
        turn = result.observed[:3, :3] @ result.predicted[:3, :3].T
        degrees = np.rad2deg(np.arccos(np.clip((np.trace(turn) - 1) / 2, -1, 1)))
        shift = np.linalg.norm(result.observed[:3, 3] - result.predicted[:3, 3])
        if degrees > self.max_turn_deg or shift > self.max_shift_mm:
            return False
        self.latest = result
        self.delta = result.observed @ inverse(result.predicted)
        return True

    @staticmethod
    def travel(result, angles):
        return np.max(np.abs(np.asarray(angles) - result.angles))

    def apply(self, pose, frame_at, angles):
        if (self.latest is None or not 0 <= frame_at - self.latest.frame_at <= self.max_age
                or self.travel(self.latest, angles) > self.max_travel_deg):
            return None
        return self.delta @ pose
