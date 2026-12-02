import paho.mqtt.client as mqtt
import json
import time
import os
from central.rules import active_reasons, decide_level, restart_block
from central.esp32 import Esp32
from central.eventlog import EventLog
from common.messages import SCHEMA, check

TIMEOUT_SEC = 3    # 이 시간 동안 정상 메시지 없을 시 장치 이상
HOLD_SEC = 2       # 주의, 경고 조건 사라지고 이 시간 뒤에 내려감
PING_SEC = 0.2         # ESP32 에 PING 보내는 간격 (ESP32 워치독은 0.5초)
PONG_TIMEOUT_SEC = 1   # 이 시간 동안 PONG 이 없으면 ESP32 응답 없음
REOPEN_SEC = 2         # ESP32 포트가 닫혔을 때 다시 열어 보는 간격
RESYNC_SEC = 5         # 포트가 열려 있어도 이 시간 동안 PONG 이 없으면 닫고 다시 연다 (열 때 기다리는 2초 포함)
LEVEL_SEC = 0.2        # 단계가 그대로여도 이 간격마다 ESP32 에 LEVEL 을 다시 보낸다 (글자가 깨져 못 받은 경우 바로잡기)
CONFIRM_SEC = 1.5      # UNLOCK, START 뒤 이 시간 안에 ESP32 의 MOTOR:1 이나 거부(ERR)가 없으면 재가동 실패
STATE_TOPIC = "stillsafe/central/state"   # 화면, 웹이 구독하는 중앙 상태
STATE_SEC = 1          # 상태가 그대로여도 이 간격마다 한 번씩 발행
CMD_TOPIC = "stillsafe/central/cmd"       # 재가동 요청 ("start"). 7인치 화면 버튼, 시험용 mosquitto_pub
RESULT_TOPIC = "stillsafe/central/cmd_result"  # 재가동 결과 (화면에 성공/거부 이유 표시용)
LOG_TOPIC = "stillsafe/central/log"       # 최근 기록 + 오늘 요약 (retain, 기록이 생길 때마다)
ERR_LOG_SEC = 10       # 같은 ESP32 오류는 이 시간 안에 다시 기록하지 않음 (잡음으로 쏟아질 때)

last_seen = {}     # 마지막으로 정상 메시지 받은 시각
device_ok = {}     # 지난번 체크 시 장치 정상 여부
latest = {}        # 마지막으로 받은 정상 메시지
last_level = None  # 마지막으로 결정한 단계
short_since = None # 인원 부족이 시작된 시각
drop_since = None  # 더 낮은 단계 판단이 시작된 시각
offline = set()    # offline 알려온 장치
last_ping = 0      # 마지막으로 PING 보낸 시각
sent_level = None  # ESP32 에 마지막으로 보낸 단계 (다시 연결되면 None 으로 되돌려 다시 보냄)
esp_ok = None      # 지난번 체크 시 ESP32 응답 여부
last_state = None  # 마지막으로 발행한 상태 (ts 제외)
last_state_pub = 0 # 마지막으로 상태 발행한 시각
cmd_start = False  # MQTT 로 재가동 요청이 옴 (수신 스레드가 True, 메인 루프가 처리 후 False)
last_level_send = 0  # 마지막으로 ESP32 에 LEVEL 을 보낸 시각
pending = None     # ESP32 확인을 기다리는 재가동 (who, 보낸 시각). 없으면 None
last_motor = None  # 지난번 모터 상태 (바뀌면 기록)
last_latched = None
err_logged = {}    # ESP32 오류 이유 -> 마지막으로 기록한 시각
log = EventLog(os.getenv("LOG_DIR", "logs"))   # 사건 기록 (날짜별 CSV)

def on_connect(client, userdata, flags, reason_code, properties):
    print("접속 결과: ", reason_code)

    # 다시 연결 됐을 때 구독도 다시 등록
    # stillsafe/# 로 전부 구독하면 내가 발행한 상태 토픽까지 다시 받으므로 필요한 것만
    client.subscribe([("stillsafe/hand", 0), ("stillsafe/fall", 0), ("stillsafe/status/#", 0),
                      (CMD_TOPIC, 0)])

def on_message(client, userdata, msg):
    global cmd_start

    # 재가동 요청 (판단은 메인 루프에서)
    if msg.topic == CMD_TOPIC:
        cmd = msg.payload.decode(errors="replace").strip()
        if cmd == "start":
            print("재가동 요청: MQTT")
            cmd_start = True
        else:
            print("알 수 없는 명령:", cmd[:40])
        return

    # 연결 상태 메시지
    if msg.topic.startswith("stillsafe/status/"):
        name = msg.topic.split("/")[-1]
        data_topic = "stillsafe/" + name
        state = msg.payload.decode()
        print(data_topic, "상태:", state)
        if state == "offline":
            offline.add(data_topic)
        else:
            offline.discard(data_topic)
        return

    if msg.topic not in SCHEMA:
        print("알 수 없는 토픽:", msg.topic)
        return

    # JSON 읽기 (깨진 바이트나 JSON 이 아닌 글자는 버림)
    try:
        data = json.loads(msg.payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError):
        print("JSON 으로 못 읽음:", msg.topic, msg.payload[:80])
        return

    # 형식 검사 (규칙은 common/messages.py 의 SCHEMA)
    why = check(data, SCHEMA[msg.topic])
    if why:
        print("버림:", msg.topic, why)
        return

    # 처음 받았거나 오래 끊겼다가 다시 온 경우
    now = time.time()
    if msg.topic in last_seen:
        gap = now - last_seen[msg.topic]
        if gap > TIMEOUT_SEC:
            # 장치 이상 메시지 이후 정상 메시지
            print(msg.topic, "seq =", data["seq"], f"(지난번보다 {gap:.1f}초 뒤)")
    else:
        print(msg.topic, "seq =", data["seq"], "(처음 메시지)")

    # 마지막으로 받은 정상 메시지 기록
    latest[msg.topic] = data
    last_seen[msg.topic] = now


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_message = on_message
client.connect(os.getenv("MQTT_HOST", "localhost"), 1883)


def finish_restart(who, why, now, level):
    """재가동 결과를 출력하고, 화면에 알리고, 기록한다. why 가 None 이면 성공."""
    print(f"재가동 ({who}):", "모터 동작 확인" if why is None else f"실패 {why}")
    client.publish(RESULT_TOPIC, json.dumps(
        {"v": 1, "ok": why is None, "reason": why, "by": who, "ts": now}))
    log.add("restart", "ok" if why is None else why, level, who)

# MQTT 메시지 수신 루프 시작
client.loop_start()

# ESP32 (진짜: /dev/ttyUSB0, 가짜: socket://127.0.0.1:7000)
esp = Esp32(os.getenv("ESP32_PORT", "/dev/ttyUSB0"))
esp.open()

while True:
    now = time.time()

    # 0) ESP32 연결 유지, PING, 응답 확인
    if not esp.alive and now - esp.last_open_try >= REOPEN_SEC:
        if esp.open():
            sent_level = None          # 다시 연결됐으면 지금 단계를 다시 알려줌
        now = time.time()              # open 이 2초 기다리므로 시각 다시 읽음

    if now - last_ping >= PING_SEC:
        esp.send("PING")
        last_ping = now

    ok = esp.alive and now - esp.last_pong <= PONG_TIMEOUT_SEC
    if ok != esp_ok:
        print("ESP32", "정상" if ok else "응답 없음")
        if esp_ok is not None or ok:       # 켜자마자 "응답 없음"은 기록하지 않음
            log.add("device", "esp32_ok" if ok else "esp32_lost")
        esp_ok = ok

    # 포트는 열려 있는데 PONG 이 오래 안 오면 (글자가 깨져 들어오는 등) 닫는다 -> 위에서 다시 연다.
    # 다시 열면 ESP32 가 재부팅되고 잠긴 상태로 시작하므로 안전한 쪽이다. 모터는 이미 워치독(0.5초)이 멈췄다.
    if esp.alive and now - max(esp.last_pong, esp.last_open_try) > RESYNC_SEC:
        print(f"ESP32 PONG {RESYNC_SEC}초 없음 -> 포트 다시 열기")
        esp.close()

    # 1) 장치 정상 여부 확인
    for topic in SCHEMA:
        ok = (topic in last_seen
              and (now - last_seen[topic]) <= TIMEOUT_SEC
              and topic not in offline)

        before = device_ok.get(topic)

        if ok != before:
            if ok:
                print(topic, "정상")
            else:
                print(topic, "장치 이상")
            if before is not None or ok:   # 켜자마자 "아직 안 옴"은 기록하지 않음
                name = topic.split("/")[-1]     # hand, fall
                log.add("device", f"{name}_ok" if ok else f"{name}_lost")
            device_ok[topic] = ok

    all_ok = device_ok["stillsafe/hand"] and device_ok["stillsafe/fall"]
    hand = latest.get("stillsafe/hand")
    fall = latest.get("stillsafe/fall")

    # 2) 인원 부족 시간 계산
    if fall is not None and fall["people"] < 2:
        if short_since is None:
            short_since = now
        short_sec = now - short_since
    else:
        short_since = None
        short_sec = 0

    # 3) 단계 결정
    level, reason = decide_level(hand, fall, all_ok, short_sec)

    if last_level is not None and level < last_level[0] and last_level[0] in (1, 2):
        if drop_since is None:
            drop_since = now

        if now - drop_since < HOLD_SEC:
            level, reason = last_level
        else:
            drop_since = None
    else:
        drop_since = None

    if (level, reason) != last_level:
        print(f"단계 {level} ({reason})")
        if last_level is None:
            # 켜자마자의 첫 판단(보통 장치를 아직 못 받아 3단계)은 "중앙 켜짐"으로 남기고 위험 횟수로 세지 않는다
            log.add("start", reason, level)
        else:
            # 겹친 이유도 전부 남긴다 (화면에는 가장 위험한 이유 하나만 나감). 유지 중이라 이유가 다르면 비움
            found = active_reasons(hand, fall, all_ok, short_sec)
            log.add("level", reason, level, ",".join(found) if found[0] == reason else "")
        last_level = (level, reason)

    # 4) ESP32 에 단계 알림: 바뀌면 바로, 그대로여도 LEVEL_SEC 마다 다시 보낸다.
    #    시리얼 글자가 깨져 한 번 못 받아도(특히 LEVEL:3) 곧 바로잡히게. 보내기 실패하면 다음 바퀴에 다시.
    if (level != sent_level or now - last_level_send >= LEVEL_SEC) and esp.send(f"LEVEL:{level}"):
        sent_level = level
        last_level_send = now

    # 5) 재가동 요청 (ESP32 시작 스위치 또는 MQTT 명령)
    #    ESP32 는 잠금 중이면 START 를 거부하므로 UNLOCK -> START 순서로 보낸다.
    #    ESP32 는 받은 순서대로 처리하므로 LATCH:0 답을 기다리지 않아도 된다.
    #    ESP32 도 3단계거나 PING 이 끊겼으면 거부한다 (이중 확인). 그래서 결과는 ESP32 확인 뒤(5-2)에 알린다.
    if esp.start_requested or cmd_start:
        who = "switch" if esp.start_requested else "mqtt"
        esp.start_requested = False
        cmd_start = False
        if pending is not None:
            print(f"재가동 ({who}): 앞 요청을 확인하는 중이라 무시")
        else:
            why = restart_block(level, all_ok, esp_ok, sent_level)
            if why is None:
                esp.expect_restart()
                if esp.send("UNLOCK") and esp.send("START"):
                    pending = (who, now)
                    print(f"재가동 ({who}): UNLOCK, START 보냄, ESP32 확인 기다림")
                else:
                    why = "send_failed"
            if why is not None:
                finish_restart(who, why, now, level)

    # 5-2) ESP32 확인: 보낸 뒤 MOTOR:1 이 오면 성공, 거부 이유(ERR)가 오면 실패, CONFIRM_SEC 안에 둘 다 없으면 실패
    if pending is not None:
        who, sent_at = pending
        done, why = True, None
        if esp.motor_on_at >= sent_at:
            pass
        elif esp.restart_err is not None:
            why = "esp32_" + esp.restart_err
        elif now - sent_at > CONFIRM_SEC:
            why = "esp32_no_confirm"
        else:
            done = False
        if done:
            pending = None
            finish_restart(who, why, now, level)

    # 5-3) ESP32 쪽 기록: 모터·잠금이 바뀌면, 오류(ERR)가 오면 (같은 오류는 ERR_LOG_SEC 안에 한 번만)
    if esp.motor is not None and esp.motor != last_motor:
        log.add("machine", "motor_on" if esp.motor else "motor_off", level)
    last_motor = esp.motor
    if esp.latched is not None and esp.latched != last_latched:
        log.add("machine", "latched" if esp.latched else "unlatched", level)
    last_latched = esp.latched
    while esp.errors:
        code = esp.errors.popleft()
        if now - err_logged.get(code, 0) >= ERR_LOG_SEC:
            log.add("esp32", code, level)
            err_logged[code] = now

    # 6) 상태 발행 (화면, 웹용): 무엇이든 바뀌면 바로, 아니면 STATE_SEC 마다
    state = {
        "v": 1,
        "level": level,
        "reason": reason,
        "motor": esp.motor,       # 아직 모르면 None (JSON 에서는 null)
        "latched": esp.latched,
        "devices": {
            "hand": device_ok["stillsafe/hand"],
            "fall": device_ok["stillsafe/fall"],
            "esp32": esp_ok,
        },
    }
    if state != last_state or now - last_state_pub >= STATE_SEC:
        # retain: 화면을 나중에 켜도 마지막 상태를 바로 받음
        client.publish(STATE_TOPIC, json.dumps({**state, "ts": now}), retain=True)
        last_state = state
        last_state_pub = now

    # 7) 기록이 새로 생겼으면 최근 기록 + 오늘 요약 발행 (retain: 화면을 새로 열어도 바로 보임)
    if log.changed:
        client.publish(LOG_TOPIC, json.dumps(log.snapshot(), ensure_ascii=False), retain=True)
        log.changed = False

    time.sleep(0.1)