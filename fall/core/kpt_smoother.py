"""
core/kpt_smoother.py
--------------------
[역할]
트랙(작업자)별 COCO 17개 관절 좌표 `(x, y)`의 지터(떨림)를 억제하면서도
급격한 낙상 하강 동작에는 지연(Lag) 없이 추종하도록 One Euro Filter를 제공합니다.
"""

import math
import numpy as np
from configs.config import CONF_THRESH


class _LowPassFilter:
    """
    단일 스칼라 신호에 지수 이동 평균(1차 저역 통과 필터)을 적용하는 내부 보조 클래스.

    - 입력 (생성자): `alpha` (float, 기본 1.0) — 기본 스무딩 계수
    - 처리 역할: `y_t = alpha * x_t + (1 - alpha) * y_{t-1}` 점화식으로 이전 상태 유지 및 필터링
    - 출력 (`filter`): float — 필터링된 스칼라 값
    """

    def __init__(self, alpha: float = 1.0):
        """
        저역 통과 필터의 기본 계수와 내부 상태(`y=None`)를 초기화합니다.

        - 입력 (Input): alpha (float, 기본 1.0)
        - 출력 (Output): None
        """
        self.alpha = float(alpha)
        self.y = None

    def filter(self, value: float, alpha: float) -> float:
        """
        현재 측정값과 동적 계수 `alpha`로 1차 저역 통과 필터링을 수행합니다.

        - 입력 (Input): value (float — 현재 원본 값), alpha (float — 동적 스무딩 계수 `[0, 1]`)
        - 처리 역할: 최초 입력은 그대로 초기화하고, 이후부터 지수 가중 평균 갱신
        - 출력 (Output): float — 스무딩된 값
        """
        if self.y is None:
            self.y = value
        else:
            self.y = alpha * value + (1.0 - alpha) * self.y
        return self.y

    def reset(self):
        """
        누적 필터 상태를 초기화해 다음 입력이 잔상 없이 새 기준으로 시작되도록 합니다.

        - 입력 (Input): 없음 -> 출력 (Output): None
        """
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
        """
        관절 수와 One Euro Filter 파라미터(`min_cutoff`, `beta`, `d_cutoff`)를 초기화합니다.

        - 입력 (Input):
          * num_joints  : int   — 관절 개수 (기본 17, COCO 포맷)
          * min_cutoff  : float — 정지 시 최소 차단 주파수(Hz, 낮을수록 지터 억제 강함)
          * beta        : float — 속도 비례 차단 주파수 민감도(높을수록 급낙상 지연 감소)
          * d_cutoff    : float — 속도 미분값(`dx`, `dy`) 저역 통과 필터 차단 주파수(Hz)
          * conf_thresh : float — 유효 관절 판정 최소 신뢰도 임계값
        - 처리 역할: 각 관절의 위치(`x`, `y`)와 속도(`dx`, `dy`)용 저역 통과 필터 인스턴스 생성
        - 출력 (Output): None
        """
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
        """
        차단 주파수(`cutoff`)와 프레임 간격(`dt`)으로부터 지수 평활 계수 `alpha`를 계산합니다.

        - 입력 (Input): cutoff (float, Hz), dt (float, 초)
        - 처리 역할: `tau = 1 / (2*pi*cutoff)`, `alpha = 1 / (1 + tau/dt)` (0 나눗셈 방지 하한 `1e-4` 적용)
        - 출력 (Output): float — 평활 계수 `(0, 1]`
        """
        tau = 1.0 / (2.0 * math.pi * max(cutoff, 1e-4))
        return 1.0 / (1.0 + tau / max(dt, 1e-4))

    def reset(self):
        """
        모든 관절의 위치·속도 필터 상태와 이전 타임스탬프를 초기화합니다.

        - 입력 (Input): 없음 -> 출력 (Output): None
        """
        for i in range(self.num_joints):
            self.x_filters[i].reset()
            self.y_filters[i].reset()
            self.dx_filters[i].reset()
            self.dy_filters[i].reset()
        self.prev_ts = None

    def __call__(self, kpts: np.ndarray, frame_ts: float) -> np.ndarray:
        """
        단일 프레임 관절 배열 `(17, 3)`에 타임스탬프 기반 One Euro Filter를 적용합니다.

        - 입력 (Input):
          * kpts     : np.ndarray, shape `(17, 3)` — 원본 픽셀 관절 좌표 `[x, y, conf]`
          * frame_ts : float — 현재 프레임 타임스탬프(초)
        - 처리 역할: 유효 관절별 속도 추정 -> 동적 차단 주파수 `min_cutoff + beta * speed` 계산 -> 좌표 평활화
        - 출력 (Output): np.ndarray, shape `(17, 3)` — 스무딩된 관절 좌표 복사본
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

            # 속도 미분값 저역 통과 필터링 후 이동 속력에 비례해 동적 차단 주파수 산출
            edx = self.dx_filters[i].filter(dx, alpha_d)
            edy = self.dy_filters[i].filter(dy, alpha_d)
            speed = math.hypot(edx, edy)

            cutoff = self.min_cutoff + self.beta * speed
            alpha = self._alpha(cutoff, dt)

            out[i, 0] = self.x_filters[i].filter(raw_x, alpha)
            out[i, 1] = self.y_filters[i].filter(raw_y, alpha)

        return out