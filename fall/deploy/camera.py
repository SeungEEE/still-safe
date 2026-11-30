import cv2

try:
    from picamera2 import Picamera2
except ImportError:
    Picamera2 = None


def init_camera(width=640, height=480):
    if Picamera2 is None:
        raise RuntimeError("Picamera2는 라즈베리파이 OS에서만 지원됩니다. PC에서는 -v 옵션으로 영상 파일을 지정하세요.")
    picam2 = Picamera2()
    config = picam2.create_preview_configuration(
        main={"size": (width, height), "format": "RGB888"}
    )
    picam2.configure(config)
    picam2.start()
    return picam2


def read_frame(picam2):
    frame_rgb = picam2.capture_array()
    # frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
    return True, frame_rgb