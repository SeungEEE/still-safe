"""
deploy/quantize_yolo.py
-----------------------
[역할]
Stage 1 `YOLO11n-pose` FP32 ONNX 모델을 Le2i 10 FPS 프레임 캘리브레이션 데이터로
QDQ Static INT8(Activation `QUInt8`, Weight `QInt8`, `per_channel=True`) 양자화합니다.
출력 박스·관절 좌표의 양자화 왜곡을 막기 위해 그래프 말단 노드(`--exclude-tail`)는 FP32로 보호합니다.
"""

import os
import glob
import argparse
import cv2
import numpy as np
import onnx
from onnxruntime.quantization import (
    CalibrationDataReader,
    QuantFormat,
    QuantType,
    quantize_static,
)
from onnxruntime.quantization.shape_inference import quant_pre_process

from configs.config import BASE_DIR, POSE_ONNX_PATH, IMG_SIZE
import core.preprocess as proc


class Le2iPoseCalibReader(CalibrationDataReader):
    """
    Le2i `1_clean_10fps` 영상에서 균등 간격으로 샘플링한 프레임을 `preprocess_frame()`으로 전처리해
    ONNX Runtime 정적 양자화 캘리브레이션 데이터를 공급하는 Reader 클래스.

    - 입력 (생성자): `le2i_dir`, `input_name`, `scenes` (캘리브레이션 전용 씬 목록), `num_samples`, `imgsz`
    - 출력 (`get_next`): `dict[str, np.ndarray] | None` — `{input_name: (1, 3, imgsz, imgsz) float32}`
    """

    def __init__(self, le2i_dir: str, input_name: str, scenes: list, num_samples: int = 120, imgsz: int = IMG_SIZE):
        """
        캘리브레이션 대상 씬의 프레임을 미리 수집하고 이터레이터를 초기화합니다.

        - 입력 (Input): le2i_dir (str), input_name (str), scenes (list[str]), num_samples (int=120), imgsz (int=IMG_SIZE)
        - 출력 (Output): None
        """
        self.input_name = input_name
        self.imgsz = imgsz
        self.samples = self._collect_samples(le2i_dir, scenes, num_samples)
        self._iter = iter(self.samples)

    def _collect_samples(self, le2i_dir: str, scenes: list, num_samples: int):
        """
        지정된 씬 폴더들의 영상에서 시간축 균등 간격으로 총 `num_samples`장의 전처리 입력 텐서를 수집합니다.

        - 입력 (Input): le2i_dir (str), scenes (list[str]), num_samples (int)
        - 처리 역할: 비대상 프레임은 `cap.grab()`으로 고속 스킵하고 대상 인덱스만 디코딩·letterbox 전처리
        - 출력 (Output): `list[dict[str, np.ndarray]]`
        """
        video_files = []
        for scene in scenes:
            for ext in ("*.mp4", "*.avi"):
                pattern = os.path.join(le2i_dir, scene, "**", ext)
                video_files.extend(sorted(glob.glob(pattern, recursive=True)))

        if not video_files:
            raise RuntimeError(f"캘리브레이션용 영상을 찾지 못했습니다: {le2i_dir} ({scenes})")

        per_vid = max(1, num_samples // len(video_files))
        data = []

        for vp in video_files:
            cap = cv2.VideoCapture(vp)
            if not cap.isOpened():
                continue

            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if total <= 0:
                total = 100
            target_indices = set(np.linspace(0, max(0, total - 1), per_vid, dtype=int).tolist())

            frame_idx = 0
            try:
                while True:
                    if frame_idx not in target_indices:
                        if not cap.grab():
                            break
                        frame_idx += 1
                        continue

                    ok, frame = cap.read()
                    if not ok or frame is None:
                        break
                    _, _, _, x = proc.preprocess_frame(frame, size=self.imgsz)
                    data.append({self.input_name: x.astype(np.float32)})
                    frame_idx += 1

                    if len(data) >= num_samples:
                        break
            except cv2.error:
                pass
            finally:
                cap.release()

            if len(data) >= num_samples:
                break

        print(f"[캘리브레이션] 총 {len(data)}장 수집 완료 (씬: {scenes}, imgsz={self.imgsz})")
        return data

    def get_next(self):
        """
        다음 캘리브레이션 입력 딕셔너리를 반환합니다(소진 시 `None`).

        - 입력 (Input): 없음 -> 출력 (Output): `dict[str, np.ndarray] | None`
        """
        return next(self._iter, None)


def find_tail_nodes_to_exclude(model_path: str, tail_count: int = 12):
    """
    박스·관절 출력 좌표의 양자화 정밀도 저하를 방지하기 위해 ONNX 그래프 말단 노드 이름을 추출합니다.

    - 입력 (Input): model_path (str — 전처리된 ONNX 경로), tail_count (int, 기본 12)
    - 출력 (Output): `list[str]` — FP32로 유지할 말단 노드 이름 목록
    """
    model = onnx.load(model_path)
    nodes = model.graph.node
    exclude = [n.name for n in nodes[-tail_count:] if n.name]
    return exclude


def main():
    """
    CLI 인자를 파싱해 ONNX 그래프 전처리(`quant_pre_process`), 말단 노드 제외, QDQ Static INT8 양자화를 실행합니다.

    - 입력 (CLI): `--fp32-yolo`, `--out-int8`, `--le2i-dir`, `--calib-scenes`, `--num-samples`, `--exclude-tail`, `--imgsz`
    - 처리 역할: 임시 `_prep.onnx` 생성 -> 정적 양자화 -> 임시 파일 정리 및 용량 절감(MB) 출력
    - 출력 (Output): None (`--out-int8` INT8 ONNX 파일 생성)
    """
    parser = argparse.ArgumentParser(description="YOLO11n-Pose ONNX 정적 INT8 양자화")
    parser.add_argument("--fp32-yolo", type=str, default=POSE_ONNX_PATH, help="입력 FP32 YOLO ONNX 경로")
    parser.add_argument(
        "--out-int8",
        type=str,
        default=os.path.join(os.path.dirname(POSE_ONNX_PATH), "yolo11n-pose_int8.onnx"),
        help="출력 INT8 ONNX 경로",
    )
    parser.add_argument("--le2i-dir", type=str, default=os.path.join(BASE_DIR, "data", "1_clean_10fps"))
    parser.add_argument(
        "--calib-scenes",
        nargs="+",
        default=["Coffee_room_01", "Home_01"],
        help="캘리브레이션에 사용할 씬 (평가 씬과 분리 권장)",
    )
    parser.add_argument("--num-samples", type=int, default=120, help="캘리브레이션 프레임 수")
    parser.add_argument("--exclude-tail", type=int, default=12, help="양자화 제외할 말단 노드 수")
    parser.add_argument("--imgsz", type=int, default=IMG_SIZE, help="입력 해상도 (기본 320, 비교용 640)")
    args = parser.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(args.out_int8)), exist_ok=True)
    prep_path = args.out_int8.replace(".onnx", "_prep.onnx")

    print(f"[1/3] 그래프 전처리 (shape inference & optimization): {args.fp32_yolo}")
    quant_pre_process(args.fp32_yolo, prep_path)

    model = onnx.load(prep_path)
    input_name = model.graph.input[0].name
    exclude_nodes = find_tail_nodes_to_exclude(prep_path, args.exclude_tail)
    print(f"[2/3] 말단 노드 {len(exclude_nodes)}개 FP32 유지 (좌표 정밀도 보호)")

    reader = Le2iPoseCalibReader(
        le2i_dir=args.le2i_dir,
        input_name=input_name,
        scenes=args.calib_scenes,
        num_samples=args.num_samples,
        imgsz=args.imgsz,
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