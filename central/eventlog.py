"""사건 기록 (7단계).

- 날짜별 CSV 파일(logs/2026-12-02.csv)에 한 줄씩 남긴다. 엑셀로 열 수 있게 UTF-8(BOM)으로 쓴다.
- 최근 기록(KEEP 개)과 오늘 요약(위험 몇 번 등)을 들고 있다가 snapshot() 으로 내준다 (화면용 MQTT 발행).
- 중앙이 다시 켜지면 오늘 파일을 읽어서 최근 기록과 요약을 이어 간다.
- 메인 루프에서만 부른다 (스레드 하나라서 파일 쓰기가 섞이지 않는다).
- 파일을 못 써도(SD 카드 문제 등) 출력만 하고 중앙은 계속 돈다.

한 줄: time(로컬 시각), kind, level, code, detail
  kind   start 중앙 켜짐 / level 단계 변화 / device 장치 끊김·복구 / restart 재가동 결과 / machine 모터·잠금 / esp32 ESP32 오류
  code   kind 마다: level 은 이유(hand_inner ...), device 는 hand_lost ..., restart 는 ok 또는 거부 이유 ...
  detail 덧붙임: level 은 겹친 이유 전부(쉼표), restart 는 누가(mqtt/switch)
"""

import csv
import os
import time
from collections import deque

FIELDS = ["time", "kind", "level", "code", "detail"]
KEEP = 50          # 화면에 보낼 최근 기록 수
KEEP_DAYS = 30     # 이보다 오래된 날짜 파일은 켤 때 지운다


def count_key(row):
    """오늘 요약에서 셀 항목 (세지 않으면 None)."""
    kind, code = row["kind"], row["code"]
    if kind == "level":
        return {"3": "danger", "2": "warning", "1": "caution"}.get(row["level"])
    if kind == "restart":
        return "restart_ok" if code == "ok" else "restart_fail"
    if kind == "device" and code.endswith("_lost"):
        return "device_lost"
    return None


class EventLog:
    def __init__(self, folder):
        self.folder = folder
        self.recent = deque(maxlen=KEEP)
        self.counts = {}
        self.date = time.strftime("%Y-%m-%d")
        self.changed = True        # 켜자마자 한 번 발행
        try:
            os.makedirs(folder, exist_ok=True)
            self._remove_old()
            self._load(self.date)
        except OSError as e:
            print("기록 폴더 문제:", e)

    def _path(self, date):
        return os.path.join(self.folder, f"{date}.csv")

    def _remove_old(self):
        limit = time.strftime("%Y-%m-%d", time.localtime(time.time() - KEEP_DAYS * 86400))
        for name in os.listdir(self.folder):
            if name.endswith(".csv") and name[:-4] < limit:
                os.remove(os.path.join(self.folder, name))
                print("오래된 기록 지움:", name)

    def _load(self, date):
        path = self._path(date)
        if not os.path.exists(path):
            return
        try:
            with open(path, newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    if all(k in row and row[k] is not None for k in FIELDS):
                        self._remember(row)
        except (OSError, csv.Error, UnicodeDecodeError) as e:
            print("기록 읽기 실패:", path, e)
        print(f"오늘 기록 {len(self.recent)}개 이어 감:", path)

    def _remember(self, row):
        self.recent.append(row)
        key = count_key(row)
        if key:
            self.counts[key] = self.counts.get(key, 0) + 1

    def add(self, kind, code, level=None, detail=""):
        now = time.localtime()
        date = time.strftime("%Y-%m-%d", now)
        if date != self.date:              # 자정이 지나면 요약을 새로 센다 (최근 기록은 이어서 보여 줌)
            self.date = date
            self.counts = {}
        row = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S", now),
            "kind": kind,
            "level": "" if level is None else str(level),
            "code": code,
            "detail": detail,
        }
        self._remember(row)
        self.changed = True

        path = self._path(date)
        try:
            new = not os.path.exists(path)
            # BOM 은 파일 맨 앞에 한 번만 (이어 쓸 때 utf-8-sig 로 열면 중간에 또 들어간다)
            with open(path, "a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                if new:
                    w.writeheader()
                w.writerow(row)
        except OSError as e:
            print("기록 쓰기 실패:", e)

    def snapshot(self):
        """화면용: 오늘 요약 + 최근 기록 (오래된 것부터)."""
        return {
            "v": 1,
            "date": self.date,
            "counts": dict(self.counts),
            "events": [
                {**r, "level": int(r["level"]) if r["level"].isdigit() else None}
                for r in self.recent
            ],
        }
