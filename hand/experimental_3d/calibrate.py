"""Capture settled MJPEG frames, calibrate intrinsics, solve PnP and fit the mount."""
import argparse
from copy import deepcopy
from itertools import product
from pathlib import Path
import time
from urllib.parse import urlsplit

import cv2
import numpy as np

from .fit import fit_mount, residual_report
from .geometry import image_points, inverse, predict, transform_points
from .io import HERE, LatestStream, check_size, load, read_image, save
from .tracking import MotionHistory
from .vision import MarkerDetector, solve_pose


def checkerboard(images, columns, rows, square_mm, crop, max_rms, provenance):
    if min(columns, rows) < 3 or not np.isfinite(square_mm) or square_mm <= 0:
        raise ValueError("invalid checkerboard dimensions")
    if min(crop[:2]) < 0 or min(crop[2:]) <= 0:
        raise ValueError("invalid sensor crop")
    board = np.zeros((columns * rows, 3), dtype=np.float32)
    board[:, :2] = np.mgrid[:columns, :rows].T.reshape(-1, 2) * square_mm
    worlds, pixels, used, skipped = [], [], [], []
    size = None
    for path in images:
        image = read_image(path)
        if size is not None and image.shape[1::-1] != size:
            raise ValueError("checkerboard images have inconsistent dimensions")
        size = image.shape[1::-1]
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        ok, corners = cv2.findChessboardCornersSB(gray, (columns, rows))
        if ok:
            worlds.append(board)
            pixels.append(corners)
            used.append(str(path))
        else:
            skipped.append(str(path))
    if len(used) < 8:
        raise ValueError(f"need at least eight detected checkerboard views; used={used}, skipped={skipped}")
    coverage = np.concatenate(pixels).reshape(-1, 2)
    if np.any(np.ptp(coverage, axis=0) < np.asarray(size) * 0.6):
        raise ValueError("checkerboard observations need better image coverage")
    rms, matrix, distortion, rvecs, tvecs = cv2.calibrateCamera(worlds, pixels, size, None, None)
    view_errors = []
    normals = np.array([cv2.Rodrigues(rvec)[0][:, 2] for rvec in rvecs])
    if np.min(normals @ normals.T) > np.cos(np.deg2rad(20)):
        raise ValueError("checkerboard needs greater orientation diversity")
    for corners, rvec, tvec in zip(pixels, rvecs, tvecs):
        projected = cv2.projectPoints(board, rvec, tvec, matrix, distortion)[0]
        view_errors.append(float(np.sqrt(np.mean(np.sum((corners - projected) ** 2, axis=2)))))
    report = {"rms_px": float(rms), "views": dict(zip(used, view_errors)), "skipped": skipped}
    if not np.isfinite(view_errors).all() or rms > max_rms or max(view_errors) > 2 * max_rms:
        raise ValueError(f"intrinsic reprojection exceeds threshold: {report}")
    return {"provenance": provenance, "image_size": list(size), "crop_xywh": crop,
            "matrix": matrix.tolist(), "distortion": distortion.ravel().tolist(), "report": report}


def capture(args):
    if urlsplit(args.mjpeg).scheme not in ("http", "https"):
        raise ValueError("use an HTTP(S) MJPEG URL")
    history = MotionHistory()
    stream = LatestStream(args.mjpeg)
    deadline = time.monotonic() + 15
    wall_offset = None
    try:
        while time.monotonic() < deadline:
            wall, now = time.time(), time.monotonic()
            if stream.error:
                raise ValueError(stream.error)
            if history.poll(args.motion_file, wall, now):
                wall_offset = wall - now
                packet = stream.latest
                if packet is not None:
                    received_at, frame = packet
                    at = received_at - args.stream_delay
                    stable_since = at - 0.5
                    if (0 <= now - received_at < 0.3
                            and history.stable(stable_since, now)):
                        sample = history.at(at)
                        if not cv2.imwrite(str(args.image), frame):
                            raise ValueError("could not write capture image")
                        return {"image": str(args.image.resolve()), "angles_deg": list(sample.angles),
                                "capture_epoch_estimate": at + wall_offset,
                                "stream_delay_s": args.stream_delay}
            time.sleep(0.02)
        raise ValueError("no settled frame with fresh command history within 15 seconds")
    finally:
        stream.close()


def observe(args):
    camera = load(args.camera)
    if args.capture:
        metadata = load(args.capture)
        frame_path = metadata["image"]
        angles = metadata["angles_deg"]
    else:
        if args.angles is None:
            raise ValueError("supply --angles for a manually paired image")
        frame_path, angles = args.image, args.angles
        metadata = {"image": str(frame_path)}
    frame = read_image(frame_path)
    check_size(frame, camera)
    if args.points:
        refs = load(args.points)
        world, pixels = refs["world_mm"], refs["image_px"]
    else:
        refs = load(args.markers)
        world, pixels = MarkerDetector(refs, args.roi, args.scale).correspondences(frame)
    pose, rms = solve_pose(camera, world, pixels, args.max_rms)
    provenance = ("measured" if camera["provenance"] == "calibrated"
                  and refs["provenance"] == "measured" else "simulated")
    return {**metadata, "provenance": provenance, "angles_deg": angles,
            "camera_to_machine": pose.tolist(), "reprojection_rms_px": rms,
            "reference_points": len(world)}


def demo():
    initial = load(HERE / "mount.json")
    truth = deepcopy(initial)
    truth["pan"].update(axis=[0.025, -1, 0.015], pivot_mm=[12, 0, -8])
    truth["tilt"].update(axis=[1, 0.035, 0.04], pivot_mm=[0, 6, 43])
    truth["home_position_mm"] = [8, -102, 78]
    truth["home_rvec_deg"] = [1, -2, 0.5]
    camera = load(HERE / "camera.json")
    layout = load(HERE / "markers.json")
    world = np.array([p for corners in layout["corners_mm"].values() for p in corners])
    rng = np.random.default_rng(42)
    rows = []
    for pan, tilt in product((42, 52, 62, 72, 82), (115, 125, 135, 145, 155)):
        pose = predict(truth, (pan, tilt))
        pixels = image_points(camera, transform_points(inverse(pose), world))
        pixels += rng.normal(0, 0.12, pixels.shape)
        actual, rms = solve_pose(camera, world, pixels)
        rows.append({"provenance": "simulated", "angles_deg": [pan, tilt],
                     "camera_to_machine": actual.tolist(), "reprojection_rms_px": rms})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    intr = commands.add_parser("intrinsics")
    intr.add_argument("--board", nargs=2, type=int, required=True, metavar=("COLS", "ROWS"))
    intr.add_argument("--square-mm", type=float, required=True)
    intr.add_argument("--crop", nargs=4, type=int, required=True, metavar=("X", "Y", "W", "H"))
    intr.add_argument("--measured", action="store_true", help="real images and measured checkerboard")
    intr.add_argument("--max-rms", type=float, default=1.0)
    intr.add_argument("images", nargs="+", type=Path)
    cap = commands.add_parser("capture")
    cap.add_argument("--mjpeg", required=True)
    cap.add_argument("--motion-file", type=Path, required=True)
    cap.add_argument("--image", type=Path, required=True)
    cap.add_argument("--stream-delay", type=float, default=0.15)
    obs = commands.add_parser("observe")
    obs.add_argument("--camera", type=Path, required=True)
    source = obs.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", type=Path)
    source.add_argument("--capture", type=Path)
    obs.add_argument("--angles", nargs=2, type=float)
    refs = obs.add_mutually_exclusive_group(required=True)
    refs.add_argument("--markers", type=Path)
    refs.add_argument("--points", type=Path)
    obs.add_argument("--roi", nargs=4, type=int)
    obs.add_argument("--scale", type=float, default=1.0)
    obs.add_argument("--max-rms", type=float, default=2.0)
    fit = commands.add_parser("fit")
    fit.add_argument("--initial", type=Path, default=HERE / "mount.json")
    fit.add_argument("--holdout", nargs="+", type=Path)
    fit.add_argument("--max-mm", type=float, default=15.0)
    fit.add_argument("--max-deg", type=float, default=1.5)
    fit.add_argument("observations", nargs="+", type=Path)
    synthetic = commands.add_parser("demo")
    for command in (intr, cap, obs, fit, synthetic):
        command.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)

    def observations(paths):
        rows = []
        for path in paths:
            item = load(path)
            rows.extend(item if isinstance(item, list) else [item])
        return rows

    try:
        for key in ("max_rms", "max_mm", "max_deg"):
            value = getattr(args, key, 1)
            if not np.isfinite(value) or value <= 0:
                raise ValueError(f"{key} must be positive and finite")
        if args.command == "intrinsics":
            result = checkerboard(args.images, *args.board, args.square_mm, args.crop,
                                  args.max_rms, "calibrated" if args.measured else "simulated")
            print(result["report"])
        elif args.command == "capture":
            if not np.isfinite(args.stream_delay) or args.stream_delay < 0:
                raise ValueError("stream delay must be nonnegative and finite")
            result = capture(args)
        elif args.command == "observe":
            result = observe(args)
            print(f"PnP RMS {result['reprojection_rms_px']:.3f}px ({result['provenance']})")
        elif args.command == "fit":
            training = observations(args.observations)
            result, report = fit_mount(load(args.initial), training, (args.max_mm, args.max_deg))
            holdout = observations(args.holdout or [])
            if holdout:
                def position_key(row):
                    return tuple(np.round(row["angles_deg"], 1))

                train_positions = {position_key(row) for row in training}
                test_positions = {position_key(row) for row in holdout}
                if len(test_positions) < 3 or train_positions & test_positions:
                    raise ValueError("holdout needs three distinct positions excluded from training")
                validation = residual_report(result, holdout)
                if (not np.isfinite(list(validation.values())).all()
                        or validation["position_p95_mm"] > args.max_mm
                        or validation["rotation_p95_deg"] > args.max_deg):
                    raise ValueError(f"holdout validation failed: {validation}")
                report["holdout"] = validation
            measured = all(row["provenance"] == "measured" for row in training + holdout)
            result["provenance"] = ("calibrated" if measured and holdout else
                                    "provisional" if measured else "simulated")
            result["report"] = report
            print(f"{result['provenance']}: {report}")
        else:
            result = demo()
            print(f"{len(result)} synthetic observations; no real calibration")
        save(args.output, result)
        print(f"wrote {args.output}")
    except (ValueError, OSError, KeyError, TypeError, cv2.error, np.linalg.LinAlgError) as error:
        parser.exit(1, f"calibration: {error}\n")


if __name__ == "__main__":
    main()
