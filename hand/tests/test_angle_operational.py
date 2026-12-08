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
    def run_pipeline(self, *, test_mode=False, verifier=None, fault=None, test_broker=False):
        sender, worker, preview, camera, device = [Mock() for _ in range(5)]
        clock = [10.]
        timeline = (10., 10.25, 10.5, 10.75, 11., 11.1, 11.2)
        if fault == 'return_to_same_pose':
            timeline += (11.5, 11.75, 12., 12.25, 12.5, 12.6)
        times = iter(timeline)
        frame = np.zeros((480, 640, 3), np.uint8)
        motion = Motion('stationary', (30, 135))
        reads = [0]

        def read(*args):
            reads[0] += 1
            if clock[0] == 11.2:
                if fault in ('moving', 'return_to_same_pose'):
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
            if clock[0] == 11.2:
                if fault == 'exception':
                    raise RuntimeError('camera failed')
                if fault == 'interrupted':
                    return None
            received = clock[0] - (3 if fault == 'stale' and clock[0] == 11.2 else 0)
            return outputs(), frame, received

        worker.next_result.side_effect = next_result
        fake_camera = types.ModuleType('picamera2')
        fake_camera.Picamera2 = Mock(return_value=camera)
        fake_device = types.ModuleType('picamera2.devices')
        fake_device.IMX500 = Mock(return_value=device)
        fake_mqtt = types.ModuleType('hand.runtime.hand_mqtt_runtime')
        fake_mqtt.HandMQTT = Mock(return_value=sender)
        fake_mqtt.BenchHandMQTT = Mock(return_value=sender)
        with patch.dict(sys.modules, {'picamera2': fake_camera,
                                     'picamera2.devices': fake_device,
                                     'hand.runtime.hand_mqtt_runtime': fake_mqtt}), \
                patch.object(pipeline, 'CameraWorker', return_value=worker), \
                patch.object(pipeline, 'PreviewWorker', return_value=preview), \
                patch.object(pipeline, 'start_mjpeg_server', return_value=Mock()) as start, \
                patch.object(pipeline, 'make_jpeg_source'), \
                patch.object(pipeline, 'read_motion', side_effect=read), \
                patch.object(pipeline.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(pipeline.time, 'sleep'), patch('builtins.print'):
            if fault == 'exception':
                with self.assertRaisesRegex(RuntimeError, 'camera failed'):
                    pipeline.main(test_mode=test_mode, alignment_check=verifier,
                                  test_broker=test_broker, confirm_physical_isolation=test_broker)
            else:
                try:
                    pipeline.main(test_mode=test_mode, alignment_check=verifier,
                                  test_broker=test_broker, confirm_physical_isolation=test_broker)
                except CalibrationError:
                    fake_mqtt.HandMQTT.assert_not_called()
                    camera.create_preview_configuration.assert_not_called()
                    raise
        if test_broker:
            fake_mqtt.BenchHandMQTT.assert_called_once_with()
            fake_mqtt.HandMQTT.assert_not_called()
        else:
            fake_mqtt.HandMQTT.assert_called_once_with(test_mode=test_mode)
            fake_mqtt.BenchHandMQTT.assert_not_called()
        self.assertEqual([c.kwargs['port'] for c in start.call_args_list], [8000, 8001])
        sender.close.assert_called_once()
        camera.close.assert_called_once()
        return sender, preview

    def test_operational_settle_and_two_frame_confirmation(self):
        verifier = Mock(return_value=True)  # Synthetic evidence ONLY in this test.
        sender, _ = self.run_pipeline(verifier=verifier)
        updates = sender.update.call_args_list
        self.assertEqual(len(updates), 3)
        self.assertEqual([c.kwargs['signal']['inner'] for c in updates], [False, True, True])
        self.assertTrue(all(c.args[0] == 'inner' for c in updates))
        self.assertEqual([c.kwargs['observed_at'] for c in updates], [11., 11.1, 11.2])
        verifier.assert_called()

    def test_trial_ignores_even_injected_verifier(self):
        verifier = Mock(return_value=True)
        sender, _ = self.run_pipeline(test_mode=True, verifier=verifier)
        sender.update.assert_not_called()
        verifier.assert_not_called()

    def test_bench_uses_real_pipeline_gates_and_only_its_transport(self):
        sender, preview = self.run_pipeline(test_mode=True, test_broker=True)
        updates = sender.update.call_args_list
        self.assertEqual([c.kwargs['observed_at'] for c in updates], [11., 11.1, 11.2])
        self.assertEqual([c.kwargs['signal']['inner'] for c in updates], [False, True, True])
        self.assertEqual([c.args[5] for c in preview.submit.call_args_list[:5]],
                         [None, None, None, None, 'inner'])
        for fault in ('moving', 'missing', 'range', 'postprocess', 'stale', 'interrupted'):
            with self.subTest(fault=fault):
                sender, preview = self.run_pipeline(test_mode=True, test_broker=True, fault=fault)
                self.assertEqual(sender.update.call_count, 2)
                self.assertIsNone(preview.submit.call_args.args[5])

    def test_bench_options_cannot_enable_operational_publishing(self):
        for args in (['--operational'], ['--alignment-check', 'module:check']):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                pipeline.parse_args(['--test-broker', '--confirm-physical-isolation', *args])
        with self.assertRaises(ValueError):
            pipeline.main(test_mode=False, test_broker=True, confirm_physical_isolation=True)

    def test_bench_requires_explicit_confirmation_before_hardware_or_mqtt(self):
        for option in ('--test-broker', '--confirm-physical-isolation'):
            with self.subTest(option=option), self.assertRaises(SystemExit):
                pipeline.parse_args([option])
        with patch.object(pipeline, 'report_threads') as report:
            with self.assertRaises(ValueError):
                pipeline.main(test_broker=True)
            report.assert_not_called()
        args = pipeline.parse_args(['--test-mode', '--test-broker', '--confirm-physical-isolation'])
        self.assertTrue(args.test_broker and args.confirm_physical_isolation)

    def test_bench_must_settle_and_reconfirm_after_return_to_same_pose(self):
        sender, preview = self.run_pipeline(test_mode=True, test_broker=True,
                                           fault='return_to_same_pose')
        updates = sender.update.call_args_list
        self.assertEqual([c.kwargs['observed_at'] for c in updates], [11., 11.1, 12.5, 12.6])
        self.assertEqual([c.kwargs['signal']['inner'] for c in updates], [False, True, False, True])
        self.assertTrue(all(c.args[5] is None for c in preview.submit.call_args_list[6:11]))

    def test_operational_without_physical_verifier_stays_offline(self):
        sender, _ = self.run_pipeline()
        sender.update.assert_not_called()
        sender.invalidate.assert_called()

    def test_operational_verifier_failure_never_becomes_safe(self):
        for verifier in (Mock(return_value=False), Mock(return_value=1),
                         Mock(side_effect=RuntimeError('evidence lost'))):
            with self.subTest(verifier=verifier):
                sender, _ = self.run_pipeline(verifier=verifier)
                sender.update.assert_not_called()

    def test_operational_faults_discard_decision_and_cleanup(self):
        for fault in ('moving', 'missing', 'range', 'postprocess', 'stale',
                      'interrupted', 'exception'):
            with self.subTest(fault=fault):
                sender, _ = self.run_pipeline(verifier=Mock(return_value=True), fault=fault)
                self.assertEqual(sender.update.call_count, 2)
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

    def test_bench_transport_uses_pi_c_with_existing_topics_and_schema(self):
        with patch.object(harness.mqtt_runtime.threading, "Thread"):
            self.sender = harness.mqtt_runtime.BenchHandMQTT()
        self.client.connect_async.assert_called_with("192.168.10.10", 1883, keepalive=5)
        harness.mqtt_runtime.mqtt.Client.assert_called_with(
            harness.mqtt_runtime.mqtt.CallbackAPIVersion.VERSION2,
            client_id="stillsafe-hand-bench",
        )
        self.client.will_set.assert_called_with("stillsafe/status/hand", "offline", qos=1, retain=True)
        self.sender._on_connect(self.client, None, None, 0, None)
        self.send(10., zone='inner', inner=True)
        publication = [c for c in self.client.publish.call_args_list if c.args[0] == HAND][-1]
        self.assertIsNone(check(json.loads(publication.args[1]), SCHEMA[HAND]))
        self.assertEqual(publication.kwargs, {"qos": 0, "retain": False})

    def feed_publications(self, simulation):
        for c in self.client.publish.call_args_list:
            simulation.central.on_message(c.args[0], c.args[1].encode())
        self.client.publish.reset_mock()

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
