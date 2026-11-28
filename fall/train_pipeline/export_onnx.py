import os
import shutil
import numpy as np
import torch
import onnx
import onnxruntime as ort
from ultralytics import YOLO

from configs.config import (
    TRAIN_MODEL_DIR,
    DEPLOY_MODEL_DIR,
    POSE_PT_PATH,
    FALL_PTH_PATH,
    POSE_ONNX_PATH,
    FALL_ONNX_PATH,
    IMG_SIZE,
    NUM_FEATURES,
    WINDOW_SIZE,
    NUM_CLASSES,
)
from train_pipeline.model import ARFDNetLite


def export_all(pt_path: str = FALL_PTH_PATH):
    os.makedirs(TRAIN_MODEL_DIR, exist_ok=True)
    os.makedirs(DEPLOY_MODEL_DIR, exist_ok=True)

    # 1. Stage 1: yolo11n-pose.onnx 생성 (imgsz=320, opset=17)
    if not os.path.exists(POSE_ONNX_PATH):
        print("[1/2] yolo11n-pose.onnx 내보내는 중...")
        src = POSE_PT_PATH if os.path.exists(POSE_PT_PATH) else "yolo11n-pose.pt"
        exported_path = YOLO(src).export(format="onnx", imgsz=IMG_SIZE, opset=17)
        if os.path.abspath(exported_path) != os.path.abspath(POSE_ONNX_PATH):
            shutil.move(exported_path, POSE_ONNX_PATH)
        print(f" -> 저장 완료: {POSE_ONNX_PATH}")
    else:
        print(f"[1/2] 이미 존재함 (건너뜀): {POSE_ONNX_PATH}")

    # 2. Stage 2: ARFDNetLite -> fall_arfdnet.onnx 생성 (가중치 파일 없으면 초기 더미 가중치)
    print("[2/2] fall_arfdnet.onnx 내보내는 중...")
    model = ARFDNetLite(in_channels=NUM_FEATURES, num_classes=NUM_CLASSES)
    if pt_path and os.path.exists(pt_path):
        model.load_state_dict(torch.load(pt_path, map_location="cpu"))
        print(f" -> 학습 가중치 로드: {pt_path}")
    else:
        print(" -> 학습 가중치 없음: 파이프라인 개통용 초기(더미) 가중치로 생성")

    model.eval()
    dummy = torch.randn(1, NUM_FEATURES, WINDOW_SIZE, dtype=torch.float32)

    torch.onnx.export(
        model,
        dummy,
        FALL_ONNX_PATH,
        input_names=["input"],
        output_names=["logits"],
        opset_version=17,
        dynamo=False,
    )

    # 무결성 및 PyTorch vs ORT 일치 검증
    onnx.checker.check_model(FALL_ONNX_PATH)
    sess = ort.InferenceSession(FALL_ONNX_PATH, providers=["CPUExecutionProvider"])
    ort_out = sess.run(["logits"], {"input": dummy.numpy()})[0]
    with torch.no_grad():
        pt_out = model(dummy).numpy()

    assert np.allclose(pt_out, ort_out, atol=1e-5), "PyTorch와 ONNX 출력 불일치!"
    print(f" -> 저장 및 검증 완료: {FALL_ONNX_PATH} (최대 오차: {np.max(np.abs(pt_out - ort_out)):.2e})")


if __name__ == "__main__":
    export_all()