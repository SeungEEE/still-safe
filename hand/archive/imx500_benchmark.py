"""IMX500의 320·640 모델에서 카메라 요청과 추론 출력 수신 속도를 비교하는 실험이다."""

import sys
import numpy as np
from picamera2 import Picamera2
from picamera2.devices import IMX500

resolution = sys.argv[1] if len(sys.argv) > 1 else "640"
if resolution not in ("640", "320"):
    raise SystemExit("해상도는 640 또는 320을 입력하세요.")

model = (
    f"/home/linux/stillsafe/models/"
    f"v4_{resolution}/packaged/network.rpk"
)

print(f"V4 {resolution} 모델 로드 중...", flush=True)
imx500 = IMX500(model)
picam2 = Picamera2(imx500.camera_num)
samples = []
warmup = 0

try:
    config = picam2.create_preview_configuration(
        main={"size": (640, 480)},
        controls={"FrameRate": 30},
        buffer_count=4,
    )
    picam2.configure(config)
    imx500.show_network_fw_progress_bar()
    picam2.start()
    print("워밍업 및 측정 시작", flush=True)

    for _ in range(1500):
        metadata = picam2.capture_metadata()
        kpi = imx500.get_kpi_info(metadata)

        if kpi is None or kpi[0] <= 0:
            continue

        if warmup < 10:
            warmup += 1
            continue

        samples.append(kpi)

        if len(samples) % 20 == 0:
            print(f"{len(samples)}/100 표본 수집", flush=True)

        if len(samples) == 100:
            break

    if not samples:
        raise RuntimeError(
            "KPI를 받지 못했습니다. "
            f"메타데이터 항목: {list(metadata.keys())}"
        )

    values = np.asarray(samples)
    print(f"\n=== V4 {resolution}: {len(samples)}개 표본 ===")
    for column, name in enumerate(("DNN 추론", "DSP 처리")):
        times = values[:, column]
        print(
            f"{name}: 평균 {times.mean():.2f} ms / "
            f"중앙값 {np.median(times):.2f} ms / "
            f"P95 {np.percentile(times, 95):.2f} ms"
        )
finally:
    picam2.close()
