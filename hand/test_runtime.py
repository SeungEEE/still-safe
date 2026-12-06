"""장비·브로커 없이 경계 상태와 통신 계약을 검증한다.

레포 루트에서 python3 -m unittest hand.test_runtime 로 실행한다.
Pi 전용 모듈은 이 테스트에서만 대체하며 실제 GPIO·MQTT에 접근하지 않는다.
"""

import importlib.util
from collections import deque
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from common import messages, mjpeg
from hand import imx500_tape_integrated_320 as pipeline
from hand import tape_zones as zones


def load_isolated(name, path, replacements):
    """플랫폼 의존성을 테스트 모듈 안에서만 대체한다."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, replacements):
        spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parents[1]
mount_control = load_isolated(
    "test_mount_control", ROOT / "hand/camera_tilt.py",
    {name: Mock() for name in ("rpi_hardware_pwm", "termios", "tty")},
)
mqtt_stub = types.ModuleType("paho.mqtt.client")
mqtt_stub.CallbackAPIVersion = types.SimpleNamespace(VERSION2=2)
mqtt_stub.MQTT_ERR_SUCCESS = 0
mqtt_stub.Client = Mock()
paho_stub = types.ModuleType("paho")
paho_stub.__path__ = []
mqtt_package = types.ModuleType("paho.mqtt")
mqtt_package.__path__ = []
mqtt_package.client = mqtt_stub
paho_stub.mqtt = mqtt_package
mqtt_runtime = load_isolated(
    "test_mqtt_runtime", ROOT / "hand/hand_mqtt_runtime.py",
    {"paho": paho_stub, "paho.mqtt": mqtt_package, "paho.mqtt.client": mqtt_stub},
)


class ZoneTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((240, 320, 3), dtype=np.uint8)
        self.lines = ((40., 100., 280., 100.), (40., 125., 280., 125.))
        self.detector = Mock(return_value=self.lines)
        self.tracker = zones.TapeZoneTracker(self.detector)
        self.stationary = zones.Motion("stationary", (61.5, 135.))

    def calibrate(self):
        for index in range(5):
            self.tracker.update(self.frame, self.stationary, index * 0.2)

    def test_five_confirmations_and_occlusion(self):
        for index in range(4):
            self.tracker.update(self.frame, self.stationary, index * 0.2)
            self.assertFalse(self.tracker.available)
        self.tracker.update(self.frame, self.stationary, 0.8)
        self.assertTrue(self.tracker.locked)
        danger = self.tracker.danger.copy()
        self.detector.return_value = (None, None)
        self.tracker.update(self.frame, self.stationary, 1.0)
        self.assertEqual(self.detector.call_count, 5)
        np.testing.assert_array_equal(self.tracker.danger, danger)

    def test_moving_updates_every_frame_and_same_position_stop_locks(self):
        moving = zones.Motion("moving", self.stationary.position)
        self.tracker.update(self.frame, moving, 0.0)
        self.tracker.update(self.frame, moving, 0.01)
        self.assertEqual(self.detector.call_count, 2)
        self.assertTrue(self.tracker.available)
        self.assertFalse(self.tracker.locked)
        self.detector.return_value = (None, None)
        self.tracker.update(self.frame, self.stationary, 0.02)
        self.assertTrue(self.tracker.locked)
        self.assertEqual(self.detector.call_count, 2)

    def test_rate_limit_invalid_detection_and_jitter_restart(self):
        self.tracker.update(self.frame, self.stationary, 0.0)
        self.tracker.update(self.frame, self.stationary, 0.1)
        self.assertEqual(self.detector.call_count, 1)
        self.detector.return_value = (None, None)
        self.tracker.update(self.frame, self.stationary, 0.2)
        self.assertEqual(self.tracker.samples, [])
        self.detector.return_value = self.lines
        self.tracker.update(self.frame, self.stationary, 0.4)
        self.detector.return_value = ((40., 120., 280., 120.), (40., 145., 280., 145.))
        self.tracker.update(self.frame, self.stationary, 0.6)
        self.assertEqual(len(self.tracker.samples), 1)

    def test_stop_requires_five_when_moving_boundary_cannot_be_kept(self):
        scenarios = ("different_position", "missing_boundary", "shape_change", "source_gap")
        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                self.tracker = zones.TapeZoneTracker(self.detector)
                self.detector.return_value = (
                    (None, None) if scenario == "missing_boundary" else self.lines
                )
                moving_position = ((62., 135.) if scenario == "different_position"
                                   else self.stationary.position)
                self.tracker.update(self.frame, zones.Motion("moving", moving_position), 0.)
                self.detector.return_value = self.lines
                frame = self.frame[:200] if scenario == "shape_change" else self.frame
                stopped_at = 3. if scenario == "source_gap" else 0.2
                for index in range(5):
                    self.tracker.update(frame, self.stationary, stopped_at + index * 0.2)
                    self.assertEqual(self.tracker.locked, index == 4)
                    self.assertEqual(self.tracker.available, index == 4)

    def test_invalid_detection_and_jitter_require_five_new_samples(self):
        for interruption in ("missing", "jitter"):
            with self.subTest(interruption=interruption):
                self.tracker = zones.TapeZoneTracker(self.detector)
                self.detector.return_value = self.lines
                for index in range(4):
                    self.tracker.update(self.frame, self.stationary, index * 0.2)
                shifted = ((40., 120., 280., 120.), (40., 145., 280., 145.))
                self.detector.return_value = (None, None) if interruption == "missing" else shifted
                self.tracker.update(self.frame, self.stationary, 0.8)
                self.assertFalse(self.tracker.available)
                self.assertEqual(len(self.tracker.samples), 0 if interruption == "missing" else 1)
                self.detector.return_value = self.lines if interruption == "missing" else shifted
                # 흔들림 표본은 새 확인의 첫 번째, 검출 실패는 0회부터 다시 시작한다.
                remaining = 5 if interruption == "missing" else 4
                for index in range(remaining):
                    self.tracker.update(self.frame, self.stationary, 1.0 + index * 0.2)
                    self.assertEqual(self.tracker.locked, index == remaining - 1)

    def test_position_shape_source_gap_and_motor_loss_invalidate(self):
        scenarios = [
            (self.frame, zones.Motion("stationary", (62., 135.)), 1.0),
            (self.frame[:120], self.stationary, 1.0),
            (self.frame, self.stationary, 3.0),
            (self.frame, zones.Motion(), 1.0),
        ]
        for frame, motion, now in scenarios:
            with self.subTest(motion=motion, shape=frame.shape, now=now):
                self.tracker = zones.TapeZoneTracker(self.detector)
                self.calibrate()
                self.tracker.update(frame, motion, now)
                self.assertFalse(self.tracker.locked)
                self.assertFalse(self.tracker.available)

    def test_classification_priority_and_end_margin(self):
        self.calibrate()
        mask = np.zeros(self.frame.shape[:2], dtype=bool)
        self.assertEqual(self.tracker.classify(mask), ("none", 0, 0))
        mask[200, 160] = True
        self.assertEqual(self.tracker.classify(mask), ("visible", 0, 0))
        mask[125, 160] = True
        self.assertEqual(self.tracker.classify(mask), ("middle", 0, 1))
        mask[100, 32] = True  # 320px 기준 끝점 여유 8px, 빨간선 자체는 위험이다.
        self.assertEqual(self.tracker.classify(mask), ("inner", 1, 1))
        self.assertFalse(self.tracker.danger[100, 31])
        self.tracker.invalidate()
        self.assertIsNone(self.tracker.classify(mask))

    def test_synthetic_tape_and_motion_file(self):
        cv2.line(self.frame, (40, 100), (280, 100), (0, 0, 255), 5)
        lines = zones.detect_tapes(self.frame)
        self.assertTrue(zones.valid_lines(lines, self.frame.shape[:2]))
        self.assertAlmostEqual(lines[1][1] - lines[0][1], 25.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "motion.json"
            data = {"timestamp": 100., "state": "moving", "angles": {"pan": 61.5, "tilt": 135.}}
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(zones.read_motion(path, now=100.5).state, "moving")
            self.assertEqual(zones.read_motion(path, now=102.), zones.Motion())
            self.assertEqual(zones.read_motion(path, now=99.), zones.Motion())
            path.write_text("{", encoding="utf-8")
            self.assertEqual(zones.read_motion(path), zones.Motion())


class MountLimitTests(unittest.TestCase):
    def setUp(self):
        pwm = patch.object(mount_control, "HardwarePWM", side_effect=lambda **_: Mock())
        pwm.start()
        self.addCleanup(pwm.stop)
        self.clock = 100.
        fake_time = types.SimpleNamespace(
            time=lambda: self.clock, monotonic=lambda: self.clock,
            sleep=self.advance,
        )
        timer = patch.object(mount_control, "time", fake_time)
        timer.start()
        self.addCleanup(timer.stop)

    def advance(self, delay):
        self.clock += delay

    def assert_pwm_within_limits(self, mount):
        for name, servo in mount.servo.items():
            low, high = mount_control.LIMITS[name]
            def duty(angle):
                return (mount_control.MIN_PULSE + (mount_control.MAX_PULSE
                        - mount_control.MIN_PULSE) * angle / 180.) * 5
            for output in (servo.pwm.start, servo.pwm.change_duty_cycle):
                for item in output.call_args_list:
                    self.assertGreaterEqual(item.args[0], duty(low) - 1e-9)
                    self.assertLessEqual(item.args[0], duty(high) + 1e-9)

    def test_direct_pwm_assignment_clamps_both_axes(self):
        self.assertEqual(mount_control.LIMITS, {"pan": (10, 170), "tilt": (20, 175)})
        for channel, name in ((0, "pan"), (1, "tilt")):
            servo = mount_control.HWServo(channel)
            for requested in (200., 176., 175., 20., -50.):
                servo.angle = requested
            fake_mount = types.SimpleNamespace(servo={name: servo})
            self.assert_pwm_within_limits(fake_mount)
        self.assertEqual(mount_control.clamp_angle("tilt", 200.), 175.)
        self.assertEqual(mount_control.clamp_angle("tilt", 175.1), 175.)

    def test_keyboard_and_web_mqtt_directions_reach_same_limits(self):
        directions = [mount_control.KEYMAP[key] for key in mount_control.KEYMAP]
        web = mount_control.WebControl.__new__(mount_control.WebControl)
        web.commands = deque()
        for x, y in ((-1, -1), (1, 1)):
            web._on_message(None, None, types.SimpleNamespace(
                retain=False, payload=json.dumps({"x": x, "y": y}).encode()))
            _, (_, x, y) = web.commands.popleft()
            directions.extend((("pan", -x), ("tilt", y)))
        for name, direction in directions:
            with self.subTest(name=name, direction=direction):
                mount = mount_control.Mount()
                mount.start(name, direction)
                for _ in range(250):
                    self.advance(mount_control.TICK)
                    mount.update()
                effective = mount_control.effective_direction(name, direction)
                self.assertAlmostEqual(mount.angle[name],
                                       mount_control.LIMITS[name][effective > 0])
                self.assert_pwm_within_limits(mount)

    def test_startup_and_home_clamp_targets_and_out_of_range_current_angle(self):
        with patch.object(mount_control, "CENTER_ANG", {"pan": 200., "tilt": 200.}):
            mount = mount_control.Mount()
            self.assertEqual(mount.angle, {"pan": 170, "tilt": 175})
            mount.angle = {"pan": -20., "tilt": 200.}
            mount.center(report_motion=False)
            self.assertEqual(mount.angle, {"pan": 170, "tilt": 175})
            self.assert_pwm_within_limits(mount)


class PipelineTests(unittest.TestCase):
    def test_main_initializes_real_jpeg_sources_before_result_loop(self):
        camera_module = types.ModuleType("picamera2")
        camera_module.Picamera2 = Mock()
        device_module = types.ModuleType("picamera2.devices")
        device_module.IMX500 = Mock()
        sender_module = types.ModuleType("hand.hand_mqtt_runtime")
        sender_module.HandMQTT = Mock()
        servers = [Mock(), Mock()]
        sources = []

        def start_server(source, *, port, fps):
            sources.append(source)
            # 아직 프레임이 없어도 실제 JPEG 콜백은 정상 호출되어야 한다.
            self.assertIsNone(source())
            return servers[len(sources) - 1]

        with patch.dict(sys.modules, {"picamera2": camera_module,
                                     "picamera2.devices": device_module,
                                     "hand.hand_mqtt_runtime": sender_module}), \
                patch.object(pipeline.threading, "Thread") as thread, \
                patch.object(pipeline, "PreviewWorker", wraps=pipeline.PreviewWorker) as preview_factory, \
                patch.object(pipeline.CameraWorker, "next_result", side_effect=KeyboardInterrupt) as next_result, \
                patch.object(pipeline, "start_mjpeg_server", side_effect=start_server) as start, \
                patch.object(pipeline.time, "sleep"), patch("builtins.print"):
            # main과 JPEG factory는 대체하지 않는다. 정의 누락은 NameError로 실패한다.
            pipeline.main()

        next_result.assert_called_once_with()
        self.assertEqual(preview_factory.call_args.kwargs, {"fps": 30})
        self.assertEqual(start.call_args_list,
                         [call(sources[0], port=8000, fps=30), call(sources[1], port=8001, fps=30)])
        camera = camera_module.Picamera2.return_value
        camera.create_preview_configuration.assert_called_once_with(
            main={"size": (640, 480), "format": "RGB888"},
            controls={"FrameRate": 30}, buffer_count=2,
        )
        self.assertEqual(thread.call_count, 2)  # 촬영·관제: 실제 스레드는 시작하지 않는다.
        self.assertTrue(all(item.kwargs["daemon"] for item in thread.call_args_list))
        self.assertEqual(thread.return_value.start.call_count, 2)
        self.assertEqual(thread.return_value.join.call_count, 2)
        for server in servers:
            server.shutdown.assert_called_once_with()
            server.server_close.assert_called_once_with()
        sender_module.HandMQTT.return_value.invalidate.assert_called_once_with()
        sender_module.HandMQTT.return_value.close.assert_called_once_with()
        camera.close.assert_called_once_with()

    def test_jpeg_source_encoding_and_timing(self):
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        getter = Mock(return_value=None)
        with patch.object(pipeline.time, "monotonic", side_effect=[0., 5., 10.]), \
                patch.object(pipeline.cv2, "imencode", wraps=cv2.imencode) as encode, \
                patch("builtins.print") as log:
            source = pipeline.make_jpeg_source(getter, "RAW")
            getter.assert_not_called()  # factory 생성 자체는 인코딩하지 않는다.
            self.assertIsNone(source())
            encode.assert_not_called()
            getter.return_value = frame
            for _ in range(2):
                jpeg = source()
                self.assertEqual(mjpeg._encode(jpeg), jpeg)
                decoded = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(decoded.shape[:2], (480, 640))
            self.assertEqual(encode.call_count, 2)  # bytes 전달 뒤 재인코딩 없음
            self.assertEqual(encode.call_args.args[2], [cv2.IMWRITE_JPEG_QUALITY, mjpeg.QUALITY])
            self.assertEqual(log.call_count, 2)
            for item in log.call_args_list:
                self.assertIn("[JPEG:RAW]", item.args[0])
                self.assertIn("측정=1회", item.args[0])  # 로그 이후 통계 초기화

        with patch.object(pipeline.cv2, "imencode", return_value=(False, None)):
            self.assertIsNone(pipeline.make_jpeg_source(getter, "VIEW")())

    def test_capture_copies_before_release(self):
        camera, device = Mock(), Mock()
        worker = pipeline.CameraWorker(camera, device)
        frame = np.ones((2, 2, 3), dtype=np.uint8)
        output = np.ones((2, 2))
        request = camera.capture_request.return_value
        request.make_array.return_value = frame
        device.get_outputs.return_value = [output]
        request.release.side_effect = worker.stop_event.set
        worker.run()
        request.release.assert_called_once_with()
        frame[:] = 0
        output[:] = 0
        self.assertTrue(worker.latest_frame.all())
        self.assertTrue(worker.packet[0][0].all())
        self.assertEqual(worker.version, 1)

    def test_capture_failure_releases_request(self):
        camera = Mock()
        worker = pipeline.CameraWorker(camera, Mock())
        camera.capture_request.return_value.make_array.side_effect = ValueError("capture")
        worker.run()
        camera.capture_request.return_value.release.assert_called_once_with()
        with self.assertRaises(RuntimeError):
            worker.next_result()

    def test_mask_filter_threshold_and_coordinates(self):
        boxes = np.array([[0., 0., 160., 160.]] * 4)
        boxes[3, 0] = np.nan
        outputs = (boxes, np.array([.5, .49, .9, .9]), np.array([0, 0, 1, 0]),
                   np.ones((4, 1)), np.ones((1, 8, 8)))
        mask, _, keep = pipeline.restore_hand_mask(outputs, (480, 640))
        np.testing.assert_array_equal(keep, [0])
        self.assertEqual(np.count_nonzero(mask), 240 * 320)
        self.assertTrue(mask[239, 319])
        self.assertFalse(mask[240, 320])
        outputs[1][:] = 0
        self.assertFalse(pipeline.restore_hand_mask(outputs, (480, 640))[0].any())

    def test_latest_result_error_and_close(self):
        worker = pipeline.CameraWorker(Mock(), Mock())
        worker.packet, worker.version = ("latest",), 2
        self.assertEqual(worker.next_result(), ("latest",))
        self.assertEqual(worker.consumed, 2)
        worker.error = ValueError("capture")
        with self.assertRaises(RuntimeError):
            worker.next_result()
        worker.thread = Mock()
        worker.close()
        worker.thread.join.assert_called_once_with(timeout=2)

    def test_preview_keeps_latest_snapshot(self):
        worker = pipeline.PreviewWorker(Mock(), fps=30)
        tracker = zones.TapeZoneTracker()
        worker.submit(None, None, None, None, tracker, None)
        tracker.mode = "changed"
        self.assertNotEqual(worker.pending[4].mode, tracker.mode)
        worker.submit("new", None, None, None, tracker, None)
        self.assertEqual(worker.pending[0], "new")
        self.assertAlmostEqual(worker.interval, 1 / 30)


class CommunicationTests(unittest.TestCase):
    def setUp(self):
        log_patch = patch("builtins.print")
        log_patch.start()
        self.addCleanup(log_patch.stop)
        self.client = Mock()
        self.client.publish.return_value.rc = 0
        mqtt_stub.Client.return_value = self.client
        with patch.object(mqtt_runtime.threading, "Thread"):
            self.sender = mqtt_runtime.HandMQTT()

    def tick(self, now):
        # 발행 루프를 한 번만 실행해 실제 대기·네트워크 없이 시점을 재현한다.
        with patch.object(self.sender.stop_event, "is_set", side_effect=[False, True]), \
                patch.object(self.sender.wake, "wait"), \
                patch.object(mqtt_runtime.time, "monotonic", return_value=now):
            self.sender._run()

    def test_connect_heartbeat_stale_reconnect_and_shutdown(self):
        self.client.will_set.assert_called_once_with("stillsafe/status/hand", "offline", qos=1, retain=True)
        self.client.connect_async.assert_called_once_with("192.168.10.10", 1883, keepalive=5)
        self.client.reconnect_delay_set.assert_called_once_with(min_delay=1, max_delay=5)
        self.sender._on_connect(self.client, None, None, 0, None)
        with patch.object(mqtt_runtime.time, "monotonic", return_value=10.), \
                patch.object(mqtt_runtime.time, "time", return_value=100.):
            self.sender.update("outer", 1, 0, 0)
        self.tick(10.)
        data_call = self.client.publish.call_args_list[-2]
        self.assertEqual(data_call.args[0], "stillsafe/hand")
        self.assertEqual(data_call.kwargs, {"qos": 0, "retain": False})
        payload = json.loads(data_call.args[1])
        self.assertEqual(payload, {"v": 1, "ts": 100., "zone": "visible",
                                  "signal": {"inner": False, "middle": False},
                                  "hands": 1, "danger_pixels": 0, "warning_pixels": 0, "seq": 0})
        count = self.client.publish.call_count
        self.tick(10.5)
        self.assertEqual(self.client.publish.call_count, count)
        self.tick(11.)
        self.assertEqual(self.sender.seq, 2)
        self.tick(12.)
        self.client.publish.assert_called_with("stillsafe/status/hand", "offline", qos=1, retain=True)
        self.sender._on_disconnect(self.client, None, None, 0, None)
        self.assertFalse(self.sender.connected.is_set())
        self.sender._on_connect(self.client, None, None, 0, None)
        self.assertIsNone(self.sender.last_zone)
        self.sender.close()
        self.client.publish.return_value.wait_for_publish.assert_called_once_with(timeout=2)
        self.client.disconnect.assert_called_once()
        self.client.loop_stop.assert_called_once()

    def test_changed_zone_failure_and_invalidation(self):
        self.sender.connected.set()
        with patch.object(mqtt_runtime.time, "monotonic", return_value=10.):
            self.sender.update("inner", 1, 3, 2)
        self.tick(10.)
        with patch.object(mqtt_runtime.time, "monotonic", return_value=10.1):
            self.sender.update("middle", 1, 0, 2)
        self.client.publish.return_value.rc = 1
        self.tick(10.1)
        self.assertEqual(self.sender.seq, 1)
        self.client.publish.return_value.rc = 0
        self.tick(10.2)
        self.assertEqual(self.sender.seq, 2)
        self.sender.invalidate()
        self.tick(10.3)
        self.assertFalse(self.sender.online)

    def test_common_schema_and_jpeg_contracts(self):
        payload = {"v": 1, "seq": 1, "ts": 1., "zone": "none",
                   "signal": {"inner": False, "middle": False}, "extra": 1}
        self.assertIsNone(messages.check(payload, messages.SCHEMA["stillsafe/hand"]))
        self.assertEqual(messages.check({**payload, "seq": True}, messages.SCHEMA["stillsafe/hand"]),
                         "seq 종류가 틀림: True")
        self.assertEqual(messages.check({**payload, "signal": {}}, messages.SCHEMA["stillsafe/hand"]),
                         "signal.inner 없음")
        self.assertIsNone(mjpeg._encode(None))
        self.assertEqual(mjpeg._encode(bytearray(b"jpeg")), b"jpeg")
        encoded = mjpeg._encode(np.zeros((120, 160, 3), dtype=np.uint8))
        decoded = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape[:2], (480, 640))

    def test_http_routes_and_multipart(self):
        # 기존 pump는 HTTP shutdown 후에도 남는다. 제품 종료 로직은 건드리지 않고
        # 실제 HTTP 검증만 자식 프로세스에 격리해 다른 테스트의 시간 대체와 분리한다.
        result = subprocess.run(
            [sys.executable, "-c", "from hand.test_runtime import CommunicationTests; "
             "CommunicationTests()._check_http_routes_and_multipart()"],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _check_http_routes_and_multipart(self):
        # 실제 루프백 HTTP만 사용하며, 외부 네트워크나 카메라에는 접근하지 않는다.
        http_server = mjpeg.start_mjpeg_server(lambda: b"test-jpeg", port=0, fps=30)
        connection = HTTPConnection("127.0.0.1", http_server.server_port, timeout=3)
        try:
            connection.request("GET", "/")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"/stream.mjpg", response.read())
            connection.request("GET", "/missing")
            response = connection.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
            connection.request("GET", "/stream.mjpg?t=1")
            response = connection.getresponse()
            self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "*")
            self.assertEqual(response.getheader("Content-Type"), "multipart/x-mixed-replace; boundary=FRAME")
            self.assertEqual(response.readline(), b"--FRAME\r\n")
            self.assertEqual(response.readline(), b"Content-Type: image/jpeg\r\n")
            self.assertEqual(response.readline(), b"Content-Length: 9\r\n")
            self.assertEqual(response.readline(), b"\r\n")
            self.assertEqual(response.read(9), b"test-jpeg")
            response.close()
        finally:
            connection.close()
            http_server.shutdown()
            http_server.server_close()

    def test_jpeg_pump_viewer_gate_shared_encoding_and_fps(self):
        hub = mjpeg._Hub()
        threads = []

        def thread_factory(*, target, daemon):
            self.assertTrue(daemon)
            threads.append(target)
            return Mock()

        # 시청자 0 → 2 → 1 → 0: 시청자 수와 무관하게 회차당 한 번만 압축한다.
        viewer_counts = iter([2, 1, 0])

        class EndPump(Exception):
            pass

        def advance(_delay):
            try:
                hub.viewers = next(viewer_counts)
            except StopIteration:
                raise EndPump

        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        getter = Mock(return_value=frame)
        source = pipeline.make_jpeg_source(getter, "VIEW")
        with patch.object(mjpeg, "_Hub", return_value=hub), \
                patch.object(mjpeg, "_Server") as server, \
                patch.object(mjpeg, "_make_handler", wraps=mjpeg._make_handler) as handler, \
                patch.object(mjpeg.threading, "Thread", side_effect=thread_factory), \
                patch.object(mjpeg.time, "time", return_value=0.), \
                patch.object(mjpeg.time, "sleep", side_effect=advance) as sleep, \
                patch.object(cv2, "imencode", wraps=cv2.imencode) as encode, \
                patch.object(hub, "publish", wraps=hub.publish) as publish:
            self.assertIs(mjpeg.start_mjpeg_server(source, port=8001, fps=30), server.return_value)
            self.assertEqual(len(threads), 2)  # HTTP 서버 + JPEG pump
            handler.assert_called_once_with(hub)
            with self.assertRaises(EndPump):
                threads[1]()
        self.assertEqual(getter.call_count, 2)
        self.assertEqual(encode.call_count, 2)
        self.assertEqual(publish.call_count, 2)
        self.assertIsInstance(hub.jpeg, bytes)
        self.assertEqual(sleep.call_args_list, [call(1 / 30)] * 4)

    def test_target_sources_compile(self):
        paths = ["hand/imx500_tape_integrated_320.py", "hand/camera_tilt.py",
                 "hand/tape_zones.py", "hand/hand_mqtt_runtime.py",
                 "common/messages.py", "common/mjpeg.py"]
        for relative_path in paths:
            with self.subTest(path=relative_path):
                compile((ROOT / relative_path).read_text(encoding="utf-8"), relative_path, "exec")

    def test_mount_direction_parser_and_home_reporting(self):
        for axis, inverted in (("pan", mount_control.PAN_INVERT), ("tilt", mount_control.TILT_INVERT)):
            for direction in (-1, 0, 1):
                self.assertEqual(mount_control.effective_direction(axis, direction),
                                 -direction if inverted else direction)
        self.assertEqual(mount_control.parse_web(b'{"x":-1,"y":1}'), ("move", -1, 1))
        self.assertIsNone(mount_control.parse_web(b'{"x":true,"y":0}'))
        self.assertIsNone(mount_control.parse_web(b'[]'))
        self.assertEqual(mount_control.parse_web(b'{"home":true}'), ("home",))
        mount = Mock()
        with patch.object(mount_control, "publish_motion") as report, \
                patch.object(mount_control.time, "monotonic", return_value=10.):
            self.assertEqual(mount_control.center_and_report(mount), 11.)
        mount.center.assert_called_once_with()
        self.assertEqual(report.call_count, 2)


if __name__ == "__main__":
    unittest.main()
