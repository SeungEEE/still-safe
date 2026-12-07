"""Stage-3 pixel equivalence, snapshot lifetime and demand/caching contracts."""
import copy
import itertools
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from common import mjpeg
from hand import imx500_angle_integrated_320 as pipeline
from hand.tools.angle_zone_preview import Motion
from hand.runtime.angle_zone_runtime import AngleZoneTracker, draw_zones
from hand.tools.benchmark_angle_runtime import legacy_draw, legacy_masks, synthetic_outputs


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.random.default_rng(42).integers(
            0, 256, (480, 640, 3), dtype=np.uint8)
        self.motion = Motion("stationary", (30, 135))

    def test_raster_and_overlay_equal_legacy_across_325_poses(self):
        tracker = AngleZoneTracker()
        # Includes all 9 calibration points, fractional interpolation, clipping
        # at image borders, and rasterized shared boundaries.
        for pan in np.arange(5, 65.1, 2.5):
            for tilt in np.arange(120, 150.1, 2.5):
                with self.subTest(pan=pan, tilt=tilt):
                    tracker.update(self.frame, Motion("moving", (float(pan), float(tilt))))
                    self.assertTrue(tracker.zones.valid)
                    self.assertEqual(tracker._visuals, {})
                    expected = legacy_masks(self.frame, tracker.zones)
                    actual = (tracker.danger, tracker.warning,
                              tracker.overlay, tracker.overlay_mask)
                    for old, new in zip(expected, actual):
                        np.testing.assert_array_equal(old, new)
                    self.assertEqual(tracker.danger.dtype, np.bool_)
                    self.assertEqual(tracker.warning.dtype, np.bool_)

    def test_full_preview_pixels_equal_legacy_for_motion_and_hand_counts(self):
        tracker = AngleZoneTracker()
        for state in ("moving", "stationary"):
            for angles in ((5, 120), (30, 135), (47.5, 142.5), (65, 150)):
                tracker.update(self.frame, Motion(state, angles))
                for hands in (0, 1, 2, 4):
                    mask, boxes, keep = pipeline.restore_hand_mask(
                        synthetic_outputs(hands), self.frame.shape[:2])
                    tracker.classify(mask)
                    # Supply independently rasterized legacy overlay to reference.
                    old = Mock()
                    old.danger, old.warning, old.overlay, old.overlay_mask = legacy_masks(
                        self.frame, tracker.zones)
                    old.angles, old.mode, old.candidate = tracker.angles, tracker.mode, tracker.candidate
                    with patch.object(pipeline, 'draw_zones', side_effect=lambda f, t: legacy_draw(f, old)):
                        expected = pipeline.draw_preview(self.frame, mask, boxes, keep, tracker, None)
                    actual = pipeline.draw_preview(self.frame, mask, boxes, keep, tracker, None)
                    np.testing.assert_array_equal(actual, expected)

    def test_lazy_visual_cache_shared_only_with_matching_snapshots(self):
        tracker = AngleZoneTracker().update(self.frame, self.motion)
        first = copy.copy(tracker)
        self.assertEqual(tracker._visuals, {})
        old_overlay = first.overlay
        second = copy.copy(tracker)
        self.assertIs(second.overlay, old_overlay)
        tracker.update(self.frame, Motion("moving", (31, 135)))
        self.assertEqual(tracker._visuals, {})
        self.assertIs(first.overlay, old_overlay)
        self.assertIsNot(tracker.overlay, old_overlay)
        tracker.invalidate()
        self.assertIsNone(tracker.overlay)
        self.assertIsNone(tracker.overlay_mask)
        self.assertIs(first.overlay, old_overlay)
        np.testing.assert_array_equal(draw_zones(self.frame, first), legacy_draw(self.frame, first))

    def test_jpeg_identity_cache_thread_safety_and_new_array(self):
        getter = Mock(return_value=self.frame)
        source = pipeline.make_jpeg_source(getter, "TEST")
        with patch.object(cv2, 'imencode', wraps=cv2.imencode) as encode:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: source(), range(12)))
            self.assertEqual(encode.call_count, 1)
            self.assertTrue(all(result is results[0] for result in results))
            # A new generation must encode even if pixels happen to be equal.
            getter.return_value = self.frame.copy()
            self.assertEqual(source(), results[0])
            self.assertEqual(encode.call_count, 2)
            self.assertEqual(source(), results[0])
            self.assertEqual(encode.call_count, 2)
        expected = cv2.imencode('.jpg', self.frame, [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes()
        self.assertEqual(results[0], expected)

    def test_failed_jpeg_is_retried_and_none_is_not_encoded(self):
        getter = Mock(return_value=None)
        source = pipeline.make_jpeg_source(getter, "TEST")
        with patch.object(cv2, 'imencode', return_value=(False, None)) as encode:
            self.assertIsNone(source())
            encode.assert_not_called()
            getter.return_value = self.frame
            self.assertIsNone(source())
            self.assertIsNone(source())
            self.assertEqual(encode.call_count, 2)

    def test_no_viewers_skip_submit_and_pending_render(self):
        camera = Mock()
        worker = pipeline.PreviewWorker(camera)
        tracker = AngleZoneTracker().update(self.frame, self.motion)
        args = (self.frame, np.zeros((480, 640), bool), np.empty((0, 4)), [], tracker, None)
        worker.has_viewers = lambda: False
        worker.submit(*args)
        self.assertIsNone(worker.pending)
        worker.has_viewers = lambda: True
        worker.submit(*args)

        def disconnected():
            worker.stop_event.set()
            return False

        worker.has_viewers = disconnected
        with patch.object(pipeline, 'draw_preview') as draw:
            worker.run()
        draw.assert_not_called()
        camera.set_view.assert_not_called()

    def test_server_exposes_locked_viewer_demand_without_encoding(self):
        hub = mjpeg._Hub()
        with patch.object(mjpeg, '_Hub', return_value=hub), \
                patch.object(mjpeg, '_Server') as server, \
                patch.object(mjpeg.threading, 'Thread'), patch('builtins.print'):
            result = mjpeg.start_mjpeg_server(Mock(), port=8001)
        self.assertIs(result, server.return_value)
        self.assertFalse(result.has_viewers())
        hub.viewers = 2
        self.assertTrue(result.has_viewers())
        hub.viewers = 0
        self.assertFalse(result.has_viewers())

    def test_thread_defaults_unchanged_and_diagnostics_need_no_hardware(self):
        with patch.object(pipeline, 'report_threads') as report:
            pipeline.main(thread_info=True)
        report.assert_called_once_with(None)
        with patch.object(cv2, 'setNumThreads') as set_threads, patch('builtins.print'):
            pipeline.report_threads()
        set_threads.assert_not_called()
        with patch.object(cv2, 'setNumThreads') as set_threads, patch('builtins.print'):
            pipeline.report_threads(1)
        set_threads.assert_called_once_with(1)
        with self.assertRaises(ValueError):
            pipeline.report_threads(0)

    def test_five_second_log_path_including_motion_rebuild(self):
        from hand.tests.test_angle_integrated import AngleIntegrationTests
        fixture = AngleIntegrationTests()
        fixture.setUp()
        def timed_mock(*args, **kwargs):
            mock = Mock(*args, **kwargs)
            mock.take_timings.return_value = []
            return mock

        with patch('hand.tests.test_angle_integrated.Mock', side_effect=timed_mock), \
                patch.object(pipeline.time, 'perf_counter', side_effect=itertools.count()):
            fixture._exercise_main(post_motion=Motion('moving', (31, 135)))


if __name__ == '__main__':
    unittest.main()
