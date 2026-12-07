"""Windows/Pi offline tests; never import motor control or MQTT."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.request import urlopen

import cv2
import numpy as np

from hand.runtime.angle_zones import AngleZones, DEFAULT_PATH, ZoneResult
from hand.tools.angle_zone_preview import (Motion, PreviewModel, PreviewServer, clip_polygon,
                                     draw_zones, parse_args, read_motion, render, run)

IMAGE_DIR = Path(__file__).resolve().parents[1] / "20261207_095929"


class PreviewTests(unittest.TestCase):
    def setUp(self):
        # Existing coordinate/pixel expectations must not depend on user tuning.
        offset = patch("hand.runtime.angle_zones.ZONE_Y_OFFSET", 0)
        offset.start()
        self.addCleanup(offset.stop)
        tuning = patch.multiple("hand.runtime.angle_zones", INNER_BACK_EXTRA=0,
                                INNER_LEFT_EXTRA=0, INNER_RIGHT_EXTRA=0,
                                MIDDLE_FRONT_EXTRA=0, BOUNDARY_LEFT_OFFSET=0,
                                BOUNDARY_RIGHT_OFFSET=0)
        tuning.start()
        self.addCleanup(tuning.stop)
        self.model = PreviewModel(AngleZones())

    def test_nine_original_images_exact_coordinates_and_render(self):
        for entry in json.loads(DEFAULT_PATH.read_text(encoding="utf-8")):
            path = IMAGE_DIR / entry["image"]
            with self.subTest(image=path.name):
                before = hashlib.sha256(path.read_bytes()).digest()
                image = cv2.imread(str(path))
                original = image.copy()
                state = self.model.update(Motion("stationary", (entry["pan"], entry["tilt"])))
                self.assertEqual(state.source, "CALIBRATED")
                for name in ("inner", "middle"):
                    self.assertEqual(getattr(state.zones, name), tuple(map(tuple, entry[name])))
                output = render(image, state, 30)
                self.assertEqual(output.shape, (480, 640, 3))
                self.assertTrue(np.any(output != image))
                np.testing.assert_array_equal(image, original)
                self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)

    def test_intermediate_angles_and_cache_on_angle_only(self):
        interpolator = Mock(wraps=AngleZones())
        model = PreviewModel(interpolator)
        a = model.update(Motion("moving", (40, 140)))
        self.assertTrue(a.zones.valid)
        self.assertEqual(a.source, "INTERPOLATED")
        self.assertFalse(a.stationary_candidate)
        self.assertIsNone(a.decision_zones)
        b = model.update(Motion("stationary", (40., 140.)))
        self.assertTrue(b.stationary_candidate)
        self.assertIsNone(b.decision_zones)
        self.assertIs(a.zones, b.zones)
        model.update(Motion(reason="missing file"))
        model.update(Motion("stationary", (40, 140)))
        self.assertEqual(interpolator.interpolate.call_count, 2)
        model.update(Motion("stationary", (41, 140)))
        self.assertEqual(interpolator.interpolate.call_count, 3)

    def test_file_errors_transitions_expiry_and_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "motion.json"
            self.assertIsNone(read_motion(path, now=100).angles)
            good = {"state": "moving", "timestamp": 100,
                    "angles": {"pan": 30, "tilt": 135}}
            for state in ("moving", "stationary", "unavailable"):
                path.write_text(json.dumps(dict(good, state=state)), encoding="utf-8")
                result = self.model.update(read_motion(path, now=100.1))
                self.assertEqual(result.motion.state, state)
                self.assertEqual(result.zones.valid, state != "unavailable")
                self.assertEqual(result.stationary_candidate, state == "stationary")
            for raw in (b"{", b"\xff", b"[]", b"null", b"{}",
                        json.dumps(dict(good, timestamp=True)).encode(),
                        json.dumps(dict(good, timestamp=101)).encode(),
                        json.dumps(dict(good, timestamp=98)).encode(),
                        json.dumps(dict(good, state="bad")).encode(),
                        json.dumps(dict(good, angles={"pan": True, "tilt": 135})).encode(),
                        json.dumps(dict(good, angles={"pan": "30", "tilt": 135})).encode(),
                        json.dumps(dict(good, angles={"pan": float("nan"), "tilt": 135})).encode(),
                        json.dumps(dict(good, angles={})).encode()):
                with self.subTest(raw=raw):
                    path.write_bytes(raw)
                    result = self.model.update(read_motion(path, now=100))
                    self.assertFalse(result.zones.valid)
                    self.assertTrue(result.zones.reason)
                    blank = np.zeros((480, 640, 3), dtype=np.uint8)
                    np.testing.assert_array_equal(draw_zones(blank, result), blank)
            path.write_text(json.dumps(good), encoding="utf-8")
            self.assertTrue(self.model.update(read_motion(path, now=100)).zones.valid)
            path.unlink()
            self.assertFalse(self.model.update(read_motion(path, now=100)).zones.valid)

    def test_out_of_range_and_invalid_geometry(self):
        for angles in ((4, 135), (66, 135), (30, 119), (30, 151), (float("inf"), 135)):
            state = self.model.update(Motion("stationary", angles))
            self.assertFalse(state.zones.valid)
            self.assertFalse(state.stationary_candidate)
        bad = Mock()
        bad.interpolate.return_value = ZoneResult(True, ((0, 0),)*4, ((0, 0),)*4)
        self.assertFalse(PreviewModel(bad).update(Motion("stationary", (30, 135))).zones.valid)

    def test_render_clips_edges_without_changing_geometry(self):
        points = ((-10, 20), (20, -10), (50, 20), (20, 50))
        clipped = clip_polygon(points)
        self.assertIn((10., 0.), clipped)
        self.assertIn((0., 10.), clipped)
        self.assertNotIn((0, 20), clipped)  # naive vertex clamp would invent this
        self.assertEqual(len(clipped), 6)
        state = self.model.update(Motion("stationary", (5, 120)))
        before = state.zones
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        draw_zones(frame, state)
        self.assertEqual(before, state.zones)
        self.assertGreater(state.zones.inner[0][0], 640)
        with self.assertRaises(ValueError):
            draw_zones(np.zeros((240, 320, 3), dtype=np.uint8), state)

    def test_warning_is_independent_strip_and_moving_is_dashed(self):
        # Synthetic adjacent strips, away from the HUD.
        inner = ((100, 200), (200, 200), (200, 300), (100, 300))
        middle = ((200, 200), (250, 200), (250, 300), (200, 300))
        interpolator = Mock()
        interpolator.interpolate.return_value = ZoneResult(True, inner, middle)
        model = PreviewModel(interpolator)
        blank = np.zeros((480, 640, 3), dtype=np.uint8)
        stationary = draw_zones(blank, model.update(Motion("stationary", (30, 135))))
        self.assertGreater(stationary[250, 150, 2], 0)
        self.assertEqual(stationary[250, 150, 1], 0)
        self.assertGreater(stationary[250, 225, 1], 0)
        self.assertEqual(stationary[250, 225, 0], 0)
        moving = draw_zones(blank, model.update(Motion("moving", (30, 135))))
        np.testing.assert_array_equal(moving[250, 150], [0, 0, 0])
        self.assertTrue(np.any(moving[200, 110:190, 2] == 0))
        self.assertTrue(np.any(moving[200, 110:190, 2] == 255))

    def test_mjpeg_http_and_shutdown(self):
        server = PreviewServer("127.0.0.1", 0)
        port = server.server.server_port
        try:
            server.publish(np.zeros((480, 640, 3), dtype=np.uint8))
            with urlopen(f"http://127.0.0.1:{port}/", timeout=3) as page:
                self.assertIn(b"/stream.mjpg", page.read())
            with urlopen(f"http://127.0.0.1:{port}/stream.mjpg", timeout=3) as stream:
                self.assertIn("multipart/x-mixed-replace", stream.headers["Content-Type"])
                self.assertEqual(stream.readline(), b"--FRAME\r\n")
                self.assertEqual(stream.readline(), b"Content-Type: image/jpeg\r\n")
                length = int(stream.readline().split(b":")[1])
                self.assertEqual(stream.readline(), b"\r\n")
                jpeg = stream.read(length)
                decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(decoded.shape, (480, 640, 3))
        finally:
            server.close()
        self.assertFalse(server.thread.is_alive())

    def test_cleanup_on_camera_start_failure(self):
        import sys
        camera = Mock()
        camera.start.side_effect = RuntimeError("camera busy")
        fake_module = Mock()
        fake_module.Picamera2.return_value = camera
        server = Mock()
        with patch.dict(sys.modules, {"picamera2": fake_module}), patch(
                "hand.tools.angle_zone_preview.PreviewServer", return_value=server):
            with self.assertRaisesRegex(RuntimeError, "camera busy"):
                run(parse_args([]))
        camera.close.assert_called_once()
        server.close.assert_called_once()


class ZoneYOffsetTests(unittest.TestCase):
    def setUp(self):
        tuning = patch.multiple("hand.runtime.angle_zones", INNER_BACK_EXTRA=0,
                                INNER_LEFT_EXTRA=0, INNER_RIGHT_EXTRA=0,
                                MIDDLE_FRONT_EXTRA=0, BOUNDARY_LEFT_OFFSET=0,
                                BOUNDARY_RIGHT_OFFSET=0)
        tuning.start()
        self.addCleanup(tuning.stop)
        self.inner = ((100, 200), (200, 200), (200, 300), (100, 300))
        self.middle = ((200, 200), (250, 200), (250, 300), (200, 300))
        self.raw = ZoneResult(True, self.inner, self.middle)
        self.interpolator = Mock()
        self.interpolator.interpolate.return_value = self.raw
        self.model = PreviewModel(self.interpolator)
        self.blank = np.zeros((480, 640, 3), dtype=np.uint8)

    def test_zero_negative_positive_translate_entire_render(self):
        for angles in ((30, 135), (40, 140)):
            for motor in ("stationary", "moving"):
                state = self.model.update(Motion(motor, angles))
                with patch("hand.runtime.angle_zones.ZONE_Y_OFFSET", 0):
                    baseline = draw_zones(self.blank, state)
                self.assertTrue(np.any(baseline))
                for offset in (0, -60, 60):
                    with self.subTest(angles=angles, motor=motor, offset=offset):
                        with patch("hand.runtime.angle_zones.ZONE_Y_OFFSET", offset):
                            actual = draw_zones(self.blank, state)
                            repeated = draw_zones(self.blank, state)
                        expected = np.zeros_like(baseline)
                        if offset < 0:
                            expected[:offset] = baseline[-offset:]
                        elif offset > 0:
                            expected[offset:] = baseline[:-offset]
                        else:
                            expected = baseline
                        # Includes fill, solid/dashed edges, dot/cross markers and labels.
                        np.testing.assert_array_equal(actual, expected)
                        np.testing.assert_array_equal(repeated, expected)
                        self.assertIs(state.zones, self.raw)
                        self.assertEqual(state.zones.inner, self.inner)
                        self.assertEqual(state.zones.middle, self.middle)
        np.testing.assert_array_equal(self.blank, np.zeros_like(self.blank))

    def test_offset_preserves_shared_edge_size_thickness_and_cache(self):
        for angles in ((30, 135), (40, 140)):
            state = self.model.update(Motion("stationary", angles))
            for offset in (0, -60, 60):
                with self.subTest(angles=angles, offset=offset):
                    with patch("hand.runtime.angle_zones.ZONE_Y_OFFSET", offset), patch(
                            "hand.tools.angle_zone_preview.clip_polygon", wraps=clip_polygon) as clip:
                        draw_zones(self.blank, state)
                    self.assertEqual(clip.call_count, 2)
                    inner, middle = (call.args[0] for call in clip.call_args_list)
                    self.assertEqual(inner[1], middle[0])
                    self.assertEqual(inner[2], middle[3])
                    for raw, shifted in ((self.inner, inner), (self.middle, middle)):
                        np.testing.assert_array_equal(
                            np.array(shifted) - raw, [[0, offset]] * 4)
                        raw_points = np.array(raw, dtype=np.float32)
                        shifted_points = np.array(shifted, dtype=np.float32)
                        self.assertEqual(cv2.contourArea(raw_points),
                                         cv2.contourArea(shifted_points))
                        # All pairwise distances preserve side lengths and shape.
                        np.testing.assert_array_equal(
                            np.linalg.norm(raw_points[:, None] - raw_points, axis=2),
                            np.linalg.norm(shifted_points[:, None] - shifted_points, axis=2))
                    for index in (1, 2):
                        self.assertEqual(abs(cv2.pointPolygonTest(
                            np.array(inner, dtype=np.float32), middle[index], True)), 50)
                    again = self.model.update(Motion("moving", angles))
                    self.assertIs(again.zones, state.zones)
                    self.assertFalse(again.stationary_candidate)
            self.assertTrue(state.stationary_candidate)
        self.assertEqual(self.interpolator.interpolate.call_count, 2)

    def test_offset_clips_at_viewport_without_inventing_edges(self):
        for motor in ("stationary", "moving"):
            state = self.model.update(Motion(motor, (30, 135)))
            for offset, boundary, interior in ((-250, 0, 25), (250, 479, 470)):
                with self.subTest(motor=motor, offset=offset):
                    with patch("hand.runtime.angle_zones.ZONE_Y_OFFSET", offset):
                        output = draw_zones(self.blank, state)
                    for x, color in ((150, (0, 0, 46)), (225, (0, 46, 46))):
                        expected = color if motor == "stationary" else (0, 0, 0)
                        # Only clipped fill reaches the viewport boundary, no new outline.
                        np.testing.assert_array_equal(output[boundary, x], expected)
                        np.testing.assert_array_equal(output[interior, x], expected)
                    self.assertTrue(np.any(output[:, 100]))
            for offset in (-600, 600):
                with patch("hand.runtime.angle_zones.ZONE_Y_OFFSET", offset):
                    np.testing.assert_array_equal(draw_zones(self.blank, state), self.blank)
            self.assertEqual(state.zones, self.raw)


if __name__ == "__main__":
    unittest.main()
