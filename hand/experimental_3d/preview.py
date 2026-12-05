"""Render machine-volume overlays from files or the existing MJPEG service."""
import argparse
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time
from urllib.parse import urlsplit

import cv2
import numpy as np

from .geometry import masks, overlap, predict
from .io import HERE, LatestStream, check_size, load, read_image
from .tracking import Corrections, Motion, MotionHistory, Observation
from .vision import MarkerDetector, solve_pose


def measure_marker(detector, camera, frame, frame_at, angles, predicted, max_rms):
    start = time.perf_counter()
    detected = None
    try:
        world, pixels = detector.correspondences(frame)
        detected = time.perf_counter()
        observed, rms = solve_pose(camera, world, pixels, max_rms)
        result, error = Observation(frame_at, angles, predicted, observed, rms), None
    except (ValueError, cv2.error) as exc:
        if detected is None:
            detected = time.perf_counter()
        result, error = None, str(exc)
    return result, error, detected - start, time.perf_counter() - detected


def tint(frame, danger, warning):
    layer = frame.copy()
    layer[warning] = (0, 245, 255)
    layer[danger] = (0, 0, 255)
    return cv2.addWeighted(frame, 0.65, layer, 0.35, 0)


def caption(frame, lines):
    for index, line in enumerate(lines):
        point = (10, 22 + 21 * index)
        text = line[:90]
        cv2.putText(frame, text, point, cv2.FONT_HERSHEY_SIMPLEX, .47, (0, 0, 0), 4)
        cv2.putText(frame, text, point, cv2.FONT_HERSHEY_SIMPLEX, .47, (255, 255, 255), 1)


class Preview:
    def __init__(self, args, executor):
        self.args = args
        self.executor = executor
        self.scene, self.camera, self.mount = map(load, (args.scene, args.camera, args.mount))
        layout = load(args.markers) if args.markers else None
        calibrated = (self.scene["provenance"] == "measured"
                      and self.camera["provenance"] == "calibrated"
                      and self.mount["provenance"] == "calibrated"
                      and (layout is None or layout["provenance"] == "measured"))
        self.banner = ("SIMULATION" if args.motion_file is None else "COMMAND ANGLES")
        self.banner += " / CALIBRATED INPUTS" if calibrated else " / UNCALIBRATED"
        self.detector = MarkerDetector(layout, args.roi, args.marker_scale) if layout else None
        self.future = None
        self.invalidate_pending = False
        self.last_submit = float("-inf")
        self.marker_status = "waiting for references"
        self.corrections = Corrections(args.correction_age, args.correction_travel_deg,
                                       args.max_shift_mm, args.max_turn_deg)
        self.timings = defaultdict(lambda: deque(maxlen=1000))
        self.hand = (read_image(args.hand_mask)[:, :, 0] != 0 if args.hand_mask else None)
        self.tape = None
        if args.compare_tape:
            from hand.tape_zones import TapeZoneTracker
            self.tape = TapeZoneTracker()

    def report(self):
        for name, values in self.timings.items():
            if values:
                print(f"{name}: n={len(values)} mean={np.mean(values)*1000:.3f} ms "
                      f"P95={np.percentile(values, 95)*1000:.3f} ms", flush=True)
                values.clear()

    def render(self, frame, frame_at, motion, stable):
        start = time.perf_counter()
        check_size(frame, self.camera)
        view = frame.copy()
        state = "TRACKING UNAVAILABLE"
        details = "Image overlap indicates possible entry"
        if self.future is not None and self.future.done():
            obs, error, marker_time, pnp_time = self.future.result()
            self.future = None
            self.timings["marker detect"].append(marker_time)
            self.timings["PnP"].append(pnp_time)
            accepted = (obs is not None and motion is not None
                        and not self.invalidate_pending
                        and self.corrections.accept(obs, frame_at, motion.angles))
            self.marker_status = (f"PnP RMS {obs.rms_px:.2f}px" if accepted else
                                  error or "stale or inconsistent marker pose")
        if motion is None:
            self.corrections.latest = None
            if self.future is not None:
                # Keep the slot occupied until the job ends. Discard its result.
                self.marker_status = "motion unavailable"
                self.invalidate_pending = True
        else:
            angles = motion.angles
            try:
                before = time.perf_counter()
                predicted = predict(self.mount, angles)
                corrected = self.corrections.apply(predicted, frame_at, angles)
                if corrected is None:
                    self.corrections.latest = None
                self.timings["pose prediction"].append(time.perf_counter() - before)
                if (self.detector is not None and stable and self.future is None
                        and frame_at - self.last_submit >= self.args.marker_period):
                    self.future = self.executor.submit(
                        measure_marker, self.detector, self.camera, frame, frame_at,
                        angles, predicted, self.args.max_pnp_rms)
                    self.last_submit = frame_at
                    self.invalidate_pending = False
                before = time.perf_counter()
                try:
                    danger, warning = masks(
                        self.scene, self.camera, predicted if corrected is None else corrected)
                finally:
                    self.timings["projection and masks"].append(time.perf_counter() - before)
                state = ("PREDICTION ONLY" if corrected is None else
                         f"CORRECTED ({frame_at - self.corrections.latest.frame_at:.2f}s old)")
                if not motion.stationary:
                    state += " / MOVING"
                details = "Hand mask unavailable"
                if self.hand is not None and (corrected is not None or self.args.motion_file is None):
                    label, red, yellow = overlap(self.hand, danger, warning)
                    details = f"{label}  R={red}px Y={yellow}px"
                if not (danger.any() or warning.any()):
                    details = "VOLUMES OUT OF VIEW"
                view = tint(view, danger, warning)
            except (ValueError, cv2.error) as exc:
                state, details = "PROJECTION UNAVAILABLE", str(exc)
        self.timings["full preview assessment"].append(time.perf_counter() - start)
        lines = [self.banner, state, details]
        if motion is not None:
            lines.append(f"Pan {motion.angles[0]:.1f}  Tilt {motion.angles[1]:.1f} deg (command)")
        if self.detector is not None:
            lines.append(self.marker_status)
        caption(view, lines)
        if self.tape is not None:
            from hand.tape_zones import Motion as TapeMotion, draw_zones
            tape_motion = (TapeMotion() if motion is None else
                           TapeMotion("stationary" if motion.stationary else "moving", motion.angles))
            self.tape.update(frame, tape_motion, frame_at)
            legacy = draw_zones(frame, self.tape)
            caption(legacy, ["LOCAL TAPE REPLAY", self.tape.mode])
            view = np.hstack((legacy, view))
        return view


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--image", type=Path)
    source.add_argument("--video", type=Path)
    source.add_argument("--mjpeg")
    parser.add_argument("--scene", type=Path, default=HERE / "scene.json")
    parser.add_argument("--camera", type=Path, default=HERE / "camera.json")
    parser.add_argument("--mount", type=Path, default=HERE / "mount.json")
    angles = parser.add_mutually_exclusive_group()
    angles.add_argument("--motion-file", type=Path)
    angles.add_argument("--angles", nargs=2, type=float, metavar=("PAN", "TILT"))
    parser.add_argument("--sweep-deg", type=float, default=0)
    parser.add_argument("--stream-delay", type=float, default=0.15,
                        help="assumed receive-to-capture delay in seconds")
    parser.add_argument("--motion-max-age", type=float, default=0.35)
    parser.add_argument("--markers", type=Path)
    parser.add_argument("--roi", nargs=4, type=int, metavar=("X", "Y", "W", "H"))
    parser.add_argument("--marker-scale", type=float, default=0.5)
    parser.add_argument("--marker-period", type=float, default=1.0)
    parser.add_argument("--max-pnp-rms", type=float, default=2.0)
    parser.add_argument("--correction-age", type=float, default=3.0)
    parser.add_argument("--correction-travel-deg", type=float, default=8.0)
    parser.add_argument("--max-shift-mm", type=float, default=80.0)
    parser.add_argument("--max-turn-deg", type=float, default=10.0)
    parser.add_argument("--hand-mask", type=Path)
    parser.add_argument("--compare-tape", action="store_true")
    parser.add_argument("--show", action="store_true", help="requires GUI-enabled OpenCV")
    parser.add_argument("--output", type=Path, default=Path("preview_3d.jpg"),
                        help="last overlay image (also saved on exit)")
    parser.add_argument("--frames", type=int, help="stop after this many input frames")
    args = parser.parse_args(argv)
    if args.motion_file and (not args.mjpeg or args.sweep_deg):
        parser.error("--motion-file requires live --mjpeg and cannot be combined with --sweep-deg")
    if args.hand_mask and (args.video or args.mjpeg):
        parser.error("--hand-mask is for a matching still image or the synthetic frame")
    if ((args.image and not args.image.is_file())
            or (args.video and not args.video.is_file())):
        parser.error("input must be a local regular file")
    if args.mjpeg and urlsplit(args.mjpeg).scheme not in ("http", "https"):
        parser.error("use an HTTP(S) MJPEG URL")
    if args.output.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        parser.error("--output must be a PNG or JPEG image")
    limits = (args.stream_delay, args.motion_max_age, args.marker_period, args.max_pnp_rms,
              args.correction_age, args.correction_travel_deg, args.max_shift_mm, args.max_turn_deg)
    if (not np.isfinite(limits).all() or args.stream_delay < 0
            or any(value <= 0 for value in limits[1:]) or args.marker_period < 0.2
            or args.frames is not None and args.frames <= 0):
        parser.error("invalid timing or correction limits (marker period must be at least 0.2s)")
    if args.markers and args.mjpeg and not args.roi and args.marker_scale >= 1:
        parser.error("live marker detection requires a crop or downsampling")

    stream = video = None
    view = None
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            preview = Preview(args, executor)
            history = MotionHistory(args.motion_max_age)
            if args.mjpeg:
                stream = LatestStream(args.mjpeg)
            elif args.video:
                video = cv2.VideoCapture(str(args.video))
                if not video.isOpened():
                    raise ValueError(f"cannot open {args.video}")
            elif args.image:
                frame = read_image(args.image)
            else:
                width, height = preview.camera["image_size"]
                frame = np.full((height, width, 3), 55, np.uint8)
                if preview.hand is None:
                    preview.hand = np.zeros((height, width), np.uint8)
                    cv2.circle(preview.hand, (width // 2, 2 * height // 3), 24, 1, -1)
                    preview.hand = preview.hand.astype(bool)

            count = 0
            start = last_report = time.monotonic()
            previous = None
            while args.frames is None or count < args.frames:
                now = time.monotonic()
                if args.motion_file and not history.poll(args.motion_file, time.time(), now):
                    preview.corrections.latest = None
                    preview.invalidate_pending = True
                if stream:
                    if stream.error:
                        raise ValueError(stream.error)
                    packet = stream.latest
                    if packet is None or packet[0] == previous:
                        if time.monotonic() - (previous or start) > 3:
                            raise ValueError("MJPEG source stale")
                        time.sleep(0.02)
                        continue
                    received_at, frame = packet
                    previous = received_at
                    frame_at = received_at - args.stream_delay
                elif video:
                    ok, frame = video.read()
                    if not ok:
                        break
                    frame_at = video.get(cv2.CAP_PROP_POS_MSEC) / 1000
                    if previous is not None and frame_at <= previous:
                        frame_at = previous + 1 / (video.get(cv2.CAP_PROP_FPS) or 30)
                    previous = frame_at
                else:
                    fps = 30
                    frame_at = count / fps

                if args.motion_file:
                    motion = history.at(frame_at)
                    stable = history.stable(frame_at - 0.2, max(now, received_at))
                else:
                    base = args.angles or [preview.mount[name]["zero_deg"] for name in ("pan", "tilt")]
                    sweep = args.sweep_deg * np.sin(2 * np.pi * frame_at / 8)
                    motion = Motion(frame_at, (base[0] + sweep, base[1] + sweep / 2),
                                    args.sweep_deg == 0)
                    # A simulated angle does not establish correspondence on arbitrary images.
                    stable = False
                view = preview.render(frame, frame_at, motion, stable)
                count += 1
                if args.show:
                    cv2.imshow("Machine volume preview", view)
                    if cv2.waitKey(1 if stream or video or args.frames else 0) & 255 in (27, ord("q")):
                        break
                if now - last_report >= 5:
                    preview.report()
                    last_report = now
                if not stream and not video and args.frames is None:
                    break
            if preview.future is not None:
                _, _, marker_time, pnp_time = preview.future.result()
                preview.timings["marker detect"].append(marker_time)
                preview.timings["PnP"].append(pnp_time)
            preview.report()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, KeyError, cv2.error) as error:
        parser.exit(1, f"preview: {error}\n")
    finally:
        if video is not None:
            video.release()
        if stream is not None:
            stream.close()
        if args.show:
            cv2.destroyAllWindows()
    if view is None or not cv2.imwrite(str(args.output), view):
        parser.exit(1, "preview: no overlay written\n")
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
