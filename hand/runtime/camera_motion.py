"""카메라 마운트의 상태 파일을 읽고 신선한 지령각을 전달한다."""

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import threading
import time

MOTION_FILE = Path(__file__).resolve().parents[1] / "camera_motion.json"


def finite_number(value: object) -> bool:
    """JSON의 수치 필드에 유한한 정수 또는 실수만 허용한다."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Motion:
    """마운트 상태와 pan·tilt 지령각(도), 벽시계 타임스탬프(초)를 담는다.

    같은 자세에서 파일만 새로 발행되는 경우를 구분하기 위해 상태 비교에서
    타임스탬프를 제외한다.
    """
    state: str = "unavailable"
    angles: tuple[float, float] | None = None
    reason: str = ""
    timestamp: float | None = field(default=None, compare=False, repr=False)


_motion_cache = {}  # 가장 최근 파일 세대 하나만 보관한다.
_motion_cache_lock = threading.Lock()


def read_motion(path=MOTION_FILE, *, now: float | None = None,
                timeout: float = 1.0) -> Motion:
    """마운트 JSON을 읽어 시각과 지령각이 유효한 상태를 반환한다.

    파일 세대와 데이터 나이는 호출마다 검사한다. 같은 세대의 JSON 파싱을
    재사용하며 읽기 실패 시 원인을 담은 unavailable 상태를 반환한다.
    """
    try:
        path = Path(path)
        stat = path.stat()
        key = (str(path.absolute()), stat.st_dev, stat.st_ino,
               stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
        with _motion_cache_lock:
            data = _motion_cache.get(key)
        if data is None:
            with path.open(encoding="utf-8") as source:
                opened = os.fstat(source.fileno())
                data = json.load(source)
                finished = os.fstat(source.fileno())
            if ((opened.st_mtime_ns, opened.st_ctime_ns, opened.st_size) !=
                    (finished.st_mtime_ns, finished.st_ctime_ns, finished.st_size)):
                raise ValueError("motion changed while reading")
            # 읽는 동안 원자적으로 교체된 파일은 이전 세대로 캐싱하지 않는다.
            after = path.stat()
            # Windows의 stat과 fstat은 ctime 의미가 달라 서로 비교하지 않는다.
            if ((opened.st_ino, opened.st_mtime_ns, opened.st_size) ==
                    (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                    and (after.st_ino, after.st_mtime_ns, after.st_ctime_ns, after.st_size) ==
                    (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)):
                with _motion_cache_lock:
                    _motion_cache.clear()
                    _motion_cache[key] = data
        if not isinstance(data, dict):
            raise ValueError("motion must be an object")
        state = data.get("state")
        if state not in ("moving", "stationary", "unavailable"):
            raise ValueError("unknown motor state")
        stamp = data.get("timestamp")
        if not finite_number(stamp):
            raise ValueError("invalid timestamp")
        age = (time.time() if now is None else now) - stamp
        if not 0 <= age <= timeout:
            return Motion(state, reason="stale/future motion timestamp", timestamp=stamp)
        if state == "unavailable":
            return Motion(state, reason="motor unavailable", timestamp=stamp)
        angles = data.get("angles")
        if not isinstance(angles, dict):
            raise ValueError("missing angles object")
        position = (angles.get("pan"), angles.get("tilt"))
        if not all(finite_number(v) for v in position):
            raise ValueError("pan/tilt must be finite numbers")
        return Motion(state, position, timestamp=stamp)
    except (OSError, UnicodeError, ValueError, TypeError, OverflowError) as exc:
        with _motion_cache_lock:
            _motion_cache.clear()
        return Motion(reason=f"motion read error: {exc}")
