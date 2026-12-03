"""테이프 경계 검출·구역 생성·고정. 카메라와 MQTT 없이도 사용 가능."""
from dataclasses import dataclass
import json
from pathlib import Path
import time

import cv2
import numpy as np

MOTION_FILE = Path(__file__).resolve().parent / "camera_motion.json"
DETECT_FPS = 5
CONFIRM_COUNT = 5


@dataclass(frozen=True)
class Motion:
    state: str = "unavailable"
    position: tuple | None = None


def read_motion(path=MOTION_FILE, now=None, timeout=1.0):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        age = (time.time() if now is None else now) - float(data["timestamp"])
        position = tuple(float(data["angles"][axis]) for axis in ("pan", "tilt"))
        if (not 0 <= age <= timeout
                or data["state"] not in ("moving", "stationary")
                or not np.isfinite(position).all()):
            return Motion()
        return Motion(data["state"], position)
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return Motion()


def find_line(mask, width, height):
    lines = cv2.HoughLinesP(mask, 1, np.pi / 180, 35,
                            minLineLength=80, maxLineGap=20)
    best, longest = None, 0.0
    if lines is None:
        return None
    for values in lines[:, 0]:
        x1, y1, x2, y2 = map(float, values)
        if x1 > x2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        dx, dy = x2 - x1, y2 - y1
        length = np.hypot(dx, dy)
        if dx > 0 and abs(np.degrees(np.arctan2(dy, dx))) <= 60 and length > longest:
            best, longest = (x1, y1, x2, y2), length
    if best is None:
        return None
    return tuple(v * (width / mask.shape[1] if i % 2 == 0 else height / mask.shape[0])
                 for i, v in enumerate(best))


def detect_tapes(frame):
    height, width = frame.shape[:2]
    small = cv2.resize(frame, (320, max(1, round(height * 320 / width))))
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, (0, 100, 70), (10, 255, 255))
    red |= cv2.inRange(hsv, (170, 100, 70), (179, 255, 255))
    yellow = cv2.inRange(hsv, (18, 100, 80), (38, 255, 255))
    kernel = np.ones((3, 3), dtype=np.uint8)
    red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, kernel)
    yellow = cv2.morphologyEx(yellow, cv2.MORPH_CLOSE, kernel)
    return find_line(red, width, height), find_line(yellow, width, height)


def line_y_at(line, x):
    x1, y1, x2, y2 = line
    return y1 + (y2 - y1) * (x - x1) / (x2 - x1)


def valid_lines(lines, shape):
    red, yellow = lines
    if red is None or yellow is None:
        return False
    for line in lines:
        if len(line) != 4 or not np.isfinite(line).all() or line[2] <= line[0]:
            return False
    # 기존 시험과 동일하게 화면 양끝에서 빨강이 노랑 위인지 확인한다.
    return all(line_y_at(red, x) + 2 < line_y_at(yellow, x)
               for x in (0, shape[1] - 1))


def make_zone_masks(shape, lines):
    """롤러가 위쪽인 배치. 각 테이프 양끝의 폭 안쪽만 구역으로 사용."""
    if not valid_lines(lines, shape):
        return None, None
    red, yellow = lines
    yy, xx = np.ogrid[:shape[0], :shape[1]]
    danger = (xx >= red[0]) & (xx <= red[2]) & (yy <= line_y_at(red, xx))
    warning = ((xx >= yellow[0]) & (xx <= yellow[2])
               & (yy <= line_y_at(yellow, xx)) & ~danger)
    return danger, warning


class TapeZoneTracker:
    def __init__(self, detector=detect_tapes, detect_fps=DETECT_FPS):
        self.detector = detector
        self.interval = 1.0 / detect_fps
        self.previous_motion = None
        self.shape = None
        self.last_detect = float("-inf")
        self.last_frame = None
        self.lines = (None, None)
        self.reference_lines = (None, None)
        self.samples = []
        self.danger = self.warning = None
        self.locked = False
        self.mode = "BOUNDARIES UNAVAILABLE"

    @property
    def available(self):
        return self.danger is not None

    def reset(self, clear_reference=False):
        self.locked = False
        self.samples.clear()
        self.danger = self.warning = None
        self.lines = (None, None)
        # Boundary invalidation must not bypass the detection rate limit.
        if clear_reference:
            self.reference_lines = (None, None)

    def invalidate(self, mode="SOURCE STALE"):
        self.reset(clear_reference=True)
        self.mode = mode

    def update(self, frame, motion, now=None):
        now = time.monotonic() if now is None else now
        shape = frame.shape[:2]
        source_gap = self.last_frame is not None and now - self.last_frame > 2.0
        if shape != self.shape or source_gap or motion != self.previous_motion:
            self.reset(clear_reference=(shape != self.shape or source_gap))
        self.last_frame = now
        self.shape = shape
        self.previous_motion = motion

        if motion.state not in ("moving", "stationary") or motion.position is None:
            self.reset()
            self.mode = "MOTOR STATE UNAVAILABLE"
            return self
        if self.locked:
            self.mode = "LOCKED"
            return self
        if now - self.last_detect < self.interval - 1e-9:
            return self

        self.last_detect = now
        lines = self.detector(frame)
        self.danger = self.warning = None
        self.lines = lines
        if not valid_lines(lines, shape):
            self.samples.clear()
            self.mode = ("MOVING - BOUNDARIES UNAVAILABLE" if motion.state == "moving"
                         else "CALIBRATING 0/5 - CHECK TAPES")
            return self

        self.reference_lines = lines
        if motion.state == "moving":
            self.samples.clear()
            self.danger, self.warning = make_zone_masks(shape, lines)
            self.mode = "MOVING - UPDATING"
            return self

        values = np.array([*lines[0], *lines[1]], dtype=np.float64)
        self.samples.append(values)
        if np.max(np.ptp(np.stack(self.samples), axis=0)) > max(5.0, shape[1] * 0.02):
            self.samples = [values]
        self.mode = f"CALIBRATING {len(self.samples)}/{CONFIRM_COUNT}"
        if len(self.samples) >= CONFIRM_COUNT:
            median = np.median(np.stack(self.samples), axis=0)
            candidate = (tuple(median[:4]), tuple(median[4:]))
            if valid_lines(candidate, shape):
                self.lines = self.reference_lines = candidate
                self.danger, self.warning = make_zone_masks(shape, candidate)
                self.locked = True
                self.mode = "LOCKED"
            self.samples.clear()
        return self

    def classify(self, hand_mask):
        """확정 전/경계 실패는 None: 호출 측에서 SAFE 판정·전송을 막는다."""
        if not self.available:
            return None
        if hand_mask.shape != self.shape:
            raise ValueError("손 마스크와 구역의 영상 크기가 다릅니다")
        danger = int(np.count_nonzero(hand_mask & self.danger))
        warning = int(np.count_nonzero(hand_mask & self.warning))
        zone = ("inner" if danger else "middle" if warning
                else "visible" if hand_mask.any() else "none")
        return zone, danger, warning


def draw_zones(frame, tracker):
    vis = frame.copy()
    if tracker.available:
        for mask, color in ((tracker.danger, (0, 0, 255)),
                            (tracker.warning, (0, 255, 255))):
            vis[mask] = (vis[mask] * 0.8 + np.array(color) * 0.2).astype(np.uint8)
    # 고정 중에는 가려져도 같은 색 선을 유지. 미확정/실패 시 회색 참고선.
    lines = tracker.lines if tracker.available else tracker.reference_lines
    for line, color in zip(lines, ((0, 0, 255), (0, 255, 255))):
        if line is not None:
            p1 = tuple(int(round(v)) for v in line[:2])
            p2 = tuple(int(round(v)) for v in line[2:])
            cv2.line(vis, p1, p2, color if tracker.available else (160, 160, 160), 2)
    return vis
