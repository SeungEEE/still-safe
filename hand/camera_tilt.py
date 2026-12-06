# ===================================================
#  Pi A 카메라 마운트 - 꾹 누르면 부드럽게 회전
#  GPIO12 (32번 핀) = 좌우,  GPIO13 (33번 핀) = 위아래
#
#  ※ 하드웨어 PWM 버전 (config.txt에 pwm-2chan 설정 필요)
#  사용법: python3 -m hand.camera_tilt   (레포 루트에서, Enter 필요 없음)
#    ← → 또는 a d : 좌우      ↑ ↓ 또는 w s : 위아래
#    꾹 누르고 있으면 계속 부드럽게 돌고, 떼면 멈춤
#    + / - : 속도 조절      c : 가운데      q : 종료
#
#  웹 버튼 (MQTT, stillsafe/mount/cmd): 키보드와 같이 쓸 수 있다
#    브로커: 환경 변수 MQTT_HOST (기본 192.168.10.10). 연결이 안 돼도 키보드는 그대로 된다
#    {"x": -1|0|1, "y": -1|0|1} 누르고 있는 방향 (x: -1 왼쪽 1 오른쪽, y: -1 위 1 아래)
#    {"home": true}             c 키와 같음 (가운데)
#    웹은 누르는 동안 0.15초마다 보낸다. WEB_HOLD(0.5초) 넘게 안 오면 멈춘다
# ===================================================
import json
import os
import select
import sys
import tempfile
import termios
import time
import tty
from collections import deque
from pathlib import Path

from rpi_hardware_pwm import HardwarePWM

# ------------- 튜닝 값 -------------
MIN_PULSE, MAX_PULSE = 0.65, 2.35                   # ms (0° ~ 180° 기준 펄스 폭)
LIMITS = {"pan": (10, 170), "tilt": (20, 175)}        # 축별 (최소각, 최대각) 제한

CENTER_ANG = {"pan": 61.5, "tilt": 135.0}           # c 키 / 시작 기준 중앙 각도
PAN_INVERT = True                                   # 좌우 키 방향 반전 여부
TILT_INVERT = True                               # 위아래 키 방향 반전 여부
TICK = 0.03                                         # 0.03초마다 각도 갱신
SLOW_DPS = 30                                      # 기본 최고 속도 (도/초)
PAN_MIN_STEP = 0.15                                 # pan 미세 각도 갱신 임계값

HOLD_TIME = 1.5
HOLD_ON = True
# -----------------------------------

STATE_FILE = Path(__file__).resolve().parent / "camera_motion.json"


def publish_motion(state, mount=None):
    """고유한 임시 파일에 저장한 뒤 완성된 JSON으로 교체한다."""
    data = {
        "state": state,
        "timestamp": time.time(),
    }

    if mount is not None:
        data["angles"] = dict(mount.angle)

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=STATE_FILE.parent,
            prefix="camera_motion_",
            suffix=".tmp",
            delete=False,
        ) as f:
            temporary = Path(f.name)
            json.dump(data, f)

        os.replace(temporary, STATE_FILE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def clamp_angle(name, degrees):
    """모든 입력과 PWM 출력에 동일한 축별 제한을 적용한다."""
    minimum, maximum = LIMITS[name]
    return max(minimum, min(maximum, degrees))


def effective_direction(name, direction):
    """키·웹의 논리 방향을 설치된 서보의 회전 방향으로 변환한다."""
    if (name == "tilt" and TILT_INVERT) or (name == "pan" and PAN_INVERT):
        return -direction
    return direction


def center_and_report(mount):
    """복귀 전후에도 이동 상태를 기록하고, 호출 측의 안정화 기한을 반환한다."""
    publish_motion("moving", mount)
    mount.center()
    motion_until = time.monotonic() + 1.0
    publish_motion("moving", mount)
    return motion_until


class HWServo:
    """하드웨어 PWM으로 서보 구동 (소프트웨어 PWM보다 떨림이 적음)
    Pi 4: 채널 0 = GPIO12, 채널 1 = GPIO13"""

    def __init__(self, channel):
        self.axis = {0: "pan", 1: "tilt"}[channel]
        self.pwm = HardwarePWM(pwm_channel=channel, hz=50, chip=0)
        self.on = False

    @property
    def angle(self):
        return None

    @angle.setter
    def angle(self, degrees):
        degrees = clamp_angle(self.axis, degrees)
        pulse_ms = MIN_PULSE + (MAX_PULSE - MIN_PULSE) * (degrees / 180.0)
        duty = (pulse_ms / 20.0) * 100.0            # 50Hz = 20ms 주기
        if not self.on:
            self.pwm.start(duty)
            self.on = True
        else:
            self.pwm.change_duty_cycle(duty)

    def detach(self):
        if self.on:
            self.pwm.stop()
            self.on = False


class Mount:
    """마운트 제어 부분 (시작 시 저장된 위치 없이 CENTER_ANG으로 초기화)"""

    def __init__(self):
        self.servo = {"pan": HWServo(0), "tilt": HWServo(1)}   # GPIO12, GPIO13
        self.angle = dict(CENTER_ANG)
        self.dir = {"pan": 0, "tilt": 0}                      # -1, 0, +1
        self.since = {"pan": 0.0, "tilt": 0.0}                # 움직이기 시작한 시각
        self.last_move = {"pan": 0.0, "tilt": 0.0}
        self.attached = {"pan": False, "tilt": False}
        self.speed = float(SLOW_DPS)      
        self.reset_to_start()                    
        

    def reset_to_start(self):
        for name in ("pan", "tilt"):
            start_a = clamp_angle(name, CENTER_ANG[name])
            self.angle[name] = start_a
            self.servo[name].angle = start_a
            self.attached[name] = True
        time.sleep(HOLD_TIME)
        if not HOLD_ON:
            for name in ("pan","tilt"):
                self.servo[name].detach()
                self.attached[name] = False

    # 웹 버튼을 누를 때 = start, 뗄 때 = stop 으로 쓰면 됨
    def start(self, name, direction):
        direction = effective_direction(name, direction)
        if self.dir[name] != direction:
            self.since[name] = time.time()
        self.dir[name] = direction

    def stop(self, name):
        self.dir[name] = 0

    def update(self):
        """TICK마다 호출: 누르고 있는 방향으로 조금씩 회전"""
        now = time.time()
        for name in ("pan", "tilt"):
            if self.dir[name] == 0:
                # 멈춘 지 0.5초 지나면 신호 끄기 (떨림·전류 줄이기)
                if (not HOLD_ON) and self.attached[name] and now - self.last_move[name] > 0.5:
                    self.servo[name].detach()
                    self.attached[name] = False
                continue

            # 경과 시간에 따라 가속하되, 기존 0.1 시작값과 1초 분모를 유지한다.
            ramp = min(1.0, 0.1 + (now - self.since[name]) / 1.0)
            step = self.dir[name] * self.speed * ramp * TICK
            new = clamp_angle(name, self.angle[name] + step)
            min_step = PAN_MIN_STEP if name == "pan" else 0.0
            if abs(new - self.angle[name]) >= min_step and new != self.angle[name]:
                self.angle[name] = new
                self.servo[name].angle = new
                self.attached[name] = True
                self.last_move[name] = now

    def center(self, report_motion=True):
        """가운데로 복귀하면서 모터 상태와 현재 각도를 계속 기록한다."""
        last_report = float("-inf")

        def report():
            nonlocal last_report
            now = time.monotonic()
            if report_motion and now - last_report >= 0.1:
                publish_motion("moving", self)
                last_report = now

        # 복귀 전에 기존 방향 명령을 해제한다.
        for name in ("pan", "tilt"):
            self.dir[name] = 0
            self.angle[name] = clamp_angle(name, self.angle[name])
            self.servo[name].angle = self.angle[name]
            self.attached[name] = True

        report()
        step = self.speed * TICK

        while True:
            done = True

            for name in ("pan", "tilt"):
                target = clamp_angle(name, CENTER_ANG[name])
                diff = target - self.angle[name]

                if abs(diff) < 0.01:
                    continue

                done = False
                self.angle[name] = clamp_angle(
                    name, self.angle[name] + max(-step, min(step, diff)),
                )
                self.servo[name].angle = self.angle[name]
                self.last_move[name] = time.time()

            report()

            if done:
                break

            time.sleep(TICK)

        for name in ("pan", "tilt"):
            self.angle[name] = clamp_angle(name, CENTER_ANG[name])
            self.servo[name].angle = self.angle[name]
            self.last_move[name] = time.time()

        # 도착 후 안정화 중에도 상태 기록을 유지한다.
        settle_until = time.monotonic() + 0.8
        while True:
            remaining = settle_until - time.monotonic()
            if remaining <= 0:
                break
            report()
            time.sleep(min(TICK, remaining))

        if not HOLD_ON:
            for name in ("pan", "tilt"):
                self.servo[name].detach()
                self.attached[name] = False


# ---------------- 키보드 (터미널) 부분 ----------------
KEYMAP = {
    "a": ("pan", +1), "d": ("pan", -1), "w": ("tilt", -1), "s": ("tilt", +1),
    "\x1b[D": ("pan", +1), "\x1b[C": ("pan", -1),      # ← →
    "\x1b[A": ("tilt", -1), "\x1b[B": ("tilt", +1),    # ↑ ↓
}
FIRST_WAIT = 0.55   # 처음 누른 뒤 키 반복이 시작될 때까지 기다리는 시간
REPEAT_WAIT = 0.18  # 키 반복 중에 이 시간 동안 입력 없으면 뗀 걸로 봄


def read_key(fd):
    if not select.select([fd], [], [], 0)[0]:
        return None
    ch = os.read(fd, 1).decode(errors="ignore")
    if ch == "\x1b":                                   # 화살표 키는 3글자
        while select.select([fd], [], [], 0.005)[0]:
            ch += os.read(fd, 1).decode(errors="ignore")
            if len(ch) >= 3:
                break
    return ch


# ---------------- 웹 버튼 (MQTT) 부분 ----------------
MQTT_TOPIC = "stillsafe/mount/cmd"
WEB_HOLD = 0.5      # 웹 방향 명령이 이 시간 넘게 없으면 멈춤 (와이파이 끊김, 탭 닫힘)


def parse_web(payload):
    """웹 명령 -> ("move", x, y) / ("home",) / None (버림)."""
    try:
        data = json.loads(payload.decode())
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("home") is True:
        return ("home",)
    x, y = data.get("x"), data.get("y")
    # type 으로 검사: True 가 1 로 통과하지 않게
    if type(x) is int and type(y) is int and x in (-1, 0, 1) and y in (-1, 0, 1):
        return ("move", x, y)
    return None


class WebControl:
    """MQTT 로 웹 버튼 명령을 받아 commands 에 (받은 시각, 명령)으로 쌓는다. 실제로 움직이는 건 main 루프."""

    def __init__(self):
        self.commands = deque()
        self.client = None
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            print("paho-mqtt 없음: 웹 버튼 없이 키보드만 씀")
            return
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="stillsafe-camera-tilt")
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.reconnect_delay_set(min_delay=1, max_delay=5)
        client.connect_async(os.getenv("MQTT_HOST", "192.168.10.10"), 1883, keepalive=5)
        client.loop_start()
        self.client = client

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        print(f"\r[MQTT] 웹 버튼 연결: {reason_code}")
        client.subscribe(MQTT_TOPIC)            # 다시 연결되면 구독도 다시

    def _on_message(self, client, userdata, msg):
        if msg.retain:                          # 남아 있던 옛 명령은 버림
            return
        cmd = parse_web(msg.payload)
        if cmd is not None:
            self.commands.append((time.monotonic(), cmd))

    def close(self):
        if self.client is not None:
            self.client.loop_stop()
            self.client.disconnect()


def main():
    publish_motion("moving")
    mount = Mount()
    web = WebControl()

    # 초기 위치 이동 후 1초간 안정화
    motion_until = time.monotonic() + 1.0
    last_state_write = 0.0
    deadline = {"pan": 0.0, "tilt": 0.0}
    print("←→/a d = 좌우   ↑↓/w s = 위아래   꾹 누르면 계속 회전")
    print("c = 가운데   q = 종료")

    keyboard_enabled = sys.stdin.isatty()
    fd = None
    old = None

    if keyboard_enabled:
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        tty.setcbreak(fd)
    else:
        print("터미널 없음: MQTT로 카메라 각도를 제어합니다.", flush=True)
    last_print = 0
    try:
        while True:
            t0 = time.time()
            key = read_key(fd) if keyboard_enabled else None
            while key:
                if key == "q":
                    raise KeyboardInterrupt
                if key in KEYMAP:
                    name, direction = KEYMAP[key]
                    first = mount.dir[name] != effective_direction(name, direction)
                    mount.start(name, direction)
                    deadline[name] = t0 + (FIRST_WAIT if first else REPEAT_WAIT)
                elif key == "c":
                    motion_until = center_and_report(mount)
                key = read_key(fd) if keyboard_enabled else None

            while web.commands:                        # 웹 버튼 (키보드와 같은 방식, 나중에 온 쪽을 따름)
                at, cmd = web.commands.popleft()
                if time.monotonic() - at > WEB_HOLD:   # 가운데로 가는 동안 쌓인 옛 명령은 버림
                    continue
                if cmd[0] == "home":
                    motion_until = center_and_report(mount)
                    continue
                _, x, y = cmd
                # KEYMAP 과 같은 뜻: 왼쪽 = ("pan", +1), 위 = ("tilt", -1). 반전은 mount.start 가 한다
                for name, direction in (("pan", -x), ("tilt", y)):
                    if direction:
                        mount.start(name, direction)
                        deadline[name] = t0 + WEB_HOLD
                    else:
                        mount.stop(name)

            for name in ("pan", "tilt"):               # 입력이 끊기면 멈춤
                if mount.dir[name] != 0 and t0 > deadline[name]:
                    mount.stop(name)
            mount.update()

            # 방향 명령이 있으면 이동 중으로 취급한다.
            motion_now = time.monotonic()

            if any(mount.dir.values()):
                motion_until = motion_now + 1.0

            # 0.1초마다 상태 기록
            if motion_now - last_state_write >= 0.1:
                state = (
                    "moving"
                    if motion_now < motion_until
                    else "stationary"
                )
                publish_motion(state, mount)
                last_state_write = motion_now

            if keyboard_enabled and t0 - last_print > 0.2:
                sys.stdout.write(f"\r좌우 {mount.angle['pan']:5.1f}°   위아래 {mount.angle['tilt']:5.1f}°   ")
                sys.stdout.flush()
                last_print = t0
            time.sleep(max(0, TICK - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        web.close()
        publish_motion("unavailable", mount)

        # 아래의 기존 터미널 복구·서보 종료 코드는 유지
        if old is not None:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)  # 터미널 원래대로
        print("\n 중심으로 복귀")
        mount.center(report_motion=False)
        for s in mount.servo.values():
            s.detach()


if __name__ == "__main__":
    main()
