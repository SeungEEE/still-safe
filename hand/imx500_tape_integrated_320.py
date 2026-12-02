import time
from hand.hand_mqtt_runtime import HandMQTT
import cv2
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500
from hand.tape_zone_preview import detect_tapes, line_y_at
from hand.tape_zone_preview import read_motion


import threading
from common.mjpeg import start_mjpeg_server
# ArUco 검출기: 프로그램 시작 시 한 번만 생성
ARUCO_DICT = cv2.aruco.getPredefinedDictionary(
    cv2.aruco.DICT_4X4_50
)
ARUCO_PARAMS = cv2.aruco.DetectorParameters()
ARUCO_DETECTOR = cv2.aruco.ArucoDetector(
    ARUCO_DICT, ARUCO_PARAMS
)

class CameraWorker:
    def __init__(self, camera, device):
        self.camera = camera
        self.device = device
        self.condition = threading.Condition()
        self.stop_event = threading.Event()
        self.latest_frame = None
        self.view_frame = None
        self.packet = None
        self.version = 0
        self.consumed = 0
        self.error = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def run(self):
        try:
            while not self.stop_event.is_set():
                request = self.camera.capture_request()
                try:
                    # 추론 출력이 없어도 영상은 계속 갱신한다.
                    frame = request.make_array("main").copy()
                    outputs = self.device.get_outputs(request.get_metadata())
                    if outputs is not None:
                        outputs = [
                            np.array(output, copy=True) for output in outputs
                        ]
                finally:
                    request.release()

                with self.condition:
                    self.latest_frame = frame
                    if outputs is not None:
                        # 밀린 결과를 쌓지 않고 최신 결과만 보관한다.
                        self.packet = (outputs, frame)
                        self.version += 1
                    self.condition.notify_all()
        except Exception as error:
            with self.condition:
                self.error = error
                self.condition.notify_all()

    def get_frame(self):
        with self.condition:
            return self.latest_frame

    def get_view(self):
        with self.condition:
            return (
                self.view_frame
                if self.view_frame is not None
                else self.latest_frame
            )

    def set_view(self, frame):
        with self.condition:
            self.view_frame = frame

    def next_result(self):
        with self.condition:
            self.condition.wait_for(
                lambda: self.version != self.consumed
                or self.error is not None
                or self.stop_event.is_set(),
                timeout=1,
            )
            if self.error is not None:
                raise RuntimeError("카메라 수신 실패") from self.error
            if self.version == self.consumed:
                return None
            self.consumed = self.version
            return self.packet

    def close(self):
        self.stop_event.set()
        with self.condition:
            self.condition.notify_all()
        self.thread.join(timeout=2)

def draw_preview(frame, mask, boxes, keep, scores, zone,
                 danger_pixels, warning_pixels):
    """관제 화면: 슬림 상태 배너 + 구역 경계 + 손 마스크/위치."""
    vis = frame.copy()
    height, width = vis.shape[:2]
    # 마스크·구역을 그리기 전 원본 640×480 영상에서 검출
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    marker_corners, marker_ids, _ = (
        ([], None, [])
    )

    # 1. 상태별 배너: Pi B와 동일한 색상
    if zone == "inner":
        status = "DANGER"
        banner_bg = (30, 30, 220)
        hand_color = (30, 30, 230)
    elif zone == "middle":
        status = "WARNING"
        banner_bg = (0, 140, 255)
        hand_color = (0, 165, 255)
    elif zone == "unavailable":
        status = "BOUNDARIES UNAVAILABLE"
        banner_bg = (90, 90, 90)
        hand_color = (160, 160, 160)
    else:
        status = "SAFE"
        banner_bg = (40, 150, 40)
        hand_color = (60, 210, 60)

    banner_text = f"{status} | Hands: {len(keep)}"

    # 2. 손 영역: 연한 마스크 + 얇은 외곽선
    vis[mask] = (
        vis[mask] * 0.75
        + np.array(hand_color, dtype=np.float32) * 0.25
    ).astype(np.uint8)

    contours, _ = cv2.findContours(
        mask.astype(np.uint8),
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_SIMPLE,
    )
    cv2.drawContours(vis, contours, -1, hand_color, 1)

    # 3. 판정에 사용하는 테이프 경계 표시
    boundaries_valid = TAPE["masks"][0] is not None

    for line, color in zip(
        TAPE["lines"],
        ((0, 0, 255), (0, 255, 255)),
    ):
        if line is None:
            continue

        x1, y1, x2, y2 = line

        cv2.line(
            vis,
            (int(round(x1)), int(round(y1))),
            (int(round(x2)), int(round(y2))),
            color if boundaries_valid else (160, 160, 160),
            2,
        )

    # 고정·이동·확인 중 상태를 배너에 함께 표시
    if TAPE["locked"]:
        tape_status = "LOCKED"
    elif zone == "unavailable":
        tape_status = f"CHECKING {len(TAPE['samples'])}/5"
    else:
        tape_status = "MOVING"

    banner_text += f" | {tape_status}"

    # 4. 손 위치: 바운딩 박스만 표시
    for i in keep:
        x1, y1, x2, y2 = np.clip(boxes[i], 0, SIZE)
        p1 = (
            int(np.clip(round(x1 * width / SIZE), 0, width - 1)),
            int(np.clip(round(y1 * height / SIZE), 0, height - 1)),
        )
        p2 = (
            int(np.clip(round(x2 * width / SIZE), 0, width - 1)),
            int(np.clip(round(y2 * height / SIZE), 0, height - 1)),
        )
        cv2.rectangle(vis, p1, p2, hand_color, 2)

    # 5. 좌측 상단 슬림 배너: Pi B와 동일한 설정
    # 마지막에 그려 구역 경계선이 글자를 가리지 않게 한다.
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.65
    thickness = 2
    (tw, th), _ = cv2.getTextSize(
        banner_text, font, font_scale, thickness
    )
    pad_x, pad_y = 12, 8
    box_w, box_h = tw + pad_x * 2, th + pad_y * 2

    overlay = vis.copy()
    cv2.rectangle(
        overlay,
        (10, 10),
        (10 + box_w, 10 + box_h),
        banner_bg,
        -1,
    )
    cv2.addWeighted(overlay, 0.80, vis, 0.20, 0, vis)
    cv2.putText(
        vis,
        banner_text,
        (10 + pad_x, 10 + pad_y + th),
        font,
        font_scale,
        (255, 255, 255),
        thickness,
        cv2.LINE_AA,
    )
        # 임시 시험 구역: ID 0, 1, 2, 3이 모두 보일 때 표시
    marker_centers = {}
    if marker_ids is not None:
        for corners, marker_id in zip(
            marker_corners, marker_ids.flatten()
        ):
            marker_centers[int(marker_id)] = (
                corners.reshape(4, 2).mean(axis=0)
            )

    if all(i in marker_centers for i in (0, 1, 2, 3)):
        # 종이 기준: 왼쪽 위 → 오른쪽 위 → 오른쪽 아래 → 왼쪽 아래
        image_points = np.array(
            [marker_centers[i] for i in (0, 1, 2, 3)],
            dtype=np.float32,
        )
        reference_points = np.array(
            [[0, 0], [1, 0], [1, 1], [0, 1]],
            dtype=np.float32,
        )

        transform = cv2.getPerspectiveTransform(
            reference_points, image_points
        )

        # 마커 중심으로 둘러싸인 영역에서 안쪽에 시험 구역 설정
        test_points = np.array(
            [[[0.2, 0.2], [0.8, 0.2],
              [0.8, 0.8], [0.2, 0.8]]],
            dtype=np.float32,
        )
        projected = cv2.perspectiveTransform(
            test_points, transform
        )
        polygon = np.rint(projected[0]).astype(np.int32)

        cv2.polylines(
            vis, [polygon], True, (255, 0, 255), 2,
            cv2.LINE_AA,
        )
        cv2.putText(
            vis,
            "TEST ZONE",
            tuple(polygon[0]),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (255, 0, 255),
            2,
            cv2.LINE_AA,
        )
    # 모든 관제 표시를 그린 뒤 마커 테두리·ID 표시
    if marker_ids is not None:
        cv2.aruco.drawDetectedMarkers(
            vis, marker_corners, marker_ids
        )
        detected_ids = sorted(
            int(marker_id) for marker_id in marker_ids.flatten()
        )
        aruco_text = "ArUco IDs: " + ", ".join(
            str(marker_id) for marker_id in detected_ids
        )
    else:
        aruco_text = "ArUco IDs: none"

    # 하단에 현재 검출된 ID 표시
    cv2.putText(
        vis,
        aruco_text,
        (10, height - 15),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (0, 0, 0),
        3,
        cv2.LINE_AA,
    )
    cv2.putText(
        vis,
        aruco_text,
        (10, height - 15),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )

    return vis

MODEL = "/home/linux/stillsafe/models/v4_320/packaged/network.rpk"
SIZE = 320
CONF = 0.5
WARNING = (107, 0, 533, 120)
DANGER = (213, 0, 427, 60)

LABELS = {
    "none": "손 미검출",
    "visible": "구역 밖",
    "middle": "경고",
    "inner": "위험",
    "unavailable": "구역 확인 중",
}

imx500 = IMX500(MODEL)
picam2 = Picamera2(imx500.camera_num)
yy, xx = np.ogrid[:SIZE, :SIZE]


def overlap_pixels(mask, rect):
    x1, y1, x2, y2 = rect
    return int(np.count_nonzero(mask[y1:y2, x1:x2]))

def make_tape_zones(frame, red_line, yellow_line):
    if red_line is None or yellow_line is None:
        return None, None

    height, width = frame.shape[:2]

    # 수직선·잘못된 좌표 제외
    for line in (red_line, yellow_line):
        if not np.isfinite(line).all() or line[2] <= line[0]:
            return None, None

    # 빨간 선이 노란 선보다 위에 있는지 확인
    if not all(
        line_y_at(red_line, x) + 2 < line_y_at(yellow_line, x)
        for x in (0, width - 1)
    ):
        return None, None

    yy, xx = np.ogrid[:height, :width]

    danger = (
        (xx >= red_line[0])
        & (xx <= red_line[2])
        & (yy <= line_y_at(red_line, xx))
    )

    warning = (
        (xx >= yellow_line[0])
        & (xx <= yellow_line[2])
        & (yy <= line_y_at(yellow_line, xx))
        & ~danger
    )

    return danger, warning

TAPE = {
    "motion": None,
    "shape": None,
    "last_detect": float("-inf"),
    "last_update": None,
    "samples": [],
    "locked": False,
    "lines": (None, None),
    "masks": (None, None),
}


def update_tape_zones(frame):
    now = time.monotonic()
    motion = read_motion()  # (상태, 각도)
    state, position = motion
    shape = frame.shape[:2]

    # 모터 상태·각도·영상 크기 변경 또는 영상 중단 후 고정 해제
    source_gap = (
        TAPE["last_update"] is not None
        and now - TAPE["last_update"] > 2.0
    )

    if (
        motion != TAPE["motion"]
        or shape != TAPE["shape"]
        or source_gap
    ):
        TAPE["samples"].clear()
        TAPE["locked"] = False
        TAPE["masks"] = (None, None)
        TAPE["lines"] = (None, None)
        TAPE["last_detect"] = float("-inf")

    TAPE["motion"] = motion
    TAPE["shape"] = shape
    TAPE["last_update"] = now

    if state == "unavailable" or position is None:
        TAPE["masks"] = (None, None)
        return TAPE["masks"]

    # 고정 상태에서는 손이 테이프를 가려도 재검출하지 않는다.
    if TAPE["locked"]:
        return TAPE["masks"]

    # 테이프 검출은 초당 최대 5회
    if now - TAPE["last_detect"] < 0.2:
        return TAPE["masks"]

    TAPE["last_detect"] = now
    red, yellow, _, _ = detect_tapes(frame)
    danger, warning = make_tape_zones(frame, red, yellow)

    if danger is None:
        TAPE["samples"].clear()
        TAPE["masks"] = (None, None)
        return TAPE["masks"]

    TAPE["lines"] = (red, yellow)

    if state == "moving":
        TAPE["samples"].clear()
        TAPE["masks"] = (danger, warning)
        return TAPE["masks"]

    # 정지 후 안정적인 좌표가 연속 5회 나오는지 확인
    values = np.array([*red, *yellow], dtype=float)
    TAPE["samples"].append(values)

    tolerance = max(5.0, shape[1] * 0.02)
    if np.max(np.ptp(np.stack(TAPE["samples"]), axis=0)) > tolerance:
        TAPE["samples"] = [values]

    TAPE["masks"] = (None, None)

    if len(TAPE["samples"]) >= 5:
        median = np.median(np.stack(TAPE["samples"]), axis=0)
        red = tuple(median[:4])
        yellow = tuple(median[4:])
        masks = make_tape_zones(frame, red, yellow)

        if masks[0] is not None:
            TAPE["lines"] = (red, yellow)
            TAPE["masks"] = masks
            TAPE["locked"] = True
            print("[테이프] 연속 5회 확인 완료 → 구역 고정", flush=True)

        TAPE["samples"].clear()

    return TAPE["masks"]

sender = None
camera_worker = None
raw_server = None   # [추가] 8000번 원본 서버용 변수
web_server = None

try:
    sender = HandMQTT()
    config = picam2.create_preview_configuration(
        main={"size": (640, 480), "format": "RGB888"},
        controls={"FrameRate": 30},
        buffer_count=4,
    )
    picam2.configure(config)
    full_sensor = (0, 0, 4056, 3040)
    imx500.set_inference_roi_abs(full_sensor)
    picam2.set_controls({"ScalerCrop": full_sensor})

    imx500.show_network_fw_progress_bar()
    picam2.start()
    print("준비 중 — 3초 후 시작합니다.", flush=True)
    time.sleep(3)
    camera_worker = CameraWorker(picam2, imx500)
    camera_worker.start()

    # [추가] 8000번: 원본 영상 송출
    raw_server = start_mjpeg_server(
        camera_worker.get_frame, port=8000, fps=30
    )
    # [수정] 8001번: 마스킹 관제 영상 송출
    web_server = start_mjpeg_server(
        camera_worker.get_view, port=8001, fps=30
    )
    print("원본 영상: http://<Pi-A-IP>:8000/", flush=True)
    print("관제 영상: http://<Pi-A-IP>:8001/", flush=True)
    
    perf_start = time.perf_counter()
    perf_post = []
    perf_draw = []
    
    previous = None
    last_print = 0.0
    last_missing_print = 0.0
    first_output = True
    processed = 0

    print("MQTT 연속 판정을 시작합니다. 중단: Ctrl+C", flush=True)

    while True:
        packet = camera_worker.next_result()
        if packet is None:
            continue
        outputs, frame = packet

        if first_output:
            print("출력 크기:", [np.asarray(o).shape for o in outputs],
                  flush=True)
            first_output = False
        
        post_start = time.perf_counter()
        boxes, scores, classes, coeffs, proto = outputs
        keep = np.flatnonzero(
            (scores >= CONF)
            & (classes == 0)
            & np.isfinite(boxes).all(axis=1)
        )

        height, width = frame.shape[:2]
        union_mask = np.zeros((height, width), dtype=bool)
        proto_flat = proto.reshape(proto.shape[0], -1)

        for i in keep:
            logits = coeffs[i] @ proto_flat
            logits = logits.reshape(proto.shape[1:])
            logits = cv2.resize(logits, (SIZE, SIZE))

            x1, y1, x2, y2 = np.clip(boxes[i], 0, SIZE)
            mask = (
                (logits > 0)
                & (xx >= x1) & (xx < x2)
                & (yy >= y1) & (yy < y2)
            )
            mask = cv2.resize(
                mask.astype(np.uint8), (width, height),
                interpolation=cv2.INTER_NEAREST,
            )
            union_mask |= mask.astype(bool)

                danger_area, warning_area = update_tape_zones(frame)

        if danger_area is None:
            danger_pixels = 0
            warning_pixels = 0
            zone = "unavailable"
        else:
            danger_pixels = int(
                np.count_nonzero(union_mask & danger_area)
            )
            warning_pixels = int(
                np.count_nonzero(union_mask & warning_area)
            )

            if danger_pixels > 0:
                zone = "inner"
            elif warning_pixels > 0:
                zone = "middle"
            elif union_mask.any():
                zone = "visible"
            else:
                zone = "none"
            
        post_end = time.perf_counter()
        if zone == "unavailable":
            sender.invalidate()
        else:
            sender.update(
                zone, len(keep), danger_pixels, warning_pixels
            )
        draw_start = time.perf_counter()

        view = draw_preview(
            frame, union_mask, boxes, keep, scores, zone,
            danger_pixels, warning_pixels,
        )
        camera_worker.set_view(view)

        draw_end = time.perf_counter()

        perf_post.append((post_end - post_start) * 1000)
        perf_draw.append((draw_end - draw_start) * 1000)
        elapsed = draw_end - perf_start

        if elapsed >= 5:
            print(
                f"[PERF] 판정FPS={len(perf_post) / elapsed:.2f} | "
                f"후처리·판정 평균={np.mean(perf_post):.2f}ms "
                f"P95={np.percentile(perf_post, 95):.2f}ms | "
                f"관제화면 생성 평균={np.mean(perf_draw):.2f}ms",
                flush=True,
            )
            perf_post.clear()
            perf_draw.clear()
            perf_start = time.perf_counter()

        processed += 1
        now = time.monotonic()
        if zone != previous or now - last_print >= 1:
            print(
                f"판정={LABELS[zone]} ({zone}) | "
                f"손 후보={len(keep)} | "
                f"위험 픽셀={danger_pixels} | "
                f"경고 픽셀={warning_pixels}",
                flush=True,
            )
            previous = zone
            last_print = now

except KeyboardInterrupt:
    print("\n사용자가 중단했습니다.", flush=True)
finally:
    try:
        try:
            if raw_server is not None:
                raw_server.shutdown()
                raw_server.server_close()
            if web_server is not None:
                web_server.shutdown()
                web_server.server_close()
        finally:
            try:
                if camera_worker is not None:
                    camera_worker.close()
            finally:
                picam2.close()
    finally:
        if sender is not None:
            sender.close()

print("연속 판정 종료", flush=True)
