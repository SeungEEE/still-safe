import os
import argparse
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import TensorDataset, DataLoader
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from configs.config import (
    PROCESSED_PATH,
    FALL_PTH_PATH,
    FALL_ONNX_PATH,
    WINDOW_SIZE,
    NUM_FEATURES,
    NUM_CLASSES,
    CLASS_NAMES,
)
from train_pipeline.model import build_stage2_model


def export_stgcn_onnx(model: nn.Module, out_path: str):
    model = model.cpu().eval()
    dummy = torch.zeros(1, NUM_FEATURES, WINDOW_SIZE, dtype=torch.float32)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    torch.onnx.export(
        model,
        dummy,
        out_path,
        input_names=["input"],
        output_names=["logits"],
        opset_version=17,
        do_constant_folding=True,
    )

    try:
        import onnx
        import onnxslim
        m_slim = onnxslim.slim(onnx.load(out_path))
        onnx.save(m_slim, out_path)
    except Exception:
        pass

    import onnxruntime as ort
    sess = ort.InferenceSession(out_path, providers=["CPUExecutionProvider"])
    test_in = np.random.randn(1, NUM_FEATURES, WINDOW_SIZE).astype(np.float32)
    with torch.no_grad():
        pt_out = model(torch.from_numpy(test_in)).numpy()
    ort_out = sess.run(None, {"input": test_in})[0]
    max_diff = float(np.max(np.abs(pt_out - ort_out)))
    size_kb = os.path.getsize(out_path) / 1024.0
    print(f"\n[ONNX 변환 완료] {out_path} ({size_kb:.1f} KB) | 최대 오차: {max_diff:.2e}")


def main():
    parser = argparse.ArgumentParser(description="42D 원근 피처 ST-GCN 학습 및 ONNX 변환")
    parser.add_argument("--arch", type=str, default="stgcn_le")
    parser.add_argument("--epochs", type=int, default=45)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--lr", type=float, default=1.5e-3)
    args = parser.parse_args()

    data = np.load(PROCESSED_PATH)
    X_train, y_train = data["X_train"], data["y_train"]
    X_val, y_val = data["X_val"], data["y_val"]
    X_test, y_test = data["X_test"], data["y_test"]

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = build_stage2_model(args.arch, in_channels=X_train.shape[1], num_classes=NUM_CLASSES).to(device)
    n_params = sum(p.numel() for p in model.parameters())

    counts = np.bincount(y_train, minlength=NUM_CLASSES).astype(np.float32)
    weights = np.clip(counts.max() / np.maximum(counts, 1.0), 1.0, 6.0)
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(weights, device=device), label_smoothing=0.05)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)

    tr_loader = DataLoader(TensorDataset(torch.from_numpy(X_train), torch.from_numpy(y_train)), batch_size=args.batch_size, shuffle=True)
    va_loader = DataLoader(TensorDataset(torch.from_numpy(X_val), torch.from_numpy(y_val)), batch_size=256, shuffle=False)

    print(f"아키텍처: {args.arch} | 파라미터: {n_params:,}개 | 입력: {X_train.shape[1]}D | 장치: {device}")

    best_score = -1.0
    os.makedirs(os.path.dirname(os.path.abspath(FALL_PTH_PATH)), exist_ok=True)

    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        for bx, by in tr_loader:
            bx, by = bx.to(device), by.to(device)
            optimizer.zero_grad()
            loss = criterion(model(bx), by)
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * len(by)
        scheduler.step()

        model.eval()
        va_preds, va_targets = [], []
        with torch.no_grad():
            for bx, by in va_loader:
                preds = model(bx.to(device)).argmax(dim=1).cpu().numpy()
                va_preds.append(preds)
                va_targets.append(by.numpy())
        va_preds = np.concatenate(va_preds)
        va_targets = np.concatenate(va_targets)
        f1s = f1_score(va_targets, va_preds, average=None, labels=[0, 1, 2], zero_division=0)
        macro_f1 = float(np.mean(f1s))

        if macro_f1 > best_score:
            best_score = macro_f1
            torch.save(model.state_dict(), FALL_PTH_PATH)

        if epoch == 1 or epoch % 5 == 0 or epoch == args.epochs:
            print(
                f"Epoch {epoch:02d}/{args.epochs:02d} | Loss: {total_loss / len(y_train):.4f} | "
                f"Val Macro-F1: {macro_f1:.4f} (N={f1s[0]:.3f}, Fg={f1s[1]:.3f}, Fn={f1s[2]:.3f})"
            )

    model.load_state_dict(torch.load(FALL_PTH_PATH, map_location=device))
    model.eval()

    if len(X_test) > 0:
        with torch.no_grad():
            te_preds = model(torch.from_numpy(X_test).to(device)).argmax(dim=1).cpu().numpy()
        print("\n" + "=" * 60)
        print(f"[최종 Test(p4) 평가 결과 - {args.arch} (42D)]")
        print(classification_report(y_test, te_preds, target_names=CLASS_NAMES, digits=4, zero_division=0))
        print("Confusion Matrix:\n", confusion_matrix(y_test, te_preds))

    export_stgcn_onnx(model, FALL_ONNX_PATH)


if __name__ == "__main__":
    main()