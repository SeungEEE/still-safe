"""
deploy/eval_metrics.py
----------------------
[역할]
`eval_le2i.py`가 생성한 `le2i_quant_eval.csv`와 원본 Le2i 어노테이션(`data/raw_le2i`)을 결합해
1) 실제 GT 기준 FP32/INT8 분류 성능(Precision/Recall/F1/PR-AUC),
2) FP32 대비 INT8 양자화 보존 정밀도 및 씬별 요약,
3) Stage 1 Pose 모델(FP32 vs INT8)의 바운딩 박스 `AP50` 및 `mAP50-95`를 통합 산출합니다.
"""

import os
import glob
import argparse
import numpy as np
import pandas as pd
import cv2
import onnxruntime as ort
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    average_precision_score,
    confusion_matrix,
)

from configs.config import BASE_DIR, POSE_ONNX_PATH
from core.preprocess import preprocess_frame, decode_all_people
from deploy.eval_le2i import discover_le2i_dataset, parse_le2i_annotation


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


def compute_ap_for_threshold(preds, gts_by_key, iou_thr=0.5):
    """
    지정된 IoU 임계값(`iou_thr`)에서 전체 예측 박스 목록의 Average Precision(All-point interpolation)을 계산합니다.

    - 입력 (Input):
      * preds      : list[dict] — `{"key": str, "box": [x1,y1,x2,y2], "score": float}` 목록
      * gts_by_key : dict[str, list[list[float]]] — 프레임 키별 GT 바운딩 박스 목록
      * iou_thr    : float — TP 매칭 최소 IoU 임계값 (기본 0.5)
    - 처리 역할: 신뢰도 내림차순 정렬 -> 프레임별 1:1 Greedy 매칭 -> 단조 감소 Precision envelope 적분
    - 출력 (Output): float — AP 값 (`0.0 ~ 1.0`)
    """
    if not preds:
        return 0.0
    total_gt = sum(len(v) for v in gts_by_key.values())
    if total_gt == 0:
        return 0.0

    preds_sorted = sorted(preds, key=lambda x: x["score"], reverse=True)
    matched = {k: [False] * len(v) for k, v in gts_by_key.items()}

    tp = np.zeros(len(preds_sorted), dtype=np.float64)
    fp = np.zeros(len(preds_sorted), dtype=np.float64)

    for i, p in enumerate(preds_sorted):
        key = p["key"]
        gt_boxes = gts_by_key.get(key, [])
        best_iou = 0.0
        best_j = -1
        for j, gb in enumerate(gt_boxes):
            iou = compute_iou(p["box"], gb)
            if iou > best_iou:
                best_iou = iou
                best_j = j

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
    return float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))


def parse_gt_boxes(txt_path: str):
    """
    Le2i 어노테이션 `.txt`의 3번째 줄 이후에서 원본 프레임별 GT 바운딩 박스 `[x1, y1, x2, y2]`를 추출합니다.

    - 입력 (Input): txt_path (str — 어노테이션 파일 경로)
    - 출력 (Output): `dict[int, list[list[float]]]` — `{orig_frame_idx: [[x1, y1, x2, y2], ...]}`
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


def evaluate_pose_map(items, raw_le2i_dir: str, fp32_onnx: str, int8_onnx: str, sample_stride: int = 3):
    """
    10 FPS 영상 프레임을 원본 Le2i FPS 프레임 번호로 매핑해
    Le2i GT 박스 대비 FP32 & INT8 각각의 AP50 / mAP50-95 산출
    """
    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    sess_fp32 = ort.InferenceSession(fp32_onnx, so, providers=["CPUExecutionProvider"])
    sess_int8 = ort.InferenceSession(int8_onnx, so, providers=["CPUExecutionProvider"])

    gt_boxes_all = {}
    preds_fp32 = []
    preds_int8 = []

    for scene, vid_path, anno_path in items:
        if not anno_path or not os.path.exists(anno_path):
            continue
        gt_boxes = parse_gt_boxes(anno_path)
        if not gt_boxes:
            continue

        video_name = os.path.basename(vid_path)
        stem = os.path.splitext(video_name)[0]

        # 원본 .avi FPS 확인 (10 FPS -> 원본 프레임 번호 환산용)
        orig_avi_matches = glob.glob(os.path.join(raw_le2i_dir, "**", f"{stem}.avi"), recursive=True)
        orig_avi = next((m for m in orig_avi_matches if scene in m), orig_avi_matches[0] if orig_avi_matches else None)
        orig_fps = 25.0
        if orig_avi and os.path.exists(orig_avi):
            cap_orig = cv2.VideoCapture(orig_avi)
            fps_val = cap_orig.get(cv2.CAP_PROP_FPS)
            if fps_val and fps_val > 0:
                orig_fps = float(fps_val)
            cap_orig.release()

        cap = cv2.VideoCapture(vid_path)
        clean_fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
        scale_ratio = orig_fps / clean_fps

        f_idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            f_idx += 1
            if f_idx % sample_stride != 0:
                continue

            mapped_orig_f = int(round(f_idx * scale_ratio))
            # 앞뒤 1프레임 허용 매칭
            matched_f = next((cand for cand in (mapped_orig_f, mapped_orig_f - 1, mapped_orig_f + 1) if cand in gt_boxes), None)
            if matched_f is None:
                continue

            key = f"{scene}/{video_name}#{f_idx}"
            gt_boxes_all[key] = gt_boxes[matched_f]

            _, ratio, (padl, padt), x = preprocess_frame(frame)

            raw32 = sess_fp32.run(None, {"images": x})[0]
            b32, s32, _ = decode_all_people(raw32, padl, padt, ratio)
            for box, sc in zip(b32, s32):
                preds_fp32.append({"key": key, "box": box.tolist(), "score": float(sc)})

            raw8 = sess_int8.run(None, {"images": x})[0]
            b8, s8, _ = decode_all_people(raw8, padl, padt, ratio)
            for box, sc in zip(b8, s8):
                preds_int8.append({"key": key, "box": box.tolist(), "score": float(sc)})

        cap.release()

    if not gt_boxes_all:
        return None

    thrs = np.arange(0.50, 0.96, 0.05)
    ap32 = [compute_ap_for_threshold(preds_fp32, gt_boxes_all, t) for t in thrs]
    ap8 = [compute_ap_for_threshold(preds_int8, gt_boxes_all, t) for t in thrs]

    return {
        "frames": len(gt_boxes_all),
        "fp32_ap50": ap32[0],
        "fp32_map": float(np.mean(ap32)),
        "int8_ap50": ap8[0],
        "int8_map": float(np.mean(ap8)),
    }


def print_cls_metrics(title: str, y_true, y_pred):
    """
    이진 분류 정답과 예측 배열에 대한 Accuracy·Precision·Recall·F1·PR-AUC 및 혼동행렬을 콘솔에 출력합니다.

    - 입력 (Input): title (str — 섹션 제목), y_true (np.ndarray), y_pred (np.ndarray)
    - 출력 (Output): None
    """
    acc = accuracy_score(y_true, y_pred)
    prec = precision_score(y_true, y_pred, zero_division=0)
    rec = recall_score(y_true, y_pred, zero_division=0)
    f1 = f1_score(y_true, y_pred, zero_division=0)
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    pr_auc = average_precision_score(y_true, y_pred) if len(np.unique(y_true)) > 1 else 0.0

    print(f"\n[{title}]")
    print(f"  - Accuracy  : {acc * 100:.2f}%")
    print(f"  - Precision : {prec * 100:.2f}%")
    print(f"  - Recall    : {rec * 100:.2f}%")
    print(f"  - F1-Score  : {f1 * 100:.2f}%")
    print(f"  - PR-AUC    : {pr_auc:.4f}")
    print(f"  - Confusion : TP={tp}, FP={fp}, FN={fn}, TN={tn}")


def main():
    """
    CLI 인자를 파싱해 Le2i GT 분류 지표, FP32 vs INT8 양자화 정밀도, 씬별 요약 및 Pose AP50/mAP50-95를 출력합니다.

    - 입력 (CLI): `--csv`, `--le2i-dir`, `--anno-dir`, `--fp32-pose`, `--int8-pose`, `--skip-map`
    - 출력 (Output): None (콘솔 리포트 출력)
    """
    parser = argparse.ArgumentParser(description="Le2i Precision / Recall / F1 / PR-AUC / mAP 통합 산출")
    parser.add_argument("--csv", type=str, default=os.path.join(BASE_DIR, "output", "le2i_quant_eval.csv"))
    parser.add_argument("--le2i-dir", type=str, default=os.path.join(BASE_DIR, "data", "1_clean_10fps"))
    parser.add_argument("--anno-dir", type=str, default=os.path.join(BASE_DIR, "data", "raw_le2i"))
    parser.add_argument("--fp32-pose", type=str, default=os.path.join(BASE_DIR, "deploy", "models", "yolo11n-pose.onnx"))
    parser.add_argument("--int8-pose", type=str, default=POSE_ONNX_PATH)
    parser.add_argument("--skip-map", action="store_true", help="mAP 계산 생략")
    args = parser.parse_args()

    df = pd.read_csv(args.csv)
    items = discover_le2i_dataset(args.le2i_dir)

    # data/raw_le2i 내부의 Annotation_files 및 Annotations_files 자동 매칭
    updated_items = []
    for scene, vid_path, anno_path in items:
        if not anno_path and os.path.exists(args.anno_dir):
            stem = os.path.splitext(os.path.basename(vid_path))[0]
            matches = glob.glob(os.path.join(args.anno_dir, "**", f"{stem}.txt"), recursive=True)
            anno_path = next((m for m in matches if scene in m), matches[0] if matches else None)
        updated_items.append((scene, vid_path, anno_path))
    items = updated_items

    # 1. Le2i 실제 정답 라벨(GT) 기준 Precision / Recall / F1 / PR-AUC 산출
    anno_map = {}
    for scene, vid_path, anno_path in items:
        if anno_path and os.path.exists(anno_path):
            parsed = parse_le2i_annotation(anno_path)
            anno_map[(scene, os.path.basename(vid_path))] = 1 if parsed["has_fall"] else 0

    if anno_map:
        df["gt_fall"] = [anno_map.get((r["scene"], r["video"]), np.nan) for _, r in df.iterrows()]
        df_gt = df[df["gt_fall"].notna()].reset_index(drop=True)
        y_true = df_gt["gt_fall"].astype(int).values
        print(f"=== [1] Le2i 실제 정답 라벨(GT) 기준 분류 성능 (매칭={len(df_gt)}개, 낙상={y_true.sum()}, 정상={(1-y_true).sum()}) ===")

        for prefix, name in [("fp32", "FP32 원본 모델"), ("int8", "INT8 양자화 모델")]:
            print_cls_metrics(f"{name} — 쓰러짐 감지(Lying) vs GT", y_true, (df_gt[f"{prefix}_lying"] > 0).astype(int).values)
            print_cls_metrics(f"{name} — 5초 낙상 확정(FALLEN) vs GT", y_true, (df_gt[f"{prefix}_confirm5s"] > 0).astype(int).values)

    # 2. FP32 원본 모델 대비 INT8 양자화 보존 정밀도 (전체 190개 영상)
    print("\n=== [2] FP32 원본 대비 INT8 양자화 정밀도 (전체 190개 영상) ===")
    print_cls_metrics(
        "INT8 vs FP32 기준 — 쓰러짐 감지(Lying)",
        (df["fp32_lying"] > 0).astype(int).values,
        (df["int8_lying"] > 0).astype(int).values,
    )
    print_cls_metrics(
        "INT8 vs FP32 기준 — 5초 낙상 확정(FALLEN)",
        (df["fp32_confirm5s"] > 0).astype(int).values,
        (df["int8_confirm5s"] > 0).astype(int).values,
    )

    # 3. 씬(Scene)별 상세 요약 (전체 190개 영상)
    print("\n=== [3] 씬(Scene)별 FP32 vs INT8 상세 요약 (총 190개 영상) ===")
    for sc_name, grp in df.groupby("scene"):
        print(
            f"  - {sc_name:16s} (n={len(grp):2d}) | "
            f"인원일치={grp['people_agree'].mean()*100:5.2f}% | "
            f"쓰러짐일치={grp['lying_agree'].mean()*100:5.2f}% | "
            f"5초경보일치={grp['confirm_agree'].mean()*100:5.2f}% | "
            f"IoU={grp['box_iou'].mean():.4f} | "
            f"관절오차={grp['kpt_err_px'].mean():.2f}px"
        )

    # 4. YOLOv11n-pose 바운딩 박스 AP50 & mAP50-95 산출
    if not args.skip_map and os.path.exists(args.fp32_pose) and os.path.exists(args.int8_pose):
        print("\n=== [4] YOLOv11n-pose 바운딩 박스 AP50 / mAP50-95 계산 중... ===")
        m_res = evaluate_pose_map(items, args.anno_dir, args.fp32_pose, args.int8_pose)
        if m_res:
            print(f"[Le2i GT 박스 기준 객체 검출 정밀도 (평가 프레임 {m_res['frames']}장)]")
            print(f"  - FP32 Pose : AP50 = {m_res['fp32_ap50']*100:.2f}% | mAP50-95 = {m_res['fp32_map']*100:.2f}%")
            print(f"  - INT8 Pose : AP50 = {m_res['int8_ap50']*100:.2f}% | mAP50-95 = {m_res['int8_map']*100:.2f}%")
            print(f"  - 양자화 변화: AP50 {(m_res['int8_ap50'] - m_res['fp32_ap50'])*100:+.2f}%p | "
                  f"mAP50-95 {(m_res['int8_map'] - m_res['fp32_map'])*100:+.2f}%p")
    elif not args.skip_map:
        print(f"\n[안내] 모델 경로를 찾지 못했습니다: fp32={args.fp32_pose}, int8={args.int8_pose}")


if __name__ == "__main__":
    main()