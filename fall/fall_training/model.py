"""
train_pipeline/model.py
-----------------------
[역할]
Stage 2 시계열 낙상 3클래스(`Normal=0`, `Falling=1`, `Fallen=2`) 분류 모델 3종과
아키텍처 팩토리(`MODEL_REGISTRY`, `build_stage2_model`)를 정의합니다.

[지원 아키텍처 및 최종 채택 모델]
1. `ARFDNetLite` (`arfdnet`)   : 1D-CNN + GRU 기준선 (53,379 params, ONNX 210.9 KB)
2. `MSTCNSE` (`mstcn_se`)      : Multi-Scale Dilated TCN + SE-Block (48,867 params, ONNX 197.5 KB)
3. `LightweightSTGCN` (`stgcn_le`): 학습 가능 엣지 ST-GCN + 전역 기하 피처 융합
                                    (20,006 params, ONNX 82.9 KB — 최종 Pi 4 실배포 채택 모델)

[공통 입출력 규격]
- 입력: `x` — `torch.Tensor`, shape `(B, 38, 20)` (`B`=배치, `C=38` 피처, `T=20` 프레임 = 2.0초)
- 출력: `logits` — `torch.Tensor`, shape `(B, 3)` (Softmax 적용 전 3클래스 로짓)
"""

import torch
import torch.nn as nn
import torch.nn.functional as F

from configs.config import NUM_FEATURES, NUM_CLASSES


class ARFDNetLite(nn.Module):
    """
    기존 기준선(Baseline) Stage 2 모델: 1D-CNN + 단층 GRU + Global Avg/Max Pooling.

    - 입력 (Input): `x` — torch.Tensor, shape `(B, in_channels=38, T=20)`, dtype float32
    - 처리 역할: 1D 합성곱으로 국소 패턴 추출(MaxPool1d로 시간축 1/2 압축) -> GRU로 시계열 문맥 인코딩 ->
                 시간축 평균·최대 풀링 결합 후 분류 헤드로 3클래스 로짓 출력
    - 출력 (Output): `logits` — torch.Tensor, shape `(B, num_classes=3)`, dtype float32
    """
    def __init__(self, in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3):
        """
        ARFDNetLite 레이어를 초기화합니다.

        - 입력 (Input): in_channels (int, 기본 38), num_classes (int, 기본 3), dropout (float, 기본 0.3)
        - 처리 역할: Conv1d 백본, 단층 GRU(hidden=64), 2층 MLP 분류 헤드 구성
        - 출력 (Output): None
        """
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(in_channels, 64, kernel_size=3, padding=1),
            nn.BatchNorm1d(64),
            nn.ReLU(inplace=True),
            nn.MaxPool1d(2),
            nn.Conv1d(64, 64, kernel_size=3, padding=1),
            nn.BatchNorm1d(64),
            nn.ReLU(inplace=True),
        )
        self.gru = nn.GRU(input_size=64, hidden_size=64, num_layers=1, batch_first=True)
        self.head = nn.Sequential(
            nn.Linear(128, 64),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(64, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        순전파: `(B, 38, 20) -> (B, 10, 64) -> (B, 128) -> (B, 3)`.

        - 입력 (Input): `x` — torch.Tensor, shape `(B, C, T)`
        - 처리 역할: Conv1d+MaxPool1d -> GRU -> 시간축 평균+최대 풀링 결합 -> 선형 분류
        - 출력 (Output): torch.Tensor, shape `(B, num_classes)`
        """
        # 텐서 차원 변화: (B, 38, 20) -> conv+pool (B, 64, 10) -> transpose (B, 10, 64)
        h = self.conv(x).transpose(1, 2)  # (B, T//2, 64)
        out, _ = self.gru(h)
        # 평균(전체 구간 요약)과 최댓값(낙하 피크 포착)을 결합: (B, 64) + (B, 64) -> (B, 128)
        feat = torch.cat([out.mean(dim=1), out.max(dim=1).values], dim=1)
        return self.head(feat)


class SEBlock1D(nn.Module):
    """
    1D Squeeze-and-Excitation 채널 어텐션 블록 (가려짐·노이즈 관절 채널 동적 억제).

    - 입력 (Input): `x` — torch.Tensor, shape `(B, C, T)`
    - 처리 역할: 시간축 전역 평균(Squeeze) -> Bottleneck MLP + Sigmoid 가중치(Excitation) -> 채널별 곱셈
    - 출력 (Output): torch.Tensor, shape `(B, C, T)` (입력과 동일 형상)
    """
    def __init__(self, channels: int, reduction: int = 4):
        """
        SE 채널 어텐션 MLP를 초기화합니다.

        - 입력 (Input): channels (int), reduction (int, 압축 비율 기본 4)
        - 처리 역할: `max(8, channels // reduction)` 하한으로 과도한 병목 축소를 방어한 2층 FC 구성
        - 출력 (Output): None
        """
        super().__init__()
        mid = max(8, channels // reduction)
        self.fc = nn.Sequential(
            nn.Linear(channels, mid),
            nn.ReLU(inplace=True),
            nn.Linear(mid, channels),
            nn.Sigmoid(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        채널별 중요도 가중치 `[0, 1]`을 산출해 입력 텐서에 브로드캐스트 곱셈을 적용합니다.

        - 입력 (Input): `x` — torch.Tensor, shape `(B, C, T)`
        - 출력 (Output): torch.Tensor, shape `(B, C, T)`
        """
        # 차원 변화: (B, C, T) -> mean (B, C) -> fc+unsqueeze (B, C, 1) -> broadcast mul (B, C, T)
        w = x.mean(dim=-1)
        w = self.fc(w).unsqueeze(-1)
        return x * w


class MultiScaleTCNBlock(nn.Module):
    """
    다중 스케일 Dilated Conv1D (dilation=1, 2, 4) + 1x1 융합 + SE-Block + Residual 연결 블록.

    - 입력 (Input): `x` — torch.Tensor, shape `(B, C, T)`
    - 처리 역할: 3개 팽창률 분기로 단기(급낙상)·중기·장기(느린 주저앉기) 시간 수용야를 동시 포착
    - 출력 (Output): torch.Tensor, shape `(B, C, T)`
    """
    def __init__(self, channels: int, dropout: float = 0.2):
        """
        3분기 Dilated Conv1D 및 Residual 융합 레이어를 초기화합니다.

        - 입력 (Input): channels (int), dropout (float, 기본 0.2)
        - 처리 역할: `channels`를 3개 분기로 분할(나머지 채널은 `rem_c`로 보전해 총합=`channels` 유지)
        - 출력 (Output): None
        """
        super().__init__()
        branch_c = channels // 3
        rem_c = channels - branch_c * 2
        # dilation=1(인접 3프레임), 2(5프레임 범위), 4(9프레임 범위) 병렬 시간 수용야
        self.b1 = nn.Conv1d(channels, branch_c, kernel_size=3, padding=1, dilation=1)
        self.b2 = nn.Conv1d(channels, branch_c, kernel_size=3, padding=2, dilation=2)
        self.b3 = nn.Conv1d(channels, rem_c, kernel_size=3, padding=4, dilation=4)
        self.bn = nn.BatchNorm1d(channels)
        self.fuse = nn.Sequential(
            nn.Conv1d(channels, channels, kernel_size=1),
            nn.BatchNorm1d(channels),
        )
        self.se = SEBlock1D(channels)
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        다중 스케일 시간 특징을 병렬 추출·융합하고 잔차 연결(Residual)을 더합니다.

        - 입력 (Input): `x` — torch.Tensor, shape `(B, C, T)`
        - 출력 (Output): torch.Tensor, shape `(B, C, T)`
        """
        h = torch.cat([self.b1(x), self.b2(x), self.b3(x)], dim=1)
        h = F.relu(self.bn(h), inplace=True)
        h = self.drop(h)
        h = self.se(self.fuse(h))
        return F.relu(x + h, inplace=True)


class MSTCNSE(nn.Module):
    """
    대안 1 아키텍처: Multi-Scale Dilated TCN + SE-Block (GRU 제거, 완전 병렬 1D 합성곱).

    - 입력 (Input): `x` — torch.Tensor, shape `(B, in_channels=38, T=20)`
    - 처리 역할: MaxPool 없이 `T=20` 시간 해상도를 끝까지 유지하며 2단 MultiScaleTCNBlock 통과 후
                 마지막 시점(현재 자세) + 전체 구간 평균(2초 맥락)을 결합해 3클래스 분류
    - 출력 (Output): `logits` — torch.Tensor, shape `(B, num_classes=3)`
    """
    def __init__(self, in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3):
        """
        MSTCNSE 스템·2단 TCN 블록·분류 헤드를 초기화합니다.

        - 입력 (Input): in_channels (int, 기본 38), num_classes (int, 기본 3), dropout (float, 기본 0.3)
        - 출력 (Output): None
        """
        super().__init__()
        hidden = 64
        self.stem = nn.Sequential(
            nn.Conv1d(in_channels, hidden, kernel_size=1),
            nn.BatchNorm1d(hidden),
            nn.ReLU(inplace=True),
        )
        self.block1 = MultiScaleTCNBlock(hidden, dropout=0.2)
        self.block2 = MultiScaleTCNBlock(hidden, dropout=0.2)
        self.head = nn.Sequential(
            nn.Linear(hidden * 2, 64),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(64, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        순전파: `(B, 38, 20) -> (B, 64, 20) -> (B, 128) -> (B, 3)`.

        - 입력 (Input): `x` — torch.Tensor, shape `(B, C, T)`
        - 출력 (Output): torch.Tensor, shape `(B, num_classes)`
        """
        # x: (B, C, T) - MaxPool 없이 T=20 전체 시간 해상도 유지 (짧은 Falling 전이 손실 방지)
        h = self.stem(x)
        h = self.block1(h)
        h = self.block2(h)
        # 마지막 시점(현재 프레임 상태) + 전체 2초 구간 평균 풀링 결합: (B, 64) + (B, 64) -> (B, 128)
        feat = torch.cat([h[:, :, -1], h.mean(dim=-1)], dim=1)
        return self.head(feat)


def _build_coco17_adjacency() -> torch.Tensor:
    """
    COCO 17개 관절의 해부학적 뼈대 연결을 행 정규화(Row-Normalized) 인접 행렬로 생성합니다.

    - 입력 (Input): 없음
    - 처리 역할: 16개 무방향 뼈대 엣지 + 자기 루프(Identity) 구성 후 각 노드의 차수(degree)로 나누어
                 `D^{-1}(A + I)` 형태의 안정적인 그래프 평균 집계 행렬 생성
    - 출력 (Output): torch.Tensor, shape `(17, 17)`, dtype float32

    [설계 의도]
    자기 루프(`torch.eye(17)`)로 각 관절 자신의 특징을 보존하고, 차수로 정규화해
    연결 엣지가 많은 관절(어깨·골반)의 특징 스케일이 폭발하는 것을 방어합니다.
    """
    edges = [
        (0, 1), (0, 2), (1, 3), (2, 4),
        (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),
        (5, 11), (6, 12), (11, 12),
        (11, 13), (13, 15), (12, 14), (14, 16),
    ]
    A = torch.eye(17, dtype=torch.float32)
    for i, j in edges:
        A[i, j] = 1.0
        A[j, i] = 1.0
    deg = A.sum(dim=1, keepdim=True).clamp(min=1.0)
    return A / deg


class STGCNBlock(nn.Module):
    """
    시공간 그래프 합성곱 블록: 공간 GCN(고정 해부학 인접 행렬 + 학습 가능 엣지) + 시간 Conv2d(k_t x 1) + Residual.

    - 입력 (Input): `x` — torch.Tensor, shape `(B, in_c, T, V=17)`
    - 처리 역할: 관절 그래프 상의 공간 메시지 전달(`einsum`) 후 각 관절의 시간축 궤적을 합성곱으로 학습
    - 출력 (Output): torch.Tensor, shape `(B, out_c, T, V=17)`

    [Learnable Edges(`A_base + A_learn`) 설계 의도]
    물리적 뼈대(`A_base`)만으로는 직접 연결되지 않은 원거리 관절 쌍(예: 머리-발목, 어깨-무릎)의
    낙상 협응 관계를 포착하기 어렵습니다. `A_learn`(0 초기화 학습 파라미터)을 더해
    초기에는 안정적인 뼈대 그래프에서 출발하되 데이터로부터 낙상 특화 장거리 관절 관계를 자동 학습합니다.
    """
    def __init__(self, in_c: int, out_c: int, A_init: torch.Tensor, temporal_k: int = 3, dropout: float = 0.2):
        """
        ST-GCN 1개 블록의 그래프 버퍼·학습 엣지·공간/시간 합성곱·잔차 경로를 초기화합니다.

        - 입력 (Input): in_c (int), out_c (int), A_init (torch.Tensor (17, 17)), temporal_k (int=3), dropout (float=0.2)
        - 처리 역할: `A_base`를 non-trainable buffer로 등록하고 `A_learn`을 0 초기화 Parameter로 선언
        - 출력 (Output): None
        """
        super().__init__()
        self.register_buffer("A_base", A_init)
        self.A_learn = nn.Parameter(torch.zeros_like(A_init))
        self.spatial = nn.Conv2d(in_c, out_c, kernel_size=1)
        self.bn_s = nn.BatchNorm2d(out_c)
        self.temporal = nn.Sequential(
            nn.Conv2d(out_c, out_c, kernel_size=(temporal_k, 1), padding=(temporal_k // 2, 0)),
            nn.BatchNorm2d(out_c),
        )
        # 채널 수가 변하는 블록(2->16, 16->32)은 1x1 투영으로 Residual 차원 정합
        self.res = nn.Conv2d(in_c, out_c, kernel_size=1) if in_c != out_c else nn.Identity()
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        순전파: `(B, in_c, T, 17) -> 공간 GCN -> 시간 Conv(k_t x 1) + Residual -> (B, out_c, T, 17)`.

        - 입력 (Input): `x` — torch.Tensor, shape `(B, in_c, T, 17)`
        - 출력 (Output): torch.Tensor, shape `(B, out_c, T, 17)`
        """
        # x: (B, C, T, V=17)
        A = self.A_base + self.A_learn
        # 그래프 메시지 전달: (B, C, T, V=17) x (V=17, W=17) -> (B, C, T, W=17)
        g = torch.einsum("bctv,vw->bctw", x, A)
        g = F.relu(self.bn_s(self.spatial(g)), inplace=True)
        g = self.drop(g)
        t = self.temporal(g)
        return F.relu(t + self.res(x), inplace=True)


class LightweightSTGCN(nn.Module):
    """
    [최종 Pi 4 배포 채택 모델] 경량 3-Layer ST-GCN (Learnable Edges) + 전역 기하·속도 피처 Dual-Stream 융합 모델.

    - 입력 (Input): `x` — torch.Tensor, shape `(B, in_channels=38, T=20)`
      * 앞 34채널 `x[:, :34, :]` : 17관절 정규화 `(x, y)` 좌표 -> `(B, 2, 20, 17)` 그래프로 재구성
      * 뒤 4채널  `x[:, 34:, :]` : 전역 기하·속도 4피처 (`torso_angle, aspect_ratio, vy, rel_height`) -> `(B, 4, 20)`
    - 처리 역할:
      1) 관절 스트림: `STGCNBlock(2->16->32->32)` -> 관절축 평균 `(B, 32, 20)` -> `[마지막 시점, 시간 평균]` `(B, 64)`
      2) 기하 스트림: `math_net` 2단 Conv1d `(4->24->24)` -> `[마지막 시점, 시간 평균]` `(B, 48)`
      3) 결합 분류: `(B, 112) -> Linear(64) -> ReLU -> Dropout -> Linear(3)`
    - 출력 (Output): `logits` — torch.Tensor, shape `(B, num_classes=3)`

    [최종 채택 이유]
    파라미터 20,006개(ONNX 82.9 KB)로 `ARFDNetLite`(53,379개) 대비 2.67배 경량이면서도,
    미지 피험자(`p4`) 테스트에서 최고 3클래스 정확도(67.78%)·이진 F1(77.38%) 및
    영상 이벤트 Recall 100%(15/15, FN=0)를 달성해 최종 배포 모델로 채택되었습니다.
    """
    def __init__(self, in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3):
        """
        3-Layer ST-GCN 관절 스트림, 전역 기하 Conv1d 스트림, 융합 분류 헤드를 초기화합니다.

        - 입력 (Input): in_channels (int, 기본 38), num_classes (int, 기본 3), dropout (float, 기본 0.3)
        - 출력 (Output): None
        """
        super().__init__()
        self.math_dim = max(0, in_channels - 34)
        A_init = _build_coco17_adjacency()

        # 관절 그래프 스트림: 채널 (2 -> 16 -> 32 -> 32)
        self.gcn1 = STGCNBlock(2, 16, A_init, temporal_k=3, dropout=0.15)
        self.gcn2 = STGCNBlock(16, 32, A_init, temporal_k=3, dropout=0.15)
        self.gcn3 = STGCNBlock(32, 32, A_init, temporal_k=3, dropout=0.15)

        # 전역 기하·속도 스트림 (4D -> 24D): 17개 관절 노드에 귀속되지 않는 전역 스칼라 피처를 별도 처리
        if self.math_dim > 0:
            self.math_net = nn.Sequential(
                nn.Conv1d(self.math_dim, 24, kernel_size=3, padding=1),
                nn.BatchNorm1d(24),
                nn.ReLU(inplace=True),
                nn.Conv1d(24, 24, kernel_size=3, padding=1),
                nn.BatchNorm1d(24),
                nn.ReLU(inplace=True),
            )
            fuse_dim = 32 * 2 + 24 * 2
        else:
            self.math_net = None
            fuse_dim = 32 * 2

        self.head = nn.Sequential(
            nn.Linear(fuse_dim, 64),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(64, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """
        순전파: `(B, 38, 20)` -> 관절 ST-GCN `(B, 64)` + 기하 Conv1d `(B, 48)` -> `(B, 112)` -> `(B, 3)`.

        - 입력 (Input): `x` — torch.Tensor, shape `(B, C=38, T=20)`
        - 출력 (Output): `logits` — torch.Tensor, shape `(B, 3)`
        """
        # x: (B, C, T), 앞 34채널 = 17관절 (x, y), 나머지 4채널 = 전역 기하·속도 피처
        B, C, T = x.shape
        # 텐서 차원 변화: (B, 34, T) -> view (B, 17, 2, T) -> permute (B, 2, T, 17)
        # contiguous()로 메모리 연속성을 보장해 ONNX 변환 및 einsum/Conv2d 커널 효율 유지
        kpts = x[:, :34, :].view(B, 17, 2, T).permute(0, 2, 3, 1).contiguous()  # (B, 2, T, 17)
        g = self.gcn1(kpts)
        g = self.gcn2(g)
        g = self.gcn3(g)
        # 관절 축(V=17) 전역 평균 후, [마지막 시점(현재 자세) + 2초 구간 평균] 결합 -> (B, 32) x 2 = (B, 64)
        g_t = g.mean(dim=-1)  # (B, 32, T)
        feats = [g_t[:, :, -1], g_t.mean(dim=-1)]

        if self.math_net is not None and C > 34:
            # 전역 기하 피처 분기: (B, 4, T) -> (B, 24, T) -> [마지막 시점, 시간 평균] = (B, 48)
            m = self.math_net(x[:, 34:, :])  # (B, 24, T)
            feats.extend([m[:, :, -1], m.mean(dim=-1)])

        # 최종 융합 분류: (B, 64 + 48 = 112) -> (B, 3)
        return self.head(torch.cat(feats, dim=1))


MODEL_REGISTRY = {
    "arfdnet": ARFDNetLite,
    "mstcn_se": MSTCNSE,
    "stgcn_le": LightweightSTGCN,
}


def build_stage2_model(arch: str = "arfdnet", in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3) -> nn.Module:
    """
    아키텍처 이름으로 Stage 2 PyTorch 모델 인스턴스를 생성하는 팩토리 함수입니다.

    - 입력 (Input):
      * arch        : str   — `"arfdnet"` | `"mstcn_se"` | `"stgcn_le"` (대소문자·공백 무시)
      * in_channels : int   — 입력 채널 수 (기본 NUM_FEATURES=38)
      * num_classes : int   — 분류 클래스 수 (기본 NUM_CLASSES=3)
      * dropout     : float — 분류 헤드 드롭아웃 비율 (기본 0.3)
    - 처리 역할: `MODEL_REGISTRY` 조회 및 검증 후 해당 `nn.Module` 인스턴스 생성
    - 출력 (Output): `nn.Module` (미지원 아키텍처명 입력 시 `ValueError` 발생)
    """
    key = arch.lower().strip()
    if key not in MODEL_REGISTRY:
        raise ValueError(f"지원하지 않는 아키텍처: {arch} (선택 가능: {list(MODEL_REGISTRY.keys())})")
    return MODEL_REGISTRY[key](in_channels=in_channels, num_classes=num_classes, dropout=dropout)