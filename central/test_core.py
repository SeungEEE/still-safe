"""중앙 판단 흐름 장면 시험 (MQTT, 시리얼 없이).

실행 (레포 맨 위): python -m central.test_core

가짜 ESP32, 가짜 기록, 가짜 시계로 Central 을 0.1초씩 돌리며 "이런 일이 생기면 이렇게 된다"를 확인한다.
판단 함수 하나하나는 central/rules.py 시험이 보고, 여기서는 시간에 걸친 흐름(유지, 끊김, 재가동 확인 ...)을 본다.
"""
import json
from collections import deque

from central.core import (CMD_TOPIC, CONFIRM_SEC, HOLD_SEC, LOG_TOPIC, RESULT_TOPIC, STATE_TOPIC,
                          TIMEOUT_SEC, Central)
from central.rules import NO_PEOPLE_SEC, ONE_PERSON_SEC, TWO_PERSON_SEC

HAND = "stillsafe/hand"
FALL = "stillsafe/fall"


class FakeEsp:
    """Esp32 와 같은 모양. 보낸 줄은 sent 에 쌓이고, ESP32 쪽 답은 시험이 직접 넣는다."""

    def __init__(self):
        self.alive = True
        self.last_open_try = 0
        self.motor = False
        self.latched = True
        self.last_pong = 0
        self.start_requested = False
        self.motor_on_at = 0
        self.restart_err = None
        self.errors = deque()
        self.sent = []
        self.opens = 0

    def open(self):
        self.opens += 1
        self.alive = True
        return True

    def close(self):
        self.alive = False

    def send(self, line):
        if not self.alive:
            return False
        self.sent.append(line)
        return True

    def expect_restart(self):
        self.restart_err = None


class FakeLog:
    def __init__(self):
        self.rows = []
        self.changed = True

    def add(self, kind, code, level=None, detail=""):
        self.rows.append((kind, code, level, detail))
        self.changed = True

    def snapshot(self):
        return {"v": 1, "events": len(self.rows)}


class Sim:
    """0.1초씩 시간을 보내며 Central 을 돌린다. 매 바퀴 Pi A·B 메시지와 PONG 을 넣는다 (끄면 안 넣음)."""

    def __init__(self, people=2):
        self.k = 0                       # 바퀴 수 (시각은 정수로 세서 소수 오차를 피한다)
        self.esp = FakeEsp()
        self.log = FakeLog()
        self.pubs = []                   # (topic, payload, retain)
        self.central = Central(self.esp, self._publish, self.log, clock=self.now)
        self.hand = {"inner": False, "middle": False}
        self.fall = False
        self.people = people
        self.feed = {HAND: True, FALL: True}
        self.pong = True
        self.seq = 0

    def now(self):
        return 1000 + self.k / 10

    def _publish(self, topic, payload, retain=False):
        self.pubs.append((topic, payload, retain))

    def _send_msgs(self):
        self.seq += 1
        if self.feed[HAND]:
            zone = "inner" if self.hand["inner"] else "middle" if self.hand["middle"] else "none"
            msg = {"v": 1, "seq": self.seq, "ts": self.now(), "zone": zone, "signal": dict(self.hand)}
            self.central.on_message(HAND, json.dumps(msg).encode())
        if self.feed[FALL]:
            msg = {"v": 1, "seq": self.seq, "ts": self.now(), "people": self.people, "lying": self.fall,
                   "lying_sec": 6.0 if self.fall else 0, "signal": {"fall": self.fall}}
            self.central.on_message(FALL, json.dumps(msg).encode())

    def run(self, sec):
        for _ in range(round(sec * 10)):
            self.k += 1
            if self.pong:
                self.esp.last_pong = self.now()
            self._send_msgs()
            self.central.step()
        return self

    @property
    def level(self):
        return self.central.last_level

    def state(self):
        return json.loads([p for t, p, _ in self.pubs if t == STATE_TOPIC][-1])

    def results(self):
        return [json.loads(p) for t, p, _ in self.pubs if t == RESULT_TOPIC]

    def last_sent_level(self):
        return [s for s in self.esp.sent if s.startswith("LEVEL:")][-1]

    def logs(self, kind):
        return [r for r in self.log.rows if r[0] == kind]


def started():
    """켜고 장치가 다 들어와 안전(0단계)이 된 상태."""
    s = Sim()
    s.run(0.5)
    return s


def restart_ready():
    """안전 + ESP32 에 LEVEL:0 을 보낸 상태에서 재가동을 요청."""
    s = started()
    s.central.on_message(CMD_TOPIC, b"start")
    return s


CASES = []


def case(fn):
    CASES.append(fn)
    return fn


# ---------- 켜기 ----------

@case
def 켜자마자_안전_첫판단은_start로만_기록():
    s = started()
    assert s.level == (0, "safe"), s.level
    starts = s.logs("start")
    assert len(starts) == 1 and starts[0][1] == "safe", s.log.rows
    assert s.logs("level") == [], "켜자마자는 단계 변화로 세지 않음"
    devices = [r[1] for r in s.logs("device")]
    assert all(d.endswith("_ok") for d in devices), f"켜자마자 아직 안 옴은 끊김으로 남기지 않음: {devices}"


@case
def 장치를_한번도_못받으면_위험():
    s = Sim()
    s.feed[HAND] = False
    s.run(0.5)
    assert s.level == (3, "device_error"), s.level
    assert s.last_sent_level() == "LEVEL:3"


@case
def 상태와_기록을_retain으로_발행():
    s = started()
    st = s.state()
    assert st["level"] == 0 and st["reason"] == "safe"
    assert st["devices"] == {"hand": True, "fall": True, "esp32": True}, st["devices"]
    assert all(r for t, _, r in s.pubs if t in (STATE_TOPIC, LOG_TOPIC)), "state, log 는 retain"


# ---------- 위험 ----------

@case
def 손_위험구역이면_바로_3단계와_LEVEL3():
    s = started()
    s.hand["inner"] = True
    s.run(0.1)
    assert s.level == (3, "hand_inner"), s.level
    assert s.last_sent_level() == "LEVEL:3"


@case
def 위험은_조건이_사라지면_바로_내려감():
    # 3단계는 유지 규칙(HOLD)이 없다. 기계는 ESP32 잠금이 붙잡고 있고, 다시 돌리려면 재가동이 필요하다
    s = started()
    s.hand["inner"] = True
    s.run(0.3)
    s.hand["inner"] = False
    s.run(0.1)
    assert s.level == (0, "safe"), s.level


@case
def 쓰러짐이면_3단계():
    s = started()
    s.fall = True
    s.run(0.1)
    assert s.level == (3, "fall"), s.level


@case
def 겹친_이유를_전부_기록():
    s = started()
    s.hand["inner"] = True
    s.hand["middle"] = True
    s.fall = True
    s.run(0.1)
    row = s.logs("level")[-1]
    assert row[1] == "hand_inner" and row[3] == "hand_inner,fall,hand_middle", row


# ---------- 인원 ----------

@case
def 영명이면_바로_주의_5초_뒤_3단계():
    s = started()
    s.people = 0
    s.run(0.1)
    assert s.level == (1, "two_people"), f"0명 되자마자 주의: {s.level}"
    s.run(NO_PEOPLE_SEC - 0.6)
    assert s.level == (1, "two_people"), f"{NO_PEOPLE_SEC - 0.5}초에는 아직 주의: {s.level}"
    s.run(1)
    assert s.level == (3, "no_people"), s.level


@case
def 영명이_잠깐_1명으로_돌아오면_5초를_처음부터_다시_셈():
    s = started()
    s.people = 0
    s.run(NO_PEOPLE_SEC - 1)
    s.people = 1
    s.run(0.1)
    s.people = 0
    s.run(NO_PEOPLE_SEC - 1)
    assert s.level == (1, "two_people"), s.level


@case
def 한명은_10초_뒤에_주의():
    s = started()
    s.people = 1
    s.run(TWO_PERSON_SEC - 0.5)
    assert s.level == (0, "safe"), f"{TWO_PERSON_SEC - 0.5}초에는 아직 안전: {s.level}"
    s.run(1)
    assert s.level == (1, "two_people"), s.level


@case
def 한명이_15초면_3단계로_멈추고_LEVEL3():
    s = started()
    s.people = 1
    s.run(ONE_PERSON_SEC - 0.5)
    assert s.level == (1, "two_people"), f"{ONE_PERSON_SEC - 0.5}초에는 아직 주의: {s.level}"
    s.run(1)
    assert s.level == (3, "one_person"), s.level
    assert s.last_sent_level() == "LEVEL:3"
    s.people = 2
    s.run(0.2)
    assert s.level == (0, "safe"), f"2명이 돌아오면 바로 내려감 (위험은 유지 없음): {s.level}"


@case
def 한명이_잠깐_2명으로_돌아오면_시간을_처음부터_다시_셈():
    s = started()
    s.people = 1
    s.run(TWO_PERSON_SEC - 1)
    s.people = 2
    s.run(0.1)
    s.people = 1
    s.run(TWO_PERSON_SEC - 1)
    assert s.level == (0, "safe"), s.level


# ---------- 유지 (주의·경고는 HOLD_SEC 뒤에 내려감) ----------

@case
def 경고는_사라져도_2초_유지():
    s = started()
    s.hand["middle"] = True
    s.run(0.5)
    assert s.level == (2, "hand_middle")
    s.hand["middle"] = False
    s.run(HOLD_SEC - 0.5)
    assert s.level == (2, "hand_middle"), f"{HOLD_SEC - 0.5}초에는 아직 경고: {s.level}"
    s.run(1)
    assert s.level == (0, "safe"), s.level


@case
def 유지_중에_다시_경고가_오면_시간을_처음부터():
    s = started()
    s.hand["middle"] = True
    s.run(0.5)
    s.hand["middle"] = False
    s.run(HOLD_SEC - 0.5)
    s.hand["middle"] = True
    s.run(0.1)
    s.hand["middle"] = False
    s.run(HOLD_SEC - 0.5)
    assert s.level == (2, "hand_middle"), s.level


@case
def 경고에서_위험으로는_바로_올라감():
    s = started()
    s.hand["middle"] = True
    s.run(0.5)
    s.hand["inner"] = True
    s.run(0.1)
    assert s.level == (3, "hand_inner"), s.level


# ---------- 장치 끊김 ----------

@case
def 메시지가_3초_넘게_끊기면_장치_이상():
    s = started()
    s.feed[FALL] = False
    s.run(TIMEOUT_SEC - 0.5)
    assert s.level == (0, "safe"), f"{TIMEOUT_SEC - 0.5}초에는 아직 정상: {s.level}"
    s.run(1)
    assert s.level == (3, "device_error"), s.level
    assert ("device", "fall_lost", None, "") in s.log.rows, s.log.rows
    assert s.state()["devices"]["fall"] is False


@case
def offline을_받으면_기다리지_않고_바로():
    s = started()
    s.central.on_message("stillsafe/status/hand", b"offline")
    s.run(0.1)
    assert s.level == (3, "device_error"), s.level
    s.central.on_message("stillsafe/status/hand", b"online")
    s.run(0.1)
    assert s.level == (0, "safe"), s.level


@case
def 형식이_틀린_메시지는_살아있음으로_안침():
    s = started()
    s.feed[HAND] = False
    for _ in range(round((TIMEOUT_SEC + 1) * 10)):
        s.central.on_message(HAND, b'{"v":1,"seq":1,"ts":0,"zone":"outer","signal":{"inner":false,"middle":false}}')
        s.central.on_message(HAND, b"\xff\xfe")
        s.run(0.1)
    assert s.level == (3, "device_error"), s.level


# ---------- ESP32 ----------

@case
def LEVEL은_그대로여도_0점2초마다_다시_보냄():
    s = started()
    n = len([x for x in s.esp.sent if x.startswith("LEVEL:")])
    s.run(1)
    m = len([x for x in s.esp.sent if x.startswith("LEVEL:")])
    assert 4 <= m - n <= 6, f"1초에 {m - n}번"


@case
def PONG이_1초_넘게_없으면_응답없음_5초면_포트_다시_열기():
    s = started()
    s.pong = False
    s.run(1.5)
    assert s.central.esp_ok is False
    assert ("device", "esp32_lost", None, "") in s.log.rows
    assert s.esp.alive, "5초 전에는 닫지 않음"
    s.run(4)
    assert s.esp.opens >= 1, "포트를 닫고 다시 염"


@case
def 다시_열면_지금_단계를_바로_다시_보냄():
    s = started()
    s.esp.alive = False
    s.esp.last_open_try = 0
    s.run(0.1)
    assert s.esp.opens == 1
    assert s.esp.sent[-1] == "LEVEL:0", s.esp.sent[-3:]


@case
def ESP32_오류는_10초에_한번만_기록():
    s = started()
    for _ in range(5):
        s.esp.errors.append("heartbeat_lost")
        s.run(1)
    assert len([r for r in s.logs("esp32") if r[1] == "heartbeat_lost"]) == 1
    s.run(5)                                   # 첫 기록에서 10초 넘게 지난 뒤 다시 오면 기록
    s.esp.errors.append("heartbeat_lost")
    s.run(0.1)
    assert len([r for r in s.logs("esp32") if r[1] == "heartbeat_lost"]) == 2


@case
def 모터_잠금_변화를_기록():
    s = started()
    s.esp.motor = True
    s.esp.latched = False
    s.run(0.1)
    assert s.logs("machine")[-2:] == [("machine", "motor_on", 0, ""), ("machine", "unlatched", 0, "")], s.logs("machine")


# ---------- 재가동 ----------

@case
def 재가동_ESP32가_MOTOR1로_확인하면_성공():
    s = restart_ready()
    s.run(0.1)
    assert s.esp.sent[-2:] == ["UNLOCK", "START"], s.esp.sent[-3:]
    assert s.results() == [], "ESP32 확인 전에는 결과를 안 냄"
    s.esp.motor = True
    s.esp.motor_on_at = s.now()
    s.run(0.1)
    r = s.results()
    assert len(r) == 1 and r[0]["ok"] is True and r[0]["by"] == "mqtt", r
    assert s.logs("restart")[-1] == ("restart", "ok", 0, "mqtt")


@case
def 재가동_ESP32가_거부하면_실패():
    s = restart_ready()
    s.run(0.1)
    s.esp.restart_err = "still_danger"
    s.run(0.1)
    r = s.results()
    assert len(r) == 1 and r[0]["ok"] is False and r[0]["reason"] == "esp32_still_danger", r


@case
def 재가동_답이_없으면_1점5초_뒤_실패():
    s = restart_ready()
    s.run(CONFIRM_SEC - 0.3)
    assert s.results() == []
    s.run(0.6)
    r = s.results()
    assert len(r) == 1 and r[0]["reason"] == "esp32_no_confirm", r


@case
def 재가동_확인_중에_온_요청은_무시():
    s = restart_ready()
    s.run(0.1)
    s.central.on_message(CMD_TOPIC, b"start")
    s.run(0.1)
    assert [x for x in s.esp.sent if x == "START"] == ["START"], "START 는 한 번만"
    s.run(CONFIRM_SEC)
    assert len(s.results()) == 1


@case
def 재가동_0단계가_아니면_거부():
    s = started()
    s.hand["middle"] = True
    s.run(0.2)
    s.central.on_message(CMD_TOPIC, b"start")
    s.run(0.1)
    r = s.results()
    assert len(r) == 1 and r[0]["reason"] == "level_2", r
    assert "START" not in s.esp.sent


@case
def 재가동_1명이면_0단계여도_거부_2명이면_성공():
    s = started()
    s.people = 1
    s.run(1)                                     # 1명 1초: 아직 0단계 (주의는 10초부터)
    assert s.level == (0, "safe"), s.level
    s.central.on_message(CMD_TOPIC, b"start")
    s.run(0.1)
    assert s.results()[-1]["reason"] == "not_two_people", s.results()
    assert "START" not in s.esp.sent
    s.people = 2
    s.run(0.1)
    s.central.on_message(CMD_TOPIC, b"start")
    s.run(0.1)
    assert "START" in s.esp.sent, "2명이 되면 다시 요청해서 시작"

@case
def 재가동_장치가_끊겼으면_거부():
    s = started()
    s.central.on_message("stillsafe/status/fall", b"offline")
    s.run(0.1)
    s.central.on_message(CMD_TOPIC, b"start")
    s.run(0.1)
    # restart_block 은 ESP32 -> 장치 -> 단계 순서로 본다. 장치 이상이면 3단계여도 device_error
    assert s.results()[-1]["reason"] == "device_error", s.results()


@case
def 재가동_ESP32_응답이_없으면_거부():
    s = started()
    s.pong = False
    s.run(1.5)
    s.central.on_message(CMD_TOPIC, b"start")
    s.run(0.1)
    assert s.results()[-1]["reason"] == "esp32_no_response", s.results()


@case
def 재가동_시작_스위치는_by_switch():
    s = started()
    s.esp.start_requested = True
    s.run(0.1)
    s.esp.motor_on_at = s.now()
    s.run(0.1)
    r = s.results()
    assert r[-1]["ok"] is True and r[-1]["by"] == "switch", r
    assert s.esp.start_requested is False


@case
def 모르는_명령은_무시():
    s = started()
    s.central.on_message(CMD_TOPIC, b"stop")
    s.run(0.2)
    assert s.results() == [] and "UNLOCK" not in s.esp.sent


if __name__ == "__main__":
    import contextlib
    import io

    passed = 0
    for fn in CASES:
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):   # Central 이 찍는 출력은 숨긴다
                fn()
            passed += 1
        except Exception as e:                       # assert 실패뿐 아니라 시험 중 오류도 실패로 센다
            print(f"실패: {fn.__name__}  {type(e).__name__}: {e}")
    print(f"통과 {passed} / 전체 {len(CASES)}")
    raise SystemExit(0 if passed == len(CASES) else 1)   # 하나라도 실패하면 종료 코드 1 (자동 검사용)
