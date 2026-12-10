"""
deploy/eval_coco_pose.py
------------------------
[역할]
COCO `val2017`(5,000장) 공식 Keypoints 벤치마크에서 Stage 1 YOLO Pose 모델(`.pt`, FP32 `.onnx`, INT8 `.onnx`)의
Keypoint OKS AP(`Kpt_mAP50_95`, `Kpt_AP50`, `Kpt_AP75`), Bounding Box AP(`Box_mAP50_95`, `Box_AP50`),
CPU 추론 지연(`mean_ms`, `p95_ms`, `FPS`)을 산출해 CSV에 누적 기록합니다.
"""

import os
import csv
import json
import time
import zipfile
import argparse
import urllib.request
import cv2
import numpy as np
import onnxruntime as ort
from pycocotools.coco import COCO
from pycocotools.cocoeval import COCOeval

from configs.config import BASE_DIR, IMG_SIZE
from core.preprocess import preprocess_frame, decode_pose_yolo

VAL_IMG_URL = "http://images.cocodataset.org/zips/val2017.zip"
ANNO_URL = "http://images.cocodataset.org/annotations/annotations_trainval2017.zip"


def ensure_coco_val2017(coco_dir: str):
    """
    로컬에 COCO `val2017` 이미지(5,000장)와 `person_keypoints_val2017.json`이 없으면 자동 다운로드·압축 해제합니다.

    - 입력 (Input): coco_dir (str — COCO 데이터셋 저장 루트 폴더)
    - 출력 (Output): `(img_dir: str, anno_json: str)` — 이미지 폴더 및 어노테이션 JSON 경로
    """
    img_dir = os.path.join(coco_dir, "val2017")
    anno_json = os.path.join(coco_dir, "annotations", "person_keypoints_val2017.json")
    os.makedirs(coco_dir, exist_ok=True)

    if not os.path.exists(anno_json):
        zip_path = os.path.join(coco_dir, "annotations_trainval2017.zip")
        if not os.path.exists(zip_path):
            print("[다운로드] COCO annotations_trainval2017.zip (~241MB)...")
            urllib.request.urlretrieve(ANNO_URL, zip_path)
        print("[압축 해제] annotations_trainval2017.zip...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(coco_dir)

    if not os.path.exists(img_dir) or len(os.listdir(img_dir)) < 5000:
        zip_path = os.path.join(coco_dir, "val2017.zip")
        if not os.path.exists(zip_path):
            print("[다운로드] COCO val2017.zip (~778MB)...")
            urllib.request.urlretrieve(VAL_IMG_URL, zip_path)
        print("[압축 해제] val2017.zip...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(coco_dir)

    return img_dir, anno_json


def load_pose_predictor(model_path: str, threads: int = 4, imgsz: int = IMG_SIZE):
    """
    모델 확장자(`.pt` vs `.onnx`)에 따라 동일한 `(boxes_xyxy, scores, kpts_17x3, lat_ms)` 인터페이스의 추론 함수를 생성합니다.

    - 입력 (Input):
      * model_path : str — 평가할 PyTorch(`.pt`) 또는 ONNX(`.onnx`) 모델 경로
      * threads    : int — ONNX Runtime CPU intra-op 스레드 수 (기본 4)
      * imgsz      : int — 입력 해상도 (기본 `IMG_SIZE=320`, 비교용 `640`)
    - 처리 역할: AP 곡선 정밀 평가를 위해 `conf=0.01, iou=0.7`로 폭넓게 검출하고 ONNX 출력은 원본 픽셀 좌표계로 역변환
    - 출력 (Output): `Callable[[np.ndarray], tuple[np.ndarray, np.ndarray, np.ndarray, float]]`
    """
    ext = os.path.splitext(model_path)[1].lower()

    if ext == ".pt":
        from ultralytics import YOLO
        model = YOLO(model_path)

        def predict_fn(frame):
            """PyTorch Ultralytics YOLO 모델로 단일 프레임을 CPU 추론하고 박스·점수·관절·지연(ms)을 반환합니다."""
            t0 = time.perf_counter()
            res = model.predict(frame, imgsz=imgsz, conf=0.01, iou=0.7, verbose=False, device="cpu")[0]
            lat_ms = (time.perf_counter() - t0) * 1000.0
            if res.boxes is None or len(res.boxes) == 0 or res.keypoints is None:
                return np.empty((0, 4)), np.empty((0,)), np.empty((0, 17, 3)), lat_ms
            boxes = res.boxes.xyxy.cpu().numpy()
            scores = res.boxes.conf.cpu().numpy()
            kpts = res.keypoints.data.cpu().numpy()
            return boxes, scores, kpts, lat_ms

        return predict_fn

    elif ext == ".onnx":
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess = ort.InferenceSession(model_path, so, providers=["CPUExecutionProvider"])
        in_name = sess.get_inputs()[0].name

        def predict_fn(frame):
            """ONNX Runtime 세션으로 단일 프레임을 추론하고 letterbox 역변환된 박스·점수·관절·지연(ms)을 반환합니다."""
            t0 = time.perf_counter()
            _, ratio, (padl, padt), x = preprocess_frame(frame, size=imgsz)
            raw = sess.run(None, {in_name: x})[0]
            boxes, scores, kpts = decode_pose_yolo(raw, conf_thr=0.01, iou_thr=0.7)
            if len(boxes) > 0:
                boxes = (boxes - np.array([padl, padt, padl, padt], dtype=np.float32)) / ratio
                kpts = kpts.copy()
                kpts[..., 0] = (kpts[..., 0] - padl) / ratio
                kpts[..., 1] = (kpts[..., 1] - padt) / ratio
            lat_ms = (time.perf_counter() - t0) * 1000.0
            return boxes, scores, kpts, lat_ms

        return predict_fn

    else:
        raise ValueError(f"지원하지 않는 확장자: {ext}")


def main():
    """
    CLI 인자를 파싱해 COCO `val2017` 전체(또는 앞 N장) 추론 후 `COCOeval`(Keypoints/BBox) 지표와 지연시간을 CSV로 저장합니다.

    - 입력 (CLI): `--model`, `--tag`, `--imgsz`, `--coco-dir`, `--max-images`, `--threads`, `--out-csv`
    - 처리 역할: COCO 형식 예측 JSON 저장 -> Keypoint OKS AP 및 BBox AP 평가 -> 요약 출력 및 CSV 행 누적
    - 출력 (Output): None (`coco_preds_<tag>.json`, `--out-csv` 저장)
    """
    parser = argparse.ArgumentParser(description="COCO val2017 기준 YOLO Pose (Keypoint OKS AP) 평가")
    parser.add_argument("--model", type=str, required=True, help="평가할 모델 경로 (.pt 또는 .onnx)")
    parser.add_argument("--tag", type=str, default=None, help="CSV 기록용 모델 태그")
    parser.add_argument("--imgsz", type=int, default=IMG_SIZE, help="입력 해상도 (기본 320, 비교용 640)")
    parser.add_argument("--coco-dir", type=str, default=os.path.join(BASE_DIR, "data", "coco"))
    parser.add_argument("--max-images", type=int, default=0, help="0이면 전체 5,000장, 양수면 앞 N장만 테스트")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out-csv", type=str, default=os.path.join(BASE_DIR, "output", "coco_pose_metrics.csv"))
    args = parser.parse_args()

    tag = args.tag or os.path.basename(args.model)
    size_mb = round(os.path.getsize(args.model) / (1024.0 * 1024.0), 2)
    img_dir, anno_json = ensure_coco_val2017(args.coco_dir)

    coco_gt = COCO(anno_json)
    img_ids = sorted(coco_gt.getImgIds())
    if args.max_images > 0:
        img_ids = img_ids[: args.max_images]

    predict_fn = load_pose_predictor(args.model, threads=args.threads, imgsz=args.imgsz)
    results_json = []
    latencies = []

    print(f"\n=== COCO Keypoints 평가 시작: {tag} ({size_mb} MB, imgsz={args.imgsz}, 이미지 {len(img_ids)}장) ===")

    for idx, img_id in enumerate(img_ids, 1):
        info = coco_gt.loadImgs(img_id)[0]
        img_path = os.path.join(img_dir, info["file_name"])
        frame = cv2.imread(img_path)
        if frame is None:
            continue

        boxes, scores, kpts, lat_ms = predict_fn(frame)
        latencies.append(lat_ms)

        for box, sc, kp in zip(boxes, scores, kpts):
            x1, y1, x2, y2 = map(float, box)
            results_json.append({
                "image_id": int(img_id),
                "category_id": 1,  # person
                "bbox": [round(x1, 2), round(y1, 2), round(x2 - x1, 2), round(y2 - y1, 2)],
                "score": round(float(sc), 5),
                "keypoints": [round(float(v), 2) for v in kp.reshape(-1)],
            })

        if idx % 1000 == 0:
            print(f"  진행률: {idx}/{len(img_ids)}장 완료...")

    os.makedirs(os.path.dirname(os.path.abspath(args.out_csv)), exist_ok=True)
    pred_json_path = os.path.join(os.path.dirname(os.path.abspath(args.out_csv)), f"coco_preds_{tag}.json")
    with open(pred_json_path, "w", encoding="utf-8") as f:
        json.dump(results_json, f)

    coco_dt = coco_gt.loadRes(pred_json_path)

    # 1) Keypoint (OKS) AP 평가
    eval_kpt = COCOeval(coco_gt, coco_dt, "keypoints")
    eval_kpt.params.imgIds = img_ids
    eval_kpt.evaluate()
    eval_kpt.accumulate()
    eval_kpt.summarize()
    kpt_stats = eval_kpt.stats  # [0]: mAP50-95, [1]: AP50, [2]: AP75

    # 2) Bounding Box AP 평가
    eval_box = COCOeval(coco_gt, coco_dt, "bbox")
    eval_box.params.imgIds = img_ids
    eval_box.params.catIds = [1]
    eval_box.evaluate()
    eval_box.accumulate()
    eval_box.summarize()
    box_stats = eval_box.stats

    mean_ms = float(np.mean(latencies)) if latencies else 0.0
    p95_ms = float(np.percentile(latencies, 95)) if latencies else 0.0
    fps = (1000.0 / mean_ms) if mean_ms > 0 else 0.0

    row = {
        "tag": tag,
        "imgsz": args.imgsz,
        "size_mb": size_mb,
        "images": len(img_ids),
        "Kpt_mAP50_95": round(float(kpt_stats[0]) * 100, 2),
        "Kpt_AP50": round(float(kpt_stats[1]) * 100, 2),
        "Kpt_AP75": round(float(kpt_stats[2]) * 100, 2),
        "Box_mAP50_95": round(float(box_stats[0]) * 100, 2),
        "Box_AP50": round(float(box_stats[1]) * 100, 2),
        "mean_ms": round(mean_ms, 2),
        "p95_ms": round(p95_ms, 2),
        "FPS": round(fps, 2),
    }

    print("\n[COCO Keypoints 공식 평가 요약]")
    for k, v in row.items():
        print(f"  - {k:<14s}: {v}")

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
python -m deploy.eval_coco_pose --model yolo11n-pose.pt --tag "PyTorch_FP32"

# 2. ONNX (FP32)
python -m deploy.eval_coco_pose --model deploy/models/yolo11n-pose.onnx --tag "ONNX_FP32"

# 3. 양자화 ONNX (INT8)
python -m deploy.eval_coco_pose --model deploy/models/yolo11n-pose_int8.onnx --tag "ONNX_INT8"

----------------------------------------------------------------------------------------------------

# 1 640x640 PyTorch FP32 평가
python -m deploy.eval_coco_pose --model yolo11n-pose.pt --imgsz 640 --tag "PyTorch_FP32_640"

# 2 640x640 ONNX FP32 평가
python -m deploy.eval_coco_pose --model deploy/models/yolo11n-pose_640.onnx --imgsz 640 --tag "ONNX_FP32_640"

# 3 640x640 ONNX INT8 평가
python -m deploy.eval_coco_pose --model deploy/models/yolo11n-pose_640_int8.onnx --imgsz 640 --tag "ONNX_INT8_640"

----------------------------------------------------------------------------------------------------

python -m deploy.eval_coco_pose --model yolo26n-pose.pt --tag "YOLO26_PyTorch_FP32" --out-csv output/coco_pose_yolo26.csv
python -m deploy.eval_coco_pose --model deploy/models/yolo26n-pose.onnx --tag "YOLO26_ONNX_FP32" --out-csv output/coco_pose_yolo26.csv
python -m deploy.eval_coco_pose --model deploy/models/yolo26n-pose_int8.onnx --tag "YOLO26_ONNX_INT8" --out-csv output/coco_pose_yolo26.csv

"""