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
        # Padding makes the image edge an excluded area too.
        padded = np.pad(self.mask, 1)
        self.clearance = cv2.distanceTransform(padded, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)[1:-1,1:-1]
        self.orb = cv2.ORB_create(nfeatures=1500, nlevels=3, patchSize=15,
                                  edgeThreshold=8, fastThreshold=5)
        self.reference_keys, self.reference_descriptors, self.reference_raw = self.features(reference)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.region_masks = [polygon_mask(self.shape, region) for region in regions]
        self.debug = {}
        grey = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
        corner_score = cv2.cornerMinEigenVal(grey, 3)
        self.templates = []
        for region in self.region_masks:
            score = corner_score.copy()
            score[~region | (self.clearance < 15)] = -1
            y, x = np.unravel_index(np.argmax(score), score.shape)
            if score[y, x] <= 0:
                self.templates.append(None)
            else:
                self.templates.append((int(x), int(y), grey[y-10:y+11, x-10:x+11].copy()))

    @staticmethod
    def radius(key):
        # ORB rotation square diagonal plus image-pyramid blur margin.
        return float(np.ceil(np.sqrt(2) * key.size / 2 + 4 * key.size / 15))

    def features(self, frame):
        keys, descriptors = self.orb.detectAndCompute(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY), self.mask)
        keep = [i for i,k in enumerate(keys)
                if self.clearance[int(round(k.pt[1])),int(round(k.pt[0]))] >= self.radius(k)]
        return ([keys[i] for i in keep], None if not keep else descriptors[keep], keys)

    def estimate(self, frame):
        # Two distinctive, separated support corners are more repeatable here
        # than tiny ORB descriptors of a nearly textureless support strip.
        result = self.estimate_templates(frame)
        if result[0] is not None:
            return result
        h, metrics = self.estimate_orb(frame)
        metrics['method'] = 'strict_orb_similarity'
        return h, metrics

    def estimate_templates(self, frame):
        if frame.shape[:2] != self.shape:
            raise ValueError('static structure image size changed')
        metrics = dict(method='fixed_support_templates', matches=0, inliers=0,
                       reason='fixed support templates unavailable')
        if len(self.templates) < 2 or any(t is None for t in self.templates):
            return None, metrics
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        source, target, scores, margins = [], [], [], []
        for template, region in zip(self.templates, self.region_masks):
            x, y, patch = template
            response = cv2.matchTemplate(grey, patch, cv2.TM_CCOEFF_NORMED)
            allowed = (self.clearance[10:-10, 10:-10] >= 15) & region[10:-10, 10:-10]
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

    def estimate_orb(self, frame):
        if frame.shape[:2] != self.shape:
            raise ValueError('static structure image size changed')
        keys, descriptors, raw = self.features(frame)
        metrics = dict(reference_features=len(self.reference_keys), current_features=len(keys),
                       matches=0, inliers=0, reason='fixed structure features unavailable')
        self.debug = dict(reference_keypoints=self.reference_keys,current_keypoints=keys,
                          raw_keypoints=raw,matches=[],inliers=None)
        if self.reference_descriptors is None or descriptors is None:
            return None, metrics
        pairs = self.matcher.knnMatch(self.reference_descriptors,descriptors,k=2)
        good = [a for pair in pairs if len(pair)==2 for a,b in [pair]
                if a.distance < .75*b.distance and a.distance < 60]
        good = list({m.trainIdx:m for m in sorted(good,key=lambda m:-m.distance)}.values())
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
        supported = 0
        for region in self.region_masks:
            inside = [region[int(round(y)),int(round(x))] for x,y in src[keep]]
            if sum(inside) >= 2:
                supported += 1
        metrics['supported_regions'] = supported
        if supported < 2 or np.ptp(src[keep,0]) < self.shape[1]*.4:
            metrics['reason'] = 'need separated fixed structures'
            return None, metrics
        h = np.vstack([affine,[0,0,1]])
        residual = warp_points(src[keep],h)-dst[keep]
        rms = float(np.sqrt(np.mean(np.sum(residual**2,axis=1))))
        scale = float(np.hypot(affine[0,0],affine[1,0]))
        angle = float(np.rad2deg(np.arctan2(affine[1,0],affine[0,0])))
        metrics.update(rms_px=rms,scale=scale,rotation_deg=angle)
        if rms>1.2 or not .85<=scale<=1.2 or abs(angle)>12:
            metrics['reason'] = 'outside limited 2D fixed structure model'
            return None, metrics
        metrics['reason'] = 'fixed structures only; 2D proxy, not nip depth'
        return h,metrics
