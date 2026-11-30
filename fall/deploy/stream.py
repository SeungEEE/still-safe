import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import cv2

class LiveStreamServer:
    def __init__(self, host="0.0.0.0", port=8000, quality=70):
        self.host = host
        self.port = port
        self.quality = quality
        self._jpeg = None
        self._lock = threading.Lock()
        self._server = None

    def update(self, frame_bgr):
        ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), self.quality])
        if ok:
            with self._lock:
                self._jpeg = buf.tobytes()

    def get_jpeg(self):
        with self._lock:
            return self._jpeg

    def start(self):
        stream_ref = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/":
                    html = (
                        b"<html><body style='margin:0;background:#111;display:flex;justify-content:center;'>"
                        b"<img src='/stream' style='max-width:100vw;max-height:100vh;'/></body></html>"
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)
                elif self.path == "/stream":
                    self.send_response(200)
                    self.send_header("Age", "0")
                    self.send_header("Cache-Control", "no-cache, private")
                    self.send_header("Pragma", "no-cache")
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.end_headers()
                    try:
                        while True:
                            jpg = stream_ref.get_jpeg()
                            if jpg is not None:
                                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n")
                            time.sleep(0.08)
                    except (BrokenPipeError, ConnectionResetError):
                        pass

            def log_message(self, format, *args):
                pass  # 터미널 로그 오염 방지

        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        t = threading.Thread(target=self._server.serve_forever, daemon=True)
        t.start()
        print(f"[스트리밍] 브라우저에서 접속 -> http://<라즈베리파이IP>:{self.port}")

    def stop(self):
        if self._server:
            self._server.shutdown()