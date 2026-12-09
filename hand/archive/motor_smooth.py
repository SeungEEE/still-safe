"""키보드로 PWM 마운트를 제어하고 각도를 저장하던 초기 실험이다."""

# ===================================================
#  Pi A 카메라 마운트 - 꾹 누르면 부드럽게 회전
#  GPIO12 (32번 핀) = 좌우,  GPIO13 (33번 핀) = 위아래
#
#  ※ 하드웨어 PWM 버전 (config.txt에 pwm-2chan 설정 필요)
#  사용법: python3 -m hand.archive.motor_smooth   (Enter 필요 없음)
#    ← → 또는 a d : 좌우      ↑ ↓ 또는 w s : 위아래
#    꾹 누르고 있으면 계속 부드럽게 돌고, 떼면 멈춤
#    + / - : 속도 조절      c : 가운데      q : 저장 후 종료
# ===================================================
import os
import json
from pathlib import Path
import select
import sys
import termios
import time
import tty
from rpi_hardware_pwm import HardwarePWM



class HWServo:
    """하드웨어 PWM으로 SG90 구동 (소프트웨어 PWM보다 떨림이 훨씬 적음)
    Pi 4: 채널 0 = GPIO12, 채널 1 = GPIO13"""

    def __init__(self, channel):
        self.pwm = HardwarePWM(pwm_channel=channel, hz=50, chip=0)
        self.on = False

    @property
    def angle(self):
        return None

    @angle.setter
    def angle(self, a):
        pulse_ms = 0.5 + (2.4 - 0.5) * a / 180      # 0.5ms ~ 2.4ms
        duty = pulse_ms / 20 * 100                   # 50Hz = 20ms 주기
        if not self.on:
            self.pwm.start(duty)
            self.on = True
        else:
            self.pwm.change_duty_cycle(duty)

    def detach(self):
        if self.on:
            self.pwm.stop()
            self.on = False

MIN_ANG, MAX_ANG = 10, 170      # 안전 범위
TICK = 0.02                     # 0.02초마다 각도 갱신 (초당 50번)
SAVE_FILE = "servo_pos.txt"

# 카메라 프로그램에 모터 상태 전달
STATE_FILE = Path(__file__).resolve().parents[1] / "camera_motion.json"


def publish_motion(state):
    """현재 모터 상태와 Unix 시각을 이전 상태 파일 형식으로 기록한다."""
    data = {
        "state": state,
        "timestamp": time.time(),
    }
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(data),
        encoding="utf-8",
    )
    os.replace(temporary, STATE_FILE)

class Mount:
    """나중에 웹에서도 그대로 쓸 수 있게 만든 마운트 제어 부분"""

    def __init__(self):
        self.servo = {"pan": HWServo(0), "tilt": HWServo(1)}   # GPIO12, GPIO13
        self.angle = {"pan": 90.0, "tilt": 90.0}
        self.dir = {"pan": 0, "tilt": 0}          # -1, 0, +1
        self.since = {"pan": 0.0, "tilt": 0.0}    # 움직이기 시작한 시각
        self.last_move = {"pan": 0.0, "tilt": 0.0}
        self.attached = {"pan": False, "tilt": False}
        self.speed = 40.0                          # 최고 속도 (도/초)
        self.load()

    def load(self):
        if os.path.exists(SAVE_FILE):
            try:
                p, t = open(SAVE_FILE).read().split()
                self.angle = {"pan": float(p), "tilt": float(t)}
            except ValueError:
                pass
        for name in ("pan", "tilt"):               # 하나씩 저장 위치로
            self.servo[name].angle = self.angle[name]
            time.sleep(0.4)
            self.servo[name].detach()

    def save(self):
        open(SAVE_FILE, "w").write(f"{self.angle['pan']:.0f} {self.angle['tilt']:.0f}")

    # 웹 버튼을 누를 때 = start, 뗄 때 = stop 으로 쓰면 됨
    def start(self, name, direction):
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
                if self.attached[name] and now - self.last_move[name] > 0.5:
                    self.servo[name].detach()
                    self.attached[name] = False
                continue
            # 처음엔 천천히 → 0.5초 동안 최고 속도까지 가속 (부드러운 출발)
            ramp = min(1.0, 0.25 + (now - self.since[name]) / 0.5)
            new = self.angle[name] + self.dir[name] * self.speed * ramp * TICK
            new = max(MIN_ANG, min(MAX_ANG, new))
            if new != self.angle[name]:
                self.angle[name] = new
                self.servo[name].angle = new
                self.attached[name] = True
                self.last_move[name] = now

    def center(self):
        for name in ("pan", "tilt"):
            self.angle[name] = 90.0
            self.servo[name].angle = 90
            time.sleep(0.4)
            self.servo[name].detach()
            self.attached[name] = False


# ---------------- 키보드 (터미널) 부분 ----------------
# 터미널은 "키를 뗐다"는 신호가 없어서, 키 반복 입력이 끊기면 뗀 걸로 봄
KEYMAP = {
    "a": ("pan", +1), "d": ("pan", -1), "w": ("tilt", -1), "s": ("tilt", +1),
    "\x1b[D": ("pan", +1), "\x1b[C": ("pan", -1),      # ← →
    "\x1b[A": ("tilt", -1), "\x1b[B": ("tilt", +1),    # ↑ ↓
}
FIRST_WAIT = 0.55   # 처음 누른 뒤 키 반복이 시작될 때까지 기다리는 시간
REPEAT_WAIT = 0.12  # 키 반복 중에 이 시간 동안 입력 없으면 뗀 걸로 봄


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


def main():
    # 시작 시 저장 각도로 이동하므로 먼저 이동 상태 알림
    publish_motion("moving")
    m = Mount()
    motion_until = time.monotonic() + 1.0
    last_state_write = 0.0
    deadline = {"pan": 0.0, "tilt": 0.0}
    print("←→/a d = 좌우   ↑↓/w s = 위아래   꾹 누르면 계속 회전")
    print("+ / - = 속도   c = 가운데   q = 저장 후 종료")

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)                                  # Enter 없이 키 바로 읽기
    last_print = 0
    try:
        while True:
            t0 = time.time()
            key = read_key(fd)
            while key:
                if key == "q":
                    raise KeyboardInterrupt
                if key in KEYMAP:
                    name, d = KEYMAP[key]
                    first = m.dir[name] != d
                    m.start(name, d)
                    deadline[name] = t0 + (FIRST_WAIT if first else REPEAT_WAIT)
                elif key in ("+", "="):
                    m.speed = min(90, m.speed + 10); print(f"\r속도 {m.speed:.0f}°/초      ")
                elif key == "-":
                    m.speed = max(10, m.speed - 10); print(f"\r속도 {m.speed:.0f}°/초      ")
                elif key == "c":
                    publish_motion("moving")
                    m.center()
                    motion_until = time.monotonic() + 1.0
                key = read_key(fd)

            for name in ("pan", "tilt"):               # 입력이 끊기면 멈춤
                if m.dir[name] != 0 and t0 > deadline[name]:
                    m.stop(name)

            # 명령 종료 후에도 1초 동안은 이동·안정화 중으로 취급
            motion_now = time.monotonic()
            if any(m.dir.values()):
                motion_until = motion_now + 1.0

            if motion_now - last_state_write >= 0.1:
                state = (
                    "moving"
                    if motion_now < motion_until
                    else "stationary"
                )
                publish_motion(state)
                last_state_write = motion_now

            if t0 - last_print > 0.2:
                sys.stdout.write(f"\r좌우 {m.angle['pan']:5.1f}°   위아래 {m.angle['tilt']:5.1f}°   ")
                sys.stdout.flush()
                last_print = t0
            time.sleep(max(0, TICK - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        publish_motion("unavailable")
        termios.tcsetattr(fd, termios.TCSADRAIN, old)  # 터미널 원래대로
        m.save()
        for s in m.servo.values():
            s.detach()
        print(f"\n저장 완료: 좌우 {m.angle['pan']:.0f}°, 위아래 {m.angle['tilt']:.0f}°")


if __name__ == "__main__":
    main()
