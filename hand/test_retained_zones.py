"""카메라·GPIO·MQTT 없이 고정 구역 비교 실험을 검증한다.

레포 루트: py -m unittest hand.test_retained_zones -v
"""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from hand.tape_zones import CONFIRM_COUNT, Motion, TapeZoneTracker
from hand.imx500_tape_integrated_320 import parse_args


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

    def test_repeated_moves_and_stops_keep_exact_objects_without_calls(self):
        self.calibrate()
        saved = {name: getattr(self.tracker, name) for name in
                 ("lines", "reference_lines", "danger", "warning")}
        self.detector.side_effect = AssertionError("재검출 금지")
        motions = [Motion("moving", (62., 136.)), Motion("moving", (63., 137.)),
                   Motion("stationary", (64., 138.)),
                   Motion("moving", (65., 139.)), Motion("moving", (66., 140.)),
                   Motion("stationary", (67., 141.))]
        with patch.object(self.tracker, "reset", wraps=self.tracker.reset) as reset, \
                patch.object(self.tracker, "_confirm_stationary_lines") as confirm, \
                patch("builtins.print") as log:
            for index, motion in enumerate(motions):
                self.tracker.update(self.frame, motion, 1. + index * .2)
                self.assertTrue(self.tracker.locked)
                self.assertEqual(self.tracker.mode, "LOCKED")
                self.assertEqual(self.tracker.samples, [])
                for name, value in saved.items():
                    self.assertIs(getattr(self.tracker, name), value)
            reset.assert_not_called()
            confirm.assert_not_called()
        self.assertEqual(self.detector.call_count, CONFIRM_COUNT)
        entries = [item.args[0] for item in log.call_args_list]
        self.assertEqual(sum("MOVING" in entry for entry in entries), 2)
        self.assertEqual(sum("STOPPED" in entry for entry in entries), 2)
        for entry in entries:
            for expected in ("retained=True", "redetection_skipped=True",
                             "coordinates_preserved=True", "LOCKED=True",
                             "red=", "warning="):
                self.assertIn(expected, entry)
        hand = np.zeros(self.frame.shape[:2], dtype=bool)
        hand[100, 160] = True
        self.assertEqual(self.tracker.classify(hand), ("inner", 1, 0))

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
