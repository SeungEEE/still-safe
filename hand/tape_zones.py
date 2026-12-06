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
    """각도는 실측값이 아닌 제어 측 지령값이며, 무효·만료는 기본값으로 나타낸다."""
    state: str = "unavailable"
    position: tuple | None = None


def read_motion(path=MOTION_FILE, now=None, timeout=1.0):
    """벽시계 기준 기록 시각을 검사해 오래된 각도로 구역을 고정하지 않는다."""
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
    """주축별 중심점을 직교 회귀해 수직 테이프도 같은 기준으로 추정한다."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        mask, connectivity=8,
    )

    candidates = []

    for label in range(1, count):
        x, y, box_width, box_height, area = stats[label]

        if max(box_width, box_height) < 30 or area < 80:
            continue

        ys, xs = np.where(labels == label)
        points = np.column_stack((xs, ys)).astype(np.float64)
        # PCA는 후보의 실제 길이/두께와 주축만 추정한다.
        _, vectors = np.linalg.eigh(np.cov(points, rowvar=False))
        direction = vectors[:, -1]
        normal = np.array([-direction[1], direction[0]])
        length = float(np.ptp(points @ direction))
        thickness = float(np.ptp(points @ normal))
        if length < 30 or length < 2 * thickness:
            continue
        candidates.append((length, area, points, direction))

    if not candidates:
        return None

    _, _, points, direction = max(candidates, key=lambda item: item[:2])
    # 수평에 가까우면 열별, 수직에 가까우면 행별 중앙값을 사용한다.
    axis = int(abs(direction[1]) > abs(direction[0]))
    positions = np.unique(points[:, axis])
    centers = np.empty((len(positions), 2), dtype=np.float64)
    centers[:, axis] = positions
    centers[:, 1 - axis] = [
        np.median(points[points[:, axis] == value, 1 - axis])
        for value in positions
    ]
    if len(centers) < 20:
        return None

    keep = np.ones(len(centers), dtype=bool)

    def fit():
        vx, vy, x, y = cv2.fitLine(
            centers[keep].astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01,
        ).ravel()
        return np.array([vx, vy], dtype=np.float64), np.array([x, y])

    # 중심점에서 벗어난 돌출 부분의 영향을 줄인다.
    for _ in range(3):
        if np.count_nonzero(keep) < 20:
            return None

        direction, origin = fit()
        residual = (centers - origin) @ [-direction[1], direction[0]]
        offset = np.median(residual[keep])
        mad = np.median(np.abs(residual[keep] - offset))

        keep = np.abs(residual - offset) <= max(
            2.0, 3.0 * 1.4826 * mad,
        )

    if np.count_nonzero(keep) < 20:
        return None

    direction, origin = fit()
    # 기존 왼쪽→오른쪽/아래쪽 법선 정의 유지. 정확한 수직은 위→아래.
    if abs(direction[0]) < 1e-6:
        direction = np.array([0., 1.])
    elif direction[0] < 0:
        direction = -direction
    along = (centers[keep] - origin) @ direction
    if np.ptp(along) < 30:
        return None

    endpoints = origin + np.array([along.min(), along.max()])[:, None] * direction
    endpoints *= [width / mask.shape[1], height / mask.shape[0]]
    return tuple(endpoints.ravel())


def detect_tapes(frame):
    """BGR 영상에서 빨간선을 찾고 작업자 쪽으로 평행한 경고선을 만든다."""
    height, width = frame.shape[:2]
    warning_gap = 25 * width / 320
    small = cv2.resize(frame, (320, max(1, round(height * 320 / width))))
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, (0, 100, 70), (10, 255, 255))
    red |= cv2.inRange(hsv, (170, 100, 70), (179, 255, 255))
    kernel = np.ones((3, 3), dtype=np.uint8)
    red = cv2.morphologyEx(
        red, cv2.MORPH_CLOSE, kernel,
    )

    red_line = find_line(red, width, height)

    if red_line is None:
        return None, None

    # 빨간선에 직각인 방향으로 경고선을 이동한다.
    x1, y1, x2, y2 = red_line
    dx = x2 - x1
    dy = y2 - y1
    length = float(np.hypot(dx, dy))

    if length < 1.0:
        return None, None

    # 왼쪽→오른쪽으로 정렬된 빨간선 기준 작업자 쪽 방향.
    # 빨간선이 수평이면 화면 아래쪽을 향한다.
    nx = -dy / length
    ny = dx / length

    warning_line = (
        x1 + nx * warning_gap,
        y1 + ny * warning_gap,
        x2 + nx * warning_gap,
        y2 + ny * warning_gap,
    )

    return red_line, warning_line


def line_y_at(line, x):
    x1, y1, x2, y2 = line
    return y1 + (y2 - y1) * (x - x1) / (x2 - x1)


def valid_lines(lines, shape):
    red, yellow = lines
    if red is None or yellow is None:
        return False
    for line in lines:
        if len(line) != 4 or not np.isfinite(line).all():
            return False
    direction = np.array(red[2:], dtype=np.float64) - red[:2]
    other = np.array(yellow[2:], dtype=np.float64) - yellow[:2]
    length, other_length = np.linalg.norm(direction), np.linalg.norm(other)
    if length < 1 or other_length < 1:
        return False
    if direction[0] < 0 or (direction[0] == 0 and direction[1] <= 0):
        return False
    direction /= length
    other /= other_length
    # 경고선은 같은 방향의 평행선이어야 한다. 수직선도 나눗셈 없이 검증한다.
    if np.linalg.norm(direction - other) > 1e-3:
        return False
    normal = np.array([-direction[1], direction[0]])
    gaps = (np.array(yellow).reshape(2, 2) - red[:2]) @ normal
    return bool(np.all(gaps > 2.0))


def make_zone_masks(shape, lines):
    """빨간선 양 끝의 직각 경계 안에 위험·경고구역을 만든다."""
    if not valid_lines(lines, shape):
        return None, None
    red, yellow = lines
    x1, y1, x2, y2 = red

    dx = x2 - x1
    dy = y2 - y1
    length = float(np.hypot(dx, dy))

    if length < 1.0:
        return None, None

    # 빨간선을 따라가는 단위 방향.
    tx = dx / length
    ty = dy / length

    # 빨간선에서 작업자 쪽으로 향하는 직각 방향.
    nx = -ty
    ny = tx

    yy, xx = np.ogrid[:shape[0], :shape[1]]
    px = xx - x1
    py = yy - y1

    # 각 픽셀이 빨간선을 따라 얼마나 이동했는지 계산.
    along = px * tx + py * ty

    # 빨간선과의 직각 거리: 롤러 쪽 음수, 작업자 쪽 양수.
    distance = px * nx + py * ny

    # 경고선까지의 직각 거리.
    warning_gap = (
        (yellow[0] - x1) * nx
        + (yellow[1] - y1) * ny
    )

    if not np.isfinite(warning_gap) or warning_gap <= 0:
        return None, None

    # 빨간선 양 끝에서 직각으로 뻗은 경계 사이만 사용.
    # 빨간선 양 끝의 판정 범위를 조금 확장한다.
    # 320px 영상 기준 양쪽 각각 8px. 설치 화면에서 조정.
    end_margin = 8.0 * shape[1] / 320.0

    span = (
        (along >= -end_margin)
        & (along <= length + end_margin)
    )

    danger = span & (distance <= 0.0)
    warning = (
        span
        & (distance > 0.0)
        & (distance <= warning_gap)
    )

    return danger, warning


class TapeZoneTracker:
    """이동 중에는 매번 갱신하고, 정지 상태의 안정된 경계는 고정한다.

    선 좌표와 구역 마스크는 원본 영상 기준이다. 고정 뒤에는 검출을
    생략하므로 손이 테이프를 가려도 구역이 유지된다.
    retain_locked_zones=True는 최초 정지 확정 후에도 이동 중 갱신을 계속하고,
    정지 시 최신 유효 구역을 재확인 없이 유지한다. 입력 무효화는 계속 검사한다.
    """
    def __init__(self, detector=detect_tapes, detect_fps=DETECT_FPS,
                 *, retain_locked_zones=False):
        self.detector = detector
        # 비교 실험 전용: 이동 중 갱신은 유지하고 정지 후 재확정만 생략한다.
        self.retain_locked_zones = retain_locked_zones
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
        """판정을 무효화하되, 요청이 없으면 화면 안내용 경계는 남긴다."""
        self.locked = False
        self.samples.clear()
        self.danger = self.warning = None
        self.lines = (None, None)
        # 무효화 후에도 last_detect를 남겨 정지 상태의 검출 주기를 보존한다.
        if clear_reference:
            self.reference_lines = (None, None)

    def invalidate(self, mode="SOURCE STALE"):
        self.reset(clear_reference=True)
        self.mode = mode

    def update(self, frame, motion, now=None):
        now = time.monotonic() if now is None else now
        shape = frame.shape[:2]
        source_gap = self.last_frame is not None and now - self.last_frame > 2.0

        retained = False
        if self.retain_locked_zones:
            valid_motion = (
                motion.state in ("moving", "stationary")
                and motion.position is not None
            )
            # 이동·각도 변경에 따른 reset만 생략한다. 크기 변경/입력 단절/상태 만료는
            # 기존 무효화 경로를 거쳐 새 정지 상태에서 다시 확정해야 한다.
            retained = (
                self.locked and self.available and shape == self.shape
                and not source_gap and valid_motion
            )
            transition = (
                self.previous_motion is None
                or motion.state != self.previous_motion.state
            )
            if valid_motion and transition:
                event = "MOVING" if motion.state == "moving" else "STOPPED"
                print(
                    f"[ZONE EXPERIMENT] {event} | retained={retained}"
                    f" | redetection_skipped={retained if motion.state == 'stationary' else not retained}"
                    f" | tracking_enabled={motion.state == 'moving' and retained}"
                    f" | coordinates_preserved={motion.state == 'stationary' and retained}"
                    f" | LOCKED={retained}"
                    f" | red={self.lines[0] if retained else None}"
                    f" | warning={self.lines[1] if retained else None}",
                    flush=True,
                )
            if not retained and valid_motion and motion.state == "moving":
                # 최초 확정 전의 이동 표본을 정지 시 즉시 고정하지 않는다.
                self.reset(clear_reference=True)
                self.last_frame = now
                self.shape = shape
                self.previous_motion = motion
                self.mode = "MOVING - WAITING FOR INITIAL LOCK"
                return self

        # 같은 위치에서 이동 → 정지한 경우,
        # 이동 중 마지막으로 정상 검출한 구역을 그대로 확정한다.
        keep_on_stop = (
            shape == self.shape
            and not source_gap
            and self.previous_motion is not None
            and self.previous_motion.state == "moving"
            and motion.state == "stationary"
            and motion.position is not None
            and motion.position == self.previous_motion.position
            and self.available
            and valid_lines(self.lines, shape)
        )

        if retained:
            # LOCKED는 최초 확정 완료를 뜻한다. 이동 중 좌표 갱신은 아래에서 계속한다.
            pass
        elif keep_on_stop:
            self.samples.clear()
            self.locked = True
        elif (
            shape != self.shape
            or source_gap
            or motion != self.previous_motion
        ):
            self.reset(
                clear_reference=(shape != self.shape or source_gap)
            )

        self.last_frame = now
        self.shape = shape
        self.previous_motion = motion
        if motion.state not in ("moving", "stationary") or motion.position is None:
            self.reset()
            self.mode = "MOTOR STATE UNAVAILABLE"
            return self
        if self.locked and not (retained and motion.state == "moving"):
            self.mode = "LOCKED"
            return self
        # 이동 중에는 현재 프레임에서 구역을 다시 만든다.
        # 정지 후 구역 확정 과정은 기존 5Hz를 유지한다.
        if (
            motion.state != "moving"
            and now - self.last_detect < self.interval - 1e-9
        ):
            return self

        self.last_detect = now
        lines = self.detector(frame)
        if retained and not valid_lines(lines, shape):
            # 이동 중 검출이 끊겨도 마지막 유효 좌표·마스크와 확정 상태를 유지한다.
            self.mode = "MOVING - RETAINING LAST VALID ZONES"
            return self
        self.danger = self.warning = None
        self.lines = lines
        if not valid_lines(lines, shape):
            self.samples.clear()
            self.mode = ("MOVING - BOUNDARIES UNAVAILABLE" if motion.state == "moving"
                        else f"CALIBRATING 0/{CONFIRM_COUNT} - CHECK TAPES")
            return self

        self.reference_lines = lines
        if motion.state == "moving":
            self.samples.clear()
            self.danger, self.warning = make_zone_masks(shape, lines)
            self.mode = "MOVING - UPDATING"
            return self

        self._confirm_stationary_lines(lines, shape)
        return self

    def _confirm_stationary_lines(self, lines, shape):
        """좌표 흔들림이 허용 폭을 넘으면 연속 확인을 현재 표본부터 다시 센다."""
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
                if self.retain_locked_zones:
                    print(
                        f"[ZONE EXPERIMENT] INITIAL LOCKED | confirmations={CONFIRM_COUNT}"
                        f" | red={self.lines[0]} | warning={self.lines[1]}",
                        flush=True,
                    )
            self.samples.clear()

    def classify(self, hand_mask):
        """사용할 구역이 없으면 None을 반환해 호출 측의 SAFE 전송을 막는다.

        이동 중 유효한 경계도 판정에 사용하며, 겹침이 한 픽셀이라도 있으면
        위험을 경고보다 우선한다.
        """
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
    height, width = vis.shape[:2]
    if tracker.available:
        for mask, color in (
            (tracker.danger, (0, 0, 255)),
            (tracker.warning, (0, 255, 255)),
        ):
            if not np.any(mask):
                continue

            color_layer = np.full_like(vis, color)
            blended = cv2.addWeighted(
                vis, 0.8, color_layer, 0.2, 0,
            )
            cv2.copyTo(
                blended,
                mask.astype(np.uint8),
                vis,
            )
        
    lines = (
        tracker.lines
        if tracker.available
        else tracker.reference_lines
    )

    for line, color in zip(
        lines,
        ((0, 0, 255), (0, 255, 255)),
    ):
        if line is None:
            continue

        x1, y1, x2, y2 = line
        p1 = (int(round(x1)), int(round(y1)))
        p2 = (int(round(x2)), int(round(y2)))

        visible, start, end = cv2.clipLine(
            (0, 0, width, height), p1, p2,
        )

        if visible:
            cv2.line(
                vis,
                start,
                end,
                color if tracker.available else (160, 160, 160),
                2,
            )

    return vis
