"""Fixed-structure evidence, visibility and robust-fit regression checks."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from .structure import StaticStructureTracker


class StructureTests(unittest.TestCase):
    def setUp(self):
        cv2.setNumThreads(1)
        self.frame = np.random.default_rng(51).integers(0,256,(240,400,3),dtype=np.uint8)
        self.regions = [[[10,30],[140,30],[140,210],[10,210]],
                        [[260,30],[390,30],[390,210],[260,210]]]
        self.excluded = [[[0,0],[399,0],[399,55],[0,55]]]

    def tracker(self, excluded=None):
        return StaticStructureTracker(self.frame,self.regions,
                                      self.excluded if excluded is None else excluded)

    def assert_insufficient(self, result):
        h, metrics = result
        self.assertIsNone(h,metrics)
        self.assertEqual(metrics['status'],'INSUFFICIENT_REFERENCE')
        return metrics

    def test_known_transform_and_patch_support_in_both_images(self):
        tracker = self.tracker()
        affine = cv2.getRotationMatrix2D((200,120),2,1.01)
        affine[:,2] += [2,1]
        current = cv2.warpAffine(self.frame,affine,(400,240))
        h, metrics = tracker.estimate(current)
        self.assertIsNotNone(h,metrics)
        self.assertEqual(metrics['status'],'TRACKED')
        self.assertEqual(metrics['used_regions'],[0,1])
        controls = np.float32([[70,90],[320,160]])
        np.testing.assert_allclose(controls @ h[:2,:2].T+h[:2,2],
                                   controls @ affine[:,:2].T+affine[:,2],atol=.6)
        for keys in (tracker.reference_keys,tracker.debug['current_keypoints']):
            self.assertTrue(keys)
            for key in keys:
                self.assertTrue(any(tracker.supports(key,r) for r in (0,1)))
                x,y = map(round,key.pt)
                radius = int(tracker.radius(key))
                # Every pixel in the conservative descriptor-support disk is allowed.
                yy,xx = np.ogrid[-radius:radius+1,-radius:radius+1]
                disk = xx*xx+yy*yy < radius*radius
                self.assertTrue(np.all(tracker.mask[y-radius:y+radius+1,
                                                     x-radius:x+radius+1][disk]))

    def test_unknown_occlusion_and_explicit_invisibility_do_not_use_right(self):
        tracker = self.tracker()
        current = self.frame.copy()
        current[:,250:] = 0
        metrics = self.assert_insufficient(tracker.estimate(current))
        self.assertNotIn(1,metrics['used_regions'])
        metrics = self.assert_insufficient(tracker.estimate(self.frame,visible_regions=[0]))
        self.assertEqual(metrics['active_regions'],[0])
        for key in tracker.debug['current_keypoints']:
            self.assertTrue(tracker.supports(key,0))
        self.assert_insufficient(tracker.estimate(self.frame,visible_regions=[]))

    def test_single_region_and_tiny_fake_right_region_are_insufficient(self):
        for regions in (self.regions[:1],self.regions[:1]+[[[399,0],[356,0],[372,20]]]):
            tracker = StaticStructureTracker(self.frame,regions,self.excluded)
            self.assert_insufficient(tracker.estimate(self.frame))

    def test_exclusions_only_constrain_orb_and_templates_cannot_bypass_it(self):
        tracker = self.tracker(excluded=self.regions)
        self.assertFalse(tracker.reference_keys)
        # Independent template diagnostics still see both fixed structures.
        self.assertIsNotNone(tracker.estimate_templates(self.frame)[0])
        self.assert_insufficient(tracker.estimate(self.frame))

    def test_roller_changes_and_texture_outside_structures_are_ignored(self):
        tracker = self.tracker()
        current = self.frame.copy()
        current[:56] = 0
        current[:,150:250] = 255
        h, metrics = tracker.estimate(current)
        self.assertIsNotNone(h,metrics)
        np.testing.assert_allclose(h,np.eye(3),atol=.01)
        self.assert_insufficient(tracker.estimate(np.zeros_like(current)))

    def test_repeated_right_texture_cannot_substitute_for_left(self):
        tracker = self.tracker()
        current = self.frame.copy()
        current[:,10:141] = current[:,260:391]
        self.assert_insufficient(tracker.estimate(current))

    def test_ransac_rejects_bad_consensus_residual_and_model(self):
        tracker = self.tracker()
        original = cv2.estimateAffinePartial2D

        def altered(kind):
            def fit(src,dst,**kwargs):
                affine, inliers = original(src,dst,**kwargs)
                if kind=='consensus':
                    inliers[:] = 0
                    inliers[:6] = 1
                elif kind=='residual':
                    affine[0,2] += 2
                elif kind=='scale':
                    affine[:,:2] *= 1.3
                elif kind=='nonfinite':
                    affine[0,0] = np.nan
                return affine,inliers
            return fit

        for kind in ('consensus','residual','scale','nonfinite'):
            with self.subTest(kind=kind), patch(
                    'hand.experimental_3d.structure.cv2.estimateAffinePartial2D',
                    side_effect=altered(kind)):
                self.assert_insufficient(tracker.estimate(self.frame))

    def test_overlapping_polygons_cannot_supply_two_separated_structures(self):
        regions = [self.regions[0],self.regions[0]]
        tracker = StaticStructureTracker(self.frame,regions,self.excluded)
        self.assert_insufficient(tracker.estimate(self.frame))

    def test_collinear_points_and_duplicate_octaves_are_not_independent_evidence(self):
        for xs in ([50,70,90,280,300,320],[70,70.5,71,300,300.5,301]):
            with self.subTest(xs=xs):
                tracker = self.tracker()
                keys = [cv2.KeyPoint(float(x),120.,15.) for x in xs]
                descriptors = np.random.default_rng(7).integers(0,256,(6,32),dtype=np.uint8)
                tracker.reference_keys = keys
                tracker.reference_descriptors = descriptors
                with patch.object(tracker,'features',return_value=(keys,descriptors,keys)):
                    self.assert_insufficient(tracker.estimate(self.frame))


if __name__=='__main__':
    unittest.main()
