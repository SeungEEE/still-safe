"""최신 판정만 보관하고, 구역 변경·하트비트 시 별도 스레드에서 발행한다."""

import json
import threading
import time
from types import SimpleNamespace

import paho.mqtt.client as mqtt
from common.messages import SCHEMA, check


class TrialMQTTClient:
    """Bounded local recording only: no broker connection or network loop."""
    def __init__(self):
        self.messages = []

    def publish(self, topic, payload, qos=0, retain=False):
        self.messages.append((topic, payload, qos, retain))
        self.messages[:] = self.messages[-100:]
        return SimpleNamespace(rc=0, wait_for_publish=lambda **kwargs: None)

    def disconnect(self):
        pass

    def loop_stop(self):
        pass


class HandMQTT:
    """연결 여부와 판정 유효성을 분리해 신선한 판정 전에는 offline을 유지한다."""
    HOST = "192.168.10.10"
    CLIENT_ID = "stillsafe-hand-ycw2644"
    DATA_TOPIC = "stillsafe/hand"
    STATUS_TOPIC = "stillsafe/status/hand"
    HEARTBEAT_SEC = 1.0
    STALE_SEC = 2.0

    def __init__(self, *, test_mode=False):
        self.lock = threading.Lock()
        self.connected = threading.Event()
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.latest = None
        self.seq = 0
        self.last_zone = None
        self.last_sent = 0.0
        self.online = False
        self.validity_check = None
        self.last_signal = None

        if test_mode:
            self.client = TrialMQTTClient()
            self.connected.set()
            self._publish_status("offline")
            self.worker = threading.Thread(target=self._run, daemon=True)
            self.worker.start()
            return

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.CLIENT_ID,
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
            # Require new inference after reconnect, even if old data is young.
            self.latest = None
            self.validity_check = None
            self.online = False
            self.last_zone = None
            self.last_signal = None
            self.last_sent = 0.0
            self._publish_status("offline", client)
            self.connected.set()
        self.wake.set()

    def _on_disconnect(
        self, client, userdata, disconnect_flags, reason_code, properties
    ):
        self.connected.clear()
        with self.lock:
            self.latest = None
            self.validity_check = None
            self.online = False
            self.last_zone = self.last_signal = None
        print("[MQTT] 연결 종료 — 자동 재연결 대기", flush=True)

    def update(self, zone, hands, danger_pixels, warning_pixels, *, signal=None,
               validity_check=None, observed_at=None):
        """벽시계는 메시지 시각에, 단조 시계는 내부 유효기간 판정에 쓴다."""
        if zone == "outer":
            zone = "visible"
        data = {
            "v": 1,
            "ts": time.time(),
            "zone": zone,
            "signal": dict(signal) if signal is not None else {
                "inner": bool(danger_pixels > 0),
                "middle": bool(warning_pixels > 0),
            },
            "hands": int(hands),
            "danger_pixels": int(danger_pixels),
            "warning_pixels": int(warning_pixels),
        }
        with self.lock:
            self.latest = (time.monotonic() if observed_at is None else observed_at, data)
            self.validity_check = validity_check
        self.wake.set()

    def invalidate(self):
        """구역 미확정·추론 중단 시 과거의 SAFE를 다시 전송하지 않게 한다."""
        with self.lock:
            self.latest = None
            self.validity_check = None
            if self.online and self.connected.is_set():
                info = self._publish_status("offline")
                # Keep retrying offline in the worker if enqueue failed.
                if info.rc == mqtt.MQTT_ERR_SUCCESS:
                    self.online = False
            self.last_zone = self.last_signal = None
        self.wake.set()

    def _publish_status(self, status, client=None):
        """상태·유언의 QoS/retain 계약은 판정 데이터의 계약과 별개다."""
        if client is None:
            client = self.client
        return client.publish(self.STATUS_TOPIC, status, qos=1, retain=True)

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
                    and 0 <= now - self.latest[0] < self.STALE_SEC
                )
                if fresh and self.validity_check is not None:
                    try:
                        fresh = self.validity_check() is True
                    except Exception:
                        fresh = False

                if not fresh:
                    self.latest = None
                    self.validity_check = None
                    if self.online:
                        info = self._publish_status("offline")
                        if info.rc == mqtt.MQTT_ERR_SUCCESS:
                            self.online = False
                        self.last_zone = self.last_signal = None
                        print(
                            "[MQTT] 추론 출력 2초 중단 — offline",
                            flush=True,
                        )
                    continue

                _, data = self.latest
                changed = (data["zone"] != self.last_zone
                           or data["signal"] != self.last_signal)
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
                self.last_signal = dict(data["signal"])
                self.last_sent = now

                if not self.online:
                    info = self._publish_status("online")
                    self.online = info.rc == mqtt.MQTT_ERR_SUCCESS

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
                info = self._publish_status("offline")
                info.wait_for_publish(timeout=2)
        finally:
            self.client.disconnect()
            self.client.loop_stop()
