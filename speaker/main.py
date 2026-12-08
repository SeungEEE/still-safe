"""Pi C USB 스피커 음성 안내.

중앙 상태(stillsafe/central/state)와 재가동 결과(stillsafe/central/cmd_result)를 듣고
미리 만든 wav 파일(speaker/sounds)을 aplay 로 튼다.
중앙과 따로 도는 프로그램이라, 소리가 안 나도 위험 판단과 ESP32 정지는 그대로 된다.

실행: python -m speaker.main
스피커 지정: SPEAKER_DEVICE=plughw:CARD=<이름>,DEV=0 (없으면 기본 장치, 이름은 aplay -l)
"""
import json
import os
import subprocess
import time
import paho.mqtt.client as mqtt

STATE_TOPIC = "stillsafe/central/state"
RESULT_TOPIC = "stillsafe/central/cmd_result"
STALE_SEC = 3      # 중앙 상태가 이 시간 넘게 안 오면 "중앙 응답 없음" 안내
REPEAT_SEC = 10    # 위험(3단계)이나 중앙 응답 없음이 이어지면 이 간격마다 다시 안내
SOUND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds")
DEVICE = os.getenv("SPEAKER_DEVICE")

# 파일 이름(키) -> 안내 문장. wav 는 이 문장으로 만들었다 (speaker/README.md)
TEXT = {
    "safe": "안전 상태로 돌아왔어요.",
    "two_people": "2인 1조 인원이 부족해요.",
    "no_people": "작업자가 아무도 없어 기계를 멈춥니다.",
    "one_person": "작업자가 한 명뿐이라 기계를 멈춥니다.",
    "hand_middle": "손이 경고 구역에 들어왔어요. 손을 빼 주세요.",
    "hand_inner": "위험합니다. 손이 위험 구역에 들어와 기계를 멈춥니다.",
    "fall": "위험합니다. 쓰러진 사람이 있어 기계를 멈춥니다.",
    "device_error": "장치 연결이 끊겨 기계를 멈춥니다.",
    "stale": "중앙 응답이 없어요. 장치를 확인해 주세요.",
    "restart_ok": "기계를 다시 돌립니다. 주의하세요.",
    "restart_refused": "지금은 기계를 시작할 수 없어요. 화면을 확인해 주세요.",
}
REPEAT = {"hand_inner", "fall", "no_people", "one_person", "device_error", "stale"}

last_reason = None        # 마지막으로 받은 중앙 상태의 reason
last_recv = time.time()   # 마지막으로 중앙 상태를 받은 시각 (켜자마자 3초 안에 안 오면 응답 없음)
result = None             # 아직 안내 안 한 재가동 결과 (수신 스레드가 넣고, 메인 루프가 꺼냄)
player = None             # 지금 소리를 내는 aplay


def on_connect(client, userdata, flags, reason_code, properties):
    print("접속 결과:", reason_code)
    client.subscribe([(STATE_TOPIC, 0), (RESULT_TOPIC, 0)])


def on_message(client, userdata, msg):
    global last_reason, last_recv, result
    try:
        data = json.loads(msg.payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError):
        print("JSON 으로 못 읽음:", msg.topic)
        return
    if not isinstance(data, dict):
        return

    if msg.topic == STATE_TOPIC and isinstance(data.get("reason"), str):
        # retain 으로 남은 옛 상태는 버린다 (중앙과 같은 Pi 라 시계가 같다)
        if not isinstance(data.get("ts"), (int, float)) or time.time() - data["ts"] > STALE_SEC:
            return
        last_reason = data["reason"]
        last_recv = time.time()
    elif msg.topic == RESULT_TOPIC and isinstance(data.get("ok"), bool):
        result = data["ok"]


def play(key):
    """앞의 안내를 끊고 새 안내를 튼다 (새 상황이 더 중요하므로)."""
    global player
    print("안내:", TEXT[key])
    if player is not None and player.poll() is None:
        player.terminate()
    cmd = ["aplay", "-q"] + (["-D", DEVICE] if DEVICE else []) + [os.path.join(SOUND_DIR, key + ".wav")]
    try:
        player = subprocess.Popen(cmd)
    except OSError as e:
        print("재생 실패:", e)
        player = None


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_message = on_message
client.connect_async(os.getenv("MQTT_HOST", "localhost"), 1883)
client.loop_start()

spoken = None   # 마지막으로 안내한 상황
spoken_at = 0   # 마지막으로 안내한 시각

while True:
    now = time.time()

    # 지금 상황: 중앙 응답이 없으면 stale, 아니면 중앙이 알려 준 reason
    key = "stale" if now - last_recv > STALE_SEC else last_reason

    if key in TEXT:
        changed = key != spoken
        # 켜자마자 안전이면 말하지 않는다. "돌아왔어요"는 위험에서 돌아왔을 때만
        if changed and key == "safe" and spoken is None:
            spoken = key
        elif changed or (key in REPEAT and now - spoken_at >= REPEAT_SEC):
            play(key)
            spoken, spoken_at = key, now
    elif key is not None and key != spoken:
        print("안내 없는 상황:", key)
        spoken = key

    # 재가동 결과 (화면 버튼, 시작 스위치)
    if result is not None:
        ok, result = result, None
        play("restart_ok" if ok else "restart_refused")
        spoken_at = now

    time.sleep(0.1)
