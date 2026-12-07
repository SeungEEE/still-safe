"""추론 프로그램 안에서 카메라 영상을 웹으로 내보내는 작은 MJPEG 서버 (Pi A, Pi B 공용)

추론 프로그램이 이미 카메라를 쓰고 있으므로, 카메라를 다시 열지 않고
"지금 들고 있는 최신 프레임"을 받아서 초당 몇 장만 JPEG 로 보낸다.
공용 파일이므로 각자 고치지 말고, 바꿀 것이 있으면 같이 정한다.

쓰는 법:

    import sys, pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))   # 레포 맨 위 (폴더 깊이에 맞게)
    from common.mjpeg import start_mjpeg_server

    start_mjpeg_server(lambda: self.latest_frame)     # 최신 프레임을 돌려주는 함수

브라우저:  http://<Pi 주소>:8000/stream.mjpg     (웹에서는 ?cam_a= / ?cam_b= 로 이 주소를 준다)

- get_frame() 은 OpenCV BGR 이미지(numpy) 또는 이미 만든 JPEG bytes 를 돌려주면 된다. 아직 없으면 None.
- 보는 사람이 없으면 JPEG 를 만들지 않는다 (추론 속도에 영향 없음).
- 보는 사람이 여러 명이어도 JPEG 는 한 번만 만든다.
"""
import socketserver
import threading
import time
from http import server

PORT = 8000
FPS = 10            # 초당 장수 (추론보다 낮게)
SIZE = (640, 480)   # 보낼 크기 (가로, 세로)
QUALITY = 70        # JPEG 화질 0~100


class _Hub:
    """최신 JPEG 한 장을 들고 있다가 기다리는 손님들에게 나눠 준다."""

    def __init__(self):
        self.jpeg = None
        self.cond = threading.Condition()
        self.viewers = 0

    def publish(self, jpeg):
        with self.cond:
            self.jpeg = jpeg
            self.cond.notify_all()


def _encode(frame):
    """배열은 공통 해상도로 맞추되, 호출자가 만든 JPEG는 재인코딩하지 않는다."""
    if frame is None:
        return None
    if isinstance(frame, (bytes, bytearray)):
        return bytes(frame)
    import cv2   # 추론 프로그램에 이미 있음
    if (frame.shape[1], frame.shape[0]) != SIZE:
        frame = cv2.resize(frame, SIZE)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
    return buf.tobytes() if ok else None


def _make_handler(hub):
    class Handler(server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'<img src="/stream.mjpg" style="max-width:100%">')
                return
            if not self.path.startswith("/stream.mjpg"):   # ?t=... 는 무시
                self.send_error(404)
                return

            self.send_response(200)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
            self.end_headers()
            with hub.cond:
                hub.viewers += 1
            try:
                while True:
                    with hub.cond:
                        hub.cond.wait(timeout=2)
                        jpeg = hub.jpeg
                    if jpeg is None:
                        continue
                    self.wfile.write(b"--FRAME\r\nContent-Type: image/jpeg\r\n")
                    self.wfile.write(f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                    self.wfile.write(jpeg)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass   # 손님이 페이지를 닫음
            finally:
                with hub.cond:
                    hub.viewers -= 1

        def log_message(self, fmt, *args):
            pass

    return Handler


class _Server(socketserver.ThreadingMixIn, server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_mjpeg_server(get_frame, port=PORT, fps=FPS):
    """daemon 서버를 시작하고 HTTPServer를 반환한다.

    get_frame은 BGR 배열·JPEG bytes·None을 반환한다. 기존 호출자가
    shutdown/server_close로 HTTP 서버를 종료하는 계약을 유지한다.
    """
    hub = _Hub()

    def pump():
        interval = 1.0 / fps
        while True:
            started_at = time.time()
            if hub.viewers > 0:   # 보는 사람이 있을 때만 JPEG 를 만든다
                try:
                    jpeg = _encode(get_frame())
                    if jpeg:
                        hub.publish(jpeg)
                except Exception as error:   # 영상 문제로 추론이 멈추면 안 되므로 삼키고 계속
                    print("[mjpeg] 프레임 변환 실패:", error)
            time.sleep(max(0.0, interval - (time.time() - started_at)))

    http_server = _Server(("", port), _make_handler(hub))
    def has_viewers():
        with hub.cond:
            return hub.viewers > 0

    http_server.has_viewers = has_viewers
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    http_server.jpeg_thread = threading.Thread(target=pump, daemon=True)
    http_server.jpeg_thread.start()
    print(f"[mjpeg] 영상 서버: http://0.0.0.0:{port}/stream.mjpg ({fps}fps)")
    return http_server
