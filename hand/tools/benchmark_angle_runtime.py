"""Hardware-free stage benchmark, not a Pi end-to-end FPS measurement.

python3 -m hand.tools.benchmark_angle_runtime --iterations 300
Legacy reference reproduces the pre-stage-3 mask/overlay and drawing paths.
"""
import argparse
import platform
import time

import cv2
import numpy as np

from hand.tools.angle_zone_preview import Motion, clip_polygon
from hand.runtime.angle_zone_runtime import AngleZoneTracker, draw_zones
from hand.runtime.angle_zones import AngleZones, corrected_zones, correction_settings
from hand.imx500_angle_integrated_320 import (
    draw_preview, make_jpeg_source, report_threads, restore_hand_mask,
)


def legacy_masks(frame, zones):
    masks = []
    for quad in (zones.inner, zones.middle):
        clipped = clip_polygon(quad, 640, 480)
        mask = np.zeros((480, 640), np.uint8)
        if len(clipped) >= 3:
            cv2.fillPoly(mask, [np.rint(clipped).astype(np.int32)], 1)
        if not mask.any():
            raise ValueError("ZONE OUTSIDE IMAGE")
        masks.append(mask.astype(bool))
    danger = masks[0]
    warning = masks[1] & ~danger
    if not warning.any():
        raise ValueError("EMPTY WARNING STRIP")
    overlay = np.zeros_like(frame)
    overlay[danger] = (0, 0, 255)
    overlay[warning] = (0, 255, 255)
    return danger, warning, overlay, (danger | warning).astype(np.uint8)


def legacy_draw(frame, tracker):
    """Same blend and labels as the pre-stage-3 runtime."""
    vis = frame.copy()
    if tracker.danger is not None:
        blended = cv2.addWeighted(frame, .8, tracker.overlay, .2, 0)
        cv2.copyTo(blended, tracker.overlay_mask, vis)
    text = f"TEST / MQTT OFFLINE | command={tracker.angles} | Y={correction_settings()[0]}"
    cv2.putText(vis, text, (8, 438), cv2.FONT_HERSHEY_SIMPLEX,
                .43, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(vis, f"Candidate: {tracker.candidate} | {tracker.mode}"[:105],
                (8, 463), cv2.FONT_HERSHEY_SIMPLEX, .36,
                (255, 255, 255), 1, cv2.LINE_AA)
    return vis


def synthetic_outputs(hands):
    rng = np.random.default_rng(20261207)
    return [np.tile([20.25, 30.5, 280.75, 300.25], (hands, 1)),
            np.full(hands, .9), np.zeros(hands, int),
            rng.standard_normal((hands, 32), dtype=np.float32),
            rng.standard_normal((32, 80, 80), dtype=np.float32)]


def measure(label, operation, iterations):
    for _ in range(20):
        operation()
    samples = []
    for _ in range(iterations):
        start = time.perf_counter()
        operation()
        samples.append((time.perf_counter() - start) * 1000)
    print(f"{label}: mean={np.mean(samples):.4f}ms "
          f"P95={np.percentile(samples, 95):.4f}ms n={iterations}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=300)
    parser.add_argument("--opencv-threads", type=int)
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("iterations must be positive")
    print(f"{platform.platform()} Python={platform.python_version()} "
          f"NumPy={np.__version__} OpenCV={cv2.__version__}")
    report_threads(args.opencv_threads)
    frame = np.random.default_rng(42).integers(0, 256, (480, 640, 3), dtype=np.uint8)
    model = AngleZones()
    angles = [(5, 120), (17.5, 127.5), (30, 135), (47.5, 142.5), (65, 150)]
    tracker = AngleZoneTracker(model)
    index = 0

    def old_miss():
        nonlocal index
        pair = angles[index % len(angles)]
        index += 1
        return legacy_masks(frame, corrected_zones(model.interpolate(*pair), correction_settings()))

    def new_miss(visual=False):
        nonlocal index
        pair = angles[index % len(angles)]
        index += 1
        tracker.update(frame, Motion("moving", pair))
        if visual:
            return tracker.overlay

    measure("legacy cache miss (geometry+mask+overlay)", old_miss, args.iterations)
    measure("new cache miss (geometry+decision mask)", new_miss, args.iterations)
    measure("new cache miss + lazy overlay", lambda: new_miss(True), args.iterations)
    motion = Motion("stationary", (30, 135))
    tracker.update(frame, motion)
    measure("cache hit", lambda: tracker.update(frame, motion), args.iterations)
    np.testing.assert_array_equal(legacy_draw(frame, tracker), draw_zones(frame, tracker))
    measure("legacy draw (warm overlay)", lambda: legacy_draw(frame, tracker), args.iterations)
    measure("new draw (warm overlay)", lambda: draw_zones(frame, tracker), args.iterations)
    for hands in (0, 1, 2, 4):
        outputs = synthetic_outputs(hands)
        mask, boxes, keep = restore_hand_mask(outputs, frame.shape[:2])
        measure(f"restore hands={hands}",
                lambda: restore_hand_mask(outputs, frame.shape[:2]), args.iterations)
        measure(f"preview hands={hands}",
                lambda: draw_preview(frame, mask, boxes, keep, tracker, None), args.iterations)
    source = make_jpeg_source(lambda: frame, "BENCH")
    measure("JPEG unchanged frame (cached)", source, args.iterations)
    measure("JPEG repeated encoding (legacy)",
            lambda: cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70]), args.iterations)


if __name__ == "__main__":
    main()
