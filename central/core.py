"""중앙 판단 흐름 (Pi C).

main.py 가 MQTT, ESP32, 기록을 이어 붙이고 0.1초마다 step() 을 부른다.
바깥 것은 밖에서 받는다. 그래서 시험 때는 가짜를 넣어 MQTT, 시리얼 없이 돌릴 수 있다 (central/test_core.py).
  esp      Esp32 (open, close, send, expect_restart, alive, last_pong, motor, latched ...)
  publish  publish(topic, payload, retain=False): MQTT 발행
  log      EventLog (add, changed, snapshot)
  clock    지금 시각 (기본 time.time)

스레드: on_message 는 MQTT 수신 스레드, step 은 메인 루프가 부른다.
수신 스레드는 latest, last_seen, offline, cmd_start 만 바꾸고, 나머지는 메인 루프만 쓴다.
"""
import json
import time

from central.rules import active_reasons, decide_level, restart_block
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

# 구독할 토픽. stillsafe/# 로 전부 구독하면 내가 발행한 상태 토픽까지 다시 받으므로 필요한 것만
SUBSCRIBE = [("stillsafe/hand", 0), ("stillsafe/fall", 0), ("stillsafe/status/#", 0), (CMD_TOPIC, 0)]


class Central:
    def __init__(self, esp, publish, log, clock=time.time):
        self.esp = esp
        self.publish = publish
        self.log = log
        self.clock = clock

        # 수신 스레드가 바꾸는 값
        self.last_seen = {}     # 마지막으로 정상 메시지 받은 시각
        self.latest = {}        # 마지막으로 받은 정상 메시지
        self.offline = set()    # offline 알려온 장치
        self.cmd_start = False  # MQTT 로 재가동 요청이 옴 (수신 스레드가 True, 메인 루프가 처리 후 False)

        # 메인 루프만 쓰는 값
        self.device_ok = {}     # 지난번 체크 시 장치 정상 여부
        self.last_level = None  # 마지막으로 결정한 (단계, 이유)
        self.short_since = None # 인원 부족이 시작된 시각
        self.empty_since = None # 0명이 시작된 시각
        self.drop_since = None  # 더 낮은 단계 판단이 시작된 시각
        self.last_ping = 0      # 마지막으로 PING 보낸 시각
        self.sent_level = None  # ESP32 에 마지막으로 보낸 단계 (다시 연결되면 None 으로 되돌려 다시 보냄)
        self.last_level_send = 0  # 마지막으로 ESP32 에 LEVEL 을 보낸 시각
        self.esp_ok = None      # 지난번 체크 시 ESP32 응답 여부
        self.last_state = None  # 마지막으로 발행한 상태 (ts 제외)
        self.last_state_pub = 0 # 마지막으로 상태 발행한 시각
        self.pending = None     # ESP32 확인을 기다리는 재가동 (who, 보낸 시각). 없으면 None
        self.last_motor = None  # 지난번 모터 상태 (바뀌면 기록)
        self.last_latched = None
        self.err_logged = {}    # ESP32 오류 이유 -> 마지막으로 기록한 시각

    # ---------- MQTT 수신 (수신 스레드) ----------

    def on_message(self, topic, payload):
        # 재가동 요청 (판단은 메인 루프에서)
        if topic == CMD_TOPIC:
            cmd = payload.decode(errors="replace").strip()
            if cmd == "start":
                print("재가동 요청: MQTT")
                self.cmd_start = True
            else:
                print("알 수 없는 명령:", cmd[:40])
            return

        # 연결 상태 메시지
        if topic.startswith("stillsafe/status/"):
            name = topic.split("/")[-1]
            data_topic = "stillsafe/" + name
            state = payload.decode()
            print(data_topic, "상태:", state)
            if state == "offline":
                self.offline.add(data_topic)
            else:
                self.offline.discard(data_topic)
            return

        if topic not in SCHEMA:
            print("알 수 없는 토픽:", topic)
            return

        # JSON 읽기 (깨진 바이트나 JSON 이 아닌 글자는 버림)
        try:
            data = json.loads(payload.decode())
        except (UnicodeDecodeError, json.JSONDecodeError):
            print("JSON 으로 못 읽음:", topic, payload[:80])
            return

        # 형식 검사 (규칙은 common/messages.py 의 SCHEMA)
        why = check(data, SCHEMA[topic])
        if why:
            print("버림:", topic, why)
            return

        # 처음 받았거나 오래 끊겼다가 다시 온 경우
        now = self.clock()
        if topic in self.last_seen:
            gap = now - self.last_seen[topic]
            if gap > TIMEOUT_SEC:
                # 장치 이상 메시지 이후 정상 메시지
                print(topic, "seq =", data["seq"], f"(지난번보다 {gap:.1f}초 뒤)")
        else:
            print(topic, "seq =", data["seq"], "(처음 메시지)")

        # 마지막으로 받은 정상 메시지 기록
        self.latest[topic] = data
        self.last_seen[topic] = now

    # ---------- 메인 루프 한 바퀴 ----------

    def step(self):
        now = self._keep_esp32(self.clock())   # 0) ESP32 연결 유지, PING, 응답 확인
        all_ok = self._check_devices(now)      # 1) 장치 정상 여부
        hand = self.latest.get("stillsafe/hand")
        fall = self.latest.get("stillsafe/fall")
        short_sec, empty_sec = self._short_sec(now, fall)   # 2) 인원 부족 시간, 0명 시간
        level, reason = self._decide(now, hand, fall, all_ok, short_sec, empty_sec)   # 3) 단계 결정
        self._send_level(now, level)           # 4) ESP32 에 단계 알림
        self._restart(now, level, all_ok, fall)  # 5) 재가동 요청
        self._confirm_restart(now, level)      # 5-2) 재가동 확인
        self._log_esp32(now, level)            # 5-3) ESP32 쪽 기록
        self._publish_state(now, level, reason)  # 6) 상태 발행
        self._publish_log()                    # 7) 기록 발행

    # 0) ESP32 연결 유지, PING, 응답 확인. open 이 2초 기다리므로 시각을 다시 읽어 돌려준다
    def _keep_esp32(self, now):
        esp = self.esp
        if not esp.alive and now - esp.last_open_try >= REOPEN_SEC:
            if esp.open():
                self.sent_level = None     # 다시 연결됐으면 지금 단계를 다시 알려줌
            now = self.clock()

        if now - self.last_ping >= PING_SEC:
            esp.send("PING")
            self.last_ping = now

        ok = esp.alive and now - esp.last_pong <= PONG_TIMEOUT_SEC
        if ok != self.esp_ok:
            print("ESP32", "정상" if ok else "응답 없음")
            if self.esp_ok is not None or ok:   # 켜자마자 "응답 없음"은 기록하지 않음
                self.log.add("device", "esp32_ok" if ok else "esp32_lost")
            self.esp_ok = ok

        # 포트는 열려 있는데 PONG 이 오래 안 오면 (글자가 깨져 들어오는 등) 닫는다 -> 다음 바퀴에 다시 연다.
        # 다시 열면 ESP32 가 재부팅되고 잠긴 상태로 시작하므로 안전한 쪽이다. 모터는 이미 워치독(0.5초)이 멈췄다.
        if esp.alive and now - max(esp.last_pong, esp.last_open_try) > RESYNC_SEC:
            print(f"ESP32 PONG {RESYNC_SEC}초 없음 -> 포트 다시 열기")
            esp.close()
        return now

    # 1) 장치 정상 여부. 둘 다 정상이면 True
    def _check_devices(self, now):
        for topic in SCHEMA:
            ok = (topic in self.last_seen
                  and (now - self.last_seen[topic]) <= TIMEOUT_SEC
                  and topic not in self.offline)
            before = self.device_ok.get(topic)
            if ok != before:
                print(topic, "정상" if ok else "장치 이상")
                if before is not None or ok:   # 켜자마자 "아직 안 옴"은 기록하지 않음
                    name = topic.split("/")[-1]     # hand, fall
                    self.log.add("device", f"{name}_ok" if ok else f"{name}_lost")
                self.device_ok[topic] = ok
        return self.device_ok["stillsafe/hand"] and self.device_ok["stillsafe/fall"]

    # 2) 인원 부족(2명 미만)이 이어진 시간, 0명이 이어진 시간
    def _short_sec(self, now, fall):
        people = fall["people"] if fall is not None else 2
        if people >= 2:
            self.short_since = None
        elif self.short_since is None:
            self.short_since = now
        if people != 0:
            self.empty_since = None
        elif self.empty_since is None:
            self.empty_since = now
        short_sec = 0 if self.short_since is None else now - self.short_since
        empty_sec = 0 if self.empty_since is None else now - self.empty_since
        return short_sec, empty_sec

    # 3) 단계 결정 + 유지 규칙(주의·경고는 HOLD_SEC 뒤에 내려감) + 바뀌면 기록
    def _decide(self, now, hand, fall, all_ok, short_sec, empty_sec):
        level, reason = decide_level(hand, fall, all_ok, short_sec, empty_sec)

        last = self.last_level
        if last is not None and level < last[0] and last[0] in (1, 2):
            if self.drop_since is None:
                self.drop_since = now
            if now - self.drop_since < HOLD_SEC:
                level, reason = last
            else:
                self.drop_since = None
        else:
            self.drop_since = None

        if (level, reason) != last:
            print(f"단계 {level} ({reason})")
            if last is None:
                # 켜자마자의 첫 판단(보통 장치를 아직 못 받아 3단계)은 "중앙 켜짐"으로 남기고 위험 횟수로 세지 않는다
                self.log.add("start", reason, level)
            else:
                # 겹친 이유도 전부 남긴다 (화면에는 가장 위험한 이유 하나만 나감). 유지 중이라 이유가 다르면 비움
                found = active_reasons(hand, fall, all_ok, short_sec, empty_sec)
                self.log.add("level", reason, level, ",".join(found) if found[0] == reason else "")
            self.last_level = (level, reason)
        return level, reason

    # 4) ESP32 에 단계 알림: 바뀌면 바로, 그대로여도 LEVEL_SEC 마다 다시 보낸다.
    #    시리얼 글자가 깨져 한 번 못 받아도(특히 LEVEL:3) 곧 바로잡히게. 보내기 실패하면 다음 바퀴에 다시.
    def _send_level(self, now, level):
        if ((level != self.sent_level or now - self.last_level_send >= LEVEL_SEC)
                and self.esp.send(f"LEVEL:{level}")):
            self.sent_level = level
            self.last_level_send = now

    # 5) 재가동 요청 (ESP32 시작 스위치 또는 MQTT 명령)
    #    ESP32 는 잠금 중이면 START 를 거부하므로 UNLOCK -> START 순서로 보낸다.
    #    ESP32 는 받은 순서대로 처리하므로 LATCH:0 답을 기다리지 않아도 된다.
    #    ESP32 도 3단계거나 PING 이 끊겼으면 거부한다 (이중 확인). 그래서 결과는 ESP32 확인 뒤(5-2)에 알린다.
    def _restart(self, now, level, all_ok, fall):
        esp = self.esp
        if not (esp.start_requested or self.cmd_start):
            return
        who = "switch" if esp.start_requested else "mqtt"
        esp.start_requested = False
        self.cmd_start = False
        if self.pending is not None:
            print(f"재가동 ({who}): 앞 요청을 확인하는 중이라 무시")
            return
        people = fall["people"] if fall is not None else 0   # 아직 Pi B 메시지가 없으면 장치 이상이라 어차피 거부
        why = restart_block(level, all_ok, self.esp_ok, self.sent_level, people)
        if why is None:
            esp.expect_restart()
            if esp.send("UNLOCK") and esp.send("START"):
                self.pending = (who, now)
                print(f"재가동 ({who}): UNLOCK, START 보냄, ESP32 확인 기다림")
            else:
                why = "send_failed"
        if why is not None:
            self._finish_restart(who, why, now, level)

    # 5-2) ESP32 확인: 보낸 뒤 MOTOR:1 이 오면 성공, 거부 이유(ERR)가 오면 실패, CONFIRM_SEC 안에 둘 다 없으면 실패
    def _confirm_restart(self, now, level):
        if self.pending is None:
            return
        who, sent_at = self.pending
        if self.esp.motor_on_at >= sent_at:
            why = None
        elif self.esp.restart_err is not None:
            why = "esp32_" + self.esp.restart_err
        elif now - sent_at > CONFIRM_SEC:
            why = "esp32_no_confirm"
        else:
            return                         # 아직 기다리는 중
        self.pending = None
        self._finish_restart(who, why, now, level)

    def _finish_restart(self, who, why, now, level):
        """재가동 결과를 출력하고, 화면에 알리고, 기록한다. why 가 None 이면 성공."""
        print(f"재가동 ({who}):", "모터 동작 확인" if why is None else f"실패 {why}")
        self.publish(RESULT_TOPIC, json.dumps(
            {"v": 1, "ok": why is None, "reason": why, "by": who, "ts": now}))
        self.log.add("restart", "ok" if why is None else why, level, who)

    # 5-3) ESP32 쪽 기록: 모터·잠금이 바뀌면, 오류(ERR)가 오면 (같은 오류는 ERR_LOG_SEC 안에 한 번만)
    def _log_esp32(self, now, level):
        esp = self.esp
        if esp.motor is not None and esp.motor != self.last_motor:
            self.log.add("machine", "motor_on" if esp.motor else "motor_off", level)
        self.last_motor = esp.motor
        if esp.latched is not None and esp.latched != self.last_latched:
            self.log.add("machine", "latched" if esp.latched else "unlatched", level)
        self.last_latched = esp.latched
        while esp.errors:
            code = esp.errors.popleft()
            if now - self.err_logged.get(code, 0) >= ERR_LOG_SEC:
                self.log.add("esp32", code, level)
                self.err_logged[code] = now

    # 6) 상태 발행 (화면, 웹용): 무엇이든 바뀌면 바로, 아니면 STATE_SEC 마다
    def _publish_state(self, now, level, reason):
        state = {
            "v": 1,
            "level": level,
            "reason": reason,
            "motor": self.esp.motor,       # 아직 모르면 None (JSON 에서는 null)
            "latched": self.esp.latched,
            "devices": {
                "hand": self.device_ok["stillsafe/hand"],
                "fall": self.device_ok["stillsafe/fall"],
                "esp32": self.esp_ok,
            },
        }
        if state != self.last_state or now - self.last_state_pub >= STATE_SEC:
            # retain: 화면을 나중에 켜도 마지막 상태를 바로 받음
            self.publish(STATE_TOPIC, json.dumps({**state, "ts": now}), retain=True)
            self.last_state = state
            self.last_state_pub = now

    # 7) 기록이 새로 생겼으면 최근 기록 + 오늘 요약 발행 (retain: 화면을 새로 열어도 바로 보임)
    def _publish_log(self):
        if self.log.changed:
            self.publish(LOG_TOPIC, json.dumps(self.log.snapshot(), ensure_ascii=False), retain=True)
            self.log.changed = False
