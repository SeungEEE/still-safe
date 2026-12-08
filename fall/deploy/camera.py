import cv2
from libcamera import Transform

try:
    from picamera2 import Picamera2
except ImportError:
    Picamera2 = None


def init_camera(width=640, height=480):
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
    frame_rgb = picam2.capture_array()
    return True, frame_rgb