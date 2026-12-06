"""합성 영상으로 회전·잘림과 기존 구역 정의를 검증한다. 장비 접근 없음."""
import unittest

import cv2
import numpy as np

from hand import tape_zones as zones


class TapeGeometryTests(unittest.TestCase):
    def test_rotation_sweep_preserves_line_normal_gap_and_zone_sides(self):
        for scale in (1, 2):
            for angle in (0, 10, -10, 45, -45, 60, -60, 75, -75,
                          85, -85, 89, -89, 90):
                with self.subTest(scale=scale, angle=angle):
                    frame = np.zeros((240 * scale, 320 * scale, 3), np.uint8)
                    theta = np.radians(angle)
                    expected = np.array([np.cos(theta), np.sin(theta)])
                    center = np.array([160, 120]) * scale
                    endpoints = np.rint(center + np.array([-80, 80])[:, None]
                                         * scale * expected).astype(int)
                    cv2.line(frame, tuple(endpoints[0]), tuple(endpoints[1]),
                             (0, 0, 255), 5 * scale)
                    lines = zones.detect_tapes(frame)
                    self.assertTrue(zones.valid_lines(lines, frame.shape[:2]))
                    red, yellow = np.array(lines).reshape(2, 2, 2)
                    direction = red[1] - red[0]
                    length = np.linalg.norm(direction)
                    direction /= length
                    self.assertGreater(length, 150 * scale)
                    self.assertGreater(abs(direction @ expected), .999)
                    normal = np.array([-direction[1], direction[0]])
                    np.testing.assert_allclose(yellow - red,
                                               np.tile(normal * 25 * scale, (2, 1)),
                                               atol=1e-6)
                    danger, warning = zones.make_zone_masks(frame.shape[:2], lines)
                    midpoint = red.mean(axis=0)
                    for offset, is_danger, is_warning in (
                            (-12, True, False), (12, False, True), (40, False, False)):
                        x, y = np.rint(midpoint + normal * offset * scale).astype(int)
                        self.assertEqual(bool(danger[y, x]), is_danger)
                        self.assertEqual(bool(warning[y, x]), is_warning)
                    self.assertFalse(np.any(danger & warning))

    def test_actual_length_beats_horizontal_distractor_and_blob(self):
        frame = np.zeros((240, 320, 3), np.uint8)
        cv2.line(frame, (240, 25), (242, 215), (0, 0, 255), 5)
        cv2.line(frame, (20, 20), (120, 20), (0, 0, 255), 5)
        cv2.rectangle(frame, (20, 100), (100, 180), (0, 0, 255), -1)
        red, _ = zones.detect_tapes(frame)
        self.assertIsNotNone(red)
        self.assertGreater(min(red[0], red[2]), 235)
        self.assertGreater(abs(red[3] - red[1]), 180)

    def test_connected_protrusion_uses_robust_centers(self):
        for vertical in (False, True):
            frame = np.zeros((240, 320, 3), np.uint8)
            cv2.line(frame, (40, 120), (270, 120), (0, 0, 255), 5)
            cv2.rectangle(frame, (150, 118), (160, 140), (0, 0, 255), -1)
            if vertical:
                frame = cv2.transpose(frame)
            red, yellow = zones.detect_tapes(frame)
            self.assertTrue(zones.valid_lines((red, yellow), frame.shape[:2]))
            coordinates = (red[0], red[2]) if vertical else (red[1], red[3])
            np.testing.assert_allclose(coordinates, [120, 120], atol=1.)

    def test_clipped_tape_uses_visible_segment_and_end_margin(self):
        frame = np.zeros((240, 320, 3), np.uint8)
        cv2.line(frame, (160, -80), (162, 160), (0, 0, 255), 5)
        lines = zones.detect_tapes(frame)
        self.assertTrue(zones.valid_lines(lines, frame.shape[:2]))
        danger, warning = zones.make_zone_masks(frame.shape[:2], lines)
        self.assertTrue(np.any(danger[:160]))
        self.assertFalse(np.any(danger[175:]))
        self.assertFalse(np.any(warning[175:]))

    def test_short_tiny_and_compact_components_are_rejected(self):
        for start, end, thickness in (((20, 20), (30, 20), 5),
                                      ((20, 20), (20, 60), 1)):
            frame = np.zeros((240, 320, 3), np.uint8)
            cv2.line(frame, start, end, (0, 0, 255), thickness)
            self.assertEqual(zones.detect_tapes(frame), (None, None))
        cv2.rectangle(frame, (100, 100), (150, 150), (0, 0, 255), -1)
        self.assertEqual(zones.detect_tapes(frame), (None, None))

    def test_vertical_validation_rejects_bad_geometry(self):
        red = (160., 20., 160., 200.)
        self.assertTrue(zones.valid_lines((red, (135., 20., 135., 200.)), (240, 320)))
        for yellow in ((185., 20., 185., 200.), (160., 20., 160., 200.),
                       (135., 20., 135., 20.), (135., 200., 135., 20.),
                       (135., 20., 185., 200.), (np.nan, 20., 135., 200.)):
            self.assertFalse(zones.valid_lines((red, yellow), (240, 320)))

    def test_default_and_retained_modes_use_same_steep_geometry(self):
        frame = np.zeros((240, 320, 3), np.uint8)
        cv2.line(frame, (40, 120), (280, 120), (0, 0, 255), 5)
        stopped = zones.Motion("stationary", (10., 135.))
        default = zones.TapeZoneTracker()
        retained = zones.TapeZoneTracker(retain_locked_zones=True)
        for index in range(zones.CONFIRM_COUNT):
            retained.update(frame, stopped, index * .2)
        self.assertTrue(retained.locked)
        for index, dx in enumerate((30, 10, 2, 0)):
            frame[:] = 0
            cv2.line(frame, (160 - dx, 30), (160 + dx, 210), (0, 0, 255), 5)
            moving = zones.Motion("moving", (136. + index, 135.))
            for tracker in (default, retained):
                tracker.update(frame, moving, 1. + index * .01)
                self.assertTrue(tracker.available)
            self.assertTrue(retained.locked)
            self.assertFalse(default.locked)
            self.assertEqual(default.lines, retained.lines)
            np.testing.assert_array_equal(default.danger, retained.danger)
            np.testing.assert_array_equal(default.warning, retained.warning)


if __name__ == "__main__":
    unittest.main()
