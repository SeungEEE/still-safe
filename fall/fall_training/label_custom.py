"""
fall_training/label_custom.py
-----------------------------
[역할]
현장 촬영 커스텀 영상(`data/raw_custom/`)을 `10 FPS`로 균일 샘플링해 메모리에 로드하고,
키보드 단축키(`0/1/2/3`, `Space`, `A/D`, `Enter`)로 프레임별 3클래스(`Normal/Falling/Fallen`) 및
제외 구간(`Ignore=-1`)을 초고속으로 페인팅 라벨링해 `data/processed/custom_labels.json`에 저장하는 도구입니다.
"""

import os
import json
import glob
import argparse
import cv2
import numpy as np

from configs.config import BASE_DIR, PROCESSED_DIR, TARGET_FPS

DEFAULT_RAW_DIR = os.path.join(BASE_DIR, "data", "raw_custom")
LABELS_JSON_PATH = os.path.join(PROCESSED_DIR, "custom_labels.json")

# 라벨별 타임라인/배너 시각화 색상(BGR) 및 HUD 표시명
COLORS = {
    -1: (130, 130, 130),  # Ignore  - 회색 (잘림·전환 구간 제외)
    0: (0, 210, 0),       # Normal  - 초록
    1: (0, 145, 255),     # Falling - 주황
    2: (0, 0, 230),       # Fallen  - 빨강
}
NAMES = {
    -1: "3:IGNORE(-1)",
    0: "0:NORMAL",
    1: "1:FALLING",
    2: "2:FALLEN",
}


def load_frames_10fps(vid_path: str, target_fps: float = float(TARGET_FPS)) -> tuple[list[np.ndarray], float]:
    """
    영상 파일을 `10 FPS` 기준 타임스탬프로 균일 샘플링해 프레임 리스트로 메모리에 로드합니다.

    - 입력 (Input):
      * vid_path   : str   — 원본 커스텀 영상 경로
      * target_fps : float — 목표 샘플링 FPS (기본 `TARGET_FPS=10.0`)
    - 처리 역할: OpenCV `CAP_PROP_POS_FRAMES` 시크 오차를 방지하기 위해 순차 디코딩하며 `dt = 1/target_fps` 간격 추출
    - 출력 (Output): `(frames: list[np.ndarray], src_fps: float)` — 샘플링된 프레임 목록 및 원본 FPS
    """
    cap = cv2.VideoCapture(vid_path)
    if not cap.isOpened():
        return [], 0.0

    raw_fps = cap.get(cv2.CAP_PROP_FPS)
    src_fps = float(raw_fps) if (raw_fps and raw_fps > 0) else 15.0
    dt = 1.0 / target_fps
    next_sec = 0.0
    raw_idx = 0
    frames = []

    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        vid_sec = raw_idx / src_fps
        raw_idx += 1
        if vid_sec + 1e-6 < next_sec:
            continue
        while next_sec <= vid_sec + 1e-6:
            next_sec += dt
        frames.append(frame)

    cap.release()
    return frames, src_fps


def draw_ui(
    frame: np.ndarray,
    fname: str,
    idx: int,
    total: int,
    labels: list[int],
    cur_label: int,
    paused: bool,
    progress_txt: str,
) -> np.ndarray:
    """
    라벨링 작업 화면에 상단 진행 상태 바, 현재 프레임/브러시 라벨, 하단 컬러 타임라인 및 단축키 안내를 렌더링합니다.

    - 입력 (Input):
      * frame        : np.ndarray — 현재 인덱스 BGR 프레임
      * fname        : str        — 표시할 영상 상대 경로
      * idx, total   : int        — 현재 프레임 인덱스(0-based) 및 전체 프레임 수
      * labels       : list[int]  — 영상 전체 프레임 라벨 배열
      * cur_label    : int        — 재생 중 자동 페인팅될 현재 브러시 라벨
      * paused       : bool       — 일시정지 여부
      * progress_txt : str        — 전체 작업 진행률 텍스트 (예: `[1/20]`)
    - 처리 역할: 반투명 상단 HUD + 프레임별 색상 타임라인 막대 + 현재 위치 커서 합성
    - 출력 (Output): np.ndarray — UI가 오버레이된 BGR 캔버스
    """
    canvas = frame.copy()
    h, w = canvas.shape[:2]

    # 상단 정보 바
    overlay = canvas.copy()
    cv2.rectangle(overlay, (0, 0), (w, 64), (18, 18, 18), -1)
    cv2.addWeighted(overlay, 0.78, canvas, 0.22, 0, canvas)

    lbl = labels[idx]
    col = COLORS.get(lbl, (200, 200, 200))
    mode_txt = "PAUSED" if paused else "PLAY(PAINT)"
    sec = idx / float(TARGET_FPS)
    tot_sec = total / float(TARGET_FPS)

    cv2.putText(
        canvas,
        f"{progress_txt} | {fname} | F:{idx+1}/{total} ({sec:.1f}/{tot_sec:.1f}s) | {mode_txt}",
        (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (235, 235, 235), 1, cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        f"Frame: {NAMES.get(lbl, str(lbl))} | Brush: {NAMES.get(cur_label, str(cur_label))}",
        (10, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.56, col, 2, cv2.LINE_AA,
    )

    if idx == total - 1:
        cv2.putText(
            canvas,
            "[END] ENTER: Save & Next | R: Redo | A: Back",
            (w - 370, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 255), 1, cv2.LINE_AA,
        )

    # 하단 컬러 타임라인 바 (전체 구간 라벨 한눈에 확인)
    bar_y1, bar_y2 = h - 34, h - 18
    cv2.rectangle(canvas, (10, bar_y1), (w - 10, bar_y2), (40, 40, 40), -1)
    bar_w = max(1, w - 20)
    for f_i, f_lbl in enumerate(labels):
        x1 = 10 + int(bar_w * f_i / total)
        x2 = 10 + int(bar_w * (f_i + 1) / total)
        cv2.rectangle(canvas, (x1, bar_y1), (max(x1 + 1, x2), bar_y2), COLORS.get(f_lbl, (130, 130, 130)), -1)

    # 현재 위치 커서
    cx = 10 + int(bar_w * (idx + 0.5) / total)
    cv2.line(canvas, (cx, bar_y1 - 4), (cx, bar_y2 + 4), (255, 255, 255), 2)

    # 단축키 안내
    cv2.putText(
        canvas,
        "[0/1/2/3:Ignore] Label  [Space] Play/Pause  [A/D] -/+1F  [R] Reset  [Enter] Save  [S] Skip  [Q] Quit",
        (10, h - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.39, (220, 220, 220), 1, cv2.LINE_AA,
    )
    return canvas


def save_json(path: str, data: dict):
    """
    라벨링 딕셔너리를 UTF-8 JSON 파일(`indent=2`)로 저장합니다.

    - 입력 (Input): path (str — 저장 파일 경로), data (dict — 영상별 `src_fps`, `labels` 매핑)
    - 출력 (Output): None
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def main():
    """
    커스텀 영상 폴더를 스캔해 정상 접두사(`4-*`)를 자동 처리하고, 남은 영상에 대해 대화형 OpenCV 라벨러를 실행합니다.

    - 입력 (CLI): `--dir` (원본 영상 폴더), `--auto-normal` (자동 Normal 처리 접두사), `--delay` (재생 1프레임 대기 ms)
    - 처리 역할:
      1) 기존 `custom_labels.json` 이어하기 지원 및 경로에 `"two"`가 포함된 다인원 영상 제외
      2) 재생 중(`Space`) 현재 브러시(`0/1/2/3`)로 다음 프레임 자동 페인팅, `A/D` 미세 조정, `Enter` 즉시 저장
    - 출력 (Output): None (`data/processed/custom_labels.json` 갱신)
    """
    parser = argparse.ArgumentParser(description="커스텀 영상 10FPS 초고속 3클래스(+Ignore) 키보드 라벨러")
    parser.add_argument("--dir", type=str, default=DEFAULT_RAW_DIR, help="원본 영상 폴더 경로")
    parser.add_argument("--auto-normal", type=str, default="4-", help="전체 0(Normal) 자동 처리할 파일명 접두사 (비우면 비활성)")
    parser.add_argument("--delay", type=int, default=120, help="재생 시 1프레임 대기 ms (100=1.0배속, 120=0.83배속)")
    args = parser.parse_args()

    exts = ("*.mp4", "*.avi", "*.mov", "*.mkv")
    vid_paths = []
    for ext in exts:
        vid_paths.extend(glob.glob(os.path.join(args.dir, "**", ext), recursive=True))
    vid_paths = sorted(set(vid_paths))

    if not vid_paths:
        raise RuntimeError(f"영상이 없습니다: {args.dir}")

    saved = {}
    if os.path.exists(LABELS_JSON_PATH):
        with open(LABELS_JSON_PATH, "r", encoding="utf-8") as f:
            saved = json.load(f)

    # 1) 정상 전용 접두사(기본 '4-')는 화면 안 띄우고 자동 전체 0 처리
    auto_cnt = 0
    todo = []
    for vp in vid_paths:
        rel_key = os.path.relpath(vp, args.dir).replace("\\", "/")
        if "two" in rel_key.lower():
            continue
        if rel_key in saved:
            continue

        fname = os.path.basename(vp)
        if args.auto_normal and fname.startswith(args.auto_normal):
            frames, src_fps = load_frames_10fps(vp)
            if len(frames) > 0:
                saved[rel_key] = {"src_fps": src_fps, "labels": [0] * len(frames)}
                auto_cnt += 1
            continue
        todo.append((rel_key, vp))

    if auto_cnt > 0:
        save_json(LABELS_JSON_PATH, saved)
        print(f"[자동 처리] '{args.auto_normal}*' 정상 영상 {auto_cnt}개 전체 Normal(0) 저장 완료")

    print(f"[작업 시작] 이미 완료: {len(saved)}개 | 남은 영상: {len(todo)}개")
    if not todo:
        print("모든 영상 라벨링이 완료되었습니다.")
        return

    win_name = "StillSafe Custom 3-Class Labeler"
    cv2.namedWindow(win_name, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win_name, 960, 720)

    for v_i, (rel_key, vp) in enumerate(todo):
        frames, src_fps = load_frames_10fps(vp)
        total = len(frames)
        if total == 0:
            print(f"[건너뜀] 열기 실패: {rel_key}")
            continue

        labels = [0] * total
        idx = 0
        cur_label = 0
        paused = True
        progress_txt = f"[{v_i + 1}/{len(todo)}]"

        while True:
            vis = draw_ui(frames[idx], rel_key, idx, total, labels, cur_label, paused, progress_txt)
            cv2.imshow(win_name, vis)

            key = cv2.waitKey(30 if paused else args.delay) & 0xFF

            if key in (ord("0"), ord("1"), ord("2"), ord("3")):
                cur_label = -1 if key == ord("3") else int(chr(key))
                labels[idx] = cur_label
            elif key == ord(" "):
                if idx == total - 1:
                    paused = True
                else:
                    paused = not paused
            elif key in (ord("a"), ord("A"), ord(",")):
                paused = True
                idx = max(0, idx - 1)
            elif key in (ord("d"), ord("D"), ord(".")):
                paused = True
                idx = min(total - 1, idx + 1)
            elif key in (ord("r"), ord("R")):
                labels = [0] * total
                idx = 0
                cur_label = 0
                paused = True
            elif key in (13, 10):
                saved[rel_key] = {"src_fps": src_fps, "labels": labels}
                save_json(LABELS_JSON_PATH, saved)
                arr = np.array(labels, dtype=np.int64)
                n0, n1, n2, n_ign = np.sum(arr == 0), np.sum(arr == 1), np.sum(arr == 2), np.sum(arr < 0)
                print(f"[저장] {rel_key} -> N:{n0}, Fg:{n1}, Fn:{n2}, Ignore:{n_ign}")
                break
            elif key in (ord("s"), ord("S")):
                print(f"[건너뜀] {rel_key}")
                break
            elif key in (ord("q"), ord("Q"), 27):
                cv2.destroyAllWindows()
                print(f"[중단] 현재까지 총 {len(saved)}개 저장됨 -> {LABELS_JSON_PATH}")
                return

            # 재생(PAINT) 모드에서는 매 스텝 전진하면서 현재 선택된 브러시 라벨을 연속 기록
            if not paused:
                if idx < total - 1:
                    idx += 1
                    labels[idx] = cur_label
                else:
                    paused = True

    cv2.destroyAllWindows()
    print(f"[완료] 전체 {len(saved)}개 라벨 저장됨 -> {LABELS_JSON_PATH}")


if __name__ == "__main__":
    main()