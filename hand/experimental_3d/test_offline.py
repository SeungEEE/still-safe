"""Tests for homography loss/reacquisition, source binding and full video output."""
import contextlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from .geometry import predict, masks
from .io import HERE, load, save
from .offline import prepare, render, validate
from .planar import PlanarTracker, warp_points


class OfflineTests(unittest.TestCase):
    def texture(self):
        rng = np.random.default_rng(12)
        frame = np.zeros((240, 320, 3), np.uint8)
        for _ in range(500):
            x, y = rng.integers([12,12],[308,228])
            color = tuple(int(v) for v in rng.integers(60,256,3))
            cv2.circle(frame, (int(x),int(y)), 2, color, -1)
        return frame

    def test_plane_translation_loss_and_reacquisition(self):
        ref = self.texture()
        region = [[20,20],[299,20],[299,219],[20,219]]
        tracker = PlanarTracker(ref, region)
        affine = np.float32([[1,0,7],[0,1,9]])
        shifted = cv2.warpAffine(ref, affine, ref.shape[1::-1])
        h, metrics = tracker.estimate(shifted)
        self.assertIsNotNone(h, metrics)
        np.testing.assert_allclose(warp_points([[60,60],[200,160]],h),[[67,69],[207,169]],atol=1.5)
        self.assertIsNone(tracker.estimate(np.zeros_like(ref))[0])
        self.assertIsNotNone(tracker.estimate(ref)[0])
        self.assertIsNone(PlanarTracker(np.zeros_like(ref),region).estimate(ref)[0])

    def test_horizon_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'horizon'):
            warp_points([[0,0],[2,1]],np.array([[1,0,0],[0,1,0],[-1,0,1]]))

    def test_structure_example_is_downward_and_projects(self):
        scene = load(HERE/'examples/scene_vertical_rollers.json')
        mount = load(HERE/'examples/mount_downward.json')
        pose = predict(mount,[mount['pan']['zero_deg'],mount['tilt']['zero_deg']])
        np.testing.assert_allclose(pose[:3,2],[0,0,-1],atol=1e-12)
        self.assertGreater(scene['rollers'][0]['center_mm'][2],scene['rollers'][1]['center_mm'][2])
        danger, warning = masks(scene,load(HERE/'camera.json'),pose)
        self.assertTrue(danger.any())
        self.assertTrue(warning.any())
        self.assertFalse((danger & warning).any())

    def test_full_video_counts_binding_and_failed_frame(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            video = root/'sample.avi'
            frame = self.texture()
            writer = cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*'MJPG'),10,frame.shape[1::-1])
            self.assertTrue(writer.isOpened())
            for f in [frame,frame,np.zeros_like(frame),frame]:
                writer.write(f)
            writer.release()
            with contextlib.redirect_stdout(io.StringIO()):
                report = prepare(video,root/'prepare',[0])
                self.assertEqual(report['decoded_frames'],4)
                config = load(root/'prepare/sample_0000_template.json')
                config.update(danger_px=[[80,40],[240,40],[240,60],[80,60]],
                              warning_px=[[80,60],[240,60],[240,100],[80,100]],
                              reference_region_px=[[20,20],[299,20],[299,219],[20,219]])
                annotation = root/'annotation.json'; save(annotation,config)
                # Any regression into motor polling is forbidden in the offline path.
                with patch('hand.experimental_3d.tracking.MotionHistory.poll',side_effect=AssertionError('motor read')):
                    report = render(video,annotation,root/'test.mp4','planar',True,320)
            self.assertTrue(report['complete'])
            self.assertEqual(report['saved_frames'],4)
            self.assertEqual(report['counts']['failed'],1)
            rows = (root/'test.jsonl').read_text().splitlines()
            self.assertIn('TRACKING FAILED',rows[2])
            with self.assertRaisesRegex(ValueError,'output exists'):
                render(video,annotation,root/'test.mp4','fixed',False,320)
            config['source_sha256'] = 'incorrect'
            with self.assertRaisesRegex(ValueError,'different video'):
                validate(config,video,frame,'fixed')
            config['source_sha256'] = report['source_sha256']
            config['danger_px'] = [[1,1],[5,1],[3,2],[5,5],[1,5]]
            with self.assertRaisesRegex(ValueError,'convex'):
                validate(config,video,frame,'fixed')


if __name__ == '__main__':
    unittest.main()
