import os
import cv2
import argparse
import time
import threading
import numpy as np
import onnxruntime as ort
import traceback

# --- common 폴더 넣기 ---
import pathlib
import sys

for parent in pathlib.Path(__file__).resolve().parents:
    if (parent / "common" / "mjpeg.py").exists():
        if str(parent) not in sys.path:
            sys.path.insert(0, str(parent))
        break

from common.mjpeg import start_mjpeg_server
# ---

from configs.config import (
    BASE_DIR,
    POSE_ONNX_PATH,
    FALL_ONNX_PATH,
    WINDOW_SIZE,
    NUM_FEATURES,
    IMG_SIZE,
    TARGET_FPS,
    MQTT_HOST,
    MQTT_PORT,
    TOPIC_FALL,
    TOPIC_STATUS,
    GPIO_FALL_PIN,
)
from core.preprocess import preprocess_frame, decode_all_people, extract_person_step
from core.multi_tracker import MultiPersonFallManager
from deploy.camera import init_camera, read_frame
from deploy.mqtt_client import FallMqttClient
from deploy.record_sample import draw_multi_hud, draw_control_hud


class FallGpioOutput:
    """Pi B GPIO17 출력 제어 (안전=HIGH, 5초 쓰러짐 확정=LOW). 비-라즈베리파이 환경에서는 자동 폴백."""

    def __init__(self, pin: int):
        self.pin = pin
        self.dev = None
        self.is_safe_high = False
        try:
            from gpiozero import DigitalOutputDevice
            self.dev = DigitalOutputDevice(pin, active_high=True, initial_value=False)
            print(f"[GPIO] GPIO{pin} 초기화 완료 (초기 LOW -> 탐지 시작 시 HIGH)")
        except Exception as e:
            print(f"[GPIO] 비활성 모드 (로컬 PC 테스트 환경): {e}")

    def set_safe(self, safe: bool):
        self.is_safe_high = bool(safe)
        if self.dev is not None:
            self.dev.value = 1 if self.is_safe_high else 0

    def close(self):
        if self.dev is not None:
            try:
                self.dev.value = 0
                self.dev.close()
            except Exception:
                pass


class FallDetectionSystem:
    def __init__(self, video_path=None, save_vis=None, save_fps=10.0):
        self.stop_event = threading.Event()
        self.frame_lock = threading.Lock()
        self.latest_frame = None
        self.latest_frame_ts = 0.0
        self.view_frame = None  # MJPEG 웹 송출용 HUD 프레임

        # 실시간 시각화 MP4 저장 설정
        self.save_vis_path = None
        self.save_fps = float(save_fps)
        self.writer = None
        self.saved_frames = 0

        if save_vis:
            output_dir = os.path.join(BASE_DIR, "output")
            if save_vis == "AUTO":
                ts_str = time.strftime("%Y%m%d_%H%M%S")
                self.save_vis_path = os.path.join(output_dir, f"live_{ts_str}_vis.mp4")
            elif os.path.isabs(save_vis):
                self.save_vis_path = save_vis
            else:
                self.save_vis_path = os.path.join(output_dir, save_vis)

            os.makedirs(os.path.dirname(os.path.abspath(self.save_vis_path)), exist_ok=True)
            print(f"[녹화] 실시간 시각화 저장 활성화 ({self.save_fps:.1f} FPS) -> {self.save_vis_path}")

        if video_path:
            self.video_path = (
                video_path if os.path.isabs(video_path) else os.path.join(BASE_DIR, "data", video_path)
            )
            self.cap = cv2.VideoCapture(self.video_path)
            if not self.cap.isOpened():
                raise RuntimeError(f"영상 파일을 열 수 없습니다: {self.video_path}")
            self.video_fps = self.cap.get(cv2.CAP_PROP_FPS) or float(TARGET_FPS)
            print(f"[모드] 테스트 영상 ({self.video_path}, {self.video_fps:.1f} FPS)")
        else:
            self.video_path = None
            self.picam2 = init_camera(640, 480)
            print("[모드] 실시간 카메라 (Picamera2 640x480)")

        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess_yolo = ort.InferenceSession(POSE_ONNX_PATH, so, providers=["CPUExecutionProvider"])
        self.sess_fall = ort.InferenceSession(FALL_ONNX_PATH, so, providers=["CPUExecutionProvider"])
        self.fall_in_name = self.sess_fall.get_inputs()[0].name
        self._warmup()

        self.gpio = FallGpioOutput(pin=GPIO_FALL_PIN)
        self.mqtt = FallMqttClient(
            host=MQTT_HOST,
            port=MQTT_PORT,
            topic=TOPIC_FALL,
            status_topic=TOPIC_STATUS,
        )
        self.multi_manager = MultiPersonFallManager(
            sess_fall=self.sess_fall,
            fall_in_name=self.fall_in_name,
            feature_fn=extract_person_step,
        )

    def _warmup(self):
        """ONNX 세션 초기화 및 예열"""
        dummy_yolo = np.zeros((1, 3, IMG_SIZE, IMG_SIZE), dtype=np.float32)
        dummy_fall = np.zeros((1, NUM_FEATURES, WINDOW_SIZE), dtype=np.float32)
        for _ in range(3):
            self.sess_yolo.run(None, {"images": dummy_yolo})
            self.sess_fall.run(None, {self.fall_in_name: dummy_fall})

    def _init_writer_if_needed(self, frame: np.ndarray):
        """첫 추론 프레임 해상도에 맞춰 H.264 MP4 라이터 초기화"""
        if self.save_vis_path is None or self.writer is not None:
            return
        import imageio_ffmpeg

        h, w = frame.shape[:2]
        self.writer = imageio_ffmpeg.write_frames(
            self.save_vis_path,
            size=(w, h),
            fps=self.save_fps,
            codec="libx264",
            pix_fmt_out="yuv420p",
        )
        self.writer.send(None)

    def _camera_worker(self):
        """카메라 또는 영상에서 최신 프레임 획득"""
        interval = (1.0 / self.video_fps) if self.video_path else 0.0

        try:
            while not self.stop_event.is_set():
                if self.video_path:
                    ok, frame = self.cap.read()
                    if not ok:
                        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        continue
                    with self.frame_lock:
                        self.latest_frame = frame
                        self.latest_frame_ts = time.time()
                    time.sleep(interval)
                else:
                    ok, frame = read_frame(self.picam2)
                    if ok and frame is not None:
                        with self.frame_lock:
                            self.latest_frame = frame
                            self.latest_frame_ts = time.time()
                    else:
                        time.sleep(0.005)
        except Exception:
            print("[에러] _camera_worker 스레드 종료")
            traceback.print_exc()

    def _inference_worker(self):
        """TARGET_FPS(10 FPS) 주기로 전처리 -> YOLO -> 다중 트래커(ARFDNetLite + 상태머신) -> GPIO & MQTT 전송"""
        target_interval = 1.0 / TARGET_FPS
        last_processed_ts = 0.0
        started_safe_high = False
        first_frame_ts = None

        try:
            while not self.stop_event.is_set():
                t0 = time.perf_counter()

                with self.frame_lock:
                    frame = self.latest_frame
                    frame_ts = self.latest_frame_ts

                if frame is None or frame_ts == last_processed_ts:
                    time.sleep(0.005)
                    continue

                last_processed_ts = frame_ts
                if first_frame_ts is None:
                    first_frame_ts = frame_ts

                # 탐지가 실제로 돌기 시작한 첫 프레임에 GPIO17을 안전(HIGH)으로 올림
                if not started_safe_high:
                    self.gpio.set_safe(True)
                    started_safe_high = True

                # 1. 전처리 -> YOLO Pose -> 전체 인원 복원
                _, ratio, (padl, padt), x = preprocess_frame(frame)
                raw_onnx = self.sess_yolo.run(None, {"images": x})[0]
                boxes, scores, kpts_all = decode_all_people(raw_onnx, padl, padt, ratio)

                # 2. 다중 인원 추적 + 각 인원별 ARFDNetLite & 상태머신 업데이트
                res = self.multi_manager.update(
                    boxes=boxes,
                    scores=scores,
                    kpts_all=kpts_all,
                    frame_shape=frame.shape[:2],
                    frame_ts=frame_ts,
                )

                # 3. 5초 쓰러짐 확정 판정 -> GPIO17(안전=HIGH, 위험=LOW) & MQTT 동기화
                self.gpio.set_safe(not res["fall_confirmed"])
                infer_ms = int((time.perf_counter() - t0) * 1000)

                self.mqtt.publish_frame(
                    people=res["people"],
                    lying=res["lying"],
                    lying_sec=res["lying_sec"],
                    fall_confirmed=res["fall_confirmed"],
                    conf=res["conf"],
                    infer_ms=infer_ms,
                    frame_ts=frame_ts,
                )

                # 4. 웹 MJPEG 스트리밍 및 녹화(--save-vis)용 HUD 프레임 생성
                self.view_frame = draw_control_hud(
                    frame=frame,
                    res=res,
                    boxes=boxes,
                    kpts_all=kpts_all,
                )

                # 4-2. 로컬 디버깅 녹화(--save-vis)가 켜진 경우에만 기존 상세 HUD 기록
                if self.save_vis_path is not None:
                    debug_frame = draw_multi_hud(
                        frame=frame,
                        res=res,
                        boxes=boxes,
                        kpts_all=kpts_all,
                        frame_idx=self.saved_frames,
                        sim_sec=frame_ts - first_frame_ts,
                        infer_ms=infer_ms,
                    )
                    self._init_writer_if_needed(frame)
                    self.writer.send(cv2.cvtColor(debug_frame, cv2.COLOR_BGR2RGB))
                self.saved_frames += 1

                track_summary = ", ".join(
                    f"ID{t.track_id}:{t.tracker.state}({t.lying_sec:.1f}s)"
                    for t in res["active_tracks"]
                )
                print(
                    f"[seq={self.mqtt.seq - 1}] people={res['people']} | "
                    f"lying={res['lying']} ({res['lying_sec']:.2f}s) | "
                    f"fall_gpio_low={res['fall_confirmed']} | {infer_ms}ms | [{track_summary}]"
                )

                elapsed = time.perf_counter() - t0
                if elapsed < target_interval:
                    time.sleep(target_interval - elapsed)

        except Exception:
            print("[에러] _inference_worker 스레드 종료")
            self.gpio.set_safe(False)
            traceback.print_exc()

    def run(self):
        t_cam = threading.Thread(target=self._camera_worker, daemon=True)
        t_inf = threading.Thread(target=self._inference_worker, daemon=True)
        t_cam.start()
        t_inf.start()

        # 포트 8000: 원본 카메라 영상 송출
        start_mjpeg_server(lambda: self.latest_frame, port=8000)
        # 포트 8001: 좌측 상단 SAFE / People 배너 + 박스·스켈레톤 HUD 영상 송출
        start_mjpeg_server(
            lambda: self.view_frame if self.view_frame is not None else self.latest_frame,
            port=8001,
        )

        print("=== Pi B (카메라 · 다중 추론 · GPIO17 · MQTT · MJPEG) 가동 시작 ===")

        try:
            while not self.stop_event.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\n종료 신호 수신, 자원 정리 중...")
        finally:
            self.stop_event.set()
            t_inf.join(timeout=2.0)
            if self.writer is not None:
                try:
                    self.writer.close()
                    print(f"[녹화 완료] 총 {self.saved_frames}프레임 저장됨 -> {self.save_vis_path}")
                except Exception as e:
                    print(f"[녹화 종료 오류] {e}")
            if self.video_path:
                self.cap.release()
            else:
                t_cam.join(timeout=0.2)
                try:
                    self.picam2.stop()
                except Exception:
                    pass
            self.gpio.close()
            self.mqtt.close()
            print("=== 안전 종료 완료 ===")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="StillSafe 실시간 다중 인원 낙상 감지 시스템 (Pi B)")
    parser.add_argument("-v", "--video", type=str, default=None, help="테스트용 영상 파일 경로 (미지정 시 실시간 카메라)")
    parser.add_argument(
        "--save-vis",
        nargs="?",
        const="AUTO",
        default=None,
        help="실시간 HUD 시각화 MP4 저장 (값 생략 시 output/live_YYYYMMDD_HHMMSS_vis.mp4 자동 생성)",
    )
    parser.add_argument(
        "--save-fps",
        type=float,
        default=10.0,
        help="저장 영상 재생 FPS (기본 10.0)",
    )
    args = parser.parse_args()

    app = FallDetectionSystem(
        video_path=args.video,
        save_vis=args.save_vis,
        save_fps=args.save_fps,
    )
    app.run()