"""IMX500 손 마스크 + 모터 연동 테이프 구역 + MQTT + 원본/관제 스트림."""
import time
import threading
import copy

import cv2
import numpy as np

from common.mjpeg import (
    start_mjpeg_server,
    SIZE as MJPEG_SIZE,
    QUALITY as MJPEG_QUALITY,
)
from hand.tape_zones import TapeZoneTracker, read_motion, draw_zones

SIZE = 320
CONF = 0.5
MODEL = "/home/linux/models/imx500/v5_320/packaged/network.rpk"

class CameraWorker:
    def __init__(self, camera, device):
        self.camera = camera
        self.device = device
        self.condition = threading.Condition()
        self.stop_event = threading.Event()
        self.latest_frame = None
        self.latest_info = None
        self.view_frame = None
        self.packet = None
        self.version = 0
        self.frame_id = 0
        self.consumed = 0
        self.error = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def run(self):
        try:
            stat_start = time.monotonic()
            captured = 0
            with_output = 0

            while not self.stop_event.is_set():
                request = self.camera.capture_request()
                received_at = time.monotonic()
                received_wall = time.time()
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
                    self.frame_id += 1
                    self.latest_frame = frame
                    self.latest_info = (
                        self.frame_id,
                        received_at,
                        received_wall,
                    )

                    if outputs is not None:
                        # 영상과 추론 결과에 같은 프레임 정보를 연결한다.
                        self.packet = (
                            outputs,
                            frame,
                            received_at,
                            self.frame_id,
                            received_wall,
                        )
                        self.version += 1

                    self.condition.notify_all()

                # 정상 수신한 프레임마다 집계한다.
                captured += 1
                if outputs is not None:
                    with_output += 1

                stat_now = time.monotonic()
                elapsed = stat_now - stat_start
                if elapsed >= 5:
                    print(
                        f"[CAMERA] 수신FPS={captured / elapsed:.2f}"
                        f" | 출력포함FPS={with_output / elapsed:.2f}",
                        flush=True,
                    )
                    stat_start = stat_now
                    captured = 0
                    with_output = 0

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


def restore_hand_mask(outputs, shape):
    boxes, scores, classes, coeffs, proto = outputs
    keep = np.flatnonzero(
        (scores >= CONF) & (classes == 0) & np.isfinite(boxes).all(axis=1)
    )
    height, width = shape

    # 손이 없으면 마스크 복원·확대를 생략한다.
    if keep.size == 0:
        return np.zeros((height, width), dtype=bool), boxes, keep

    union_small = np.zeros((SIZE, SIZE), dtype=bool)
    yy, xx = np.ogrid[:SIZE, :SIZE]
    proto_flat = proto.reshape(proto.shape[0], -1)

    for i in keep:
        logits = (coeffs[i] @ proto_flat).reshape(proto.shape[1:])
        logits = cv2.resize(logits, (SIZE, SIZE))
        x1, y1, x2, y2 = np.clip(boxes[i], 0, SIZE)

        union_small |= (
            (logits > 0)
            & (xx >= x1) & (xx < x2)
            & (yy >= y1) & (yy < y2)
        )

    # 작은 마스크를 합친 뒤 영상 크기로 한 번만 확대한다.
    union_mask = cv2.resize(
        union_small.astype(np.uint8),
        (width, height),
        interpolation=cv2.INTER_NEAREST,
    ).astype(bool)

    return union_mask, boxes, keep


def draw_preview(frame, mask, boxes, keep, tracker, result):
    vis = draw_zones(frame, tracker)
    height, width = frame.shape[:2]
    zone = result[0] if result is not None else None
    color = ((30, 30, 220) if zone == "inner" else
             (0, 165, 255) if zone == "middle" else
             (40, 150, 40) if zone is not None else (100, 100, 100))
    
    contours, _ = cv2.findContours(mask.astype(np.uint8),
                                   cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(vis, contours, -1, color, 1)
    for i in keep:
        x1, y1, x2, y2 = np.clip(boxes[i], 0, SIZE)
        p1 = (int(np.clip(round(x1 * width / SIZE), 0, width - 1)),
              int(np.clip(round(y1 * height / SIZE), 0, height - 1)))
        p2 = (int(np.clip(round(x2 * width / SIZE), 0, width - 1)),
              int(np.clip(round(y2 * height / SIZE), 0, height - 1)))
        cv2.rectangle(vis, p1, p2, color, 1)
        # 상태에 따라 배너 색상 변경.
    banner_color = (
        (0, 0, 230) if zone == "inner" else
        (0, 145, 255) if zone == "middle" else
        (0, 160, 0) if zone is not None else
        (100, 100, 100)
    )
    status = (
        "BOUNDARIES UNAVAILABLE" if zone is None else
        "DANGER" if zone == "inner" else
        "WARNING" if zone == "middle" else
        "SAFE"
    )

    text = f"{status} | Hands: {len(keep)}"
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.65
    thickness = 2

    # 긴 상태 문구도 화면 안에 들어오도록 조정.
    while True:
        (text_width, text_height), baseline = cv2.getTextSize(
            text, font, font_scale, thickness,
        )
        if text_width + 20 <= width - 20 or font_scale <= 0.3:
            break
        font_scale -= 0.05

    x, y = 10, 10
    banner_width = text_width + 20
    banner_height = text_height + baseline + 14

    cv2.rectangle(
        vis,
        (x, y),
        (x + banner_width, y + banner_height),
        banner_color,
        -1,
    )

    cv2.putText(
        vis,
        text,
        (x + 10, y + 7 + text_height),
        font,
        font_scale,
        (255, 255, 255),
        thickness,
        cv2.LINE_AA,
    )
    return vis



class PreviewWorker:
    """Render only the latest immutable snapshot, at most 15 times per second."""
    def __init__(self, camera_worker, fps=15):
        self.camera_worker = camera_worker
        self.interval = 1.0 / fps
        self.condition = threading.Condition()
        self.stop_event = threading.Event()
        self.pending = None
        self.timings = []
        self.wait_timings = []
        self.error = None
        self.thread = threading.Thread(target=self.run, daemon=True)
    
    def take_wait_timings(self):
        """저장된 관제 대기 시간을 가져오고 비운다."""
        with self.condition:
            values = self.wait_timings
            self.wait_timings = []
            return values

    def start(self):
        self.thread.start()

    def submit(self, frame, mask, boxes, keep, tracker, result):
        # Arrays are replaced, never modified, after submission. Copy only
        # tracker attributes so the renderer never reads changing state.
        snapshot = copy.copy(tracker)
        with self.condition:
            self.pending = (
                (frame, mask, boxes, keep, snapshot, result),
                time.monotonic(),
            )
            self.condition.notify()

    def run(self):
        next_draw = 0.0
        try:
            while not self.stop_event.is_set():
                with self.condition:
                    self.condition.wait_for(
                        lambda: self.pending is not None
                        or self.stop_event.is_set()
                    )

                if self.stop_event.wait(
                    max(0.0, next_draw - time.monotonic())
                ):
                    break

                with self.condition:
                    if self.stop_event.is_set():
                        break
                    packet, submitted_at = self.pending
                    self.pending = None

                draw_started = time.monotonic()
                wait_ms = (draw_started - submitted_at) * 1000
                started = time.perf_counter()
                self.camera_worker.set_view(draw_preview(*packet))
                duration = (time.perf_counter() - started) * 1000

                with self.condition:
                    self.timings.append(duration)
                    self.timings = self.timings[-300:]
                    self.wait_timings.append(wait_ms)
                    self.wait_timings = self.wait_timings[-300:]

                next_draw = draw_started + self.interval

        except Exception as error:
            self.error = error

    def take_timings(self):
        if self.error is not None:
            raise RuntimeError("관제 화면 생성 실패") from self.error
        with self.condition:
            timings, self.timings = self.timings, []
        return timings

    def close(self):
        self.stop_event.set()
        with self.condition:
            self.condition.notify_all()
        self.thread.join(timeout=2)

def make_jpeg_source(get_frame, label):
    """시청자가 있을 때 JPEG를 만들고 압축 시간을 기록한다."""
    samples = []
    last_log = time.monotonic()

    def get_jpeg():
        nonlocal last_log

        frame = get_frame()
        if frame is None:
            return None

        if (frame.shape[1], frame.shape[0]) != MJPEG_SIZE:
            frame = cv2.resize(frame, MJPEG_SIZE)

        started = time.perf_counter()
        ok, buffer = cv2.imencode(
            ".jpg",
            frame,
            [cv2.IMWRITE_JPEG_QUALITY, MJPEG_QUALITY],
        )
        duration_ms = (time.perf_counter() - started) * 1000

        if not ok:
            return None

        samples.append(duration_ms)
        now = time.monotonic()

        if now - last_log >= 5:
            print(
                f"[JPEG:{label}] "
                f"압축 평균={np.mean(samples):.2f}ms | "
                f"P95={np.percentile(samples, 95):.2f}ms | "
                f"측정={len(samples)}회",
                flush=True,
            )
            samples.clear()
            last_log = now

        return buffer.tobytes()

    return get_jpeg

def main():
    # 장비 전용 모듈은 실행할 때만 불러와 PC에서도 로직 검증이 가능하다.
    from picamera2 import Picamera2
    from picamera2.devices import IMX500
    from hand.hand_mqtt_runtime import HandMQTT

    sender = worker = preview = picam2 = None
    servers = []
    tracker = TapeZoneTracker()
    try:
        imx500 = IMX500(MODEL)
        picam2 = Picamera2(imx500.camera_num)
        config = picam2.create_preview_configuration(
            main={"size": (640, 480), "format": "RGB888"},
            controls={"FrameRate": 30}, buffer_count=2,
        )
        picam2.configure(config)
        full_sensor = (0, 0, 4056, 3040)
        imx500.set_inference_roi_abs(full_sensor)
        picam2.set_controls({"ScalerCrop": full_sensor})
        imx500.show_network_fw_progress_bar()
        picam2.start()
        print("준비 중 — 3초 후 시작합니다.", flush=True)
        time.sleep(3)
        sender = HandMQTT()
        worker = CameraWorker(picam2, imx500)
        worker.start()
        preview = PreviewWorker(worker, fps=30)
        preview.start()
        raw_source = make_jpeg_source(worker.get_frame, "RAW")
        view_source = make_jpeg_source(worker.get_view, "VIEW")

        servers.append(
            start_mjpeg_server(raw_source, port=8000, fps=30)
        )
        servers.append(
            start_mjpeg_server(view_source, port=8001, fps=30)
        )

        print("원본: http://<Pi-A-IP>:8000/ | 관제: http://<Pi-A-IP>:8001/", flush=True)
        print("모터: 별도 터미널에서 python3 -m hand.camera_tilt", flush=True)
        previous = None
        last_log = last_output = time.monotonic()
        last_frame = None
        perf_start = time.perf_counter()
        perf_post, perf_age = [], []
        stage_times = {
            "테이프·모터상태": [],
            "손 마스크 복원": [],
            "위험 판정": [],
            "MQTT 갱신 요청": [],
        }
        while True:
            packet = worker.next_result()
            now = time.monotonic()
            if packet is None:
                if now - last_output > 2:
                    tracker.invalidate()
                    sender.invalidate()
                    if last_frame is not None:
                        empty = np.zeros(last_frame.shape[:2], dtype=bool)
                        preview.submit(
                            last_frame, empty, np.empty((0, 4)), [], tracker, None,
                        )
                continue
            last_output = now
            outputs, frame, received_at, frame_id, received_wall = packet
            last_frame = frame
            started = time.perf_counter()

            tracker.update(frame, read_motion(), now)
            tape_end = time.perf_counter()

            mask, boxes, keep = restore_hand_mask(
                outputs, frame.shape[:2]
            )
            mask_end = time.perf_counter()

            result = tracker.classify(mask)
            classify_end = time.perf_counter()

            if result is None:
                sender.invalidate()
            else:
                zone, danger_pixels, warning_pixels = result
                sender.update(
                    zone, len(keep), danger_pixels, warning_pixels
                )
            post_end = time.perf_counter()

            stage_times["테이프·모터상태"].append(
                (tape_end - started) * 1000
            )
            stage_times["손 마스크 복원"].append(
                (mask_end - tape_end) * 1000
            )
            stage_times["위험 판정"].append(
                (classify_end - mask_end) * 1000
            )
            stage_times["MQTT 갱신 요청"].append(
                (post_end - classify_end) * 1000
            )
            preview.submit(frame, mask, boxes, keep, tracker, result)
            ended = time.perf_counter()
            perf_post.append((post_end - started) * 1000)
            perf_age.append((time.monotonic() - received_at) * 1000)
            state = (tracker.mode, None if result is None else result[0])
            if state != previous or now - last_log >= 1:
                print(f"[HAND] {tracker.mode} | result={result} | hands={len(keep)}",
                      flush=True)
                previous, last_log = state, now
            elapsed = ended - perf_start
            if elapsed >= 5:
                draw_times = preview.take_timings()
                draw_mean = float(np.mean(draw_times)) if draw_times else 0.0
                wait_times = preview.take_wait_timings()
                if wait_times:
                    print(
                        f"[PREVIEW] 제출→생성시작 대기 "
                        f"평균={np.mean(wait_times):.2f}ms | "
                        f"P95={np.percentile(wait_times, 95):.2f}ms",
                        flush=True,
                    )
                print(
                    f"[PERF] 판정FPS={len(perf_post) / elapsed:.2f} | "
                    f"테이프·후처리·판정 평균={np.mean(perf_post):.2f}ms "
                    f"P95={np.percentile(perf_post, 95):.2f}ms | "
                    f"관제화면 생성 평균={draw_mean:.2f}ms | "
                    f"수신→판정제출 P95={np.percentile(perf_age, 95):.2f}ms",
                    flush=True,
                )
                for name, samples in stage_times.items():
                    if samples:
                        print(
                            f"[STAGE] {name}"
                            f" | 평균={np.mean(samples):.2f}ms"
                            f" | P95={np.percentile(samples, 95):.2f}ms",
                            flush=True,
                        )
                        samples.clear()
                perf_post.clear()
                perf_age.clear()
                perf_start = time.perf_counter()
    except KeyboardInterrupt:
        print("\\n사용자가 중단했습니다.", flush=True)
    finally:
        # 정리 과정에서도 기존 판정을 재전송하지 않는다.
        if sender is not None:
            sender.invalidate()
            sender.close()
        try:
            for server in servers:
                server.shutdown()
                server.server_close()
        finally:
            try:
                if preview is not None:
                    preview.close()
                if worker is not None:
                    worker.close()
            finally:
                if picam2 is not None:
                    picam2.close()


if __name__ == "__main__":
    main()

