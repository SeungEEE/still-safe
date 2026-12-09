"""Operational decision contract, using only synthetic frames and Mock MQTT."""
import json
import unittest
from unittest.mock import Mock, patch

import numpy as np

from common.messages import SCHEMA, check
from hand.tools.angle_zone_preview import Motion
from hand.runtime.angle_zone_runtime import AngleDecisionRuntime, AngleZoneTracker
from hand.tests import test_runtime as harness

mqtt_runtime, mqtt_stub = harness.mqtt_runtime, harness.mqtt_stub


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((480, 640, 3), np.uint8)
        self.motion = Motion("stationary", (30, 135))
        self.tracker = AngleZoneTracker()
        self.gate = AngleDecisionRuntime()

    def step(self, now, zone="inner", motion=None, received_at=None):
        motion = self.motion if motion is None else motion
        self.tracker.update(self.frame, motion, now)
        if self.tracker.danger is not None:
            mask = {"inner": self.tracker.danger,
                    "middle": self.tracker.warning,
                    "both": self.tracker.danger | self.tracker.warning,
                    "visible": ~(self.tracker.danger | self.tracker.warning),
                    "none": np.zeros((480, 640), bool)}[zone]
            self.tracker.classify(mask)
        return self.gate.evaluate(self.tracker, self.frame, motion,
                                  now if received_at is None else received_at, now)

    def settle(self, zone="none", start=0.):
        for offset in (0., .25, .5, .75):
            self.assertIsNone(self.step(start + offset, zone))
        return self.step(start + 1., zone)

    def test_current_observation_sequence_and_independent_signals(self):
        self.assertEqual(self.settle('none'), ('none', 0, 0))
        sequence = ('visible', 'middle', 'inner', 'inner',
                    'middle', 'visible', 'none')
        for index, zone in enumerate(sequence):
            result = self.step(1.1 + index * .1, zone)
            self.assertEqual(result, self.tracker.candidate)
            self.assertEqual(result, self.gate.observation)
            self.assertTrue(self.gate.observation_valid)
            self.assertEqual(result[0], zone)
            self.assertEqual(self.gate.signal,
                             {'inner': index == 3, 'middle': zone == 'middle'})

    def test_union_priority_and_two_frame_confirmation(self):
        self.settle()
        self.assertEqual(self.step(1.1, 'both')[0], 'inner')
        self.assertEqual(self.gate.signal, {'inner': False, 'middle': True})
        self.step(1.2, 'both')
        self.assertEqual(self.gate.signal, {'inner': True, 'middle': True})
        self.step(1.3, 'none')
        self.assertEqual(self.gate.signal, {'inner': False, 'middle': False})

    def test_missed_detection_is_none_not_device_failure_and_resets_streak(self):
        self.settle('inner')
        self.step(1.1, 'inner')
        self.assertTrue(self.gate.signal['inner'])
        self.assertEqual(self.step(1.2, 'none'), ('none', 0, 0))
        self.assertTrue(self.gate.observation_valid)
        self.assertEqual(self.gate.inner_streak, 0)
        self.step(1.3, 'inner')
        self.assertFalse(self.gate.signal['inner'])
        self.step(1.4, 'inner')
        self.assertTrue(self.gate.signal['inner'])

    def test_single_remaining_intersection_pixel_is_never_reported_as_none(self):
        self.settle('inner')
        self.step(1.1, 'inner')
        for now in (1.2, 1.3):
            self.tracker.update(self.frame, self.motion, now)
            mask = np.zeros((480, 640), bool)
            y, x = np.argwhere(self.tracker.danger)[0]
            mask[y, x] = True
            self.tracker.classify(mask)
            self.assertEqual(self.gate.evaluate(self.tracker, self.frame, self.motion,
                                               now, now), ('inner', 1, 0))
            self.assertTrue(self.gate.signal['inner'])

    def test_motion_invalidates_and_same_pose_restores_identical_geometry_after_settle(self):
        self.settle('inner')
        self.step(1.1, 'inner')
        original = self.tracker.danger.copy(), self.tracker.warning.copy()
        self.assertIsNone(self.step(1.2, motion=Motion('moving', (31, 136))))
        self.assertIsNone(self.gate.signal)
        self.assertFalse(self.gate.observation_valid)
        self.settle('inner', start=1.3)
        self.assertFalse(self.gate.signal['inner'])
        self.step(2.4, 'inner')
        self.assertTrue(self.gate.signal['inner'])
        for expected, actual in zip(original, (self.tracker.danger, self.tracker.warning)):
            np.testing.assert_array_equal(expected, actual)

    def test_time_and_frame_count_are_both_required(self):
        for now in (0., .01, .02, .03, .04, .99):
            self.assertIsNone(self.step(now, 'none'))
        self.assertEqual(self.step(1., 'none'), ('none', 0, 0))
        self.gate.invalidate()
        for now in (5., 6., 7., 8.):
            self.assertIsNone(self.step(now, 'none'))
        self.assertEqual(self.step(9., 'none'), ('none', 0, 0))

    def test_invalid_motion_geometry_expiry_and_duplicate_revoke_observations(self):
        for motion in (Motion(), Motion('stationary', (66, 135)),
                       Motion('stationary', (30, 135), 'expired')):
            self.settle('inner', start=10.)
            self.step(11.1)
            self.assertIsNone(self.step(11.2, motion=motion))
            self.assertIsNone(self.gate.signal)
            self.assertFalse(self.gate.observation_valid)
            self.assertEqual(self.gate.inner_streak, 0)
        self.assertIsNone(self.step(20., received_at=17.))
        self.assertIsNone(self.step(20.1, received_at=21.))
        self.assertIsNone(self.step(20.2, received_at=20.1))
        self.assertIsNone(self.step(20.3, received_at=20.1))
        self.assertIn('DUPLICATE', self.gate.reason)


class TrialDecisionTests(unittest.TestCase):
    setUp = DecisionTests.setUp

    def step(self, now, zone="inner", motion=None, received_at=None):
        motion = self.motion if motion is None else motion
        self.tracker.update(self.frame, motion, now)
        if self.tracker.danger is not None:
            mask = {"inner": self.tracker.danger,
                    "middle": self.tracker.warning,
                    "both": self.tracker.danger | self.tracker.warning,
                    "visible": ~(self.tracker.danger | self.tracker.warning),
                    "none": np.zeros((480, 640), bool)}[zone]
            self.tracker.classify(mask)
        return self.gate.evaluate_trial(self.tracker, motion,
                                       now if received_at is None else received_at, now)

    def test_moving_and_stationary_match_at_325_interpolated_poses(self):
        now = 0.
        for pan in np.arange(5, 65.1, 2.5):
            for tilt in np.arange(120, 150.1, 2.5):
                for zone in ('none', 'visible', 'middle', 'inner', 'inner', 'none'):
                    observations = []
                    for state in ('stationary', 'moving'):
                        # Independent histories must yield identical decisions.
                        self.gate.invalidate()
                        motion = Motion(state, (float(pan), float(tilt)))
                        first = self.step(now, zone, motion)
                        signal = dict(self.gate.signal)
                        second = self.step(now + .01, zone, motion)
                        observations.append((first, signal, second, dict(self.gate.signal)))
                    self.assertEqual(observations[0], observations[1])
                    self.assertEqual(observations[0][0][0], zone)
                    self.assertFalse(observations[0][1]['inner'])
                    self.assertEqual(observations[0][3]['inner'], zone == 'inner')
                    now += .1

    def test_confirmation_survives_motion_and_pose_changes_but_resets_on_clear(self):
        sequence = [('stationary', (30, 135), 'inner', False),
                    ('moving', (31, 136), 'both', True),
                    ('moving', (32, 137), 'none', False),
                    ('stationary', (32, 137), 'inner', False),
                    ('moving', (33, 138), 'inner', True),
                    ('moving', (34, 139), 'middle', False),
                    ('stationary', (34, 139), 'visible', False)]
        for index, (state, angles, zone, confirmed) in enumerate(sequence):
            self.assertIsNotNone(self.step(index * .1, zone, Motion(state, angles)))
            self.assertEqual(self.gate.signal,
                             {'inner': confirmed, 'middle': zone in ('both', 'middle')})

    def test_invalid_inputs_duplicate_and_expiry_reset_confirmation(self):
        for motion, received in [(Motion(), 1.2),
                                 (Motion('moving', (66, 135)), 1.2),
                                 (Motion('moving', (30, 135), 'expired'), 1.2),
                                 (self.motion, -.8), (self.motion, 1.3),
                                 (self.motion, 1.1), (self.motion, 1.)]:
            self.gate.invalidate()
            self.step(1.)
            self.step(1.1)
            self.assertTrue(self.gate.signal['inner'])
            self.assertIsNone(self.step(1.2, motion=motion, received_at=received))
            self.assertIsNone(self.gate.signal)
            self.assertFalse(self.gate.observation_valid)
            self.step(1.4)
            self.assertFalse(self.gate.signal['inner'])
        self.step(1.5)
        self.assertTrue(self.gate.signal['inner'])
        self.step(3.5)
        self.assertFalse(self.gate.signal['inner'])
        self.tracker.invalidate('ZONE CALCULATION FAILED')
        self.assertIsNone(self.gate.evaluate_trial(self.tracker, self.motion, 3.6, 3.6))
        self.assertIsNone(self.gate.signal)

    def test_trial_transport_keeps_fail_safe_and_never_constructs_network_client(self):
        mqtt_stub.Client.reset_mock()
        with patch.object(mqtt_runtime.threading, "Thread"):
            self.sender = mqtt_runtime.HandMQTT(test_mode=True)
        mqtt_stub.Client.assert_not_called()
        for index, zone in enumerate(('none', 'visible', 'middle', 'inner', 'inner')):
            now = 10. + index * .1
            result = self.step(now, zone, Motion('moving', (30 + index, 135)))
            self.sender.update(result[0], int(zone != 'none'), result[1], result[2],
                               signal=self.gate.signal, observed_at=now)
            harness.CommunicationTests.tick(self, now)
            # First update also emits online; inspect the data topic explicitly.
            packet = [json.loads(payload) for topic, payload, _, _ in
                      self.sender.client.messages if topic == self.sender.DATA_TOPIC][-1]
            self.assertEqual(packet['zone'], zone)
            self.assertEqual(packet['signal']['inner'], index == 4)
            self.assertTrue(self.sender.online)
        self.sender.update('none', 0, 0, 0,
                           signal={'inner': False, 'middle': False}, observed_at=10.5)
        harness.CommunicationTests.tick(self, 10.5)
        self.assertFalse(json.loads(self.sender.client.messages[-1][1])['signal']['inner'])
        self.sender.invalidate()
        harness.CommunicationTests.tick(self, 10.6)
        self.assertTrue(json.loads(self.sender.client.messages[-1][1])['signal']['inner'])
        harness.CommunicationTests.tick(self, 12.5)
        packet = json.loads(self.sender.client.messages[-1][1])
        self.assertEqual((packet['zone'], packet['hands']), ('inner', 0))
        self.assertTrue(packet['signal']['inner'])
        self.assertTrue(self.sender.online)
        self.sender.close()
        mqtt_stub.Client.assert_not_called()


class AngleMQTTTests(unittest.TestCase):
    # Reuse the existing fully isolated broker/clock harness, not its test cases.
    setUp = harness.CommunicationTests.setUp
    tick = harness.CommunicationTests.tick

    def test_moving_invalidation_keeps_young_telemetry_and_stop(self):
        self.sender.connected.set()
        for zone, hands, danger, warning in (('none', 0, 0, 0),
                                             ('visible', 1, 0, 0),
                                             ('middle', 1, 0, 3),
                                             ('inner', 1, 4, 3)):
            with self.subTest(zone=zone):
                self.client.publish.reset_mock()
                for index in range(20):
                    now = 10. + index / 15.
                    self.sender.update(zone, hands, danger, warning,
                                       signal={'inner': True, 'middle': warning > 0},
                                       observed_at=now)
                    self.tick(now)
                    self.sender.invalidate()  # brief Motion/read/wait gap
                    self.tick(now + .01)
                packets = [json.loads(c.args[1]) for c in self.client.publish.call_args_list
                           if c.args[0] == self.sender.DATA_TOPIC]
                self.assertTrue(packets)
                self.assertLessEqual(len(packets), 2)
                for packet in packets:
                    self.assertEqual((packet['zone'], packet['hands'],
                                      packet['danger_pixels'], packet['warning_pixels']),
                                     (zone, hands, danger, warning))
                    self.assertTrue(packet['signal']['inner'])
                    self.assertIsNone(check(packet, SCHEMA[self.sender.DATA_TOPIC]))
                self.assertTrue(self.sender.online)
                self.assertAlmostEqual(self.sender.latest[0], now)
                self.tick(now + 2.)
                expired = json.loads(self.client.publish.call_args.args[1])
                self.assertEqual(expired['zone'], 'inner')
                self.assertEqual(expired['hands'], 0)
                self.assertTrue(expired['signal']['inner'])
                self.assertIsNone(self.sender.latest)
                self.assertTrue(self.sender.online)

    def test_invalid_guard_cannot_revive_safe_without_new_observation(self):
        for guard in (Mock(return_value=False), Mock(side_effect=ValueError)):
            with self.subTest(guard=guard):
                self.sender._on_connect(self.client, None, None, 0, None)
                self.sender.update('visible', 1, 0, 0, observed_at=10.,
                                   validity_check=guard)
                self.tick(10.)
                packet = json.loads(self.client.publish.call_args_list[-2].args[1])
                self.assertEqual(packet['zone'], 'visible')
                self.assertTrue(packet['signal']['inner'])
                guard.side_effect = None
                guard.return_value = True  # returning to old pose is insufficient
                self.tick(11.)
                packet = json.loads(self.client.publish.call_args.args[1])
                self.assertTrue(packet['signal']['inner'])
                self.sender.update('none', 0, 0, 0, observed_at=11.1,
                                   validity_check=guard)
                self.tick(11.1)
                packet = json.loads(self.client.publish.call_args.args[1])
                self.assertFalse(packet['signal']['inner'])
                self.sender.invalidate()
                self.tick(11.15)
                packet = json.loads(self.client.publish.call_args.args[1])
                self.assertEqual(packet['zone'], 'none')
                self.assertTrue(packet['signal']['inner'])
                self.sender._on_connect(self.client, None, None, 0, None)
                self.assertIsNone(self.sender.latest)
                self.tick(11.2)
                packet = json.loads(self.client.publish.call_args_list[-2].args[1])
                self.assertEqual(packet['zone'], 'inner')
                self.assertTrue(packet['signal']['inner'])

    def test_status_enqueue_failures_are_retried_without_false_local_online(self):
        self.sender.connected.set()
        with patch.object(mqtt_runtime.time, 'monotonic', return_value=10.):
            self.sender.update('middle', 1, 0, 1,
                               signal={'inner': False, 'middle': True})
        self.client.publish.side_effect = [Mock(rc=0), Mock(rc=1)]
        self.tick(10.)
        self.assertFalse(self.sender.online)
        self.client.publish.side_effect = None
        self.tick(11.)
        self.assertTrue(self.sender.online)
        self.client.publish.return_value.rc = 1
        self.sender.invalidate()
        self.assertTrue(self.sender.online)  # Offline still pending.
        self.client.publish.return_value.rc = 0
        self.tick(11.1)
        self.assertFalse(self.sender.online)
        self.client.publish.assert_called_with(self.sender.STATUS_TOPIC, 'offline',
                                               qos=1, retain=True)

    def test_normal_fresh_no_hand_frames_have_heartbeat_without_status_flapping(self):
        self.sender.connected.set()
        for index in range(46):
            now = 10. + index / 15.
            with patch.object(mqtt_runtime.time, 'monotonic', return_value=now):
                self.sender.update('none', 0, 0, 0,
                                   signal={'inner': False, 'middle': False},
                                   observed_at=now)
            self.tick(now)
        packets = [json.loads(c.args[1]) for c in self.client.publish.call_args_list
                   if c.args[0] == self.sender.DATA_TOPIC]
        statuses = [c.args[1] for c in self.client.publish.call_args_list
                    if c.args[0] == self.sender.STATUS_TOPIC]
        self.assertEqual(statuses, ['online'])
        self.assertGreaterEqual(len(packets), 4)
        self.assertTrue(all(p['zone'] == 'none' for p in packets))
        # Transport only: operational authorization is exercised in runner tests.

    def test_signal_change_sends_immediately_even_when_zone_unchanged(self):
        self.sender.connected.set()
        for now, confirmed in ((10., False), (10.1, True)):
            with patch.object(mqtt_runtime.time, "monotonic", return_value=now), \
                    patch.object(mqtt_runtime.time, "time", return_value=100. + now):
                self.sender.update("inner", 2, 4, 3,
                                   signal={"inner": confirmed, "middle": True})
            self.tick(now)
        packets = [json.loads(c.args[1]) for c in self.client.publish.call_args_list
                   if c.args[0] == self.sender.DATA_TOPIC]
        self.assertEqual(len(packets), 2)
        self.assertEqual([p["seq"] for p in packets], [0, 1])
        self.assertFalse(packets[0]["signal"]["inner"])
        self.assertTrue(packets[1]["signal"]["inner"])
        self.assertEqual(packets[1]["zone"], "inner")
        self.assertIsNone(check(packets[1], SCHEMA[self.sender.DATA_TOPIC]))

    def test_motion_expiry_and_errors_veto_heartbeat_without_replay(self):
        for guard in (Mock(return_value=False), Mock(side_effect=ValueError)):
            self.sender.connected.set()
            with patch.object(mqtt_runtime.time, "monotonic", return_value=10.):
                self.sender.update("none", 0, 0, 0, validity_check=guard)
            self.tick(10.)
            self.assertIsNone(self.sender.latest)
            self.assertEqual(self.sender.seq, 0)
        with patch.object(mqtt_runtime.time, "monotonic", return_value=10.):
            self.sender.update("none", 0, 0, 0, observed_at=7.)
        self.tick(10.)
        self.assertEqual(self.sender.seq, 0)

    def test_reconnect_and_explicit_invalidation_discard_previous_safe(self):
        self.sender.connected.set()
        with patch.object(mqtt_runtime.time, "monotonic", return_value=10.):
            self.sender.update("none", 0, 0, 0)
        self.tick(10.)
        self.sender.invalidate()
        self.client.publish.assert_called_with(self.sender.STATUS_TOPIC, "offline", qos=1, retain=True)
        count = self.sender.seq
        self.tick(11.)
        self.assertEqual(self.sender.seq, count)
        with patch.object(mqtt_runtime.time, "monotonic", return_value=11.):
            self.sender.update("visible", 1, 0, 0)
        self.sender._on_connect(self.client, None, None, 0, None)
        self.tick(11.1)
        self.assertEqual(self.sender.seq, count)

    def test_trial_transport_never_constructs_network_client(self):
        mqtt_stub.Client.reset_mock()
        with patch.object(mqtt_runtime.threading, "Thread"):
            trial = mqtt_runtime.HandMQTT(test_mode=True)
        mqtt_stub.Client.assert_not_called()
        self.assertEqual(trial.client.messages,
                         [(trial.STATUS_TOPIC, "offline", 1, True)])

    def test_synthetic_angle_decision_to_mock_mqtt_then_motion_offline(self):
        simulation = DecisionTests()
        simulation.setUp()
        self.sender.connected.set()
        for now in (0., .25, .5, .75, 1., 1.1):
            result = simulation.step(now, "both")
            if result is None:
                self.sender.invalidate()
            else:
                zone, danger, warning = result
                with patch.object(mqtt_runtime.time, "monotonic", return_value=now):
                    self.sender.update(zone, 2, danger, warning,
                                       signal=simulation.gate.signal,
                                       observed_at=now)
            self.tick(now)
        packets = [json.loads(c.args[1]) for c in self.client.publish.call_args_list
                   if c.args[0] == self.sender.DATA_TOPIC]
        self.assertEqual(len(packets), 2)
        self.assertEqual([p["signal"]["inner"] for p in packets], [False, True])
        self.assertTrue(all(p["signal"]["middle"] for p in packets))
        self.assertIsNone(simulation.step(1.2, motion=Motion("moving", (31, 135))))
        self.sender.invalidate()
        self.tick(2.2)
        self.assertEqual(self.sender.seq, 2)
        self.assertFalse(self.sender.online)


if __name__ == "__main__":
    unittest.main()
