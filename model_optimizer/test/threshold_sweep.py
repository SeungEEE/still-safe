"""Still-Safe | Fixed-confidence instance-mask evaluation (single class hand).
Run from the repository or use absolute paths. No training is performed.
"""
from pathlib import Path
from datetime import datetime
import argparse
import csv
import hashlib
import json
import os

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / 'datasets/hand/processed/data.yaml'
OUTPUT = ROOT / 'results/hand/threshold_analysis'
IMAGE_EXT = {'.jpg', '.jpeg', '.png', '.bmp', '.webp', '.tif', '.tiff'}
DEFAULT_THRESHOLDS = [i / 20 for i in range(1, 19)]


def absolute(path, base=ROOT):
    # Preserve images/labels paths even when directories are symlinks.
    return Path(os.path.abspath(base / Path(path).expanduser()))


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def names_dict(names):
    if isinstance(names, list):
        return dict(enumerate(names))
    return {int(k): str(v) for k, v in names.items()}


def label_path(image):
    parts = list(image.parts)
    indices = [i for i, part in enumerate(parts) if part == 'images']
    if not indices:
        raise ValueError(f'Expected an images/ directory: {image}')
    parts[indices[-1]] = 'labels'
    return Path(*parts).with_suffix('.txt')


def load_split(data_path, split, allow_missing):
    data = yaml.safe_load(data_path.read_text(encoding='utf-8'))
    if names_dict(data['names']) != {0: 'hand'} or data.get('nc', 1) != 1:
        raise ValueError('Expected exactly class 0: hand')
    base = absolute(data.get('path', str(data_path.parent)), data_path.parent)
    entries = data.get(split)
    if not entries:
        raise ValueError(f'No {split} split in {data_path}')
    if isinstance(entries, str):
        entries = [entries]
    paths = []
    for entry in entries:
        p = absolute(entry, base)
        if p.is_dir():
            paths.extend(x for x in p.rglob('*') if x.is_file() and x.suffix.lower() in IMAGE_EXT)
        elif p.is_file() and p.suffix.lower() == '.txt':
            for line in p.read_text(encoding='utf-8-sig').splitlines():
                line = line.strip()
                if line:
                    # Ultralytics: ./ relative to list file; plain relative to CWD.
                    paths.append(absolute(line, p.parent if line.startswith('./') else ROOT))
        elif p.is_file() and p.suffix.lower() in IMAGE_EXT:
            paths.append(p)
        else:
            raise FileNotFoundError(p)
    if not paths:
        raise ValueError('No images found')
    seen = set()
    records = []
    for image in sorted(paths):
        if not image.is_file() or image.suffix.lower() not in IMAGE_EXT:
            raise FileNotFoundError(f'Invalid image: {image}')
        key = image.resolve()
        if key in seen:
            raise ValueError(f'Duplicate image path in split: {image}')
        seen.add(key)
        label = label_path(image)
        if not label.is_file() and not allow_missing:
            raise FileNotFoundError(f'Missing label: {label} (use --allow-missing-labels only for verified background images)')
        records.append((image, label))
    return records


def load_gt_masks(label, height, width):
    masks = []
    if not label.is_file():
        return masks  # only reachable with explicit opt-in
    for lineno, line in enumerate(label.read_text(encoding='utf-8-sig').splitlines(), 1):
        if not line.strip():
            continue
        values = np.asarray([float(v) for v in line.split()], dtype=np.float64)
        if len(values) < 7 or len(values) % 2 != 1 or not np.isfinite(values).all() or values[0] != 0:
            raise ValueError(f'Invalid hand polygon: {label}:{lineno}')
        xy = values[1:].reshape(-1, 2)
        if np.any((xy < 0) | (xy > 1)):
            raise ValueError(f'Out-of-range coordinates: {label}:{lineno}')
        points = np.rint(xy * [width, height]).astype(np.int32)
        points = np.clip(points, [0, 0], [width - 1, height - 1]).astype(np.int32)
        mask = np.zeros((height, width), dtype=np.uint8)
        cv2.fillPoly(mask, [points], 1)
        if not mask.any() or cv2.contourArea(points) <= 0:
            raise ValueError(f'Degenerate polygon: {label}:{lineno}')
        masks.append(mask.astype(bool))
    return masks


def mask_iou_matrix(pred, gt):
    """Pairwise binary-mask IoU at original image resolution."""
    out = np.zeros((len(pred), len(gt)), dtype=np.float64)
    pa = [np.count_nonzero(p) for p in pred]
    ga = [np.count_nonzero(g) for g in gt]
    for i, p in enumerate(pred):
        for j, g in enumerate(gt):
            inter = np.count_nonzero(p & g)
            union = pa[i] + ga[j] - inter
            out[i, j] = inter / union if union else 0.0
    return out


def greedy_match(scores, overlaps, match_iou):
    """Score-descending, one prediction per GT; prefix-stable for sweep."""
    order = np.argsort(-scores, kind='stable')
    used = np.zeros(overlaps.shape[1], dtype=bool)
    tp = np.zeros(len(order), dtype=bool)
    for k, i in enumerate(order):
        candidates = np.flatnonzero(~used & (overlaps[i] >= match_iou))
        if candidates.size:
            j = candidates[np.argmax(overlaps[i, candidates])]
            used[j] = True
            tp[k] = True
    return scores[order], tp


def counts_at_threshold(scores, matched, n_gt, threshold):
    keep = scores > threshold  # Ultralytics NMS score comparison
    tp = int(np.count_nonzero(matched & keep))
    fp = int(np.count_nonzero(keep)) - tp
    return tp, fp, n_gt - tp


def metrics(tp, fp, fn):
    # Undefined precision/recall are null, not silently treated as 100%.
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    f2 = 5 * tp / (5 * tp + fp + 4 * fn) if 5 * tp + fp + 4 * fn else None
    return {'tp': tp, 'fp': fp, 'fn': fn, 'precision': p, 'recall': r, 'f1': f1, 'f2': f2,
            'miss_rate': 1 - r if r is not None else None}


def select_threshold(rows, min_precision):
    eligible = [r for r in rows if r['precision'] is not None and r['recall'] is not None
                and r['precision'] >= min_precision]
    return max(eligible, key=lambda r: (r['recall'], r['precision'], r['confidence']), default=None)


def sweep_model(role, path, records, thresholds, args, writer):
    from ultralytics import YOLO
    model = YOLO(str(path))
    if model.task != 'segment' or names_dict(model.names) != {0: 'hand'}:
        raise ValueError(f'{role}: expected single-class hand segmentation')
    totals = np.zeros((len(thresholds), 3), dtype=np.int64)
    capped = 0
    for idx, (image_path, label) in enumerate(records, 1):
        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f'Unable to decode {image_path}')
        h, w = image.shape[:2]
        gt = load_gt_masks(label, h, w)
        result = model.predict(source=image, imgsz=args.imgsz, device=args.device,
                               conf=args.candidate_conf, iou=args.nms_iou,
                               max_det=args.max_det, retina_masks=True, rect=False,
                               half=False, augment=False, save=False, verbose=False)[0]
        if len(result.boxes):
            scores = result.boxes.conf.detach().cpu().numpy().astype(np.float64)
            if result.masks is None:
                raise RuntimeError(f'Boxes without masks: {image_path}')
            pred = result.masks.data.detach().cpu().numpy() > 0.5
            if pred.shape != (len(scores), h, w):
                raise RuntimeError(f'Unexpected mask dimensions: {pred.shape}, expected {(len(scores), h, w)}')
            if len(scores) >= args.max_det:
                capped += 1
        else:
            scores = np.empty(0, dtype=np.float64)
            pred = []
        scores, matched = greedy_match(scores, mask_iou_matrix(pred, gt), args.match_iou)
        for i, threshold in enumerate(thresholds):
            tp, fp, fn = counts_at_threshold(scores, matched, len(gt), threshold)
            totals[i] += (tp, fp, fn)
            writer.writerow({'model': role, 'image': str(image_path), 'confidence': threshold,
                             'gt_instances': len(gt), 'tp': tp, 'fp': fp, 'fn': fn})
        if idx % 100 == 0 or idx == len(records):
            print(f'[{role}] {idx}/{len(records)} images', flush=True)
    del model
    rows = [{'model': role, 'confidence': t, **metrics(*map(int, count))}
            for t, count in zip(thresholds, totals)]
    return rows, capped


def plot_curves(rows, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    roles = list(dict.fromkeys(r['model'] for r in rows))
    for metric in ('precision', 'recall', 'f2', 'fn'):
        fig, ax = plt.subplots(figsize=(9, 5))
        for role in roles:
            subset = [r for r in rows if r['model'] == role]
            values = [r[metric] for r in subset]
            if metric != 'fn':
                values = [v * 100 if v is not None else np.nan for v in values]
            ax.plot([r['confidence'] for r in subset], values, marker='o', label=role)
        ax.set(xlabel='Confidence threshold', ylabel='FN count' if metric == 'fn' else f'{metric.upper()} (%)',
               title=f'{metric.upper()} vs confidence (mask IoU)')
        ax.grid(alpha=.25)
        ax.legend()
        fig.tight_layout()
        fig.savefig(output / f'{metric}_confidence.png', dpi=160)
        plt.close(fig)


def parse_models(items):
    models = {}
    for item in items:
        role, sep, raw = item.partition('=')
        if not sep or not role.strip() or not raw or role in models:
            raise ValueError(f'Use distinct ROLE=PATH arguments: {item}')
        path = absolute(raw)
        if not path.is_file() or path.suffix.lower() != '.pt':
            raise FileNotFoundError(f'Expected .pt model: {path}')
        models[role] = path
    return models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', action='append', required=True, metavar='ROLE=PATH')
    parser.add_argument('--data', default=str(DEFAULT_DATA))
    parser.add_argument('--split', choices=['val', 'test'], default='val')
    parser.add_argument('--imgsz', type=int, default=320)
    parser.add_argument('--device', default='0')
    parser.add_argument('--thresholds', type=float, nargs='+', default=DEFAULT_THRESHOLDS)
    parser.add_argument('--candidate-conf', type=float, default=.001)
    parser.add_argument('--nms-iou', type=float, default=.7)
    parser.add_argument('--match-iou', type=float, default=.5)
    parser.add_argument('--max-det', type=int, default=100)
    parser.add_argument('--min-precision', type=float, default=.98)
    parser.add_argument('--allow-missing-labels', action='store_true')
    args = parser.parse_args()
    thresholds = sorted(set(args.thresholds))
    if not all(0 < t < 1 for t in thresholds) or not 0 <= args.candidate_conf < thresholds[0]:
        parser.error('Require 0 <= candidate-conf < every threshold < 1')
    if not (0 < args.match_iou <= 1 and 0 < args.nms_iou <= 1 and 0 <= args.min_precision <= 1):
        parser.error('Invalid IoU or precision floor')
    if args.imgsz <= 0 or args.max_det <= 0:
        parser.error('imgsz and max-det must be positive')
    models = parse_models(args.model)
    data = absolute(args.data)
    records = load_split(data, args.split, args.allow_missing_labels)
    missing = sum(not label.is_file() for _, label in records)
    # Hash the actual input bytes, not only YAML paths.
    digest = hashlib.sha256()
    for image, label in records:
        item = [str(image), sha256(image), sha256(label) if label.is_file() else None]
        digest.update((json.dumps(item, ensure_ascii=False) + '\n').encode())
    model_hashes = {role: sha256(path) for role, path in models.items()}
    output = OUTPUT / f'{args.split}_{args.imgsz}_{datetime.now():%Y%m%d_%H%M%S_%f}'
    output.mkdir(parents=True, exist_ok=False)
    print(f'Images: {len(records)}; missing labels: {missing}; output: {output}', flush=True)
    rows, caps = [], {}
    with (output / 'per_image.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=['model', 'image', 'confidence', 'gt_instances', 'tp', 'fp', 'fn'])
        writer.writeheader()
        for role, path in models.items():
            result, caps[role] = sweep_model(role, path, records, thresholds, args, writer)
            rows.extend(result)
    if not any(r['tp'] + r['fn'] for r in rows):
        raise ValueError('No ground-truth hand instances in this split; recall undefined')
    with (output / 'threshold_sweep.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    # Test data are for fixed final evaluation, never threshold selection.
    selected = ({role: select_threshold([r for r in rows if r['model'] == role], args.min_precision)
                 for role in models} if args.split == 'val' else None)
    import torch
    import ultralytics
    report = {'settings': vars(args), 'data': str(data), 'data_yaml_sha256': sha256(data),
              'dataset_sha256': digest.hexdigest(), 'images': len(records), 'missing_labels': missing,
              'models': {r: {'path': str(p), 'sha256': model_hashes[r]} for r, p in models.items()},
              'environment': {'ultralytics': ultralytics.__version__, 'torch': str(torch.__version__),
                              'cuda': torch.version.cuda, 'opencv': cv2.__version__},
              'protocol': {'rect': False, 'retina_masks': True, 'half': False, 'batch': 1,
                           'matching': 'confidence-descending greedy, one-to-one, original-resolution binary masks'},
              'candidate_cap_hits': caps, 'selected_on_val': selected, 'rows': rows}
    (output / 'threshold_sweep.json').write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    plot_curves(rows, output)
    if selected is not None:
        for role, r in selected.items():
            if r is None:
                print(f'{role}: no threshold meets precision >= {args.min_precision:.2%}')
            else:
                print(f'{role}: conf={r["confidence"]:.3f}, P={r["precision"]:.2%}, R={r["recall"]:.2%}, FN={r["fn"]}')
    if any(caps.values()):
        print(f'WARNING: max_det candidate cap reached: {caps}; consider rerunning with a larger max_det.')
    print(f'Results: {output}')


if __name__ == '__main__':
    main()
