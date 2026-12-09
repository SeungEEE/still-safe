"""최신 관측을 공통 MQTT 스키마로 검증하고 별도 스레드에서 Pi C로 보낸다.

구역·신호 변경과 하트비트를 발행한다. 로컬 시험은 같은 송신 로직의 결과를
메모리에 기록한다.
"""

import json
import threading
import time
from types import SimpleNamespace

import paho.mqtt.client as mqtt
from common.messages import SCHEMA, check


class TrialMQTTClient:
    """브로커 접속 없이 최근 발행 내역 최대 100건을 메모리에 기록한다."""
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
    """연결 상태를 유지하고 판정 불가 시 기존 inner 신호로 안전 정지한다."""
    HOST = "192.168.10.10"
    CLIENT_ID = "stillsafe-hand-ycw2644"
    DATA_TOPIC = "stillsafe/hand"
    STATUS_TOPIC = "stillsafe/status/hand"
    HEARTBEAT_SEC = 1.0  # 값이 그대로일 때 데이터 재발행 간격(초)
    STALE_SEC = 2.0  # 관측 유효기간(초, 경계 제외)

    def __init__(self, *, test_mode=False, trace_validity=False):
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
        self.decision_valid = False
        self.trace_validity = trace_validity
        self.invalid_reason = "no_observation"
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
            # 재접속 전에 받은 관측을 폐기하고 새로운 추론을 기다린다.
            self.latest = None
            self.validity_check = None
            self.decision_valid = False
            self.invalid_reason = "no_observation_after_connect"
            self.online = False
            self.last_zone = None
            self.last_signal = None
            self.last_sent = 0.0
            self.connected.set()
        self.wake.set()

    def _on_disconnect(
        self, client, userdata, disconnect_flags, reason_code, properties
    ):
        self.connected.clear()
        with self.lock:
            self.latest = None
            self.validity_check = None
            self.decision_valid = False
            self.online = False
            self.last_zone = self.last_signal = None
        print("[MQTT] 연결 종료 — 자동 재연결 대기", flush=True)

    def update(self, zone, hands, danger_pixels, warning_pixels, *, signal=None,
               validity_check=None, observed_at=None):
        """구역명, 손 수, 교차 픽셀 수와 신호로 발행할 최신 관측을 갱신한다.

        ts는 메시지 생성 시각(Unix 초), observed_at은 추론 수신 시각(단조
        시계 초)이다. validity_check는 송신 전에 호출하며 True일 때 유효하다.
        """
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
            self.decision_valid = True
            self.invalid_reason = None
        self.wake.set()

    def invalidate(self, *, reason="pipeline_invalidate"):
        """구역 미확정·추론 중단 시 과거의 SAFE를 다시 전송하지 않게 한다."""
        with self.lock:
            # 최근 구역·픽셀 정보는 화면을 위해 남긴다. 새 update만 유효성을 복원한다.
            self.decision_valid = False
            self.validity_check = None
            self.invalid_reason = reason
        self.wake.set()

    def _publish_status(self, status, client=None):
        """상태·유언의 QoS/retain 계약은 판정 데이터의 계약과 별개다."""
        if client is None:
            client = self.client
        return client.publish(self.STATUS_TOPIC, status, qos=1, retain=True)

    def _run(self):
        """시간과 유효성 검사에 맞춰 정지 신호를 적용하고 발행 순번을 관리한다."""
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
                if fresh and self.decision_valid and self.validity_check is not None:
                    try:
                        verdict = self.validity_check()
                        self.decision_valid = verdict is True
                        if not self.decision_valid and self.trace_validity:
                            detail = verdict if isinstance(verdict, str) else "rejected"
                            self.invalid_reason = f"validity_check: {detail}"
                    except Exception as exc:
                        self.decision_valid = False
                        if self.trace_validity:
                            self.invalid_reason = f"validity_check_exception ({exc!r})"
                    if not self.decision_valid and self.trace_validity:
                        print(f"[MQTT] decision_valid=False reason={self.invalid_reason} "
                              f"received_at={self.latest[0]:.6f}", flush=True)

                observed_at = None
                observed_inner = None
                if not fresh:
                    if self.latest is not None and self.trace_validity:
                        observed_at = self.latest[0]
                        self.invalid_reason = ("observation_timestamp_in_future" if now < observed_at
                                               else "observation_expired")
                        print(f"[MQTT] decision_valid=False reason={self.invalid_reason} "
                              f"received_at={observed_at:.6f} age_ms={(now - observed_at) * 1000:.1f}",
                              flush=True)
                    self.latest = None
                    self.validity_check = None
                    self.decision_valid = False
                    # 관측이 없거나 만료됐으면 기존 형식의 대체 정지 패킷을 만든다.
                    data = {
                        "v": 1, "ts": time.time(), "zone": "inner",
                        "signal": {"inner": True, "middle": False},
                        "hands": 0, "danger_pixels": 0, "warning_pixels": 0,
                    }
                else:
                    observed_at, data = self.latest
                    if self.trace_validity:
                        observed_inner = data["signal"].get("inner")
                    if not self.decision_valid:
                        # 최근 관측과 시각은 보존하고 inner 정지 신호만 강제한다.
                        data = {**data, "signal": {**data["signal"], "inner": True}}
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

                trace = ""
                if self.trace_validity:
                    stamp = f"{observed_at:.6f}" if observed_at is not None else "None"
                    trace = (f" received_at={stamp} decision_valid={self.decision_valid} "
                             f"reason={self.invalid_reason or 'valid'} observed_inner={observed_inner} "
                             f"sent_signal={data['signal']}")
                print(
                    f"[MQTT] 전송 요청 seq={payload['seq']} "
                    f"zone={data['zone']}{trace}",
                    flush=True,
                )

    def close(self):
        """송신 스레드를 정리하고 연결 중이면 offline 발행 후 연결을 닫는다."""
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
