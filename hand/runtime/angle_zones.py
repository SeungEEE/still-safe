"""640x480 보정 좌표를 서보 목표 각도로 보간한다 (하드웨어 접근 없음).

사용 예::

    result = get_zones(30, 135)
    if result.valid:
        inner, middle = result.inner, result.middle

기본 JSON은 get_zones의 첫 호출에서 한 번만 읽는다. 다른 파일은
AngleZones(path)를 한 번 생성해 재사용한다. 로딩/보정 오류는
CalibrationError, 잘못된 입력 각도/보간 도형은 valid=False로 구별한다.
보간 결과는 원본 좌표계의 불변 tuple이다. 영상 경계 클리핑은 별도로 적용한다.
수학적 방향/번호 대응을 검증하지만 실제 물리적 꼭짓점의 동일성은
보정 작업자가 확인한 confirmed 및 vertex_order 메타데이터에 의존한다.
"""

from bisect import bisect_left
from dataclasses import dataclass
from functools import lru_cache
import json
import math
from pathlib import Path


DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "angle_zones_calibrated.json"
FRAME_SIZE = (640, 480)
PANS = (5, 30, 65)
TILTS = (120, 135, 150)
REFERENCE_ANGLES = (30, 135)
VERTEX_ORDER = ("corner_1", "corner_2", "corner_3", "corner_4")
EPSILON = 1e-7  # 픽셀 좌표 기하 검사의 수치 오차 허용값
Point = tuple[float, float]
Quad = tuple[Point, Point, Point, Point]


class CalibrationError(ValueError):
    """JSON을 신뢰할 수 없을 때 발생. 부분 데이터로 진행하지 않는다."""


@dataclass(frozen=True)
class ZoneResult:
    """구역 유효성, 원본 픽셀 좌표의 두 사각형 및 실패 원인."""
    valid: bool
    inner: Quad | None = None
    middle: Quad | None = None
    reason: str = ""


# 설치 보정은 원본 픽셀 단위다. BOUNDARY_*는 공유 경계 끝점의 Y만 이동한다.
# 영상 좌상단이 원점이므로 Y 보정이 음수면 화면 위쪽으로 이동한다.
ZONE_Y_OFFSET = -35
INNER_BACK_EXTRA = 100
INNER_LEFT_EXTRA = 30
INNER_RIGHT_EXTRA = 0
MIDDLE_FRONT_EXTRA = 10
BOUNDARY_LEFT_OFFSET = -25
BOUNDARY_RIGHT_OFFSET = 0


def correction_settings():
    """보정값이 바뀌면 마스크 캐시를 무효화할 수 있도록 튜플로 반환한다."""
    return (ZONE_Y_OFFSET, INNER_BACK_EXTRA, INNER_LEFT_EXTRA,
            INNER_RIGHT_EXTRA, MIDDLE_FRONT_EXTRA,
            BOUNDARY_LEFT_OFFSET, BOUNDARY_RIGHT_OFFSET)


def adjust_zone_polygons(inner, middle, settings=None):
    """원본 좌표를 평행 이동하고 뒤·옆·앞으로 확장한 뒤 공유 경계를 보정한다.

    inner와 middle의 경계가 일치하도록 끝점을 함께 이동한다. 각 구역의
    보정 결과는 원본 픽셀 좌표의 새 튜플로 반환한다.
    """
    y, back, left, right, front, boundary_left, boundary_right = (
        correction_settings() if settings is None else settings)
    inner = [(x, py + y) for x, py in inner]
    middle = [(x, py + y) for x, py in middle]
    ax, ay = inner[1]
    bx, by = inner[2]
    length = math.hypot(bx-ax, by-ay)
    if length:
        nx, ny = -(by-ay)/length, (bx-ax)/length
        for i in (0, 3):
            x, py = inner[i]
            inner[i] = (x + nx*back, py + ny*back)
    for polygon in (inner, middle):
        for indices, delta in (((2, 3), -left), ((0, 1), right)):
            for i in indices:
                x, py = polygon[i]
                polygon[i] = (x + delta, py)
    ax, ay = middle[0]
    bx, by = middle[3]
    length = math.hypot(bx-ax, by-ay)
    if length:
        nx, ny = (by-ay)/length, -(bx-ax)/length
        for i in (1, 2):
            x, py = middle[i]
            middle[i] = (x + nx*front, py + ny*front)
    for i, j, offset in ((2, 3, boundary_left), (1, 0, boundary_right)):
        x, py = inner[i]
        inner[i] = middle[j] = (x, py + offset)
    return tuple(inner), tuple(middle)


def corrected_zones(result, settings):
    """Validate both sides of the transform; callers pass RAW ZoneResult only."""
    if not result.valid:
        return result
    issue = zones_error(result.inner, result.middle)
    if issue:
        return ZoneResult(False, reason=issue)
    if not all(_number(v) for v in settings):
        return ZoneResult(False, reason="invalid correction settings")
    inner, middle = adjust_zone_polygons(result.inner, result.middle, settings)
    issue = zones_error(inner, middle)
    return (ZoneResult(False, reason=f"invalid corrected geometry: {issue}") if issue
            else ZoneResult(True, inner, middle))


def _number(value):
    # bool 및 숫자로 보이는 문자열은 각도/좌표로 받지 않는다.
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def signed_area(points):
    """부호 있는 면적(px²). 이미지 좌표에서는 양수가 시계 방향이다."""
    a, b, c, d = points
    return (_cross(a, b, c) + _cross(a, c, d)) / 2


def _on_segment(a, b, p):
    return (abs(_cross(a, b, p)) <= EPSILON
            and min(a[0], b[0]) - EPSILON <= p[0] <= max(a[0], b[0]) + EPSILON
            and min(a[1], b[1]) - EPSILON <= p[1] <= max(a[1], b[1]) + EPSILON)


def _intersects(a, b, c, d):
    x, y, z, w = _cross(a, b, c), _cross(a, b, d), _cross(c, d, a), _cross(c, d, b)
    return ((x > EPSILON and y < -EPSILON or x < -EPSILON and y > EPSILON)
            and (z > EPSILON and w < -EPSILON or z < -EPSILON and w > EPSILON)
            or any((_on_segment(a, b, c), _on_segment(a, b, d),
                    _on_segment(c, d, a), _on_segment(c, d, b))))


def polygon_error(points):
    """엄격한 볼록 사각형이면 빈 문자열, 아니면 실패 이유를 반환한다."""
    if not isinstance(points, (list, tuple)) or len(points) != 4:
        return "expected four vertices"
    if any(not isinstance(p, (list, tuple)) or len(p) != 2
           or not all(_number(v) for v in p) for p in points):
        return "coordinates must be finite numbers [x, y]"
    if any(math.dist(points[i], points[j]) <= EPSILON
           for i in range(4) for j in range(i)):
        return "duplicate vertices"
    try:
        turns = [_cross(points[i], points[(i + 1) % 4], points[(i + 2) % 4])
                 for i in range(4)]
        area = signed_area(points)
    except OverflowError:
        return "geometry arithmetic is not finite"
    if not all(_number(v) for v in (*turns, area)):
        return "geometry arithmetic is not finite"
    if (_intersects(points[0], points[1], points[2], points[3])
            or _intersects(points[1], points[2], points[3], points[0])):
        return "self intersection or overlapping edges"
    if abs(area) <= EPSILON:
        return "zero area"
    if not (all(v > EPSILON for v in turns) or all(v < -EPSILON for v in turns)):
        return "not strictly convex or collinear vertices"
    return ""


def zones_error(inner, middle):
    """공유 변과 그 바깥쪽 경고 띠를 포함해 두 사각형을 검증한다."""
    for name, points in (("inner", inner), ("middle", middle)):
        issue = polygon_error(points)
        if issue:
            return f"{name}: {issue}"
        if signed_area(points) <= EPSILON:
            return f"{name}: expected clockwise vertex order in image coordinates"
    # 반대 방향으로 순회하는 동일한 변. 임의로 스냅/보정하지 않는다.
    if tuple(inner[1]) != tuple(middle[0]) or tuple(inner[2]) != tuple(middle[3]):
        return "shared boundary mismatch: inner[1:3] vs middle[0], middle[3]"
    a, b = inner[1], inner[2]
    if not (all(_cross(a, b, inner[i]) > EPSILON for i in (0, 3))
            and all(_cross(a, b, middle[i]) < -EPSILON for i in (1, 2))):
        return "warning strip must lie outside inner across the shared edge"
    return ""


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise CalibrationError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def _reject_constant(value):
    raise CalibrationError(f"non-finite JSON constant: {value}")


class AngleZones:
    """생성 시 전체 3x3 보정을 검증해 메모리에 유지하는 보간기.

    inner[1]--inner[2]와 middle[0]--middle[3]가 공유 경계이다.
    middle은 inner를 포함하는 외곽 사각형이 아니라 외부의 별도 띠이다.
    """

    def __init__(self, path=DEFAULT_PATH):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"),
                              object_pairs_hook=_unique_object,
                              parse_constant=_reject_constant)
        except (OSError, UnicodeError, ValueError) as exc:
            raise CalibrationError(f"cannot load calibration: {exc}") from exc
        if not isinstance(data, list):
            raise CalibrationError("calibration must be a list")
        grid, issues = {}, []
        for index, entry in enumerate(data):
            label = f"entry {index}"
            if not isinstance(entry, dict):
                issues.append(f"{label}: expected object")
                continue
            pan, tilt = entry.get("pan"), entry.get("tilt")
            if not (_number(pan) and _number(tilt)):
                issues.append(f"{label}: invalid pan/tilt")
                continue
            key = (pan, tilt)
            label = f"pan={pan}, tilt={tilt}"
            if key in grid:
                issues.append(f"{label}: duplicate angle combination")
            if pan not in PANS or tilt not in TILTS:
                issues.append(f"{label}: unexpected angle combination")
            confirmed = entry.get("confirmed")
            for zone in ("inner", "middle"):
                if not isinstance(confirmed, dict) or confirmed.get(zone) is not True:
                    issues.append(f"{label}: {zone} unconfirmed")
            if (type(entry.get("image_width")) is not int
                    or type(entry.get("image_height")) is not int
                    or (entry["image_width"], entry["image_height"]) != (640, 480)
                    or entry.get("coordinate_system") != "original_image_pixels"):
                issues.append(f"{label}: expected original_image_pixels, 640x480")
            if entry.get("vertex_order") != list(VERTEX_ORDER):
                issues.append(f"{label}: unsupported vertex_order")
            inner, middle = entry.get("inner"), entry.get("middle")
            issue = zones_error(inner, middle)
            if issue:
                issues.append(f"{label}: {issue}")
                # 존재는 기록하여 잘못된 도형을 누락 각도로 오인하지 않는다.
                grid[key] = None
            else:
                grid[key] = ZoneResult(True, tuple(map(tuple, inner)), tuple(map(tuple, middle)))
        missing = {(p, t) for p in PANS for t in TILTS} - grid.keys()
        if missing:
            issues.append(f"missing angle combinations: {sorted(missing)}")
        if issues:
            raise CalibrationError("invalid calibration:\n" + "\n".join(issues))
        self._grid = grid

    @staticmethod
    def _bracket(values, angle):
        index = bisect_left(values, angle)
        if values[index] == angle:
            return values[index], values[index], 0.0
        low, high = values[index - 1], values[index]
        return low, high, (angle - low) / (high - low)

    def interpolate(self, pan, tilt):
        """유효하지 않은 입력/도형은 좌표 없이 ZoneResult(False, reason=...) 반환."""
        if not (_number(pan) and _number(tilt)):
            return ZoneResult(False, reason="pan/tilt must be finite numbers")
        if not (PANS[0] <= pan <= PANS[-1] and TILTS[0] <= tilt <= TILTS[-1]):
            return ZoneResult(False, reason="angles outside pan [5, 65], tilt [120, 150]")
        if (pan, tilt) in self._grid:
            return self._grid[pan, tilt]  # 원본 수치 그대로, 산술 연산 없음
        p0, p1, u = self._bracket(PANS, pan)
        t0, t1, v = self._bracket(TILTS, tilt)

        def lerp(a, b, weight):
            # 보정 격자 경계에서는 해당 경계의 좌표만 사용한다.
            return a if weight == 0 else b if weight == 1 else (1 - weight) * a + weight * b

        def quad(name):
            corners = [getattr(self._grid[p, t], name)
                       for p, t in ((p0, t0), (p1, t0), (p0, t1), (p1, t1))]
            return tuple(tuple(lerp(lerp(corners[0][i][j], corners[1][i][j], u),
                                    lerp(corners[2][i][j], corners[3][i][j], u), v)
                               for j in range(2)) for i in range(4))

        inner, middle = quad("inner"), quad("middle")
        issue = zones_error(inner, middle)
        if issue:
            return ZoneResult(False, reason=f"invalid interpolated geometry: {issue}")
        return ZoneResult(True, inner, middle)


@lru_cache(maxsize=1)
def _default_interpolator():
    return AngleZones()


def get_zones(pan, tilt):
    """기본 JSON을 한 번 로딩한 보간기를 재사용한다. 자동 재로딩 없음."""
    return _default_interpolator().interpolate(pan, tilt)


def clip_polygon(points, width: int = 640, height: int = 480) -> list:
    """다각형을 원본 영상의 픽셀 경계와 교차시켜 꼭짓점 목록을 반환한다.

    Sutherland–Hodgman 방식으로 경계를 넘는 변의 교점을 추가한다.
    """
    polygon = list(points)
    for axis, bound, lower in ((0, 0, True), (0, width-1, False),
                               (1, 0, True), (1, height-1, False)):
        output = []
        if not polygon:
            break
        previous = polygon[-1]
        prev_in = previous[axis] >= bound if lower else previous[axis] <= bound
        for current in polygon:
            inside = current[axis] >= bound if lower else current[axis] <= bound
            if inside != prev_in:
                weight = (bound - previous[axis]) / (current[axis] - previous[axis])
                output.append(tuple(previous[j] + weight * (current[j]-previous[j])
                                    for j in (0, 1)))
            if inside:
                output.append(current)
            previous, prev_in = current, inside
        polygon = output
    return polygon
