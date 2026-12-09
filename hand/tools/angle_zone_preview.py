"""영상이나 640×480 사진에 지령각의 위험구역을 그리는 읽기 전용 도구다.

운영 런타임도 이 파일의 상태 읽기와 폴리곤 클리핑을 공유한다.
미리보기 자체는 손 추론이나 MQTT 발행 없이 예상 구역만 표시한다.
"""

import argparse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import signal
import threading
import time

import cv2
import numpy as np

# 기존 직접 실행용 모듈 검색 경로를 유지한다.
if not __package__:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from hand.runtime.angle_zones import (AngleZones, DEFAULT_PATH, PANS, TILTS, ZoneResult,
                                     corrected_zones, correction_settings)

MOTION_FILE = Path(__file__).resolve().parents[1] / "camera_motion.json"
FRAME_SIZE = (640, 480)
FULL_SENSOR = (0, 0, 4056, 3040)


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Motion:
    """파일 상태, (pan, tilt) 지령각(°), 읽기 오류와 Unix 초를 담는다."""

    state: str = "unavailable"
    angles: tuple | None = None
    reason: str = ""
    # 같은 상태와 지령각으로 재발행한 heartbeat는 자세 변경으로 보지 않는다.
    timestamp: float | None = field(default=None, compare=False, repr=False)


_motion_cache = {}  # 가장 최근에 확인한 파일 버전 하나만 보관한다.
_motion_cache_lock = threading.Lock()


def read_motion(path=MOTION_FILE, *, now=None, timeout=1.0):
    """상태 JSON을 읽고 유효한 지령각 또는 오류 사유가 담긴 Motion을 반환한다.

    파일 식별 정보가 같으면 파싱 결과를 재사용한다. 매 호출에서 Unix 시각을
    비교하고 미래 기록 또는 timeout초를 넘은 기록을 무효화한다.
    """
    try:
        path = Path(path)
        stat = path.stat()
        key = (str(path.absolute()), stat.st_dev, stat.st_ino,
               stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
        with _motion_cache_lock:
            data = _motion_cache.get(key)
        if data is None:
            with path.open(encoding="utf-8") as source:
                opened = os.fstat(source.fileno())
                data = json.load(source)
                finished = os.fstat(source.fileno())
            if ((opened.st_mtime_ns, opened.st_ctime_ns, opened.st_size) !=
                    (finished.st_mtime_ns, finished.st_ctime_ns, finished.st_size)):
                raise ValueError("motion changed while reading")
            # 읽는 동안 파일이 교체되면 해당 결과를 다음 호출에 재사용하지 않는다.
            after = path.stat()
            # Windows의 stat과 fstat은 ctime 표기가 달라 같은 호출끼리 비교한다.
            if ((opened.st_ino, opened.st_mtime_ns, opened.st_size) ==
                    (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                    and (after.st_ino, after.st_mtime_ns, after.st_ctime_ns, after.st_size) ==
                    (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)):
                with _motion_cache_lock:
                    _motion_cache.clear()
                    _motion_cache[key] = data
        if not isinstance(data, dict):
            raise ValueError("motion must be an object")
        state = data.get("state")
        if state not in ("moving", "stationary", "unavailable"):
            raise ValueError("unknown motor state")
        stamp = data.get("timestamp")
        if not finite_number(stamp):
            raise ValueError("invalid timestamp")
        age = (time.time() if now is None else now) - stamp
        if not 0 <= age <= timeout:
            return Motion(state, reason="stale/future motion timestamp", timestamp=stamp)
        if state == "unavailable":
            return Motion(state, reason="motor unavailable", timestamp=stamp)
        angles = data.get("angles")
        if not isinstance(angles, dict):
            raise ValueError("missing angles object")
        position = (angles.get("pan"), angles.get("tilt"))
        if not all(finite_number(v) for v in position):
            raise ValueError("pan/tilt must be finite numbers")
        return Motion(state, position, timestamp=stamp)
    except (OSError, UnicodeError, ValueError, TypeError, OverflowError) as exc:
        with _motion_cache_lock:
            _motion_cache.clear()
        return Motion(reason=f"motion read error: {exc}")


@dataclass(frozen=True)
class PreviewState:
    motion: Motion
    zones: ZoneResult
    source: str
    adjusted: ZoneResult | None = None
    settings: tuple | None = None

    @property
    def stationary_candidate(self):
        """정지 상태이며 예상 도형이 유효한지 반환한다."""
        return self.motion.state == "stationary" and self.zones.valid

    @property
    def decision_zones(self):
        # 미리보기는 지령각만 읽으므로 운영 판정용 구역을 반환하지 않는다.
        return None


class PreviewModel:
    """지령각과 설치 보정으로 예상 구역을 계산해 미리보기 상태로 묶는다."""

    def __init__(self, interpolator):
        self.interpolator = interpolator
        self.last_angles = None
        self.settings = None
        self.adjusted = None
        self.cached = ZoneResult(False, reason="angles unavailable")

    def update(self, motion):
        if motion.angles is None or motion.reason or motion.state not in ("moving", "stationary"):
            self.last_angles = None
            self.cached = ZoneResult(False, reason=motion.reason or "angles unavailable")
            return PreviewState(motion, self.cached, "NONE")
        settings = correction_settings()
        if motion.angles != self.last_angles or settings != self.settings:
            result = self.interpolator.interpolate(*motion.angles)
            self.adjusted = corrected_zones(result, settings)
            if not self.adjusted.valid:
                result = self.adjusted
            self.cached, self.last_angles = result, motion.angles
            self.settings = settings
        pan, tilt = motion.angles
        source = "CALIBRATED" if pan in PANS and tilt in TILTS else "INTERPOLATED"
        return PreviewState(motion, self.cached, source, self.adjusted, self.settings)


def clip_polygon(points, width=640, height=480):
    """Sutherland–Hodgman 방식으로 픽셀 범위 내 교차 폴리곤을 반환한다.

    영상 경계마다 선분의 교점을 구해 화면 밖 꼭짓점이 있는 도형의 모양을 보존한다.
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


def draw_zones(frame, state):
    """원본 복사본에 위험·경고 구역을 그리고, 이동 중에는 점선 외곽만 그린다."""
    if frame.shape[:2] != (480, 640):
        raise ValueError("expected original 640x480 frame; resizing is not allowed")
    vis = frame.copy()
    if not state.zones.valid:
        return vis

    moving = state.motion.state == "moving"

    settings = correction_settings()
    adjusted = (state.adjusted if state.adjusted is not None and state.settings == settings
                else corrected_zones(state.zones, settings))
    if not adjusted.valid:
        return vis
    for name, original, color in (
        ("inner", adjusted.inner, (0, 0, 255)),
        ("middle", adjusted.middle, (0, 255, 255)),
    ):
        clipped = clip_polygon(original)

        if len(clipped) < 3:
            continue
        polygon = np.rint(clipped).astype(np.int32)
        if not moving:
            layer = vis.copy()
            cv2.fillPoly(layer, [polygon], color)
            vis = cv2.addWeighted(layer, .18, vis, .82, 0)
        # 영상에 들어오는 원래 변만 그려 화면 가장자리가 구역 경계로 보이지 않게 한다.
        for a, b in zip(original, original[1:] + original[:1]):
            ok, start, end = cv2.clipLine((0, 0, 640, 480),
                                         tuple(round(v) for v in a),
                                         tuple(round(v) for v in b))
            if not ok:
                continue
            if moving:
                length = math.dist(start, end)
                for offset in range(0, max(1, math.ceil(length)), 14):
                    p, q = (min(1, d / max(length, 1)) for d in (offset, offset+7))
                    u = tuple(round(x + p*(y-x)) for x, y in zip(start, end))
                    v = tuple(round(x + q*(y-x)) for x, y in zip(start, end))
                    cv2.line(vis, u, v, color, 2)
            else:
                cv2.line(vis, start, end, color, 2)
        for index, (x, y) in enumerate(original, 1):
            if 0 <= x < 640 and 0 <= y < 480:
                point = (round(x), round(y))
                if state.source == "CALIBRATED":
                    cv2.circle(vis, point, 4, color, -1)
                else:
                    cv2.drawMarker(vis, point, color, cv2.MARKER_CROSS, 9, 1)
                cv2.putText(vis, f"{name[0]}{index}", point, cv2.FONT_HERSHEY_SIMPLEX,
                            .35, color, 1, cv2.LINE_AA)
    return vis


def render(frame, state, fps):
    """원본 프레임에 예상 구역과 지령각, 상태, 처리 속도를 그려 반환한다."""
    vis = draw_zones(frame, state)
    angles = state.motion.angles
    angle_text = "Pan/Tilt: unavailable" if angles is None else f"Pan {angles[0]:.2f}  Tilt {angles[1]:.2f} (command)"
    mode = "MOVING: EXPECTED ONLY" if state.motion.state == "moving" else (
        "STATIONARY: geometry candidate" if state.stationary_candidate else "NO VALID CANDIDATE")
    lines = [angle_text, f"Motor: {state.motion.state.upper()} | FPS: {fps:.1f}",
             f"Geometry: {'VALID' if state.zones.valid else 'INVALID'} | {state.source}",
             mode, "Decision: UNAVAILABLE | physical position unverified",
             "RED danger | YELLOW warning strip | dot=calib cross=interp"]
    if state.zones.reason:
        # 오류 메시지를 나눠 640px 영상 안에 표시한다.
        reason = state.zones.reason.encode("ascii", "replace").decode()
        lines.extend(reason[i:i+78] for i in range(0, min(len(reason), 234), 78))
    cv2.rectangle(vis, (0, 0), (639, 20*len(lines)+8), (15, 15, 15), -1)
    for index, line in enumerate(lines):
        cv2.putText(vis, line, (8, 19+20*index), cv2.FONT_HERSHEY_SIMPLEX,
                    .43, (255, 255, 255), 1, cv2.LINE_AA)
    return vis


class PreviewServer:
    """최신 JPEG 한 장을 모든 MJPEG 시청자에게 공유하며 쓰기에는 제한 시간이 있다."""
    def __init__(self, host, port):
        self.condition = threading.Condition()
        self.jpeg = None
        self.version = 0
        self.closed = False
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.connection.settimeout(2)
                if self.path == "/":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b'<title>Angle zone preview</title><p>Read-only preview. Command angles; physical alignment unverified.</p><img src="/stream.mjpg" width="640" height="480">')
                    return
                if self.path != "/stream.mjpg":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                version = -1
                try:
                    while True:
                        with owner.condition:
                            owner.condition.wait_for(lambda: owner.closed or owner.version != version,
                                                     timeout=1)
                            if owner.closed:
                                return
                            jpeg, version = owner.jpeg, owner.version
                        if jpeg is not None:
                            self.wfile.write(b"--FRAME\r\nContent-Type: image/jpeg\r\n" +
                                             f"Content-Length: {len(jpeg)}\r\n\r\n".encode() + jpeg + b"\r\n")
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def publish(self, frame):
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            raise RuntimeError("JPEG encoding failed")
        with self.condition:
            self.jpeg = encoded.tobytes()
            self.version += 1
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=(
        "Read-only angle-zone preview. Run: python3 -m hand.tools.angle_zone_preview.\n\n"
        "No motor/MQTT imports, writes, detection or safety decisions. RGB888 Picamera2\n"
        "arrays use the same OpenCV byte ordering as the existing integrated camera.\n"
    ))
    parser.add_argument("--motion-file", type=Path, default=MOTION_FILE)
    parser.add_argument("--calibration", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--camera-num", type=int, default=0)
    parser.add_argument("--image", type=Path, help="offline original 640x480 image; no camera")
    parser.add_argument("--pan", type=float, help="offline image command angle only")
    parser.add_argument("--tilt", type=float, help="offline image command angle only")
    args = parser.parse_args(argv)
    if (args.pan is None) != (args.tilt is None) or (args.pan is not None and args.image is None):
        parser.error("--pan and --tilt require --image and must be supplied together")
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1..65535")
    return args


def run(args):
    """카메라 또는 저장 사진을 선택하고 종료 시 HTTP와 카메라를 정리한다."""
    model = PreviewModel(AngleZones(args.calibration))
    camera = server = None
    stopped = threading.Event()
    old_handlers = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            old_handlers[sig] = signal.signal(sig, lambda *_: stopped.set())
        image = None
        if args.image is not None:
            image = cv2.imread(str(args.image))
            if image is None or image.shape[:2] != (480, 640):
                raise ValueError("offline image must be readable original 640x480")
        # 포트 충돌은 카메라를 열기 전에 확인한다.
        server = PreviewServer(args.host, args.port)
        if image is None:
            from picamera2 import Picamera2
            camera = Picamera2(args.camera_num)
            camera.configure(camera.create_preview_configuration(
                main={"size": FRAME_SIZE, "format": "RGB888"},
                controls={"FrameRate": 30}, buffer_count=4))
            camera.set_controls({"ScalerCrop": FULL_SENSOR})
            camera.start()
            stopped.wait(3)
        print(f"Preview: http://{args.host}:{args.port}/ (Ctrl+C to stop)", flush=True)
        fps, count, began = 0.0, 0, time.monotonic()
        while not stopped.is_set():
            started = time.monotonic()
            frame = image if image is not None else camera.capture_array("main")
            motion = (Motion("stationary", (args.pan, args.tilt))
                      if args.pan is not None else read_motion(args.motion_file))
            state = model.update(motion)
            count += 1
            if started - began >= 1:
                fps, count, began = count / (started-began), 0, started
            server.publish(render(frame, state, fps))
            stopped.wait(max(0, 1/30 - (time.monotonic()-started)))
    finally:
        try:
            if camera is not None:
                try:
                    camera.stop()
                finally:
                    camera.close()
        finally:
            try:
                if server is not None:
                    server.close()
            finally:
                for sig, handler in old_handlers.items():
                    signal.signal(sig, handler)


if __name__ == "__main__":
    run(parse_args())
