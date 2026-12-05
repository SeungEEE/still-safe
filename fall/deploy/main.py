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

    - 입력 (MQTT 구독): `stillsafe/fall_sub` 토픽의 JSON 페이로드 (`lying`, `lying_sec`, `signal.fall`, `people`, `conf`)
    - 처리 역할: paho-mqtt 백그라운드 네트워크 스레드에서 최신 Pi D 상태를 `self.lock`으로 안전하게 갱신하고,
                 1.5초(`SUB_STALE_SEC`) 이상 메시지가 끊기면 자동 무효화합니다.
    - 출력 (`get_valid_state()`): `(alive: bool, state: dict)`
    """

    def __init__(self, broker_host: str = "127.0.0.1", broker_port: int = 1883):
        """
        로컬 Mosquitto 브로커에 비동기 연결을 시작하고 수신 상태 캐시를 초기화합니다.

        - 입력 (Input): broker_host (str, 기본 "127.0.0.1"), broker_port (int, 기본 1883)
        - 처리 역할: 스레드 락·초기 상태 생성 후 `connect_async` + `loop_start` 기동 (실패 시 단독 모드 폴백)
        - 출력 (Output): None
        """
        # [스레드 락 설계] paho-mqtt 네트워크 콜백 스레드(_on_message)와 추론 스레드(get_valid_state) 간
        # self.state 및 self.last_rx_ts 동시 접근으로 인한 부분 갱신(torn read) 버그를 방어합니다.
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
            # connect_async 사용 이유: 브로커 미기동/재시작 시에도 메인 추론 부팅이 블로킹되지 않도록 비동기 연결
            self.client.connect_async(broker_host, broker_port, keepalive=10)
            self.client.loop_start()
            print(f"[SUB-RX] Pi D 수신기 시작 ({broker_host}:{broker_port}, topic={SUB_TOPIC_FALL})")
        except Exception as e:
            print(f"[SUB-RX] Pi D 수신기 초기화 실패 (단독 모드로 계속 진행): {e}")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        """
        MQTT 브로커 연결 완료 콜백 — `stillsafe/fall_sub` 토픽 구독을 등록합니다.

        - 입력 (Input): paho-mqtt v2 `on_connect` 콜백 인자 (`reason_code == 0`이면 정상 연결)
        - 처리 역할: 연결 성공(재연결 포함) 시마다 보조 카메라 토픽 재구독 (QoS=0)
        - 출력 (Output): None
        """
        if reason_code == 0:
            client.subscribe(SUB_TOPIC_FALL, qos=0)
            print(f"[SUB-RX] 로컬 브로커 구독 완료: {SUB_TOPIC_FALL}")

    def _on_message(self, client, userdata, msg):
        """
        Pi D가 발행한 JSON 페이로드를 파싱해 최신 보조 카메라 상태를 갱신합니다.

        - 입력 (Input): paho-mqtt `MQTTMessage` (`msg.payload`: UTF-8 JSON bytes)
        - 처리 역할: JSON 역직렬화 및 `fall_confirmed` 계산 후 `self.lock` 구간에서 상태·수신 시각 원자적 갱신
        - 출력 (Output): None (잘못된 JSON 패킷은 예외 무시로 수신 스레드 크래시 방지)
        """
        try:
            data = json.loads(msg.payload.decode("utf-8"))
            lying = bool(data.get("lying", False))
            lying_sec = float(data.get("lying_sec", 0.0))
            sig = data.get("signal") or {}
            # signal.fall 누락 패킷에도 대비해 lying & lying_sec >= 5.0 이중 조건으로 확정 여부 보강
            fall_confirmed = bool(sig.get("fall", False) or (lying and lying_sec >= 5.0))
            # [임계 구역] state 딕셔너리와 last_rx_ts를 원자적으로 함께 교체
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
        """
        최근 1.5초(`SUB_STALE_SEC`) 이내 수신된 유효 Pi D 상태를 스레드 안전하게 조회합니다.

        - 입력 (Input): 없음
        - 처리 역할: 수신 경과 시간이 1.5초를 초과하면 연결 끊김(stale)으로 판단해 안전한 초기 상태를 반환하고,
                     유효하면 상태 딕셔너리의 복사본을 반환합니다.
        - 출력 (Output): `(alive: bool, state: dict)`
        - [방어 버그] Pi D가 `fall_confirmed=True`를 보낸 직후 전원이 꺼지거나 네트워크가 단절되었을 때,
          과거 상태가 영구 고착되어 Pi B 경보가 영원히 꺼지지 않는 버그를 1.5초 타임아웃으로 방어합니다.
        """
        # [임계 구역] 조회 도중 _on_message가 self.state를 교체해도 안전하도록 락 내부에서 dict 복사본 생성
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
        """
        MQTT 수신 루프를 중지하고 브로커 연결을 정상 해제합니다.

        - 입력 (Input): 없음
        - 처리 역할: `loop_stop()` 및 `disconnect()` 호출 (예외 발생 시에도 안전 종료)
        - 출력 (Output): None
        """
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass


class FallGpioOutput:
    """
    Pi B GPIO17 하드웨어 인터록 출력 제어 클래스 (안전=HIGH, 5초 쓰러짐 확정/장애=LOW).

    - 입력 (Input): `pin` (int, 기본 17), `enabled` (bool — `sub` 모드에서는 False)
    - 처리 역할: `gpiozero.DigitalOutputDevice`로 물리 핀 제어 (비-라즈베리파이 PC 환경에서는 자동 비활성)
    - 출력 (Output): 물리 GPIO 핀 전압 (1=3.3V SAFE, 0=0V DANGER/OFFLINE)

    [Fail-Safe 설계 의도]
    초기값(`initial_value=False`, LOW)으로 시작하고 실제 첫 카메라 프레임이 추론되기 전까지 LOW를 유지하며,
    종료·예외 시에도 LOW로 내립니다. 단선·전원 꺼짐·프로세스 크래시 시 자동으로 위험(LOW) 신호가 전달됩니다.
    """

    def __init__(self, pin: int, enabled: bool = True):
        """
        GPIO 핀을 Fail-Safe 초기 상태(LOW)로 초기화합니다.

        - 입력 (Input): pin (int, BCM 핀 번호), enabled (bool — 출력 활성화 여부)
        - 처리 역할: enabled=True이고 라즈베리파이 환경이면 DigitalOutputDevice 생성, 그 외엔 소프트웨어 상태만 유지
        - 출력 (Output): None
        """
        self.pin = pin
        self.dev = None
        self.is_safe_high = False
        if not enabled:
            print("[GPIO] 보조 카메라(sub) 모드 -> GPIO 출력 비활성")
            return
        try:
            from gpiozero import DigitalOutputDevice
            # initial_value=False: 부팅·모델 로딩 완료 전까지는 위험(LOW) 상태 유지 (Fail-Safe)
            self.dev = DigitalOutputDevice(pin, active_high=True, initial_value=False)
            print(f"[GPIO] GPIO{pin} 초기화 완료 (초기 LOW -> 탐지 시작 시 HIGH)")
        except Exception as e:
            print(f"[GPIO] 비활성 모드 (로컬 PC 테스트 환경): {e}")

    def set_safe(self, safe: bool):
        """
        안전 여부에 따라 GPIO 출력 레벨을 HIGH(안전) 또는 LOW(위험)로 전환합니다.

        - 입력 (Input): safe (bool — True면 안전 HIGH, False면 쓰러짐 확정/장애 LOW)
        - 처리 역할: 내부 플래그 및 물리 GPIO 핀 출력 갱신
        - 출력 (Output): None
        """
        self.is_safe_high = bool(safe)
        if self.dev is not None:
            self.dev.value = 1 if self.is_safe_high else 0

    def close(self):
        """
        시스템 종료 시 GPIO 핀을 Fail-Safe LOW(0)로 내리고 하드웨어 핸들을 해제합니다.

        - 입력 (Input): 없음
        - 처리 역할: 핀 출력 0 설정 후 디바이스 close
        - 출력 (Output): None
        """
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

    - 입력 (CLI / 생성자): `role` ("main" | "sub"), `main_host`, `video_path`, `save_vis`, `save_fps`
    - 처리 역할: 백그라운드 캡처/추론 스레드 및 MJPEG 서버(8000/8001)를 기동하고 10 FPS 실시간 감시 수행
    - 출력 (외부 인터페이스): MQTT JSON (`stillsafe/fall` 또는 `stillsafe/fall_sub`), GPIO17, MJPEG HTTP 스트림, 선택적 MP4 녹화
    """

    def __init__(
        self,
        role: str = "main",
        main_host: str = "192.168.20.21",
        video_path=None,
        save_vis=None,
        save_fps=10.0,
    ):
        """
        실행 역할(`main`/`sub`), 영상 소스, ONNX Runtime 세션, 통신 클라이언트, 다중 트래커를 초기화합니다.

        - 입력 (Input):
          * role       : str — `"main"`(Pi B: 자체 추론 + Pi D OR-융합 + Pi C 송신 + GPIO17) 또는 `"sub"`(Pi D: 추론 후 Pi B 송신)
          * main_host  : str — `sub` 모드일 때 접속할 Pi B 로컬 Mosquitto 브로커 IP
          * video_path : str | None — 지정 시 테스트 영상 파일 재생, None이면 실시간 Picamera2(640x480) 사용
          * save_vis   : str | None — `"AUTO"` 또는 파일명 지정 시 디버그 HUD MP4 녹화 활성화
          * save_fps   : float — 녹화 MP4 출력 FPS (기본 10.0)
        - 처리 역할: ONNX 세션 로딩·워밍업, 역할별 MQTT/GPIO/SubCameraReceiver 구성, `MultiPersonFallManager` 생성
        - 출력 (Output): None
        """
        self.role = role  # "main" (Pi B: 종합 + Pi C/중앙 관제 송신) | "sub" (Pi D: 추론 후 Pi B로 송신)
        self.stop_event = threading.Event()
        # [스레드 락 설계] _camera_worker(생산자)와 _inference_worker(소비자) 간 latest_frame / latest_frame_ts 동기화
        # - 큐(Queue) 대신 단일 최신 슬롯을 덮어쓰는 Drop-Oldest 정책을 써서, 추론이 순간 밀려도
        #   오래된 프레임이 큐에 쌓여 실시간 지연(lag)이 누적되는 버그를 원천 차단합니다.
        self.frame_lock = threading.Lock()
        self.latest_frame = None
        self.latest_frame_ts = 0.0
        self.view_frame = None

        self.save_vis_path = None
        self.save_fps = float(save_fps)
        self.writer = None
        self.saved_frames = 0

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

        # [ONNX Runtime 최적화 설계]
        # - intra_op_num_threads=2: Raspberry Pi 4 실측 벤치마크에서 4스레드는 카메라/MJPEG/OS와 CPU 경합으로
        #   p95 지연이 악화되고, 2스레드가 가장 안정적인 10 FPS(p95 < 100ms)를 달성해 고정했습니다.
        # - ORT_ENABLE_ALL: 그래프 로딩 시 Conv+BN Folding 등 정적 최적화를 일괄 적용합니다.
        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess_yolo = ort.InferenceSession(POSE_ONNX_PATH, so, providers=["CPUExecutionProvider"])
        self.sess_fall = ort.InferenceSession(FALL_ONNX_PATH, so, providers=["CPUExecutionProvider"])
        self.fall_in_name = self.sess_fall.get_inputs()[0].name
        self._warmup()

        if self.role == "sub":
            # Pi D: GPIO는 비활성화하고, Pi B(main_host)의 로컬 Mosquitto 브로커로 보조 토픽 발행
            self.gpio = FallGpioOutput(pin=GPIO_FALL_PIN, enabled=False)
            self.sub_rx = None
            self.mqtt = FallMqttClient(
                host=main_host,
                port=MQTT_PORT,
                topic=SUB_TOPIC_FALL,
                status_topic=SUB_TOPIC_STATUS,
            )
        else:
            # Pi B: Pi D 결과를 127.0.0.1에서 수신하고, OR 종합 결과를 중앙 관제(MQTT_HOST)로 발행 + GPIO17 제어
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
        """
        Stage 1/2 ONNX 세션에 더미 텐서를 3회 사전 추론하여 초기 지연 스파이크를 제거합니다.

        - 입력 (Input): 내부 생성 더미 텐서 — YOLO `(1, 3, 320, 320)`, ST-GCN `(1, 38, 20)` float32
        - 처리 역할: ONNX Runtime 메모리 아레나 사전 할당 및 CPU 커널 캐시 워밍업
        - 출력 (Output): None
        """
        dummy_yolo = np.zeros((1, 3, IMG_SIZE, IMG_SIZE), dtype=np.float32)
        dummy_fall = np.zeros((1, NUM_FEATURES, WINDOW_SIZE), dtype=np.float32)
        for _ in range(3):
            self.sess_yolo.run(None, {"images": dummy_yolo})
            self.sess_fall.run(None, {self.fall_in_name: dummy_fall})

    def _init_writer_if_needed(self, frame: np.ndarray):
        """
        시각화 녹화(`--save-vis`) 활성화 시 첫 프레임 해상도에 맞춰 H.264 MP4 인코더를 지연 초기화합니다.

        - 입력 (Input): frame (np.ndarray, shape (H, W, 3)) — 첫 번째 처리 프레임
        - 처리 역할: `imageio_ffmpeg.write_frames` 제너레이터(libx264, yuv420p) 생성 및 프라이밍(`send(None)`)
        - 출력 (Output): None (`self.writer` 초기화)
        """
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
        """
        [생산자 스레드] 카메라(Picamera2) 또는 테스트 영상에서 프레임을 읽어 `self.latest_frame`을 갱신합니다.

        - 입력 (Input): `self.cap` (OpenCV VideoCapture) 또는 `self.picam2` (Picamera2)
        - 처리 역할: `stop_event`가 설정될 때까지 루프를 돌며 `self.frame_lock` 구간에서 최신 프레임과 시각을 덮어씁니다.
        - 출력 (Output): 공유 변수 `self.latest_frame` (H, W, 3), `self.latest_frame_ts` (float) 갱신
        """
        interval = (1.0 / self.video_fps) if self.video_path else 0.0
        try:
            while not self.stop_event.is_set():
                if self.video_path:
                    ok, frame = self.cap.read()
                    if not ok:
                        # 테스트 영상 끝 도달 시 처음 프레임(0)으로 되감아 무한 시뮬레이션 반복
                        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        continue
                    # [스레드 락 구간] 프레임 참조와 타임스탬프를 원자적으로 함께 교체
                    with self.frame_lock:
                        self.latest_frame = frame
                        self.latest_frame_ts = time.time()
                    time.sleep(interval)
                else:
                    ok, frame = read_frame(self.picam2)
                    if ok and frame is not None:
                        # [스레드 락 구간] 최신 카메라 프레임 덮어쓰기 (Drop-Oldest 정책으로 실시간 지연 방지)
                        with self.frame_lock:
                            self.latest_frame = frame
                            self.latest_frame_ts = time.time()
                    else:
                        time.sleep(0.005)
        except Exception:
            print("[에러] _camera_worker 스레드 종료")
            traceback.print_exc()

    def _inference_worker(self):
        """
        [소비자/추론 스레드] 10 FPS(100ms 주기)로 2-Stage 추론·다중 추적·Pi D OR-융합·GPIO/MQTT/HUD 갱신을 수행합니다.

        - 입력 (Input): `self.frame_lock`을 통해 획득한 최신 `frame` (H, W, 3) 및 `frame_ts`
        - 처리 역할:
          1) 전처리 `(H,W,3) -> (1,3,320,320)` -> Stage 1 YOLO `(1,56,2100)` -> 원본 좌표 복원
          2) `MultiPersonFallManager.update()`로 다중 인원 추적 + Stage 2 ST-GCN `(1,38,20) -> (1,3)` + 상태 머신
          3) (`main` 모드) Pi D 보조 카메라 상태와 OR 종합 판정
          4) GPIO17(안전 HIGH / 확정 LOW) 제어 및 MQTT JSON 발행
          5) 관제용 HUD(`self.view_frame`) 및 선택적 디버그 MP4 녹화 갱신
        - 출력 (Output): GPIO 출력, MQTT 발행, `self.view_frame` 갱신
        """
        target_interval = 1.0 / TARGET_FPS
        last_processed_ts = 0.0
        started_safe_high = False
        first_frame_ts = None

        try:
            while not self.stop_event.is_set():
                t0 = time.perf_counter()

                # [스레드 락 구간] 프레임 참조와 캡처 시각만 빠르게 복사하고 즉시 락 해제 (카메라 캡처 블로킹 최소화)
                with self.frame_lock:
                    frame = self.latest_frame
                    frame_ts = self.latest_frame_ts

                # [중복 프레임 방어] 아직 새 프레임이 도착하지 않았으면 5ms 대기 후 재확인
                # - 동일 프레임을 2번 추론하면 상태 머신의 연속 카운터와 lying_sec이 왜곡되는 버그를 방지합니다.
                if frame is None or frame_ts == last_processed_ts:
                    time.sleep(0.005)
                    continue

                last_processed_ts = frame_ts
                if first_frame_ts is None:
                    first_frame_ts = frame_ts

                # [Fail-Safe 기동 완료 신호] 실제 첫 프레임 수신·처리 시점에 GPIO17을 초기 LOW에서 안전 HIGH로 전환
                if not started_safe_high:
                    self.gpio.set_safe(True)
                    started_safe_high = True

                # 1. 전처리 -> YOLO Pose -> 전체 인원 복원
                # 텐서 차원 변화: frame (480, 640, 3) -> x (1, 3, 320, 320) -> raw_onnx (1, 56, 2100)
                # -> boxes (M, 4), scores (M,), kpts_all (M, 17, 3)
                _, ratio, (padl, padt), x = preprocess_frame(frame)
                raw_onnx = self.sess_yolo.run(None, {"images": x})[0]
                boxes, scores, kpts_all = decode_all_people(raw_onnx, padl, padt, ratio)

                # 2. 현재 카메라 다중 인원 추적 및 판정 (내부에서 38D 피처 -> (1, 38, 20) -> ST-GCN -> 상태 머신 수행)
                res = self.multi_manager.update(
                    boxes=boxes,
                    scores=scores,
                    kpts_all=kpts_all,
                    frame_shape=frame.shape[:2],
                    frame_ts=frame_ts,
                )

                # 3. main(Pi B) 모드일 경우 Pi D(sub) 결과와 OR 종합 판정
                # [다중 시점 융합 설계 의도]
                # - 정면 엎드림이나 장애물 가림으로 한 카메라가 놓쳐도, 직교 배치된 보조 카메라(Pi D)가
                #   포착하면 즉시 경보를 올리기 위해 `lying`/`fall_confirmed`는 논리 OR, `lying_sec`은 최댓값(max)을 취합니다.
                # - 반면 `people`은 동일 작업 구역을 두 카메라가 중복 촬영하므로 메인 카메라(Pi B) 값만 사용해 2배 중복 카운트를 방지합니다.
                sub_alive = False
                sub_state = None
                if self.role == "main" and self.sub_rx is not None:
                    sub_alive, sub_state = self.sub_rx.get_valid_state()

                if sub_alive and sub_state is not None:
                    final_people = res["people"]  # 동일 구역 중복 카운트 방지(메인 카메라 기준)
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

                # HUD 표시용 dict에도 종합 결과 반영
                merged_res = dict(res)
                merged_res["people"] = final_people
                merged_res["lying"] = final_lying
                merged_res["lying_sec"] = final_lying_sec
                merged_res["fall_confirmed"] = final_confirmed
                merged_res["conf"] = final_conf

                # 4. GPIO17(안전=HIGH, 5초 쓰러짐 확정=LOW) & MQTT 매 프레임 JSON 발행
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

                # 5. MJPEG(포트 8001 관제 HUD) & 선택적 디버그 MP4 녹화 갱신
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

                # 10 FPS(100ms) 주기 페이싱: 추론이 100ms보다 빨리 끝났을 때만 잔여 시간 대기해 CPU 발열 억제
                elapsed = time.perf_counter() - t0
                if elapsed < target_interval:
                    time.sleep(target_interval - elapsed)

        except Exception:
            print("[에러] _inference_worker 스레드 종료")
            # [Fail-Safe 예외 방어] 추론 스레드 비정상 종료 시 즉시 GPIO17을 LOW(위험)로 전환
            self.gpio.set_safe(False)
            traceback.print_exc()

    def run(self):
        """
        카메라/추론 워커 스레드와 이중 MJPEG HTTP 서버(8000/8001)를 기동하고 종료 시 자원을 안전하게 정리합니다.

        - 입력 (Input): 없음 (Ctrl+C `KeyboardInterrupt` 수신 시 종료 절차 진입)
        - 처리 역할:
          * 데몬 스레드 2개(`_camera_worker`, `_inference_worker`) 시작
          * MJPEG 서버 기동: 포트 8000(원본 `latest_frame`), 포트 8001(관제 HUD `view_frame`, 미생성 시 원본 폴백)
          * `finally` 블록에서 스레드·MP4 인코더·카메라·SubCameraReceiver·GPIO·MQTT 순차 안전 종료
        - 출력 (Output): None
        """
        t_cam = threading.Thread(target=self._camera_worker, daemon=True)
        t_inf = threading.Thread(target=self._inference_worker, daemon=True)
        t_cam.start()
        t_inf.start()

        # 관제 연동용 이중 MJPEG 스트리밍 서버 기동 (8000=원본 영상, 8001=HUD 오버레이 영상)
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
    parser.add_argument("--save-fps", type=float, default=10.0, help="저장 영상 재생 FPS (기본 10.0)")
    args = parser.parse_args()

    app = FallDetectionSystem(
        role=args.role,
        main_host=args.main_host,
        video_path=args.video,
        save_vis=args.save_vis,
        save_fps=args.save_fps,
    )
    app.run()