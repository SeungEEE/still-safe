"""
deploy/eval_yolo_single.py
--------------------------
[역할]
단일 Stage 1 YOLO 모델(`.pt`, FP32 `.onnx`, INT8 `.onnx`)을 Le2i GT 바운딩 박스 기준으로 독립 정량 평가해
`AP50`, `AP75`, `mAP50-95`, `Precision/Recall/F1@50`, `Mean_IoU` 및 CPU 지연시간(`mean_ms`, `p95_ms`, `FPS`)을 CSV에 누적 기록합니다.
"""

import os
import csv
import glob
import time
import argparse
import cv2
import numpy as np
import onnxruntime as ort

from configs.config import BASE_DIR, IMG_SIZE
from core.preprocess import preprocess_frame, decode_pose_yolo
from deploy.eval_le2i import discover_le2i_dataset


def compute_iou(box_a, box_b):
    """
    두 바운딩 박스 `[x1, y1, x2, y2]` 간의 IoU를 계산합니다.

    - 입력 (Input): box_a, box_b (Sequence[float], 길이 4)
    - 출력 (Output): float (`0.0 ~ 1.0`)
    """
    x1 = max(box_a[0], box_b[0])
    y1 = max(box_a[1], box_b[1])
    x2 = min(box_a[2], box_b[2])
    y2 = min(box_a[3], box_b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, box_a[2] - box_a[0]) * max(0.0, box_a[3] - box_a[1])
    area_b = max(0.0, box_b[2] - box_b[0]) * max(0.0, box_b[3] - box_b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def parse_gt_boxes(txt_path: str):
    """
    Le2i 어노테이션 `.txt`의 3행 이후에서 원본 프레임별 GT 바운딩 박스 `[x1, y1, x2, y2]`를 추출합니다.

    - 입력 (Input): txt_path (str — 어노테이션 파일 경로)
    - 출력 (Output): `dict[int, list[list[float]]]`
    """
    boxes_by_frame = {}
    if not txt_path or not os.path.exists(txt_path):
        return boxes_by_frame
    with open(txt_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = [line.strip() for line in f if line.strip()]
    for line in lines[2:]:
        parts = line.replace(",", " ").split()
        if len(parts) >= 6:
            try:
                f_idx = int(float(parts[0]))
                x1, y1, x2, y2 = map(float, parts[2:6])
                if x2 > x1 and y2 > y1:
                    boxes_by_frame.setdefault(f_idx, []).append([x1, y1, x2, y2])
            except ValueError:
                continue
    return boxes_by_frame


def compute_ap_pr_f1(preds, gts_by_key, iou_thr=0.5, conf_thr=0.25):
    """
    지정 IoU 임계값(`iou_thr`)에서 All-point AP와 신뢰도 컷오프(`conf_thr`) 기준 Precision, Recall, F1을 계산합니다.

    - 입력 (Input):
      * preds      : list[dict] — `{"key": str, "box": [x1,y1,x2,y2], "score": float}` 목록
      * gts_by_key : dict[str, list[list[float]]] — 프레임 키별 GT 박스 목록
      * iou_thr    : float — TP 판정 최소 IoU 임계값 (기본 0.5)
      * conf_thr   : float — 운영 점(Operating Point) Precision/Recall/F1 산출용 신뢰도 임계값 (기본 0.25)
    - 출력 (Output): `(ap: float, precision: float, recall: float, f1: float)`
    """
    total_gt = sum(len(v) for v in gts_by_key.values())
    if not preds or total_gt == 0:
        return 0.0, 0.0, 0.0, 0.0

    preds_sorted = sorted(preds, key=lambda x: x["score"], reverse=True)
    matched = {k: [False] * len(v) for k, v in gts_by_key.items()}

    tp = np.zeros(len(preds_sorted), dtype=np.float64)
    fp = np.zeros(len(preds_sorted), dtype=np.float64)

    for i, p in enumerate(preds_sorted):
        key = p["key"]
        gt_boxes = gts_by_key.get(key, [])
        best_iou, best_j = 0.0, -1
        for j, gb in enumerate(gt_boxes):
            iou = compute_iou(p["box"], gb)
            if iou > best_iou:
                best_iou, best_j = iou, j

        if best_iou >= iou_thr and best_j >= 0 and not matched[key][best_j]:
            tp[i] = 1.0
            matched[key][best_j] = True
        else:
            fp[i] = 1.0

    cum_tp = np.cumsum(tp)
    cum_fp = np.cumsum(fp)
    recalls = cum_tp / total_gt
    precisions = cum_tp / np.maximum(cum_tp + cum_fp, 1e-12)

    mrec = np.concatenate(([0.0], recalls, [1.0]))
    mpre = np.concatenate(([0.0], precisions, [0.0]))
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    idx = np.where(mrec[1:] != mrec[:-1])[0]
    ap = float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))

    valid_idx = [i for i, p in enumerate(preds_sorted) if p["score"] >= conf_thr]
    if valid_idx:
        last = valid_idx[-1]
        p_val = float(precisions[last])
        r_val = float(recalls[last])
        f1_val = (2 * p_val * r_val / (p_val + r_val)) if (p_val + r_val) > 0 else 0.0
    else:
        p_val = r_val = f1_val = 0.0

    return ap, p_val, r_val, f1_val


def load_unified_predictor(model_path: str, threads: int = 4, imgsz: int = IMG_SIZE):
    """
    모델 확장자(`.pt` vs `.onnx`)에 따라 동일한 `(boxes, scores, lat_ms)` 인터페이스의 CPU 추론 함수를 생성합니다.

    - 입력 (Input): model_path (str), threads (int=4), imgsz (int=`IMG_SIZE`)
    - 처리 역할: AP 곡선 정밀 계산을 위해 `conf=0.01`로 폭넓게 검출하고 ONNX 출력은 원본 픽셀 좌표계로 역변환
    - 출력 (Output): `Callable[[np.ndarray], tuple[np.ndarray, np.ndarray, float]]`
    """
    ext = os.path.splitext(model_path)[1].lower()

    if ext == ".pt":
        from ultralytics import YOLO
        model = YOLO(model_path)

        def predict_fn(frame):
            """PyTorch Ultralytics YOLO 모델로 단일 프레임을 CPU 추론하고 박스·신뢰도·지연(ms)을 반환합니다."""
            t0 = time.perf_counter()
            res = model.predict(frame, imgsz=imgsz, conf=0.01, verbose=False, device="cpu")[0]
            lat_ms = (time.perf_counter() - t0) * 1000.0
            if res.boxes is None or len(res.boxes) == 0:
                return np.empty((0, 4)), np.empty((0,)), lat_ms
            boxes = res.boxes.xyxy.cpu().numpy()
            scores = res.boxes.conf.cpu().numpy()
            return boxes, scores, lat_ms

        return predict_fn

    elif ext == ".onnx":
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess = ort.InferenceSession(model_path, so, providers=["CPUExecutionProvider"])
        in_name = sess.get_inputs()[0].name

        def predict_fn(frame):
            """ONNX 세션으로 단일 프레임을 추론하고 letterbox 역변환된 박스·신뢰도·지연(ms)을 반환합니다."""
            t0 = time.perf_counter()
            _, ratio, (padl, padt), x = preprocess_frame(frame, size=imgsz)
            raw = sess.run(None, {in_name: x})[0]
            boxes, scores, _ = decode_pose_yolo(raw, conf_thr=0.01, iou_thr=0.7)
            if len(boxes) > 0:
                boxes = (boxes - np.array([padl, padt, padl, padt], dtype=np.float32)) / ratio
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return boxes, scores, lat_ms

        return predict_fn

    else:
        raise ValueError(f"지원하지 않는 모델 확장자입니다: {ext} (.pt 또는 .onnx만 가능)")


def main():
    """
    CLI 인자를 파싱해 Le2i 정제 영상(`--stride` 간격)에서 단일 YOLO 모델의 검출 정확도와 지연시간을 평가하고 CSV에 누적합니다.

    - 입력 (CLI): `--model`, `--tag`, `--imgsz`, `--le2i-dir`, `--anno-dir`, `--stride`, `--conf`, `--threads`, `--out-csv`
    - 처리 역할: 10 FPS 프레임 -> 원본 FPS 프레임 번호 매핑 후 GT 박스와 매칭해 `AP50/AP75/mAP50-95`·`Mean_IoU`·`FPS` 산출
    - 출력 (Output): None (`--out-csv` 누적 저장 및 콘솔 요약 출력)
    """
    parser = argparse.ArgumentParser(description="단일 YOLO 모델(.pt / .onnx / int8.onnx) 독립 정량 평가")
    parser.add_argument("--model", type=str, required=True, help="평가할 모델 경로 (.pt 또는 .onnx)")
    parser.add_argument("--tag", type=str, default=None, help="CSV 기록용 모델 이름 태그")
    parser.add_argument("--imgsz", type=int, default=IMG_SIZE, help="입력 해상도 (320 또는 640)")
    parser.add_argument("--le2i-dir", type=str, default=os.path.join(BASE_DIR, "data", "1_clean_10fps"))
    parser.add_argument("--anno-dir", type=str, default=os.path.join(BASE_DIR, "data", "raw_le2i"))
    parser.add_argument("--stride", type=int, default=3, help="프레임 샘플링 간격")
    parser.add_argument("--conf", type=float, default=0.25, help="Precision/Recall/F1 산출용 신뢰도 임계값")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out-csv", type=str, default=os.path.join(BASE_DIR, "output", "yolo_bench_metrics.csv"))
    args = parser.parse_args()

    tag = args.tag or os.path.basename(args.model)
    size_mb = round(os.path.getsize(args.model) / (1024.0 * 1024.0), 2)
    predict_fn = load_unified_predictor(args.model, threads=args.threads, imgsz=args.imgsz)

    items = discover_le2i_dataset(args.le2i_dir)
    gt_boxes_all = {}
    preds_all = []
    latencies = []
    matched_ious = []

    print(f"=== 단일 모델 평가 시작: {tag} ({size_mb} MB, imgsz={args.imgsz}) ===")

    for scene, vid_path, anno_path in items:
        if not anno_path and os.path.exists(args.anno_dir):
            stem = os.path.splitext(os.path.basename(vid_path))[0]
            matches = glob.glob(os.path.join(args.anno_dir, "**", f"{stem}.txt"), recursive=True)
            anno_path = next((m for m in matches if scene in m), None)

        if not anno_path or not os.path.exists(anno_path):
            continue
        gt_boxes = parse_gt_boxes(anno_path)
        if not gt_boxes:
            continue

        video_name = os.path.basename(vid_path)
        stem = os.path.splitext(video_name)[0]
        orig_avi_matches = glob.glob(os.path.join(args.anno_dir, "**", f"{stem}.avi"), recursive=True)
        orig_avi = next((m for m in orig_avi_matches if scene in m), orig_avi_matches[0] if orig_avi_matches else None)

        orig_fps = 25.0
        if orig_avi and os.path.exists(orig_avi):
            cap_o = cv2.VideoCapture(orig_avi)
            fv = cap_o.get(cv2.CAP_PROP_FPS)
            if fv and fv > 0:
                orig_fps = float(fv)
            cap_o.release()

        cap = cv2.VideoCapture(vid_path)
        clean_fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
        scale_ratio = orig_fps / clean_fps

        f_idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            f_idx += 1
            if f_idx % args.stride != 0:
                continue

            mapped_f = int(round(f_idx * scale_ratio))
            matched_f = next((c for c in (mapped_f, mapped_f - 1, mapped_f + 1) if c in gt_boxes), None)
            if matched_f is None:
                continue

            key = f"{scene}/{video_name}#{f_idx}"
            gts = gt_boxes[matched_f]
            gt_boxes_all[key] = gts

            boxes, scores, lat_ms = predict_fn(frame)
            latencies.append(lat_ms)

            for box, sc in zip(boxes, scores):
                preds_all.append({"key": key, "box": box.tolist(), "score": float(sc)})
                if sc >= args.conf:
                    best_iou = max(compute_iou(box, gb) for gb in gts)
                    if best_iou >= 0.5:
                        matched_ious.append(best_iou)

        cap.release()

    thrs = np.arange(0.50, 0.96, 0.05)
    ap_list = [compute_ap_pr_f1(preds_all, gt_boxes_all, t, args.conf)[0] for t in thrs]
    ap50, prec50, rec50, f1_50 = compute_ap_pr_f1(preds_all, gt_boxes_all, 0.50, args.conf)
    ap75 = ap_list[5]  # IoU=0.75
    map50_95 = float(np.mean(ap_list))
    mean_iou = float(np.mean(matched_ious)) if matched_ious else 0.0
    mean_ms = float(np.mean(latencies)) if latencies else 0.0
    p95_ms = float(np.percentile(latencies, 95)) if latencies else 0.0
    fps = (1000.0 / mean_ms) if mean_ms > 0 else 0.0

    row = {
        "tag": tag,
        "imgsz": args.imgsz,
        "model_path": args.model,
        "size_mb": size_mb,
        "frames": len(gt_boxes_all),
        "AP50": round(ap50 * 100, 2),
        "AP75": round(ap75 * 100, 2),
        "mAP50_95": round(map50_95 * 100, 2),
        "Precision@50": round(prec50 * 100, 2),
        "Recall@50": round(rec50 * 100, 2),
        "F1@50": round(f1_50 * 100, 2),
        "Mean_IoU": round(mean_iou, 4),
        "mean_ms": round(mean_ms, 2),
        "p95_ms": round(p95_ms, 2),
        "FPS": round(fps, 2),
    }

    print("\n[단일 모델 평가 결과]")
    for k, v in row.items():
        if k != "model_path":
            print(f"  - {k:<14s}: {v}")

    os.makedirs(os.path.dirname(os.path.abspath(args.out_csv)), exist_ok=True)
    exists = os.path.exists(args.out_csv)
    with open(args.out_csv, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            writer.writeheader()
        writer.writerow(row)
    print(f"\n결과 누적 저장 완료 -> {args.out_csv}")


if __name__ == "__main__":
    main()

"""

# 1. 원본 PyTorch (.pt)
python -m deploy.eval_yolo_single --model yolo11n-pose.pt --tag "PyTorch_FP32"

# 2. 변환된 ONNX (FP32)
python -m deploy.eval_yolo_single --model deploy/models/yolo11n-pose.onnx --tag "ONNX_FP32"

# 3. 양자화 ONNX (INT8)
python -m deploy.eval_yolo_single --model deploy/models/yolo11n-pose_int8.onnx --tag "ONNX_INT8"

----------------------------------------------------------------------------------------------------------------

# 1. 원본 PyTorch (.pt, 640)
python -m deploy.eval_yolo_single --model yolo11n-pose.pt --imgsz 640 --tag "PyTorch_FP32_640" --out-csv output/yolo_bench_metrics_640.csv

# 2. 변환된 ONNX (FP32, 640)
python -m deploy.eval_yolo_single --model deploy/models/yolo11n-pose_640.onnx --imgsz 640 --tag "ONNX_FP32_640" --out-csv output/yolo_bench_metrics_640.csv

# 3. 양자화 ONNX (INT8, 640)
python -m deploy.eval_yolo_single --model deploy/models/yolo11n-pose_640_int8.onnx --imgsz 640 --tag "ONNX_INT8_640" --out-csv output/yolo_bench_metrics_640.csv

----------------------------------------------------------------------------------------------------------------

python -m deploy.eval_yolo_single --model yolo26n-pose.pt --tag "YOLO26_PyTorch_FP32" --out-csv output/yolo26_bench_metrics.csv
python -m deploy.eval_yolo_single --model deploy/models/yolo26n-pose.onnx --tag "YOLO26_ONNX_FP32" --out-csv output/yolo26_bench_metrics.csv
python -m deploy.eval_yolo_single --model deploy/models/yolo26n-pose_int8.onnx --tag "YOLO26_ONNX_INT8" --out-csv output/yolo26_bench_metrics.csv

"""