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
        self.alignment = Mock(return_value=True)
        self.gate = AngleDecisionRuntime(self.alignment, clearance_check=Mock(return_value=True))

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

    def test_two_frame_confirmation_zone_and_signal_separate(self):
        self.assertEqual(self.settle("inner")[0], "inner")
        self.assertEqual(self.gate.signal, {"inner": False, "middle": False})
        self.step(1.1)
        self.assertTrue(self.gate.signal["inner"])
        self.step(1.2, "middle")
        self.assertEqual(self.gate.signal, {"inner": False, "middle": True})
        self.step(1.3)
        self.assertFalse(self.gate.signal["inner"])

    def test_all_hands_union_priority_and_independent_signals(self):
        self.settle()
        self.assertEqual(self.step(1.1, "both")[0], "inner")
        self.step(1.2, "both")
        self.assertEqual(self.gate.signal, {"inner": True, "middle": True})
        self.assertEqual(self.step(1.3, "visible"), ("visible", 0, 0))
        self.assertEqual(self.step(1.4, "none"), ("none", 0, 0))

    def test_moving_only_has_candidate_and_requires_new_settle(self):
        self.settle("inner")
        self.step(1.1)
        self.assertIsNone(self.step(1.2, motion=Motion("moving", (30, 135))))
        self.assertEqual(self.tracker.candidate[0], "inner")
        self.assertIsNone(self.gate.signal)
        self.assertIsNone(self.step(1.3))
        self.settle("inner", start=1.4)
        self.assertFalse(self.gate.signal["inner"])

    def test_missing_failed_or_exception_evidence_allows_only_confirmed_hazards(self):
        for verifier in (None, Mock(return_value=False), Mock(side_effect=ValueError)):
            self.gate = AngleDecisionRuntime(verifier)
            self.assertIsNone(self.settle("inner"))
            self.assertIn("UNVERIFIED", self.gate.reason)
            self.assertIsNone(self.gate.signal)
            self.assertEqual(self.step(1.1)[0], 'inner')
            self.assertTrue(self.gate.signal['inner'])
            self.assertEqual(self.step(1.2, 'none'), ('none', 0, 0))
            self.assertTrue(self.gate.signal['inner'])
            self.assertEqual(self.step(1.3, 'visible')[0], 'visible')
            self.assertEqual(self.step(1.4, 'middle')[0], 'middle')
            self.assertEqual(self.gate.signal, {'inner': True, 'middle': True})

    def test_invalid_motion_geometry_and_stale_inference_reset_streak(self):
        for motion in (Motion(), Motion("stationary", (66, 135)),
                       Motion("stationary", (30, 135), "expired")):
            self.settle("inner", start=10.)
            self.step(11.1)
            self.assertIsNone(self.step(11.2, motion=motion))
            self.assertEqual(self.gate.inner_streak, 0)
        self.assertIsNone(self.step(20., received_at=17.))
        self.assertIsNone(self.step(20.1, received_at=21.))
        self.assertIsNone(self.step(20.2, received_at=20.1))
        self.assertIsNone(self.step(20.3, received_at=20.1))
        self.assertIn("DUPLICATE", self.gate.reason)

    def test_held_warning_escalates_and_only_verified_clearance_releases(self):
        self.gate = AngleDecisionRuntime(self.alignment, clearance_check=Mock(return_value=True))
        self.alignment.return_value = False
        self.assertEqual(self.settle('middle')[0], 'middle')
        self.assertEqual(self.step(1.1, 'none'), ('none', 0, 0))
        self.assertEqual(self.step(1.2, 'inner')[0], 'inner')
        self.assertEqual(self.step(1.3, 'inner')[0], 'inner')
        self.assertEqual(self.step(1.4, 'visible'), ('visible', 0, 0))
        self.alignment.return_value = True
        self.assertEqual(self.step(1.5, 'none'), ('none', 0, 0))
        self.assertEqual(self.gate.signal, {'inner': False, 'middle': False})
        self.alignment.return_value = False
        self.assertIsNone(self.step(1.6, 'none'))

    def test_hazard_hold_is_discarded_on_motion_and_requires_settling(self):
        self.gate = AngleDecisionRuntime()
        self.settle('middle')
        self.assertEqual(self.step(1.1, 'none')[0], 'none')
        self.assertIsNone(self.step(1.2, motion=Motion('moving', (30, 135))))
        self.assertFalse(any(self.gate.held_signal.values()))
        self.assertIsNone(self.settle('none', start=1.3))
        self.assertIsNone(self.step(2.4, 'inner'))
        self.assertEqual(self.step(2.5, 'inner')[0], 'inner')

    def test_pose_change_resets_but_lost_evidence_keeps_positive_hazard(self):
        self.settle("inner")
        self.step(1.1)
        self.alignment.return_value = False
        self.assertEqual(self.step(1.2)[0], 'inner')
        self.assertTrue(self.gate.signal['inner'])
        self.alignment.return_value = True
        self.step(1.3)
        self.assertTrue(self.gate.signal["inner"])
        self.assertIsNone(self.step(1.4, motion=Motion("stationary", (31, 135))))

    def test_loss_of_alignment_immediately_blocks_previous_clearance(self):
        self.assertEqual(self.settle('none')[0], 'none')
        self.alignment.return_value = False
        self.assertIsNone(self.step(1.1, 'none'))
        self.assertIsNone(self.gate.signal)
        self.assertIsNone(self.step(1.2, 'both'))
        self.assertIsNone(self.gate.signal)  # Never downgrade first inner hit.
        self.assertEqual(self.step(1.3, 'both')[0], 'inner')
        self.assertTrue(self.gate.signal['inner'])
        self.alignment.return_value = True
        self.assertEqual(self.step(1.4, 'none')[0], 'none')
        self.assertEqual(self.gate.signal, {'inner': False, 'middle': False})

    def test_alignment_alone_and_invalid_interlock_approval_cannot_clear(self):
        for approval in (None, Mock(return_value=False), Mock(return_value=1),
                         Mock(side_effect=RuntimeError('approval lost'))):
            with self.subTest(approval=approval):
                self.gate = AngleDecisionRuntime(self.alignment, clearance_check=approval)
                self.assertIsNone(self.settle('none'))
                self.assertIn('INTERLOCK', self.gate.reason)
                self.assertIsNone(self.step(1.1, 'inner'))
                self.step(1.2, 'inner')
                for now, zone in ((1.3, 'none'), (1.4, 'inner'),
                                  (1.5, 'middle'), (1.6, 'visible'), (1.7, 'none')):
                    result = self.step(now, zone)
                    self.assertEqual(result, self.tracker.candidate)
                    self.assertTrue(self.gate.signal['inner'])

    def test_verified_alignment_cannot_clear_held_inner_on_first_overlap(self):
        approval = Mock(return_value=False)
        self.gate = AngleDecisionRuntime(self.alignment, clearance_check=approval)
        self.settle('inner')
        self.step(1.1, 'inner')
        self.step(1.2, 'none')  # A missed inference resets the two-frame streak.
        self.assertEqual(self.gate.inner_streak, 0)
        approval.return_value = True
        self.tracker.update(self.frame, self.motion, 1.3)
        mask = np.zeros((480, 640), bool)
        y, x = np.argwhere(self.tracker.danger)[0]
        mask[y, x] = True  # Even one remaining overlap pixel blocks release.
        self.tracker.classify(mask)
        self.assertEqual(self.gate.evaluate(self.tracker, self.frame, self.motion,
                                           1.3, 1.3), ('inner', 1, 0))
        self.assertEqual(self.gate.inner_streak, 1)
        self.assertTrue(self.gate.signal['inner'])
        self.assertEqual(self.step(1.4, 'middle')[0], 'middle')
        self.assertEqual(self.gate.signal, {'inner': False, 'middle': True})

    def test_approved_observation_sequence_and_independent_signals(self):
        self.settle('none')
        sequence = ('none', 'visible', 'middle', 'inner', 'inner',
                    'middle', 'visible', 'none')
        for index, zone in enumerate(sequence):
            result = self.step(1.1 + index * .1, zone)
            self.assertEqual(result, self.tracker.candidate)
            self.assertEqual(result[0], zone)
            self.assertEqual(self.gate.signal,
                             {'inner': index == 4, 'middle': zone == 'middle'})


class AngleMQTTTests(unittest.TestCase):
    # Reuse the existing fully isolated broker/clock harness, not its test cases.
    setUp = harness.CommunicationTests.setUp
    tick = harness.CommunicationTests.tick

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
