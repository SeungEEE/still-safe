"""시험용 가짜 카메라: common/mjpeg.py 와 같은 형식(:8000/stream.mjpg)으로 MJPEG 를 보낸다 (카메라 없이 웹 개발용)

    python -m tools.fake_cam                  -> http://localhost:8000/stream.mjpg
    python -m tools.fake_cam 8001 "Pi B"      -> 포트와 화면에 적을 이름 지정 (두 대 흉내)

시각과 프레임 번호가 적힌 그림을 초당 10장 보낸다. Pillow 필요 (pip install pillow).
"""
import io
import socketserver
import sys
import time
from http import server

from PIL import Image, ImageDraw

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
LABEL = sys.argv[2] if len(sys.argv) > 2 else "FAKE CAM"
SIZE = (640, 480)
FPS = 10


def make_frame(n):
    img = Image.new("RGB", SIZE, (24, 32, 30))
    d = ImageDraw.Draw(img)
    # 움직이는 막대: 영상이 멈췄는지 한눈에 보이게
    x = (n * 12) % SIZE[0]
    d.rectangle([x, 380, x + 80, 420], fill=(47, 174, 92))
    d.text((24, 24), f"{LABEL} (tools/fake_cam.py :{PORT})", fill=(232, 238, 235))
    d.text((24, 48), time.strftime("%H:%M:%S"), fill=(232, 238, 235))
    d.text((24, 72), f"frame {n}", fill=(147, 161, 156))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=70)
    return out.getvalue()


class Handler(server.BaseHTTPRequestHandler):
    def do_GET(self):
        if not self.path.startswith("/stream.mjpg"):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Cache-Control", "no-cache, private")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
        self.end_headers()
        n = 0
        try:
            while True:
                frame = make_frame(n)
                self.wfile.write(b"--FRAME\r\n")
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(frame)))
                self.end_headers()
                self.wfile.write(frame)
                self.wfile.write(b"\r\n")
                n += 1
                time.sleep(1 / FPS)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, fmt, *args):
        pass


class StreamServer(socketserver.ThreadingMixIn, server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    print(f"가짜 카메라: http://localhost:{PORT}/stream.mjpg")
    StreamServer(("", PORT), Handler).serve_forever()
