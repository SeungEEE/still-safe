"""Hardware-free integration tests: python3 -m unittest hand.test_angle_integrated."""
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from hand import imx500_angle_integrated_320 as pipeline
from hand.angle_zone_runtime import AngleZoneTracker, draw_zones, read_motion
from hand.angle_zone_preview import Motion
from hand.angle_zones import AngleZones, DEFAULT_PATH, ZoneResult


def outputs():
    return [np.array([[0., 0., 320., 320.]]), np.array([.9]),
            np.array([0]), np.ones((1, 1)), np.ones((1, 80, 80))]


class AngleIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((480, 640, 3), np.uint8)
        self.motion = Motion("stationary", (30, 135))
        self.tracker = AngleZoneTracker()

    def test_all_calibration_and_intermediate_points_with_offset(self):
        model = AngleZones()
        angles = [(row['pan'], row['tilt']) for row in
                  json.loads(DEFAULT_PATH.read_text(encoding='utf-8'))]
        angles += [(17.5, 127.5), (47.5, 142.5), (30, 140)]
        for pair in angles:
            with self.subTest(angles=pair):
                self.tracker.update(self.frame, Motion('stationary', pair))
                self.assertTrue(self.tracker.zones.valid)
                expected = tuple((x, y-80) for x, y in model.interpolate(*pair).inner)
                self.assertEqual(self.tracker.zones.inner, expected)
                self.assertFalse((self.tracker.danger & self.tracker.warning).any())

    def test_inner_priority_independent_middle_and_no_safe_mqtt(self):
        self.tracker.update(self.frame, self.motion)
        for mask, zone in [(self.tracker.danger, 'inner'),
                           (self.tracker.warning, 'middle'),
                           (self.tracker.danger | self.tracker.warning, 'inner'),
                           (np.zeros((480, 640), bool), 'none'),
                           (~(self.tracker.danger | self.tracker.warning), 'visible')]:
            with self.subTest(zone=zone):
                self.assertIsNone(self.tracker.classify(mask))
                self.assertEqual(self.tracker.candidate[0], zone)
        mask = np.ones((480, 640), bool)
        self.tracker.classify(mask)
        self.assertEqual(self.tracker.candidate[1], self.tracker.danger.sum())
        self.assertEqual(self.tracker.candidate[2], self.tracker.warning.sum())

    def test_shared_boundary_pixel_belongs_to_inner(self):
        inner = ((10, 100), (30, 100), (30, 120), (10, 120))
        middle = ((30, 100), (40, 100), (40, 120), (30, 120))
        tracker = AngleZoneTracker(Mock(interpolate=Mock(return_value=ZoneResult(True, inner, middle))))
        tracker.update(self.frame, self.motion)
        mask = np.zeros((480, 640), bool)
        mask[30, 30] = True  # y=110-80, shared edge
        tracker.classify(mask)
        self.assertEqual(tracker.candidate, ('inner', 1, 0))

    def test_visualization_uses_same_raster_as_overlap(self):
        self.tracker.update(self.frame, self.motion)
        vis = draw_zones(self.frame, self.tracker)
        # Exclude bottom labels, which are not zone geometry.
        np.testing.assert_array_equal(vis[:420, :, 2] > 0,
                                      (self.tracker.danger | self.tracker.warning)[:420])
        np.testing.assert_array_equal(vis[:420, :, 1] > 0, self.tracker.warning[:420])
        self.assertFalse(self.frame.any())

    def test_motion_and_range_failures_clear_previous_candidate(self):
        cases = [Motion('moving', (30, 135)), Motion(),
                 Motion('stationary', (66, 135)), Motion('stationary', (30, 119)),
                 Motion('stationary', (float('nan'), 135)),
                 Motion('stationary', (30, 135), 'stale/future motion timestamp')]
        for motion in cases:
            with self.subTest(motion=motion):
                self.tracker.update(self.frame, self.motion)
                self.tracker.classify(np.ones((480, 640), bool))
                self.tracker.update(self.frame, motion)
                self.assertIsNone(self.tracker.classify(np.ones((480, 640), bool)))
                self.assertIsNone(self.tracker.candidate)
                self.assertIsNone(self.tracker.danger)

    def test_invalid_geometry_and_frame_and_mask(self):
        for quad in [((0, 0),)*4, ((float('inf'), 0),)*4,
                     ((0, 0), (2, 2), (0, 2), (2, 0)),
                     ((900, 900), (910, 900), (910, 910), (900, 910))]:
            tracker = AngleZoneTracker(Mock(interpolate=Mock(return_value=ZoneResult(True, quad, quad))))
            tracker.update(self.frame, self.motion)
            self.assertIsNone(tracker.danger)
        self.tracker.update(self.frame[:240], self.motion)
        self.assertIsNone(self.tracker.danger)
        self.tracker.update(self.frame, self.motion)
        self.tracker.classify(np.zeros((240, 320), bool))
        self.assertIsNone(self.tracker.candidate)

    def test_motion_file_missing_stale_future_malformed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'motion.json'
            self.assertIsNone(read_motion(path, now=100).angles)
            for timestamp in [98.9, 100.1, True, float('nan')]:
                path.write_text(json.dumps(dict(state='stationary', timestamp=timestamp,
                                                angles=dict(pan=30, tilt=135))))
                self.assertIsNone(read_motion(path, now=100).angles)
            path.write_text('{')
            self.assertIsNone(read_motion(path, now=100).angles)
            path.write_text(json.dumps(dict(state='stationary', timestamp=100,
                                            angles=dict(pan=30, tilt=135))))
            self.assertEqual(read_motion(path, now=100), self.motion)

    def test_v5_mask_restoration_matches_tape_pipeline(self):
        from hand.imx500_tape_integrated_320 import restore_hand_mask
        for scores in [.9, .1]:
            data = outputs()
            data[1][0] = scores
            actual = pipeline.restore_hand_mask(data, (480, 640))
            expected = restore_hand_mask(data, (480, 640))
            for a, b in zip(actual, expected):
                np.testing.assert_array_equal(a, b)

    def _exercise_main(self, *, post_motion=None, received_at=0.):
        sender, worker, preview, camera, device = [Mock() for _ in range(5)]
        snapshots = []
        preview.submit.side_effect = lambda *args: snapshots.append(
            (args[-2].mode, args[-2].candidate))
        camera.create_preview_configuration.return_value = {}
        worker.next_result.side_effect = [(outputs(), self.frame, received_at), None, KeyboardInterrupt]
        fake_picamera = types.ModuleType('picamera2')
        fake_picamera.Picamera2 = Mock(return_value=camera)
        fake_device = types.ModuleType('picamera2.devices')
        fake_device.IMX500 = Mock(return_value=device)
        fake_mqtt = types.ModuleType('hand.hand_mqtt_runtime')
        fake_mqtt.HandMQTT = Mock(return_value=sender)
        server = Mock()
        with patch.dict('sys.modules', {'picamera2': fake_picamera,
                                       'picamera2.devices': fake_device,
                                       'hand.hand_mqtt_runtime': fake_mqtt}), \
             patch.object(pipeline, 'CameraWorker', return_value=worker), \
             patch.object(pipeline, 'PreviewWorker', return_value=preview), \
             patch.object(pipeline, 'make_jpeg_source', return_value=Mock()), \
             patch.object(pipeline, 'read_motion', side_effect=[self.motion, post_motion or self.motion]), \
             patch.object(pipeline, 'start_mjpeg_server', return_value=server) as start, \
             patch.object(pipeline.time, 'sleep'), \
             patch.object(pipeline.time, 'monotonic', side_effect=[0., 0., 0., 0., 3.]), \
             patch('builtins.print'):
            pipeline.main()
        self.assertEqual([c.kwargs['port'] for c in start.call_args_list], [8000, 8001])
        sender.update.assert_not_called()
        self.assertGreaterEqual(sender.invalidate.call_count, 3)
        self.assertIsNone(preview.submit.call_args_list[0].args[-1])
        self.assertIsNone(preview.submit.call_args_list[1].args[-1])
        sender.close.assert_called_once()
        camera.close.assert_called_once()
        self.assertEqual(snapshots[-1], ('SOURCE STALE', None))
        return snapshots

    def test_main_ports_offline_and_inference_stall_cleanup(self):
        snapshots = self._exercise_main()
        self.assertEqual(snapshots[0][1][0], 'inner')

    def test_main_rejects_stale_inference_packet(self):
        snapshots = self._exercise_main(received_at=-3.)
        self.assertEqual(snapshots[0], ('INFERENCE OUTPUT STALE', None))

    def test_main_rechecks_motion_after_mask_reconstruction(self):
        snapshots = self._exercise_main(post_motion=Motion('moving', (31, 135)))
        self.assertEqual(snapshots[0], ('MOTION CHANGED DURING POSTPROCESS', None))

    def test_test_mode_cannot_be_disabled(self):
        self.assertTrue(pipeline.parse_args([]).test_mode)
        with self.assertRaises(ValueError):
            pipeline.main(test_mode=False)
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            pipeline.parse_args(['--enable-decisions'])


if __name__ == '__main__':
    unittest.main()
