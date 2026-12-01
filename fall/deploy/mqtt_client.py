import json
import pathlib
import sys
import time
import paho.mqtt.client as mqtt

# common 폴더가 있는 레포 루트를 자동으로 찾아 sys.path에 추가 (PC / RPi 구조 모두 호환)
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
        self.seq = 0
        self._schema_checked_ok = False
        self._last_schema_err = None

        # 3-5. Last Will 등록 (비정상 종료 시 offline 자동 발행)
        self.client.will_set(self.status_topic, payload="offline", qos=1, retain=True)

        try:
            self.client.connect(host, port, keepalive=5)
            self.client.loop_start()
            self.client.publish(self.status_topic, payload="online", qos=1, retain=True)
            print(f"[MQTT] 브로커 연결 및 online 발행 완료: {host}:{port}")
        except Exception as e:
            print(f"[MQTT] 브로커 미연결 (로컬 테스트 모드로 진행): {e}")
            self.client.connect_async(host, port, keepalive=5)
            self.client.loop_start()

    def publish_frame(self, people, lying, lying_sec, fall_confirmed, conf, infer_ms, frame_ts=None):
        """
        Still Safe 통신 약속 3-1, 3-3 준수:
        - 매 프레임(최소 5 FPS, 기본 10 FPS) 발행, QoS=0, retain=False
        - 필수: v(int), seq(int), ts(float), people(int), lying(bool), lying_sec(float), signal.fall(bool)
        - 선택: conf(float, 0~1), infer_ms(int)
        """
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

        # 보내기 전 common/messages.py 스키마 형식 검사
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