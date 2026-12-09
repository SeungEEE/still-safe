"""테이프 기반 구역의 이동 중 추적과 정지 후 유지 실험을 검증한다.

저장소 루트에서 py -m unittest hand.tests.test_retained_zones -v로 실행한다.
"""
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from hand.legacy.tape_zones import CONFIRM_COUNT, Motion, TapeZoneTracker, make_zone_masks
from hand.legacy.imx500_tape_integrated_320 import parse_args


class RetainedZoneTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((240, 320, 3), dtype=np.uint8)
        self.lines = ((40., 100., 280., 100.), (40., 125., 280., 125.))
        self.detector = Mock(return_value=self.lines)
        self.tracker = TapeZoneTracker(self.detector, retain_locked_zones=True)
        self.stopped = Motion("stationary", (61.5, 135.))

    def calibrate(self, start=0.):
        for index in range(CONFIRM_COUNT):
            self.tracker.update(self.frame, self.stopped, start + index * .2)
            self.assertEqual(self.tracker.locked, index == CONFIRM_COUNT - 1)
            self.assertEqual(self.tracker.available, index == CONFIRM_COUNT - 1)

    def test_repeated_moves_update_zones_and_stops_skip_detection_and_confirmation(self):
        self.calibrate()
        with patch.object(self.tracker, "reset", wraps=self.tracker.reset) as reset, \
                patch.object(self.tracker, "_confirm_stationary_lines") as confirm, \
                patch("builtins.print") as log:
            for cycle in range(3):
                for step in range(2):
                    old_danger = self.tracker.danger.copy()
                    old_warning = self.tracker.warning.copy()
                    y = 110. + cycle * 20 + step * 10
                    lines = ((40., y, 280., y), (40., y + 25, 280., y + 25))
                    self.detector.side_effect = None
                    self.detector.return_value = lines
                    # 같은 지령값이 반복되어도 매 프레임 갱신하고 5Hz 제한을 받지 않는다.
                    moving = Motion("moving", (62. + cycle, 136. + cycle))
                    self.tracker.update(self.frame, moving, 1. + cycle * .5 + step * .01)
                    self.assertTrue(self.tracker.locked)
                    self.assertEqual(self.tracker.mode, "MOVING - UPDATING")
                    self.assertEqual(self.tracker.lines, lines)
                    self.assertEqual(self.tracker.reference_lines, lines)
                    for actual, expected in zip(
                            (self.tracker.danger, self.tracker.warning),
                            make_zone_masks(self.frame.shape[:2], lines)):
                        np.testing.assert_array_equal(actual, expected)
                    self.assertFalse(np.array_equal(self.tracker.danger, old_danger))
                    self.assertFalse(np.array_equal(self.tracker.warning, old_warning))
                saved = {name: getattr(self.tracker, name) for name in
                         ("lines", "reference_lines", "danger", "warning")}
                self.detector.side_effect = AssertionError("정지 후 재검출 금지")
                # 정지 지령이 마지막 이동 지령과 달라도 마지막 유효 결과를 보존한다.
                for step in range(2):
                    stopped = Motion("stationary", (64. + cycle + step, 138. + cycle))
                    self.tracker.update(self.frame, stopped, 1.1 + cycle * .5 + step * .2)
                    self.assertTrue(self.tracker.locked)
                    self.assertEqual(self.tracker.mode, "LOCKED")
                    self.assertEqual(self.tracker.samples, [])
                    for name, value in saved.items():
                        self.assertIs(getattr(self.tracker, name), value)
            reset.assert_not_called()
            confirm.assert_not_called()
        self.assertEqual(self.detector.call_count, CONFIRM_COUNT + 6)
        entries = [item.args[0] for item in log.call_args_list]
        self.assertEqual(sum("MOVING" in entry for entry in entries), 3)
        self.assertEqual(sum("STOPPED" in entry for entry in entries), 3)
        for entry in entries:
            stopped = "STOPPED" in entry
            for expected in ("retained=True", f"redetection_skipped={stopped}",
                             f"coordinates_preserved={stopped}", "LOCKED=True",
                             f"tracking_enabled={not stopped}",
                             "red=", "warning="):
                self.assertIn(expected, entry)
        hand = np.zeros(self.frame.shape[:2], dtype=bool)
        hand[100, 160] = True
        self.assertEqual(self.tracker.classify(hand), ("inner", 1, 0))

    def test_failed_moving_detection_retains_latest_valid_zones_and_resumes(self):
        self.calibrate()
        shifted = ((40., 120., 280., 120.), (40., 145., 280., 145.))
        self.detector.return_value = shifted
        moving = Motion("moving", (62., 136.))
        self.tracker.update(self.frame, moving, 1.)
        saved = {name: getattr(self.tracker, name) for name in
                 ("lines", "reference_lines", "danger", "warning")}
        self.detector.return_value = (None, None)
        with patch.object(self.tracker, "reset") as reset, \
                patch.object(self.tracker, "_confirm_stationary_lines") as confirm:
            self.tracker.update(self.frame, moving, 1.01)
            self.assertEqual(self.tracker.mode, "MOVING - RETAINING LAST VALID ZONES")
            self.assertTrue(self.tracker.locked)
            self.tracker.update(self.frame, self.stopped, 1.02)
            self.assertTrue(self.tracker.locked)
            for name, value in saved.items():
                self.assertIs(getattr(self.tracker, name), value)
            self.assertEqual(self.detector.call_count, CONFIRM_COUNT + 2)
            self.detector.return_value = self.lines
            self.tracker.update(self.frame, moving, 1.03)
            self.assertTrue(self.tracker.locked)
            self.assertEqual(self.tracker.lines, self.lines)
            self.assertFalse(np.array_equal(self.tracker.danger, saved["danger"]))
            self.assertEqual(self.detector.call_count, CONFIRM_COUNT + 3)
            reset.assert_not_called()
            confirm.assert_not_called()

    def test_real_moving_detection_matches_default_algorithm(self):
        experimental = TapeZoneTracker(retain_locked_zones=True)
        default = TapeZoneTracker()
        cv2.line(self.frame, (40, 100), (280, 100), (0, 0, 255), 5)
        for index in range(CONFIRM_COUNT):
            experimental.update(self.frame, self.stopped, index * .2)
        self.assertTrue(experimental.locked)
        previous = experimental.danger.copy()
        for index in range(3):
            frame = np.zeros_like(self.frame)
            cv2.line(frame, (50 + index * 5, 110 + index * 10),
                     (270, 130 + index * 10), (0, 0, 255), 5)
            motion = Motion("moving", (62. + index, 136. + index))
            experimental.update(frame, motion, 1. + index * .01)
            default.update(frame, motion, 1. + index * .01)
            self.assertTrue(experimental.locked)
            self.assertEqual(experimental.lines, default.lines)
            np.testing.assert_array_equal(experimental.danger, default.danger)
            np.testing.assert_array_equal(experimental.warning, default.warning)
            self.assertFalse(np.array_equal(experimental.danger, previous))
            previous = experimental.danger.copy()

    def test_move_before_first_lock_never_uses_unconfirmed_zone(self):
        for partial in (0, 4):
            with self.subTest(partial=partial):
                self.setUp()
                for index in range(partial):
                    self.tracker.update(self.frame, self.stopped, index * .2)
                for now in (1., 1.1):
                    self.tracker.update(self.frame, Motion("moving", (62., 136.)), now)
                    self.assertFalse(self.tracker.locked)
                    self.assertFalse(self.tracker.available)
                    self.assertIsNone(self.tracker.classify(np.ones((240, 320), dtype=bool)))
                self.assertEqual(self.detector.call_count, partial)
                self.calibrate(start=1.2)
                self.assertEqual(self.detector.call_count, partial + CONFIRM_COUNT)

    def test_safety_invalidation_still_requires_new_stationary_lock(self):
        for cause in ("shape", "gap", "motor_loss", "explicit"):
            with self.subTest(cause=cause):
                self.setUp()
                self.calibrate()
                if cause == "explicit":
                    self.tracker.invalidate()
                frame = self.frame[:120] if cause == "shape" else self.frame
                motion = Motion() if cause == "motor_loss" else self.stopped
                now = 3. if cause == "gap" else 1.
                self.tracker.update(frame, motion, now)
                self.assertFalse(self.tracker.locked)
                self.assertFalse(self.tracker.available)
                self.tracker.update(frame, Motion("moving", (62., 136.)), now + .1)
                self.assertFalse(self.tracker.available)
                self.frame = frame
                self.calibrate(start=now + .4)

    def test_flag_defaults_off_and_default_moving_behavior_is_preserved(self):
        self.assertFalse(parse_args([]).retain_locked_zones)
        self.assertTrue(parse_args(["--retain-locked-zones"]).retain_locked_zones)
        tracker = TapeZoneTracker(self.detector)
        self.assertFalse(tracker.retain_locked_zones)
        moving = Motion("moving", self.stopped.position)
        tracker.update(self.frame, moving, 0.)
        tracker.update(self.frame, moving, .01)
        self.assertTrue(tracker.available)
        self.assertFalse(tracker.locked)
        tracker.update(self.frame, self.stopped, .02)
        self.assertTrue(tracker.locked)
        self.assertEqual(self.detector.call_count, 2)


if __name__ == "__main__":
    unittest.main()
