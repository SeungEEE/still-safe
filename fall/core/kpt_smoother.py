import math
import numpy as np
from configs.config import CONF_THRESH


class _LowPassFilter:
    def __init__(self, alpha: float = 1.0):
        self.alpha = float(alpha)
        self.y = None

    def filter(self, value: float, alpha: float) -> float:
        if self.y is None:
            self.y = value
        else:
            self.y = alpha * value + (1.0 - alpha) * self.y
        return self.y

    def reset(self):
        self.y = None


class KeypointOneEuroFilter:
    """
    17개 COCO 관절 (x, y) 전용 트랙별 One Euro Filter.
    - 정지/저속 구간(누워 있음, 서 있음): 관절 지터(팍팍 튀는 현상) 강하게 억제
    - 고속 구간(갑작스러운 낙상 하강): cutoff를 자동으로 높여 지연(Lag) 없이 실제 궤적 통과
    """

    def __init__(
        self,
        num_joints: int = 17,
        min_cutoff: float = 1.2,
        beta: float = 0.05,
        d_cutoff: float = 1.0,
        conf_thresh: float = CONF_THRESH,
    ):
        self.num_joints = num_joints
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self.conf_thresh = float(conf_thresh)

        self.x_filters = [_LowPassFilter() for _ in range(num_joints)]
        self.y_filters = [_LowPassFilter() for _ in range(num_joints)]
        self.dx_filters = [_LowPassFilter() for _ in range(num_joints)]
        self.dy_filters = [_LowPassFilter() for _ in range(num_joints)]
        self.prev_ts: float | None = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(cutoff, 1e-4))
        return 1.0 / (1.0 + tau / max(dt, 1e-4))

    def reset(self):
        for i in range(self.num_joints):
            self.x_filters[i].reset()
            self.y_filters[i].reset()
            self.dx_filters[i].reset()
            self.dy_filters[i].reset()
        self.prev_ts = None

    def __call__(self, kpts: np.ndarray, frame_ts: float) -> np.ndarray:
        """
        kpts: (17, 3) [x, y, conf] 원본 픽셀 좌표
        반환: (17, 3) 스무딩된 관절 좌표 복사본
        """
        out = kpts.copy()

        if self.prev_ts is None:
            dt = 0.1
        else:
            dt = max(float(frame_ts - self.prev_ts), 1e-3)
            # 1초 이상 끊겼다가 다시 잡힌 경우 이전 잔상 초기화
            if dt > 1.0:
                self.reset()
                dt = 0.1
        self.prev_ts = float(frame_ts)

        alpha_d = self._alpha(self.d_cutoff, dt)

        for i in range(self.num_joints):
            conf = float(out[i, 2])
            if conf < self.conf_thresh:
                # 미검출 관절은 0좌표가 섞이지 않도록 해당 관절 필터만 리셋
                self.x_filters[i].reset()
                self.y_filters[i].reset()
                self.dx_filters[i].reset()
                self.dy_filters[i].reset()
                continue

            raw_x = float(out[i, 0])
            raw_y = float(out[i, 1])

            if self.x_filters[i].y is None:
                dx = 0.0
                dy = 0.0
            else:
                dx = (raw_x - self.x_filters[i].y) / dt
                dy = (raw_y - self.y_filters[i].y) / dt

            edx = self.dx_filters[i].filter(dx, alpha_d)
            edy = self.dy_filters[i].filter(dy, alpha_d)
            speed = math.hypot(edx, edy)

            cutoff = self.min_cutoff + self.beta * speed
            alpha = self._alpha(cutoff, dt)

            out[i, 0] = self.x_filters[i].filter(raw_x, alpha)
            out[i, 1] = self.y_filters[i].filter(raw_y, alpha)

        return out