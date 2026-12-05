"""Strict fixed-structure feature masks and a limited 2D similarity fit.

The manually reviewed masks describe this recording, not a roller/hand
segmenter. Patch footprints, including pyramid/rotation margins, must fit
inside those masks in BOTH reference and current frames.
"""
import cv2
import numpy as np

from .planar import polygon_mask, warp_points


def allowed_mask(shape, regions, excluded):
    mask = np.zeros(shape[:2], np.uint8)
    for region in regions:
        mask |= polygon_mask(shape, region).astype(np.uint8)
    for region in excluded:
        mask[polygon_mask(shape, region)] = 0
    return mask * 255


class StaticStructureTracker:
    def __init__(self, reference, regions, excluded):
        self.shape = reference.shape[:2]
        self.regions, self.excluded = regions, excluded
        self.mask = allowed_mask(self.shape, regions, excluded)
        self.region_masks = [polygon_mask(self.shape, region) for region in regions]
        self.region_clearances = [self.distance(mask.astype(np.uint8) * self.mask)
                                  for mask in self.region_masks]
        # Padding makes the image edge an excluded area too.
        padded = np.pad(self.mask, 1)
        self.clearance = cv2.distanceTransform(padded, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)[1:-1,1:-1]
        self.orb = cv2.ORB_create(nfeatures=1500, nlevels=3, patchSize=15,
                                  edgeThreshold=8, fastThreshold=5)
        self.reference_keys, self.reference_descriptors, self.reference_raw = self.features(reference)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.debug = {}
        # Exclusions constrain ORB evidence only, never the user's zone geometry
        # or the independent template diagnostic.
        self.template_clearances = [self.distance(mask.astype(np.uint8))
                                    for mask in self.region_masks]
        grey = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
        corner_score = cv2.cornerMinEigenVal(grey, 3)
        self.templates = []
        for region, clearance in zip(self.region_masks, self.template_clearances):
            score = corner_score.copy()
            score[~region | (clearance < 15)] = -1
            y, x = np.unravel_index(np.argmax(score), score.shape)
            if score[y, x] <= 0:
                self.templates.append(None)
            else:
                self.templates.append((int(x), int(y), grey[y-10:y+11, x-10:x+11].copy()))

    @staticmethod
    def distance(mask):
        return cv2.distanceTransform(np.pad(mask, 1), cv2.DIST_L2,
                                     cv2.DIST_MASK_PRECISE)[1:-1, 1:-1]

    @staticmethod
    def radius(key):
        # ORB rotation square diagonal plus image-pyramid blur margin.
        return float(np.ceil(np.sqrt(2) * key.size / 2 + 4 * key.size / 15 + 1))

    def features(self, frame, visible_regions=None):
        active = self.active_regions(visible_regions)
        mask = np.zeros(self.shape, np.uint8)
        for i in active:
            mask[self.region_masks[i]] = self.mask[self.region_masks[i]]
        keys, descriptors = self.orb.detectAndCompute(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY), mask)
        keep = [i for i,k in enumerate(keys)
                if any(self.region_clearances[r][int(round(k.pt[1])),int(round(k.pt[0]))]
                       >= self.radius(k) for r in active)]
        return ([keys[i] for i in keep], None if not keep else descriptors[keep], keys)

    def supports(self, key, region):
        x, y = map(lambda v:int(round(v)), key.pt)
        return (0 <= x < self.shape[1] and 0 <= y < self.shape[0]
                and self.region_clearances[region][y,x] >= self.radius(key))

    def active_regions(self, visible_regions):
        # Optional indices describe externally known visibility. With no input,
        # a region still needs independent matched inlier evidence to be used.
        active = list(range(len(self.regions))) if visible_regions is None else list(visible_regions)
        if any(not isinstance(i, (int, np.integer)) or not 0 <= i < len(self.regions) for i in active):
            raise ValueError('invalid visible structure region index')
        return sorted(set(active))

    def estimate(self, frame, visible_regions=None):
        # A two-template fit has no redundant evidence for RANSAC validation.
        # Keep templates as diagnostics, but never let them bypass ORB checks.
        return self.estimate_orb(frame, visible_regions)

    def estimate_templates(self, frame):
        if frame.shape[:2] != self.shape:
            raise ValueError('static structure image size changed')
        metrics = dict(method='fixed_support_templates', matches=0, inliers=0,
                       reason='fixed support templates unavailable')
        if len(self.templates) < 2 or any(t is None for t in self.templates):
            return None, metrics
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        source, target, scores, margins = [], [], [], []
        for template, region, clearance in zip(self.templates, self.region_masks, self.template_clearances):
            x, y, patch = template
            response = cv2.matchTemplate(grey, patch, cv2.TM_CCOEFF_NORMED)
            allowed = (clearance[10:-10, 10:-10] >= 15) & region[10:-10, 10:-10]
            response[~allowed] = -1
            _, score, _, peak = cv2.minMaxLoc(response)
            px, py = peak
            response[max(0, py-8):py+9, max(0, px-8):px+9] = -1
            margin = float(score-response.max())
            if score < .95 or margin < .05:
                metrics['reason'] = 'occluded or ambiguous fixed support template'
                return None, metrics
            source.append([x, y]); target.append([px+10, py+10])
            scores.append(float(score)); margins.append(margin)
        source, target = np.asarray(source, float), np.asarray(target, float)
        # This experiment intentionally supports exactly two separated anchors.
        # Further regions use the ORB fit rather than silently discarding points.
        if len(source) != 2 or np.linalg.norm(source[1]-source[0]) < self.shape[1]*.4:
            return None, metrics
        src = complex(*(source[1]-source[0]))
        dst = complex(*(target[1]-target[0]))
        ratio = dst/src
        scale, angle = abs(ratio), float(np.rad2deg(np.angle(ratio)))
        if not .85 <= scale <= 1.2 or abs(angle) > 12:
            metrics['reason'] = 'outside limited 2D fixed support model'
            return None, metrics
        turn = np.array([[ratio.real, -ratio.imag], [ratio.imag, ratio.real]])
        h = np.eye(3); h[:2, :2] = turn; h[:2, 2] = target[0]-turn@source[0]
        metrics.update(matches=2, inliers=2, supported_regions=2,
                       template_scores=scores, ambiguity_margins=margins,
                       scale=float(scale), rotation_deg=angle,
                       reason='two fixed support templates; limited 2D proxy, not nip depth')
        self.debug = dict(method='fixed_support_templates', template_source=source,
                          template_target=target)
        return h, metrics

    def estimate_orb(self, frame, visible_regions=None):
        if frame.shape[:2] != self.shape:
            raise ValueError('static structure image size changed')
        active = self.active_regions(visible_regions)
        keys, descriptors, raw = self.features(frame, active)
        metrics = dict(reference_features=len(self.reference_keys), current_features=len(keys),
                       method='strict_orb_similarity', status='INSUFFICIENT_REFERENCE',
                       active_regions=active, used_regions=[], supported_regions=0,
                       matches=0, inliers=0, reason='fixed structure features unavailable')
        self.debug = dict(reference_keypoints=self.reference_keys,current_keypoints=keys,
                          raw_keypoints=raw,matches=[],inliers=None)
        if self.reference_descriptors is None or descriptors is None:
            return None, metrics
        if len(active) < 2:
            metrics['reason'] = 'need separated fixed structures; one-sided tracking is unverified'
            return None, metrics
        pairs = self.matcher.knnMatch(self.reference_descriptors,descriptors,k=2)
        reverse = self.matcher.knnMatch(descriptors,self.reference_descriptors,k=2)
        mutual = {a.queryIdx:a.trainIdx for pair in reverse if len(pair)==2
                  for a,b in [pair] if a.distance < .75*b.distance and a.distance < 60}
        good = [a for pair in pairs if len(pair)==2 for a,b in [pair]
                if a.distance < .75*b.distance and a.distance < 60
                and mutual.get(a.trainIdx)==a.queryIdx
                and sum(self.supports(self.reference_keys[a.queryIdx],r)
                        and self.supports(keys[a.trainIdx],r) for r in active)==1]
        # Different pyramid octaves of the same corner are not independent evidence.
        distinct = []
        source_positions = np.empty((len(good),2))
        target_positions = np.empty((len(good),2))
        for match in sorted(good, key=lambda m:m.distance):
            source = self.reference_keys[match.queryIdx].pt
            target = keys[match.trainIdx].pt
            n = len(distinct)
            if (np.all(np.sum((source_positions[:n]-source)**2,axis=1) >= 9)
                    and np.all(np.sum((target_positions[:n]-target)**2,axis=1) >= 9)):
                source_positions[n],target_positions[n] = source,target
                distinct.append(match)
        good = distinct
        self.debug['matches'] = good
        metrics['matches'] = len(good)
        if len(good) < 6:
            metrics['reason'] = 'too few fixed structure matches'
            return None, metrics
        src = np.float32([self.reference_keys[m.queryIdx].pt for m in good])
        dst = np.float32([keys[m.trainIdx].pt for m in good])
        affine, inliers = cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,
                                     ransacReprojThreshold=1.5,maxIters=2000,confidence=.99)
        if affine is None or inliers is None or not np.isfinite(affine).all():
            metrics['reason'] = 'fixed structure similarity fit failed'
            return None, metrics
        keep = inliers.ravel().astype(bool)
        self.debug['inliers'] = keep
        metrics.update(inliers=int(keep.sum()),inlier_ratio=float(keep.mean()))
        if keep.sum()<6 or keep.mean()<.65:
            metrics['reason'] = 'insufficient fixed structure consensus'
            return None, metrics
        # Evidence at separate structures, not six scales of one corner.
        used = []
        for r in active:
            region = self.region_masks[r]
            inside = np.array([region[round(y),round(x)] and region[round(v),round(u)]
                               for (x,y),(u,v) in zip(src[keep],dst[keep])])
            if (inside.sum() >= 2 and np.linalg.norm(np.ptp(src[keep][inside],axis=0)) >= 8
                    and np.linalg.norm(np.ptp(dst[keep][inside],axis=0)) >= 8):
                used.append(r)
        metrics.update(supported_regions=len(used), used_regions=used)
        if (len(used) < 2 or np.ptp(src[keep,0]) < self.shape[1]*.4
                or np.ptp(dst[keep,0]) < self.shape[1]*.4
                or cv2.contourArea(cv2.convexHull(src[keep])) < 25
                or cv2.contourArea(cv2.convexHull(dst[keep])) < 25):
            metrics['reason'] = 'need separated fixed structures'
            return None, metrics
        h = np.vstack([affine,[0,0,1]])
        residual = warp_points(src[keep],h)-dst[keep]
        rms = float(np.sqrt(np.mean(np.sum(residual**2,axis=1))))
        scale = float(np.hypot(affine[0,0],affine[1,0]))
        angle = float(np.rad2deg(np.arctan2(affine[1,0],affine[0,0])))
        metrics.update(rms_px=rms,scale=scale,rotation_deg=angle)
        if (not np.isfinite([rms,scale,angle]).all() or rms>1.2
                or not .85<=scale<=1.2 or abs(angle)>12
                or np.linalg.det(affine[:,:2]) <= 0):
            metrics['reason'] = 'outside limited 2D fixed structure model'
            return None, metrics
        metrics.update(status='TRACKED', reason='fixed structures only; 2D proxy, not nip depth')
        return h,metrics
