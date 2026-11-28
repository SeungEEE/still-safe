import torch
import torch.nn as nn

class ARFDNetLite(nn.Module):
    """
        ARFDNet 아이디어를 라즈베리파이(ONNX)용으로 경량화한 모델
        - 입력: (Batch, 38, 20) -> 38개 관절/수학 피처 x 20프레임(2.0초)
        - 출력: (Batch, 3)      -> [0: Normal, 1: Falling, 2: Fallen]
    """
    def __init__(self, in_channels: int = 38, num_classes: int = 3, dropout: float = 0.3):
        super().__init__()
        # 1D-CNN: 짧은 순간(0.2~0.3초)의 급격한 관절 패턴 추출
        self.conv = nn.Sequential(
            nn.Conv1d(in_channels, 64, kernel_size=3, padding=1),
            nn.BatchNorm1d(64),
            nn.ReLU(inplace=True),
            nn.MaxPool1d(2),  # 시간 길이 압축: 20 -> 10
            nn.Conv1d(64, 64, kernel_size=3, padding=1),
            nn.BatchNorm1d(64),
            nn.ReLU(inplace=True),
        )

        # GRU: 10개의 압축된 시간 조각을 순서대로 읽으며 흐름 기억
        self.gru = nn.GRU(
            input_size=64,
            hidden_size=32,
            num_layers=1,
            batch_first=True
        )

        # Latent Feature Pooling(평균 32 + 최댓값 32 = 64)을 받아 최종 판정
        self.classifier = nn.Sequential(
            nn.Dropout(dropout),
            nn.Linear(32 * 2, 32),
            nn.ReLU(inplace=True),
            nn.Linear(32, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # 1. 1D-CNN 통과: (B, 38, 20) -> (B, 64, 10)
        feat = self.conv(x)

        # 2. GRU는 (Batch, Time, Feature) 순서를 원하므로 축 뒤집기: (B, 10, 64)
        feat = feat.transpose(1, 2)
        seq_out, _ = self.gru(feat)  # (B, 10, 32) -> 매 시점의 속마음(Latent Feature)

        # 3. Latent Feature Pooling:
        # 마지막 시점 하나만 보지 않고, 2초 전체의 '평균 특징'과 '가장 강했던 순간(최댓값)'을 합침
        avg_pool = seq_out.mean(dim=1)         # (B, 32) - 전체적인 자세 흐름 요약
        max_pool = seq_out.max(dim=1).values   # (B, 32) - 쿵! 했던 결정적 순간 포착
        pooled = torch.cat([avg_pool, max_pool], dim=1)  # (B, 64)

        # 4. 최종 3클래스 점수(Logits) 출력: (B, 3)
        return self.classifier(pooled)