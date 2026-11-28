import os
import cv2
import argparse
import time
import threading
from collections import deque
import numpy as np
import onnxruntime as ort
import traceback

from configs.config import (
    BASE_DIR,
    POSE_ONNX_PATH,
    FALL_ONNX_PATH,
    WINDOW_SIZE,
    NUM_FEATURES,
    IMG_SIZE,
    TARGET_FPS,
    BROKER_IP,
    BROKER_PORT,
    BROKER_TOPIC,
)
from core.preprocess import preprocess_frame, postprocess_pose
from core.state_tracker import FallStateTracker
from deploy.camera import init_camera, read_frame
from deploy.mqtt_client import FallMqttClient


class FallDetectionSystem:
    def __init__(self, video_path=None):
        self.stop_event = threading.Event()
        self.frame_lock = threading.Lock()
        self.latest_frame = None
        self.latest_frame_ts = 0.0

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

        self.mqtt = FallMqttClient(host=BROKER_IP, port=BROKER_PORT, topic=BROKER_TOPIC)
        self.tracker = FallStateTracker()
        self.dq = deque(maxlen=WINDOW_SIZE)

    def _warmup(self):
        """ONNX 세션 초기화 및 예열"""
        dummy_yolo = np.zeros((1, 3, IMG_SIZE, IMG_SIZE), dtype=np.float32)
        dummy_fall = np.zeros((1, NUM_FEATURES, WINDOW_SIZE), dtype=np.float32)
        for _ in range(3):
            self.sess_yolo.run(None, {"images": dummy_yolo})
            self.sess_fall.run(None, {self.fall_in_name: dummy_fall})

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
        """TARGET_FPS(10 FPS) 주기로 전처리 -> YOLO -> ARFDNetLite -> 상태 추적 -> MQTT 전송"""
        target_interval = 1.0 / TARGET_FPS
        last_processed_ts = 0.0
        prev_head_y = None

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

                # 1. 전처리 -> YOLO Pose -> 38차원 피처 & 버퍼 누적
                _, ratio, (padl, padt), x = preprocess_frame(frame)
                raw_onnx = self.sess_yolo.run(None, {"images": x})[0]
                feature, people, pose_conf, geom, prev_head_y = postprocess_pose(
                    raw_onnx, padl, padt, ratio, self.dq, prev_head_y=prev_head_y
                )

                # 2. ARFDNetLite 3클래스 추론 (0: Normal, 1: Falling, 2: Fallen)
                pred_cls = 0
                if feature is not None:
                    r_onnx = self.sess_fall.run(None, {self.fall_in_name: feature})[0]
                    exp_logits = np.exp(r_onnx - np.max(r_onnx, axis=1, keepdims=True))
                    probs = exp_logits / np.sum(exp_logits, axis=1, keepdims=True)
                    pred_cls = int(np.argmax(probs, axis=1)[0])

                # 3. 3-State 상태 머신 업데이트
                is_lying, lying_sec, motion = self.tracker.update(pred_cls, geom, frame_ts)

                # 4. MQTT 전송
                infer_ms = int((time.perf_counter() - t0) * 1000)
                sig = {"fall": bool(pred_cls in (1, 2)), "state": self.tracker.state}

                self.mqtt.publish_frame(
                    people=people,
                    lying=is_lying,
                    lying_sec=lying_sec,
                    signal=sig,
                    conf=pose_conf,
                    infer_ms=infer_ms,
                )

                print(
                    f"[seq={self.mqtt.seq - 1}] state={self.tracker.state} | "
                    f"people={people} | lying={is_lying} ({lying_sec}s) | "
                    f"conf={pose_conf} | {infer_ms}ms"
                )

                elapsed = time.perf_counter() - t0
                if elapsed < target_interval:
                    time.sleep(target_interval - elapsed)

        except Exception:
            print("[에러] _inference_worker 스레드 종료")
            traceback.print_exc()

    def run(self):
        t_cam = threading.Thread(target=self._camera_worker, daemon=True)
        t_inf = threading.Thread(target=self._inference_worker, daemon=True)
        t_cam.start()
        t_inf.start()
        print("=== Pi B (카메라 · 추론 · MQTT) 가동 시작 ===")

        try:
            while not self.stop_event.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\n종료 신호 수신, 자원 정리 중...")
        finally:
            self.stop_event.set()
            t_inf.join(timeout=1.0)
            if self.video_path:
                self.cap.release()
            else:
                t_cam.join(timeout=0.2)
                try:
                    self.picam2.stop()
                except Exception:
                    pass
            self.mqtt.close()
            print("=== 안전 종료 완료 ===")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="StillSafe 실시간 낙상 감지 시스템")
    parser.add_argument("-v", "--video", type=str, default=None, help="테스트용 영상 파일 경로 (미지정 시 실시간 카메라)")
    args = parser.parse_args()

    app = FallDetectionSystem(video_path=args.video)
    app.run()