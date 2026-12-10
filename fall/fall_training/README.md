# training/fall/

개발 PC(또는 Colab)에서 4대 낙상 데이터셋(**Le2i · UR Fall · MCFD · Custom**)을 전처리하고, Stage 2 시계열 3클래스(`Normal=0`, `Falling=1`, `Fallen=2`) 낙상 분류 모델을 학습·평가한 뒤 Raspberry Pi 4 배포용 `.onnx` 파일로 내보내는 오프라인 학습 파이프라인입니다. (Raspberry Pi 배포 시 이 폴더는 제외합니다.)

> **구조 참고 (이전 위치: `fall/train_pipeline/`)**
> 이 폴더의 스크립트들은 학습–추론 간 입력 분포 불일치(Train-Inference Skew)를 막기 위해 `fall/configs/config.py`(SSOT 상수)와 `fall/core/preprocess.py`(`extract_math_features` 등)를 공유하며, 내부 임포트가 `configs.*`, `core.*`, `train_pipeline.*` 경로를 기준으로 작성되어 있습니다. 실행 시 `fall/` 기준 모듈 경로(`PYTHONPATH` 또는 기존 `fall/train_pipeline/` 배치)를 맞춰 실행해야 합니다.

---

## 지원 Stage 2 모델 아키텍처 (`model.py`)

공통 입출력 규격은 입력 `(B, 38, 20)` (`C=38` 골반·척추 정규화 17관절 좌표 `34D` + 전역 기하·속도 `4D`, `T=20` 프레임 = `2.0초 @ 10 FPS`), 출력 `(B, 3)` 로짓입니다.

| CLI 키 (`--arch`) | 클래스명 | 구조 | 파라미터 / ONNX 용량 | 비고 |
| :--- | :--- | :--- | :---: | :--- |
| `stgcn_le` | `LightweightSTGCN` | 3-Layer ST-GCN (고정 뼈대 + 학습 가능 엣지) + 전역 기하 Conv1d Dual-Stream | 20,006 / 82.9 KB | **최종 Pi 4 실배포 채택 모델** (`fall_stgcn_le.onnx`) |
| `mstcn_se` | `MSTCNSE` | Multi-Scale Dilated TCN (`dilation=1,2,4`) + 1D SE-Block | 48,867 / 197.5 KB | 대안 후보 |
| `arfdnet` | `ARFDNetLite` | 1D-CNN + 단층 GRU + Global Avg/Max Pooling | 53,379 / 210.9 KB | 기존 기준선(Baseline) |

---

## 파일 설명

### 1. 데이터 다운로드 · 라벨링 · 개별 전처리 (`10 FPS` 관절 `.npz` 생성)
* `step1_clean_10fps.py` — **Le2i** 원본 `.avi` 오디오 제거 및 `10 FPS` `.mp4` 정제, 프레임별 3클래스 라벨 매칭 (`stage1_meta.npz`)
* `step2_extract_pose.py` — **Le2i** 정제 영상에서 Pose 모델(`yolo11n-pose.pt` 등)로 17개 관절 추출 (`stage2_keypoints.npz`, `SAVE_VIS=True` 시 스켈레톤 시각화 영상 생성)
* `download_urfall.py` — **UR Fall** 공식 RGB ZIP(낙상 30×2카메라, ADL 40) 및 라벨 CSV 자동 다운로드·압축 해제
* `prep_urfall.py` — **UR Fall** `30 → 10 FPS` 균일 샘플링, 배포용 Pose ONNX(`POSE_ONNX_PATH`) 관절 추출 및 3클래스 변환 (`urfall_3cls_10fps.npz`)
* `download_mcfd.py` — **MCFD** 로컬 ZIP(`chute01.zip`~`chute24.zip`) 시나리오별 압축 해제
* `prep_mcfd.py` — **MCFD** 24시나리오×8카메라 동기화 지연 보정(Technical Report + Erratum 반영), `10 FPS` 샘플링 및 Pose ONNX 관절 추출 (`mcfd_3cls_10fps.npz`)
* `label_custom.py` — **Custom** 현장 영상(`data/raw_custom/`) `10 FPS` 키보드 3클래스(`0/1/2`) + `Ignore(-1)` 라벨러 (`custom_labels.json`, `4-*` 정상 자동 처리, 다인원 `two` 영상 제외)
* `prep_custom.py` — `custom_labels.json` 기반 **Custom** 영상 `10 FPS` Pose ONNX 관절·38D 피처 추출 (`custom_3cls_10fps.npz`)

### 2. 통합 데이터셋 구축
* `step3_build_dataset.py` — 4대 데이터셋(`Le2i` · `UR Fall` · `MCFD` · `Custom`) 통합 후 `stage3_dataset.npz` 구축
  * 누수(Data Leakage) 방지 분할: `Le2i` 영상 단위 / `UR Fall` 이벤트 단위(누움 포함 모호 ADL 제외) / `MCFD` 시나리오 단위(8카메라 동시 배정) / `Custom` 피험자 단위(`p1~p3` Train·Val, `p4` 미지 피험자 Test 격리)
  * `core.preprocess.extract_math_features`로 38D 피처 변환 및 슬라이딩 윈도우(`T=20`) 생성 (Train 좌우 반전 증강, 커스텀 `stride=1` + 3배 오버샘플링)

### 3. 모델 정의 · 학습 · 평가 · ONNX 변환
* `model.py` — Stage 2 시계열 분류 모델 3종(`ARFDNetLite`, `MSTCNSE`, `LightweightSTGCN`) 및 아키텍처 팩토리(`MODEL_REGISTRY`, `build_stage2_model`) 정의
* `train.py` — `stage3_dataset.npz` 로드 후 지정 아키텍처 학습, Val 3클래스 Macro-F1 최고 체크포인트(`.pth`) 저장, 미지 피험자 Test(`p4`) 리포트·혼동행렬 출력, 배치 1 고정 `.onnx`(`opset=17`) 변환·PyTorch vs ONNX Runtime 수치 정합성 검증·CPU 추론 지연 벤치마크 일괄 수행
  * 클래스 불균형 보정(역빈도 가중치 상한 `6.0` 클리핑) 및 온라인 좌우 반전 + 유효 프레임 한정 가우시안 노이즈(`std=0.015`) 증강 적용
* `eval_events.py` — 배포용 Stage 2 ONNX 모델 정량 검증
  1. 윈도우 샘플 단위 평가(`stage3_dataset.npz`의 `X_test`): 3클래스 리포트 및 이진 낙상(`Falling+Lying vs Normal`) Accuracy·Precision·Recall·F1·PR-AUC
  2. 영상(이벤트) 단위 실시간 시뮬레이션(`stage2_keypoints.npz` Le2i Test 30개 영상): 임계값(`0.55 / 0.65 / 0.75`) × 연속 트리거(`--streak 2`) 스윕 검증
* `export_onnx.py` — Stage 1 Pose ONNX(`yolo11n-pose.onnx`) 및 초기 기준선 `ARFDNetLite`(`fall_arfdnet.onnx`) 단독 내보내기·`np.allclose` 검증 (최신 Stage 2 3종 아키텍처 ONNX 변환은 `train.py`에 통합)

---

## 실행 순서 및 예시 명령어

```bash
# 1. 개별 데이터셋 전처리 (필요한 데이터셋만 선택 실행)
python -m train_pipeline.step1_clean_10fps
python -m train_pipeline.step2_extract_pose

python -m train_pipeline.download_urfall
python -m train_pipeline.prep_urfall

python -m train_pipeline.download_mcfd
python -m train_pipeline.prep_mcfd

python -m train_pipeline.label_custom
python -m train_pipeline.prep_custom

# 2. 4대 데이터셋 통합 윈도우(.npz) 구축
python -m train_pipeline.step3_build_dataset

# 3. Stage 2 모델 학습 + Test(p4) 평가 + ONNX 변환/벤치마크
python -m train_pipeline.train --arch stgcn_le --epochs 40
# 기타 아키텍처 비교 시: --arch arfdnet | --arch mstcn_se

# 4. 배포용 ONNX 윈도우/이벤트 단위 정량 평가
python -m train_pipeline.eval_events --onnx deploy/models/fall_stgcn_le.onnx --streak 2
```
