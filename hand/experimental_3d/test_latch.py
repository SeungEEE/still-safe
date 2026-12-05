"""Meaningful checks for motor gating, frozen coordinates and fixed patch support."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from .io import load,save
from .latch import ZoneLatch,StructureObservation,motion_state
from .manual_motion import ManualTimeline
from .structure import StaticStructureTracker
from .locked_preview import render,observe_structure,transform_geometry,overlay
from .offline import prepare
from .tracking import Motion


class LatchTests(unittest.TestCase):
    def make_latch(self):
        return ZoneLatch(settle_s=.1,stable_s=.2,min_samples=3,
                         tolerance_px=1,detect_interval_s=.1,max_gap_s=.25)

    def observation(self,offset=0):
        h=np.eye(3);h[0,2]=offset
        controls=np.array([[0,0],[20,0],[20,20],[0,20]],float)+[offset,0]
        return StructureObservation(h,controls,{})

    def confirm(self,latch,start=0):
        for t in np.arange(start,start+.51,.1):
            latch.update(float(t),'stationary',lambda:self.observation())
        self.assertEqual(latch.state,'LOCKED')

    def test_lock_ignores_visual_changes_and_motor_invalidation_precedes_fast_path(self):
        latch=self.make_latch();self.confirm(latch)
        frozen=latch.homography.copy();calls=latch.detections
        for t in np.arange(.6,2,.1):
            h=latch.update(float(t),'stationary',lambda: self.fail('vision used while locked'))
            np.testing.assert_array_equal(h,frozen)
            h[0,2]=500  # caller cannot mutate the stored snapshot
        self.assertEqual(latch.detections,calls)
        latch.update(2,'moving',lambda:self.fail('vision while motor moving'))
        self.assertIsNone(latch.homography)
        self.assertEqual(latch.state,'MOVING')
        for t in np.arange(2.1,3,.1):
            latch.update(float(t),'stationary',lambda:None)
        self.assertEqual(latch.state,'UNCONFIRMED')
        self.assertIsNone(latch.homography)
        self.confirm(latch,3)
        self.assertEqual(latch.confirmations,2)
        latch.update(3.6,'unavailable',lambda:self.fail('vision with unknown motor'))
        self.assertIsNone(latch.homography)

    def test_vibration_drift_and_missing_reference_reset_continuity(self):
        latch=self.make_latch()
        for i in range(12):
            latch.update(i*.1,'stationary',lambda i=i:self.observation(3*(i%2)))
        self.assertNotEqual(latch.state,'LOCKED')
        latch.update(1.2,'stationary',lambda:None)
        self.assertEqual(len(latch.samples),0)
        self.confirm(latch,1.3)
        # A large frame/motor sampling gap invalidates a lock, despite stationary state.
        latch.update(4,'stationary',lambda:self.observation())
        self.assertEqual(latch.state,'SETTLING')
        self.assertIsNone(latch.homography)
        drift=self.make_latch();drift.stable_s=1
        for i in range(15):drift.update(i*.1,'stationary',lambda i=i:self.observation(i*.4))
        self.assertNotEqual(drift.state,'LOCKED')

    def test_motor_adapter_and_manual_timeline_do_not_infer_movement_from_pixels(self):
        self.assertEqual(motion_state(Motion(1,(0,0),False),1.1),'moving')
        self.assertEqual(motion_state(Motion(1,(0,0),True),1.1),'stationary')
        self.assertEqual(motion_state(Motion(1,(0,0),True),2),'unavailable')
        self.assertEqual(motion_state(None,1),'unavailable')
        self.assertEqual(motion_state(Motion(2,(0,0),True),1),'unavailable')
        timeline=ManualTimeline(dict(schema_version=1,provenance='manual_video_intervals',intervals=[
            dict(start_s=0,end_s=1,state='stationary'),dict(start_s=1,end_s=2,state='moving')]))
        self.assertEqual(timeline.at(.5),'stationary')
        self.assertEqual(timeline.at(1),'moving')
        self.assertEqual(timeline.at(2),'unavailable')
        with self.assertRaises(ValueError):
            ManualTimeline(dict(schema_version=1,provenance='manual_video_intervals',intervals=[
                dict(start_s=1,end_s=3,state='moving'),dict(start_s=2,end_s=4,state='stationary')]))

    def texture(self):
        rng=np.random.default_rng(23)
        frame=np.zeros((240,320,3),np.uint8)
        frame[65:175,20:100]=rng.integers(0,256,(110,80,3),dtype=np.uint8)
        frame[65:175,220:300]=rng.integers(0,256,(110,80,3),dtype=np.uint8)
        return frame

    @property
    def regions(self):
        return [[[20,65],[99,65],[99,174],[20,174]],[[220,65],[299,65],[299,174],[220,174]]]

    def test_full_patch_masks_in_both_frames_and_roller_only_change_is_ignored(self):
        ref=self.texture()
        excluded=[[[0,0],[319,0],[319,55],[0,55]]]
        tracker=StaticStructureTracker(ref,self.regions,excluded)
        for k in tracker.reference_keys:
            self.assertGreaterEqual(tracker.clearance[round(k.pt[1]),round(k.pt[0])],tracker.radius(k))
        current=ref.copy();current[:55]=np.random.default_rng(2).integers(0,256,current[:55].shape,dtype=np.uint8)
        h,m=tracker.estimate_orb(current)
        self.assertIsNotNone(h,m)
        np.testing.assert_allclose(h,np.eye(3),atol=.01)
        for k in tracker.debug['current_keypoints']:
            self.assertGreaterEqual(tracker.clearance[round(k.pt[1]),round(k.pt[0])],tracker.radius(k))
        self.assertIsNone(tracker.estimate(np.zeros_like(ref))[0])

    def test_fixed_templates_require_both_separated_unoccluded_structures(self):
        ref=self.texture()
        excluded=[[[0,0],[319,0],[319,55],[0,55]]]
        tracker=StaticStructureTracker(ref,self.regions,excluded)
        h,metrics=tracker.estimate_templates(ref)
        self.assertIsNotNone(h,metrics)
        self.assertEqual(metrics['method'],'fixed_support_templates')
        self.assertEqual(metrics['supported_regions'],2)
        for x,y,patch_image in tracker.templates:
            self.assertEqual(patch_image.shape,(21,21))
            self.assertGreaterEqual(tracker.clearance[y,x],15)
        covered=ref.copy();covered[65:175,220:300]=0
        self.assertIsNone(tracker.estimate_templates(covered)[0])

    def test_saved_comparison_end_to_end_with_no_reference_after_stop(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);video=root/'sample.avi';frame=self.texture()
            writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*'MJPG'),10,frame.shape[1::-1])
            self.assertTrue(writer.isOpened())
            for i in range(24):writer.write(frame if i<12 else np.zeros_like(frame))
            writer.release()
            with contextlib.redirect_stdout(io.StringIO()):
                prepare(video,root/'prepare',[0])
                config=load(root/'prepare/sample_0000_template.json')
                config.update(danger_px=[[80,30],[240,30],[240,50],[80,50]],
                              warning_px=[[80,50],[240,50],[240,60],[80,60]],
                              pinch_line_px=[[80,40],[240,40]],
                              approach_px=[[160,140],[160,60]],
                              reference_region_px=[[20,65],[299,65],[299,174],[20,174]])
                save(root/'annotation.json',config)
                settings=dict(schema_version=1,provenance='manual_video_intervals',source_sha256=config['source_sha256'],
                    intervals=[dict(start_s=0,end_s=1.2,state='stationary'),dict(start_s=1.2,end_s=1.6,state='moving'),
                               dict(start_s=1.6,end_s=2.4,state='stationary')],static_regions_px=self.regions,
                    excluded_regions_px=[[[0,0],[319,0],[319,55],[0,55]]],
                    latch=dict(settle_s=.1,stable_s=.2,min_samples=3,tolerance_px=1,
                               detect_interval_s=.1,max_gap_s=.25))
                save(root/'manual.json',settings)
                with patch('hand.experimental_3d.tracking.MotionHistory.poll',side_effect=AssertionError('motor file read')):
                    report=render(video,root/'annotation.json',root/'manual.json',root/'comparison.mp4')
            self.assertTrue(report['complete'])
            self.assertEqual(report['saved_frames'],24)
            self.assertEqual(report['confirmations'],1)
            self.assertEqual(report['locked_coordinate_updates'],0)
            self.assertEqual(report['detector_calls_by_motor_state'].get('moving',0),0)
            self.assertGreater(report['states']['UNCONFIRMED'],0)
            rows=[json.loads(line) for line in (root/'comparison.jsonl').read_text().splitlines()]
            for row in rows:
                for key in ('danger_px','warning_px','pinch_line_px','approach_px'):
                    self.assertEqual(key in row,row['state']=='LOCKED')
            failed=[row for row in rows if row['tracking_status']=='INSUFFICIENT_REFERENCE']
            self.assertTrue(failed)
            self.assertTrue(all(row['state']=='UNCONFIRMED' and 'homography' not in row for row in failed))

    def zone_config(self):
        return dict(danger_px=[[80,30],[240,30],[240,50],[80,50]],
                    warning_px=[[80,50],[240,50],[240,60],[80,60]],
                    pinch_line_px=[[80,40],[240,40]],
                    approach_px=[[160,140],[160,60]])

    def test_strict_tracker_latch_motion_failure_recovery_and_shared_geometry(self):
        ref=self.texture();config=self.zone_config()
        tracker=StaticStructureTracker(ref,self.regions,[])
        latch=self.make_latch()
        def update(t,motor,frame,visible=None):
            return latch.update(t,motor,lambda:observe_structure(frame,config,tracker,visible))
        for i in range(5):h=update(i*.1,'stationary',ref)
        self.assertEqual(latch.state,'LOCKED')
        frozen=transform_geometry(config,h,ref.shape)
        with patch.object(tracker,'estimate',side_effect=AssertionError('redundant detection')):
            for t in (.5,.6):
                h=update(t,'stationary',np.zeros_like(ref))
                for key,points in transform_geometry(config,h,ref.shape).items():
                    np.testing.assert_array_equal(points,frozen[key])
            self.assertIsNone(update(.7,'moving',ref))
        self.assertIsNone(latch.homography)
        np.testing.assert_array_equal(overlay(ref,config,None),ref)
        self.assertIsNone(update(.8,'stationary',ref))
        # Even an unchanged image cannot confirm if only the left support is visible.
        self.assertIsNone(update(.9,'stationary',ref,[0]))
        self.assertEqual(latch.metrics['status'],'INSUFFICIENT_REFERENCE')
        self.assertEqual(latch.state,'UNCONFIRMED')
        turn=np.array([[1.,0.,3.],[0.,1.,2.]])
        shifted=cv2.warpAffine(ref,turn,ref.shape[1::-1])
        for t in (1.,1.1):self.assertIsNone(update(t,'stationary',shifted))
        self.assertIsNone(update(1.2,'stationary',np.zeros_like(ref)))
        self.assertEqual(len(latch.samples),0)
        for t in (1.3,1.4):self.assertIsNone(update(t,'stationary',shifted))
        h=update(1.5,'stationary',shifted)
        self.assertIsNotNone(h,latch.reason)
        self.assertEqual(latch.confirmations,2)
        projected=transform_geometry(config,h,ref.shape)
        for key,points in projected.items():
            np.testing.assert_allclose(points,np.array(config[key])+[3,2],atol=.5)
        with patch.object(tracker,'estimate',side_effect=AssertionError('unknown motor detection')):
            self.assertIsNone(update(1.6,'unavailable',ref))
        self.assertIsNone(latch.homography)

    def test_failure_status_and_invalid_geometry_never_latch(self):
        ref=self.texture();config=self.zone_config()
        tracker=StaticStructureTracker(ref,self.regions,[])
        for result,expected in (
                ((np.eye(3),dict(status='INSUFFICIENT_REFERENCE',reason='left only')),'INSUFFICIENT_REFERENCE'),
                ((np.array([[1.,0.,500.],[0.,1.,0.],[0.,0.,1.]]),dict(status='TRACKED')),'INVALID_GEOMETRY')):
            latch=self.make_latch()
            with patch.object(tracker,'estimate',return_value=result):
                for i in range(6):
                    h=latch.update(i*.1,'stationary',lambda:observe_structure(ref,config,tracker))
                    self.assertIsNone(h)
            self.assertEqual(latch.state,'UNCONFIRMED')
            self.assertEqual(latch.metrics['status'],expected)
            self.assertEqual(len(latch.samples),0)
            self.assertEqual(latch.confirmations,0)

    def test_a_and_c_are_included_in_stability_controls_and_failures_clear_metrics(self):
        ref=self.texture();config=self.zone_config()
        tracker=StaticStructureTracker(ref,self.regions,[])
        observation=observe_structure(ref,config,tracker)
        self.assertIsNotNone(observation.homography,observation.metrics)
        for key in ('pinch_line_px','approach_px'):
            for point in config[key]:
                self.assertTrue(np.any(np.linalg.norm(observation.controls_px-point,axis=1)<.1))
        latch=self.make_latch()
        latch.update(0,'stationary',lambda:observation)
        latch.update(.1,'stationary',lambda:observation)
        self.assertEqual(latch.metrics['status'],'TRACKED')
        latch.update(.2,'stationary',lambda:None)
        self.assertEqual(latch.metrics,{})
        self.assertEqual(len(latch.samples),0)


if __name__=='__main__':unittest.main()
