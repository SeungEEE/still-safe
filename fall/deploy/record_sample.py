import os
import time
import argparse
from collections import deque
import cv2
import numpy as np
import onnxruntime as ort
import imageio_ffmpeg

from configs.config import (
    BASE_DIR,
    POSE_ONNX_PATH,
    FALL_ONNX_PATH,
    IMG_SIZE,
    WINDOW_SIZE,
    NUM_FEATURES,
    TARGET_FPS,
    CONF_THRESH,
    CLASS_NAMES,
    STATE_NORMAL,
    STATE_FALLING,
    STATE_FALLEN,
)
import core.preprocess as proc
from core.state_tracker import FallStateTracker

OUTPUT_DIR = os.path.join(BASE_DIR, "output")

SKELETON = [
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),
    (5, 11), (6, 12), (11, 12),
    (11, 13), (13, 15), (12, 14), (14, 16),
]

STATE_COLORS = {
    STATE_NORMAL: (0, 220, 0),     # 초록
    STATE_FALLING: (0, 140, 255),  # 주황
    STATE_FALLEN: (0, 0, 255),     # 빨강
}


def get_best_kpts_xy_conf(raw_onnx, padl, padt, ratio):
    boxes, scores, kpts = proc.decode_pose_yolo(raw_onnx)
    if len(kpts) == 0:
        return None, 0, 0.0
    kpts = kpts.copy()
    kpts[..., 0] = (kpts[..., 0] - padl) / ratio
    kpts[..., 1] = (kpts[..., 1] - padt) / ratio
    idx = int(np.argmax(scores)) if len(scores) > 0 else 0
    return kpts[idx], len(kpts), float(scores[idx]) if len(scores) > 0 else 0.0


def draw_top_left_hud(
    frame: np.ndarray,
    kpts: np.ndarray,
    frame_idx: int,
    sim_sec: float,
    people: int,
    pose_conf: float,
    probs: np.ndarray,
    pred_cls: int,
    tracker_state: str,
    is_lying: bool,
    lying_sec: float,
    motion: float,
    geom: dict,
    infer_ms: int,
) -> np.ndarray:
    canvas = frame.copy()
    h, w = canvas.shape[:2]
    state_color = STATE_COLORS.get(tracker_state, (0, 220, 0))

    if kpts is not None and kpts.shape == (17, 3):
        for i, j in SKELETON:
            if kpts[i, 2] > CONF_THRESH and kpts[j, 2] > CONF_THRESH:
                p1 = (int(round(kpts[i, 0])), int(round(kpts[i, 1])))
                p2 = (int(round(kpts[j, 0])), int(round(kpts[j, 1])))
                cv2.line(canvas, p1, p2, state_color, 2)

        for k in range(17):
            if kpts[k, 2] > CONF_THRESH:
                kx, ky = int(round(kpts[k, 0])), int(round(kpts[k, 1]))
                cv2.circle(canvas, (kx, ky), 3, (0, 255, 255), -1)

    panel_w = min(w - 10, 350)
    panel_h = 116
    overlay = canvas.copy()
    cv2.rectangle(overlay, (6, 6), (6 + panel_w, 6 + panel_h), (15, 15, 15), -1)
    cv2.addWeighted(overlay, 0.72, canvas, 0.28, 0, canvas)
    cv2.rectangle(canvas, (6, 6), (6 + panel_w, 6 + panel_h), state_color, 1)

    torso_deg = float(geom.get("torso_deg", 0.0)) if isinstance(geom, dict) else 0.0
    hw_ratio = float(geom.get("aspect_ratio", 0.0)) if isinstance(geom, dict) else 0.0
    prob_str = f"N:{probs[0]:.2f} Fg:{probs[1]:.2f} Fn:{probs[2]:.2f}"

    lines = [
        (f"[{tracker_state}] lying_sec: {lying_sec:5.2f}s | pred: {CLASS_NAMES[pred_cls]}", state_color, 0.50, 2),
        (f"F:{frame_idx:04d} ({sim_sec:4.1f}s) | P:{people} | conf:{pose_conf:.2f} | {infer_ms}ms", (235, 235, 235), 0.43, 1),
        (f"Probs -> {prob_str}", (210, 230, 255), 0.43, 1),
        (f"Torso:{torso_deg:5.1f}deg | H/W:{hw_ratio:4.2f} | Mot:{motion:.3f}", (180, 220, 180), 0.43, 1),
    ]

    y_pos = 24
    for text, color, scale, thick in lines:
        cv2.putText(canvas, text, (14, y_pos), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)
        y_pos += 23

    return canvas


def main():
    parser = argparse.ArgumentParser(description="3클래스 ARFDNetLite + 좌측 상단 HUD 시각화 영상 생성기")
    parser.add_argument("-v", "--video", type=str, required=True, help="입력 영상 파일명(BASE_DIR/data 기준) 또는 경로")
    parser.add_argument("-o", "--output", type=str, default=None, help="저장할 결과 파일명(미지정 시 fall/output/입력파일명_vis.mp4)")
    parser.add_argument("--fps", type=float, default=float(TARGET_FPS), help="출력 영상 FPS 기준 (기본 10.0)")
    args = parser.parse_args()

    vid_path = args.video if os.path.isabs(args.video) else os.path.join(BASE_DIR, "data", args.video)
    if not os.path.exists(vid_path) and os.path.exists(args.video):
        vid_path = args.video

    if args.output:
        out_path = args.output if os.path.isabs(args.output) else os.path.join(OUTPUT_DIR, args.output)
    else:
        stem = os.path.splitext(os.path.basename(vid_path))[0]
        out_path = os.path.join(OUTPUT_DIR, f"{stem}_vis.mp4")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    cap = cv2.VideoCapture(vid_path)
    if not cap.isOpened():
        raise RuntimeError(f"영상을 열 수 없습니다: {vid_path}")

    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    raw_fps = cap.get(cv2.CAP_PROP_FPS)
    src_fps = float(raw_fps) if (raw_fps and raw_fps > 0) else float(args.fps)
    out_fps = float(args.fps)
    dt = 1.0 / out_fps
    next_sample_sec = 0.0

    # H.264(libx264, yuv420p) 인코더로 바로 저장 -> 웹/모바일/채팅창 업로드 즉시 호환
    writer = imageio_ffmpeg.write_frames(
        out_path,
        size=(w, h),
        fps=out_fps,
        codec="libx264",
        pix_fmt_out="yuv420p",
    )
    writer.send(None)

    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_yolo = ort.InferenceSession(POSE_ONNX_PATH, so, providers=["CPUExecutionProvider"])
    sess_fall = ort.InferenceSession(FALL_ONNX_PATH, so, providers=["CPUExecutionProvider"])

    yolo_in = sess_yolo.get_inputs()[0].name
    fall_in = sess_fall.get_inputs()[0].name

    for _ in range(3):
        sess_yolo.run(None, {yolo_in: np.zeros((1, 3, IMG_SIZE, IMG_SIZE), dtype=np.float32)})
        sess_fall.run(None, {fall_in: np.zeros((1, NUM_FEATURES, WINDOW_SIZE), dtype=np.float32)})

    tracker = FallStateTracker()
    dq = deque(maxlen=WINDOW_SIZE)

    raw_idx = 0
    proc_idx = 0
    sim_sec = 0.0
    prev_head_y = None

    print(f"[시작] 입력: {vid_path} ({w}x{h}, {src_fps:.1f}FPS -> {out_fps:.1f}FPS) -> 출력(H.264): {out_path}")

    try:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break

            vid_sec = raw_idx / src_fps
            raw_idx += 1
            if vid_sec + 1e-6 < next_sample_sec:
                continue
            while next_sample_sec <= vid_sec + 1e-6:
                next_sample_sec += dt

            t0 = time.perf_counter()
            sim_sec += dt

            _, ratio, (padl, padt), x = proc.preprocess_frame(frame)
            raw_onnx = sess_yolo.run(None, {yolo_in: x})[0]
            kpts, det_people, det_conf = get_best_kpts_xy_conf(raw_onnx, padl, padt, ratio)

            feature, people, pose_conf, geom, prev_head_y = proc.postprocess_pose(
                raw_onnx, padl, padt, ratio, dq, prev_head_y=prev_head_y
            )
            if people == 0 and det_people > 0:
                people = det_people
            if pose_conf == 0.0 and det_conf > 0.0:
                pose_conf = det_conf

            probs = np.array([1.0, 0.0, 0.0], dtype=np.float32)
            pred_cls = 0
            if feature is not None:
                r_onnx = sess_fall.run(None, {fall_in: feature.astype(np.float32)})[0]
                exp_logits = np.exp(r_onnx - np.max(r_onnx, axis=1, keepdims=True))
                probs = (exp_logits / np.sum(exp_logits, axis=1, keepdims=True))[0]
                pred_cls = int(np.argmax(probs))

            is_lying, lying_sec, motion = tracker.update(pred_cls, geom, sim_sec)
            infer_ms = int((time.perf_counter() - t0) * 1000)

            vis_frame = draw_top_left_hud(
                frame=frame,
                kpts=kpts,
                frame_idx=proc_idx,
                sim_sec=sim_sec,
                people=people,
                pose_conf=pose_conf,
                probs=probs,
                pred_cls=pred_cls,
                tracker_state=tracker.state,
                is_lying=is_lying,
                lying_sec=lying_sec,
                motion=motion,
                geom=geom,
                infer_ms=infer_ms,
            )
            writer.send(cv2.cvtColor(vis_frame, cv2.COLOR_BGR2RGB))

            if proc_idx % 10 == 0 or tracker.state != STATE_NORMAL:
                print(
                    f"F{proc_idx:04d} ({sim_sec:4.1f}s) | state={tracker.state:7s} | "
                    f"probs=[N:{probs[0]:.2f}, Fg:{probs[1]:.2f}, Fn:{probs[2]:.2f}] | "
                    f"lying={is_lying} ({lying_sec:.2f}s) | {infer_ms}ms"
                )

            proc_idx += 1
    finally:
        cap.release()
        writer.close()
        print(f"[완료] 총 {proc_idx}프레임 저장됨 -> {out_path}")


if __name__ == "__main__":
    main()

"""
python -m deploy.record_sample -v 1-1.mp4
python -m deploy.record_sample -v 2-1.mp4
python -m deploy.record_sample -v 3-1.mp4
python -m deploy.record_sample -v 4-1.mp4

"""