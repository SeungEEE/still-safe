import time
import threading

import cv2
import numpy as np

from common.mjpeg import start_mjpeg_server
from hand.red_line_preview import FrameStore, receive_frames


DETECT_FPS = 5
DETECT_WIDTH = 320

MIN_LINE_LENGTH = 80
MAX_LINE_ANGLE = 60

KERNEL = np.ones((3, 3), dtype=np.uint8)


def find_line(mask, output_width, output_height):
    """색 마스크에서 길고 수평에 가까운 직선을 찾는다."""
    lines = cv2.HoughLinesP(
        mask,
        rho=1,
        theta=np.pi / 180,
        threshold=35,
        minLineLength=MIN_LINE_LENGTH,
        maxLineGap=20,
    )

    if lines is None:
        return None

    best = None
    best_length = 0.0

    for values in lines[:, 0]:
        x1, y1, x2, y2 = map(float, values)

        if x1 > x2:
            x1, y1, x2, y2 = x2, y2, x1, y1

        dx = x2 - x1
        dy = y2 - y1

        if dx <= 0:
            continue

        angle = abs(np.degrees(np.arctan2(dy, dx)))
        length = np.hypot(dx, dy)

        if angle <= MAX_LINE_ANGLE and length > best_length:
            best = (x1, y1, x2, y2)
            best_length = length

    if best is None:
        return None

    scale_x = output_width / mask.shape[1]
    scale_y = output_height / mask.shape[0]

    x1, y1, x2, y2 = best

    return (
        x1 * scale_x,
        y1 * scale_y,
        x2 * scale_x,
        y2 * scale_y,
    )


def detect_tapes(frame):
    height, width = frame.shape[:2]
    small_height = round(height * DETECT_WIDTH / width)

    small = cv2.resize(
        frame,
        (DETECT_WIDTH, small_height),
    )
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)

    # 빨간색: HSV 색상환 양끝의 두 범위를 합친다.
    red1 = cv2.inRange(
        hsv,
        np.array([0, 100, 70], dtype=np.uint8),
        np.array([10, 255, 255], dtype=np.uint8),
    )
    red2 = cv2.inRange(
        hsv,
        np.array([170, 100, 70], dtype=np.uint8),
        np.array([179, 255, 255], dtype=np.uint8),
    )
    red_mask = cv2.bitwise_or(red1, red2)

    # 노란색: 실제 테이프와 조명에 따라 조정할 수 있다.
    yellow_mask = cv2.inRange(
        hsv,
        np.array([18, 100, 80], dtype=np.uint8),
        np.array([38, 255, 255], dtype=np.uint8),
    )

    red_mask = cv2.morphologyEx(
        red_mask, cv2.MORPH_CLOSE, KERNEL,
    )
    yellow_mask = cv2.morphologyEx(
        yellow_mask, cv2.MORPH_CLOSE, KERNEL,
    )

    red_line = find_line(red_mask, width, height)
    yellow_line = find_line(yellow_mask, width, height)

    return red_line, yellow_line, red_mask, yellow_mask


def line_y_at(line, x):
    x1, y1, x2, y2 = line
    return y1 + (y2 - y1) * (x - x1) / (x2 - x1)


def draw_boundary(vis, line, color):
    if line is None:
        return

    height, width = vis.shape[:2]

    # 화면 양끝을 잇는 경계선으로 연장한다.
    p1 = (0, int(round(line_y_at(line, 0))))
    p2 = (
        width - 1,
        int(round(line_y_at(line, width - 1))),
    )

    # 화면 밖으로 나간 부분은 잘라서 그린다.
    visible, start, end = cv2.clipLine(
        (0, 0, width, height), p1, p2,
    )
    if visible:
        cv2.line(vis, start, end, color, 2)


def draw_result(frame, red_line, yellow_line,
                red_mask, yellow_mask):
    vis = frame.copy()
    height, width = vis.shape[:2]

    valid = False

    if red_line is None and yellow_line is None:
        status = "RED / YELLOW NOT FOUND"
    elif red_line is None:
        status = "RED NOT FOUND"
    elif yellow_line is None:
        status = "YELLOW NOT FOUND"
    else:
        # 롤러가 위쪽이므로 빨간 선이 노란 선 위에 있어야 한다.
        # 화면 양끝에서도 순서가 유지되는지 확인한다.
        valid = all(
            line_y_at(red_line, x) + 2
            < line_y_at(yellow_line, x)
            for x in (0, width - 1)
        )

        status = (
            "BOUNDARIES OK | ROLLER: ABOVE"
            if valid
            else "CHECK LINE ORDER / CROSSING"
        )

    if valid:
        yy, xx = np.ogrid[:height, :width]

        red_y = line_y_at(red_line, xx)
        yellow_y = line_y_at(yellow_line, xx)

        # 검출한 테이프 양끝의 x 좌표
        red_left, red_right = sorted((red_line[0], red_line[2]))
        yellow_left, yellow_right = sorted(
            (yellow_line[0], yellow_line[2])
        )

        # 테이프 길이 안쪽에서만 구역을 만든다.
        red_width = (xx >= red_left) & (xx <= red_right)
        yellow_width = (xx >= yellow_left) & (xx <= yellow_right)

        danger = red_width & (yy <= red_y)

        # 위험구역을 우선하고 나머지를 경고로 처리한다.
        warning = yellow_width & (yy <= yellow_y) & ~danger

        # 위험구역: 빨간 경계 위쪽
        vis[danger] = (
            vis[danger] * 0.75
            + np.array([0, 0, 255]) * 0.25
        ).astype(np.uint8)

        # 경고구역: 빨간 경계와 노란 경계 사이
        vis[warning] = (
            vis[warning] * 0.75
            + np.array([0, 255, 255]) * 0.25
        ).astype(np.uint8)

    # 경계가 하나라도 없거나 순서가 잘못되면 영역을 칠하지 않는다.
    draw_boundary(vis, red_line, (0, 0, 255))
    draw_boundary(vis, yellow_line, (0, 255, 255))

    cv2.rectangle(
        vis, (0, 0), (width, 38), (30, 30, 30), -1,
    )
    cv2.putText(
        vis,
        status,
        (10, 26),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (0, 255, 0) if valid else (0, 165, 255),
        2,
    )

    # 우측 아래: 검출된 색을 보여주는 작은 진단 화면
    debug = np.zeros(
        (*red_mask.shape, 3),
        dtype=np.uint8,
    )
    debug[red_mask > 0] = (0, 0, 255)
    debug[yellow_mask > 0] = (0, 255, 255)

    thumb_width = 160
    thumb_height = round(
        debug.shape[0] * thumb_width / debug.shape[1]
    )
    thumb = cv2.resize(
        debug, (thumb_width, thumb_height),
    )

    vis[
        height - thumb_height:height,
        width - thumb_width:width,
    ] = thumb

    return vis, status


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
        fps=DETECT_FPS,
    )

    worker.start()

    previous_version = -1
    last_received = time.monotonic()
    last_log = 0.0
    last_frame = None

    print("빨강·노랑 테이프 경계 시험 시작", flush=True)
    print("위험: 빨간 선 위쪽", flush=True)
    print("경고: 빨간 선과 노란 선 사이", flush=True)
    print("확인: http://<Pi-IP>:8002/", flush=True)
    print("종료: Ctrl+C", flush=True)

    try:
        while True:
            started = time.monotonic()
            frame, version = store.get_raw()

            if frame is not None and version != previous_version:
                previous_version = version
                last_received = started
                last_frame = frame

                detect_start = time.perf_counter()
                result = detect_tapes(frame)
                detect_ms = (
                    time.perf_counter() - detect_start
                ) * 1000

                view, status = draw_result(frame, *result)
                store.set_view(view)

                if started - last_log >= 1:
                    print(
                        f"[TAPE] {status} | "
                        f"검출 처리={detect_ms:.2f}ms",
                        flush=True,
                    )
                    last_log = started

            elif (
                last_frame is not None
                and started - last_received > 2
            ):
                # 수신 중단 시 과거 위험구역을 계속 표시하지 않는다.
                stale = last_frame.copy()
                cv2.rectangle(
                    stale,
                    (0, 0),
                    (stale.shape[1], 40),
                    (0, 0, 0),
                    -1,
                )
                cv2.putText(
                    stale,
                    "SOURCE STALE - BOUNDARIES UNAVAILABLE",
                    (10, 26),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    (0, 165, 255),
                    2,
                )
                store.set_view(stale)

            stop.wait(
                max(
                    0,
                    1 / DETECT_FPS
                    - (time.monotonic() - started),
                )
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