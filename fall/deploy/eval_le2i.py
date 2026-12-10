"""
deploy/eval_le2i.py
-------------------
[역할]
Le2i 정제 영상(`1_clean_10fps`, 전체 190개 영상)을 대상으로 FP32 vs INT8 양자화 Stage 1/Stage 2 파이프라인을
동일 조건으로 E2E 시뮬레이션(`MultiPersonFallManager` 포함)하여,
FP32 대비 INT8 출력 정합성(인원·쓰러짐·5초 경보 일치율, 박스 IoU, 관절 픽셀 오차)과 GT 정확도를 CSV로 기록합니다.
"""

import os
import csv
import glob
import time
import argparse
import cv2
import numpy as np
import onnxruntime as ort

from configs.config import (
    BASE_DIR,
    POSE_ONNX_PATH,
    FALL_ONNX_PATH,
    TARGET_FPS,
    CONF_THRESH,
)
import core.preprocess as proc
from core.multi_tracker import MultiPersonFallManager


def make_session(onnx_path: str, threads: int = 2) -> ort.InferenceSession:
    """
    CPU ONNX Runtime 추론 세션(`ORT_ENABLE_ALL`, `inter_op=1`)을 생성합니다.

    - 입력 (Input): onnx_path (str), threads (int, 기본 2)
    - 출력 (Output): `ort.InferenceSession`
    """
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads
    so.inter_op_num_threads = 1
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(onnx_path, so, providers=["CPUExecutionProvider"])


def parse_le2i_annotation(txt_path: str):
    """
    Le2i 어노테이션 `.txt`의 첫 2행(낙상 시작·종료 프레임)을 파싱해 영상의 낙상 유무(`has_fall`)를 판별합니다.

    - 입력 (Input): txt_path (str — 어노테이션 파일 경로)
    - 출력 (Output): `dict` — `{"has_fall": bool, "start_frame": int, "end_frame": int}`
    """
    with open(txt_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = [line.strip() for line in f if line.strip()]

    if len(lines) < 2:
        return {"has_fall": False, "start_frame": 0, "end_frame": 0}

    try:
        start_f = int(float(lines[0].split(",")[0].strip()))
        end_f = int(float(lines[1].split(",")[0].strip()))
    except ValueError:
        return {"has_fall": False, "start_frame": 0, "end_frame": 0}

    has_fall = (start_f > 0) and (end_f >= start_f)
    return {"has_fall": has_fall, "start_frame": start_f, "end_frame": end_f}


def discover_le2i_dataset(le2i_dir: str):
    """
    `1_clean_10fps` 하위 모든 씬 폴더를 순회해 `(scene, video_path, anno_path_or_None)` 목록을 수집합니다.

    - 입력 (Input): le2i_dir (str — Le2i 정제 영상 루트 디렉터리)
    - 처리 역할: 씬별 중첩 폴더명 변형(`_` vs 공백, `Annotation_files` vs `Annotations_files`)을 자동 흡수
    - 출력 (Output): `list[tuple[str, str, str | None]]`
    """
    items = []
    for scene in sorted(os.listdir(le2i_dir)):
        scene_dir = os.path.join(le2i_dir, scene)
        if not os.path.isdir(scene_dir):
            continue

        inner_dir = os.path.join(scene_dir, scene)
        if not os.path.isdir(inner_dir):
            inner_dir = os.path.join(scene_dir, scene.replace("_", " "))
        if not os.path.isdir(inner_dir):
            inner_dir = scene_dir

        vid_dir = os.path.join(inner_dir, "Videos")
        if not os.path.isdir(vid_dir):
            vid_dir = inner_dir

        anno_dir = None
        for cand in ("Annotation_files", "Annotations_files"):
            p = os.path.join(inner_dir, cand)
            if os.path.isdir(p):
                anno_dir = p
                break

        video_files = []
        for ext in ("*.mp4", "*.avi"):
            video_files.extend(glob.glob(os.path.join(vid_dir, ext)))
        video_files = sorted(video_files)

        for vp in video_files:
            stem = os.path.splitext(os.path.basename(vp))[0]
            ap = os.path.join(anno_dir, f"{stem}.txt") if anno_dir else None
            if ap and not os.path.exists(ap):
                ap = None
            items.append((scene, vp, ap))

    return items


def compute_iou(box1: np.ndarray, box2: np.ndarray) -> float:
    """
    두 바운딩 박스 `[x1, y1, x2, y2]` 간의 IoU(Intersection over Union)를 계산합니다.

    - 입력 (Input): box1, box2 (`np.ndarray`, shape `(4,)`)
    - 출력 (Output): float (`0.0 ~ 1.0`)
    """
    x1 = max(float(box1[0]), float(box2[0]))
    y1 = max(float(box1[1]), float(box2[1]))
    x2 = min(float(box1[2]), float(box2[2]))
    y2 = min(float(box1[3]), float(box2[3]))
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area1 = max(0.0, float(box1[2] - box1[0])) * max(0.0, float(box1[3] - box1[1]))
    area2 = max(0.0, float(box2[2] - box2[0])) * max(0.0, float(box2[3] - box2[1]))
    union = area1 + area2 - inter
    return (inter / union) if union > 0 else 0.0


def match_detections(boxes_a, kpts_a, boxes_b, kpts_b):
    """
    동일 프레임에서 FP32(`a`)와 INT8(`b`)이 검출한 사람 박스들을 Greedy IoU(`>= 0.3`)로 1:1 매칭해
    박스 IoU 목록과 공통 유효 관절(`conf > CONF_THRESH`)의 평균 유클리드 픽셀 오차를 산출합니다.

    - 입력 (Input): boxes_a, kpts_a (FP32 검출 결과), boxes_b, kpts_b (INT8 검출 결과)
    - 출력 (Output): `(ious: list[float], kpt_errs: list[float])`
    """
    if len(boxes_a) == 0 or len(boxes_b) == 0:
        return [], []
    ious, kpt_errs = [], []
    used_b = set()
    for i, ba in enumerate(boxes_a):
        best_j, best_iou = -1, 0.0
        for j, bb in enumerate(boxes_b):
            if j in used_b:
                continue
            iou = compute_iou(ba, bb)
            if iou > best_iou:
                best_iou, best_j = iou, j
        if best_j >= 0 and best_iou >= 0.3:
            used_b.add(best_j)
            ious.append(best_iou)
            ka, kb = kpts_a[i], kpts_b[best_j]
            valid = (ka[:, 2] > CONF_THRESH) & (kb[:, 2] > CONF_THRESH)
            if np.any(valid):
                dist = np.linalg.norm(ka[valid, :2] - kb[valid, :2], axis=1)
                kpt_errs.append(float(np.mean(dist)))
    return ious, kpt_errs


def load_sampled_frames(video_path: str, target_fps: float):
    """
    영상 파일을 `target_fps`(10 FPS)로 균일 샘플링해 `(원본프레임번호, 시뮬레이션초, BGR프레임)` 리스트로 로드합니다.

    - 입력 (Input): video_path (str), target_fps (float)
    - 출력 (Output): `list[tuple[int, float, np.ndarray]]`
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"영상을 열 수 없습니다: {video_path}")

    raw_fps = cap.get(cv2.CAP_PROP_FPS)
    src_fps = float(raw_fps) if (raw_fps and raw_fps > 0) else float(target_fps)
    dt = 1.0 / target_fps
    next_sec = 0.0
    raw_idx = 0
    sim_sec = 0.0
    frames = []

    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            curr_frame_num = raw_idx + 1
            vid_sec = raw_idx / src_fps
            raw_idx += 1
            if vid_sec + 1e-6 < next_sec:
                continue
            while next_sec <= vid_sec + 1e-6:
                next_sec += dt
            sim_sec += dt
            frames.append((curr_frame_num, sim_sec, frame))
    except cv2.error:
        pass
    finally:
        cap.release()

    return frames


def run_pipeline(frames, sess_yolo, sess_fall, imgsz: int = 320):
    """
    샘플링된 프레임 시퀀스에 대해 Stage 1 + Stage 2 + `MultiPersonFallManager` E2E 추론을 실행합니다.

    - 입력 (Input):
      * frames    : list[tuple[int, float, np.ndarray]] — `load_sampled_frames()` 출력
      * sess_yolo : ort.InferenceSession — Stage 1 Pose ONNX 세션
      * sess_fall : ort.InferenceSession — Stage 2 낙상 분류 ONNX 세션
      * imgsz     : int — YOLO 입력 해상도 (기본 320)
    - 출력 (Output): `(records: list[dict], lat_ms_list: list[float])` — 프레임별 검출·상태 레코드 및 소요 시간(ms)
    """
    yolo_in = sess_yolo.get_inputs()[0].name
    fall_in = sess_fall.get_inputs()[0].name

    manager = MultiPersonFallManager(
        sess_fall=sess_fall,
        fall_in_name=fall_in,
        feature_fn=proc.extract_person_step,
    )

    records = []
    lat_ms_list = []

    for raw_frame_num, sim_sec, frame in frames:
        t0 = time.perf_counter()
        _, ratio, (padl, padt), x = proc.preprocess_frame(frame, size=imgsz)
        raw_onnx = sess_yolo.run(None, {yolo_in: x})[0]
        boxes, scores, kpts_all = proc.decode_all_people(raw_onnx, padl, padt, ratio)

        res = manager.update(
            boxes=boxes,
            scores=scores,
            kpts_all=kpts_all,
            frame_shape=frame.shape[:2],
            frame_ts=sim_sec,
        )
        lat_ms_list.append((time.perf_counter() - t0) * 1000.0)

        records.append({
            "raw_frame": raw_frame_num,
            "sim_sec": sim_sec,
            "boxes": boxes,
            "kpts": kpts_all,
            "people": int(res["people"]),
            "lying": bool(res["lying"]),
            "fall_confirmed": bool(res["fall_confirmed"]),
        })

    return records, lat_ms_list


def calc_metrics(y_true, y_pred):
    """
    이진 분류 정답(`y_true`)과 예측(`y_pred`) 리스트로부터 Accuracy, Precision, Recall, F1 및 혼동행렬을 계산합니다.

    - 입력 (Input): y_true (Sequence[int]), y_pred (Sequence[int])
    - 출력 (Output): `dict` (`acc`, `prec`, `rec`, `f1`, `tp`, `tn`, `fp`, `fn`)
    """
    tp = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 1)
    tn = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 0)
    fp = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 1)
    fn = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 0)
    n = len(y_true)
    acc = (tp + tn) / n if n else 0.0
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return {"acc": acc, "prec": prec, "rec": rec, "f1": f1, "tp": tp, "tn": tn, "fp": fp, "fn": fn}


def main():
    """
    CLI 인자를 파싱해 Le2i 전체(또는 지정 씬) 영상에서 FP32 vs INT8 파이프라인 정합성과 GT 정확도를 평가합니다.

    - 입력 (CLI): `--le2i-dir`, `--fp32-yolo`, `--int8-yolo`, `--fp32-fall`, `--int8-fall`, `--imgsz`, `--scenes`, `--threads`, `--out-csv`
    - 처리 역할: 영상별 FP32/INT8 병렬 시뮬레이션 -> 프레임 일치율·박스 IoU·관절 오차 집계 -> CSV 저장 및 요약 출력
    - 출력 (Output): None (`--out-csv` 저장)
    """
    parser = argparse.ArgumentParser(description="Le2i 정답 정확도 + FP32 vs INT8 통합 비교 평가")
    parser.add_argument("--le2i-dir", type=str, default=os.path.join(BASE_DIR, "data", "1_clean_10fps"))
    parser.add_argument("--fp32-yolo", type=str, default=POSE_ONNX_PATH)
    parser.add_argument(
        "--int8-yolo",
        type=str,
        default=os.path.join(os.path.dirname(POSE_ONNX_PATH), "yolo11n-pose_int8.onnx"),
    )
    parser.add_argument("--fp32-fall", type=str, default=FALL_ONNX_PATH)
    parser.add_argument("--int8-fall", type=str, default=None)
    parser.add_argument("--imgsz", type=int, default=320, help="YOLO 입력 해상도 (320 또는 640)")
    parser.add_argument("--scenes", nargs="+", default=None, help="특정 씬만 평가 (예: Coffee_room_02 Home_02)")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out-csv", type=str, default=os.path.join(BASE_DIR, "output", "le2i_quant_eval.csv"))
    args = parser.parse_args()

    items = discover_le2i_dataset(args.le2i_dir)
    if args.scenes:
        items = [it for it in items if it[0] in args.scenes]

    if not items:
        raise RuntimeError(f"영상을 찾지 못했습니다: {args.le2i_dir}")

    sess_fp32_y = make_session(args.fp32_yolo, args.threads)
    sess_int8_y = make_session(args.int8_yolo, args.threads)
    sess_fp32_f = make_session(args.fp32_fall, args.threads)
    sess_int8_f = make_session(args.int8_fall or args.fp32_fall, args.threads)

    os.makedirs(os.path.dirname(os.path.abspath(args.out_csv)), exist_ok=True)
    rows = []

    gt_labels = []
    pred_fp32_lying, pred_int8_lying = [], []
    pred_fp32_confirm, pred_int8_confirm = [], []

    print(f"=== 1_clean_10fps 통합 평가 시작 (총 {len(items)}개 영상, imgsz={args.imgsz}) ===")

    for scene, vp, ap in items:
        vname = os.path.basename(vp)
        frames = load_sampled_frames(vp, TARGET_FPS)
        if not frames:
            continue

        rec_fp32, _ = run_pipeline(frames, sess_fp32_y, sess_fp32_f, imgsz=args.imgsz)
        rec_int8, _ = run_pipeline(frames, sess_int8_y, sess_int8_f, imgsz=args.imgsz)

        n = len(frames)
        people_agree = sum(a["people"] == b["people"] for a, b in zip(rec_fp32, rec_int8)) / n
        lying_agree = sum(a["lying"] == b["lying"] for a, b in zip(rec_fp32, rec_int8)) / n
        confirm_agree = sum(a["fall_confirmed"] == b["fall_confirmed"] for a, b in zip(rec_fp32, rec_int8)) / n

        ious_all, errs_all = [], []
        for a, b in zip(rec_fp32, rec_int8):
            ious, errs = match_detections(a["boxes"], a["kpts"], b["boxes"], b["kpts"])
            ious_all.extend(ious)
            errs_all.extend(errs)

        mean_iou = float(np.mean(ious_all)) if ious_all else 0.0
        mean_err = float(np.mean(errs_all)) if errs_all else 0.0

        fp32_lying_ev = int(any(r["lying"] for r in rec_fp32))
        int8_lying_ev = int(any(r["lying"] for r in rec_int8))
        fp32_conf_ev = int(any(r["fall_confirmed"] for r in rec_fp32))
        int8_conf_ev = int(any(r["fall_confirmed"] for r in rec_int8))

        gt_val = ""
        if ap is not None:
            anno = parse_le2i_annotation(ap)
            gt_val = int(anno["has_fall"])
            gt_labels.append(gt_val)
            pred_fp32_lying.append(fp32_lying_ev)
            pred_int8_lying.append(int8_lying_ev)
            pred_fp32_confirm.append(fp32_conf_ev)
            pred_int8_confirm.append(int8_conf_ev)

        row = {
            "scene": scene,
            "video": vname,
            "has_gt": int(ap is not None),
            "gt_fall": gt_val,
            "fp32_lying": fp32_lying_ev,
            "int8_lying": int8_lying_ev,
            "fp32_confirm5s": fp32_conf_ev,
            "int8_confirm5s": int8_conf_ev,
            "people_agree": round(people_agree, 4),
            "lying_agree": round(lying_agree, 4),
            "confirm_agree": round(confirm_agree, 4),
            "box_iou": round(mean_iou, 4),
            "kpt_err_px": round(mean_err, 2),
        }
        rows.append(row)
        print(f"[{len(rows)}/{len(items)}] {scene}/{vname} | 인원일치:{people_agree*100:.0f}% | IoU:{mean_iou:.3f}")

    with open(args.out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    print(f"\n[1] 전 씬({len(rows)}개 영상, imgsz={args.imgsz}) FP32 vs INT8 출력 정합성")
    print(f"  - 인원 검출 일치율 : {np.mean([r['people_agree'] for r in rows])*100:.2f}%")
    print(f"  - 쓰러짐 상태 일치율: {np.mean([r['lying_agree'] for r in rows])*100:.2f}%")
    print(f"  - 5초 경보 일치율  : {np.mean([r['confirm_agree'] for r in rows])*100:.2f}%")
    print(f"  - 박스 평균 IoU    : {np.mean([r['box_iou'] for r in rows]):.4f}")
    print(f"  - 관절 평균 오차   : {np.mean([r['kpt_err_px'] for r in rows]):.2f} px")

    if gt_labels:
        m_fp32_l = calc_metrics(gt_labels, pred_fp32_lying)
        m_int8_l = calc_metrics(gt_labels, pred_int8_lying)
        m_fp32_c = calc_metrics(gt_labels, pred_fp32_confirm)
        m_int8_c = calc_metrics(gt_labels, pred_int8_confirm)

        print(f"\n[2] 정답 라벨({len(gt_labels)}개 영상) 대비 정확도")
        print(f"  * 쓰러짐 감지(lying) 기준:")
        print(f"    FP32 -> Acc={m_fp32_l['acc']*100:.1f}% | Prec={m_fp32_l['prec']*100:.1f}% | Rec={m_fp32_l['rec']*100:.1f}% | F1={m_fp32_l['f1']:.3f}")
        print(f"    INT8 -> Acc={m_int8_l['acc']*100:.1f}% | Prec={m_int8_l['prec']*100:.1f}% | Rec={m_int8_l['rec']*100:.1f}% | F1={m_int8_l['f1']:.3f} (변화 {(m_int8_l['acc']-m_fp32_l['acc'])*100:+.2f}%p)")
        print(f"  * 5초 확정 경보(fall_confirmed) 기준:")
        print(f"    FP32 -> Acc={m_fp32_c['acc']*100:.1f}% | Prec={m_fp32_c['prec']*100:.1f}% | Rec={m_fp32_c['rec']*100:.1f}% | F1={m_fp32_c['f1']:.3f}")
        print(f"    INT8 -> Acc={m_int8_c['acc']*100:.1f}% | Prec={m_int8_c['prec']*100:.1f}% | Rec={m_int8_c['rec']*100:.1f}% | F1={m_int8_c['f1']:.3f} (변화 {(m_int8_c['acc']-m_fp32_c['acc'])*100:+.2f}%p)")

    print(f"\n상세 CSV 저장 완료 -> {args.out_csv}")


if __name__ == "__main__":
    main()