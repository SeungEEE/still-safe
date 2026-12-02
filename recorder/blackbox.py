"""블랙박스(위험 순간 앞뒤 녹화) 로직 (네트워크, MQTT 없이 시험할 수 있는 부분).

- read_frames: MJPEG 스트림(common/mjpeg.py 형식: --FRAME + Content-Length)에서 JPEG 를 잘라 냄
- FrameStore: 카메라 하나의 링 버퍼 (평소 최근 PRE_SEC 만) + 녹화 중이면 계속 모음
- Blackbox:   중앙 단계를 보고 사건 시작/끝을 정함 (3단계로 올라갈 때 시작, 내려간 뒤 POST_SEC 뒤 끝, 최대 MAX_SEC)
- save_event: 사건을 사진 묶음 + index.json 으로 저장 (임시 폴더에 다 쓰고 이름 바꾸기)
- cleanup:    보관 기간, 용량 정리

시각은 모두 밖에서 넣는다 (시험에서 시간을 마음대로 돌리려고).
시험: python -m recorder.blackbox
"""

import json
import os
import re
import shutil
import threading
import time
from collections import deque

EVENT_ID = re.compile(r"\d{4}-\d{2}-\d{2}_\d{6}_[a-z0-9_]+")   # 2026-12-02_143011_hand_inner
TMP_PREFIX = ".tmp-"


# ---------- 스트림 자르기 ----------

def read_frames(stream, max_len=2_000_000):
    """multipart/x-mixed-replace 스트림에서 JPEG 바이트를 하나씩 돌려준다.
    stream: readline(), read(n) 이 되는 것 (urlopen 응답, BufferedReader).
    부분 머리에 Content-Length 가 없거나 이상하면 그 부분은 건너뛴다. 스트림이 끝나면 멈춘다."""
    while True:
        line = stream.readline()
        if not line:
            return
        if not line.startswith(b"--"):
            continue                                  # 경계 줄을 찾을 때까지 (앞의 빈 줄 등)
        length = None
        while True:                                   # 부분 머리 (빈 줄까지)
            h = stream.readline()
            if not h:
                return
            h = h.strip()
            if not h:
                break
            name, _, value = h.partition(b":")
            if name.strip().lower() == b"content-length":
                try:
                    length = int(value.strip())
                except ValueError:
                    length = None
        if length is None or not 0 < length <= max_len:
            continue
        data = stream.read(length)
        if len(data) < length:
            return                                    # 중간에 끊김
        yield data


# ---------- 카메라 하나의 사진 보관 ----------

class FrameStore:
    """평소에는 최근 pre_sec 만 들고 있고, 녹화 중이면 시작 시점의 링 버퍼 + 그 뒤 사진을 모두 모은다.
    카메라 스레드가 add(), 메인이 start/stop 을 부르므로 잠금으로 보호한다."""

    def __init__(self, pre_sec, fps):
        self.pre_sec = pre_sec
        self.gap = 1.0 / fps
        self.ring = deque()
        self.capture = None          # 녹화 중이면 [(t, jpeg), ...]
        self.last_slot = None
        self.lock = threading.Lock()

    def add(self, t, jpeg):
        """받은 사진. fps 에 맞게 솎아 내고 보관한다. 남겼으면 True.
        "앞 사진과 gap 이상 차이"로 고르면 간격이 들쭉날쭉할 때 장수가 모자란다.
        그래서 시간을 gap 칸으로 나누고 칸마다 처음 온 한 장만 남긴다."""
        with self.lock:
            slot = int(t / self.gap)
            if slot == self.last_slot:
                return False
            self.last_slot = slot
            self.ring.append((t, jpeg))
            while self.ring and self.ring[0][0] < t - self.pre_sec:
                self.ring.popleft()
            if self.capture is not None:
                self.capture.append((t, jpeg))
            return True

    def start_capture(self):
        with self.lock:
            self.capture = list(self.ring)   # 직전 pre_sec

    def stop_capture(self):
        with self.lock:
            frames, self.capture = self.capture or [], None
            return frames


# ---------- 사건 규칙 ----------

class Blackbox:
    """중앙 단계를 받아 사건을 시작하고 끝낸다.
    - 켜자마자 받은 첫 상태는 기준으로만 쓴다 (부팅 때의 장치 오류 3단계는 녹화하지 않음)
    - 3 이 아닌 단계 → 3: 사건 시작 (녹화 중이면 같은 사건으로 이어 붙임)
    - 3 에서 내려간 뒤 post_sec 가 지나면 끝, 전체(직전 포함)가 max_sec 가 되면 끝
    - entries: 사건 안의 3단계 진입 시각 전부 (3 으로 올라감, 또는 3 에서 이유가 바뀜).
      중앙이 기록 CSV 에 3단계 줄을 남기는 기준(단계·이유가 바뀔 때)과 같아서, 웹이 기록 줄과 녹화를 이 시각으로 잇는다."""

    def __init__(self, stores, pre_sec, post_sec, max_sec):
        self.stores = stores           # {"cam_a": FrameStore, ...}
        self.pre_sec, self.post_sec, self.max_sec = pre_sec, post_sec, max_sec
        self.prev = None               # 지난번 단계
        self.prev_reason = None
        self.event = None              # 녹화 중인 사건 (dict)

    def on_state(self, level, reason, now):
        prev, self.prev = self.prev, level
        prev_reason, self.prev_reason = self.prev_reason, reason
        if prev is None:
            return
        if level == 3 and prev != 3 and self.event is None:
            for s in self.stores.values():
                s.start_capture()
            self.event = {"trigger": now, "reason": reason, "reasons": [reason], "entries": [now], "safe_since": None}
        elif self.event is not None:
            if level == 3:
                self.event["safe_since"] = None
                if prev != 3 or reason != prev_reason:      # 녹화 중 다시 3단계 / 3단계 안에서 이유가 바뀜
                    self.event["entries"].append(now)
                if reason not in self.event["reasons"]:
                    self.event["reasons"].append(reason)
            elif self.event["safe_since"] is None:
                self.event["safe_since"] = now

    @property
    def recording(self):
        return self.event is not None

    def tick(self, now):
        """끝난 사건이 있으면 돌려준다 (사진 포함), 아니면 None."""
        e = self.event
        if e is None:
            return None
        ended_safe = e["safe_since"] is not None and now - e["safe_since"] >= self.post_sec
        too_long = now - (e["trigger"] - self.pre_sec) >= self.max_sec
        if not (ended_safe or too_long):
            return None
        self.event = None
        return {**e, "end": now, "cut": too_long and not ended_safe,
                "frames": {name: s.stop_capture() for name, s in self.stores.items()}}


# ---------- 저장 ----------

def event_id(trigger, reason):
    safe = re.sub(r"[^a-z0-9_]", "_", reason.lower()) or "event"
    return time.strftime("%Y-%m-%d_%H%M%S", time.localtime(trigger)) + "_" + safe


def save_event(root, ev, fps):
    """사건을 root/<id>/ 에 저장하고 id 를 돌려준다. 임시 폴더에 다 쓴 뒤 이름을 바꿔서,
    웹이 반쯤 쓴 사건을 보지 않게 한다. 같은 id 가 있으면 _2, _3 을 붙인다."""
    base = event_id(ev["trigger"], ev["reason"])
    eid, n = base, 2
    while os.path.exists(os.path.join(root, eid)):
        eid, n = f"{base}_{n}", n + 1
    tmp = os.path.join(root, TMP_PREFIX + eid)
    os.makedirs(tmp, exist_ok=True)
    try:
        cams, ts = {}, []
        for name, frames in ev["frames"].items():
            os.makedirs(os.path.join(tmp, name), exist_ok=True)
            cams[name] = []
            for i, (t, jpeg) in enumerate(frames, 1):
                f = f"{i:06d}.jpg"
                with open(os.path.join(tmp, name, f), "wb") as fp:
                    fp.write(jpeg)
                cams[name].append({"f": f, "t": round(t, 3)})
                ts.append(t)
        info = {
            "v": 1, "id": eid, "reason": ev["reason"], "reasons": ev["reasons"],
            "trigger": round(ev["trigger"], 3),
            "start": round(min(ts), 3) if ts else round(ev["trigger"], 3),
            "end": round(max(ts), 3) if ts else round(ev["end"], 3),
            "entries": [round(t, 3) for t in ev.get("entries", [ev["trigger"]])],
            "fps": fps, "cut": ev["cut"], "cams": cams,
        }
        with open(os.path.join(tmp, "index.json"), "w", encoding="utf-8") as fp:
            json.dump(info, fp, ensure_ascii=False)
        # 웹 서버 목록용 작은 요약 (사건이 수백 개여도 사진 목록이 든 index.json 을 다 읽지 않게)
        meta = {k: info[k] for k in ("v", "id", "reason", "trigger", "start", "end", "entries")}
        with open(os.path.join(tmp, "meta.json"), "w", encoding="utf-8") as fp:
            json.dump(meta, fp, ensure_ascii=False)
        os.rename(tmp, os.path.join(root, eid))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return eid


# ---------- 보관 정리 ----------

def dir_size(path):
    total = 0
    for dirpath, _, names in os.walk(path):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(dirpath, n))
            except OSError:
                pass
    return total


def cleanup(root, now, keep_days, max_bytes, remove_tmp=False):
    """오래된 사건(keep_days)과 용량 초과(max_bytes, 오래된 것부터)를 지운다. 지운 id 목록을 돌려준다.
    remove_tmp: 켤 때만 True (저장하다 끊긴 임시 폴더 정리. 저장은 메인 스레드에서만 하므로 그때는 겹치지 않음)."""
    removed = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return removed
    if remove_tmp:
        for n in names:
            if n.startswith(TMP_PREFIX):
                shutil.rmtree(os.path.join(root, n), ignore_errors=True)
    events = [n for n in names if EVENT_ID.fullmatch(n) and os.path.isdir(os.path.join(root, n))]
    limit = time.strftime("%Y-%m-%d", time.localtime(now - keep_days * 86400))
    keep = []
    for n in events:                                   # 이름이 날짜로 시작해서 정렬 = 오래된 순
        if n[:10] < limit:
            shutil.rmtree(os.path.join(root, n), ignore_errors=True)
            removed.append(n)
        else:
            keep.append(n)
    sizes = {n: dir_size(os.path.join(root, n)) for n in keep}
    total = sum(sizes.values())
    for n in keep:
        if total <= max_bytes:
            break
        shutil.rmtree(os.path.join(root, n), ignore_errors=True)
        total -= sizes[n]
        removed.append(n)
    return removed


# ---------- 시험 ----------

if __name__ == "__main__":
    import io
    import random
    import tempfile

    ok = fail = 0

    def check(desc, cond):
        global ok, fail
        if cond:
            ok += 1
        else:
            fail += 1
            print("실패:", desc)

    # 1) 스트림 자르기: 데이터가 아무 데서나 잘려 와도 (작은 조각으로 읽는 원본)
    class Chunky(io.RawIOBase):
        def __init__(self, data, seed):
            self.data, self.pos, self.rng = data, 0, random.Random(seed)
        def readable(self):
            return True
        def readinto(self, b):
            n = min(len(b), self.rng.randint(1, 7), len(self.data) - self.pos)
            b[:n] = self.data[self.pos:self.pos + n]
            self.pos += n
            return n

    jpgs = [b"\xff\xd8" + bytes([i]) * (50 + i) + b"\xff\xd9" for i in range(5)]
    raw = b"".join(b"--FRAME\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n%s\r\n" % (len(j), j) for j in jpgs)
    for seed in range(5):
        got = list(read_frames(io.BufferedReader(Chunky(raw, seed), buffer_size=8)))
        check(f"조각난 스트림 {seed}", got == jpgs)
    bad = b"--FRAME\r\nContent-Type: image/jpeg\r\n\r\nxxxx\r\n" + raw          # 길이 없는 부분은 건너뜀
    check("Content-Length 없는 부분 건너뜀", list(read_frames(io.BytesIO(bad))) == jpgs)
    check("중간에 끊긴 마지막 사진은 버림", list(read_frames(io.BytesIO(raw[:-30]))) == jpgs[:4])

    # 2) 링 버퍼: 초당 5장으로 솎고, 최근 10초만
    s = FrameStore(pre_sec=10, fps=5)
    for i in range(300):                                  # 30fps 로 10초
        s.add(100 + i / 30, b"x")
    check("초당 5장으로 솎음", 49 <= len(s.ring) <= 51)
    for i in range(300, 900):                             # 20초 더
        s.add(100 + i / 30, b"x")
    check("최근 10초만", s.ring[-1][0] - s.ring[0][0] <= 10.0 and len(s.ring) <= 51)

    # 3) 사건 규칙 (가짜 시계)
    def run(script, pre=10, post=10, mx=60, fps=5):
        """script: [(시각, 단계, 이유)]. 0.2초마다 사진을 넣으며 진행. 끝난 사건 목록."""
        st = {"cam_a": FrameStore(pre, fps), "cam_b": FrameStore(pre, fps)}
        bb = Blackbox(st, pre, post, mx)
        evs, it, t = [], iter(sorted(script)), 0.0
        nxt = next(it, None)
        while t <= 200:
            for s_ in st.values():
                s_.add(t, b"j")
            while nxt is not None and nxt[0] <= t:
                bb.on_state(nxt[1], nxt[2], t)
                nxt = next(it, None)
            e = bb.tick(t)
            if e:
                evs.append(e)
            t = round(t + 0.2, 1)
        return evs

    e = run([(0, 0, "safe"), (30, 3, "hand_inner"), (35, 0, "safe")])
    check("사건 하나", len(e) == 1)
    fa = e[0]["frames"]["cam_a"]
    check("직전 10초 포함", fa[0][0] <= 20.2 and fa[0][0] >= 19.8)
    check("내려간 뒤 10초에서 끝", abs(e[0]["end"] - 45) < 0.3 and abs(fa[-1][0] - 45) < 0.3)
    check("두 카메라 모두", len(e[0]["frames"]["cam_b"]) == len(fa))

    e = run([(0, 3, "device_error"), (5, 0, "safe")])
    check("켜자마자 3단계는 녹화 안 함", e == [])

    e = run([(0, 0, "safe"), (30, 3, "hand_inner"), (100, 0, "safe")])
    check("최대 60초에서 끊음", len(e) == 1 and abs(e[0]["end"] - 80) < 0.3 and e[0]["cut"])

    e = run([(0, 0, "safe"), (30, 3, "hand_inner"), (33, 2, "hand_middle"), (38, 3, "fall"), (40, 0, "safe")])
    check("직후 구간에 다시 3단계면 이어 붙임", len(e) == 1 and e[0]["reasons"] == ["hand_inner", "fall"] and abs(e[0]["end"] - 50) < 0.3)

    e = run([(0, 0, "safe"), (30, 3, "hand_inner"), (32, 0, "safe"), (60, 3, "fall"), (62, 0, "safe")])
    check("떨어진 두 사건은 따로", len(e) == 2 and e[1]["reason"] == "fall")

    e = run([(0, 0, "safe"), (30, 3, "hand_inner"), (31, 3, "fall"), (33, 0, "safe")])
    check("3단계 안에서 이유가 바뀌면 이유 추가", len(e) == 1 and e[0]["reasons"] == ["hand_inner", "fall"])
    check("진입 시각: 처음 + 이유 바뀜", [round(x, 1) for x in e[0]["entries"]] == [30.0, 31.0])

    e = run([(0, 0, "safe"), (30, 3, "hand_inner"), (33, 2, "hand_middle"), (38, 3, "hand_inner"), (40, 0, "safe")])
    check("진입 시각: 녹화 중 다시 3단계 (같은 이유여도)", [round(x, 1) for x in e[0]["entries"]] == [30.0, 38.0])
    e = run([(0, 0, "safe"), (30, 3, "hand_inner"), (31, 3, "hand_inner"), (33, 0, "safe")])
    check("진입 시각: 같은 3단계가 이어지면 하나", [round(x, 1) for x in e[0]["entries"]] == [30.0])

    # 4) 저장 + 보관 정리
    with tempfile.TemporaryDirectory() as root:
        ev = {"trigger": time.time(), "reason": "hand_inner", "reasons": ["hand_inner"], "end": time.time() + 10,
              "cut": False, "frames": {"cam_a": [(1.0, b"A1"), (1.2, b"A2")], "cam_b": [(1.1, b"B1")]}}
        eid = save_event(root, ev, 5)
        d = os.path.join(root, eid)
        info = json.load(open(os.path.join(d, "index.json"), encoding="utf-8"))
        check("저장: 폴더 이름 규칙", EVENT_ID.fullmatch(eid) is not None)
        check("저장: 사진과 목록", open(os.path.join(d, "cam_a", "000002.jpg"), "rb").read() == b"A2"
              and [x["f"] for x in info["cams"]["cam_a"]] == ["000001.jpg", "000002.jpg"] and info["start"] == 1.0)
        check("저장: 임시 폴더 안 남음", not any(n.startswith(TMP_PREFIX) for n in os.listdir(root)))
        meta = json.load(open(os.path.join(d, "meta.json"), encoding="utf-8"))
        check("저장: meta.json (목록용 요약, 진입 시각)", meta["id"] == eid and meta["entries"] == [round(ev["trigger"], 3)]
              and "cams" not in meta and info["entries"] == meta["entries"])
        eid2 = save_event(root, ev, 5)
        check("같은 이름이면 _2", eid2 == eid + "_2")

        old = time.strftime("%Y-%m-%d", time.localtime(time.time() - 40 * 86400)) + "_101010_fall"
        os.makedirs(os.path.join(root, old, "cam_a"))
        os.makedirs(os.path.join(root, TMP_PREFIX + "x"))
        rm = cleanup(root, time.time(), keep_days=30, max_bytes=10**9, remove_tmp=True)
        check("30일 지난 사건 삭제", rm == [old] and not os.path.exists(os.path.join(root, old)))
        check("켤 때 임시 폴더 삭제", not os.path.exists(os.path.join(root, TMP_PREFIX + "x")))
        rm = cleanup(root, time.time(), keep_days=30, max_bytes=dir_size(os.path.join(root, eid2)))
        check("용량 넘으면 오래된 것부터", rm == [eid] and os.path.exists(os.path.join(root, eid2)))

    print(f"통과 {ok} / 전체 {ok + fail}")
