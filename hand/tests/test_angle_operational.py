"""No hardware/network: operational observations and real Pi C restart ownership."""
import json
import sys
import types
import unittest
from unittest.mock import Mock, patch

import numpy as np

from hand import imx500_angle_integrated_320 as pipeline
from hand.tools.angle_zone_preview import Motion
from hand.runtime.angle_zones import CalibrationError
from hand.tests.test_angle_integrated import outputs
from hand.tests import test_runtime as harness
from central.test_core import Sim, HAND
from common.messages import SCHEMA, check


class OperationalRunnerTests(unittest.TestCase):
    def test_camera_worker_pairs_motion_with_the_output_request(self):
        camera, device = Mock(), Mock()
        worker = pipeline.CameraWorker(camera, device, motion_file='trial-motion')
        requests = [Mock(), Mock()]
        camera.capture_request.side_effect = requests
        for request in requests:
            request.make_array.return_value = np.zeros((480, 640, 3), np.uint8)
        requests[1].release.side_effect = worker.stop_event.set
        inference = outputs()
        device.get_outputs.side_effect = [inference, None]
        motion = Motion('moving', (30, 135), timestamp=100.)
        with patch.object(pipeline, 'read_motion', return_value=motion) as read, \
             patch.object(pipeline.time, 'monotonic', side_effect=[9., 10., 10.01, 10.02, 10.03, 10.04]):
            worker.run()
        self.assertIsNone(worker.error)
        read.assert_called_once_with('trial-motion')
        self.assertEqual(worker.version, 1)
        self.assertEqual(worker.packet[2:], (10., motion, 10.01))
        self.assertIs(worker.packet[3], motion)
        self.assertIsNot(worker.packet[1], worker.latest_frame)
        for request in requests:
            request.release.assert_called_once_with()

    def run_pipeline(self, *, test_mode=False, fault=None, isolated_mqtt_trial=False):
        sender, worker, preview, camera, device = [Mock() for _ in range(5)]
        sender.connected = types.SimpleNamespace(is_set=lambda: True)
        clock = [10.]
        timeline = (10., 10.25, 10.5, 10.75, 11., 11.1, 11.2)
        if fault == 'interrupted':
            timeline = timeline[:-1] + (13.2,)
        if fault in ('wait', 'wait_moving', 'wait_motion_fault'):
            timeline += (11.3,)
        if fault == 'return_to_same_pose':
            timeline += (11.5, 11.75, 12., 12.25, 12.5, 12.6)
        times = iter(timeline)
        frame = np.zeros((480, 640, 3), np.uint8)
        motion = Motion('stationary', (30, 135))
        reads = [0]

        def read(*args):
            reads[0] += 1
            if clock[0] == 11.2:
                if fault == 'postprocess_angles':
                    tilt = 122.0650953054428 if reads[0] % 2 else 120.56601778507232
                    return Motion('moving', (42.59583935737607, tilt))
                if (fault == 'wait_motion_fault'
                        or (fault == 'postprocess_motion_fault' and reads[0] % 2 == 0)
                        or (fault == 'capture_motion_fault' and reads[0] % 2 == 1)):
                    return Motion('moving', reason='stale/future motion timestamp')
                if fault in ('moving', 'moving_clear', 'moving_visible', 'return_to_same_pose', 'wait_moving'):
                    return Motion('moving', (30, 135))
                if fault == 'missing':
                    return Motion()
                if fault == 'range':
                    return Motion('stationary', (66, 135))
                if fault == 'postprocess' and reads[0] % 2 == 0:
                    return Motion('moving', (31, 135))
            return motion

        def next_result():
            try:
                clock[0] = next(times)
            except StopIteration:
                raise KeyboardInterrupt
            if fault == 'interrupted' and clock[0] == 13.2:
                return None
            if clock[0] == 11.2:
                if fault == 'exception':
                    raise RuntimeError('camera failed')
                if fault in ('wait', 'wait_moving', 'wait_motion_fault'):
                    return None
            received = clock[0] - (3 if fault == 'stale' and clock[0] == 11.2 else 0)
            inference = outputs()
            if fault == 'no_hands' or (fault in ('clear', 'moving_clear') and clock[0] == 11.2):
                inference[1][:] = 0
            if isolated_mqtt_trial:
                return inference, frame, received, read(), clock[0]
            return inference, frame, received

        options = dict(test_mode=test_mode)
        if isolated_mqtt_trial:
            options.update(isolated_mqtt_trial=True, confirm_roller_power_isolated=True)
        original_restore = pipeline.restore_hand_mask
        def restore(*args, **kwargs):
            if fault == 'mask' and clock[0] == 11.2:
                return np.zeros((320, 320), bool), np.empty((0, 4)), []
            if fault == 'moving_visible' and clock[0] == 11.2:
                tracker = pipeline.AngleZoneTracker()
                tracker.update(frame, Motion('moving', (30, 135)))
                mask = ~(tracker.danger | tracker.warning)
                return mask, np.zeros((1, 4)), [0]
            return original_restore(*args, **kwargs)

        worker.next_result.side_effect = next_result
        fake_camera = types.ModuleType('picamera2')
        fake_camera.Picamera2 = Mock(return_value=camera)
        fake_device = types.ModuleType('picamera2.devices')
        fake_device.IMX500 = Mock(return_value=device)
        fake_mqtt = types.ModuleType('hand.runtime.hand_mqtt_runtime')
        fake_mqtt.HandMQTT = Mock(return_value=sender)
        with patch.dict(sys.modules, {'picamera2': fake_camera,
                                     'picamera2.devices': fake_device,
                                     'hand.runtime.hand_mqtt_runtime': fake_mqtt}), \
                patch.object(pipeline, 'CameraWorker', return_value=worker), \
                patch.object(pipeline, 'PreviewWorker', return_value=preview), \
                patch.object(pipeline, 'start_mjpeg_server', return_value=Mock()) as start, \
                patch.object(pipeline, 'make_jpeg_source'), \
                patch.object(pipeline, 'restore_hand_mask', side_effect=restore), \
                patch.object(pipeline, 'read_motion', side_effect=read), \
                patch.object(pipeline.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(pipeline.time, 'sleep'), patch('builtins.print') as log:
            if fault == 'exception':
                with self.assertRaisesRegex(RuntimeError, 'camera failed'):
                    pipeline.main(**options)
            else:
                try:
                    pipeline.main(**options)
                except CalibrationError:
                    fake_mqtt.HandMQTT.assert_not_called()
                    camera.create_preview_configuration.assert_not_called()
                    raise
        options = {'trace_validity': True} if isolated_mqtt_trial else {}
        fake_mqtt.HandMQTT.assert_called_once_with(
            test_mode=test_mode and not isolated_mqtt_trial, **options)
        self.assertEqual([c.kwargs['port'] for c in start.call_args_list], [8000, 8001])
        sender.close.assert_called_once()
        camera.close.assert_called_once()
        self.logs = [c.args[0] for c in log.call_args_list if c.args]
        return sender, preview

    def test_isolated_trial_requires_explicit_mode_and_power_confirmation(self):
        for argv in (['--isolated-mqtt-trial'], ['--confirm-roller-power-isolated'],
                     ['--operational', '--isolated-mqtt-trial', '--confirm-roller-power-isolated'],
                     ['--test-mode', '--isolated-mqtt-trial', '--confirm-roller-power-isolated']):
            with self.subTest(argv=argv), patch('sys.stderr'), self.assertRaises(SystemExit):
                pipeline.parse_args(argv)
        args = pipeline.parse_args(['--isolated-mqtt-trial', '--confirm-roller-power-isolated'])
        self.assertTrue(args.test_mode)
        self.assertTrue(args.isolated_mqtt_trial)
        for options in (dict(isolated_mqtt_trial=True),
                        dict(confirm_roller_power_isolated=True),
                        dict(test_mode=False, isolated_mqtt_trial=True,
                             confirm_roller_power_isolated=True)):
            with self.subTest(options=options), patch.object(pipeline, 'report_threads') as setup:
                with self.assertRaises(ValueError):
                    pipeline.main(**options)
                setup.assert_not_called()

    def test_isolated_trial_moving_overlap_and_guard(self):
        for fault, zone in (('moving_clear', 'none'), ('moving_visible', 'visible'),
                            ('moving', 'inner')):
            with self.subTest(fault=fault):
                sender, preview = self.run_pipeline(test_mode=True, fault=fault,
                                                    isolated_mqtt_trial=True)
                updates = sender.update.call_args_list
                self.assertEqual(len(updates), 7)
                self.assertEqual(updates[-1].args[0], zone)
                self.assertEqual(updates[-1].kwargs['signal']['inner'], zone == 'inner')
                self.assertEqual([c.kwargs['signal']['inner'] for c in updates[:2]], [False, True])
                guard = updates[-1].kwargs['validity_check']
                with patch.object(pipeline, 'read_motion', return_value=Motion('moving', (30, 135))):
                    self.assertIs(guard(), True)
                for motion, reason in (
                        (Motion(), 'motion_invalid'),
                        (Motion('moving', reason='stale/future motion timestamp'), 'motion_invalid'),
                        (Motion('moving', (66, 135)), 'angles outside calibration range')):
                    with patch.object(pipeline, 'read_motion', return_value=motion):
                        self.assertIn(reason, guard())
                for motion in (Motion('moving', (31, 135)), Motion('stationary', (30, 135))):
                    with patch.object(pipeline, 'read_motion', return_value=motion):
                        self.assertIs(guard(), True)
                with patch.object(pipeline, 'read_motion', return_value=Motion('moving', (30, 135))), \
                     patch.object(pipeline, 'correction_settings', return_value=()):
                    self.assertIn('correction_changed', guard())
                self.assertEqual(preview.submit.call_args.args[5], zone)
                self.assertTrue(any('isolated_mqtt_trial=True' in line for line in self.logs))

    def test_isolated_trial_invalid_inputs_never_publish_clear(self):
        for fault, reason in (
                ('missing', 'postprocess: motion_invalid'),
                ('range', 'angles outside calibration range'),
                ('mask', 'zone_or_mask_invalid (INVALID HAND MASK)'),
                ('stale', 'inference_output_stale'),
                ('interrupted', 'inference_wait_timeout'),
                ('postprocess_motion_fault', 'postprocess: motion_invalid'),
                ('capture_motion_fault', 'frame_motion='),
                ('wait_motion_fault', 'inference_wait: motion_invalid'),
                ('exception', 'pipeline_exception')):
            with self.subTest(fault=fault):
                sender, _ = self.run_pipeline(test_mode=True, fault=fault,
                                              isolated_mqtt_trial=True)
                self.assertEqual(sender.update.call_count, 7 if fault == 'wait_motion_fault' else 6)
                self.assertIn('invalidate', [c[0] for c in sender.method_calls[6:]])
                self.assertTrue(any('invalidated=' in line and reason in line for line in self.logs))

    def test_isolated_trial_keeps_frame_geometry_through_motion_changes(self):
        for fault, angles in (('postprocess', (30, 135)),
                              ('postprocess_angles', (42.59583935737607, 122.0650953054428))):
            with self.subTest(fault=fault):
                sender, preview = self.run_pipeline(test_mode=True, fault=fault,
                                                    isolated_mqtt_trial=True)
                self.assertEqual(sender.update.call_count, 7)
                self.assertEqual(sender.update.call_args.kwargs['observed_at'], 11.2)
                self.assertEqual(preview.submit.call_args.args[4].angles, angles)
                self.assertTrue(any('motion_changed=True' in line and 'live_angles=' in line
                                    for line in self.logs))
                self.assertEqual(sender.invalidate.call_count, 1)  # shutdown only

        sender, _ = self.run_pipeline(test_mode=True, fault='wait_moving',
                                      isolated_mqtt_trial=True)
        self.assertEqual(sender.update.call_count, 7)
        self.assertEqual(sender.invalidate.call_count, 1)

    def test_operational_settle_confirmation_and_current_clear(self):
        sender, preview = self.run_pipeline(fault='clear')
        self.assertEqual([c.kwargs['observed_at'] for c in sender.update.call_args_list],
                         [11., 11.1, 11.2])
        self.assertEqual([c.kwargs['signal']['inner'] for c in sender.update.call_args_list],
                         [False, True, False])
        self.assertEqual(sender.update.call_args.args[:4], ('none', 0, 0, 0))
        self.assertEqual(preview.submit.call_args.args[5], 'none')

    def test_startup_no_hands_is_valid_and_continuously_submitted(self):
        sender, preview = self.run_pipeline(fault='no_hands')
        self.assertEqual([c.args[5] for c in preview.submit.call_args_list],
                         [None, None, None, None, 'none', 'none', 'none'])
        self.assertEqual(sender.update.call_count, 3)
        for call in sender.update.call_args_list:
            self.assertEqual(call.args[:4], ('none', 0, 0, 0))
            self.assertEqual(call.kwargs['signal'], {'inner': False, 'middle': False})
        self.assertTrue(any('observation_valid=True' in line
                            and 'mqtt_connected=True' in line for line in self.logs))

    def test_removed_approval_options_and_operational_defaults(self):
        for option in ('--alignment-check', '--clearance-check', '--test-broker',
                       '--confirm-physical-isolation'):
            with self.subTest(option=option), patch('sys.stderr'), self.assertRaises(SystemExit):
                pipeline.parse_args(['--operational', option, 'unused'])
        args = pipeline.parse_args(['--operational'])
        self.assertFalse(args.test_mode)
        self.assertEqual(args.conf, .75)
        self.assertEqual(args.opencv_threads, 1)

    def test_existing_local_mode_submits_only_trial_decisions_without_settling(self):
        for fault in (None, 'moving', 'postprocess', 'wait_moving', 'no_hands'):
            with self.subTest(fault=fault):
                sender, preview = self.run_pipeline(test_mode=True, fault=fault)
                updates = sender.update.call_args_list
                self.assertEqual(len(updates), 7)
                self.assertEqual(updates[0].kwargs['observed_at'], 10.)
                self.assertFalse(updates[0].kwargs['signal']['inner'])
                self.assertEqual(updates[1].kwargs['signal']['inner'], fault != 'no_hands')
                self.assertTrue(all('validity_check' not in c.kwargs for c in updates))
                self.assertEqual(preview.submit.call_args.args[5],
                                 'none' if fault == 'no_hands' else 'inner')
                self.assertTrue(any('local_trial=True' in line for line in self.logs))
        for fault in ('missing', 'range', 'stale', 'interrupted'):
            with self.subTest(fault=fault):
                sender, preview = self.run_pipeline(test_mode=True, fault=fault)
                self.assertEqual(sender.update.call_count, 6)
                self.assertIsNone(preview.submit.call_args.args[5])

    def test_short_wait_does_not_invalidate_observation(self):
        sender, _ = self.run_pipeline(fault='wait')
        self.assertEqual([c.kwargs['observed_at'] for c in sender.update.call_args_list],
                         [11., 11.1, 11.3])
        calls = sender.method_calls
        first = next(i for i, c in enumerate(calls) if c[0] == 'update')
        self.assertEqual([c[0] for c in calls[first:]],
                         ['update', 'update', 'update', 'invalidate', 'close'])

    def test_motion_expiry_errors_and_return_require_settling(self):
        for fault in ('moving', 'missing', 'range', 'postprocess', 'stale',
                      'interrupted', 'exception', 'wait_moving'):
            with self.subTest(fault=fault):
                sender, preview = self.run_pipeline(fault=fault)
                self.assertEqual(sender.update.call_count, 2)
                if fault != 'exception':
                    self.assertIsNone(preview.submit.call_args.args[5])
                calls = sender.method_calls
                last = max(i for i, c in enumerate(calls) if c[0] == 'update')
                self.assertTrue(all(c[0] in ('invalidate', 'close') for c in calls[last+1:]))
        sender, preview = self.run_pipeline(fault='return_to_same_pose')
        self.assertEqual([c.kwargs['observed_at'] for c in sender.update.call_args_list],
                         [11., 11.1, 12.5, 12.6])
        self.assertTrue(all(c.args[5] is None for c in preview.submit.call_args_list[6:11]))
        self.assertEqual([c.kwargs['signal']['inner'] for c in sender.update.call_args_list],
                         [False, True, False, True])

    def test_calibration_error_prevents_operational_transport_start(self):
        with patch.object(pipeline, 'AngleZones', side_effect=CalibrationError('bad calibration')):
            with self.assertRaisesRegex(CalibrationError, 'bad calibration'):
                self.run_pipeline()


class PiCCompatibilityTests(unittest.TestCase):
    setUp = harness.CommunicationTests.setUp
    tick = harness.CommunicationTests.tick

    def test_trial_trace_distinguishes_observation_guard_and_expiry(self):
        self.sender.trace_validity = True
        self.sender._on_connect(self.client, None, None, 0, None)
        with patch('builtins.print') as log:
            self.sender.update('none', 0, 0, 0, observed_at=10., validity_check=lambda: True)
            self.tick(10.)
            settings = pipeline.correction_settings()
            self.sender.update('none', 0, 0, 0, observed_at=10.1,
                               validity_check=lambda: pipeline.trial_publish_check(None, settings))
            before = self.client.publish.call_count
            actual = Motion('moving', (42.59583935737607, 120.56601778507232))
            with patch.object(pipeline, 'read_motion', return_value=actual):
                self.tick(10.13)
            self.assertTrue(self.sender.decision_valid)
            self.assertEqual(self.client.publish.call_count, before)
            with patch.object(pipeline, 'read_motion', return_value=Motion()):
                self.tick(10.14)
            rejected = json.loads(self.client.publish.call_args.args[1])
            self.assertEqual((rejected['zone'], rejected['signal']['inner']), ('none', True))
            count = self.client.publish.call_count
            self.tick(10.26)
            self.assertEqual(self.client.publish.call_count, count)
            self.tick(12.2)
            expired = json.loads(self.client.publish.call_args.args[1])
            self.assertEqual((expired['zone'], expired['signal']['inner']), ('inner', True))
            self.assertTrue(self.sender.online)
            self.sender.update('none', 0, 0, 0, observed_at=12.3,
                               validity_check=Mock(side_effect=OSError('read failed')))
            self.tick(12.3)
        logs = [c.args[0] for c in log.call_args_list]
        self.assertTrue(any('validity_check: motion_invalid' in line
                            and 'received_at=10.100000' in line for line in logs))
        self.assertTrue(any('seq=1' in line and 'observed_inner=False' in line
                            and "sent_signal={'inner': True" in line for line in logs))
        self.assertTrue(any('reason=observation_expired' in line for line in logs))
        self.assertTrue(any('validity_check_exception' in line and 'read failed' in line for line in logs))

    def test_isolated_moving_trial_to_central_and_fail_safe(self):
        sim = self.simulation()
        frame = np.zeros((480, 640, 3), np.uint8)
        tracker = pipeline.AngleZoneTracker()
        decision = pipeline.AngleDecisionRuntime()
        # Successive command poses must still count distinct inner frames.
        sequence = ('none', 'visible', 'middle', 'inner', 'inner', 'none')
        for index, zone in enumerate(sequence):
            now = 10. + index * .1
            motion = Motion('moving', (30 + index, 135))
            tracker.update(frame, motion)
            masks = {'none': np.zeros((480, 640), bool),
                     'visible': ~(tracker.danger | tracker.warning),
                     'middle': tracker.warning, 'inner': tracker.danger}
            tracker.classify(masks[zone])
            result = decision.evaluate_trial(tracker, motion, now, now)
            self.sender.update(result[0], int(zone != 'none'), result[1], result[2],
                               observed_at=now, signal=decision.signal,
                               validity_check=lambda: True)
            self.tick(now)
            publications = self.client.publish.call_args_list
            packet_call = next(c for c in publications if c.args[0] == HAND)
            packet = json.loads(packet_call.args[1])
            self.assertIsNone(check(packet, SCHEMA[HAND]))
            self.assertEqual(packet_call.kwargs, {'qos': 0, 'retain': False})
            self.assertEqual(packet['zone'], zone)
            self.assertEqual(packet['signal']['inner'], index == 4)
            self.assertNotIn('offline', [c.args[1] for c in publications
                                        if c.args[0] == self.sender.STATUS_TOPIC])
            self.feed_publications(sim)
            sim.run(.1)
            if index in (0, 1):
                self.assertEqual(sim.level, (0, 'safe'))
            if index == 4:
                self.assertEqual(sim.level, (3, 'hand_inner'))
        self.assertTrue(self.sender.online)
        # Guard failure preserves displayed observation, but vetoes restart.
        self.sender.invalidate()
        self.tick(10.6)
        self.feed_publications(sim)
        sim.central.cmd_start = True
        sim.run(.1)
        self.assertEqual(sim.level, (3, 'hand_inner'))
        self.tick(12.5)
        packet = json.loads(self.client.publish.call_args.args[1])
        self.assertEqual(packet['zone'], 'inner')
        self.assertTrue(packet['signal']['inner'])
        self.feed_publications(sim)
        sim.run(.1)
        self.assertTrue(self.sender.online)
        self.assertEqual(sim.level, (3, 'hand_inner'))
        self.sender._on_disconnect(self.client, None, None, 1, None)
        sim.run(3.1)
        self.assertEqual(sim.level, (3, 'device_error'))
        self.sender._on_connect(self.client, None, None, 0, None)
        self.tick(12.6)
        packet = json.loads(self.client.publish.call_args_list[-2].args[1])
        self.assertTrue(packet['signal']['inner'])
        self.assertNotIn('START', sim.esp.sent)
        self.assertNotIn('UNLOCK', sim.esp.sent)

    def test_moving_telemetry_and_invalid_gaps_never_allow_c_restart(self):
        sim = self.simulation()
        for index, zone in enumerate(('none', 'visible', 'middle', 'inner', 'none')):
            now = 10. + index * .1
            self.sender.update(zone, int(zone != 'none'), int(zone == 'inner'),
                               int(zone == 'middle'), observed_at=now,
                               signal={'inner': True, 'middle': zone == 'middle'})
            self.tick(now)
            self.feed_publications(sim)
            sim.central.cmd_start = True
            sim.run(.1)
            self.assertEqual(sim.level, (3, 'hand_inner'))
            self.sender.invalidate()
            self.tick(now + .05)
            self.feed_publications(sim)
            sim.central.cmd_start = True
            sim.run(.1)
            self.assertEqual(sim.level, (3, 'hand_inner'))
        self.tick(now + 2.)
        self.feed_publications(sim)
        sim.central.cmd_start = True
        sim.run(.1)
        self.assertEqual(sim.level, (3, 'hand_inner'))
        self.assertNotIn('START', sim.esp.sent)
        self.assertNotIn('UNLOCK', sim.esp.sent)

    def test_operational_transport_keeps_existing_pi_c_contract(self):
        self.client.connect_async.assert_called_with('192.168.10.10', 1883, keepalive=5)
        self.client.will_set.assert_called_with('stillsafe/status/hand', 'offline', qos=1, retain=True)

    def test_observation_cycle_keeps_online_and_motor_restart_stays_in_c(self):
        from hand.tests.test_angle_decisions import DecisionTests
        decision = DecisionTests()
        decision.setUp()
        sim = self.simulation()
        decision.settle('none', start=10.)
        statuses = []
        sequence = ('none', 'visible', 'middle', 'inner', 'inner',
                    'middle', 'visible', 'none')
        for index, zone in enumerate(sequence):
            now = 11.1 + index * .25
            result = decision.step(now, zone)
            with patch.object(harness.mqtt_runtime.time, 'monotonic', return_value=now):
                self.sender.update(result[0], int(zone != 'none'), result[1], result[2],
                                   signal=decision.gate.signal, observed_at=now)
            self.tick(now)
            statuses.extend(c.args[1] for c in self.client.publish.call_args_list
                            if c.args[0] == self.sender.STATUS_TOPIC)
            self.feed_publications(sim)
            sim.run(.25)
            # Falling hand signals alone never request UNLOCK/START.
            self.assertNotIn('UNLOCK', sim.esp.sent)
            self.assertNotIn('START', sim.esp.sent)
            if index == 4:
                self.assertEqual(sim.level, (3, 'hand_inner'))
                sim.central.cmd_start = True
                sim.run(.1)
                self.assertNotIn('START', sim.esp.sent)
        self.assertEqual(statuses, ['online'])
        sim.run(2.1)  # Pi C retains level 2 for its existing 2-second hold.
        self.assertEqual(sim.level, (0, 'safe'))
        sim.central.cmd_start = True  # Existing C policy owns this decision.
        sim.run(.1)
        self.assertIn('UNLOCK', sim.esp.sent)
        self.assertIn('START', sim.esp.sent)

    def feed_publications(self, simulation):
        for c in self.client.publish.call_args_list:
            simulation.central.on_message(c.args[0], c.args[1].encode())
        self.client.publish.reset_mock()

    def test_existing_c_policy_can_accept_restart_request_after_single_miss(self):
        # Integration constraint, not a Pi A restart approval. Hardware isolated.
        from hand.tests.test_angle_decisions import DecisionTests
        decision = DecisionTests()
        decision.setUp()
        sim = self.simulation()
        decision.settle('inner', start=10.)
        for now, zone in ((11.1, 'inner'), (11.2, 'none')):
            result = decision.step(now, zone)
            with patch.object(harness.mqtt_runtime.time, 'monotonic', return_value=now):
                self.sender.update(result[0], int(zone != 'none'), result[1], result[2],
                                   signal=decision.gate.signal, observed_at=now)
            self.tick(now)
            self.feed_publications(sim)
            sim.run(.1)
            self.assertEqual(sim.level, (3, 'hand_inner') if zone == 'inner' else (0, 'safe'))
        self.assertNotIn('START', sim.esp.sent)
        sim.central.cmd_start = True
        sim.run(.1)
        self.assertIn('START', sim.esp.sent)

    def send(self, now, zone='none', inner=False, middle=False):
        with patch.object(harness.mqtt_runtime.time, 'monotonic', return_value=now):
            self.sender.update(zone, int(zone != 'none'), int(inner), int(middle),
                               signal={'inner': inner, 'middle': middle})
        self.tick(now)

    def simulation(self):
        sim = Sim()
        sim.feed[HAND] = False
        self.sender._on_connect(self.client, None, None, 0, None)
        self.feed_publications(sim)
        return sim

    def test_real_payload_schema_and_central_signals(self):
        sim = self.simulation()
        for zone, inner, middle, expected in (
                ('none', False, False, (0, 'safe')),
                ('middle', False, True, (2, 'hand_middle')),
                ('inner', True, True, (3, 'hand_inner'))):
            self.send(10. + self.sender.seq, zone, inner, middle)
            packet_call = next(c for c in self.client.publish.call_args_list if c.args[0] == HAND)
            packet = json.loads(packet_call.args[1])
            self.assertEqual(set(packet), {'v', 'seq', 'ts', 'zone', 'signal',
                                           'hands', 'danger_pixels', 'warning_pixels'})
            self.assertIsNone(check(packet, SCHEMA[HAND]))
            self.assertEqual(packet_call.kwargs, {'qos': 0, 'retain': False})
            self.feed_publications(sim)
            sim.run(.1)
            self.assertEqual(sim.level, expected)

    def test_offline_overrides_previous_safe_and_blocks_restart(self):
        sim = self.simulation()
        self.send(10.)
        self.feed_publications(sim)
        sim.run(.1)
        self.assertEqual(sim.level, (0, 'safe'))
        self.sender.invalidate()
        self.feed_publications(sim)
        sim.central.cmd_start = True
        sim.run(.1)
        self.assertEqual(sim.level, (3, 'device_error'))
        self.assertEqual(sim.last_sent_level(), 'LEVEL:3')
        self.assertNotIn('START', sim.esp.sent)

    def test_inference_expiry_offline_and_reconnect_require_new_data(self):
        sim = self.simulation()
        self.send(10.)
        self.feed_publications(sim)
        sim.run(.1)
        self.tick(12.)
        self.feed_publications(sim)
        sim.run(.1)
        self.assertEqual(sim.level, (3, 'device_error'))
        self.sender._on_connect(self.client, None, None, 0, None)
        self.tick(12.1)
        self.feed_publications(sim)
        sim.run(.1)
        self.assertEqual(sim.level, (3, 'device_error'))
        self.assertEqual(self.sender.seq, 1)

    def test_lost_network_data_timeout_causes_device_error(self):
        sim = self.simulation()
        self.send(10.)
        self.feed_publications(sim)
        sim.run(.1)
        self.assertEqual(sim.level, (0, 'safe'))
        # No status packet gets through: C still rejects old SAFE after 3s.
        sim.run(3.1)
        self.assertEqual(sim.level, (3, 'device_error'))


if __name__ == '__main__':
    unittest.main()
