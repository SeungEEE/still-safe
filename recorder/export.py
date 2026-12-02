"""블랙박스(위험 순간 앞뒤 녹화) 사건을 mp4 로 내보내기.

  ┌───────────────┬───────────────┐
  │ 손 감지 · Pi A │ 쓰러짐 감지 · Pi B│   1280×480 (카메라마다 640×480)
  └───────────────┴───────────────┘
   14:31:05 · 사건 3.0초 전              아래 자막 (사건 순간 ±1초는 빨강)

- 고르기 규칙(timeline)은 웹 재생 창(web/src/clipframes.ts)과 똑같다. 바꾸면 둘 다 바꾼다.
    0.2초 칸마다, 카메라별로 그 시각 바로 전(같거나 이전) 사진. 없으면 바로 다음 사진.
    고른 사진이 그 시각과 1초 넘게 떨어져 있으면 "gap"(영상 끊김), 카메라가 아예 없으면 "missing"(녹화 없음).
- 상태 파일 recordings/<id>/export.json: queued / running / done / failed / unavailable (웹 서버가 읽어 재생 창에 전달)
- 변환은 한 번에 하나: recorder 자동 변환과 수동 명령이 같은 잠금(recordings/.export.lock)을 쓴다.
- ffmpeg 는 우선순위를 낮춰서(nice) 돌린다. 실행 파일은 REC_FFMPEG 또는 PATH 의 ffmpeg.

수동: python -m recorder.export <사건 id> [--force]
시험: python -m recorder.export --test
"""

import json
import os
import shutil
import subprocess
import sys
import time

STEP_MS = 200        # 0.2초 칸 (초당 5장)
GAP_MS = 1000        # 고른 사진이 이보다 멀면 끊김
RED_MS = 1000        # 사건 순간 ±1초는 자막 빨강
NOW_MS = 150         # 이 안이면 "사건 순간"
TIMEOUT_SEC = 120    # ffmpeg 최대 시간
LOCK_WAIT_SEC = 300  # 수동 명령이 잠금을 기다리는 최대 시간
CAMS = ("cam_a", "cam_b")
CAM_W, CAM_H, BAR_H = 640, 480, 60
FONT = os.getenv("REC_FONT", "Noto Sans CJK KR")
STATES = ("queued", "running", "done", "failed", "unavailable")


def ffmpeg_path():
    return os.getenv("REC_FFMPEG") or shutil.which("ffmpeg")


# ---------- 고르기 규칙 (web/src/clipframes.ts 와 같아야 함) ----------

def ms(t):
    return int(round(t * 1000))


def select(frames, at_ms):
    """frames: [(t_ms, 파일 이름)] 시각 순. 그 시각에 보여 줄 사진 이름, 또는 "missing" / "gap"."""
    if not frames:
        return "missing"
    lo, hi, ans = 0, len(frames) - 1, -1
    while lo <= hi:                      # 같거나 이전 중 마지막
        mid = (lo + hi) // 2
        if frames[mid][0] <= at_ms:
            ans, lo = mid, mid + 1
        else:
            hi = mid - 1
    t, f = frames[ans] if ans >= 0 else frames[0]   # 첫 사진보다 이르면 첫 사진
    return f if abs(at_ms - t) <= GAP_MS else "gap"


def rel_label(d_ms):
    """사건 기준 상대 시각 글자 (재생 창과 같음)."""
    if abs(d_ms) < NOW_MS:
        return "사건 순간"
    # 0.1초 단위 반올림을 정수로 (소수 반올림은 파이썬과 자바스크립트가 달라서: 9.25 → 9.2 / 9.3)
    tenth = (abs(d_ms) + 50) // 100
    return f"사건 {tenth // 10}.{tenth % 10}초 {'전' if d_ms < 0 else '후'}"


def timeline(info):
    """[{"t": ms, "rel": 글자, "red": bool, "cam_a": 이름|missing|gap, "cam_b": ...}] 0.2초 칸마다."""
    start, end, trig = ms(info["start"]), ms(info["end"]), ms(info["trigger"])
    frames = {c: sorted((ms(x["t"]), x["f"]) for x in info.get("cams", {}).get(c, [])) for c in CAMS}
    out = []
    n = max(0, (end - start) // STEP_MS) + 1
    for k in range(n):
        t = start + k * STEP_MS
        d = t - trig
        out.append({"t": t, "rel": rel_label(d), "red": abs(d) <= RED_MS, **{c: select(frames[c], t) for c in CAMS}})
    return out


# ---------- ffmpeg 입력 만들기 ----------

def ass_time(ms_):
    cs = ms_ // 10
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def build_ass(rows):
    """아래 자막 + 끊김/녹화 없음 표시."""
    w, h = CAM_W * 2, CAM_H + BAR_H
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Bar,{FONT},26,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,2,10,10,16,1
Style: Red,{FONT},26,&H005244F0,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,2,10,10,16,1
Style: Note,{FONT},24,&H00C1B8B0,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    base = rows[0]["t"] if rows else 0
    for r in rows:
        s, e = ass_time(r["t"] - base), ass_time(r["t"] - base + STEP_MS)
        clock = time.strftime("%H:%M:%S", time.localtime(r["t"] / 1000))
        lines.append(f"Dialogue: 0,{s},{e},{'Red' if r['red'] else 'Bar'},,0,0,0,,{clock} · {r['rel']}")
        for i, c in enumerate(CAMS):
            if r[c] in ("missing", "gap"):
                text = "녹화 없음" if r[c] == "missing" else "영상 끊김"
                lines.append(f"Dialogue: 1,{s},{e},Note,,0,0,0,,{{\\pos({CAM_W * i + CAM_W // 2},{CAM_H // 2})}}{text}")
    return head + "\n".join(lines) + "\n"


def build_concat(rows, cam, black):
    """ffmpeg concat 입력 목록 (작업 폴더 기준 상대 경로). 끊김/없음은 검은 사진."""
    out = ["ffconcat version 1.0"]
    for r in rows:
        f = r[cam]
        path = black if f in ("missing", "gap") else f"../{cam}/{f}"
        out += [f"file '{path}'", f"duration {STEP_MS / 1000:.1f}"]
    if rows:                                   # 마지막 사진도 길이만큼 보이게 (concat 규칙)
        out.append(out[-2])
    return "\n".join(out) + "\n"


# ---------- 상태 파일 ----------

def status_path(d):
    return os.path.join(d, "export.json")


def write_status(d, state, **kw):
    data = {"state": state, "reason": kw.get("reason"), "updated": round(time.time(), 1),
            "sec": kw.get("sec"), "size": kw.get("size")}
    tmp = os.path.join(d, f".export.json.tmp-{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, status_path(d))


def read_status(d):
    try:
        with open(status_path(d), encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) and s.get("state") in STATES else None
    except (OSError, ValueError):
        return None


# ---------- 잠금 (자동, 수동 공용) ----------

class ExportLock:
    """recordings/.export.lock 에 OS 파일 잠금. 프로세스가 죽으면 OS 가 풀어 준다."""

    def __init__(self, root, wait_sec):
        self.path = os.path.join(root, ".export.lock")
        self.wait_sec = wait_sec
        self.f = None

    def __enter__(self):
        self.f = open(self.path, "a+")
        deadline = time.time() + self.wait_sec
        told = False
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.time() >= deadline:
                    self.f.close()
                    raise TimeoutError("다른 변환이 끝나지 않음")
                if not told:
                    print("다른 변환이 끝나길 기다리는 중...", flush=True)
                    told = True
                time.sleep(0.5)

    def __exit__(self, *exc):
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        finally:
            self.f.close()


# ---------- 변환 ----------

def _nice_prefix():
    if os.name == "nt":
        return []
    pre = []
    if shutil.which("nice"):
        pre += ["nice", "-n", "19"]
    if shutil.which("ionice"):
        pre += ["ionice", "-c", "3"]
    return pre


def export_event(root, eid, force=False, wait_sec=LOCK_WAIT_SEC, log=print):
    """사건 하나를 export.mp4 로. 결과 상태를 돌려준다 ("done", "failed", "unavailable", "gone")."""
    d = os.path.join(root, eid)
    with ExportLock(root, wait_sec):
        if not os.path.isfile(os.path.join(d, "index.json")):
            return "gone"
        st = read_status(d)
        if st and st["state"] == "done" and os.path.isfile(os.path.join(d, "export.mp4")) and not force:
            return "done"
        exe = ffmpeg_path()
        if not exe:
            write_status(d, "unavailable", reason="ffmpeg_missing")
            return "unavailable"
        try:
            with open(os.path.join(d, "index.json"), encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            write_status(d, "failed", reason="bad_index")
            return "failed"
        if not any(info.get("cams", {}).get(c) for c in CAMS):
            write_status(d, "unavailable", reason="no_frames")
            return "unavailable"

        write_status(d, "running")
        work = os.path.join(d, f".export-work-{os.getpid()}")
        tmp_mp4 = os.path.join(d, f"export.tmp-{os.getpid()}.mp4")
        t0 = time.time()
        try:
            os.makedirs(work, exist_ok=True)
            rows = timeline(info)
            subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                            "-i", f"color=black:s={CAM_W}x{CAM_H}", "-frames:v", "1", "black.jpg"],
                           cwd=work, check=True, capture_output=True, timeout=30)
            for c in CAMS:
                with open(os.path.join(work, f"{c}.txt"), "w", encoding="utf-8") as f:
                    f.write(build_concat(rows, c, "black.jpg"))
            with open(os.path.join(work, "sub.ass"), "w", encoding="utf-8") as f:
                f.write(build_ass(rows))
            fit = f"scale={CAM_W}:{CAM_H}:force_original_aspect_ratio=decrease,pad={CAM_W}:{CAM_H}:(ow-iw)/2:(oh-ih)/2,setsar=1"
            graph = (f"[0:v]{fit}[a];[1:v]{fit}[b];[a][b]hstack=inputs=2,"
                     f"pad={CAM_W * 2}:{CAM_H + BAR_H}:0:0:black,subtitles=sub.ass,fps=5,format=yuv420p")  # yuvj420p 는 아이폰 등에서 안 열릴 수 있음
            cmd = _nice_prefix() + [exe, "-hide_banner", "-loglevel", "error", "-y",
                                    "-f", "concat", "-safe", "0", "-i", "cam_a.txt",
                                    "-f", "concat", "-safe", "0", "-i", "cam_b.txt",
                                    "-filter_complex", graph, "-c:v", "libx264", "-preset", "veryfast",
                                    "-crf", "28", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                                    os.path.join("..", os.path.basename(tmp_mp4))]
            r = subprocess.run(cmd, cwd=work, capture_output=True, timeout=TIMEOUT_SEC)
            if r.returncode != 0:
                log("영상 변환 실패:", eid, r.stderr.decode(errors="replace")[-300:])
                write_status(d, "failed", reason="ffmpeg_error")
                return "failed"
            os.replace(tmp_mp4, os.path.join(d, "export.mp4"))
            sec = round(time.time() - t0, 1)
            write_status(d, "done", sec=sec, size=os.path.getsize(os.path.join(d, "export.mp4")))
            return "done"
        except subprocess.TimeoutExpired:
            log("영상 변환 시간 초과:", eid)
            if os.path.isdir(d):
                write_status(d, "failed", reason="timeout")
            return "failed"
        except FileNotFoundError:
            return "gone"                      # 변환 중 보관 정리로 사건이 지워짐
        except OSError as e:
            log("영상 변환 오류:", eid, e)
            if os.path.isdir(d):
                write_status(d, "failed", reason="ffmpeg_error")
            return "failed"
        finally:
            shutil.rmtree(work, ignore_errors=True)
            if os.path.exists(tmp_mp4):
                try:
                    os.remove(tmp_mp4)
                except OSError:
                    pass


def recover(root, wait_sec=LOCK_WAIT_SEC):
    """recorder 가 켜질 때 (변환 스레드에서): 잠금을 잡은 뒤에 남은 임시 파일을 지우고,
    대기·변환 중이던 사건을 queued 로 되돌려 id 를 돌려준다.
    잠금 없이 지우면, 그때 돌고 있던 수동 변환(python -m recorder.export)의 파일을 지워 버릴 수 있다."""
    with ExportLock(root, wait_sec):
        ids = leftovers(root)
        for eid in ids:
            write_status(os.path.join(root, eid), "queued")
        return ids


def leftovers(root):
    """남은 임시 파일을 지우고, 대기·변환 중이던 사건 id 를 돌려준다. 반드시 잠금 안에서 부른다 (recover)."""
    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for n in names:
        d = os.path.join(root, n)
        if n.startswith(".") or not os.path.isdir(d):
            continue
        for x in os.listdir(d):
            if x.startswith((".export-work-", "export.tmp-", ".export.json.tmp-")):
                p = os.path.join(d, x)
                shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
        st = read_status(d)
        if st and st["state"] in ("queued", "running"):
            out.append(n)
    return out


# ---------- 수동 명령, 시험 ----------

def _test():
    import tempfile
    ok = fail = 0

    def check(desc, cond):
        nonlocal ok, fail
        if cond:
            ok += 1
        else:
            fail += 1
            print("실패:", desc)

    S = 1764653400.0
    # 고르기: 첫 사진 이전, 들쭉날쭉, 1초 넘게 끊김, 한쪽 없음
    a = [(ms(S + x), f"{i + 1:06d}.jpg") for i, x in enumerate([0.5, 0.7, 0.95, 1.1, 3.4, 3.6])]
    check("첫 사진보다 0.5초 이르면 첫 사진", select(a, ms(S)) == "000001.jpg")
    check("첫 사진보다 1초 넘게 이르면 끊김", select(a, ms(S - 0.6)) == "gap")
    check("같은 시각이면 그 사진", select(a, ms(S + 0.7)) == "000002.jpg")
    check("바로 전 사진", select(a, ms(S + 1.0)) == "000003.jpg")
    check("1초 안이면 마지막 사진 유지", select(a, ms(S + 2.1)) == "000004.jpg")
    check("1초 넘으면 끊김", select(a, ms(S + 2.2)) == "gap")
    check("다시 오면 그 사진", select(a, ms(S + 3.5)) == "000005.jpg")
    check("카메라 없음", select([], ms(S)) == "missing")
    check("라벨", (rel_label(-3000), rel_label(0), rel_label(149), rel_label(2500)) ==
          ("사건 3.0초 전", "사건 순간", "사건 순간", "사건 2.5초 후"))
    check("라벨 반올림은 웹과 같게 (9.25 → 9.3)", rel_label(-9250) == "사건 9.3초 전" and rel_label(9249) == "사건 9.2초 후")

    info = {"start": S, "end": S + 4.0, "trigger": S + 2.0,
            "cams": {"cam_a": [{"f": f, "t": t / 1000} for t, f in a]}}
    rows = timeline(info)
    check("0.2초 칸 21개", len(rows) == 21 and rows[1]["t"] - rows[0]["t"] == 200)
    reds = [round((r["t"] - ms(S + 2.0)) / 1000, 1) for r in rows if r["red"]]
    check("빨강은 사건 ±1초 (경계 포함)", reds == [-1.0, -0.8, -0.6, -0.4, -0.2, 0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    check("cam_b 는 모두 녹화 없음", all(r["cam_b"] == "missing" for r in rows))
    cc = build_concat(rows, "cam_a", "black.jpg").splitlines()
    files = [x[6:-1] for x in cc if x.startswith("file ")]
    want = [("black.jpg" if r["cam_a"] in ("missing", "gap") else f"../cam_a/{r['cam_a']}") for r in rows]
    check("ffmpeg 입력 목록 = 고른 사진 (마지막 한 번 더)", files[:-1] == want and files[-1] == want[-1])
    ass = build_ass(rows)
    check("자막: 칸마다 한 줄 + 끊김/없음 표시", ass.count(",Bar,,") + ass.count(",Red,,") == 21 and "녹화 없음" in ass and "영상 끊김" in ass)
    check("자막 시각 형식", ass_time(0) == "0:00:00.00" and ass_time(61230) == "0:01:01.23")

    with tempfile.TemporaryDirectory() as root:
        d = os.path.join(root, "2026-12-02_143011_hand_inner")
        os.makedirs(d)
        write_status(d, "running")
        check("상태 쓰고 읽기", read_status(d)["state"] == "running")
        open(os.path.join(d, "export.tmp-1.mp4"), "w").close()
        os.makedirs(os.path.join(d, ".export-work-1"))
        check("켤 때 남은 것 정리 + 다시 대기", leftovers(root) == ["2026-12-02_143011_hand_inner"]
              and sorted(os.listdir(d)) == ["export.json"])
        # 잠금: 다른 프로세스가 쥐고 있으면 기다리다 시간 초과
        holder = subprocess.Popen([sys.executable, "-c",
                                   "import sys,time; sys.path.insert(0, sys.argv[1]); from recorder.export import ExportLock\n"
                                   "with ExportLock(sys.argv[2], 1): print('held', flush=True); time.sleep(3)",
                                   os.getcwd(), root], stdout=subprocess.PIPE, text=True)
        holder.stdout.readline()
        t0 = time.time()
        try:
            with ExportLock(root, 1):
                got = "잡음"
        except TimeoutError:
            got = "기다림"
        check("다른 프로세스가 쥐면 기다림", got == "기다림" and time.time() - t0 >= 0.9)
        holder.wait()
        with ExportLock(root, 1):
            check("풀리면 잡힘", True)

        # 수동 변환이 도는 중에 recorder 가 켜짐: recover 는 잠금을 기다리고, 그동안 남의 임시 파일을 지우지 않음
        import threading
        work = os.path.join(d, ".export-work-999")
        holder = subprocess.Popen([sys.executable, "-c",
                                   "import os,sys,time; sys.path.insert(0, sys.argv[1]); from recorder.export import ExportLock\n"
                                   "with ExportLock(sys.argv[2], 1):\n"
                                   "    os.makedirs(sys.argv[3], exist_ok=True); print('held', flush=True); time.sleep(2)",
                                   os.getcwd(), root, work], stdout=subprocess.PIPE, text=True)
        holder.stdout.readline()
        got = {}
        th = threading.Thread(target=lambda: got.update(ids=recover(root, wait_sec=10)))
        th.start()
        time.sleep(1)
        check("수동 변환 중에는 recover 가 기다리고 임시 폴더를 지우지 않음", th.is_alive() and os.path.isdir(work))
        holder.wait(); th.join()
        check("잠금이 풀린 뒤에 정리하고 다시 대기", got.get("ids") == ["2026-12-02_143011_hand_inner"]
              and not os.path.exists(work) and read_status(d)["state"] == "queued")

    print(f"통과 {ok} / 전체 {ok + fail}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--test"]:
        _test()
    elif len(sys.argv) >= 2:
        root = os.path.abspath(os.getenv("REC_DIR", "recordings"))
        force = "--force" in sys.argv
        for eid in [a for a in sys.argv[1:] if not a.startswith("--")]:
            print(eid, "→", export_event(root, eid, force=force), flush=True)
    else:
        print(__doc__)
