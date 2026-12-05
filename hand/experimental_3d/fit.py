"""Fit a two-revolute-joint model in the gauge fixed by command zero/sign."""
from copy import deepcopy

import cv2
import numpy as np

from .geometry import predict, rotation


def axis_basis(direction):
    direction = np.asarray(direction, dtype=float)
    direction /= np.linalg.norm(direction)
    seed = np.eye(3)[np.argmin(np.abs(direction))]
    first = np.cross(direction, seed)
    first /= np.linalg.norm(first)
    return direction, np.stack((first, np.cross(direction, first)), axis=1)


def fit_mount(initial, rows, limits=(15.0, 1.5), max_iterations=60):
    """Fit axis directions/lines and camera home position/orientation."""
    angles = np.asarray([row["angles_deg"] for row in rows], dtype=float)
    poses = np.asarray([row["camera_to_machine"] for row in rows], dtype=float)
    if (len(rows) < 9 or angles.shape != (len(rows), 2)
            or poses.shape != (len(rows), 4, 4)
            or not np.isfinite(angles).all() or not np.isfinite(poses).all()):
        raise ValueError("need at least nine finite command/pose samples")
    if (np.any(np.ptp(angles, axis=0) < 20)
            or len(np.unique(angles.round(1), axis=0)) < 9
            or np.linalg.svd(angles - angles.mean(axis=0), compute_uv=False)[-1] < 15):
        raise ValueError("need independent pan/tilt sweeps spanning >=20 degrees on each axis")
    residual_report(initial, rows)
    axes = [axis_basis(initial[key]["axis"]) for key in ("pan", "tilt")]
    scale_mm = 100.0
    values = np.zeros(14)
    for start, name, (_, basis) in zip((0, 4), ("pan", "tilt"), axes):
        values[start+2:start+4] = basis.T @ np.asarray(initial[name]["pivot_mm"]) / scale_mm
    values[8:11] = np.asarray(initial["home_position_mm"]) / scale_mm
    values[11:14] = np.deg2rad(initial["home_rvec_deg"])

    def model(parameters):
        mount = deepcopy(initial)
        for start, name, (direction, basis) in zip((0, 4), ("pan", "tilt"), axes):
            turn = rotation(basis @ parameters[start:start+2])
            mount[name]["axis"] = (turn @ direction).tolist()
            mount[name]["pivot_mm"] = (
                turn @ basis @ parameters[start+2:start+4] * scale_mm).tolist()
        mount["home_position_mm"] = (parameters[8:11] * scale_mm).tolist()
        mount["home_rvec_deg"] = np.rad2deg(parameters[11:14]).tolist()
        return mount

    def residual(parameters):
        mount = model(parameters)
        estimates = np.array([predict(mount, angle) for angle in angles])
        translations = (estimates[:, :3, 3] - poses[:, :3, 3]) / scale_mm
        rotations = estimates[:, :3, :3] - poses[:, :3, :3]
        return np.column_stack((translations, rotations.reshape(len(rows), 9) / np.sqrt(2))).ravel()

    def jacobian(parameters):
        epsilon = 1e-5
        return np.column_stack([(residual(parameters + step) - residual(parameters - step))
                                / (2 * epsilon) for step in epsilon * np.eye(len(parameters))])

    damping = 1e-3
    for _ in range(max_iterations):
        error = residual(values)
        derivative = jacobian(values)
        step = np.linalg.solve(derivative.T @ derivative + damping * np.eye(len(values)),
                               -derivative.T @ error)
        if np.linalg.norm(step) < 1e-9:
            break
        if np.linalg.norm(residual(values + step)) < np.linalg.norm(error):
            values += step
            damping = max(damping / 3, 1e-10)
        else:
            damping *= 10
    singular = np.linalg.svd(jacobian(values), compute_uv=False)
    if singular[-1] < singular[0] * 1e-4:
        raise ValueError(f"axis/offset fit poorly constrained, singular ratio {singular[-1]/singular[0]:.3g}")
    mount = model(values)
    report = residual_report(mount, rows)
    report["jacobian_condition"] = float(singular[0] / singular[-1])
    if report["position_p95_mm"] > limits[0] or report["rotation_p95_deg"] > limits[1]:
        raise ValueError(f"fit residuals exceed limits: {report}")
    return mount, report


def residual_report(mount, rows):
    position, angle = [], []
    for row in rows:
        estimate = predict(mount, row["angles_deg"])
        actual = np.asarray(row["camera_to_machine"], dtype=float)
        if (actual.shape != (4, 4) or not np.isfinite(actual).all()
                or not np.allclose(actual[3], [0, 0, 0, 1])
                or not np.allclose(actual[:3, :3].T @ actual[:3, :3], np.eye(3), atol=1e-5)
                or not np.isclose(np.linalg.det(actual[:3, :3]), 1, atol=1e-5)
                or not np.isfinite(row["reprojection_rms_px"])
                or row["reprojection_rms_px"] < 0):
            raise ValueError("invalid pose or reprojection residual")
        error = estimate[:3, :3].T @ actual[:3, :3]
        position.append(np.linalg.norm(estimate[:3, 3] - actual[:3, 3]))
        angle.append(np.rad2deg(np.linalg.norm(cv2.Rodrigues(error)[0])))
    return {"samples": len(rows),
            "position_rms_mm": float(np.sqrt(np.mean(np.square(position)))),
            "position_p95_mm": float(np.percentile(position, 95)),
            "rotation_rms_deg": float(np.sqrt(np.mean(np.square(angle)))),
            "rotation_p95_deg": float(np.percentile(angle, 95)),
            "pnp_rms_p95_px": float(np.percentile([r["reprojection_rms_px"] for r in rows], 95))}
