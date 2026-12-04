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
    def __init__(self, X: np.ndarray, y: np.ndarray, augment: bool = False, flip_prob: float = 0.5, noise_std: float = 0.015):
        self.X = X
        self.y = y
        self.augment = augment
        self.flip_prob = flip_prob
        self.noise_std = noise_std

    def __len__(self) -> int:
        return len(self.X)

    def _augment(self, x_ct: np.ndarray) -> np.ndarray:
        x = x_ct.T.copy()  # (T, C)
        valid_mask = np.any(x != 0, axis=1, keepdims=True)

        if np.random.rand() < self.flip_prob:
            xy = x[:, :34].reshape(-1, 17, 2)
            xy[:, :, 0] = -xy[:, :, 0]
            for l_idx, r_idx in FLIP_PAIRS:
                xy[:, [l_idx, r_idx]] = xy[:, [r_idx, l_idx]]
            x[:, :34] = xy.reshape(-1, 34)

        if self.noise_std > 0:
            noise = np.random.normal(0.0, self.noise_std, size=x.shape).astype(np.float32)
            x = x + noise * valid_mask

        return x.T.copy()

    def __getitem__(self, idx: int):
        x = self._augment(self.X[idx]) if self.augment else self.X[idx]
        return torch.from_numpy(x).float(), torch.tensor(self.y[idx], dtype=torch.long)


@torch.no_grad()
def evaluate_loader(model: nn.Module, loader: DataLoader, device: torch.device):
    model.eval()
    preds, targets = [], []
    for xb, yb in loader:
        logits = model(xb.to(device))
        preds.append(logits.argmax(dim=1).cpu().numpy())
        targets.append(yb.numpy())
    return np.concatenate(preds), np.concatenate(targets)


def export_and_benchmark_onnx(model: nn.Module, onnx_path: str, in_channels: int):
    model_cpu = model.to("cpu").eval()
    dummy = torch.randn(1, in_channels, WINDOW_SIZE, dtype=torch.float32)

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
    parser = argparse.ArgumentParser(description="Stage 2 모델 아키텍처별 학습 및 ONNX 변환")
    parser.add_argument("--arch", type=str, default="arfdnet", choices=list(MODEL_REGISTRY.keys()))
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--set-default", action="store_true", help="학습 후 기본 배포 모델(fall_arfdnet.onnx)로도 덮어쓰기")
    args = parser.parse_args()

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

    # 클래스 불균형 가중치 (상한 6.0으로 과경보 억제)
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