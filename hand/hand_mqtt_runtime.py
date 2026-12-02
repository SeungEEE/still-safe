import json
import threading
import time

import paho.mqtt.client as mqtt
from common.messages import SCHEMA, check

class HandMQTT:
    HOST = "192.168.10.10"
    DATA_TOPIC = "stillsafe/hand"
    STATUS_TOPIC = "stillsafe/status/hand"
    HEARTBEAT_SEC = 1.0
    STALE_SEC = 2.0

    def __init__(self):
        self.lock = threading.Lock()
        self.connected = threading.Event()
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.latest = None
        self.seq = 0
        self.last_zone = None
        self.last_sent = 0.0
        self.online = False

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="stillsafe-hand-ycw2644",
        )
        self.client.will_set(
            self.STATUS_TOPIC, "offline", qos=1, retain=True
        )
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.reconnect_delay_set(min_delay=1, max_delay=5)
        self.client.connect_async(self.HOST, 1883, keepalive=5)
        self.client.loop_start()

        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        print(f"[MQTT] 접속 결과: {reason_code}", flush=True)
        if reason_code != 0:
            return
        with self.lock:
            self.online = False
            self.last_zone = None
            self.last_sent = 0.0
            client.publish(
                self.STATUS_TOPIC, "offline", qos=1, retain=True
            )
            self.connected.set()
        self.wake.set()

    def _on_disconnect(
        self, client, userdata, disconnect_flags, reason_code, properties
    ):
        self.connected.clear()
        print("[MQTT] 연결 종료 — 자동 재연결 대기", flush=True)

    def update(self, zone, hands, danger_pixels, warning_pixels):
        if zone == "outer":
            zone = "visible"
        data = {
            "v": 1,
            "ts": time.time(),
            "zone": zone,
            "signal": {
                "inner": bool(danger_pixels > 0),
                "middle": bool(warning_pixels > 0),
            },
            "hands": int(hands),
            "danger_pixels": int(danger_pixels),
            "warning_pixels": int(warning_pixels),
        }
        with self.lock:
            self.latest = (time.monotonic(), data)
        self.wake.set()
    
    def invalidate(self):
        with self.lock:
            self.latest = None
        self.wake.set()

    def _run(self):
        while not self.stop_event.is_set():
            self.wake.wait(0.05)
            self.wake.clear()

            if not self.connected.is_set():
                continue

            with self.lock:
                now = time.monotonic()
                fresh = (
                    self.latest is not None
                    and now - self.latest[0] < self.STALE_SEC
                )

                if not fresh:
                    if self.online:
                        self.client.publish(
                            self.STATUS_TOPIC,
                            "offline",
                            qos=1,
                            retain=True,
                        )
                        self.online = False
                        self.last_zone = None
                        print(
                            "[MQTT] 추론 출력 2초 중단 — offline",
                            flush=True,
                        )
                    continue

                _, data = self.latest
                changed = data["zone"] != self.last_zone
                if not changed and now - self.last_sent < self.HEARTBEAT_SEC:
                    continue

                payload = dict(data)
                payload["seq"] = self.seq

                why = check(payload, SCHEMA[self.DATA_TOPIC])
                if why is not None:
                    print(
                        f"[MQTT] 메시지 형식 오류 — 전송 안 함: {why}",
                        flush=True,
                    )
                    continue
                # 과거 판정이 재연결 후 쌓여 전송되지 않도록 QoS 0 사용.
                info = self.client.publish(
                    self.DATA_TOPIC,
                    json.dumps(payload),
                    qos=0,
                    retain=False,
                )
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    continue

                self.seq += 1
                self.last_zone = data["zone"]
                self.last_sent = now

                if not self.online:
                    self.client.publish(
                        self.STATUS_TOPIC, "online", qos=1, retain=True
                    )
                    self.online = True

                print(
                    f"[MQTT] 전송 요청 seq={payload['seq']} "
                    f"zone={data['zone']}",
                    flush=True,
                )

    def close(self):
        self.stop_event.set()
        self.wake.set()
        self.worker.join(timeout=2)
        try:
            if self.connected.is_set():
                info = self.client.publish(
                    self.STATUS_TOPIC, "offline", qos=1, retain=True
                )
                info.wait_for_publish(timeout=2)
        finally:
            self.client.disconnect()
            self.client.loop_stop()
