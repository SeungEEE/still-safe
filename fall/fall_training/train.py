"""
train_pipeline/train.py
-----------------------
[역할]
4대 데이터셋 통합 파일(`data/processed/stage3_dataset.npz`, shape `(N, 38, 20)`)을 로드해
지정된 Stage 2 아키텍처(`arfdnet` / `mstcn_se` / `stgcn_le`)를 학습하고,
Val Macro-F1 최고 가중치를 `.pth`로 저장한 뒤 미지 피험자 Test(`p4`) 평가 및
배포용 ONNX(`opset=17`) 변환·정합성 검증·CPU 지연시간 벤치마크까지 일괄 수행합니다.
"""

import os
import time
import inspect
import argparse
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
import onnx
import onnxruntime as ort
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from configs.config import (
    BASE_DIR,
    PROCESSED_PATH,
    FALL_PTH_PATH,
    FALL_ONNX_PATH,
    NUM_FEATURES,
    NUM_CLASSES,
    WINDOW_SIZE,
    CLASS_NAMES,
)
from train_pipeline.model import build_stage2_model, MODEL_REGISTRY

FLIP_PAIRS = [(1, 2), (3, 4), (5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 16)]


class WindowDataset(Dataset):
    """
    20프레임 시계열 윈도우 `(38, 20)` 샘플과 3클래스 라벨을 공급하는 PyTorch Dataset.

    - 입력 (생성자): `X` (np.ndarray, shape `(N, 38, 20)`), `y` (np.ndarray, shape `(N,)`),
                     `augment` (bool — 학습 셋만 True), `flip_prob`, `noise_std`
    - 처리 역할: 학습 시 좌우 대칭 반전 + 유효 프레임 한정 가우시안 노이즈 온라인 증강 적용
    - 출력 (`__getitem__`): `(x: torch.FloatTensor (38, 20), y: torch.LongTensor ())`
    """
    def __init__(self, X: np.ndarray, y: np.ndarray, augment: bool = False, flip_prob: float = 0.5, noise_std: float = 0.015):
        """
        윈도우 배열 및 온라인 데이터 증강 설정을 바인딩합니다.

        - 입력 (Input): X `(N, C, T)`, y `(N,)`, augment (bool), flip_prob (float=0.5), noise_std (float=0.015)
        - 출력 (Output): None
        """
        self.X = X
        self.y = y
        self.augment = augment
        self.flip_prob = flip_prob
        self.noise_std = noise_std

    def __len__(self) -> int:
        """
        데이터셋 총 윈도우 샘플 수를 반환합니다.

        - 입력 (Input): 없음 -> 출력 (Output): int
        """
        return len(self.X)

    def _augment(self, x_ct: np.ndarray) -> np.ndarray:
        """
        단일 윈도우 `(38, 20)`에 대해 좌우 반전 및 관절 떨림 모사 가우시안 노이즈 증강을 수행합니다.

        - 입력 (Input): `x_ct` — np.ndarray, shape `(38, 20)`
        - 처리 역할:
          1) `(38, 20) -> (20, 38)` 전치 후 비-0 유효 프레임 마스크(`valid_mask`) 추출
          2) 50% 확률로 앞 34채널 `(20, 17, 2)`의 x부호 반전 + 좌/우 대칭 관절 인덱스 스왑
             (뒤 4채널 torso_angle/aspect_ratio/vy/rel_height는 좌우 대칭 불변량이므로 수정 불필요)
          3) 유효 프레임에만 `N(0, 0.015)` 노이즈 가산 (YOLO 관절 떨림 및 INT8 양자화 오차에 대한 강건성 확보)
        - 출력 (Output): np.ndarray, shape `(38, 20)`
        """
        # 텐서 차원 변화: (38, 20) -> (20, 38)
        x = x_ct.T.copy()  # (T, C)
        # [예외 방어] 무효(0-벡터) 프레임에는 노이즈를 주입하지 않도록 마스크 생성 (0-패딩 오염 방지)
        valid_mask = np.any(x != 0, axis=1, keepdims=True)

        if np.random.rand() < self.flip_prob:
            # 차원 변화: (T, 34) -> (T, 17, 2) -> x좌표 부호 반전 + 좌/우 관절 인덱스 교환 -> (T, 34)
            xy = x[:, :34].reshape(-1, 17, 2)
            xy[:, :, 0] = -xy[:, :, 0]
            for l_idx, r_idx in FLIP_PAIRS:
                xy[:, [l_idx, r_idx]] = xy[:, [r_idx, l_idx]]
            x[:, :34] = xy.reshape(-1, 34)

        if self.noise_std > 0:
            noise = np.random.normal(0.0, self.noise_std, size=x.shape).astype(np.float32)
            x = x + noise * valid_mask

        # 텐서 차원 복원: (20, 38) -> (38, 20)
        return x.T.copy()

    def __getitem__(self, idx: int):
        """
        인덱스 `idx`의 윈도우 샘플을 텐서 쌍 `(x, y)`로 반환합니다.

        - 입력 (Input): idx (int)
        - 출력 (Output): `(torch.FloatTensor shape (38, 20), torch.LongTensor scalar)`
        """
        x = self._augment(self.X[idx]) if self.augment else self.X[idx]
        return torch.from_numpy(x).float(), torch.tensor(self.y[idx], dtype=torch.long)


@torch.no_grad()
def evaluate_loader(model: nn.Module, loader: DataLoader, device: torch.device):
    """
    평가 모드(`model.eval()`, 기울기 계산 비활성)로 DataLoader 전체 예측값과 정답 라벨을 수집합니다.

    - 입력 (Input): model (`nn.Module`), loader (`DataLoader`), device (`torch.device`)
    - 처리 역할: 배치별 `argmax` 예측 인덱스 및 타깃 누적 병합
    - 출력 (Output): `(preds: np.ndarray shape (N,), targets: np.ndarray shape (N,))`
    """
    model.eval()
    preds, targets = [], []
    for xb, yb in loader:
        logits = model(xb.to(device))
        preds.append(logits.argmax(dim=1).cpu().numpy())
        targets.append(yb.numpy())
    return np.concatenate(preds), np.concatenate(targets)


def export_and_benchmark_onnx(model: nn.Module, onnx_path: str, in_channels: int):
    """
    학습 완료된 PyTorch 모델을 배포용 `batch=1` ONNX(opset=17)로 변환하고 수치 정합성·CPU 지연을 검증합니다.

    - 입력 (Input):
      * model       : nn.Module — 학습된 Stage 2 PyTorch 모델
      * onnx_path   : str — 저장할 `.onnx` 파일 경로
      * in_channels : int — 입력 피처 채널 수 (38)
    - 처리 역할:
      1) 더미 텐서 `(1, 38, 20)`으로 ONNX 변환 (`do_constant_folding=True`, PyTorch 2.x 호환 `dynamo=False`)
      2) `onnx.checker` 구조 검증 + PyTorch vs ONNX Runtime 최대 절대 오차(`max_diff`) 출력
      3) 워밍업 30회 + 본 측정 300회로 `batch=1` CPU 평균 추론 지연(ms) 및 파일 크기(KB) 보고
    - 출력 (Output): None (`.onnx` 파일 생성 및 검증 결과 콘솔 출력)
    """
    model_cpu = model.to("cpu").eval()
    # 배포 규격 고정 입력 텐서: (B=1, C=38, T=20)
    dummy = torch.randn(1, in_channels, WINDOW_SIZE, dtype=torch.float32)

    # [버전 호환 방어] PyTorch 2.5+ 기본 dynamo exporter에서 ST-GCN einsum 변환 이슈를 피하기 위해
    # legacy TorchScript 기반 exporter(`dynamo=False`)를 안전하게 선택
    export_kw = {"dynamo": False} if "dynamo" in inspect.signature(torch.onnx.export).parameters else {}
    torch.onnx.export(
        model_cpu,
        dummy,
        onnx_path,
        export_params=True,
        opset_version=17,
        do_constant_folding=True,
        input_names=["input"],
        output_names=["logits"],
        **export_kw,
    )

    onnx.checker.check_model(onnx.load(onnx_path))

    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(onnx_path, so, providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name

    # 수치 무결성 검증: 동일 랜덤 입력에 대한 PyTorch vs ORT 로짓 최대 오차 확인 (1e-6 수준 기대)
    test_x = np.random.randn(1, in_channels, WINDOW_SIZE).astype(np.float32)
    with torch.no_grad():
        pt_out = model_cpu(torch.from_numpy(test_x)).numpy()
    ort_out = sess.run(None, {in_name: test_x})[0]
    max_diff = float(np.max(np.abs(pt_out - ort_out)))

    # 지연 시간 측정 (워밍업 30회 + 300회 평균)
    for _ in range(30):
        sess.run(None, {in_name: test_x})
    t0 = time.perf_counter()
    for _ in range(300):
        sess.run(None, {in_name: test_x})
    mean_ms = (time.perf_counter() - t0) * 1000.0 / 300.0

    size_kb = os.path.getsize(onnx_path) / 1024.0
    print(f"\n[ONNX 변환 & 벤치마크 완료] {onnx_path} ({size_kb:.1f} KB)")
    print(f"  - PyTorch vs ONNX 최대 오차: {max_diff:.2e}")
    print(f"  - Batch=1 CPU 평균 추론 지연: {mean_ms:.4f} ms")


def main():
    """
    CLI 인자를 파싱해 Stage 2 모델 학습, Val Macro-F1 체크포인트 선택, Test(p4) 평가 및 ONNX 변환을 실행합니다.

    - 입력 (CLI): `--arch` (`arfdnet`|`mstcn_se`|`stgcn_le`), `--epochs`, `--batch-size`, `--lr`, `--set-default`
    - 처리 역할:
      1) `stage3_dataset.npz` 로드 (`X_train (53120, 38, 20)`, `X_val (6941, 38, 20)`, `X_test (1136, 38, 20)`)
      2) 클래스 역빈도 가중치 계산(상한 6.0 클리핑 -> 실제 `[1.0, 6.0, 2.56]`) 및 CrossEntropyLoss 구성
      3) AdamW + CosineAnnealingLR 학습, 매 에폭 Val 3클래스 Macro-F1 최고 모델 저장
      4) 최고 체크포인트 복원 후 미지 피험자 Test(`p4`) 리포트·혼동행렬 출력 및 ONNX 변환
    - 출력 (Output): `train_pipeline/weights/fall_<arch>.pth`, `deploy/models/fall_<arch>.onnx`
    """
    parser = argparse.ArgumentParser(description="Stage 2 모델 아키텍처별 학습 및 ONNX 변환")
    parser.add_argument("--arch", type=str, default="arfdnet", choices=list(MODEL_REGISTRY.keys()))
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--set-default", action="store_true", help="학습 후 기본 배포 모델(fall_arfdnet.onnx)로도 덮어쓰기")
    args = parser.parse_args()

    # 실험 재현성을 위한 PyTorch / NumPy 시드 고정
    torch.manual_seed(42)
    np.random.seed(42)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    data = np.load(PROCESSED_PATH)
    X_train, y_train = data["X_train"], data["y_train"]
    X_val, y_val = data["X_val"], data["y_val"]
    X_test, y_test = data["X_test"], data["y_test"]
    in_channels = int(X_train.shape[1])

    train_loader = DataLoader(WindowDataset(X_train, y_train, augment=True), batch_size=args.batch_size, shuffle=True)
    val_loader = DataLoader(WindowDataset(X_val, y_val, augment=False), batch_size=128, shuffle=False)
    test_loader = DataLoader(WindowDataset(X_test, y_test, augment=False), batch_size=128, shuffle=False)

    # [클래스 불균형 보정 설계]
    # Falling(1) 샘플은 Normal(0) 대비 약 1/20로 극소수이므로 역빈도 가중치를 부여하되,
    # 무제한 가중치(약 19.7)를 쓰면 정상 동작에서 과민 오경보가 폭증하므로 상한을 6.0으로 클리핑합니다.
    # (stage3 Train 기준 산출 가중치: [1.0, 6.0, 2.56])
    counts = np.bincount(y_train, minlength=NUM_CLASSES).astype(np.float32)
    raw_w = counts.sum() / (NUM_CLASSES * np.maximum(counts, 1.0))
    weights = np.clip(raw_w / raw_w[0], 1.0, 6.0)
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(weights, dtype=torch.float32, device=device))

    model = build_stage2_model(args.arch, in_channels=in_channels, num_classes=NUM_CLASSES, dropout=0.3).to(device)
    n_params = sum(p.numel() for p in model.parameters())
    print(f"아키텍처: {args.arch} | 파라미터: {n_params:,}개 | 장치: {device} | 클래스 가중치: {np.round(weights, 2).tolist()}")

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)

    pth_out = os.path.join(os.path.dirname(FALL_PTH_PATH), f"fall_{args.arch}.pth")
    onnx_out = os.path.join(os.path.dirname(FALL_ONNX_PATH), f"fall_{args.arch}.onnx")
    os.makedirs(os.path.dirname(pth_out), exist_ok=True)
    os.makedirs(os.path.dirname(onnx_out), exist_ok=True)

    best_score = -1.0
    for ep in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        for xb, yb in train_loader:
            xb, yb = xb.to(device), yb.to(device)
            optimizer.zero_grad()
            loss = criterion(model(xb), yb)
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * len(xb)
        scheduler.step()

        # [체크포인트 선택 기준] 다수 클래스(Normal) 편향을 피하기 위해 Accuracy 대신 3클래스 Macro-F1로 최적 에폭 선정
        val_preds, val_targets = evaluate_loader(model, val_loader, device)
        f1_per_cls = f1_score(val_targets, val_preds, average=None, labels=[0, 1, 2], zero_division=0)
        macro_f1 = float(np.mean(f1_per_cls))

        if macro_f1 > best_score:
            best_score = macro_f1
            torch.save(model.state_dict(), pth_out)

        if ep % 5 == 0 or ep == 1:
            print(
                f"Epoch {ep:02d}/{args.epochs} | Loss: {total_loss/len(X_train):.4f} | "
                f"Val Macro-F1: {macro_f1:.4f} (normal={f1_per_cls[0]:.3f}, falling={f1_per_cls[1]:.3f}, fallen={f1_per_cls[2]:.3f})"
            )

    # 최고 성능 가중치 복원 후 미지 피험자 Test(p4) 최종 평가 및 ONNX 내보내기
    model.load_state_dict(torch.load(pth_out, map_location=device, weights_only=True))
    test_preds, test_targets = evaluate_loader(model, test_loader, device)

    print("\n" + "=" * 60)
    print(f"[최종 Test(p4) 평가 결과 - {args.arch}]")
    print(classification_report(test_targets, test_preds, target_names=CLASS_NAMES, digits=4, zero_division=0))
    print("Confusion Matrix (행=실제 [normal, falling, fallen], 열=예측):")
    print(confusion_matrix(test_targets, test_preds))
    print("=" * 60)

    export_and_benchmark_onnx(model, onnx_out, in_channels=in_channels)
    if args.set_default:
        torch.save(model.state_dict(), FALL_PTH_PATH)
        export_and_benchmark_onnx(model, FALL_ONNX_PATH, in_channels=in_channels)
        print(f"[기본 모델 갱신 완료] -> {FALL_ONNX_PATH}")


if __name__ == "__main__":
    main()

"""

python -m train_pipeline.train --arch arfdnet
python -m train_pipeline.train --arch mstcn_se
python -m train_pipeline.train --arch stgcn_le

"""