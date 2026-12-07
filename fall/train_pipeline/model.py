import torch
import torch.nn as nn
import torch.nn.functional as F

from configs.config import NUM_FEATURES, NUM_CLASSES


class ARFDNetLite(nn.Module):
    """기존 기준선: 1D-CNN + GRU + Global Avg/Max Pool"""
    def __init__(self, in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3):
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
        # x: (B, C, T)
        h = self.conv(x).transpose(1, 2)  # (B, T//2, 64)
        out, _ = self.gru(h)
        feat = torch.cat([out.mean(dim=1), out.max(dim=1).values], dim=1)
        return self.head(feat)


class SEBlock1D(nn.Module):
    """Squeeze-and-Excitation: 가려짐/노이즈 관절 채널 억제용 채널 어텐션"""
    def __init__(self, channels: int, reduction: int = 4):
        super().__init__()
        mid = max(8, channels // reduction)
        self.fc = nn.Sequential(
            nn.Linear(channels, mid),
            nn.ReLU(inplace=True),
            nn.Linear(mid, channels),
            nn.Sigmoid(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (B, C, T)
        w = x.mean(dim=-1)
        w = self.fc(w).unsqueeze(-1)
        return x * w


class MultiScaleTCNBlock(nn.Module):
    """다중 스케일 Dilated Conv1D (d=1, 2, 4) + Residual + SE"""
    def __init__(self, channels: int, dropout: float = 0.2):
        super().__init__()
        branch_c = channels // 3
        rem_c = channels - branch_c * 2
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
        h = torch.cat([self.b1(x), self.b2(x), self.b3(x)], dim=1)
        h = F.relu(self.bn(h), inplace=True)
        h = self.drop(h)
        h = self.se(self.fuse(h))
        return F.relu(x + h, inplace=True)


class MSTCNSE(nn.Module):
    """대안 1: Multi-Scale Dilated TCN + SE-Block (GRU 제거, 초경량 병렬 연산)"""
    def __init__(self, in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3):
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
        # x: (B, C, T) - MaxPool 없이 T=20 전체 시간 해상도 유지
        h = self.stem(x)
        h = self.block1(h)
        h = self.block2(h)
        # 마지막 시점(현재 상태) + 전체 구간 평균 풀링 결합
        feat = torch.cat([h[:, :, -1], h.mean(dim=-1)], dim=1)
        return self.head(feat)


def _build_coco17_adjacency() -> torch.Tensor:
    """COCO 17개 관절 정규화 인접 행렬 (17, 17)"""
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
    """공간 그래프 합성곱(고정 뼈대 + 학습 가능 엣지) + 시간 Conv1D"""
    def __init__(self, in_c: int, out_c: int, A_init: torch.Tensor, temporal_k: int = 3, dropout: float = 0.2):
        super().__init__()
        self.register_buffer("A_base", A_init)
        self.A_learn = nn.Parameter(torch.zeros_like(A_init))
        self.spatial = nn.Conv2d(in_c, out_c, kernel_size=1)
        self.bn_s = nn.BatchNorm2d(out_c)
        self.temporal = nn.Sequential(
            nn.Conv2d(out_c, out_c, kernel_size=(temporal_k, 1), padding=(temporal_k // 2, 0)),
            nn.BatchNorm2d(out_c),
        )
        self.res = nn.Conv2d(in_c, out_c, kernel_size=1) if in_c != out_c else nn.Identity()
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (B, C, T, V=17)
        A = self.A_base + self.A_learn
        # 그래프 메시지 전달: (B, C, T, V) x (V, W) -> (B, C, T, W)
        g = torch.einsum("bctv,vw->bctw", x, A)
        g = F.relu(self.bn_s(self.spatial(g)), inplace=True)
        g = self.drop(g)
        t = self.temporal(g)
        return F.relu(t + self.res(x), inplace=True)


class LightweightSTGCN(nn.Module):
    """대안 2: 경량 ST-GCN (Learnable Edges, 3-layer) + 전역 기하 피처 Fusion"""
    def __init__(self, in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3):
        super().__init__()
        self.math_dim = max(0, in_channels - 34)
        A_init = _build_coco17_adjacency()

        self.gcn1 = STGCNBlock(2, 16, A_init, temporal_k=3, dropout=0.15)
        self.gcn2 = STGCNBlock(16, 32, A_init, temporal_k=3, dropout=0.15)
        self.gcn3 = STGCNBlock(32, 32, A_init, temporal_k=3, dropout=0.15)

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
        # x: (B, C, T), 앞 34채널 = 17관절 (x, y), 나머지 = 전역 기하·속도 피처
        B, C, T = x.shape
        kpts = x[:, :34, :].view(B, 17, 2, T).permute(0, 2, 3, 1).contiguous()  # (B, 2, T, 17)
        g = self.gcn1(kpts)
        g = self.gcn2(g)
        g = self.gcn3(g)
        # 관절 축 평균 후 시계열 마지막 시점 + 평균 결합
        g_t = g.mean(dim=-1)  # (B, 32, T)
        feats = [g_t[:, :, -1], g_t.mean(dim=-1)]

        if self.math_net is not None and C > 34:
            m = self.math_net(x[:, 34:, :])  # (B, 24, T)
            feats.extend([m[:, :, -1], m.mean(dim=-1)])

        return self.head(torch.cat(feats, dim=1))


MODEL_REGISTRY = {
    "arfdnet": ARFDNetLite,
    "mstcn_se": MSTCNSE,
    "stgcn_le": LightweightSTGCN,
}


def build_stage2_model(arch: str = "arfdnet", in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.3) -> nn.Module:
    key = arch.lower().strip()
    if key not in MODEL_REGISTRY:
        raise ValueError(f"지원하지 않는 아키텍처: {arch} (선택 가능: {list(MODEL_REGISTRY.keys())})")
    return MODEL_REGISTRY[key](in_channels=in_channels, num_classes=num_classes, dropout=dropout)