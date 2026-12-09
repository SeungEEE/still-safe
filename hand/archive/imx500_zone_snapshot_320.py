"""320×320 IMX500 출력과 고정 구역의 교차 결과를 이미지로 남기는 실험이다."""

from pathlib import Path
import time
import cv2
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500

folder = Path("/home/linux/stillsafe")
model = folder / "models/v4_320/packaged/network.rpk"
imx500 = IMX500(str(model))
picam2 = Picamera2(imx500.camera_num)

try:
    config = picam2.create_preview_configuration(
        main={"size": (640, 480), "format": "RGB888"},
        controls={"FrameRate": 30},
        buffer_count=4,
    )
    picam2.configure(config)

    # 영상과 추론 모두 전체 센서 영역을 사용
    full_sensor = (0, 0, 4056, 3040)
    imx500.set_inference_roi_abs(full_sensor)
    picam2.set_controls({"ScalerCrop": full_sensor})

    imx500.show_network_fw_progress_bar()
    picam2.start()
    print("준비 중 — 카메라 앞에 손을 고정해 주세요.", flush=True)
    time.sleep(3)

    for _ in range(120):
        request = picam2.capture_request()
        try:
            outputs = imx500.get_outputs(request.get_metadata())
            if outputs is not None:
                frame = request.make_array("main").copy()
                break
        finally:
            request.release()
    else:
        raise RuntimeError("추론 출력을 받지 못했습니다.")

    print("출력 크기:", [np.asarray(o).shape for o in outputs], flush=True)
    boxes, scores, classes, coefficients, prototypes = outputs
    keep = np.flatnonzero(
        (scores >= 0.5) & (classes == 0) & np.isfinite(boxes).all(axis=1)
    )
    print("신뢰도 0.5 이상 손 후보:", len(keep))

    result = frame.copy()
    height, width = frame.shape[:2]
    union_mask = np.zeros((height, width), dtype=bool)

    for i in keep:
        # 마스크 계수와 원형을 결합한 후 입력 크기로 확대
        logits = coefficients[i] @ prototypes.reshape(32, -1)
        logits = logits.reshape(prototypes.shape[1:])
        logits = cv2.resize(logits, (320, 320))

        x1, y1, x2, y2 = np.clip(boxes[i], 0, 320)
        yy, xx = np.ogrid[:320, :320]
        mask = (
            (logits > 0)
            & (xx >= x1) & (xx < x2)
            & (yy >= y1) & (yy < y2)
        )
        mask = cv2.resize(
            mask.astype(np.uint8), (width, height),
            interpolation=cv2.INTER_NEAREST,
        ).astype(bool)
        union_mask |= mask

        p1 = (int(x1 * width / 320), int(y1 * height / 320))
        p2 = (int(x2 * width / 320), int(y2 * height / 320))
        cv2.rectangle(result, p1, p2, (0, 255, 0), 2)
        cv2.putText(
            result, f"hand {scores[i]:.2f}", p1,
            cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1,
        )

    result[union_mask] = (
        result[union_mask] * 0.55 + np.array([0, 255, 0]) * 0.45
    ).astype(np.uint8)


    # 640×480 화면 기준 임시 구역
    warning = (107, 0, 533, 120)
    danger = (213, 0, 427, 60)

    def overlap_pixels(rect):
        x1, y1, x2, y2 = rect
        return int(np.count_nonzero(union_mask[y1:y2, x1:x2]))

    danger_pixels = overlap_pixels(danger)
    warning_pixels = overlap_pixels(warning)

    if danger_pixels > 0:
        zone = "inner"
    elif warning_pixels > 0:
        zone = "middle"
    elif union_mask.any():
        zone = "outer"
    else:
        zone = "none"

    for rect, color in (
        (warning, (0, 255, 255)),
        (danger, (0, 0, 255)),
    ):
        x1, y1, x2, y2 = rect
        cv2.rectangle(result, (x1, y1), (x2 - 1, y2 - 1), color, 2)

    cv2.putText(
        result, f"zone: {zone}", (10, height - 20),
        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2,
    )
    print(f"판정: {zone}")
    print(f"위험 구역 손 픽셀: {danger_pixels}")
    print(f"경고 구역 손 픽셀(위험 구역 포함): {warning_pixels}")

    for name, image in (
        ("v4_320_zones_original.jpg", frame),
        ("v4_320_zones_result.jpg", result),
        ("v4_320_zones_mask.png", union_mask.astype(np.uint8) * 255),
    ):
        path = folder / name
        if not cv2.imwrite(str(path), image):
            raise RuntimeError(f"저장 실패: {path}")
        print("저장:", path)
finally:
    picam2.close()
