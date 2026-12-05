"""Reference-to-frame homography experiment; no motor state or depth estimate."""
import cv2
import numpy as np


def warp_points(points, homography):
    points = np.asarray(points, np.float64).reshape(-1, 2)
    homogeneous = np.c_[points, np.ones(len(points))] @ homography.T
    if (not np.isfinite(homogeneous).all()
            or np.any(np.abs(homogeneous[:, 2]) < 1e-6)
            or np.any(homogeneous[:, 2] <= 0)):
        raise ValueError("homography crosses projective horizon")
    return homogeneous[:, :2] / homogeneous[:, 2, None]


def polygon_mask(shape, points):
    from .geometry import clip_polygon
    polygon = clip_polygon(np.asarray(points, np.float64), shape[1], shape[0])
    result = np.zeros(shape[:2], np.uint8)
    if len(polygon) >= 3:
        cv2.fillPoly(result, [np.rint(polygon).astype(np.int32)], 1)
    return result.astype(bool)


class PlanarTracker:
    """Independent matches to the original reference; never hold a failed pose.

    A successful fit only supports the selected reference plane. Inlier RMS
    does not measure error at the noncoplanar nip or actual hand depth.
    """
    def __init__(self, frame, region):
        self.region = np.asarray(region, np.float32)
        self.shape = frame.shape[:2]
        self.orb = cv2.ORB_create(nfeatures=3500, fastThreshold=8, edgeThreshold=12)
        mask = polygon_mask(self.shape, self.region).astype(np.uint8) * 255
        self.keys, self.descriptors = self.orb.detectAndCompute(
            cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), mask)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.reference_area = cv2.contourArea(cv2.convexHull(self.region))
        self.reference_hull_area = 0
        self.debug = {}
        if self.keys:
            self.reference_hull_area = cv2.contourArea(cv2.convexHull(
                np.float32([k.pt for k in self.keys])))

    def estimate(self, frame):
        self.debug = {'reference_keypoints': self.keys, 'current_keypoints': [],
                      'matches': [], 'inliers': None}
        metrics = {"matches": 0, "inliers": 0, "reason": "insufficient reference texture"}
        if self.descriptors is None or len(self.keys) < 12:
            return None, metrics
        keys, descriptors = self.orb.detectAndCompute(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), None)
        self.debug['current_keypoints'] = keys
        if descriptors is None or len(keys) < 12:
            metrics['reason'] = 'insufficient frame texture'
            return None, metrics
        pairs = self.matcher.knnMatch(self.descriptors, descriptors, k=2)
        good = [a for pair in pairs if len(pair) == 2 for a, b in [pair]
                if a.distance < .72 * b.distance and a.distance < 65]
        # A repeated pattern must not map several reference points to one point.
        good = list({m.trainIdx: m for m in sorted(good, key=lambda m: -m.distance)}.values())
        metrics['matches'] = len(good)
        self.debug['matches'] = good
        if len(good) < 12:
            metrics['reason'] = 'too few distinct matches'
            return None, metrics
        src = np.float32([self.keys[m.queryIdx].pt for m in good])
        dst = np.float32([keys[m.trainIdx].pt for m in good])
        h, inliers = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
        if h is None or inliers is None or not np.isfinite(h).all():
            metrics['reason'] = 'homography fit failed'
            return None, metrics
        keep = inliers.ravel().astype(bool)
        self.debug['inliers'] = keep
        metrics.update(inliers=int(keep.sum()), inlier_ratio=float(keep.mean()))
        if keep.sum() < 12 or keep.mean() < .55:
            metrics['reason'] = 'insufficient RANSAC consensus'
            return None, metrics
        try:
            prediction = warp_points(src[keep], h)
            region = warp_points(self.region, h)
        except ValueError as exc:
            metrics['reason'] = str(exc)
            return None, metrics
        rms = float(np.sqrt(np.mean(np.sum((prediction - dst[keep])**2, axis=1))))
        coverage = cv2.contourArea(cv2.convexHull(src[keep])) / max(self.reference_hull_area, 1)
        area_ratio = abs(cv2.contourArea(region.astype(np.float32))) / max(self.reference_area, 1)
        metrics.update(rms_px=rms, reference_coverage=float(coverage), area_ratio=float(area_ratio))
        if rms > 2.5 or coverage < .20:
            metrics['reason'] = 'large residual or clustered matches'
            return None, metrics
        if (not cv2.isContourConvex(region.astype(np.float32)) or not .2 < area_ratio < 5
                or cv2.contourArea(region.astype(np.float32), oriented=True)
                   * cv2.contourArea(self.region, oriented=True) <= 0
                or np.max(np.abs(region)) > 4 * max(self.shape)):
            metrics['reason'] = 'implausible projected reference region'
            return None, metrics
        metrics['reason'] = 'reference plane fit only; nip depth unverified'
        return h, metrics
