import torch
import torch.nn as nn
from configs.config import NUM_FEATURES, NUM_CLASSES

SKELETON_EDGES = [
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),
    (5, 11), (6, 12), (11, 12),
    (11, 13), (13, 15), (12, 14), (14, 16),
]


def build_normalized_adjacency(num_nodes: int = 17) -> torch.Tensor:
    A = torch.eye(num_nodes, dtype=torch.float32)
    for u, v in SKELETON_EDGES:
        A[u, v] = 1.0
        A[v, u] = 1.0
    D_inv_sqrt = torch.diag(torch.pow(A.sum(dim=1), -0.5))
    return D_inv_sqrt @ A @ D_inv_sqrt


class STGCNBlock(nn.Module):
    def __init__(self, in_c: int, out_c: int, A_init: torch.Tensor, stride: int = 1, dropout: float = 0.25):
        super().__init__()
        self.register_buffer("A_base", A_init)
        self.A_learn = nn.Parameter(torch.zeros_like(A_init))

        self.gcn = nn.Conv2d(in_c, out_c, kernel_size=1)
        self.tcn = nn.Sequential(
            nn.BatchNorm2d(out_c),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_c, out_c, kernel_size=(5, 1), stride=(stride, 1), padding=(2, 0)),
            nn.BatchNorm2d(out_c),
            nn.Dropout(dropout),
        )
        self.residual = (
            nn.Identity()
            if (in_c == out_c and stride == 1)
            else nn.Sequential(
                nn.Conv2d(in_c, out_c, kernel_size=1, stride=(stride, 1)),
                nn.BatchNorm2d(out_c),
            )
        )
        self.relu = nn.ReLU(inplace=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        A = self.A_base + self.A_learn
        x_gcn = torch.einsum("nctv,vw->nctw", x, A)
        x_gcn = self.gcn(x_gcn)
        return self.relu(self.tcn(x_gcn) + self.residual(x))


class LightweightSTGCN(nn.Module):
    """
    확장형 경량 ST-GCN + 전역 기하·원근 피처 Fusion (42D 입력)
    - 입력: (B, 42, 20)
    - 출력: (B, 3) -> [Normal, Falling, Fallen]
    """
    def __init__(self, in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES, dropout: float = 0.35):
        super().__init__()
        self.geom_dim = max(1, in_channels - 34)
        A_init = build_normalized_adjacency(17)

        self.st_blocks = nn.Sequential(
            STGCNBlock(2, 64, A_init, stride=1, dropout=0.20),
            STGCNBlock(64, 96, A_init, stride=2, dropout=0.25),
            STGCNBlock(96, 128, A_init, stride=2, dropout=0.25),
        )

        self.math_net = nn.Sequential(
            nn.Conv1d(self.geom_dim, 32, kernel_size=3, padding=1),
            nn.BatchNorm1d(32),
            nn.ReLU(inplace=True),
            nn.AdaptiveAvgPool1d(1),
        )

        self.classifier = nn.Sequential(
            nn.Linear(128 + 32, 64),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
            nn.Linear(64, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, _, T = x.shape
        kpts = x[:, :34, :].view(B, 17, 2, T).permute(0, 2, 3, 1).contiguous()
        geom = x[:, 34:, :]

        g_feat = self.st_blocks(kpts).mean(dim=(2, 3))
        m_feat = self.math_net(geom).squeeze(-1)
        return self.classifier(torch.cat([g_feat, m_feat], dim=1))


def build_stage2_model(arch_name: str = "stgcn_le", in_channels: int = NUM_FEATURES, num_classes: int = NUM_CLASSES):
    name = arch_name.lower()
    if name in ("stgcn_le", "stgcn"):
        return LightweightSTGCN(in_channels=in_channels, num_classes=num_classes)
    raise ValueError(f"지원하지 않는 아키텍처: {arch_name}")