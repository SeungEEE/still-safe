"""원본 카메라 영상 위에 각도 보간 구역을 띄우는 독립 미리보기.

운영 판정과 MQTT 송신 없이 지령각에 따른 구역 및 좌표를 확인한다.
RGB888 영상은 운영 코드와 같은 채널 순서로 OpenCV에 전달한다.
"""

import argparse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import math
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
from hand.runtime.angle_zones import (
    AngleZones, DEFAULT_PATH, FRAME_SIZE, PANS, TILTS, ZoneResult, clip_polygon,
    corrected_zones, correction_settings,
)
# 이전 미리보기 경로에서 가져온 호출자도 동일한 공용 객체를 사용한다.
from hand.runtime.camera_motion import (
    MOTION_FILE, Motion, _motion_cache, _motion_cache_lock, finite_number,
    read_motion,
)

FULL_SENSOR = (0, 0, 4056, 3040)


@dataclass(frozen=True)
class PreviewState:
    """한 프레임에 표시할 원본·보정 구역과 지령 상태."""
    motion: Motion
    zones: ZoneResult
    source: str
    adjusted: ZoneResult | None = None
    settings: tuple | None = None

    @property
    def stationary_candidate(self):
        """Geometry/state prerequisite only; physical alignment remains unverified."""
        return self.motion.state == "stationary" and self.zones.valid

    @property
    def decision_zones(self):
        # Command angles provide no evidence of actual physical position.
        return None


class PreviewModel:
    """지령각과 설치 보정값이 같은 동안 표시용 도형을 재사용한다."""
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


def draw_zones(frame, state):
    """이동 중에는 경계를 점선으로 표시하고 내부를 채우지 않는다."""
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
        # Draw original edges only: viewport clipping must not invent zone edges.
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
        # Wrap so file errors and range errors remain visible on a 640px frame.
        reason = state.zones.reason.encode("ascii", "replace").decode()
        lines.extend(reason[i:i+78] for i in range(0, min(len(reason), 234), 78))
    cv2.rectangle(vis, (0, 0), (639, 20*len(lines)+8), (15, 15, 15), -1)
    for index, line in enumerate(lines):
        cv2.putText(vis, line, (8, 19+20*index), cv2.FONT_HERSHEY_SIMPLEX,
                    .43, (255, 255, 255), 1, cv2.LINE_AA)
    return vis


class PreviewServer:
    """One encoded latest JPEG shared by all viewers; bounded client writes."""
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
    parser = argparse.ArgumentParser(
        description=(
            "Read-only angle-zone preview. Run: python3 -m "
            "hand.tools.angle_zone_preview. No motor/MQTT imports, writes, "
            "detection or safety decisions. RGB888 Picamera2 arrays use the same "
            "OpenCV byte ordering as the existing integrated camera."
        ),
    )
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
        # Bind first, so a port conflict cannot leave a camera running.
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
