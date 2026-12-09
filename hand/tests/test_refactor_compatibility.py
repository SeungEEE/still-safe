"""공용 모듈 분리 후에도 이전 도구와 실행 진입점의 계약을 검증한다."""

import importlib
import unittest

from hand import imx500_angle_integrated_320 as angle_runner
from hand import imx500_tape_integrated_320 as tape_runner
from hand.legacy import imx500_tape_integrated_320 as legacy_runner
from hand.runtime import angle_zone_runtime, angle_zones, camera_motion
from hand.tools import angle_zone_preview


class EntryPointCompatibilityTests(unittest.TestCase):
    def test_motion_and_clipping_imports_share_runtime_objects(self):
        old_preview = importlib.import_module("hand.angle_zone_preview")
        for preview in (old_preview, angle_zone_preview):
            self.assertIs(preview.Motion, camera_motion.Motion)
            self.assertIs(preview.read_motion, camera_motion.read_motion)
            self.assertEqual(preview.MOTION_FILE, camera_motion.MOTION_FILE)
            self.assertIs(preview.clip_polygon, angle_zones.clip_polygon)
        self.assertIs(angle_zone_runtime.read_motion, camera_motion.read_motion)
        self.assertIs(angle_runner.read_motion, camera_motion.read_motion)

    def test_preview_names_parse_the_same_options(self):
        options = ["--image", "frame.jpg", "--pan", "30", "--tilt", "135",
                   "--motion-file", "motion.json", "--port", "8003"]
        old_preview = importlib.import_module("hand.angle_zone_preview")
        self.assertEqual(old_preview.parse_args(options),
                         angle_zone_preview.parse_args(options))

    def test_tape_entry_point_exposes_legacy_runner(self):
        self.assertIs(tape_runner, legacy_runner)
        self.assertTrue(tape_runner.parse_args(["--retain-locked-zones"]).retain_locked_zones)
