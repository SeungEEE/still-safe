"""마운트를 9개 보정 각도로 이동하고 원본 MJPEG 이미지와 좌표 초안을 저장한다."""

import json
import time
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

from hand.camera_tilt import (
    Mount,
    publish_motion,
    CENTER_ANG,
    LIMITS,
)

# 원본 영상 스트림
STREAM_URL = "http://127.0.0.1:8000/stream.mjpg"

# 모터 안정화 시간
SETTLE_SEC = 2.0

# 지그재그 방식으로 이동
ANGLE_GRID = [
    (5, 150),
    (30, 150),
    (65, 150),

    (65, 135),
    (30, 135),
    (5, 135),

    (5, 120),
    (30, 120),
    (65, 120),
]
# 촬영마다 새로운 폴더 생성
SAVE_DIR = (
    Path(__file__).resolve().parents[1]
    / "calibration"
    / datetime.now().strftime("%Y%m%d_%H%M%S")
)


def capture_image() -> bytes:
    """원본 MJPEG 스트림에서 첫 번째 완성 JPEG의 바이트를 반환한다."""
    buffer = bytearray()
    deadline = time.monotonic() + 10

    with urlopen(STREAM_URL, timeout=5) as stream:
        while time.monotonic() < deadline:
            chunk = stream.read1(4096)

            if not chunk:
                break

            buffer.extend(chunk)

            start = buffer.find(b"\xff\xd8")

            if start >= 0:
                end = buffer.find(b"\xff\xd9", start + 2)

                if end >= 0:
                    return bytes(buffer[start:end + 2])

                if start > 0:
                    del buffer[:start]

            elif len(buffer) > 4096:
                del buffer[:-1]

            if len(buffer) > 8 * 1024 * 1024:
                raise RuntimeError("JPEG 데이터 크기 초과")

    raise RuntimeError("원본 이미지 수신 실패")


def main():
    """장비를 움직여 9개 자세의 원본 JPEG와 보정 초안 JSON을 저장한다."""
    # 각도 제한 확인
    for pan, tilt in ANGLE_GRID:
        if not LIMITS["pan"][0] <= pan <= LIMITS["pan"][1]:
            raise ValueError(f"좌우 제한 초과: {pan}")

        if not LIMITS["tilt"][0] <= tilt <= LIMITS["tilt"][1]:
            raise ValueError(f"위아래 제한 초과: {tilt}")

    SAVE_DIR.mkdir(parents=True, exist_ok=False)

    print("이미지 저장 경로:", SAVE_DIR)

    # 카메라 스트림 사전 확인
    capture_image()

    records = []
    mount = None

    try:
        publish_motion("moving")
        mount = Mount()

        for index, (pan, tilt) in enumerate(ANGLE_GRID, 1):

            print(
                f"[{index}/9] 이동: "
                f"좌우 {pan}°, 위아래 {tilt}°"
            )

            publish_motion("moving", mount)

            mount.center(
                target_angles={
                    "pan": float(pan),
                    "tilt": float(tilt),
                }
            )

            # 모터 안정화
            until = time.monotonic() + SETTLE_SEC

            while time.monotonic() < until:
                publish_motion("moving", mount)
                time.sleep(0.1)

            filename = f"p{pan:03d}_t{tilt:03d}.jpg"
            image = capture_image()

            (SAVE_DIR / filename).write_bytes(image)

            records.append({
                "pan": pan,
                "tilt": tilt,
                "image": filename,
                "inner": None,
                "middle": None,
            })

            # 중간 결과도 계속 저장
            (SAVE_DIR / "angle_zones.json").write_text(
                json.dumps(
                    records,
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            print(f"[저장 완료] {filename}")

        print("전체 촬영 완료!")

    finally:
        if mount is not None:
            try:
                print("기준 위치로 복귀")
                publish_motion("moving", mount)

                mount.center(
                    target_angles=CENTER_ANG
                )
            finally:
                publish_motion("unavailable", mount)

                for servo in mount.servo.values():
                    servo.detach()
        else:
            publish_motion("unavailable")


if __name__ == "__main__":
    main()
