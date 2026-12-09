"""기존 MJPEG에서 빨간 테이프 선을 찾아 영상에 표시하는 실험이다."""

import time
import threading
import urllib.request

import cv2
import numpy as np

from common.mjpeg import start_mjpeg_server


SOURCE = "http://127.0.0.1:8000/stream.mjpg"

# 화면에서 롤러가 선보다 위쪽이면 "above", 아래쪽이면 "below"
ROLLER_SIDE = "above"

DETECT_FPS = 5
MIN_LINE_LENGTH = 80       # 검출 영상 320px 기준
MAX_LINE_ANGLE = 60        # 수평선으로부터 허용하는 기울기


class FrameStore:
    """수신·검출·표시 스레드가 공유할 최신 프레임과 선 정보를 보관한다."""
    def __init__(self):
        self.lock = threading.Lock()
        self.raw = None
        self.view = None
        self.version = 0

    def set_raw(self, frame):
        with self.lock:
            self.raw = frame
            self.version += 1

    def get_raw(self):
        with self.lock:
            return self.raw, self.version

    def set_view(self, frame):
        with self.lock:
            self.view = frame

    def get_view(self):
        with self.lock:
            return self.view


def receive_frames(store, stop):
    """기존 영상 스트림을 읽고, 최신 프레임만 보관한다."""
    while not stop.is_set():
        try:
            with urllib.request.urlopen(SOURCE, timeout=3) as response:
                buffer = b""

                while not stop.is_set():
                    chunk = response.read1(16384)
                    if not chunk:
                        raise ConnectionError("영상 스트림이 종료되었습니다")

                    buffer += chunk

                    while True:
                        start = buffer.find(b"\xff\xd8")
                        if start < 0:
                            buffer = buffer[-1:]
                            break

                        end = buffer.find(b"\xff\xd9", start + 2)
                        if end < 0:
                            buffer = buffer[start:]
                            break

                        jpeg = buffer[start:end + 2]
                        buffer = buffer[end + 2:]

                        frame = cv2.imdecode(
                            np.frombuffer(jpeg, dtype=np.uint8),
                            cv2.IMREAD_COLOR,
                        )

                        if frame is not None:
                            store.set_raw(frame)

                    if len(buffer) > 2_000_000:
                        raise ValueError("영상 데이터를 다시 읽습니다")

        except Exception as error:
            print(f"[영상 연결] {error}", flush=True)
            stop.wait(1)


def detect_red_line(frame):
    """320px 폭에서 빨간색의 긴 직선 검출."""
    height, width = frame.shape[:2]
    small_height = round(height * 320 / width)

    small = cv2.resize(frame, (320, small_height))
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)

    # 빨강은 HSV 색상환의 양끝에 걸쳐 있어 두 범위를 합친다.
    red1 = cv2.inRange(
        hsv,
        np.array([0, 100, 70]),
        np.array([10, 255, 255]),
    )
    red2 = cv2.inRange(
        hsv,
        np.array([170, 100, 70]),
        np.array([179, 255, 255]),
    )
    red_mask = cv2.bitwise_or(red1, red2)

    red_mask = cv2.morphologyEx(
        red_mask,
        cv2.MORPH_CLOSE,
        np.ones((3, 3), dtype=np.uint8),
    )

    lines = cv2.HoughLinesP(
        red_mask,
        rho=1,
        theta=np.pi / 180,
        threshold=35,
        minLineLength=MIN_LINE_LENGTH,
        maxLineGap=20,
    )

    best = None
    best_length = 0

    if lines is not None:
        for x1, y1, x2, y2 in lines[:, 0]:
            # 왼쪽 끝 → 오른쪽 끝 순서로 정렬
            if x1 > x2:
                x1, y1, x2, y2 = x2, y2, x1, y1

            dx = float(x2 - x1)
            dy = float(y2 - y1)

            if dx == 0:
                continue

            angle = abs(np.degrees(np.arctan2(dy, dx)))
            length = np.hypot(dx, dy)

            if angle <= MAX_LINE_ANGLE and length > best_length:
                best = (x1, y1, x2, y2)
                best_length = length

    if best is None:
        return None, red_mask

    x1, y1, x2, y2 = best
    scale_x = width / 320
    scale_y = height / small_height

    return (
        x1 * scale_x,
        y1 * scale_y,
        x2 * scale_x,
        y2 * scale_y,
    ), red_mask


def draw_result(frame, line, red_mask):
    vis = frame.copy()
    height, width = frame.shape[:2]

    if line is not None:
        x1, y1, x2, y2 = line

        slope = (y2 - y1) / (x2 - x1)
        intercept = y1 - slope * x1

        yy, xx = np.ogrid[:height, :width]
        line_y = slope * xx + intercept

        if ROLLER_SIDE == "above":
            danger_mask = yy <= line_y
        else:
            danger_mask = yy >= line_y

        # 시험용: 선을 화면 양끝까지 연장한 한쪽 면을 위험구역으로 표시
        vis[danger_mask] = (
            vis[danger_mask] * 0.75
            + np.array([0, 0, 255]) * 0.25
        ).astype(np.uint8)

        p1 = (int(round(x1)), int(round(y1)))
        p2 = (int(round(x2)), int(round(y2)))

        cv2.line(vis, p1, p2, (0, 255, 255), 3)

        text = f"RED LINE OK | ROLLER: {ROLLER_SIDE}"
        color = (0, 255, 0)

    else:
        # 검출 실패 시 이전 경계를 재사용하지 않는다.
        text = "RED LINE NOT FOUND"
        color = (0, 165, 255)

    cv2.rectangle(vis, (0, 0), (width, 38), (30, 30, 30), -1)
    cv2.putText(
        vis, text, (10, 26),
        cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2,
    )

    # 우측 아래: 빨간색으로 검출된 부분을 흰색으로 표시
    thumb_width = 160
    thumb_height = round(red_mask.shape[0] * thumb_width / 320)

    thumb = cv2.resize(red_mask, (thumb_width, thumb_height))
    thumb = cv2.cvtColor(thumb, cv2.COLOR_GRAY2BGR)

    vis[
        height - thumb_height:height,
        width - thumb_width:width,
    ] = thumb

    return vis


def main():
    store = FrameStore()
    stop = threading.Event()

    worker = threading.Thread(
        target=receive_frames,
        args=(store, stop),
        daemon=True,
    )

    server = start_mjpeg_server(
        store.get_view,
        port=8002,
        fps=5,
    )

    worker.start()

    print("빨간 테이프 경계 인식 시작", flush=True)
    print("확인 주소: http://<Pi-A-IP>:8002/", flush=True)
    print("종료: Ctrl+C", flush=True)

    previous_version = -1
    last_log = 0.0

    try:
        while True:
            started = time.monotonic()
            frame, version = store.get_raw()

            if frame is not None and version != previous_version:
                previous_version = version

                line, red_mask = detect_red_line(frame)
                view = draw_result(frame, line, red_mask)
                store.set_view(view)

                if started - last_log >= 1:
                    message = (
                        "빨간 경계 검출 성공"
                        if line is not None
                        else "빨간 경계를 찾지 못함"
                    )
                    print(message, flush=True)
                    last_log = started

            stop.wait(
                max(0, 1 / DETECT_FPS - (time.monotonic() - started))
            )

    except KeyboardInterrupt:
        print("\n종료합니다.", flush=True)

    finally:
        stop.set()
        server.shutdown()
        server.server_close()
        worker.join(timeout=4)


if __name__ == "__main__":
    main()