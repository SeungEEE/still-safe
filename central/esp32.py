"""Pi C <-> ESP32 시리얼 통신 (통신 약속 6장).

- 보내기(send)는 메인 루프에서만 부른다. 쓰는 곳이 하나라서 명령이 섞이지 않는다.
- 받기는 별도 스레드가 한 줄씩 읽어서 상태(motor, latched, last_pong)에 저장한다.
- USB 가 빠지거나 포트가 없어도 프로그램은 죽지 않는다. alive 가 False 가 되고,
  메인 루프가 잠시 뒤 다시 연다. 그동안 모터는 ESP32 워치독이 멈춘다.

port 에는 진짜 포트(/dev/ttyUSB0) 또는 가짜 ESP32 주소(socket://127.0.0.1:7000)를 쓴다.
"""

import threading
import time
from collections import deque

import serial

BAUD = 115200
RESET_WAIT_SEC = 2   # 포트를 열면 ESP32 가 재부팅되므로 기다린다
# 재가동(UNLOCK, START)을 ESP32 가 거부할 때 보내는 이유 (펌웨어 unlock(), startMotor())
RESTART_ERRS = {"still_danger", "heartbeat_lost", "start_blocked", "switch_off"}


class Esp32:
    def __init__(self, port):
        self.port = port
        self.ser = None
        self.alive = False       # 지금 포트가 열려 있고 읽기 스레드가 도는지
        self.last_open_try = 0

        # ESP32 가 알려준 상태 (아직 모르면 None)
        self.motor = None
        self.latched = None
        self.last_pong = 0
        self.start_requested = False   # 시작 스위치(SWITCH:START)가 눌림. 메인 루프가 처리하고 False 로 되돌림
        self.motor_on_at = 0           # 마지막으로 MOTOR:1 을 받은 시각 (재가동 성공 확인용)
        self.restart_err = None        # expect_restart() 뒤 처음 받은 재가동 거부 이유 (RESTART_ERRS)
        self.errors = deque(maxlen=20) # 받은 ERR 이유. 받는 스레드가 넣고 메인 루프가 꺼내 기록한다

    def open(self):
        """포트를 연다. 성공하면 True."""
        self.last_open_try = time.time()
        try:
            self.ser = serial.serial_for_url(self.port, BAUD, timeout=0.1)
        except (serial.SerialException, OSError) as e:
            print("ESP32 포트 열기 실패:", self.port, e)
            self.ser = None
            return False

        print("ESP32 포트 열림:", self.port)
        time.sleep(RESET_WAIT_SEC)
        self.ser.reset_input_buffer()            # 재부팅 중 찍힌 글자는 버림
        self.alive = True
        threading.Thread(target=self._read_loop, args=(self.ser,), daemon=True).start()
        return True

    def close(self):
        # 표시를 먼저 지운다: 읽기 스레드가 닫힌 포트 오류를 보더라도 자기 포트가 아님을 알게
        ser, self.ser = self.ser, None
        self.alive = False
        if ser is not None:
            try:
                ser.close()
            except (serial.SerialException, OSError):
                pass

    def expect_restart(self):
        """UNLOCK, START 를 보내기 직전에 부른다. 이후 처음 오는 거부 이유를 restart_err 에 남긴다."""
        self.restart_err = None

    def send(self, line):
        """한 줄 보낸다. 실패하면 False (연결을 닫고, 메인 루프가 다시 연다)."""
        ser = self.ser                            # 읽기 스레드가 None 으로 바꿔도 안전하게 먼저 쥐어 둠
        if not self.alive or ser is None:
            return False
        try:
            ser.write((line + "\n").encode())
            return True
        except (serial.SerialException, OSError) as e:
            print("ESP32 보내기 실패:", e)
            self.close()
            return False

    def _read_loop(self, ser):
        """받는 스레드: 한 줄씩 읽어서 상태에 저장한다."""
        while self.alive and ser is self.ser:
            try:
                raw = ser.readline()
            except (serial.SerialException, OSError) as e:
                # 메인 루프가 닫고 새로 연 뒤라면 옛 포트의 오류이므로 새 포트는 건드리지 않는다
                if ser is self.ser:
                    print("ESP32 읽기 실패:", e)
                    self.close()
                return
            if not raw:
                continue                          # timeout: 아직 온 줄 없음
            line = raw.decode(errors="replace").strip()
            if line:
                self._handle(line)

    def _handle(self, line):
        if line == "PONG":
            self.last_pong = time.time()
        elif line.startswith("MOTOR:"):
            motor = line[6:] == "1"
            if motor:
                self.motor_on_at = time.time()
            if motor != self.motor:
                print("ESP32 모터:", "동작" if motor else "정지")
            self.motor = motor
        elif line.startswith("LATCH:"):
            latched = line[6:] == "1"
            if latched != self.latched:
                print("ESP32 잠금:", "잠김" if latched else "풀림")
            self.latched = latched
        elif line == "SWITCH:START":
            print("ESP32: 시작 스위치")
            self.start_requested = True
        else:
            # ERR:..., SWITCH:A/B, BACKUP:... 은 출력만. 재가동 거부 이유는 첫 번째 것을 남긴다
            # (UNLOCK 이 거부되면 still_danger 다음에 start_blocked 가 오므로 앞의 것이 진짜 이유)
            print("ESP32:", line)
            if line.startswith("ERR:"):
                self.errors.append(line[4:40])
                if line[4:] in RESTART_ERRS and self.restart_err is None:
                    self.restart_err = line[4:]
