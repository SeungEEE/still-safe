"""No hardware/network: operational runner, verifier loading and real Pi C logic."""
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
    def run_pipeline(self, *, test_mode=False, verifier=None, fault=None):
        sender, worker, preview, camera, device = [Mock() for _ in range(5)]
        clock = [10.]
        timeline = (10., 10.25, 10.5, 10.75, 11., 11.1, 11.2)
        if fault == 'interrupted':
            timeline = timeline[:-1] + (13.2,)
        if fault in ('wait', 'wait_moving'):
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
                if fault in ('moving', 'return_to_same_pose', 'wait_moving'):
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
                if fault in ('wait', 'wait_moving'):
                    return None
            received = clock[0] - (3 if fault == 'stale' and clock[0] == 11.2 else 0)
            inference = outputs()
            if fault == 'clear' and clock[0] == 11.2:
                inference[1][:] = 0
            return inference, frame, received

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
                patch.object(pipeline, 'read_motion', side_effect=read), \
                patch.object(pipeline.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(pipeline.time, 'sleep'), patch('builtins.print') as log:
            if fault == 'exception':
                with self.assertRaisesRegex(RuntimeError, 'camera failed'):
                    pipeline.main(test_mode=test_mode, alignment_check=verifier)
            else:
                try:
                    pipeline.main(test_mode=test_mode, alignment_check=verifier)
                except CalibrationError:
                    fake_mqtt.HandMQTT.assert_not_called()
                    camera.create_preview_configuration.assert_not_called()
                    raise
        fake_mqtt.HandMQTT.assert_called_once_with(test_mode=test_mode)
        self.assertEqual([c.kwargs['port'] for c in start.call_args_list], [8000, 8001])
        sender.close.assert_called_once()
        camera.close.assert_called_once()
        self.logs = [c.args[0] for c in log.call_args_list if c.args]
        return sender, preview

    def test_operational_settle_and_two_frame_confirmation(self):
        verifier = Mock(return_value=True)  # Synthetic evidence ONLY in this test.
        sender, _ = self.run_pipeline(verifier=verifier)
        updates = sender.update.call_args_list
        self.assertEqual(len(updates), 2)
        self.assertEqual([c.kwargs['signal']['inner'] for c in updates], [True, True])
        self.assertTrue(all(c.args[0] == 'inner' for c in updates))
        self.assertEqual([c.kwargs['observed_at'] for c in updates], [11.1, 11.2])
        verifier.assert_called()

    def test_trial_ignores_even_injected_verifier(self):
        verifier = Mock(return_value=True)
        sender, _ = self.run_pipeline(test_mode=True, verifier=verifier)
        sender.update.assert_not_called()
        verifier.assert_not_called()

    def test_obsolete_bench_switches_are_rejected(self):
        for option in ('--test-broker', '--confirm-physical-isolation'):
            with self.subTest(option=option), patch('sys.stderr'), self.assertRaises(SystemExit):
                pipeline.parse_args(['--operational', option])


    def test_operational_without_physical_verifier_sends_confirmed_hazards(self):
        sender, preview = self.run_pipeline()
        self.assertEqual([c.kwargs['observed_at'] for c in sender.update.call_args_list], [11.1, 11.2])
        self.assertTrue(all(c.kwargs['signal']['inner'] for c in sender.update.call_args_list))
        self.assertEqual([c.args[5] for c in preview.submit.call_args_list],
                         [None, None, None, None, None, 'inner', 'inner'])
        sender.invalidate.assert_called()

    def test_unverified_clear_never_sends_safe(self):
        sender, preview = self.run_pipeline(fault='clear')
        self.assertEqual(sender.update.call_count, 2)
        self.assertTrue(sender.update.call_args.kwargs['signal']['inner'])
        self.assertEqual(preview.submit.call_args.args[5], 'none')
        self.assertEqual(sender.update.call_args.args[:4], ('none', 0, 0, 0))

    def test_short_wait_keeps_confirmation_and_does_not_invalidate(self):
        sender, _ = self.run_pipeline(fault='wait')
        self.assertEqual([c.kwargs['observed_at'] for c in sender.update.call_args_list],
                         [11.1, 11.3])
        calls = sender.method_calls
        first = next(i for i, c in enumerate(calls) if c[0] == 'update')
        self.assertEqual([c[0] for c in calls[first:]],
                         ['update', 'update', 'invalidate', 'close'])

    def test_short_wait_with_motion_invalidates_and_requires_resettling(self):
        sender, preview = self.run_pipeline(fault='wait_moving')
        self.assertEqual([c.kwargs['observed_at'] for c in sender.update.call_args_list], [11.1])
        self.assertIsNone(preview.submit.call_args.args[5])

    def test_unverified_faults_and_return_to_same_pose_require_resettling(self):
        for fault in ('moving', 'missing', 'range', 'postprocess', 'stale', 'interrupted'):
            with self.subTest(fault=fault):
                sender, preview = self.run_pipeline(fault=fault)
                self.assertEqual(sender.update.call_count, 1)
                self.assertIsNone(preview.submit.call_args.args[5])
        sender, preview = self.run_pipeline(fault='return_to_same_pose')
        self.assertEqual([c.kwargs['observed_at'] for c in sender.update.call_args_list], [11.1, 12.6])
        self.assertTrue(all(c.args[5] is None for c in preview.submit.call_args_list[6:12]))

    def test_operational_verifier_failure_never_suppresses_confirmed_hazard(self):
        for verifier in (Mock(return_value=False), Mock(return_value=1),
                         Mock(side_effect=RuntimeError('evidence lost'))):
            with self.subTest(verifier=verifier):
                sender, _ = self.run_pipeline(verifier=verifier)
                self.assertEqual(sender.update.call_count, 2)
                self.assertTrue(all(c.kwargs['signal']['inner'] for c in sender.update.call_args_list))

    def test_operational_faults_discard_decision_and_cleanup(self):
        for fault in ('moving', 'missing', 'range', 'postprocess', 'stale',
                      'interrupted', 'exception'):
            with self.subTest(fault=fault):
                sender, _ = self.run_pipeline(verifier=Mock(return_value=True), fault=fault)
                self.assertEqual(sender.update.call_count, 1)
                # After the last successful update only invalidation/close occurs.
                calls = sender.method_calls
                last_update = max(i for i, c in enumerate(calls) if c[0] == 'update')
                self.assertTrue(all(c[0] in ('invalidate', 'close') for c in calls[last_update+1:]))

    def test_verifier_loader_and_bad_configuration(self):
        module = types.ModuleType('installation_alignment_test')
        module.check = Mock(return_value=False)
        module.bad = True
        with patch.dict(sys.modules, {module.__name__: module}), \
                patch.object(pipeline, 'report_threads'):
            self.assertIs(pipeline.load_alignment_check(module.__name__ + ':check'), module.check)
            for spec in ('bad', ':check', module.__name__ + ':bad', module.__name__ + ':'):
                with self.subTest(spec=spec), self.assertRaises(ValueError):
                    pipeline.main(test_mode=False, alignment_check=spec)
        with self.assertRaises(ModuleNotFoundError), patch.object(pipeline, 'report_threads'):
            pipeline.main(test_mode=False, alignment_check='missing_installation_verifier:check')

    def test_calibration_error_prevents_operational_transport_start(self):
        with patch.object(pipeline, 'AngleZones', side_effect=CalibrationError('bad calibration')):
            with self.assertRaisesRegex(CalibrationError, 'bad calibration'):
                self.run_pipeline(verifier=Mock(return_value=True))


class PiCCompatibilityTests(unittest.TestCase):
    setUp = harness.CommunicationTests.setUp
    tick = harness.CommunicationTests.tick

    def test_operational_transport_keeps_existing_pi_c_contract(self):
        self.client.connect_async.assert_called_with('192.168.10.10', 1883, keepalive=5)
        self.client.will_set.assert_called_with('stillsafe/status/hand', 'offline', qos=1, retain=True)

    def test_unverified_decisions_through_real_transport_never_allow_restart(self):
        from hand.tests.test_angle_decisions import DecisionTests
        from hand.runtime.angle_zone_runtime import AngleDecisionRuntime
        decision = DecisionTests()
        decision.setUp()
        decision.gate = AngleDecisionRuntime()
        sim = self.simulation()
        self.send(9.)
        self.feed_publications(sim)
        sim.run(.1)
        self.assertEqual(sim.level, (0, 'safe'))
        for now, zone in ((10., 'none'), (10.25, 'none'), (10.5, 'none'),
                          (10.75, 'none'), (11., 'inner'), (11.1, 'inner'),
                          (11.2, 'none'), (11.3, 'visible'), (11.4, 'middle')):
            result = decision.step(now, zone)
            if result is None:
                self.sender.invalidate()
            else:
                with patch.object(harness.mqtt_runtime.time, 'monotonic', return_value=now):
                    self.sender.update(result[0], 1, result[1], result[2],
                                       signal=decision.gate.signal, observed_at=now)
            self.tick(now)
            for c in self.client.publish.call_args_list:
                if c.args[0] == HAND:
                    payload = json.loads(c.args[1])
                    self.assertIsNone(check(payload, SCHEMA[HAND]))
                    self.assertTrue(any(payload['signal'].values()))
            self.feed_publications(sim)
            sim.central.cmd_start = True
            sim.run(.1)
            self.assertNotEqual(sim.level[0], 0)
            self.assertNotIn('START', sim.esp.sent)
            self.assertNotIn('UNLOCK', sim.esp.sent)
            if now == 11.1:
                self.assertEqual(sim.level, (3, 'hand_inner'))
            if now in (11.2, 11.3):
                self.assertEqual(sim.level, (3, 'hand_inner'))
            if now == 11.4:
                self.assertEqual(sim.level, (3, 'hand_inner'))

    def test_current_zones_with_held_inner_keep_online_and_block_pi_c_restart(self):
        from hand.tests.test_angle_decisions import DecisionTests
        from hand.runtime.angle_zone_runtime import AngleDecisionRuntime
        decision = DecisionTests()
        decision.setUp()
        # Alignment success alone must not authorize restart/clearance.
        decision.gate = AngleDecisionRuntime(Mock(return_value=True))
        sim = self.simulation()
        decision.settle('inner', start=10.)
        statuses = []
        sequence = ('inner', 'middle', 'visible', 'none', 'none',
                    'visible', 'middle', 'inner', 'inner')
        for index, zone in enumerate(sequence):
            now = 11.1 + index * .25
            result = decision.step(now, zone)
            hands = int(zone != 'none')
            with patch.object(harness.mqtt_runtime.time, 'monotonic', return_value=now):
                self.sender.update(result[0], hands, result[1], result[2],
                                   signal=decision.gate.signal, observed_at=now)
            self.tick(now)
            for call in self.client.publish.call_args_list:
                if call.args[0] == HAND:
                    packet = json.loads(call.args[1])
                    self.assertEqual(packet['zone'], zone)
                    self.assertEqual(packet['hands'], hands)
                    self.assertEqual(packet['danger_pixels'], result[1])
                    self.assertEqual(packet['warning_pixels'], result[2])
                    self.assertTrue(packet['signal']['inner'])
                    self.assertIsNone(check(packet, SCHEMA[HAND]))
                    self.assertEqual(call.kwargs, {'qos': 0, 'retain': False})
                elif call.args[0] == self.sender.STATUS_TOPIC:
                    statuses.append(call.args[1])
            self.feed_publications(sim)
            sim.central.cmd_start = True
            sim.run(.25)
            self.assertEqual(sim.level, (3, 'hand_inner'))
            self.assertNotIn('UNLOCK', sim.esp.sent)
            self.assertNotIn('START', sim.esp.sent)
        self.assertEqual(statuses, ['online'])
        self.tick(now + self.sender.STALE_SEC)
        self.client.publish.assert_called_with(self.sender.STATUS_TOPIC, 'offline',
                                               qos=1, retain=True)
        self.feed_publications(sim)
        sim.run(.25)
        self.assertEqual(sim.level, (3, 'device_error'))


    def feed_publications(self, simulation):
        for c in self.client.publish.call_args_list:
            simulation.central.on_message(c.args[0], c.args[1].encode())
        self.client.publish.reset_mock()

    def test_fresh_unverified_clear_frames_keep_online_hazard_until_expiry(self):
        from hand.tests.test_angle_decisions import DecisionTests
        from hand.runtime.angle_zone_runtime import AngleDecisionRuntime
        decision = DecisionTests()
        decision.setUp()
        decision.gate = AngleDecisionRuntime()
        sim = self.simulation()
        for now, zone in ((10., 'middle'), (10.25, 'middle'),
                          (10.5, 'middle'), (10.75, 'middle'), (11., 'middle'),
                          (12., 'none'), (13., 'visible'), (14., 'none'),
                          (15., 'none')):
            result = decision.step(now, zone)
            if result is None:
                self.sender.invalidate()
            else:
                with patch.object(harness.mqtt_runtime.time, 'monotonic', return_value=now):
                    self.sender.update(result[0], 0, result[1], result[2],
                                       signal=decision.gate.signal, observed_at=now)
            self.tick(now)
            statuses = [c.args[1] for c in self.client.publish.call_args_list
                        if c.args[0] == self.sender.STATUS_TOPIC]
            self.assertNotIn('offline', statuses)
            self.feed_publications(sim)
            sim.central.cmd_start = True
            sim.run(1.)
            self.assertNotIn('START', sim.esp.sent)
            self.assertNotIn('UNLOCK', sim.esp.sent)
            if now >= 11.:
                self.assertEqual(sim.level, (2, 'hand_middle'))
        self.tick(17.)
        self.feed_publications(sim)
        sim.run(.1)
        self.assertEqual(sim.level, (3, 'device_error'))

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
