"""Saved-video-only image alignment experiment. No live sources or motor files."""
import argparse
import base64
from collections import Counter
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np

from .io import HERE, load, save
from .planar import PlanarTracker, polygon_mask, warp_points
from .preview import caption, tint


def digest(path):
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def open_video(path):
    if not path.is_file():
        raise ValueError(f'local input file missing: {path}; not a decoder failure')
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        capture.release()
        raise ValueError(f'cannot open video: {path}; now inspect codec/decoder support')
    return capture


def write_image(path, frame):
    if not cv2.imwrite(str(path), frame):
        raise ValueError(f'cannot write image: {path}')


def prepare(video, folder, seconds):
    """Decode all frames and export references; review.build makes one editor."""
    folder.mkdir(parents=True, exist_ok=True)
    cap = open_video(video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    expected = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if not np.isfinite(fps) or fps <= 0:
        cap.release()
        raise ValueError('invalid source FPS; explicit timing needed')
    wanted = sorted(set(round(s * fps) for s in seconds))
    count, selected, shape = 0, {}, None
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if shape is None:
                shape = frame.shape
            if frame.shape != shape:
                raise ValueError('source resolution changed')
            if count in wanted:
                name = f'{video.stem}_{count:04d}.png'
                write_image(folder / name, frame)
                selected[count] = name
            count += 1
    finally:
        cap.release()
    if not count or not selected:
        raise ValueError('no requested representative frame decoded')
    report = dict(source=str(video.resolve()), source_sha256=digest(video), fps=fps,
                  reported_frames=expected, decoded_frames=count,
                  duration_s=count/fps, image_size=list(shape[1::-1]),
                  reported_count_matches=(count == expected), representatives=selected,
                  status='READABLE' if count == expected else 'FRAME COUNT MISMATCH - CHECK DECODE')
    save(folder / f'{video.stem}_probe.json', report)
    thumbnails = []
    for index, name in selected.items():
        image = cv2.imread(str(folder / name))
        caption(image, [f'{video.stem} frame {index} / {index/fps:.2f}s', 'UNCALIBRATED'])
        thumbnails.append(image)
    while len(thumbnails) % 3:
        thumbnails.append(np.zeros_like(thumbnails[0]))
    write_image(folder / f'{video.stem}_contact_sheet.jpg', np.vstack([
        np.hstack(thumbnails[i:i+3]) for i in range(0, len(thumbnails), 3)]))
    for index, name in selected.items():
        config = dict(schema_version=1, provenance='temporary_visual_alignment',
                      source_sha256=report['source_sha256'], source_name=video.name,
                      reference_frame=index, image_size=report['image_size'],
                      reference_image_sha256=digest(folder / name),
                      geometry_confirmation='unconfirmed',
                      danger_px=[], warning_px=[], reference_region_px=[],
                      pinch_line_px=[], approach_px=[],
                      notes='Pixel polygons only. No metric dimensions, 3D pose or hand depth.')
        save(folder / f'{video.stem}_{index:04d}_template.json', config)
    print(json.dumps(report, indent=2))
    return report


def editor(image_path, config, output):
    payload = dict(config=config, image='data:image/png;base64,' +
                   base64.b64encode(image_path.read_bytes()).decode('ascii'))
    encoded = json.dumps(payload, ensure_ascii=False).replace('<', '\\u003c')
    output.write_text((HERE / 'annotation.html').read_text().replace('__PAYLOAD__', encoded),
                      encoding='utf-8')


def validate(config, video, frame, mode):
    if config.get('schema_version') != 1 or config.get('provenance') != 'temporary_visual_alignment':
        raise ValueError('annotation must declare temporary_visual_alignment schema_version=1')
    if config['source_sha256'] != digest(video):
        raise ValueError('annotation belongs to a different video; annotate each source separately')
    if list(frame.shape[1::-1]) != config['image_size']:
        raise ValueError('annotation resolution differs from source')
    for key in ('danger_px', 'warning_px', 'reference_region_px', 'pinch_line_px', 'approach_px'):
        points = np.asarray(config.get(key, []), dtype=float)
        minimum = 3 if key in ('danger_px', 'warning_px') or (key == 'reference_region_px' and mode == 'planar') else 0
        if len(points) < minimum:
            raise ValueError(f'{key} needs at least {minimum} vertices')
        if len(points):
            if (points.ndim != 2 or points.shape[1] != 2 or not np.isfinite(points).all()
                    or np.any(points < 0) or np.any(points >= frame.shape[1::-1])):
                raise ValueError(f'invalid coordinates in {key}')
            if key not in ('pinch_line_px', 'approach_px') and (
                    not cv2.isContourConvex(points.astype(np.float32))
                    or cv2.contourArea(points.astype(np.float32)) < 4):
                raise ValueError(f'{key} must be a nondegenerate convex polygon, ordered around perimeter')
    if not isinstance(config['reference_frame'], int) or config['reference_frame'] < 0:
        raise ValueError('reference_frame must be a nonnegative integer')


def reference_frame(video, index):
    cap = open_video(video)
    try:
        # Sequential decoding avoids approximate keyframe seek changing the anchor.
        for _ in range(index + 1):
            ok, frame = cap.read()
            if not ok:
                raise ValueError('reference frame not decodable')
        return frame
    finally:
        cap.release()


def render(video, annotation, output, mode, compare, pane_width):
    config = load(annotation)
    if output.suffix.lower() != '.mp4':
        raise ValueError('output must be .mp4 (mp4v); input is never converted')
    if output.exists():
        raise ValueError(f'output exists; choose a new path: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    ref = reference_frame(video, config['reference_frame'])
    validate(config, video, ref, mode)
    # PNG hash binds the annotation to the exact reference picture, not just its size.
    encoded = cv2.imencode('.png', ref)[1].tobytes()
    if hashlib.sha256(encoded).hexdigest() != config['reference_image_sha256']:
        raise ValueError('reference image hash mismatch')
    tracker = PlanarTracker(ref, config['reference_region_px']) if mode == 'planar' else None
    cap = open_video(video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    expected = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if not np.isfinite(fps) or fps <= 0:
        cap.release()
        raise ValueError('invalid source FPS')
    tape = None
    if compare:
        # Import only pure image geometry, never a camera/MQTT/service entry point.
        from hand.tape_zones import TapeZoneTracker
        tape = TapeZoneTracker()
    writer, counts, count, events = None, Counter(), 0, []
    timeline = output.with_suffix('.jsonl')
    try:
        with timeline.open('w', encoding='utf-8') as log:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                if frame.shape != ref.shape:
                    raise ValueError('video size changed')
                h, metrics = (tracker.estimate(frame) if tracker else
                               (np.eye(3), {'reason': 'fixed pixel alignment; camera assumed stationary'}))
                overlay = frame.copy()
                state = 'FIXED IMAGE ALIGNMENT' if mode == 'fixed' else 'PLANE FIT ONLY'
                if h is not None:
                    try:
                        danger_points = warp_points(config['danger_px'], h)
                        warning_points = warp_points(config['warning_px'], h)
                        danger = polygon_mask(frame.shape, danger_points)
                        warning = polygon_mask(frame.shape, warning_points) & ~danger
                        if not (danger.any() or warning.any()):
                            raise ValueError('zones outside view')
                        if (danger | warning).mean() > .85:
                            raise ValueError('implausible zone coverage')
                        overlay = tint(overlay, danger, warning)
                        for points, color in ((danger_points, (0,0,255)), (warning_points,(0,255,255))):
                            cv2.polylines(overlay, [np.rint(np.clip(points, -10000,10000)).astype(np.int32)], True, color, 1)
                        region = config.get('reference_region_px', [])
                        if mode == 'planar' and len(region):
                            points = warp_points(region, h)
                            cv2.polylines(overlay, [np.rint(points).astype(np.int32)], True, (0,255,0), 1)
                    except (ValueError, cv2.error) as exc:
                        h = None
                        metrics['reason'] = str(exc)
                        overlay = frame.copy()
                if h is None:
                    state = 'TRACKING FAILED - ZONES HIDDEN'
                    counts['failed'] += 1
                else:
                    counts['fit'] += 1
                lines = ['UNCALIBRATED / TEMPORARY VISUAL ALIGNMENT', state,
                         'NO HAND MASK / NO DEPTH OR 3D ENTRY TEST',
                         'PLANAR PROXY: NIP HEIGHT ERROR UNKNOWN' if tracker else 'PIXEL ZONES / NOT A 3D RECONSTRUCTION',
                         f'{count/fps:.2f}s frame {count} / {config.get("geometry_confirmation", "unconfirmed")}']
                if tracker:
                    rms_text = (f'{metrics["rms_px"]:.1f}px' if 'rms_px' in metrics else 'N/A')
                    lines.append(f'matches {metrics["matches"]} inliers {metrics["inliers"]} RMS {rms_text}')
                if h is None:
                    lines.append(metrics['reason'])
                # Keep the nip near the top of these recordings unobscured.
                text_top = max(0, frame.shape[0] - 21 * len(lines) - 10)
                caption(overlay[text_top:, :], lines)
                if h is None:
                    cv2.rectangle(overlay, (2,2), (frame.shape[1]-3,frame.shape[0]-3),(0,0,255),4)
                panels = []
                if compare:
                    from hand.tape_zones import detect_tapes, make_zone_masks
                    raw = frame.copy(); caption(raw, ['ORIGINAL / UNCALIBRATED', f'{count/fps:.2f}s frame {count}'])
                    # Motion history is unknown. Replay image detector per frame;
                    # do not fabricate angles to activate the live tracker's lock.
                    tape.lines = tape.reference_lines = detect_tapes(frame)
                    tape.danger, tape.warning = make_zone_masks(frame.shape, tape.lines)
                    from hand.tape_zones import draw_zones
                    legacy = draw_zones(frame, tape)
                    caption(legacy, ['LEGACY TAPE GEOMETRY / UNCALIBRATED',
                                     'PER-FRAME DETECTION / NO MOTOR HISTORY',
                                     'TAPE FOUND' if tape.available else 'TAPE NOT FOUND'])
                    counts['tape_found'] += int(tape.available)
                    panels = [raw, legacy]
                panels.append(overlay)
                height = round(frame.shape[0] * pane_width / frame.shape[1])
                height += height % 2
                view = np.hstack([cv2.resize(p,(pane_width,height)) for p in panels])
                if writer is None:
                    writer = cv2.VideoWriter(str(output), cv2.VideoWriter_fourcc(*'mp4v'), fps, view.shape[1::-1])
                    if not writer.isOpened():
                        raise ValueError('mp4v output encoder unavailable')
                writer.write(view)
                row = dict(frame=count, time_s=count/fps, state=state, **metrics)
                if h is not None:
                    row['homography'] = h.tolist()
                log.write(json.dumps(row, allow_nan=False) + '\n')
                if count == 0 or count % round(fps * 5) == 0:
                    write_image(output.with_name(f'{output.stem}_{count:04d}.jpg'), view)
                if not events or events[-1]['state'] != state:
                    events.append(dict(frame=count,time_s=count/fps,state=state))
                count += 1
                if count % 250 == 0:
                    print(f'{video.name}: rendered {count}/{expected}', flush=True)
    finally:
        cap.release()
        if writer is not None:
            writer.release()
    if not count:
        raise ValueError('no decoded frames')
    # Check the saved file by decoding it all, not only VideoWriter.isOpened().
    verification = open_video(output)
    saved_count = 0
    try:
        while verification.read()[0]:
            saved_count += 1
    finally:
        verification.release()
    report = dict(input=str(video.resolve()), output=str(output.resolve()), annotation=str(annotation.resolve()),
                  source_sha256=config['source_sha256'], mode=mode, fps=fps, decoded_frames=count,
                  reported_frames=expected, saved_frames=saved_count, duration_s=count/fps,
                  counts=dict(counts), transitions=events, provenance='temporary_visual_alignment',
                  geometry_confirmation=config.get('geometry_confirmation','unconfirmed'),
                  limitations=['UNCALIBRATED', 'No hand mask or depth/3D entry assessment',
                               'Plane fit RMS is not nip projection accuracy',
                               'No motion history read; legacy tape is per-frame geometry only',
                               'Output is constant FPS without audio'],
                  complete=(count == saved_count == expected))
    save(output.with_suffix('.report.json'), report)
    print(json.dumps(report, indent=2))
    if not report['complete']:
        raise ValueError('frame count mismatch; see report; output must not be treated as complete')
    return report


def main(argv=None):
    # Bound CPU use for this offline experiment; no service settings are changed.
    cv2.setNumThreads(1)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare', help='decode entire video and export representative images')
    p.add_argument('--video', type=Path, required=True)
    p.add_argument('--out-dir', type=Path, required=True)
    p.add_argument('--seconds', nargs='+', type=float, default=[0,5,10,20,30])
    p = sub.add_parser('render', help='write full-length saved overlay, no live input options')
    p.add_argument('--video', type=Path, required=True)
    p.add_argument('--annotation', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--mode', choices=['fixed','planar'], required=True)
    p.add_argument('--compare-tape', action='store_true')
    p.add_argument('--pane-width', type=int, default=640)
    args = parser.parse_args(argv)
    try:
        if args.command == 'prepare':
            if not all(np.isfinite(s) and s >= 0 for s in args.seconds):
                raise ValueError('seconds must be finite and nonnegative')
            report = prepare(args.video, args.out_dir, args.seconds)
            if not report['reported_count_matches']:
                raise ValueError('reported and decoded frame counts differ; check probe report')
        else:
            if args.pane_width < 160 or args.pane_width % 2:
                raise ValueError('pane-width must be an even number >= 160')
            render(args.video, args.annotation, args.output, args.mode, args.compare_tape, args.pane_width)
    except (ValueError, KeyError, TypeError, OSError, cv2.error) as exc:
        parser.exit(1, f'offline: {exc}\n')


if __name__ == '__main__':
    main()
