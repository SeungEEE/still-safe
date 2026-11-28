import os
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import TensorDataset, DataLoader
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from configs.config import (
    PROCESSED_PATH,
    TRAIN_MODEL_DIR,
    FALL_PTH_PATH,
    NUM_FEATURES,
    NUM_CLASSES,
    CLASS_NAMES,
)
from train_pipeline.model import ARFDNetLite
from train_pipeline.export_onnx import export_all


def compute_class_weights(y_train: np.ndarray, max_weight: float = 10.0) -> torch.Tensor:
    counts = np.bincount(y_train, minlength=NUM_CLASSES).astype(np.float32)
    raw_weights = counts.sum() / (NUM_CLASSES * np.maximum(counts, 1.0))
    # normal(0) 기준으로 정규화 후 과도한 오탐 방지를 위해 상한 제한
    norm_weights = np.clip(raw_weights / raw_weights[0], 1.0, max_weight)
    return torch.tensor(norm_weights, dtype=torch.float32)


@torch.no_grad()
def evaluate(model: nn.Module, loader: DataLoader, device: torch.device):
    model.eval()
    preds, targets = [], []
    for xb, yb in loader:
        logits = model(xb.to(device))
        preds.append(logits.argmax(dim=1).cpu().numpy())
        targets.append(yb.numpy())
    return np.concatenate(preds), np.concatenate(targets)


def main():
    torch.manual_seed(42)
    np.random.seed(42)
    os.makedirs(TRAIN_MODEL_DIR, exist_ok=True)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    data = np.load(PROCESSED_PATH)

    X_train, y_train = data["X_train"], data["y_train"]
    X_val, y_val = data["X_val"], data["y_val"]
    X_test, y_test = data["X_test"], data["y_test"]

    train_loader = DataLoader(
        TensorDataset(torch.from_numpy(X_train), torch.from_numpy(y_train)),
        batch_size=64,
        shuffle=True,
    )
    val_loader = DataLoader(
        TensorDataset(torch.from_numpy(X_val), torch.from_numpy(y_val)),
        batch_size=128,
        shuffle=False,
    )
    test_loader = DataLoader(
        TensorDataset(torch.from_numpy(X_test), torch.from_numpy(y_test)),
        batch_size=128,
        shuffle=False,
    )

    class_weights = compute_class_weights(y_train, max_weight=10.0).to(device)
    print(f"학습 장치: {device} | 클래스 가중치: {[round(w, 2) for w in class_weights.tolist()]}")

    model = ARFDNetLite(in_channels=NUM_FEATURES, num_classes=NUM_CLASSES, dropout=0.3).to(device)
    criterion = nn.CrossEntropyLoss(weight=class_weights)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    epochs = 40
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)

    best_val_score = -1.0

    for ep in range(1, epochs + 1):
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

        val_preds, val_targets = evaluate(model, val_loader, device)
        macro_f1 = f1_score(val_targets, val_preds, average="macro", zero_division=0)
        per_cls_f1 = f1_score(val_targets, val_preds, average=None, zero_division=0)

        if macro_f1 > best_val_score:
            best_val_score = macro_f1
            torch.save(model.state_dict(), FALL_PTH_PATH)

        if ep % 5 == 0 or ep == 1:
            print(
                f"Epoch {ep:02d}/{epochs} | Loss: {total_loss / len(X_train):.4f} | "
                f"Val Macro-F1: {macro_f1:.4f} "
                f"(normal={per_cls_f1[0]:.3f}, falling={per_cls_f1[1]:.3f}, fallen={per_cls_f1[2]:.3f})"
            )

    # 최고 성능 가중치 로드 후 Test 최종 평가
    model.load_state_dict(torch.load(FALL_PTH_PATH, map_location=device, weights_only=True))
    test_preds, test_targets = evaluate(model, test_loader, device)

    print("\n" + "=" * 60)
    print("[최종 Test 평가 결과 - 3클래스 ARFDNetLite]")
    print(classification_report(test_targets, test_preds, target_names=CLASS_NAMES, digits=4))
    print("Confusion Matrix (행=실제 [normal, falling, fallen], 열=예측):")
    print(confusion_matrix(test_targets, test_preds))
    print("=" * 60)

    # 학습된 가중치로 deploy/models/fall_arfdnet.onnx 자동 업데이트
    export_all(pt_path=FALL_PTH_PATH)


if __name__ == "__main__":
    main()