"""320×320 IMX500 모델과 고정 사각형으로 실시간 구역 교차를 확인한 실험이다."""

import time
import cv2
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500

MODEL = "/home/linux/stillsafe/models/v4_320/packaged/network.rpk"
SIZE = 320
CONF = 0.5
WARNING = (107, 0, 533, 120)
DANGER = (213, 0, 427, 60)

LABELS = {
    "none": "손 미검출",
    "outer": "구역 밖",
    "middle": "경고",
    "inner": "위험",
}

imx500 = IMX500(MODEL)
picam2 = Picamera2(imx500.camera_num)
yy, xx = np.ogrid[:SIZE, :SIZE]


def overlap_pixels(mask, rect):
    """슬라이스 범위가 x1, y1, x2, y2인 사각형의 손 픽셀 수를 반환한다."""
    x1, y1, x2, y2 = rect
    return int(np.count_nonzero(mask[y1:y2, x1:x2]))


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
    print("준비 중 — 3초 후 시작합니다.", flush=True)
    time.sleep(3)

    deadline = time.monotonic() + 60
    previous = None
    last_print = 0.0
    last_missing_print = 0.0
    first_output = True
    processed = 0

    print("60초 동안 판정합니다. 중단: Ctrl+C", flush=True)

    while time.monotonic() < deadline:
        request = picam2.capture_request()
        try:
            outputs = imx500.get_outputs(request.get_metadata())
            if outputs is None:
                now = time.monotonic()
                if now - last_missing_print >= 1:
                    print("추론 출력 없음 — 판정 보류", flush=True)
                    last_missing_print = now
                continue
            frame = request.make_array("main").copy()
        finally:
            request.release()

        if first_output:
            print("출력 크기:", [np.asarray(o).shape for o in outputs],
                  flush=True)
            first_output = False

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
            logits = cv2.resize(logits, (SIZE, SIZE))

            x1, y1, x2, y2 = np.clip(boxes[i], 0, SIZE)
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

        danger_pixels = overlap_pixels(union_mask, DANGER)
        warning_pixels = overlap_pixels(union_mask, WARNING)

        if danger_pixels > 0:
            zone = "inner"
        elif warning_pixels > 0:
            zone = "middle"
        elif union_mask.any():
            zone = "outer"
        else:
            zone = "none"

        processed += 1
        now = time.monotonic()
        if zone != previous or now - last_print >= 1:
            print(
                f"판정={LABELS[zone]} ({zone}) | "
                f"손 후보={len(keep)} | "
                f"위험 픽셀={danger_pixels} | "
                f"경고 픽셀={warning_pixels}",
                flush=True,
            )
            previous = zone
            last_print = now

except KeyboardInterrupt:
    print("\n사용자가 중단했습니다.", flush=True)
finally:
    picam2.close()

print("연속 판정 종료", flush=True)
