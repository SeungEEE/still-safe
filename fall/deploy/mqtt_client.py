import json
import time
import paho.mqtt.client as mqtt


class FallMqttClient:
    def __init__(self, host, port, topic):
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.topic = topic
        self.seq = 0

        try:
            self.client.connect(host, port, keepalive=5)
            self.client.loop_start()
            print(f"[MQTT] 브로커 연결 성공: {host}:{port}")
        except Exception as e:
            print(f"[MQTT] 브로커 미연결 (로컬 테스트 모드로 진행): {e}")
            self.client.connect_async(host, port, keepalive=5)
            self.client.loop_start()

    def publish_frame(self, people, lying, lying_sec, signal, conf, infer_ms):
        frame_time = time.time()
        msg = {
            "v": 1,
            "seq": self.seq,
            "ts": round(frame_time, 3),
            "people": people,
            "lying": lying,
            "lying_sec": lying_sec,
            "signal": signal,
            "conf": conf,
            "infer_ms": infer_ms,
        }
        self.client.publish(self.topic, json.dumps(msg))
        self.seq += 1

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()