"""IMX500 V4의 수신, 후처리와 판정 시간을 측정해 CSV를 남기는 실험이다."""

import sys
import time
import csv
from pathlib import Path
from datetime import datetime

import cv2
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500

size = int(sys.argv[1]) if len(sys.argv) > 1 else 640
if size not in (640, 320):
    raise SystemExit("640 또는 320을 입력하세요.")

BASE = Path("/home/linux/stillsafe")
MODEL = BASE / f"models/v4_{size}/packaged/network.rpk"
CONF = 0.5
WARMUP = 10
COUNT = 100

imx500 = IMX500(str(MODEL))
picam2 = Picamera2(imx500.camera_num)
rows = []
valid = 0
wall_start = None
yy, xx = np.ogrid[:size, :size]

try:
    config = picam2.create_preview_configuration(
        main={"size": (640, 480), "format": "RGB888"},
        controls={"FrameRate": 30},
        buffer_count=4,
    )
    picam2.configure(config)
    full_sensor = (0, 0, 4056, 3040)
    imx500.set_inference_roi_abs(full_sensor)
    picam2.set_controls({"ScalerCrop": full_sensor})

    imx500.show_network_fw_progress_bar()
    picam2.start()
    print("카메라 시작", flush=True)
    print("카메라 앞에 손을 고정해 주세요.", flush=True)
    time.sleep(3)
    print("워밍업 10회 → 측정 100회 시작", flush=True)

    for _ in range(1500):
        if valid >= WARMUP and wall_start is None:
            wall_start = time.perf_counter()

        t0 = time.perf_counter()
        request = picam2.capture_request()

        try:
            t1 = time.perf_counter()
            metadata = request.get_metadata()
            outputs = imx500.get_outputs(metadata)

            if outputs is None:
                continue

            frame = request.make_array("main").copy()
            t2 = time.perf_counter()

            boxes, scores, classes, coeffs, proto = outputs
            keep = np.flatnonzero(
                (scores >= CONF)
                & (classes == 0)
                & np.isfinite(boxes).all(axis=1)
            )

            height, width = frame.shape[:2]
            union_mask = np.zeros((height, width), dtype=bool)
            proto_flat = proto.reshape(proto.shape[0], -1)

            for i in keep:
                logits = coeffs[i] @ proto_flat
                logits = logits.reshape(proto.shape[1:])
                logits = cv2.resize(logits, (size, size))

                x1, y1, x2, y2 = np.clip(boxes[i], 0, size)
                mask = (
                    (logits > 0)
                    & (xx >= x1) & (xx < x2)
                    & (yy >= y1) & (yy < y2)
                )
                mask = cv2.resize(
                    mask.astype(np.uint8), (width, height),
                    interpolation=cv2.INTER_NEAREST,
                )
                union_mask |= mask.astype(bool)

            t3 = time.perf_counter()
        finally:
            request.release()

        t4 = time.perf_counter()
        valid += 1
        if valid <= WARMUP:
            continue

        rows.append({
            "frame": len(rows) + 1,
            "receive_wait_ms": (t1 - t0) * 1000,
            "decode_copy_ms": (t2 - t1) * 1000,
            "mask_post_ms": (t3 - t2) * 1000,
            "loop_ms": (t4 - t0) * 1000,
            "hand_candidates": len(keep),
        })

        if len(rows) >= COUNT:
            break

    wall_end = time.perf_counter()
finally:
    picam2.close()

if not rows:
    raise SystemExit("측정할 추론 출력을 받지 못했습니다.")

result_dir = BASE / "benchmark_results"
result_dir.mkdir(parents=True, exist_ok=True)
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
csv_path = result_dir / f"v4_{size}_pipeline_{stamp}.csv"

with csv_path.open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)

print(f"\n=== V4 {size}: {len(rows)}개 프레임 ===")
for key, label in (
    ("receive_wait_ms", "프레임 수신 대기"),
    ("decode_copy_ms", "출력 해석 + 영상 복사"),
    ("mask_post_ms", "손 마스크 후처리"),
    ("loop_ms", "수신 대기 포함 루프"),
):
    values = np.array([row[key] for row in rows])
    print(
        f"{label}: 평균 {values.mean():.2f} ms / "
        f"P95 {np.percentile(values, 95):.2f} ms"
    )

elapsed = wall_end - wall_start
hands = np.array([row["hand_candidates"] for row in rows])
print(f"출력 포함 프레임 처리 FPS: {len(rows) / elapsed:.2f}")
print(f"평균 손 후보 수: {hands.mean():.2f}")
print("요청 카메라 FPS: 30")
print("CSV 저장:", csv_path)
