"""Pi C 중앙 프로그램: MQTT, ESP32, 기록을 이어 붙이고 0.1초마다 판단한다.
판단 흐름은 central/core.py 의 Central (시험: python -m central.test_core).

실행 (레포 맨 위): python -m central.main
환경 변수: MQTT_HOST (기본 localhost), ESP32_PORT (기본 /dev/ttyUSB0, 가짜: socket://127.0.0.1:7000), LOG_DIR (기본 logs)
"""
import os
import time

import paho.mqtt.client as mqtt

from central.core import SUBSCRIBE, Central
from central.esp32 import Esp32
from central.eventlog import EventLog

LOOP_SEC = 0.1     # 메인 루프 간격


def main():
    log = EventLog(os.getenv("LOG_DIR", "logs"))   # 사건 기록 (날짜별 CSV)
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    esp = Esp32(os.getenv("ESP32_PORT", "/dev/ttyUSB0"))

    def publish(topic, payload, retain=False):
        client.publish(topic, payload, retain=retain)

    central = Central(esp, publish, log)

    def on_connect(client, userdata, flags, reason_code, properties):
        print("접속 결과: ", reason_code)
        client.subscribe(SUBSCRIBE)    # 다시 연결 됐을 때 구독도 다시 등록

    def on_message(client, userdata, msg):
        central.on_message(msg.topic, msg.payload)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(os.getenv("MQTT_HOST", "localhost"), 1883)
    client.loop_start()    # MQTT 메시지 수신 스레드 시작

    esp.open()

    while True:
        central.step()
        time.sleep(LOOP_SEC)


if __name__ == "__main__":
    main()
