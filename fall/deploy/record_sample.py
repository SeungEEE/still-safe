"""
deploy/record_sample.py
-----------------------
[역할]
1. `draw_multi_hud()`  : 디버그·검증용 상세 다중 인원 HUD 오버레이 (트랙 ID, 확률, 몸통 각도, 종횡비, 쓰러짐 확정 여부)
2. `draw_control_hud()`: 중앙 관제 디스플레이(`:8001/stream.mjpg`) 송출용 미니멀 슬림 HUD 오버레이
3. CLI 실행(`main`)    : 로컬 테스트 영상에 2-Stage ONNX 파이프라인을 시뮬레이션하고 H.264 `.mp4` 시각화 영상 저장
"""

import os
import time
import argparse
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
    STATE_NORMAL,
    STATE_FALLING,
    STATE_FALLEN,
    WORK_ZONE_ROI,
)
import core.preprocess as proc
from core.multi_tracker import MultiPersonFallManager, get_foot_point

OUTPUT_DIR = os.path.join(BASE_DIR, "output")

# COCO 17관절 스켈레톤 연결 엣지 및 3-State 상태별 HUD 색상(BGR)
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


def _find_track_kpts(track_box: np.ndarray, boxes: np.ndarray, kpts_all: np.ndarray):
    """
    트랙의 최신 바운딩 박스와 일치하는 현재 프레임 검출 관절 `(17, 3)`을 탐색해 반환합니다.

    - 입력 (Input):
      * track_box : np.ndarray, shape `(4,)`       — 트랙에 저장된 바운딩 박스 `[x1, y1, x2, y2]`
      * boxes     : np.ndarray, shape `(N, 4)`     — 현재 프레임 전체 검출 박스 목록
      * kpts_all  : np.ndarray, shape `(N, 17, 3)` — 현재 프레임 전체 검출 관절 목록
    - 출력 (Output): `np.ndarray shape (17, 3) | None` (일치 박스 부재 시 None)
    """
    for i in range(len(boxes)):
        if np.allclose(track_box, boxes[i], atol=1e-2):
            return kpts_all[i]
    return None


def draw_multi_hud(
    frame: np.ndarray,
    res: dict,
    boxes: np.ndarray,
    kpts_all: np.ndarray,
    frame_idx: int,
    sim_sec: float,
    infer_ms: int,
) -> np.ndarray:
    """
    디버그·오프라인 분석용 상세 다중 인원 HUD(ROI, 트랙별 박스/스켈레톤/발 기준점/확률·각도, 좌상단 요약 패널)를 그립니다.

    - 입력 (Input):
      * frame     : np.ndarray       — 원본 BGR 프레임
      * res       : dict             — `MultiPersonFallManager.update()` 반환 종합 결과
      * boxes     : np.ndarray       — 현재 프레임 검출 박스 배열 `(N, 4)`
      * kpts_all  : np.ndarray       — 현재 프레임 검출 관절 배열 `(N, 17, 3)`
      * frame_idx : int              — 처리 프레임 인덱스
      * sim_sec   : float            — 시뮬레이션 누적 시간(초)
      * infer_ms  : int              — 프레임 추론 소요 시간(ms)
    - 처리 역할: ROI 경계선, 트랙별 진단 태그(`ID/State/Fn/Deg/AspectRatio`), 좌상단 반투명 Pi B 요약 패널 합성
    - 출력 (Output): np.ndarray — 상세 HUD가 그려진 BGR 프레임 복사본
    """
    canvas = frame.copy()
    h, w = canvas.shape[:2]

    # 1. 작업 구역 ROI 경계선 표시
    xmin, ymin, xmax, ymax = WORK_ZONE_ROI
    rx1, ry1 = int(round(xmin * w)), int(round(ymin * h))
    rx2, ry2 = int(round(xmax * w)), int(round(ymax * h))
    cv2.rectangle(canvas, (rx1, ry1), (rx2, ry2), (255, 220, 0), 1)

    # 2. 각 활성 트랙별 박스 · 스켈레톤 · 발 위치 · ID/상태 태그 그리기
    for tr in res["active_tracks"]:
        if tr.missed > 0:
            continue

        st = tr.tracker.state
        color = STATE_COLORS.get(st, (0, 220, 0))
        x1, y1, x2, y2 = [int(round(v)) for v in tr.box]

        # 바운딩 박스 (작업 구역 밖이면 얇게)
        thick = 2 if tr.in_zone else 1
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, thick)

        # 스켈레톤 & 발 기준점
        kpts = _find_track_kpts(tr.box, boxes, kpts_all)
        if kpts is not None:
            for i, j in SKELETON:
                if kpts[i, 2] > CONF_THRESH and kpts[j, 2] > CONF_THRESH:
                    p1 = (int(round(kpts[i, 0])), int(round(kpts[i, 1])))
                    p2 = (int(round(kpts[j, 0])), int(round(kpts[j, 1])))
                    cv2.line(canvas, p1, p2, color, 2)
            for k in range(17):
                if kpts[k, 2] > CONF_THRESH:
                    kx, ky = int(round(kpts[k, 0])), int(round(kpts[k, 1]))
                    cv2.circle(canvas, (kx, ky), 3, (0, 255, 255), -1)

            fx, fy = get_foot_point(tr.box, kpts)
            cv2.circle(canvas, (int(round(fx)), int(round(fy))), 4, (255, 220, 0), -1)

        # 개별 ID 라벨
        zone_tag = "IN" if tr.in_zone else "OUT"
        label = f"ID{tr.track_id} {st} Fn:{tr.probs[2]:.2f} D:{tr.torso_deg:.0f} R:{tr.aspect_ratio:.2f}"
        ty = max(18, y1 - 6)
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
        cv2.rectangle(canvas, (x1, ty - th - 4), (x1 + tw + 6, ty + 3), (20, 20, 20), -1)
        cv2.putText(canvas, label, (x1 + 3, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

    # 3. 좌측 상단 Pi B 요약 HUD (Pi C로 전송되는 값 기준)
    rep_state = res["state"]
    state_color = STATE_COLORS.get(rep_state, (0, 220, 0))
    fall_str = "CONFIRMED (DANGER)" if res["fall_confirmed"] else "NORMAL (SAFE)"
    fall_color = (0, 0, 255) if res["fall_confirmed"] else (0, 220, 0)

    track_str = ", ".join(
        f"ID{t.track_id}:{t.tracker.state}({t.lying_sec:.1f}s)"
        for t in res["active_tracks"]
        if t.missed == 0
    ) or "None"

    panel_w = min(w - 12, 410)
    panel_h = 114
    overlay = canvas.copy()
    cv2.rectangle(overlay, (6, 6), (6 + panel_w, 6 + panel_h), (15, 15, 15), -1)
    cv2.addWeighted(overlay, 0.72, canvas, 0.28, 0, canvas)
    cv2.rectangle(canvas, (6, 6), (6 + panel_w, 6 + panel_h), state_color, 1)

    lines = [
        (f"[{rep_state}] lying_sec: {res['lying_sec']:5.2f}s | conf: {res['conf']:.2f}", state_color, 0.50, 2),
        (f"FALL: {fall_str} | People(Zone): {res['people']}", fall_color, 0.46, 1),
        (f"F:{frame_idx:04d} ({sim_sec:4.1f}s) | Active:{len(res['active_tracks'])} | {infer_ms}ms", (235, 235, 235), 0.43, 1),
        (f"Tracks -> {track_str}", (210, 230, 255), 0.41, 1),
    ]

    y_pos = 24
    for text, color, scale, thick in lines:
        cv2.putText(canvas, text, (14, y_pos), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)
        y_pos += 23

    return canvas

def draw_control_hud(
    frame: np.ndarray,
    res: dict,
    boxes: np.ndarray,
    kpts_all: np.ndarray,
) -> np.ndarray:
    """
    중앙 관제 대시보드(`:8001/stream.mjpg`) 송출용 슬림 HUD를 렌더링합니다.

    - 입력 (Input):
      * frame    : np.ndarray — 원본 BGR 프레임
      * res      : dict       — `MultiPersonFallManager.update()` 반환 종합 상태 (`people`, `lying`, `lying_sec`, `fall_confirmed`)
      * boxes    : np.ndarray — 현재 프레임 검출 박스 `(N, 4)`
      * kpts_all : np.ndarray — 현재 프레임 검출 관절 `(N, 17, 3)`
    - 처리 역할: 복잡한 디버그 수치(ID·확률)를 배제하고 ROI 경계, 1줄 상태 배너(SAFE/LYING/FALLEN), 인물 박스·얇은 스켈레톤만 깔끔하게 표시
    - 출력 (Output): np.ndarray — 관제 HUD가 합성된 BGR 프레임 복사본
    """
    vis = frame.copy()
    h, w = vis.shape[:2]

    # 0. 작업 구역 ROI 경계선 (얇게 표시)
    xmin, ymin, xmax, ymax = WORK_ZONE_ROI
    rx1, ry1 = int(round(xmin * w)), int(round(ymin * h))
    rx2, ry2 = int(round(xmax * w)), int(round(ymax * h))
    zone_color = (30, 30, 220) if res.get("fall_confirmed") else (220, 200, 60)
    cv2.rectangle(vis, (rx1, ry1), (rx2, ry2), zone_color, 1)

    people = int(res.get("people", 0))
    lying = bool(res.get("lying", False))
    lying_sec = float(res.get("lying_sec", 0.0))
    fall_confirmed = bool(res.get("fall_confirmed", False))

    # 1. 상태별 배너 텍스트 및 색상 결정 (BGR)
    if fall_confirmed:
        banner_text = f"FALLEN ({lying_sec:.1f}s) | People: {people}"
        banner_bg = (30, 30, 220)      # 빨강
    elif lying:
        banner_text = f"LYING ({lying_sec:.1f}s) | People: {people}"
        banner_bg = (0, 140, 255)      # 주황
    else:
        banner_text = f"SAFE | People: {people}"
        banner_bg = (40, 150, 40)      # 초록

    # 2. 좌측 상단 1줄 슬림 배너 (반투명 배경)
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = 0.65
    thickness = 2
    (tw, th), _ = cv2.getTextSize(banner_text, font, font_scale, thickness)
    pad_x, pad_y = 12, 8
    box_w, box_h = tw + pad_x * 2, th + pad_y * 2

    overlay = vis.copy()
    cv2.rectangle(overlay, (10, 10), (10 + box_w, 10 + box_h), banner_bg, -1)
    cv2.addWeighted(overlay, 0.80, vis, 0.20, 0, vis)
    cv2.putText(
        vis,
        banner_text,
        (10 + pad_x, 10 + pad_y + th),
        font,
        font_scale,
        (255, 255, 255),
        thickness,
        cv2.LINE_AA,
    )

    # 3. 개별 인물 바운딩 박스 · 얇은 스켈레톤 · 상태 라벨 (ID/확률 제거)
    for tr in res.get("active_tracks", []):
        if getattr(tr, "missed", 0) > 0 or getattr(tr, "box", None) is None:
            continue
        x1, y1, x2, y2 = [int(round(v)) for v in tr.box]
        state = tr.tracker.state
        t_sec = float(getattr(tr, "lying_sec", 0.0))

        if state == STATE_FALLEN and t_sec >= 5.0:
            color = (30, 30, 230)
            label = f"FALLEN {t_sec:.1f}s"
        elif state in (STATE_FALLEN, STATE_FALLING):
            color = (0, 165, 255)
            label = f"LYING {t_sec:.1f}s" if t_sec > 0 else "FALLING"
        else:
            color = (60, 210, 60)
            label = "NORMAL"

        cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2)

        # 얇은 스켈레톤 뼈대
        kpts = _find_track_kpts(tr.box, boxes, kpts_all)
        if kpts is not None:
            for i, j in SKELETON:
                if kpts[i, 2] > CONF_THRESH and kpts[j, 2] > CONF_THRESH:
                    p1 = (int(round(kpts[i, 0])), int(round(kpts[i, 1])))
                    p2 = (int(round(kpts[j, 0])), int(round(kpts[j, 1])))
                    cv2.line(vis, p1, p2, color, 1)

        (lw, lh), _ = cv2.getTextSize(label, font, 0.52, 2)
        ly1 = max(0, y1 - lh - 8)
        cv2.rectangle(vis, (x1, ly1), (x1 + lw + 8, ly1 + lh + 8), color, -1)
        cv2.putText(
            vis,
            label,
            (x1 + 4, ly1 + lh + 4),
            font,
            0.52,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )

    return vis

def main():
    """
    CLI로 지정된 테스트 영상을 `10 FPS`로 시뮬레이션 추론하고 상세 HUD(`draw_multi_hud`) H.264 `.mp4`로 저장합니다.

    - 입력 (CLI): `-v/--video` (입력 영상 경로), `-o/--output` (출력 `.mp4` 경로), `--fps` (샘플링 FPS, 기본 10.0)
    - 처리 역할: Stage 1 Pose ONNX + Stage 2 낙상 ONNX + `MultiPersonFallManager` E2E 실행 및 프레임별 디버그 로그 출력
    - 출력 (Output): None (H.264 `.mp4` 결과 영상 생성)
    """
    parser = argparse.ArgumentParser(description="다중 인원 ARFDNetLite + 좌측 상단 HUD 시각화 영상 생성기")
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

    # 초기 추론 지연(메모리 아레나 할당)을 측정에서 제외하기 위한 3회 워밍업
    for _ in range(3):
        sess_yolo.run(None, {yolo_in: np.zeros((1, 3, IMG_SIZE, IMG_SIZE), dtype=np.float32)})
        sess_fall.run(None, {fall_in: np.zeros((1, NUM_FEATURES, WINDOW_SIZE), dtype=np.float32)})

    multi_manager = MultiPersonFallManager(
        sess_fall=sess_fall,
        fall_in_name=fall_in,
        feature_fn=proc.extract_person_step,
    )

    raw_idx = 0
    proc_idx = 0
    sim_sec = 0.0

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
            boxes, scores, kpts_all = proc.decode_all_people(raw_onnx, padl, padt, ratio)

            res = multi_manager.update(
                boxes=boxes,
                scores=scores,
                kpts_all=kpts_all,
                frame_shape=frame.shape[:2],
                frame_ts=sim_sec,
            )
            infer_ms = int((time.perf_counter() - t0) * 1000)

            vis_frame = draw_multi_hud(
                frame=frame,
                res=res,
                boxes=boxes,
                kpts_all=kpts_all,
                frame_idx=proc_idx,
                sim_sec=sim_sec,
                infer_ms=infer_ms,
            )
            writer.send(cv2.cvtColor(vis_frame, cv2.COLOR_BGR2RGB))

            if proc_idx % 5 == 0 or res["lying"] or res["fall_confirmed"]:
                print(
                    f"F{proc_idx:04d} ({sim_sec:4.1f}s) | P={res['people']} | "
                    f"lying={res['lying']}({res['lying_sec']:.2f}s) | fall={res['fall_confirmed']}"
                )
                for t in res["active_tracks"]:
                    if t.missed > 0:
                        continue
                    p = t.probs
                    print(
                        f"   ID{t.track_id} [{t.tracker.state:7s}] "
                        f"probs=[N:{p[0]:.2f}, Fg:{p[1]:.2f}, Fn:{p[2]:.2f}] | "
                        f"deg={t.torso_deg:5.1f} | H/W={t.aspect_ratio:4.2f} | "
                        f"mot={t.motion:.3f} | conf={t.pose_conf:.2f}"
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
python -m deploy.record_sample -v 1-1_two.mp4

"""