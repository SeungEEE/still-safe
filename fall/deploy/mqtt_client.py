import json
import pathlib
import sys
import time
import paho.mqtt.client as mqtt

for parent in pathlib.Path(__file__).resolve().parents:
    if (parent / "common" / "messages.py").exists():
        if str(parent) not in sys.path:
            sys.path.insert(0, str(parent))
        break

from common.messages import SCHEMA, check


class FallMqttClient:
    def __init__(self, host: str, port: int, topic: str, status_topic: str = "stillsafe/status/fall"):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.topic = topic
        self.status_topic = status_topic
        self.host = host
        self.port = port
        self.seq = 0
        self._schema_checked_ok = False
        self._last_schema_err = None

        # 비정상 단절 시 브로커가 자동 발행할 유언(LWT) 등록
        self.client.will_set(self.status_topic, payload="offline", qos=1, retain=True)

        # 최초 연결 및 네트워크 단절 후 자동 재연결될 때마다 online 발행
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect

        try:
            self.client.connect(host, port, keepalive=5)
            self.client.loop_start()
        except Exception as e:
            print(f"[MQTT] 초기 연결 대기 (백그라운드 재연결 시작): {e}")
            self.client.connect_async(host, port, keepalive=5)
            self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.publish(self.status_topic, payload="online", qos=1, retain=True)
            print(f"[MQTT] 브로커 연결/재연결 및 online 발행 완료: {self.host}:{self.port}")
        else:
            print(f"[MQTT 경고] 브로커 연결 거부 (code={reason_code})")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        print(f"[MQTT 경고] 브로커 연결 끊김 (code={reason_code}) - 자동 재연결 대기 중")

    def publish_frame(self, people, lying, lying_sec, fall_confirmed, conf, infer_ms, frame_ts=None):
        ts_val = frame_ts if frame_ts is not None else time.time()
        lying_bool = bool(lying)
        lying_sec_val = round(float(lying_sec), 3) if lying_bool else 0.0
        conf_val = round(float(conf), 3) if lying_bool else 0.0

        msg = {
            "v": 1,
            "seq": int(self.seq),
            "ts": round(float(ts_val), 3),
            "people": int(people),
            "lying": lying_bool,
            "lying_sec": lying_sec_val,
            "signal": {
                "fall": bool(fall_confirmed),
            },
            "conf": conf_val,
            "infer_ms": int(round(float(infer_ms))),
        }

        schema = SCHEMA.get(self.topic)
        if schema is not None:
            why = check(msg, schema)
            if why:
                if why != self._last_schema_err:
                    print(f"[MQTT 형식 오류] {why} -> {msg}")
                    self._last_schema_err = why
                return
            elif not self._schema_checked_ok:
                print(f"[MQTT] 스키마 검사(common.messages.check) 통과 확인 ({self.topic})")
                self._schema_checked_ok = True
                self._last_schema_err = None

        try:
            self.client.publish(self.topic, json.dumps(msg, ensure_ascii=False), qos=0, retain=False)
        except Exception as e:
            print(f"[MQTT 경고] 발행 실패 (seq={self.seq}): {e}")
        self.seq += 1

    def close(self):
        try:
            self.client.publish(self.status_topic, payload="offline", qos=1, retain=True)
        except Exception:
            pass
        self.client.loop_stop()
        self.client.disconnect()