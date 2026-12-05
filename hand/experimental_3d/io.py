"""Configuration I/O and a latest-frame reader for the existing JPEG stream."""
import json
from pathlib import Path
import threading
import time
from urllib.request import urlopen

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, data):
    Path(path).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def read_image(path):
    frame = cv2.imread(str(path))
    if frame is None:
        raise ValueError(f"cannot read image {path}")
    return frame


def check_size(frame, camera):
    if tuple(camera["image_size"]) != frame.shape[1::-1]:
        raise ValueError("input size differs from calibration; use its exact delivery crop and resolution")


class LatestStream:
    def __init__(self, url):
        self.url = url
        self.latest = None
        self.error = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        try:
            with urlopen(self.url, timeout=3) as response:
                buffer = bytearray()
                while not self.stop.is_set():
                    chunk = response.read1(16384)
                    if not chunk:
                        raise ValueError("MJPEG ended")
                    buffer.extend(chunk)
                    while (start := buffer.find(b"\xff\xd8")) >= 0:
                        end = buffer.find(b"\xff\xd9", start + 2)
                        if end < 0:
                            break
                        jpeg = bytes(buffer[start:end+2])
                        del buffer[:end+2]
                        received_at = time.monotonic()
                        frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
                        if frame is not None:
                            self.latest = received_at, frame
                    if len(buffer) > 4 * 1024 * 1024:
                        raise ValueError("MJPEG JPEG boundary missing")
        except (OSError, ValueError, cv2.error) as error:
            self.error = str(error)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=3.5)
