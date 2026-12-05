"""PC-only tests for the standalone preview and calibration pipeline."""
import contextlib
from copy import deepcopy
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from .calibrate import checkerboard, demo
from .fit import fit_mount
from .geometry import image_points, inverse, masks, overlap, predict, rigid, rotation, transform_points
from .io import HERE, LatestStream, load, save
from .preview import main, measure_marker
from .tracking import Corrections, Motion, MotionHistory, Observation
from .vision import MarkerDetector, solve_pose


class ExperimentalPreviewTests(unittest.TestCase):
    def setUp(self):
        self.camera = load(HERE / "camera.json")
        self.scene = load(HERE / "scene.json")
        self.mount = load(HERE / "mount.json")

    def test_joint_axes_and_lever_arms(self):
        mount = deepcopy(self.mount)
        mount["pan"].update(zero_deg=0, axis=[0, 0, 1], pivot_mm=[1, 0, 0])
        mount["tilt"].update(zero_deg=0, axis=[1, 0, 0], pivot_mm=[0, 2, 0], sign=-1)
        mount["home_position_mm"] = [3, 4, 5]
        pose = predict(mount, (90, 90))
        np.testing.assert_allclose(pose[:3, 3], [-6, 2, -2], atol=1e-9)
        np.testing.assert_allclose(pose[:3, 2], [-1, 0, 0], atol=1e-9)
        points = [[3, 2, 1], [0, 0, 0]]
        np.testing.assert_allclose(transform_points(inverse(pose), transform_points(pose, points)),
                                   points, atol=1e-9)

    def test_projection_and_priority(self):
        self.scene["danger"] = {"min_mm": [-100, -100, 560], "max_mm": [100, 100, 620]}
        self.scene["warning"] = {"min_mm": [-130, -130, 560], "max_mm": [130, 130, 620]}
        danger, warning = masks(self.scene, self.camera, np.eye(4))
        self.assertEqual(np.where(danger)[1].min(), 220)
        self.assertEqual(np.where(danger)[0].max(), 340)
        self.assertFalse(np.any(danger & warning))
        hand = np.zeros_like(danger)
        hand[240, [320, 440]] = True
        self.assertEqual(overlap(hand, danger, warning), ("POSSIBLE DANGER", 1, 1))

    def test_invalid_and_offscreen_projection(self):
        for low, high in (([-5, -5, -20], [5, 5, -10]),
                          ([-5, -5, -20], [5, 5, 100]),
                          ([-1e4, -1e4, 100], [1e4, 1e4, 120])):
            with self.subTest(low=low):
                self.scene["danger"] = {"min_mm": low, "max_mm": high}
                with self.assertRaises(ValueError):
                    masks(self.scene, self.camera, np.eye(4))
        self.scene["danger"] = {"min_mm": [900, 0, 500], "max_mm": [1000, 100, 600]}
        danger, _ = masks(self.scene, self.camera, np.eye(4))
        self.assertFalse(danger.any())

    def test_delayed_correction_composes_with_new_prediction(self):
        base, later = predict(self.mount, (62, 135)), predict(self.mount, (66, 135))
        delta = rigid(rotation([0, 0.02, 0]), [3, 4, 5])
        result = Observation(10, (62, 135), base, delta @ base, .2)
        corrections = Corrections()
        self.assertFalse(corrections.accept(result, 9, (62, 135)))
        self.assertFalse(corrections.accept(result, 14, (62, 135)))
        self.assertTrue(corrections.accept(result, 11, (66, 135)))
        np.testing.assert_allclose(corrections.apply(later, 11, (66, 135)), delta @ later)
        self.assertIsNone(corrections.apply(later, 11, (75, 135)))
        self.assertIsNone(corrections.apply(later, 14, (66, 135)))
        self.assertFalse(corrections.accept(result, 11, (66, 135)))

    def test_history_uses_frame_time_and_rejects_gaps(self):
        history = MotionHistory()
        history.records.extend([Motion(1.0, (12, 13), True), Motion(1.2, (14, 13), False)])
        self.assertIsNone(history.at(.9))
        self.assertEqual(history.at(1.1).angles, (12, 13))
        self.assertFalse(history.stable(1.1, 1.25))
        self.assertIsNone(history.at(1.56))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "motion.json"
            save(path, {"timestamp": 1001.2, "state": "stationary",
                        "angles": {"pan": 62, "tilt": 135}})
            self.assertTrue(history.poll(path, 1001.25, 1.25))
            self.assertFalse(history.poll(path, 2001.26, 1.26))
            self.assertIsNone(history.at(1.25))

    def test_synthetic_fit_and_data_sufficiency(self):
        rows = demo()
        with self.assertRaisesRegex(ValueError, "nine"):
            fit_mount(self.mount, rows[:3])
        mount, report = fit_mount(self.mount, rows)
        self.assertLess(report["position_p95_mm"], 2)
        self.assertLess(report["rotation_p95_deg"], 0.2)
        self.assertEqual(mount["provenance"], "simulated")

    def test_pnp_rejects_coplanar_fixed_points(self):
        plane = np.array([[x, y, 500] for x in (0, 50, 100) for y in (0, 50)])
        with self.assertRaisesRegex(ValueError, "depth spread"):
            solve_pose(self.camera, plane, image_points(self.camera, plane))

    @unittest.skipUnless(hasattr(cv2, "aruco"), "OpenCV ArUco unavailable")
    def test_marker_roi_and_pose(self):
        layout = load(HERE / "markers.json")
        detector = MarkerDetector(layout, (30, 15, 580, 455), 0.8)
        command = (61.5, 135)
        expected = predict(self.mount, command)
        frame = np.full((480, 640), 255, np.uint8)
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        native = np.float32([[0, 0], [119, 0], [119, 119], [0, 119]])
        for marker_id, world in layout["corners_mm"].items():
            tag = cv2.aruco.generateImageMarker(dictionary, int(marker_id), 120)
            points = image_points(self.camera, transform_points(inverse(expected), world))
            warp = cv2.getPerspectiveTransform(native, points.astype(np.float32))
            frame = np.minimum(frame, cv2.warpPerspective(tag, warp, (640, 480), borderValue=255))
        result, error, marker_elapsed, pose_elapsed = measure_marker(
            detector, self.camera, cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR), 2.0, command, expected, 2.0)
        self.assertIsNone(error)
        self.assertEqual(result.frame_at, 2.0)
        self.assertLess(result.rms_px, 1.0)
        self.assertLess(np.linalg.norm(result.observed[:3, 3] - expected[:3, 3]), 12)
        self.assertGreater(marker_elapsed, 0)
        self.assertGreater(pose_elapsed, 0)

    def test_mjpeg_latest_slot(self):
        frame = np.zeros((480, 640, 3), np.uint8)
        _, first = cv2.imencode(".jpg", frame)
        frame[:] = 210
        _, last = cv2.imencode(".jpg", frame)

        class Response(io.BytesIO):
            def read1(self, size):
                return self.read(997)

        chunks = b"--FRAME\r\n" + first.tobytes() + b"\r\n--FRAME\r\n" + last.tobytes()
        with patch("hand.experimental_3d.io.urlopen", return_value=Response(chunks)):
            stream = LatestStream("http://mock/stream.mjpg")
            stream.thread.join(timeout=2)
            stream.close()
        self.assertEqual(stream.error, "MJPEG ended")
        self.assertEqual(int(stream.latest[1].mean()), 210)

    def test_mock_checkerboard_images(self):
        columns, rows = 8, 6
        square = 24
        physical = np.float32([[-square, -square, 0], [columns*square, -square, 0],
                               [columns*square, rows*square, 0], [-square, rows*square, 0]])
        board = np.kron((np.indices((rows+1, columns+1)).sum(axis=0) % 2) * 255,
                        np.ones((48, 48))).astype(np.uint8)
        height, width = board.shape
        source = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
        with TemporaryDirectory() as folder:
            paths = []
            for index, (x, y) in enumerate([(x, y) for x in (-125, -88, -48) for y in (-94, -63, -34)]):
                transform = rigid(rotation([.25 * np.sin(index), .3 * np.cos(index), .12]),
                                  [x, y, 350 + 10 * (index % 3)])
                target = image_points(self.camera, transform_points(transform, physical))
                warp = cv2.getPerspectiveTransform(source, target.astype(np.float32))
                image = cv2.warpPerspective(board, warp, (640, 480), borderValue=190)
                path = Path(folder) / f"{index:02}.png"
                self.assertTrue(cv2.imwrite(str(path), image))
                paths.append(path)
            result = checkerboard(paths, columns, rows, square, [0, 0, 4056, 3040], 1, "simulated")
        self.assertLess(result["report"]["rms_px"], 0.5)
        self.assertAlmostEqual(result["matrix"][0][0], 560, delta=18)

    def test_uncalibrated_preview_works_without_mqtt_or_camera(self):
        def guard_import(name, *args, **kwargs):
            if name.split(".")[0] in ("paho", "picamera2") or name.endswith(
                    ("hand_mqtt_runtime", "camera_tilt")):
                raise AssertionError(name)
            return real_import(name, *args, **kwargs)

        import builtins
        real_import = builtins.__import__
        with TemporaryDirectory() as folder:
            output = Path(folder) / "demo.png"
            with (patch("builtins.__import__", side_effect=guard_import),
                  patch("socket.socket", side_effect=AssertionError("network disabled")),
                  patch.object(cv2, "VideoCapture", side_effect=AssertionError("camera disabled")),
                  patch("hand.experimental_3d.preview.caption", wraps=__import__(
                      "hand.experimental_3d.preview", fromlist=["caption"]).caption) as caption_mock,
                  contextlib.redirect_stdout(io.StringIO())):
                main(["--output", str(output)])
            self.assertIn("SIMULATION / UNCALIBRATED", caption_mock.call_args.args[1])
            self.assertEqual(cv2.imread(str(output)).shape, (480, 640, 3))


if __name__ == "__main__":
    unittest.main()
