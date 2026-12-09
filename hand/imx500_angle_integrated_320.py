"""IMX500의 V5 손 분할 결과로 Pi A의 위험구역을 판정하고 영상을 제공한다.

기본 실행은 로컬 MQTT 시험이며, --operational로 Pi C에 관측을 보낸다.
카메라 수신, 판정, 관제 렌더링과 포트별 JPEG 압축은 최신 프레임을 공유한다.
"""
import argparse
import copy
import os
from pathlib import Path
import threading
import time

import cv2
import numpy as np

from common.mjpeg import (
    start_mjpeg_server,
    SIZE as MJPEG_SIZE,
    QUALITY as MJPEG_QUALITY,
)
from hand.runtime.angle_zone_runtime import (
    AngleDecisionRuntime, AngleZoneTracker, draw_zones,
)
from hand.runtime.angle_zones import AngleZones, DEFAULT_PATH, PANS, TILTS, correction_settings
from hand.tools.angle_zone_preview import MOTION_FILE, read_motion

SIZE = 320  # 정사각형 모델 입력의 한 변 길이(px)
CONF = 0.75  # 손 검출 신뢰도 하한(0~1, 경계값 포함)
MODEL = "/home/linux/models/imx500/v5_320/packaged/network.rpk"


class CameraWorker:
    """Picamera2 요청에서 영상과 IMX500 메타데이터 출력을 함께 읽는다.

    요청 해제 후에도 사용할 수 있도록 배열을 복사한다. 원본 스트림은
    모든 영상 요청을 사용하고, 판정은 출력이 포함된 최신 요청만 소비한다.
    """
    def __init__(self, camera, device, *, motion_file=None):
        self.camera = camera
        self.device = device
        self.motion_file = motion_file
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
            stat_start = time.monotonic()
            captured = 0
            with_output = 0

            while not self.stop_event.is_set():
                request = self.camera.capture_request()
                try:
                    received_at = time.monotonic() if self.motion_file is not None else None
                    # 추론 출력이 없어도 영상은 계속 갱신한다.
                    outputs = self.device.get_outputs(request.get_metadata())
                    if outputs is not None and received_at is not None:
                        motion = read_motion(self.motion_file)
                        motion_sampled_at = time.monotonic()
                    frame = request.make_array("main").copy()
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
                        if received_at is None:
                            self.packet = (outputs, frame, time.monotonic())
                        else:
                            # 전원 차단 MQTT 시험은 수신 직후의 지령각을 영상과 묶는다.
                            self.packet = (outputs, frame, received_at, motion, motion_sampled_at)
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
        """조건 변수로 새 버전을 기다리고, 수신 측 예외는 판정 측에 전달한다."""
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


def restore_hand_mask(outputs, shape, conf=CONF):
    """V5 출력 5개를 받아 원본 크기의 bool 마스크, 박스, 검출 인덱스를 반환한다.

    boxes는 (N, 4)의 모델 픽셀 xyxy, scores/classes는 (N,), coeffs는
    (N, K), proto는 (K, Hm, Wm)이다. 클래스 0과 신뢰도로 검출을 고른다.
    각 검출의 계수와 공통 프로토타입을 곱해 로짓 맵을 복원하고 320×320으로
    보간한다. 로짓 > 0이고 반열린 박스 [x1, x2)×[y1, y2) 안인 픽셀을 합친다.
    겹친 손의 픽셀은 한 번만 집계한다. shape은 원본 (높이, 너비)이며,
    모델 마스크를 축별로 최근접 확대해 원본 영상과 같은 좌표계에 놓는다.
    """
    boxes, scores, classes, coeffs, proto = outputs
    keep = np.flatnonzero(
        (scores >= conf) & (classes == 0) & np.isfinite(boxes).all(axis=1)
    )
    height, width = shape

    # 손이 없으면 마스크 복원·확대를 생략한다.
    if keep.size == 0:
        return np.zeros((height, width), dtype=bool), boxes, keep

    union_small = np.zeros((SIZE, SIZE), dtype=bool)
    yy, xx = np.ogrid[:SIZE, :SIZE]
    proto_flat = proto.reshape(proto.shape[0], -1)

    for detection_index in keep:
        logits = (coeffs[detection_index] @ proto_flat).reshape(proto.shape[1:])
        logits = cv2.resize(logits, (SIZE, SIZE))
        x1, y1, x2, y2 = np.clip(boxes[detection_index], 0, SIZE)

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


def preview_zone(tracker, motion, received_at, now):
    """유효한 자세·구역·추론의 교차 구역을 반환하며, 없으면 None을 반환한다."""
    if (motion.state not in ("stationary", "moving") or motion.reason
            or not tracker.zones.valid or tracker.candidate is None
            or not 0 <= now - received_at < AngleDecisionRuntime.SOURCE_TIMEOUT):
        return None
    return tracker.candidate[0]


def trial_motion_problem(motion):
    """시험에 쓰는 지령각 상태의 오류 사유 또는 None을 반환한다."""
    if motion.reason:
        return motion.reason
    if motion.state not in ("moving", "stationary") or motion.angles is None:
        return "motion unavailable"
    pan, tilt = motion.angles
    if not (PANS[0] <= pan <= PANS[-1] and TILTS[0] <= tilt <= TILTS[-1]):
        return "angles outside calibration range"
    return None


def trial_publish_check(motion_file, settings):
    """시험 송신 직전 Motion과 보정 설정을 확인해 True 또는 오류 사유를 반환한다."""
    actual = read_motion(motion_file)
    if problem := trial_motion_problem(actual):
        return f"motion_invalid ({problem}) actual={actual!r}"
    actual_settings = correction_settings()
    if actual_settings != settings:
        return f"correction_changed expected={settings!r} actual={actual_settings!r}"
    return True


def draw_preview(frame, mask, boxes, keep, tracker, display_zone):
    """전달받은 스냅샷을 그려 판정과 표시가 같은 시점의 상태를 사용하게 한다."""
    vis = draw_zones(frame, tracker)
    height, width = frame.shape[:2]
    color = ((30, 30, 220) if display_zone == "inner" else
             (0, 165, 255) if display_zone == "middle" else
             (40, 150, 40) if display_zone is not None else (100, 100, 100))

    contours, _ = cv2.findContours(mask.astype(np.uint8),
                                   cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(vis, contours, -1, color, 1)
    # 박스는 모델 좌표에 남아 있어 x/y를 원본 너비/높이에 각각 맞춘다.
    for detection_index in keep:
        x1, y1, x2, y2 = np.clip(boxes[detection_index], 0, SIZE)
        p1 = (int(np.clip(round(x1 * width / SIZE), 0, width - 1)),
              int(np.clip(round(y1 * height / SIZE), 0, height - 1)))
        p2 = (int(np.clip(round(x2 * width / SIZE), 0, width - 1)),
              int(np.clip(round(y2 * height / SIZE), 0, height - 1)))
        cv2.rectangle(vis, p1, p2, color, 1)
    return _draw_status_banner(vis, display_zone, len(keep))


def _draw_status_banner(vis, zone, hand_count):
    """관측 불가와 현재 교차 상태를 구분하고 문구를 영상 너비에 맞춘다."""
    width = vis.shape[1]
    banner_color = (
        (0, 0, 230) if zone == "inner" else
        (0, 145, 255) if zone == "middle" else
        (0, 160, 0) if zone is not None else
        (100, 100, 100)
    )
    status = (
        "UNAVAILABLE" if zone is None else
        "DANGER" if zone == "inner" else
        "WARNING" if zone == "middle" else
        "NO HAZARD DETECTED"
    )

    text = f"{status} | Hands: {hand_count}"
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
    """최신 스냅샷만 지정 FPS 이하로 그린다. 기본 15, 통합 실행에서는 30이다."""
    def __init__(self, camera_worker, fps=15):
        self.camera_worker = camera_worker
        self.interval = 1.0 / fps
        self.condition = threading.Condition()
        self.stop_event = threading.Event()
        self.pending = None
        self.timings = []
        self.error = None
        self.has_viewers = lambda: True
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def submit(self, frame, mask, boxes, keep, tracker, display_zone):
        if not self.has_viewers():
            return
        # 제출한 배열은 이후 수정하지 않고 교체한다. 추적기 속성은 얕게 복사해
        # 판정 스레드의 상태 변경이 그리기 도중 섞이지 않게 한다.
        snapshot = copy.copy(tracker)
        with self.condition:
            self.pending = (frame, mask, boxes, keep, snapshot, display_zone)
            self.condition.notify()

    def run(self):
        next_draw = 0.0
        try:
            while not self.stop_event.is_set():
                with self.condition:
                    self.condition.wait_for(
                        lambda: self.pending is not None or self.stop_event.is_set())
                if self.stop_event.wait(max(0.0, next_draw - time.monotonic())):
                    break
                with self.condition:
                    if self.stop_event.is_set():
                        break
                    packet, self.pending = self.pending, None
                if not self.has_viewers():
                    continue
                draw_start = time.monotonic()
                started = time.perf_counter()
                self.camera_worker.set_view(draw_preview(*packet))
                duration = (time.perf_counter() - started) * 1000
                with self.condition:
                    self.timings.append(duration)
                    self.timings = self.timings[-300:]
                next_draw = draw_start + self.interval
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
    """MJPEG pump가 시청자 있을 때 호출하며, 압축 시간만 별도로 기록한다."""
    samples = []
    last_log = time.monotonic()
    last_frame = last_jpeg = None
    reused = 0
    lock = threading.Lock()

    def get_jpeg():
        # 포트별 JPEG 스레드와 다른 호출자가 캐시를 동시에 갱신하지 않게 한다.
        with lock:
            return encode_latest()

    def encode_latest():
        nonlocal last_log, last_frame, last_jpeg, reused

        frame = get_frame()
        if frame is None:
            return None

        now = time.monotonic()
        if now - last_log >= 5:
            elapsed = now - last_log
            print(f"[JPEG:{label}] encodeFPS={len(samples) / elapsed:.2f} "
                  f"reused={reused} mean={np.mean(samples) if samples else 0:.2f}ms "
                  f"P95={np.percentile(samples, 95) if samples else 0:.2f}ms",
                  flush=True)
            samples.clear()
            reused = 0
            last_log = now
        # 두 영상 스레드는 프레임을 새 배열로 교체한다. 객체 참조와 JPEG를
        # 함께 보관하면 같은 프레임 재압축과 재사용된 객체 ID 혼동을 피한다.
        if frame is last_frame:
            reused += 1
            return last_jpeg
        source_frame = frame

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
        last_frame, last_jpeg = source_frame, buffer.tobytes()
        return last_jpeg

    return get_jpeg


def confidence(value):
    """0~1의 유한한 신뢰도 값을 float로 반환한다."""
    value = float(value)
    if not np.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("confidence must be finite and between 0 and 1")
    return value


def report_threads(opencv_threads=None):
    """요청 시 OpenCV 스레드 수를 지정하고 OpenCV·BLAS 설정을 출력한다."""
    if opencv_threads is not None:
        if opencv_threads < 1:
            raise ValueError("opencv_threads must be >= 1")
        cv2.setNumThreads(opencv_threads)
    names = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
             "BLIS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
    print(f"[THREADS] OpenCV={cv2.getNumThreads()} env="
          f"{ {name: os.environ.get(name, 'unset') for name in names} }", flush=True)
    try:
        from threadpoolctl import threadpool_info
        print(f"[THREADS] pools={threadpool_info()}", flush=True)
    except ImportError:
        print("[THREADS] threadpoolctl unavailable; build configuration follows", flush=True)
        np.show_config()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="IMX500 V5 angle decisions: offline trial by default, explicit operation."
    )
    parser.add_argument("--calibration", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--motion-file", type=Path, default=MOTION_FILE)
    parser.add_argument("--conf", type=confidence, default=CONF,
                        help="손 탐지 신뢰도 (0~1, 기본값: %(default)s)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--test-mode", dest="test_mode", action="store_true",
                      help="offline trial (default); no real MQTT connection")
    mode.add_argument("--operational", dest="test_mode", action="store_false",
                      help="send current observations to Pi C; restart control belongs to Pi C/MCU")
    mode.add_argument("--isolated-mqtt-trial", action="store_true",
                      help="overlap trial via real MQTT; roller drive power MUST be physically isolated")
    parser.add_argument("--confirm-roller-power-isolated", action="store_true",
                        help="operator confirms physical roller drive power isolation for this trial")
    parser.set_defaults(test_mode=True)
    parser.add_argument("--opencv-threads", type=int, default=1,
                        help="OpenCV thread limit (default: 1)")
    parser.add_argument("--thread-info", action="store_true",
                        help="print thread configuration and exit without hardware")
    args = parser.parse_args(argv)
    if args.isolated_mqtt_trial != args.confirm_roller_power_isolated:
        parser.error("--isolated-mqtt-trial requires --confirm-roller-power-isolated (and vice versa)")
    return args


def main(*, calibration=DEFAULT_PATH, motion_file=MOTION_FILE, test_mode=True,
         conf=CONF, opencv_threads=1,
         thread_info=False, isolated_mqtt_trial=False,
         confirm_roller_power_isolated=False):
    """보정·상태 파일을 읽어 카메라, 판정, MQTT, MJPEG의 수명 주기를 관리한다."""
    if type(test_mode) is not bool:
        raise ValueError("test_mode must be a bool")
    if (type(isolated_mqtt_trial) is not bool
            or type(confirm_roller_power_isolated) is not bool
            or isolated_mqtt_trial != confirm_roller_power_isolated
            or (isolated_mqtt_trial and not test_mode)):
        raise ValueError("isolated MQTT trial requires test mode and explicit physical power isolation confirmation")
    conf = confidence(conf)
    report_threads(opencv_threads)
    if thread_info:
        return
    # 장비 전용 모듈은 실행할 때만 불러와 PC에서도 로직 검증이 가능하다.
    from picamera2 import Picamera2
    from picamera2.devices import IMX500
    from hand.runtime.hand_mqtt_runtime import HandMQTT

    sender = worker = preview = picam2 = None
    servers = []
    shutdown_reason = "shutdown"
    tracker = AngleZoneTracker(AngleZones(calibration))
    decisions = AngleDecisionRuntime()
    tracker.operational = not test_mode
    if isolated_mqtt_trial:
        print("[ISOLATED MQTT TRIAL] REAL Pi C connection; PHYSICALLY ISOLATED ROLLER POWER REQUIRED; "
              "overlap signals can permit Pi C START/UNLOCK; alignment UNVERIFIED", flush=True)
    print("[TEST] MQTT local only; overlap decisions enabled; NO CONTROL" if test_mode and not isolated_mqtt_trial else
          "[TRIAL] MQTT network enabled; overlap decisions; NOT FOR POWERED ROLLERS" if isolated_mqtt_trial else
          "[OPERATIONAL] Current hand observations to Pi C; restart authorization: Pi C/MCU",
          flush=True)
    try:
        # IMX500에 RPK를 지정하고 모듈의 카메라 번호로 Picamera2를 연다.
        imx500 = IMX500(MODEL)
        picam2 = Picamera2(imx500.camera_num)
        config = picam2.create_preview_configuration(
            main={"size": (640, 480), "format": "RGB888"},
            controls={"FrameRate": 30}, buffer_count=4,
        )
        picam2.configure(config)
        # 추론 ROI와 영상 crop을 같은 센서 영역(x, y, 너비, 높이)으로 맞춘다.
        full_sensor = (0, 0, 4056, 3040)
        imx500.set_inference_roi_abs(full_sensor)
        picam2.set_controls({"ScalerCrop": full_sensor})
        imx500.show_network_fw_progress_bar()
        picam2.start()
        print("준비 중 — 3초 후 시작합니다.", flush=True)
        time.sleep(3)
        sender = HandMQTT(test_mode=test_mode and not isolated_mqtt_trial,
                          **({"trace_validity": True} if isolated_mqtt_trial else {}))
        worker = CameraWorker(picam2, imx500,
                              motion_file=motion_file if isolated_mqtt_trial else None)
        worker.start()
        preview = PreviewWorker(worker, fps=30)
        preview.start()
        # 공용 MJPEG 서버는 같은 카메라의 원본과 관제 영상을 포트별로 내보낸다.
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
        preview.has_viewers = servers[-1].has_viewers
        print(f"[WORKERS] camera_tid={worker.thread.native_id} "
              f"preview_tid={preview.thread.native_id} "
              f"jpeg_raw_tid={servers[0].jpeg_thread.native_id} "
              f"jpeg_view_tid={servers[1].jpeg_thread.native_id}", flush=True)
        last_log = last_output = time.monotonic()
        last_frame = None
        perf_start = time.perf_counter()
        perf_post, perf_age = [], []
        cache_previous = (0, 0)
        motion_times, hand_times = {}, {}
        stage_times = {
            "각도 기반 구역 생성": [],
            "손 마스크 복원": [],
            "위험 판정": [],
            "MQTT 갱신 요청": [],
        }
        stage_times.update({"motion read": [], "geometry (cache miss)": [],
                            "decision mask (cache miss)": [], "overlap only": [],
                            "decision gate": [], "motion recheck": [],
                            "zone rebuild after recheck": []})
        while True:
            packet = worker.next_result()
            now = time.monotonic()
            if packet is None:
                # 1초 대기와 2초 추론 만료를 구분한다. MQTT 쪽도 관측 나이와
                # 송신 조건을 확인하고 이 대기에서 관측 시각을 연장하지 않는다.
                if test_mode and not isolated_mqtt_trial and now - last_output < decisions.SOURCE_TIMEOUT:
                    continue
                expired = now - last_output >= decisions.SOURCE_TIMEOUT
                if not expired:
                    waiting_motion = read_motion(motion_file)
                    if isolated_mqtt_trial:
                        waiting_problem = trial_motion_problem(waiting_motion)
                        if decisions.observation_valid and not waiting_problem:
                            continue
                    elif (waiting_motion.state == "stationary"
                          and not waiting_motion.reason
                          and (decisions.pose is None
                               or waiting_motion.angles == decisions.pose[0])):
                        continue
                if isolated_mqtt_trial:
                    if expired:
                        cause = "inference_wait_timeout"
                    elif waiting_problem:
                        cause = f"motion_invalid ({waiting_problem}) actual={waiting_motion!r}"
                    else:
                        cause = "no_valid_observation"
                    reason = f"inference_wait: {cause}"
                    print(f"[HAND] invalidated={reason} wait_ms={(now - last_output) * 1000:.1f}",
                          flush=True)
                    decisions.invalidate(reason)
                    sender.invalidate(reason=reason)
                else:
                    decisions.invalidate("INFERENCE INTERRUPTED")
                    sender.invalidate()
                if expired:
                    tracker.invalidate()
                if last_frame is not None:
                    empty = np.zeros(last_frame.shape[:2], dtype=bool)
                    preview.submit(last_frame, empty, np.empty((0, 4)), [], tracker, None)
                continue
            outputs, frame, received_at = packet[:3]
            last_output = received_at if isolated_mqtt_trial else now
            last_frame = frame
            started = time.perf_counter()

            if isolated_mqtt_trial:
                motion, motion_sampled_at = packet[3:]
            else:
                motion = read_motion(motion_file)
            if not test_mode and (motion.state != "stationary" or motion.reason):
                decisions.invalidate("MOTION UNAVAILABLE OR MOVING")
                if motion.state != "moving" or motion.reason:
                    sender.invalidate()
            motion_end = time.perf_counter()
            tracker.update(frame, motion, now)
            zone_timings = [(tracker.geometry_ms, tracker.mask_ms)]
            zone_end = time.perf_counter()

            mask, boxes, keep = restore_hand_mask(
                outputs, frame.shape[:2], conf=conf
            )
            mask_end = time.perf_counter()

            current_motion = read_motion(motion_file)
            motion_recheck_end = time.perf_counter()
            motion_changed = current_motion != motion
            if motion_changed and not isolated_mqtt_trial:
                # 새 지령각의 예상 구역을 표시한다. 운영 판정은 아래에서 무효화한다.
                tracker.update(frame, current_motion, now)
                zone_timings.append((tracker.geometry_ms, tracker.mask_ms))
                tracker.mode += " / MOTION CHANGED DURING POSTPROCESS"
            observation_motion = motion if isolated_mqtt_trial else current_motion
            recheck_zone_end = time.perf_counter()
            now = time.monotonic()
            if now - received_at >= decisions.SOURCE_TIMEOUT:
                tracker.invalidate("INFERENCE OUTPUT STALE")
            classify_started = time.perf_counter()
            tracker.classify(mask)
            overlap_end = time.perf_counter()
            trial_reason = None
            if isolated_mqtt_trial and (problem := trial_motion_problem(current_motion)):
                trial_reason = f"postprocess: motion_invalid ({problem}) actual={current_motion!r}"
                decisions.invalidate(trial_reason)
                result = None
            elif test_mode:
                # 두 시험 모드는 공통 교차·확정 조건을 사용한다.
                result = decisions.evaluate_trial(tracker, observation_motion,
                                                  received_at, now)
            elif motion_changed:
                decisions.invalidate("MOTION CHANGED DURING POSTPROCESS")
                # 최신 각도의 교차 결과는 이동 관측과 관제 표시에 사용한다.
                result = None
            else:
                result = decisions.evaluate(tracker, frame, current_motion,
                                            received_at, now)
                if tracker.zones.valid and current_motion.state == "stationary":
                    tracker.mode += " / " + decisions.reason
            classify_end = time.perf_counter()

            moving_zone = (preview_zone(tracker, current_motion, received_at, now)
                           if current_motion.state == "moving" else None)
            if test_mode and result is not None:
                zone, danger_pixels, warning_pixels = result
                guard = ({"validity_check": lambda settings=tracker.applied_corrections:
                          trial_publish_check(motion_file, settings)} if isolated_mqtt_trial else {})
                sender.update(zone, len(keep), danger_pixels, warning_pixels,
                              signal=decisions.signal, observed_at=received_at, **guard)
            elif result is None and moving_zone is not None and not test_mode:
                zone, danger_pixels, warning_pixels = tracker.candidate
                sender.update(
                    zone, len(keep), danger_pixels, warning_pixels,
                    signal={"inner": True, "middle": warning_pixels > 0},
                    observed_at=received_at,
                    # 지령각과 실제 촬영 자세의 차이를 고려해 이동 중 정지를 유지한다.
                )
            elif result is None:
                if isolated_mqtt_trial:
                    if not 0 <= now - received_at < decisions.SOURCE_TIMEOUT:
                        detail = ("inference_timestamp_in_future" if now < received_at
                                  else "inference_output_stale")
                    elif trial_reason is not None:
                        detail = None
                    elif problem := trial_motion_problem(motion):
                        detail = f"motion_invalid ({problem}) frame_motion={motion!r}"
                    elif not tracker.zones.valid or tracker.candidate is None:
                        detail = f"zone_or_mask_invalid ({tracker.mode})"
                    else:
                        detail = None
                    if trial_reason is None:
                        trial_reason = f"postprocess: {detail or decisions.reason}"
                    elif detail:
                        trial_reason += f"; {detail}"
                    sender.invalidate(reason=trial_reason)
                else:
                    sender.invalidate()
            else:
                zone, danger_pixels, warning_pixels = result
                sender.update(
                    zone, len(keep), danger_pixels, warning_pixels,
                    signal=decisions.signal, observed_at=received_at,
                    validity_check=lambda expected=current_motion: (
                        read_motion(motion_file) == expected
                        and expected.state == "stationary"
                    ),
                )
            post_end = time.perf_counter()

            stage_times["overlap only"].append((overlap_end - classify_started) * 1000)
            stage_times["decision gate"].append((classify_end - overlap_end) * 1000)
            stage_times["motion recheck"].append((motion_recheck_end - mask_end) * 1000)
            if motion_changed and not isolated_mqtt_trial:
                stage_times["zone rebuild after recheck"].append(
                    (recheck_zone_end - motion_recheck_end) * 1000)
            stage_times["motion read"].append(
                (motion_end - started + motion_recheck_end - mask_end) * 1000)
            for geometry_ms, mask_ms in zone_timings:
                for name, value in (("geometry (cache miss)", geometry_ms),
                                    ("decision mask (cache miss)", mask_ms)):
                    if value is not None:
                        stage_times[name].append(value)
            stage_times["각도 기반 구역 생성"].append(
                (zone_end - started) * 1000
            )
            stage_times["손 마스크 복원"].append(
                (mask_end - zone_end) * 1000
            )
            stage_times["위험 판정"].append(
                (classify_end - classify_started) * 1000
            )
            stage_times["MQTT 갱신 요청"].append(
                (post_end - classify_end) * 1000
            )
            # 관제는 교차 구역을 표시한다. MQTT 정지 신호는 별도로 결정한다.
            display_zone = (decisions.observation[0]
                            if decisions.observation_valid else
                            None if test_mode else moving_zone)
            preview.submit(frame, mask, boxes, keep, tracker, display_zone)
            ended = time.perf_counter()
            perf_post.append((post_end - started) * 1000)
            perf_age.append((time.monotonic() - received_at) * 1000)
            motion_label = "changed" if motion_changed else current_motion.state
            motion_times.setdefault(motion_label, []).append((post_end - started) * 1000)
            hand_times.setdefault((motion_label, len(keep)), []).append(
                (mask_end - zone_end) * 1000)
            state = (tracker.mode, None if result is None else result[0])
            if test_mode or state != previous or now - last_log >= 1:
                trace = f" | invalidated={trial_reason}" if trial_reason else ""
                if isolated_mqtt_trial:
                    trace += (f" | motion_timestamp={motion.timestamp}"
                              f" | motion_sample_ms={(motion_sampled_at - received_at) * 1000:.1f}"
                              f" | live_motion={current_motion.state} | live_angles={current_motion.angles}")
                print(f"[HAND] {tracker.mode} | result={result} | signal={decisions.signal} | candidate={tracker.candidate} | hands={len(keep)} | observation_valid={decisions.observation_valid} | mqtt_connected={sender.connected.is_set()} | local_trial={test_mode and not isolated_mqtt_trial} | isolated_mqtt_trial={isolated_mqtt_trial} | motion={observation_motion.state} | angles={observation_motion.angles} | motion_changed={motion_changed} | received_at={received_at:.6f} | age_ms={(now - received_at) * 1000:.1f}{trace}",
                      flush=True)
                previous, last_log = state, now
            elapsed = ended - perf_start
            if elapsed >= 5:
                draw_times = preview.take_timings()
                draw_mean = float(np.mean(draw_times)) if draw_times else 0.0
                print(
                    f"[PERF] 판정FPS={len(perf_post) / elapsed:.2f} | "
                    f"각도·후처리·판정 평균={np.mean(perf_post):.2f}ms "
                    f"P95={np.percentile(perf_post, 95):.2f}ms | "
                    f"관제화면 생성 평균={draw_mean:.2f}ms | "
                    f"수신→판정제출 P95={np.percentile(perf_age, 95):.2f}ms",
                    flush=True,
                )
                total = tracker.cache_hits + tracker.cache_misses
                hits = tracker.cache_hits - cache_previous[0]
                misses = tracker.cache_misses - cache_previous[1]
                print(f"[CACHE] cumulative hits={tracker.cache_hits} misses={tracker.cache_misses} "
                      f"rate={tracker.cache_hits / max(1, total):.1%} | "
                      f"window hits={hits} misses={misses} rate={hits / max(1, hits + misses):.1%}",
                      flush=True)
                cache_previous = tracker.cache_hits, tracker.cache_misses
                print(f"[PREVIEW] generatedFPS={len(draw_times) / elapsed:.2f} "
                      f"viewers={bool(preview.has_viewers())}", flush=True)
                for state_name, samples in motion_times.items():
                    print(f"[MOTION] {state_name} n={len(samples)} "
                          f"post_mean={np.mean(samples):.2f}ms "
                          f"post_P95={np.percentile(samples, 95):.2f}ms", flush=True)
                for (state_name, count), samples in hand_times.items():
                    print(f"[HANDS] {state_name} hands={count} n={len(samples)} "
                          f"restore_mean={np.mean(samples):.2f}ms "
                          f"restore_P95={np.percentile(samples, 95):.2f}ms", flush=True)
                motion_times.clear()
                hand_times.clear()
                if draw_times:
                    print(f"[STAGE] preview | mean={np.mean(draw_times):.2f}ms "
                          f"P95={np.percentile(draw_times, 95):.2f}ms", flush=True)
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
    except Exception as exc:
        if isolated_mqtt_trial:
            shutdown_reason = f"pipeline_exception ({exc!r})"
            print(f"[HAND] invalidated={shutdown_reason}", flush=True)
        raise
    finally:
        # MQTT 관측을 무효화하고 종료 상태를 보낸 뒤 HTTP·작업 스레드·카메라를 닫는다.
        if sender is not None:
            if isolated_mqtt_trial:
                sender.invalidate(reason=shutdown_reason)
            else:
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
    main(**vars(parse_args()))

