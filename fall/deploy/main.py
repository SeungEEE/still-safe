"""
deploy/main.py
--------------
[역할]
Raspberry Pi 4 (Pi B: 메인 카메라 / Pi D: 보조 카메라) 공용 실시간 다중 인원 낙상 감지 엔트리포인트입니다.

[스레드 및 통신 구조]
1. `_camera_worker` 스레드    : Picamera2(640x480) 또는 테스트 영상에서 최신 프레임 지속 캡처 (`frame_lock` 보호)
2. `_inference_worker` 스레드 : 10 FPS 주기로 Stage 1(YOLO26n-pose INT8) -> Stage 2(LightweightSTGCN) ->
                                다중 트래커/상태 머신 추론 후 Pi D OR-융합, GPIO17 제어, MQTT 발행 수행
3. `SubCameraReceiver` 스레드 : (Pi B `main` 전용) 로컬 Mosquitto(127.0.0.1)에서 Pi D(`stillsafe/fall_sub`) 비동기 수신
4. `FallMqttClient` 스레드    : 중앙 관제(Pi C) 또는 Pi B로 매 프레임 JSON 발행 및 LWT(`online`/`offline`) 유지
5. MJPEG HTTP 서버 2종        : 포트 8000(원본 카메라 영상), 포트 8001(관제용 슬림 HUD 오버레이 영상) 송출
"""

import os
import json
import cv2
import argparse
import time
import threading
import numpy as np
import onnxruntime as ort
import traceback
import paho.mqtt.client as mqtt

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

SUB_TOPIC_FALL = "stillsafe/fall_sub"
SUB_TOPIC_STATUS = "stillsafe/status/fall_sub"
SUB_STALE_SEC = 1.5  # Pi D 메시지가 1.5초 이상 끊기면 무효화(오경보 고착 방지)


class SubCameraReceiver:
    """
    Pi B(`main`)에서 보조 카메라 Pi D(`sub`)의 추론 결과를 로컬 Mosquitto(127.0.0.1)로부터 비동기 수신하는 클래스.
    """

    def __init__(self, broker_host: str = "127.0.0.1", broker_port: int = 1883):
        self.lock = threading.Lock()
        self.last_rx_ts = 0.0
        self.state = {
            "lying": False,
            "lying_sec": 0.0,
            "fall_confirmed": False,
            "people": 0,
            "conf": 0.0,
        }
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pib_sub_receiver")
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        try:
            self.client.connect_async(broker_host, broker_port, keepalive=10)
            self.client.loop_start()
            print(f"[SUB-RX] Pi D 수신기 시작 ({broker_host}:{broker_port}, topic={SUB_TOPIC_FALL})")
        except Exception as e:
            print(f"[SUB-RX] Pi D 수신기 초기화 실패 (단독 모드로 계속 진행): {e}")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            client.subscribe(SUB_TOPIC_FALL, qos=0)
            print(f"[SUB-RX] 로컬 브로커 구독 완료: {SUB_TOPIC_FALL}")

    def _on_message(self, client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
            lying = bool(data.get("lying", False))
            lying_sec = float(data.get("lying_sec", 0.0))
            sig = data.get("signal") or {}
            fall_confirmed = bool(sig.get("fall", False) or (lying and lying_sec >= 5.0))
            with self.lock:
                self.state = {
                    "lying": lying,
                    "lying_sec": lying_sec,
                    "fall_confirmed": fall_confirmed,
                    "people": int(data.get("people", 0)),
                    "conf": float(data.get("conf", 0.0)),
                }
                self.last_rx_ts = time.time()
        except Exception:
            pass

    def get_valid_state(self):
        with self.lock:
            alive = (time.time() - self.last_rx_ts) <= SUB_STALE_SEC
            if not alive:
                return False, {
                    "lying": False,
                    "lying_sec": 0.0,
                    "fall_confirmed": False,
                    "people": 0,
                    "conf": 0.0,
                }
            return True, dict(self.state)

    def close(self):
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass


class FallGpioOutput:
    """
    Pi B GPIO17 하드웨어 인터록 출력 제어 클래스 (안전=HIGH, 5초 쓰러짐 확정/장애=LOW).
    """

    def __init__(self, pin: int, enabled: bool = True):
        self.pin = pin
        self.dev = None
        self.is_safe_high = False
        if not enabled:
            print("[GPIO] 보조 카메라(sub) 모드 -> GPIO 출력 비활성")
            return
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
    """
    카메라 캡처, 2-Stage ONNX 추론, 다중 인원 추적, Pi B/Pi D OR-융합, MQTT/GPIO 출력 및 MJPEG 스트리밍을
    통합 오케스트레이션하는 메인 시스템 클래스.
    """

    def __init__(
        self,
        role: str = "main",
        main_host: str = "192.168.20.21",
        video_path=None,
        save_vis=None,
        save_raw=None,
        save_fps=10.0,
    ):
        self.role = role
        self.stop_event = threading.Event()
        self.frame_lock = threading.Lock()
        self.latest_frame = None
        self.latest_frame_ts = 0.0
        self.view_frame = None

        self.save_vis_path = None
        self.writer = None
        self.saved_frames = 0

        self.save_raw_path = None
        self.raw_writer = None
        self.saved_raw_frames = 0

        self.save_fps = float(save_fps)

        if save_vis:
            output_dir = os.path.join(BASE_DIR, "output")
            if save_vis == "AUTO":
                ts_str = time.strftime("%Y%m%d_%H%M%S")
                self.save_vis_path = os.path.join(output_dir, f"live_{self.role}_{ts_str}_vis.mp4")
            elif os.path.isabs(save_vis):
                self.save_vis_path = save_vis
            else:
                self.save_vis_path = os.path.join(output_dir, save_vis)

            os.makedirs(os.path.dirname(os.path.abspath(self.save_vis_path)), exist_ok=True)
            print(f"[녹화] 실시간 시각화 저장 활성화 ({self.save_fps:.1f} FPS) -> {self.save_vis_path}")

        if save_raw is not None:
            output_dir = os.path.join(BASE_DIR, "output")
            if save_raw in ("", "AUTO"):
                ts_str = time.strftime("%Y%m%d_%H%M%S")
                self.save_raw_path = os.path.join(output_dir, f"live_{self.role}_{ts_str}_raw.mp4")
            elif os.path.isabs(save_raw):
                self.save_raw_path = save_raw
            else:
                self.save_raw_path = os.path.join(output_dir, save_raw)

            os.makedirs(os.path.dirname(os.path.abspath(self.save_raw_path)), exist_ok=True)
            print(f"[녹화-원본] 오버레이 없는 원본 저장 활성화 ({self.save_fps:.1f} FPS) -> {self.save_raw_path}")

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
            print(f"[모드] 실시간 카메라 (Picamera2 640x480) | role={self.role}")

        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess_yolo = ort.InferenceSession(POSE_ONNX_PATH, so, providers=["CPUExecutionProvider"])
        self.sess_fall = ort.InferenceSession(FALL_ONNX_PATH, so, providers=["CPUExecutionProvider"])
        self.fall_in_name = self.sess_fall.get_inputs()[0].name
        self._warmup()

        if self.role == "sub":
            self.gpio = FallGpioOutput(pin=GPIO_FALL_PIN, enabled=False)
            self.sub_rx = None
            self.mqtt = FallMqttClient(
                host=main_host,
                port=MQTT_PORT,
                topic=SUB_TOPIC_FALL,
                status_topic=SUB_TOPIC_STATUS,
            )
        else:
            self.gpio = FallGpioOutput(pin=GPIO_FALL_PIN, enabled=True)
            self.sub_rx = SubCameraReceiver(broker_host="127.0.0.1", broker_port=MQTT_PORT)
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
        dummy_yolo = np.zeros((1, 3, IMG_SIZE, IMG_SIZE), dtype=np.float32)
        dummy_fall = np.zeros((1, NUM_FEATURES, WINDOW_SIZE), dtype=np.float32)
        for _ in range(3):
            self.sess_yolo.run(None, {"images": dummy_yolo})
            self.sess_fall.run(None, {self.fall_in_name: dummy_fall})

    def _init_writer_if_needed(self, frame: np.ndarray):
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

    def _init_raw_writer_if_needed(self, frame: np.ndarray):
        if self.save_raw_path is None or self.raw_writer is not None:
            return
        import imageio_ffmpeg

        h, w = frame.shape[:2]
        self.raw_writer = imageio_ffmpeg.write_frames(
            self.save_raw_path,
            size=(w, h),
            fps=self.save_fps,
            codec="libx264",
            pix_fmt_out="yuv420p",
        )
        self.raw_writer.send(None)

    def _camera_worker(self):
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

                if not started_safe_high:
                    self.gpio.set_safe(True)
                    started_safe_high = True

                _, ratio, (padl, padt), x = preprocess_frame(frame)
                raw_onnx = self.sess_yolo.run(None, {"images": x})[0]
                boxes, scores, kpts_all = decode_all_people(raw_onnx, padl, padt, ratio)

                res = self.multi_manager.update(
                    boxes=boxes,
                    scores=scores,
                    kpts_all=kpts_all,
                    frame_shape=frame.shape[:2],
                    frame_ts=frame_ts,
                )

                sub_alive = False
                sub_state = None
                if self.role == "main" and self.sub_rx is not None:
                    sub_alive, sub_state = self.sub_rx.get_valid_state()

                if sub_alive and sub_state is not None:
                    final_people = res["people"]
                    final_lying = bool(res["lying"] or sub_state["lying"])
                    final_lying_sec = max(res["lying_sec"], sub_state["lying_sec"])
                    final_confirmed = bool(res["fall_confirmed"] or sub_state["fall_confirmed"])
                    final_conf = max(res["conf"], sub_state["conf"]) if final_lying else res["conf"]
                else:
                    final_people = res["people"]
                    final_lying = res["lying"]
                    final_lying_sec = res["lying_sec"]
                    final_confirmed = res["fall_confirmed"]
                    final_conf = res["conf"]

                merged_res = dict(res)
                merged_res["people"] = final_people
                merged_res["lying"] = final_lying
                merged_res["lying_sec"] = final_lying_sec
                merged_res["fall_confirmed"] = final_confirmed
                merged_res["conf"] = final_conf

                self.gpio.set_safe(not final_confirmed)
                infer_ms = int((time.perf_counter() - t0) * 1000)

                self.mqtt.publish_frame(
                    people=final_people,
                    lying=final_lying,
                    lying_sec=final_lying_sec,
                    fall_confirmed=final_confirmed,
                    conf=final_conf,
                    infer_ms=infer_ms,
                    frame_ts=frame_ts,
                )

                self.view_frame = draw_control_hud(
                    frame=frame,
                    res=merged_res,
                    boxes=boxes,
                    kpts_all=kpts_all,
                )

                if self.save_vis_path is not None:
                    debug_frame = draw_multi_hud(
                        frame=frame,
                        res=merged_res,
                        boxes=boxes,
                        kpts_all=kpts_all,
                        frame_idx=self.saved_frames,
                        sim_sec=frame_ts - first_frame_ts,
                        infer_ms=infer_ms,
                    )
                    self._init_writer_if_needed(frame)
                    self.writer.send(cv2.cvtColor(debug_frame, cv2.COLOR_BGR2RGB))
                self.saved_frames += 1

                if self.save_raw_path is not None:
                    self._init_raw_writer_if_needed(frame)
                    self.raw_writer.send(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    self.saved_raw_frames += 1

                track_summary = ", ".join(
                    f"ID{t.track_id}:{t.tracker.state}({t.lying_sec:.1f}s)"
                    for t in res["active_tracks"]
                )
                sub_tag = ""
                if self.role == "main":
                    if sub_alive and sub_state is not None:
                        sub_tag = f" | PiD=ON(lying={sub_state['lying']},{sub_state['lying_sec']:.1f}s)"
                    else:
                        sub_tag = " | PiD=OFF"

                print(
                    f"[{self.role.upper()} seq={self.mqtt.seq - 1}] people={final_people} | "
                    f"lying={final_lying} ({final_lying_sec:.2f}s) | "
                    f"fall_gpio_low={final_confirmed} | {infer_ms}ms | [{track_summary}]{sub_tag}"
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

        start_mjpeg_server(lambda: self.latest_frame, port=8000)
        start_mjpeg_server(
            lambda: self.view_frame if self.view_frame is not None else self.latest_frame,
            port=8001,
        )

        print(f"=== StillSafe Fall ({self.role.upper()}) 가동 시작 ===")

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
            if self.raw_writer is not None:
                try:
                    self.raw_writer.close()
                    print(f"[녹화-원본 완료] 총 {self.saved_raw_frames}프레임 저장됨 -> {self.save_raw_path}")
                except Exception as e:
                    print(f"[원본 녹화 종료 오류] {e}")
            if self.video_path:
                self.cap.release()
            else:
                t_cam.join(timeout=0.2)
                try:
                    self.picam2.stop()
                except Exception:
                    pass
            if self.sub_rx is not None:
                self.sub_rx.close()
            self.gpio.close()
            self.mqtt.close()
            print("=== 안전 종료 완료 ===")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="StillSafe 실시간 다중 인원 낙상 감지 시스템 (Pi B / Pi D 공용)")
    parser.add_argument(
        "--role",
        type=str,
        choices=["main", "sub"],
        default=os.getenv("FALL_ROLE", "main"),
        help="실행 역할: main=Pi B(종합 판단 + Pi A 송신), sub=Pi D(보조 카메라 -> Pi B 송신)",
    )
    parser.add_argument(
        "--main-host",
        type=str,
        default=os.getenv("MAIN_PI_HOST", "192.168.20.21"),
        help="sub 모드일 때 결과를 보낼 Pi B의 IP 주소 (기본 192.168.20.21)",
    )
    parser.add_argument("-v", "--video", type=str, default=None, help="테스트용 영상 파일 경로 (미지정 시 실시간 카메라)")
    parser.add_argument(
        "--save-vis",
        nargs="?",
        const="AUTO",
        default=None,
        help="실시간 HUD 시각화 MP4 저장",
    )
    parser.add_argument(
        "--save-raw",
        nargs="?",
        const="AUTO",
        default=None,
        help="HUD/박스/스켈레톤 없는 순수 원본 영상 MP4 저장",
    )
    parser.add_argument("--save-fps", type=float, default=10.0, help="저장 영상 재생 FPS (기본 10.0)")
    args = parser.parse_args()

    app = FallDetectionSystem(
        role=args.role,
        main_host=args.main_host,
        video_path=args.video,
        save_vis=args.save_vis,
        save_raw=args.save_raw,
        save_fps=args.save_fps,
    )
    app.run()