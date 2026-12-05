"""Image-based pose estimates from fixed, surveyed machine references."""
import cv2
import numpy as np

from .geometry import image_points, intrinsics, inverse, rigid, rotation, transform_points


def solve_pose(camera, world, pixels, max_rms=2.0):
    world = np.ascontiguousarray(world, dtype=float)
    pixels = np.ascontiguousarray(pixels, dtype=float)
    if (world.ndim != 2 or world.shape[1] != 3 or len(world) < 6
            or pixels.shape != (len(world), 2) or not np.isfinite(world).all()
            or not np.isfinite(pixels).all()):
        raise ValueError("PnP needs at least six finite 3D/2D correspondences")
    singular = np.linalg.svd(world - world.mean(axis=0), compute_uv=False)
    if singular[-1] < max(1.0, singular[0] * 0.01):
        raise ValueError("PnP references need depth spread across fixed surfaces")
    matrix, distortion = intrinsics(camera)
    ok, rvec, tvec = cv2.solvePnP(world, pixels, matrix, distortion,
                                  flags=cv2.SOLVEPNP_SQPNP)
    if not ok:
        raise ValueError("PnP did not converge")
    rvec, tvec = cv2.solvePnPRefineLM(world, pixels, matrix, distortion, rvec, tvec)
    world_to_camera = rigid(rotation(rvec), tvec.ravel())
    points = transform_points(world_to_camera, world)
    if np.any(points[:, 2] <= 0):
        raise ValueError("PnP places references behind the camera")
    errors = np.linalg.norm(image_points(camera, points) - pixels, axis=1)
    rms = float(np.sqrt(np.mean(errors ** 2)))
    if not np.isfinite(rms) or rms > max_rms or errors.max() > 2 * max_rms:
        raise ValueError(f"PnP reprojection RMS {rms:.3f}px, max {errors.max():.3f}px")
    return inverse(world_to_camera), rms


class MarkerDetector:
    def __init__(self, layout, roi=None, scale=0.5):
        if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "ArucoDetector"):
            raise ValueError("OpenCV with ArUcoDetector is required for markers")
        dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, layout["dictionary"]))
        params = cv2.aruco.DetectorParameters()
        params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        self.detector = cv2.aruco.ArucoDetector(dictionary, params)
        self.layout = layout["corners_mm"]
        if not 0 < scale <= 1:
            raise ValueError("marker scale must be in (0, 1]")
        self.roi = roi
        self.scale = scale

    def correspondences(self, frame):
        height, width = frame.shape[:2]
        x, y, w, h = self.roi or (0, 0, width, height)
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
            raise ValueError("marker ROI outside input image")
        size = (max(1, round(w * self.scale)), max(1, round(h * self.scale)))
        crop = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2GRAY)
        small = cv2.resize(crop, size, interpolation=cv2.INTER_AREA)
        corners, ids, _ = self.detector.detectMarkers(small)
        world, pixels = [], []
        if ids is None:
            raise ValueError("no fixed markers detected")
        ids = ids.ravel()
        for marker_id, image_corners in zip(ids, corners):
            key = str(marker_id)
            if key in self.layout and np.count_nonzero(ids == marker_id) == 1:
                world.extend(self.layout[key])
                pixels.extend((image_corners.reshape(4, 2) + 0.5)
                              * [w / size[0], h / size[1]] - 0.5 + [x, y])
        return world, pixels
