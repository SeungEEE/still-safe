"""
deploy/stream.py
----------------
[역할]
단독 디버그 및 브라우저 실시간 모니터링용 경량 HTTP MJPEG 스트리밍 서버(`LiveStreamServer`)를 제공합니다.
`/` 경로는 전체 화면 HTML 뷰어, `/stream` 경로는 `multipart/x-mixed-replace` MJPEG 스트림을 송출합니다.
"""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import cv2

class LiveStreamServer:
    """
    최신 BGR 프레임을 JPEG로 인코딩해 멀티스레드 HTTP 서버로 실시간 송출하는 클래스.

    - 입력 (생성자): `host` (기본 `"0.0.0.0"`), `port` (기본 `8000`), `quality` (JPEG 압축 품질, 기본 `70`)
    - 처리 역할: `self._lock`으로 최신 JPEG 버퍼 접근을 동기화하고 데몬 스레드에서 `ThreadingHTTPServer` 구동
    """

    def __init__(self, host="0.0.0.0", port=8000, quality=70):
        """
        HTTP 바인딩 주소, 포트, JPEG 압축 품질 및 스레드 동기화 버퍼를 초기화합니다.

        - 입력 (Input): host (str), port (int), quality (int, `1~100`)
        - 출력 (Output): None
        """
        self.host = host
        self.port = port
        self.quality = quality
        self._jpeg = None
        self._lock = threading.Lock()
        self._server = None

    def update(self, frame_bgr):
        """
        최신 BGR 프레임을 지정 품질의 JPEG 바이트로 인코딩해 송출 버퍼를 원자적으로 갱신합니다.

        - 입력 (Input): frame_bgr (`np.ndarray`) — OpenCV BGR 이미지
        - 출력 (Output): None
        """
        ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), self.quality])
        if ok:
            with self._lock:
                self._jpeg = buf.tobytes()

    def get_jpeg(self):
        """
        현재 버퍼에 저장된 최신 JPEG 바이트를 스레드 안전하게 조회합니다.

        - 입력 (Input): 없음 -> 출력 (Output): `bytes | None`
        """
        with self._lock:
            return self._jpeg

    def start(self):
        """
        `/`(HTML 뷰어) 및 `/stream`(MJPEG 스트림) 엔드포인트를 처리하는 데몬 HTTP 서버를 시작합니다.

        - 입력 (Input): 없음
        - 처리 역할: 클라이언트 연결 끊김(`BrokenPipeError`, `ConnectionResetError`)을 안전하게 무시하며 ~12.5 FPS 송출
        - 출력 (Output): None
        """
        stream_ref = self

        class Handler(BaseHTTPRequestHandler):
            """단일 HTTP 클라이언트 요청(`/` 뷰어 또는 `/stream` MJPEG 루프)을 처리하는 핸들러."""

            def do_GET(self):
                """GET 요청 경로에 따라 HTML 뷰어 페이지 또는 MJPEG 멀티파트 스트림을 응답합니다."""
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
                """기본 HTTP 액세스 로그 출력을 억제해 콘솔 추론 로그 오염을 방지합니다."""
                pass  # 터미널 로그 오염 방지

        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        t = threading.Thread(target=self._server.serve_forever, daemon=True)
        t.start()
        print(f"[스트리밍] 브라우저에서 접속 -> http://<라즈베리파이IP>:{self.port}")

    def stop(self):
        """
        실행 중인 HTTP 스트리밍 서버 루프를 정상 종료합니다.

        - 입력 (Input): 없음 -> 출력 (Output): None
        """
        if self._server:
            self._server.shutdown()