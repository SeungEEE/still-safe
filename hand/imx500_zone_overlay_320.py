import time
from hand.hand_mqtt_runtime import HandMQTT
import cv2
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500


import threading
from common.mjpeg import start_mjpeg_server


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
            return self.view_frame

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
    result = frame.copy()
    height, width = result.shape[:2]

    result[mask] = (
        result[mask] * 0.55 + np.array([0, 255, 0]) * 0.45
    ).astype(np.uint8)

    for i in keep:
        x1, y1, x2, y2 = np.clip(boxes[i], 0, SIZE)
        p1 = (int(x1 * width / SIZE), int(y1 * height / SIZE))
        p2 = (int(x2 * width / SIZE), int(y2 * height / SIZE))
        cv2.rectangle(result, p1, p2, (0, 255, 0), 1)
        cv2.putText(
            result, f"hand {scores[i]:.2f}",
            (p1[0], max(15, p1[1] - 5)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 1,
        )

    for rect, color in (
        (WARNING, (0, 255, 255)),
        (DANGER, (0, 0, 255)),
    ):
        x1, y1, x2, y2 = rect
        cv2.rectangle(result, (x1, y1), (x2 - 1, y2 - 1), color, 2)

    # OpenCV 기본 글꼴은 한글을 지원하지 않아 영상 안에는 영문 표기
    cv2.rectangle(result, (0, height - 58), (width, height), (0, 0, 0), -1)
    cv2.putText(
        result, f"zone: {zone} | candidates: {len(keep)}",
        (10, height - 34),
        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1,
    )
    cv2.putText(
        result, f"danger pixels: {danger_pixels} | warning: {warning_pixels}",
        (10, height - 12),
        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1,
    )

    return result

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
}

imx500 = IMX500(MODEL)
picam2 = Picamera2(imx500.camera_num)
yy, xx = np.ogrid[:SIZE, :SIZE]


def overlap_pixels(mask, rect):
    x1, y1, x2, y2 = rect
    return int(np.count_nonzero(mask[y1:y2, x1:x2]))


sender = None
camera_worker = None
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
    web_server = start_mjpeg_server(
        camera_worker.get_view, port=8000, fps=30
    )
    print("웹 영상: http://<Pi-A-IP>:8000/", flush=True)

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

        danger_pixels = overlap_pixels(union_mask, DANGER)
        warning_pixels = overlap_pixels(union_mask, WARNING)

        if danger_pixels > 0:
            zone = "inner"
        elif warning_pixels > 0:
            zone = "middle"
        elif union_mask.any():
            zone = "visible"
        else:
            zone = "none"

        sender.update(
            zone, len(keep), danger_pixels, warning_pixels
        )
        view = draw_preview(
            frame, union_mask, boxes, keep, scores, zone,
            danger_pixels, warning_pixels,
        )
        camera_worker.set_view(view)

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
