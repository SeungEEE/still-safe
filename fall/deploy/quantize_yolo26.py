"""
deploy/quantize_yolo26.py
-------------------------
[역할]
최종 채택 Stage 1 모델 `YOLO26n-pose` FP32 ONNX를 QDQ Static INT8(`QUInt8` 활성화, `QInt8` 가중치, `per_channel=True`)로 양자화합니다.
YOLO26의 One2One 출력 헤드 좌표·신뢰도 왜곡을 막기 위해 그래프 말단 18개 노드를 FP32로 보호합니다.
"""

import os
import argparse
import onnx
from onnxruntime.quantization import QuantFormat, QuantType, quantize_static
from onnxruntime.quantization.shape_inference import quant_pre_process

from configs.config import BASE_DIR, DEPLOY_MODEL_DIR
from deploy.quantize_yolo import Le2iPoseCalibReader


def find_yolo26_head_nodes(model_path: str, tail_count: int = 18) -> list[str]:
    """
    YOLO26 One2One 출력 헤드의 좌표·점수 왜곡을 방어하기 위해 그래프 말단 노드 이름을 추출합니다.

    - 입력 (Input): model_path (str — 전처리된 ONNX 경로), tail_count (int, 기본 18)
    - 출력 (Output): `list[str]` — 양자화 제외(FP32 유지) 대상 노드 이름 목록
    """
    model = onnx.load(model_path)
    nodes = model.graph.node
    return [n.name for n in nodes[-tail_count:] if n.name]


def main():
    """
    CLI 인자를 파싱해 `YOLO26n-pose` ONNX 전처리, 말단 헤드 FP32 보호, QDQ Static INT8 양자화를 수행합니다.

    - 입력 (CLI): `--fp32-yolo`, `--out-int8`, `--le2i-dir`, `--calib-scenes`, `--num-samples`, `--exclude-tail`
    - 처리 역할: `quant_pre_process` -> `Le2iPoseCalibReader` 캘리브레이션 -> `quantize_static` -> 임시 파일 삭제 및 용량 보고
    - 출력 (Output): None (`--out-int8` INT8 ONNX 파일 생성)
    """
    parser = argparse.ArgumentParser(description="YOLO26n-Pose ONNX 정적 INT8 양자화")
    parser.add_argument(
        "--fp32-yolo",
        type=str,
        default=os.path.join(DEPLOY_MODEL_DIR, "yolo26n-pose.onnx"),
    )
    parser.add_argument(
        "--out-int8",
        type=str,
        default=os.path.join(DEPLOY_MODEL_DIR, "yolo26n-pose_int8.onnx"),
    )
    parser.add_argument("--le2i-dir", type=str, default=os.path.join(BASE_DIR, "data", "1_clean_10fps"))
    parser.add_argument("--calib-scenes", nargs="+", default=["Coffee_room_01", "Home_01"])
    parser.add_argument("--num-samples", type=int, default=120)
    parser.add_argument("--exclude-tail", type=int, default=18)
    args = parser.parse_args()

    prep_path = args.out_int8.replace(".onnx", "_prep.onnx")
    print(f"[1/3] 그래프 전처리: {args.fp32_yolo}")
    quant_pre_process(args.fp32_yolo, prep_path)

    model = onnx.load(prep_path)
    input_name = model.graph.input[0].name
    exclude_nodes = find_yolo26_head_nodes(prep_path, args.exclude_tail)
    print(f"[2/3] 출력 헤드 말단 노드 {len(exclude_nodes)}개 FP32 유지")

    reader = Le2iPoseCalibReader(
        le2i_dir=args.le2i_dir,
        input_name=input_name,
        scenes=args.calib_scenes,
        num_samples=args.num_samples,
    )

    print(f"[3/3] INT8 정적 양자화 실행 -> {args.out_int8}")
    quantize_static(
        model_input=prep_path,
        model_output=args.out_int8,
        calibration_data_reader=reader,
        quant_format=QuantFormat.QDQ,
        activation_type=QuantType.QUInt8,
        weight_type=QuantType.QInt8,
        per_channel=True,
        nodes_to_exclude=exclude_nodes,
    )

    if os.path.exists(prep_path):
        os.remove(prep_path)

    fp32_mb = os.path.getsize(args.fp32_yolo) / (1024 * 1024)
    int8_mb = os.path.getsize(args.out_int8) / (1024 * 1024)
    print(f"[완료] 모델 크기: {fp32_mb:.2f} MB -> {int8_mb:.2f} MB ({args.out_int8})")


if __name__ == "__main__":
    main()