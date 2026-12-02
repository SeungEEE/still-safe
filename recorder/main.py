"""블랙박스(위험 순간 앞뒤 녹화) (Pi C).

Pi A·B 영상(표시 영상 8001)을 계속 받아 메모리에 최근 10초만 들고 있다가,
중앙이 3단계(기계 정지)가 되면 직전 10초 + 직후 10초를 사진 묶음으로 recordings/ 에 저장한다.
평소에는 디스크에 쓰지 않는다. 사건이 끝날 때 한 번에 쓴다.

중앙과 따로 도는 프로그램이다. 이 프로그램이 죽어도 위험 판단과 ESP32 정지는 그대로 된다.
로직은 recorder/blackbox.py (시험: python -m recorder.blackbox)

실행: python -m recorder.main   (설정은 환경 변수, recorder/.env.example)
"""
import json
import os
import queue
import threading
import time
import urllib.request

import paho.mqtt.client as mqtt

from recorder.blackbox import Blackbox, FrameStore, cleanup, read_frames, save_event

STATE_TOPIC = "stillsafe/central/state"
STALE_SEC = 3          # retain 으로 남은 옛 상태는 무시 (중앙과 같은 Pi 라 시계가 같다)
RETRY_SEC = 2          # 카메라가 끊기면 다시 붙는 간격
CLEAN_SEC = 3600       # 보관 정리 간격

CAMS = {"cam_a": os.getenv("REC_CAM_A", ""), "cam_b": os.getenv("REC_CAM_B", "")}
FPS = float(os.getenv("REC_FPS", "5"))
PRE_SEC = float(os.getenv("REC_PRE_SEC", "10"))
POST_SEC = float(os.getenv("REC_POST_SEC", "10"))
MAX_SEC = float(os.getenv("REC_MAX_SEC", "60"))
REC_DIR = os.path.abspath(os.getenv("REC_DIR", "recordings"))
KEEP_DAYS = int(os.getenv("REC_KEEP_DAYS", "30"))
MAX_BYTES = int(os.getenv("REC_MAX_MB", "2048")) * 1024 * 1024

states = queue.SimpleQueue()   # (level, reason) 수신 스레드 → 메인 루프 (순서대로, 놓치지 않게)


def camera_loop(name, url, store):
    """영상에 붙어 사진을 store 에 넣는다. 끊기면 RETRY_SEC 뒤 다시."""
    ok = None
    while True:
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                for jpeg in read_frames(resp):
                    if ok is not True:
                        print(f"{name}: 영상 받는 중 ({url})", flush=True)
                        ok = True
                    store.add(time.time(), jpeg)
            raise OSError("스트림이 끝남")
        except Exception as e:        # 연결 실패, 시간 초과, 스트림 끝 모두 다시 시도
            if ok is not False:
                print(f"{name}: 영상 끊김 ({e.__class__.__name__}: {e}), {RETRY_SEC}초마다 다시 붙음", flush=True)
                ok = False
        time.sleep(RETRY_SEC)


def on_connect(client, userdata, flags, reason_code, properties):
    print("MQTT 접속 결과:", reason_code, flush=True)
    client.subscribe(STATE_TOPIC)


def on_message(client, userdata, msg):
    try:
        s = json.loads(msg.payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError):
        return
    if not isinstance(s, dict) or s.get("level") not in (0, 1, 2, 3) or not isinstance(s.get("reason"), str):
        return
    ts = s.get("ts")
    if not isinstance(ts, (int, float)) or time.time() - ts > STALE_SEC:
        return
    states.put((s["level"], s["reason"]))


def main():
    os.makedirs(REC_DIR, exist_ok=True)
    stores = {}
    for name, url in CAMS.items():
        if not url:
            print(f"{name}: 주소 없음 (REC_{name[-1].upper()} 설정 필요), 이 카메라는 녹화 안 함", flush=True)
            continue
        stores[name] = FrameStore(PRE_SEC, FPS)
        threading.Thread(target=camera_loop, args=(name, url, stores[name]), daemon=True).start()

    removed = cleanup(REC_DIR, time.time(), KEEP_DAYS, MAX_BYTES, remove_tmp=True)
    if removed:
        print("보관 정리:", ", ".join(removed), flush=True)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(os.getenv("MQTT_HOST", "localhost"), 1883)
    client.loop_start()

    print(f"블랙박스: 3단계 직전 {PRE_SEC:g}초 + 직후 {POST_SEC:g}초 (최대 {MAX_SEC:g}초), 초당 {FPS:g}장 → {REC_DIR}", flush=True)
    bb = Blackbox(stores, PRE_SEC, POST_SEC, MAX_SEC)
    last_clean = time.time()

    while True:
        now = time.time()
        while not states.empty():
            level, reason = states.get()
            was = bb.recording
            bb.on_state(level, reason, now)
            if bb.recording and not was:
                print(f"녹화 시작: {reason}", flush=True)

        ev = bb.tick(now)
        if ev is not None:
            counts = ", ".join(f"{k} {len(v)}장" for k, v in ev["frames"].items())
            try:
                eid = save_event(REC_DIR, ev, FPS)
                print(f"녹화 저장: {eid} ({counts}){' (최대 길이에서 끊음)' if ev['cut'] else ''}", flush=True)
            except OSError as e:
                print("녹화 저장 실패:", e, flush=True)
            for n in cleanup(REC_DIR, now, KEEP_DAYS, MAX_BYTES):
                print("보관 정리:", n, flush=True)
            last_clean = now

        if now - last_clean >= CLEAN_SEC:
            for n in cleanup(REC_DIR, now, KEEP_DAYS, MAX_BYTES):
                print("보관 정리:", n, flush=True)
            last_clean = now

        time.sleep(0.1)


if __name__ == "__main__":
    main()
