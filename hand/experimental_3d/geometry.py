"""Rigid transforms and projected masks, using only NumPy and OpenCV."""
from itertools import product

import cv2
import numpy as np


def rigid(rotation, position):
    transform = np.eye(4)
    transform[:3, :3] = rotation
    transform[:3, 3] = position
    return transform


def rotation(vector_rad):
    return cv2.Rodrigues(np.asarray(vector_rad, dtype=float).reshape(3))[0]


def inverse(transform):
    transpose = transform[:3, :3].T
    return rigid(transpose, -transpose @ transform[:3, 3])


def transform_points(transform, points):
    return np.asarray(points) @ transform[:3, :3].T + transform[:3, 3]


def joint(axis, command_deg):
    direction = np.asarray(axis["axis"], dtype=float)
    pivot = np.asarray(axis["pivot_mm"], dtype=float)
    norm = np.linalg.norm(direction)
    if not np.isfinite(norm) or norm < 1e-9 or axis["sign"] not in (-1, 1):
        raise ValueError("invalid joint axis/sign")
    angle = np.deg2rad(axis["sign"] * (command_deg - axis["zero_deg"]))
    turn = rotation(direction * (angle / norm))
    return rigid(turn, pivot - turn @ pivot)


def predict(mount, angles):
    """Return camera-to-machine transform. Tilt axis is defined at pan zero.

    Home rotation can point the optical +Z vertically down; machine axes need
    not equal camera axes. The example mount/scene are not video calibration.
    """
    home = rigid(rotation(np.deg2rad(mount["home_rvec_deg"])),
                 mount["home_position_mm"])
    return joint(mount["pan"], angles[0]) @ joint(mount["tilt"], angles[1]) @ home


def intrinsics(camera):
    matrix = np.asarray(camera["matrix"], dtype=float)
    distortion = np.asarray(camera["distortion"], dtype=float).reshape(-1)
    if (matrix.shape != (3, 3) or not np.isfinite(matrix).all()
            or not np.allclose(matrix[2], [0, 0, 1])
            or matrix[0, 0] <= 0 or matrix[1, 1] <= 0
            or distortion.size not in (4, 5, 8, 12, 14)
            or not np.isfinite(distortion).all()):
        raise ValueError("invalid camera intrinsics")
    return matrix, distortion


def image_points(camera, camera_points):
    matrix, distortion = intrinsics(camera)
    return cv2.projectPoints(np.asarray(camera_points, dtype=float),
                             np.zeros(3), np.zeros(3),
                             matrix, distortion)[0].reshape(-1, 2)


def clip_polygon(polygon, width, height):
    """Clip in float coordinates before conversion to pixel indices."""
    for axis, boundary, sign in ((0, 0, 1), (0, width - 1, -1),
                                 (1, 0, 1), (1, height - 1, -1)):
        output = []
        if not len(polygon):
            break
        previous = polygon[-1]
        for current in polygon:
            inside = sign * (current[axis] - boundary) >= 0
            previous_inside = sign * (previous[axis] - boundary) >= 0
            if inside != previous_inside:
                fraction = (boundary - previous[axis]) / (current[axis] - previous[axis])
                output.append(previous + fraction * (current - previous))
            if inside:
                output.append(current)
            previous = current
        polygon = output
    return polygon


def box_mask(box, world_to_camera, camera, scene):
    low, high = (np.asarray(box[key], dtype=float) for key in ("min_mm", "max_mm"))
    if low.shape != (3,) or high.shape != (3,) or not np.all(high > low):
        raise ValueError("invalid box extents")
    corners = np.array(list(product(*zip(low, high))))
    corners = transform_points(world_to_camera, corners)
    if not np.isfinite(corners).all() or np.any(corners[:, 2] <= scene["near_mm"]):
        raise ValueError("volume behind or crossing the camera near plane")

    # Sample distorted edges as well as vertices. The convex hull is an
    # approximate image envelope when lens distortion bends those edges.
    samples = [corners]
    if np.any(camera["distortion"]):
        fractions = np.linspace(0, 1, 17)[1:-1, None]
        for first, start in enumerate(corners):
            for bit in (1, 2, 4):
                last = first ^ bit
                if last > first:
                    samples.append(start + fractions * (corners[last] - start))
    points = image_points(camera, np.concatenate(samples))
    width, height = camera["image_size"]
    if not np.isfinite(points).all() or np.max(np.abs(points)) > 100 * max(width, height):
        raise ValueError("unbounded projected coordinates")
    hull = cv2.convexHull(points.astype(np.float32)).reshape(-1, 2)
    polygon = clip_polygon(hull, width, height)
    mask = np.zeros((height, width), dtype=np.uint8)
    if len(polygon) >= 3:
        pixels = np.rint(polygon).astype(np.int32)
        if cv2.contourArea(pixels) > 0:
            cv2.fillConvexPoly(mask, pixels, 1)
    if np.count_nonzero(mask) > scene["max_image_fraction"] * mask.size:
        raise ValueError("projected volume exceeds image coverage limit")
    return mask.astype(bool)


def masks(scene, camera, camera_to_world):
    if not (0 < scene["near_mm"] and 0 < scene["max_image_fraction"] <= 1):
        raise ValueError("invalid projection limits")
    world_to_camera = inverse(camera_to_world)
    danger = box_mask(scene["danger"], world_to_camera, camera, scene)
    warning = box_mask(scene["warning"], world_to_camera, camera, scene)
    return danger, warning & ~danger


def overlap(hand, danger, warning):
    if hand.shape != danger.shape or warning.shape != danger.shape:
        raise ValueError("mask sizes differ")
    count_danger = int(np.count_nonzero(hand & danger))
    count_warning = int(np.count_nonzero(hand & warning & ~danger))
    label = ("POSSIBLE DANGER" if count_danger else
             "POSSIBLE WARNING" if count_warning else "NO IMAGE OVERLAP")
    return label, count_danger, count_warning
