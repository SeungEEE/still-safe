"""camera_tilt 웹 버튼(MQTT) 시험 (서보, 터미널 없이 노트북에서).

실행 (레포 맨 위): python -m hand.archive.test_camera_tilt
PWM, 터미널, 시계, MQTT 를 가짜로 바꾸고 camera_tilt.main() 을 그대로 돌린다. 하나라도 실패하면 종료 코드 1.
"""
import json
import sys
import types
from collections import deque

# 노트북에는 Pi 전용 모듈이 없으므로 가짜를 먼저 넣는다
class FakePWM:
    """서보를 시작하지 않고 마운트의 PWM 호출을 받아 주는 테스트 대역이다."""
    def __init__(self, pwm_channel, hz, chip):
        pass

    def start(self, duty):
        pass

    def change_duty_cycle(self, duty):
        pass

    def stop(self):
        pass


sys.modules.setdefault("rpi_hardware_pwm", types.SimpleNamespace(HardwarePWM=FakePWM))
sys.modules.setdefault("termios", types.SimpleNamespace(tcgetattr=lambda fd: None, tcsetattr=lambda *a: None, TCSADRAIN=0))
sys.modules.setdefault("tty", types.SimpleNamespace(setcbreak=lambda fd: None))

import hand.camera_tilt as ct   # noqa: E402

CENTER = {k: max(ct.LIMITS[k][0], min(ct.LIMITS[k][1], v)) for k, v in ct.CENTER_ANG.items()}
PAN_LEFT = -1 if ct.PAN_INVERT else 1      # 왼쪽을 누르면 각도가 이쪽으로 (KEYMAP 왼쪽 = pan +1, 반전 설정 반영)
TILT_UP = 1 if ct.TILT_INVERT else -1      # 위를 누르면 각도가 이쪽으로 (KEYMAP 위 = tilt -1)


class Run:
    """가짜 시계로 camera_tilt.main() 을 end 초까지 돌린다 (시각은 켜고 처음 위치에 간 뒤부터 셈).
    sends: [(시각, 메시지 dict)] 웹이 보내는 명령. hold(시작, 끝, x, y) 로 0.15초마다 보내는 것을 만든다."""

    def __init__(self, sends, end):
        self.t = 1000.0
        # 켤 때 Mount() 가 처음 위치로 가며 HOLD_TIME 동안 기다린다. 시험 시각은 그 뒤(루프 시작)부터 센다
        self.start = self.t + getattr(ct, "HOLD_TIME", 0) + 0.5
        self.sends = sorted(((self.start + at, msg) for at, msg in sends), key=lambda s: s[0])
        self.end = self.start + end
        self.samples = []        # (경과 초, pan, tilt)
        self.writes = []         # (경과 초, state)
        self.stopped = False
        self.mount = None
        self.web = types.SimpleNamespace(commands=deque(), close=lambda: None)

        fake_time = types.SimpleNamespace(time=self.now, monotonic=self.now, sleep=self.sleep)
        Mount = ct.Mount

        def make_mount():
            self.mount = Mount()
            return self.mount

        saved = dict(time=ct.time, read_key=ct.read_key, publish_motion=ct.publish_motion,
                     WebControl=ct.WebControl, Mount=ct.Mount)
        ct.time = fake_time
        ct.read_key = lambda fd: None
        ct.publish_motion = self.write
        ct.WebControl = lambda: self.web
        ct.Mount = make_mount
        try:
            ct.main()
        finally:
            for k, v in saved.items():
                setattr(ct, k, v)

    def now(self):
        return self.t

    def write(self, state, mount=None):
        self.writes.append((round(self.t - self.start, 3), state))

    def sleep(self, sec):
        self.t += max(sec, 0.001)
        while self.sends and self.sends[0][0] <= self.t:      # 웹 명령 도착 (MQTT 수신 스레드가 하는 일)
            at, msg = self.sends.pop(0)
            if self.web is not None:
                cmd = ct.parse_web(json.dumps(msg).encode())
                if cmd:
                    self.web.commands.append((self.t, cmd))
        if self.mount is not None:
            self.samples.append((round(self.t - self.start, 3), self.mount.angle["pan"], self.mount.angle["tilt"]))
        if self.t >= self.end and not self.stopped:
            self.stopped = True
            raise KeyboardInterrupt                            # q 와 같음

    def angle_at(self, sec):
        """sec 초 직전의 각도 (pan, tilt)."""
        last = None
        for s, p, t in self.samples:
            if s > sec:
                break
            last = (p, t)
        return last


def hold(a, b, x, y):
    """a 초부터 b 초까지 0.15초마다 (x, y) 를 보낸다 (웹 버튼을 누르고 있는 동안)."""
    out, t = [], a
    while t < b:
        out.append((round(t, 3), {"x": x, "y": y}))
        t += 0.15
    return out


CASES = []


def case(fn):
    CASES.append(fn)
    return fn


@case
def 메시지_검사():
    ok = [(b'{"x":-1,"y":0}', ("move", -1, 0)), (b'{"x":0,"y":1}', ("move", 0, 1)),
          (b'{"x":1,"y":-1}', ("move", 1, -1)), (b'{"home":true}', ("home",))]
    bad = [b'{"x":2,"y":0}', b'{"x":true,"y":0}', b'{"x":"1","y":0}', b'{"x":1}', b'[1,0]',
           b'not json', b'\xff', b'{"home":1}', b'{"x":0.5,"y":0}']
    for p, want in ok:
        assert ct.parse_web(p) == want, (p, ct.parse_web(p))
    for p in bad:
        assert ct.parse_web(p) is None, p


@case
def retain_명령은_버림():
    w = ct.WebControl.__new__(ct.WebControl)
    w.commands = deque()
    msg = types.SimpleNamespace(retain=True, payload=b'{"x":1,"y":0}')
    w._on_message(None, None, msg)
    assert not w.commands
    msg.retain = False
    w._on_message(None, None, msg)
    assert len(w.commands) == 1


@case
def 왼쪽을_누르고_있으면_왼쪽으로_떼면_멈춤():
    r = Run(hold(1, 2, -1, 0) + [(2.0, {"x": 0, "y": 0})], end=3.5)
    p1, _ = r.angle_at(1.0)
    p2, _ = r.angle_at(2.05)
    assert (p2 - p1) * PAN_LEFT > 5, (p1, p2)
    assert r.angle_at(3.4)[0] == p2, "뗀 뒤로 안 움직임"


@case
def 위를_누르고_있으면_위로():
    r = Run(hold(1, 2, 0, -1) + [(2.0, {"x": 0, "y": 0})], end=2.5)
    t1 = r.angle_at(1.0)[1]
    t2 = r.angle_at(2.05)[1]
    assert (t2 - t1) * TILT_UP > 5, (t1, t2)


@case
def 대각선_두_축_같이():
    r = Run(hold(1, 2, 1, 1), end=3)
    p1, t1 = r.angle_at(1.0)
    p2, t2 = r.angle_at(2.0)
    assert p1 != p2 and t1 != t2


@case
def 명령이_끊기면_0점5초_안에_멈춤():
    # 와이파이 끊김: '뗌'도 안 옴. 마지막 명령은 1.95초
    r = Run(hold(1, 2, 1, 0), end=4)
    p = r.angle_at(1.95 + ct.WEB_HOLD + 0.1)[0]
    assert r.angle_at(3.9)[0] == p, "멈춘 뒤로 안 움직임"
    assert r.angle_at(2.2)[0] != r.angle_at(1.95)[0], "끊기기 전 0.5초 안에는 아직 움직임"


@case
def 움직이는_동안_파일을_0점1초마다_moving으로_씀():
    r = Run(hold(1, 3, 1, 0), end=3.5)
    during = [w for w in r.writes if 1.1 <= w[0] <= 3.0]
    assert all(s == "moving" for _, s in during), during
    gaps = [b[0] - a[0] for a, b in zip(during, during[1:])]
    assert max(gaps) < 0.15, max(gaps)


@case
def 멈추고_1초_뒤_stationary():
    r = Run(hold(1, 2, 1, 0) + [(2.0, {"x": 0, "y": 0})], end=4)
    states = [s for t, s in r.writes if t > 3.3 and s != "unavailable"]   # 끌 때 쓰는 unavailable 은 빼고
    assert states and states[-1] == "stationary", states


@case
def 가운데_버튼은_c_키와_같이_가운데로():
    r = Run(hold(1, 3, 1, 1) + [(3.0, {"x": 0, "y": 0}), (3.5, {"home": True})], end=12)
    p, t = r.angle_at(3.4)
    assert abs(p - CENTER["pan"]) + abs(t - CENTER["tilt"]) > 20, "가운데에서 충분히 떨어졌다가"
    p, t = r.angle_at(11.5)
    assert (round(p, 2), round(t, 2)) == (CENTER["pan"], CENTER["tilt"]), (p, t)


@case
def 가운데로_가는_동안_쌓인_옛_명령은_버림():
    # 가운데로 가는 몇 초 동안 루프가 멈춰 있다. 그 사이 온 방향 명령이 끝나고 한꺼번에 실행되면 안 됨
    r = Run(hold(1, 3, 1, 1) + [(3.0, {"x": 0, "y": 0}), (3.5, {"home": True}), (3.6, {"x": 1, "y": 1})], end=12)
    p, t = r.angle_at(11.5)
    assert (round(p, 2), round(t, 2)) == (CENTER["pan"], CENTER["tilt"]), (p, t)


@case
def 웹_없이도_그대로_돎():
    r = Run([], end=2)
    assert (r.angle_at(1.9)) == (CENTER["pan"], CENTER["tilt"])
    assert r.writes[-1][1] == "unavailable", "끌 때 unavailable"


if __name__ == "__main__":
    import contextlib
    import io

    passed = 0
    for fn in CASES:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                fn()
            passed += 1
        except Exception as e:
            print(f"실패: {fn.__name__}  {type(e).__name__}: {e}")
    print(f"통과 {passed} / 전체 {len(CASES)}")
    raise SystemExit(0 if passed == len(CASES) else 1)
