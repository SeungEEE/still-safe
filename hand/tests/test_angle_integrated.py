"""IMX500 출력 복원, 구역 마스크, 실행기와 관제의 통합 동작을 검증한다.

장비 없이 python3 -m unittest hand.tests.test_angle_integrated로 실행한다.
"""
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from hand import imx500_angle_integrated_320 as pipeline
from hand.runtime.angle_zone_runtime import AngleZoneTracker, draw_zones, read_motion
from hand.tools.angle_zone_preview import Motion
from hand.runtime.angle_zones import (AngleZones, DEFAULT_PATH, ZoneResult,
                             adjust_zone_polygons, correction_settings, zones_error)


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
                raw = model.interpolate(*pair)
                expected = adjust_zone_polygons(raw.inner, raw.middle)[0]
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
        with patch('hand.runtime.angle_zone_runtime.correction_settings', return_value=(0,)*7):
            tracker.update(self.frame, self.motion)
        mask = np.zeros((480, 640), bool)
        mask[110, 30] = True  # shared edge, tuning disabled
        tracker.classify(mask)
        self.assertEqual(tracker.candidate, ('inner', 1, 0))

    def test_visualization_uses_same_raster_as_overlap(self):
        self.tracker.update(self.frame, self.motion)
        vis = draw_zones(self.frame, self.tracker)
        np.testing.assert_array_equal(vis[:, :, 2] > 0,
                                      self.tracker.danger | self.tracker.warning)
        np.testing.assert_array_equal(vis[:, :, 1] > 0, self.tracker.warning)
        self.assertFalse(self.frame.any())

    def test_motion_and_range_failures_clear_previous_candidate(self):
        cases = [Motion(),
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
        from hand.legacy.imx500_tape_integrated_320 import restore_hand_mask
        for scores in [.9, .1]:
            data = outputs()
            data[1][0] = scores
            actual = pipeline.restore_hand_mask(data, (480, 640))
            expected = restore_hand_mask(data, (480, 640))
            for a, b in zip(actual, expected):
                np.testing.assert_array_equal(a, b)

    def test_confidence_default_override_and_invalid_values(self):
        self.assertEqual(pipeline.CONF, .75)
        self.assertEqual(pipeline.parse_args([]).conf, pipeline.CONF)
        self.assertEqual(pipeline.parse_args(['--conf', '.6']).conf, .6)
        data = outputs()
        data[1][0] = .65
        self.assertFalse(pipeline.restore_hand_mask(data, (480, 640))[0].any())
        self.assertTrue(pipeline.restore_hand_mask(data, (480, 640), conf=.6)[0].all())
        data[1][0] = .7
        self.assertFalse(pipeline.restore_hand_mask(data, (480, 640))[0].any())
        data[1][0] = .75
        self.assertTrue(pipeline.restore_hand_mask(data, (480, 640))[0].all())
        for value in ('-.1', '1.1', 'nan', 'inf', 'bad'):
            with self.subTest(value=value):
                with self.assertRaises(SystemExit), patch('sys.stderr'):
                    pipeline.parse_args(['--conf', value])
                with self.assertRaises(ValueError):
                    pipeline.main(conf=value)

    def test_mask_filters_crops_and_merges_all_hands_before_one_final_resize(self):
        boxes = np.array([[0, 0, 160, 160], [80, 80, 240, 240],
                          [-10, 240, 330, 330], [0, 0, 320, 320],
                          [0, 0, 320, 320], [0, 0, float('nan'), 320]], float)
        data = [boxes, np.array([.75, .8, .9, .749, .99, .99]),
                np.array([0, 0, 0, 0, 1, 0]), np.ones((6, 1)),
                np.ones((1, 80, 80))]
        expected_small = np.zeros((320, 320), np.uint8)
        expected_small[:160, :160] = 1
        expected_small[80:240, 80:240] = 1
        expected_small[240:, :] = 1
        expected = cv2.resize(expected_small, (640, 480), interpolation=cv2.INTER_NEAREST)
        with patch.object(pipeline.cv2, 'resize', wraps=cv2.resize) as resize:
            mask, _, keep = pipeline.restore_hand_mask(data, (480, 640))
        np.testing.assert_array_equal(keep, [0, 1, 2])
        np.testing.assert_array_equal(mask, expected.astype(bool))
        self.assertEqual([c.args[1] for c in resize.call_args_list],
                         [(320, 320)] * 3 + [(640, 480)])
        np.testing.assert_array_equal(resize.call_args.args[0], expected_small)

    def test_no_hands_skips_reconstruction_and_resize(self):
        data = outputs()
        data[1][0] = .69
        data[3], data[4] = Mock(), Mock()
        with patch.object(pipeline.cv2, 'resize') as resize:
            mask, _, keep = pipeline.restore_hand_mask(data, (480, 640))
        self.assertFalse(mask.any())
        self.assertEqual(mask.shape, (480, 640))
        self.assertEqual(keep.size, 0)
        data[4].reshape.assert_not_called()
        resize.assert_not_called()

    def _exercise_main(self, *, post_motion=None, received_at=0., conf=pipeline.CONF):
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
        fake_mqtt = types.ModuleType('hand.runtime.hand_mqtt_runtime')
        fake_mqtt.HandMQTT = Mock(return_value=sender)
        server = Mock()
        with patch.dict('sys.modules', {'picamera2': fake_picamera,
                                       'picamera2.devices': fake_device,
                                       'hand.runtime.hand_mqtt_runtime': fake_mqtt}), \
             patch.object(pipeline, 'CameraWorker', return_value=worker), \
             patch.object(pipeline, 'PreviewWorker', return_value=preview), \
             patch.object(pipeline, 'make_jpeg_source', return_value=Mock()), \
             patch.object(pipeline, 'read_motion', side_effect=[self.motion, post_motion or self.motion]), \
             patch.object(pipeline, 'start_mjpeg_server', return_value=server) as start, \
             patch.object(pipeline, 'restore_hand_mask', wraps=pipeline.restore_hand_mask) as restore, \
             patch.object(pipeline.time, 'sleep'), \
             patch.object(pipeline.time, 'monotonic', side_effect=[0., 0., 0., 0., 3.]), \
             patch('builtins.print'):
            pipeline.main(conf=conf)
        fake_mqtt.HandMQTT.assert_called_once_with(test_mode=True)
        self.assertEqual(restore.call_args.kwargs['conf'], conf)
        self.assertEqual([c.kwargs['port'] for c in start.call_args_list], [8000, 8001])
        candidate = snapshots[0][1]
        if candidate is None:
            sender.update.assert_not_called()
            self.assertGreaterEqual(sender.invalidate.call_count, 3)
            self.assertIsNone(preview.submit.call_args_list[0].args[-1])
        else:
            sender.update.assert_called_once_with(
                candidate[0], 1, candidate[1], candidate[2],
                signal={'inner': False, 'middle': candidate[2] > 0},
                observed_at=received_at)
            self.assertGreaterEqual(sender.invalidate.call_count, 2)
            self.assertEqual(preview.submit.call_args_list[0].args[-1], candidate[0])
        self.assertIsNone(preview.submit.call_args_list[1].args[-1])
        sender.close.assert_called_once()
        camera.close.assert_called_once()
        self.assertEqual(snapshots[-1], ('SOURCE STALE', None))
        return snapshots

    def test_main_ports_offline_and_inference_stall_cleanup(self):
        snapshots = self._exercise_main()
        self.assertEqual(snapshots[0][1][0], 'inner')

    def test_main_passes_confidence_override_to_restoration(self):
        self._exercise_main(conf=.6)

    def test_main_rejects_stale_inference_packet(self):
        snapshots = self._exercise_main(received_at=-3.)
        self.assertEqual(snapshots[0], ('INFERENCE OUTPUT STALE', None))

    def test_main_rechecks_motion_after_mask_reconstruction(self):
        snapshots = self._exercise_main(post_motion=Motion('moving', (31, 135)))
        self.assertIn('MOTION CHANGED DURING POSTPROCESS', snapshots[0][0])
        self.assertEqual(snapshots[0][1][0], 'inner')

    def test_trial_preview_candidate_status_colors_and_actual_hand_counts(self):
        # No physical verifier: operation stays disabled even when the image is red.
        decisions = pipeline.AngleDecisionRuntime()
        self.tracker.update(self.frame, self.motion)
        outside = ~(self.tracker.danger | self.tracker.warning)
        for mask, count, zone, label, color, banner_color in (
            (np.zeros((480, 640), bool), 0, 'none', 'NO HAZARD DETECTED', (40, 150, 40), (0, 160, 0)),
            (outside, 1, 'visible', 'NO HAZARD DETECTED', (40, 150, 40), (0, 160, 0)),
            (self.tracker.warning, 1, 'middle', 'WARNING', (0, 165, 255), (0, 145, 255)),
            (self.tracker.danger, 1, 'inner', 'DANGER', (30, 30, 220), (0, 0, 230)),
            (self.tracker.danger, 2, 'inner', 'DANGER', (30, 30, 220), (0, 0, 230)),
            # A detected hand can have an empty reconstructed mask.
            (np.zeros((480, 640), bool), 1, 'none', 'NO HAZARD DETECTED', (40, 150, 40), (0, 160, 0)),
        ):
            with self.subTest(zone=zone, hands=count):
                self.tracker.classify(mask)
                self.assertEqual(self.tracker.candidate[0], zone)
                result = decisions.evaluate(self.tracker, self.frame, self.motion, 10., 10.)
                self.assertIsNone(result)
                self.assertIsNone(decisions.signal)
                self._assert_preview(mask, count, self.motion, label, color, banner_color)

    def _assert_preview(self, mask, count, motion, label, color, banner_color):
        before = self.frame.copy()
        candidate = self.tracker.candidate
        boxes = np.tile([30., 100., 100., 200.], (count, 1))
        with patch.object(pipeline.cv2, 'putText', wraps=cv2.putText) as text, \
             patch.object(pipeline.cv2, 'rectangle', wraps=cv2.rectangle) as rectangle, \
             patch.object(pipeline.cv2, 'drawContours', wraps=cv2.drawContours) as contours:
            pipeline.draw_preview(self.frame, mask, boxes, list(range(count)), self.tracker,
                                  pipeline.preview_zone(self.tracker, motion, 10., 10.))
        self.assertEqual(text.call_args.args[1], f'{label} | Hands: {count}')
        self.assertEqual(text.call_args.args[3:5], (cv2.FONT_HERSHEY_SIMPLEX, .65))
        self.assertEqual(rectangle.call_args.args[1], (10, 10))
        self.assertEqual(rectangle.call_args.args[3], banner_color)
        self.assertEqual(contours.call_args.args[3], color)
        self.assertEqual(len(rectangle.call_args_list), count + 1)
        for call in rectangle.call_args_list[:-1]:
            self.assertEqual(call.args[3], color)
        # The existing status banner is the only text in the control-room view.
        self.assertEqual(text.call_count, 1)
        self.assertIs(self.tracker.candidate, candidate)
        np.testing.assert_array_equal(self.frame, before)

    def test_preview_unavailable_for_moving_invalid_and_missing_candidate(self):
        mask = np.ones((480, 640), bool)
        for motion in (Motion('moving', (30, 135)), Motion(),
                       Motion('stationary', (66, 135)),
                       Motion('stationary', (30, 135), 'stale/future motion timestamp')):
            with self.subTest(motion=motion):
                self.tracker.update(self.frame, motion)
                self.tracker.classify(mask)
                # Moving geometry can still have a candidate; it must stay gray.
                self._assert_preview(mask, 1, motion, 'UNAVAILABLE',
                                     (100, 100, 100), (100, 100, 100))
        for invalidation in ('INFERENCE OUTPUT STALE', 'SOURCE STALE', 'INVALID HAND MASK'):
            with self.subTest(invalidation=invalidation):
                self.tracker.update(self.frame, self.motion)
                self.tracker.classify(mask)
                self.tracker.invalidate(invalidation)
                self._assert_preview(mask, 1, self.motion, 'UNAVAILABLE',
                                     (100, 100, 100), (100, 100, 100))
        self.tracker.update(self.frame, self.motion)
        self._assert_preview(mask, 1, self.motion, 'UNAVAILABLE',
                             (100, 100, 100), (100, 100, 100))
        self.tracker.classify(mask)
        for received_at in (7., 8., 10.1, float('nan')):
            with self.subTest(received_at=received_at):
                self.assertIsNone(pipeline.preview_zone(
                    self.tracker, self.motion, received_at, 10.))

    def test_cache_reuses_geometry_masks_and_overlay_but_never_candidate(self):
        model = Mock(wraps=AngleZones())
        tracker = AngleZoneTracker(model)
        tracker.update(self.frame, self.motion)
        before = (tracker.zones, tracker.danger, tracker.warning, tracker.overlay)
        tracker.classify(np.ones((480, 640), bool))
        tracker.update(self.frame, Motion('moving', (30., 135.)))
        for old, new in zip(before, (tracker.zones, tracker.danger, tracker.warning, tracker.overlay)):
            self.assertIs(old, new)
        self.assertIsNone(tracker.candidate)
        self.assertIn('EXPECTED ONLY', tracker.mode)
        tracker.classify(np.ones((480, 640), bool))
        self.assertEqual(tracker.candidate[0], 'inner')
        tracker.update(self.frame, self.motion)
        self.assertIs(tracker.danger, before[1])
        self.assertEqual(model.interpolate.call_count, 1)
        self.assertEqual((tracker.cache_hits, tracker.cache_misses), (2, 1))
        tracker.update(self.frame, Motion('stationary', (31, 135)))
        self.assertIsNot(tracker.danger, before[1])
        mask = tracker.danger
        with patch('hand.runtime.angle_zones.BOUNDARY_LEFT_OFFSET', -24):
            tracker.update(self.frame, Motion('stationary', (31, 135)))
        self.assertIsNot(mask, tracker.danger)

    def test_cache_invalidated_by_expiry_bad_input_size_and_bad_hand(self):
        for action in (
            lambda t: t.update(self.frame, Motion(reason='stale/future motion timestamp')),
            lambda t: t.update(self.frame, Motion('stationary', (float('nan'), 135))),
            lambda t: t.update(self.frame[:240], self.motion),
            lambda t: t.classify(np.zeros((240, 320), bool)),
        ):
            self.tracker.update(self.frame, self.motion)
            old = self.tracker.danger
            self.tracker.classify(old)
            action(self.tracker)
            self.assertIsNone(self.tracker.danger)
            self.assertIsNone(self.tracker.candidate)
            self.tracker.update(self.frame, self.motion)
            self.assertIsNot(old, self.tracker.danger)

    def test_local_tuning_and_boundary_y_preserved_independently(self):
        self.assertEqual(correction_settings(), (-35, 100, 30, 0, 10, -25, 0))
        model = AngleZones()
        for p in (5, 17.5, 30, 47.5, 65):
            for t in (120, 127.5, 135, 142.5, 150):
                raw = model.interpolate(p, t)
                baseline = adjust_zone_polygons(raw.inner, raw.middle, (-35, 100, 30, 0, 10, 0, 0))
                inner, middle = adjust_zone_polygons(raw.inner, raw.middle)
                self.assertEqual(inner[2], (raw.inner[2][0]-30, raw.inner[2][1]-35-25))
                self.assertEqual(inner[1], (raw.inner[1][0], raw.inner[1][1]-35))
                self.assertEqual(inner[1], middle[0])
                self.assertEqual(inner[2], middle[3])
                self.assertEqual(inner[0], baseline[0][0])
                self.assertEqual(inner[3], baseline[0][3])
                self.assertEqual(middle[1:3], baseline[1][1:3])
                self.assertFalse(zones_error(raw.inner, raw.middle))
                self.assertFalse(zones_error(inner, middle))
        # Nonzero right expansion remains available and keeps both endpoints shared.
        raw = model.interpolate(30, 135)
        inner, middle = adjust_zone_polygons(raw.inner, raw.middle, (-30, 100, 30, 20, 50, -25, 0))
        self.assertEqual(inner[1][0], raw.inner[1][0]+20)
        self.assertEqual(inner[1], middle[0])
        self.assertFalse(zones_error(inner, middle))

    def test_preview_and_runtime_use_identical_corrected_polygons_and_raster(self):
        from hand.tools.angle_zone_preview import PreviewModel, clip_polygon
        model = PreviewModel(AngleZones())
        for angles in ((5, 120), (30, 135), (65, 150), (17.5, 142.5)):
            motion = Motion('moving', angles)
            state = model.update(motion)
            self.tracker.update(self.frame, motion)
            self.assertEqual(state.adjusted, self.tracker.zones)
            masks = []
            for polygon in (state.adjusted.inner, state.adjusted.middle):
                mask = np.zeros((480, 640), np.uint8)
                cv2.fillPoly(mask, [np.rint(clip_polygon(polygon)).astype(np.int32)], 1)
                masks.append(mask.astype(bool))
            np.testing.assert_array_equal(masks[0], self.tracker.danger)
            np.testing.assert_array_equal(masks[1] & ~masks[0], self.tracker.warning)

    def test_corrected_half_degree_sweep_and_invalid_corrected_geometry(self):
        model = AngleZones()
        from hand.runtime.angle_zones import corrected_zones
        for p in range(10, 131):
            for t in range(240, 301):
                raw = model.interpolate(p / 2, t / 2)
                self.assertTrue(raw.valid)
                self.assertTrue(corrected_zones(raw, correction_settings()).valid,
                                (p / 2, t / 2))
        with patch('hand.runtime.angle_zones.BOUNDARY_LEFT_OFFSET', -10000):
            self.tracker.update(self.frame, self.motion)
        self.assertFalse(self.tracker.zones.valid)
        self.assertIsNone(self.tracker.danger)

    def test_cached_overlay_matches_old_blending_pixel_for_pixel(self):
        frame = np.random.default_rng(42).integers(0, 256, self.frame.shape, dtype=np.uint8)
        self.tracker.update(frame, self.motion)
        expected = frame.copy()
        for mask, color in ((self.tracker.danger, (0, 0, 255)),
                            (self.tracker.warning, (0, 255, 255))):
            blended = cv2.addWeighted(expected, .8, np.full_like(frame, color), .2, 0)
            expected[mask] = blended[mask]
        actual = draw_zones(frame, self.tracker)
        np.testing.assert_array_equal(actual, expected)

    def test_cached_motion_still_checks_freshness_and_atomic_replacement(self):
        import os
        from hand.tools.angle_zone_preview import _motion_cache
        _motion_cache.clear()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'motion.json'
            def write(target, pan=30):
                target.write_text(json.dumps(dict(state='moving', timestamp=100,
                                                 angles=dict(pan=pan, tilt=135))))
            write(path)
            with patch('json.load', wraps=json.load) as load:
                self.assertEqual(read_motion(path, now=100).angles, (30, 135))
                self.assertEqual(read_motion(path, now=100.5).angles, (30, 135))
                self.assertIsNone(read_motion(path, now=101.1).angles)
                self.assertEqual(load.call_count, 1)
                replacement = path.with_suffix('.tmp')
                write(replacement, 31)
                os.replace(replacement, path)
                self.assertEqual(read_motion(path, now=100.5).angles, (31, 135))
                self.assertEqual(load.call_count, 2)
                path.unlink()
                self.assertIsNone(read_motion(path, now=100.5).angles)

    def test_mode_is_explicit_and_defaults_to_trial(self):
        self.assertTrue(pipeline.parse_args([]).test_mode)
        self.assertTrue(pipeline.parse_args(['--test-mode']).test_mode)
        self.assertFalse(pipeline.parse_args(['--operational']).test_mode)
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            pipeline.parse_args(['--test-mode', '--operational'])
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            pipeline.parse_args(['--enable-decisions'])


if __name__ == '__main__':
    unittest.main()
