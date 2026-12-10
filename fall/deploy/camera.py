"""
deploy/camera.py
----------------
[역할]
Raspberry Pi 4 환경에서 Picamera2 카메라 모듈(`IMX708` 광각 / `OV5647` 기본)을 자동 판별해
센서 크롭 없는 최적 해상도·상하좌우 반전(`vflip=1, hflip=1`)으로 초기화하고 프레임을 캡처합니다.
"""

import cv2
from libcamera import Transform

try:
    from picamera2 import Picamera2
except ImportError:
    Picamera2 = None


def init_camera(width=640, height=480):
    """
    연결된 Raspberry Pi 카메라 센서를 감지해 프리뷰 스트림을 구성·시작합니다.

    - 입력 (Input):
      * width  : int — OV5647(Pi B) 출력 너비 (기본 640)
      * height : int — OV5647(Pi B) 출력 높이 (기본 480)
    - 처리 역할:
      * `imx708`(Camera Module 3, Pi D): 16:9 전체 센서(`2304x1296`) -> `640x360` 광각 크롭 방지
      * 그 외(`ov5647`, Pi B): 4:3 전체 센서 -> `(width, height)` 구성
      * 천장·거치 방향 보정을 위해 `Transform(vflip=1, hflip=1)` 공통 적용
    - 출력 (Output): `Picamera2` — 시작 완료된 카메라 인스턴스
    """
    if Picamera2 is None:
        raise RuntimeError("Picamera2는 라즈베리파이 OS에서만 지원됩니다. PC에서는 -v 옵션으로 영상 파일을 지정하세요.")
    
    picam2 = Picamera2()
    model = picam2.camera_properties.get("Model", "")

    if "imx708" in model:
        # Camera Module 3 (Pi D): 16:9 전체 광각 센서 영역(2304x1296) 사용 -> 크롭 방지
        config = picam2.create_preview_configuration(
            main={"size": (640, 360), "format": "RGB888"},
            sensor={"output_size": (2304, 1296), "bit_depth": 10},
            transform=Transform(vflip=1, hflip=1),
        )
    else:
        # Camera Rev 1.3 ov5647 (Pi B): 4:3 전체 센서 영역(640x480) 사용
        config = picam2.create_preview_configuration(
            main={"size": (width, height), "format": "RGB888"},
            transform=Transform(vflip=1, hflip=1),
        )
    
    picam2.configure(config)
    picam2.start()
    print(f"[CAMERA] Model={model} | Sensor={picam2.camera_configuration().get('sensor')}")
    return picam2


def read_frame(picam2):
    """
    실행 중인 `Picamera2` 인스턴스에서 최신 프레임 1장을 캡처해 `(성공여부, 프레임)` 튜플로 반환합니다.

    - 입력 (Input): picam2 (`Picamera2`) — `init_camera()`로 초기화된 카메라 객체
    - 처리 역할: `cv2.VideoCapture.read()`와 동일한 `(ok, frame)` 반환 인터페이스로 호환 래핑
    - 출력 (Output): `(True, frame_rgb: np.ndarray)`
    """
    frame_rgb = picam2.capture_array()
    return True, frame_rgb