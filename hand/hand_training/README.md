# StillSafe Pi A 손 끼임 감지 모델 학습 기록

StillSafe Pi A는 **YOLO11n-seg 손 세그멘테이션**으로 얻은 마스크를 위험구역과 비교해 손 관측 상태를 중앙 장치에 전달한다. 운영 모델은 **V5, 320×320, INT8, Sony IMX500**이다. 이 폴더는 EgoHands 기준 모델부터 실제 환경 적응, 장갑 데이터 보강, 양자화 전후 평가까지의 Colab 기록을 담고 있다.

저장된 320 입력 공통 평가에서 V5의 시뮬레이션 장갑 mask mAP50–95는 79.87%로 비교한 네 모델 중 가장 높았다. CPU에서 수행한 별도 양자화 전후 비교에서 V5 INT8의 mask mAP50–95는 실제 83.94%, EgoHands 57.19%, 시뮬레이션 장갑 81.46%였다.

[26번 장갑·Replay 데이터](26_simulation_glove_preprocessing_replay_dataset_preparation.ipynb) · [27번 V5 학습·변환](27_v5_glove_replay_training_imx500_quantization_320.ipynb) · [29번 공통 평가](29_v1_v3_v4_v5_common_evaluation_320_640.ipynb) · [30번 최종 비교](30_v5_int8_final_comparison_evaluation_320.ipynb) · [Pi A 운영 README](../../hand/README.md)

## 전체 학습 파이프라인

```mermaid
flowchart TD
    Ego["EgoHands 짝 영상 분할 및 YOLO 변환 · 01"] --> V1["V1 640 기준 학습 · 01"]
    Ego --> V2["GlovEgo 합성 혼합 · V2 학습 중단 · 05–07"]
    V1 --> V2
    R["실제 촬영 COCO 정리 및 영상 단위 분할 · 13–15"] --> F["개발 943장 5-Fold · 16–19"]
    V1 --> F
    F --> D["어려운 Fold 4의 영상별 오류 분석 · 20"]
    F --> V3["실제 development 943장 적응 · V3 기록 · 21"]
    D --> AB["저학습률과 EgoHands Replay 비교 · 21"]
    V1 --> AB
    V3 --> AB
    AB --> V4["실제 943장 + EgoHands 472장 · V4 최종 학습 · 21"]
    V4 --> Q4["V4 640 및 320 INT8 비교 · 23–24"]
    G["시뮬레이션 장갑 309장 촬영 묶음 분할 · 26"] --> M["장갑 213 + 실제 142 + EgoHands 71 · 26"]
    V4 --> M
    V4 --> V5["V5 320 추가 학습 · 27"]
    M --> V5
    V5 --> Q["보정 100장 및 V5 320 INT8 변환 · 27"]
    V1 --> C["원본 PT 4모델 × 3데이터셋 × 2해상도 · 29"]
    V3 --> C
    V4 --> C
    V5 --> C
    Q --> E["V5 PT와 INT8 평가 · 28, 30"]
    C --> E
    Q --> P["Pi A 배포용 network.rpk"]
```

## 데이터셋 구성

| 데이터 | 준비 및 분할 | 학습·평가에서 확인된 사용 |
| --- | --- | --- |
| EgoHands | 48개 영상 4,800장. 짝 시점 영상 24그룹을 분리하고 빈 손 주석 13장을 제외해 train/val/test 3,587/600/600장 구성 | V1의 학습·검증·시험, V2 혼합 학습, V4·V5의 Replay 원천. 공통 시험은 600장 / 손 2,073개 |
| 실제 촬영 | 최초 887장 / 손 1,629개. 추가 촬영분을 병합한 최종 1,113장은 development 943장 / 손 1,606개 / 배경 54장과 test 170장 / 손 279개 / 배경 14장 | 943장으로 5-Fold 구성을 만들고 V3·V4 최종 학습에 사용. V5 Replay로 실제 학습 이미지 142장 사용. test는 영상 4·12·14·15 |
| GlovEgo 합성 | COCO 원본 검사 후 3,600/600/600장 부분집합을 선정·변환 | V2에서 EgoHands와 혼합해 학습을 시작했다. 100 epoch 계획은 완료되지 않았다 |
| 시뮬레이션 환경 장갑 | 신규 촬영 16묶음, 309장 / 손 483개. 촬영 묶음별 train/val/test 213/50/46장. test는 손 66개와 배경 3장 | train 213장은 V5 추가 학습, val 50장은 가중치 선택, test 46장은 29·30의 시뮬레이션 평가에 사용 |
| Replay | Fold 1 B는 EgoHands train 379장, V4 최종은 93장을 더한 472장. V5 혼합 train은 신규 213 + 실제 142 + EgoHands 71장 | V4 최종은 실제 943 + EgoHands 472장의 1,415장으로 학습. V5는 V4 `last.pt`에서 시작해 혼합 426장으로 학습 |

[01번 EgoHands](01_v1_egohands_preprocessing_training_640.ipynb) · [05번 GlovEgo](05_v2_glovego_preprocessing_yolo_conversion.ipynb) · [14번 실제 촬영 병합](14_real_hand_additional_data_merge_yolo_conversion.ipynb) · [21번 Replay](21_v4_replay_ab_experiments_final_training_640.ipynb) · [26번 장갑 데이터](26_simulation_glove_preprocessing_replay_dataset_preparation.ipynb)

## 모델별 발전 과정

주요 성능 열은 [29번 공통 320 PT 평가](29_v1_v3_v4_v5_common_evaluation_320_640.ipynb)의 **mask mAP50–95**다. 수치는 실제 / EgoHands / 시뮬레이션 순서이며 단위는 %다.

| 모델 | 목적 | 학습 자료·방법 | 주요 성능 | 한계와 다음 단계 |
| --- | --- | --- | --- | --- |
| V1 | 공개 데이터 기반 손 분할 기준 확립 | EgoHands train 3,587장, YOLO11n-seg 사전학습 가중치에서 640 학습, 조기 종료로 61 epoch 완료 | 22.30 / 59.66 / 6.30 | 실제·장갑 환경의 재현율이 낮아 합성 데이터와 실제 촬영 적응을 탐색했다 |
| V2 | 합성 장갑 자료의 효과 탐색 | EgoHands + GlovEgo 7,187장, 640. 일반 사전학습과 V1 시작 가중치로 각각 시도 | 혼합 val에 부분 지표만 남음 | 100 epoch 계획 중 첫 run은 2 epoch, V1 시작 run은 26 epoch 완료 뒤 중단됐다. 재개에 필요한 ZIP을 찾지 못해 실제 촬영 적응으로 진행했다 |
| V3 | 실제 촬영 환경 적응 | V1을 초기값으로 실제 development 943장, 640·40 epoch·AdamW·`lr0=0.001`. Fold별 최고 epoch 중앙값 40의 `last.pt` | 84.20 / 6.45 / 58.60 | 실제 점수는 크게 개선됐으나 EgoHands 성능이 크게 떨어져 저학습률·Replay를 실험했다 |
| V4 | 실제 적응과 EgoHands 성능 보존 | 실제 943 + EgoHands train 472, V1 초기화, 640·40 epoch·`lr0=0.0001`. 40 epoch `last.pt` | 80.35 / 58.26 / 64.22 | 기존 영역 성능을 회복한 뒤 시뮬레이션 장갑 데이터와 320 입력에 적응시켰다 |
| V5 | 장갑 환경 보강과 Pi A 배포 | V4 `last.pt`에서 혼합 426장, 320·30 epoch·batch 16·AdamW·`lr0=0.0001`. 장갑 val에서 저장된 `best.pt`로 INT8 변환 | 83.97 / 56.66 / 79.87 | 시뮬레이션 장갑 점수가 개선됐다. 장갑 데이터는 제한된 촬영 묶음에서 수집됐다 |

## 주요 실험 및 기술적 의사결정

- **Grad-CAM과 변환 확인.** V1의 손 클래스 점수와 합성한 인스턴스 마스크를 각각 Grad-CAM의 대상으로 삼았다. 640 PT·ONNX 마스크 일치는 EgoHands 한 이미지에서 IoU 1.0을 확인했다. [02번](02_v1_gradcam_interpretation.ipynb) · [03번](03_v1_onnx_export_verification.ipynb)
- **영상 단위 분할과 5-Fold.** EgoHands의 짝 시점과 실제 촬영의 연속 프레임은 영상 그룹 단위로 배정했다. 개발 943장은 val에 각각 한 번 포함된다. Fold 1–5의 val 영상은 순서대로 10·13, 1·11, 5·8, 6·9, 2·3·7이다. train/val 수는 758/185, 758/185, 741/202, 741/202, 774/169장이다. [16번](16_real_hand_5fold_split_config_preparation.ipynb) · [19번](19_real_hand_cv_5fold_results_audit.ipynb)
- **Fold 4 오류 분석.** Fold 1–5의 최고 val mask mAP50–95는 각각 0.8959, 0.8094, 0.7906, 0.4029, 0.7893이다. Fold 4를 영상별로 평가한 결과 영상 6은 0.2590, 영상 9는 0.5338로 차이가 컸다. 영상 6의 저장 예시에는 마스크가 손목·소매까지 넓게 잡힌 프레임이 있다. [19번](19_real_hand_cv_5fold_results_audit.ipynb) · [20번](20_real_hand_cv_fold4_video_evaluation_640.ipynb)
- **Catastrophic Forgetting, 저학습률과 Replay.** Fold 1에서 `lr0=0.0001`로 40 epoch 학습한 A(실제만)와 B(실제+Replay)를 비교했다. mask mAP50–95는 실제 val 0.8623 → 0.8759, EgoHands val 0.4048 → 0.6622였다. 별도 Fold 4의 B는 실제 val 0.6128, EgoHands val 0.6622를 기록했다. V3의 기존 EgoHands val 0.2514와 29의 공통 test 결과도 실제 데이터에 적응하면서 기존 영역의 성능이 떨어졌음을 보여준다. [21번](21_v4_replay_ab_experiments_final_training_640.ipynb) · [29번](29_v1_v3_v4_v5_common_evaluation_320_640.ipynb)
- **640/320 입력.** 같은 V1 원본을 평가한 10번에서 EgoHands test mask mAP50–95는 640 약 0.660, 320 약 0.597이었다. 12번의 320 추가 학습은 별도 EgoHands **val**에서 0.6211 → 0.6205였다. V5는 처음부터 320 추가 학습 경로를 사용했다. [10번](10_v1_resolution_evaluation_320_vs_640.ipynb) · [12번](12_v1_finetuning_320_validation_comparison.ipynb) · [27번](27_v5_glove_replay_training_imx500_quantization_320.ipynb)
- **장갑 데이터와 INT8.** 기존 실제 test의 손 유형별 점검 후 추가 장갑 데이터를 촬영 묶음 단위로 분리했다. V5 변환은 학습 이미지 100장으로 보정하고 normalized MSE float64를 적용했으며 `refine_mp_solution=False`를 사용했다. 패커 출력 뒤 래퍼 오류가 발생해 `partial_export`에서 ONNX와 ZIP을 복구해 검증했다. 앞선 종료 코드 `-9`의 원인은 저장된 cgroup 기록만으로 확정할 수 없다. [25번](25_hand_type_grouped_evaluation_background_check.ipynb) · [26번](26_simulation_glove_preprocessing_replay_dataset_preparation.ipynb) · [27번](27_v5_glove_replay_training_imx500_quantization_320.ipynb)

## 최종 성능 비교

### 29번 · 모델 간 공통 평가

원본 PyTorch 가중치로 모델 네 개를 비교했다. 저장된 실행은 GPU, Ultralytics 8.4.226, FP32, batch 8, 정사각 입력(`rect=False`), confidence 하한 0.001, NMS IoU 0.70, 최대 탐지 300이다. 같은 모델의 320·640은 동일 가중치를 썼다. 실제·EgoHands에서 16조건, 장갑 시뮬레이션에서 8조건을 평가했다. 표의 각 값은 **mask mAP50 / mask mAP50–95 (%)**이며 box와 P·R은 노트북의 저장 표에서 확인할 수 있다. [29번 공통 평가](29_v1_v3_v4_v5_common_evaluation_320_640.ipynb)

| 입력 | 모델 | 실제 Test170 | EgoHands Test600 | 시뮬레이션 장갑 Test46 |
| --- | --- | ---: | ---: | ---: |
| 320 | V1 | 31.22 / 22.30 | 95.89 / 59.66 | 10.67 / 6.30 |
| 320 | V3 | 98.88 / 84.20 | 15.50 / 6.45 | 85.24 / 58.60 |
| 320 | V4 | 98.55 / 80.35 | 95.10 / 58.26 | 82.07 / 64.22 |
| 320 | V5 | 99.00 / 83.97 | 94.23 / 56.66 | 96.39 / 79.87 |
| 640 | V1 | 32.54 / 25.64 | 97.02 / 65.96 | 6.63 / 3.88 |
| 640 | V3 | 99.62 / 91.27 | 31.57 / 14.74 | 84.95 / 64.07 |
| 640 | V4 | 99.50 / 89.38 | 96.64 / 65.58 | 84.97 / 65.58 |
| 640 | V5 | 99.91 / 89.62 | 94.39 / 62.76 | 95.02 / 78.42 |

### 30번 · V5 320 양자화 전후 짝 비교

동일 V5의 원본 PT와 회수한 IMX INT8 ONNX를 **CPU, batch 1, 320×320, Ultralytics 8.4.226**에서 비교했다. PT의 외부 NMS와 IMX의 내장 NMS가 각각 적용됐다. 아래 값은 순서대로 **원본 PT → INT8 (%)**다. 이 짝 비교에 실제·EgoHands 4조건과 장갑 2조건을 사용하고 29번의 원본 24조건을 별도 프로토콜 ID로 통합했다. 저장된 마지막 셀은 동일 조건의 장갑 결과 캐시를 재사용했다. [30번 최종 비교](30_v5_int8_final_comparison_evaluation_320.ipynb)

| 데이터 | Box mAP50 | Box mAP50–95 | Mask Precision | Mask Recall | Mask mAP50 | Mask mAP50–95 | Δ Mask mAP50–95 (%p) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 실제 Test170 | 99.00 → 99.00 | 84.99 → 80.87 | 99.82 → 98.77 | 98.92 → 99.64 | 99.00 → 99.00 | 83.97 → 83.94 | −0.03 |
| EgoHands Test600 | 95.54 → 95.02 | 66.53 → 64.51 | 94.36 → 96.16 | 89.44 → 86.86 | 94.23 → 94.00 | 56.66 → 57.19 | +0.52 |
| 시뮬레이션 장갑 Test46 | 96.31 → 95.82 | 85.70 → 82.41 | 100.00 → 96.12 | 91.99 → 92.42 | 96.39 → 95.82 | 79.87 → 81.46 | +1.59 |

Δ는 반올림 전 `INT8 − PT`로 구했다. 28번은 실제와 시뮬레이션의 앞선 짝 비교 기록이다. 30번 결과에는 EgoHands가 포함되며, 29번의 GPU batch 8 표와 함께 읽을 때 프로토콜을 구분해야 한다. Colab CPU에서 측정한 ONNX 추론 시간은 Pi의 IMX500 지연 시간과 별개다. [28번 1차 비교](28_v5_imx500_quantization_evaluation_real_glove_320.ipynb) · [30번 최종 비교](30_v5_int8_final_comparison_evaluation_320.ipynb)

30번에서 실제 box mAP50–95는 4.12%p, EgoHands mask recall은 2.58%p 하락했다. 27번에는 카메라 패키징 입력인 `packerOut.zip`의 복구 기록이 있다. [27번 변환](27_v5_glove_replay_training_imx500_quantization_320.ipynb) · [30번 최종 비교](30_v5_int8_final_comparison_evaluation_320.ipynb)

## 전체 노트북 목록

아래 링크는 `training/hand/`의 현재 파일명을 기준으로 한다.

| 분류 | 번호 | 역할 |
| --- | --- | --- |
| V1 기준 모델 | 01–04, 09–12 | 전처리·학습·Grad-CAM·변환·해상도 비교 |
| 실제 데이터셋 | 13–16 | COCO/YOLO·영상 분할·교차검증 준비 |
| 교차검증 | 17–20 | Fold 학습, 결과 감사, 영상별 진단 |
| Replay 학습 | 21–24 | V4 A/B·최종 학습·배포 후보 변환 |
| V5 최종 모델 | 26–28 | 장갑 보강·학습·양자화·1차 짝 평가 |
| 평가 | 25, 29–30 | 손 유형별 진단, 공통 평가, 최종 비교 |
| 이전 실험 | 05–08 | V2 준비·중단·재개 시도 및 V1 변환 실패 기록 |

| 번호 | 파일명 | 실험 목적 | 모델 | CPU/GPU | 결과물 | 상태 |
| --- | --- | --- | --- | --- | --- | --- |
| 01 | [`01_v1_egohands_preprocessing_training_640.ipynb`](01_v1_egohands_preprocessing_training_640.ipynb) | EgoHands 전처리와 V1 기준 모델 학습 | V1 | Colab GPU (Tesla T4) | YOLO ZIP, 분할 기록, V1 가중치·지표 | 완료 |
| 02 | [`02_v1_gradcam_interpretation.ipynb`](02_v1_gradcam_interpretation.ipynb) | V1 손 세그멘테이션 Grad-CAM | V1 | Colab GPU (기존 실행 환경) | Grad-CAM·분할 예측 이미지 | 완료 |
| 03 | [`03_v1_onnx_export_verification.ipynb`](03_v1_onnx_export_verification.ipynb) | V1 ONNX 변환과 단일 이미지 일치 검사 | V1 | Colab CPU | ONNX, 입출력 형상, 예측·IoU | 완료 |
| 04 | [`04_v1_imx500_export_640_cal50_cpu.ipynb`](04_v1_imx500_export_640_cal50_cpu.ipynb) | V1 640 IMX500 CPU 변환 | V1 | Colab CPU, Python 3.12 별도 환경 | 640 IMX ONNX·패커 ZIP | 완료 |
| 05 | [`05_v2_glovego_preprocessing_yolo_conversion.ipynb`](05_v2_glovego_preprocessing_yolo_conversion.ipynb) | GlovEgo 합성 데이터 정리와 YOLO 변환 | V2 | Colab CPU | COCO/YOLO, 변환 기록, 마스크 | 전처리 완료 |
| 06 | [`06_v2_egohands_glovego_training_interrupted_640.ipynb`](06_v2_egohands_glovego_training_interrupted_640.ipynb) | EgoHands와 GlovEgo 혼합 V2 학습 | V2 | Colab GPU (Tesla T4) | 혼합 YAML, 부분 체크포인트·로그 | 중단 |
| 07 | [`07_v2_training_resume_blocked_missing_data.ipynb`](07_v2_training_resume_blocked_missing_data.ipynb) | V2 체크포인트 재개 준비와 데이터 복구 확인 | V2 | Colab GPU 설정 (재개 학습 실행 전 종료) | 체크포인트 확인, 백업 누락 오류 | 재개 중단 |
| 08 | [`08_v1_imx500_quantization_attempts_cal50_cal200_failed.ipynb`](08_v1_imx500_quantization_attempts_cal50_cal200_failed.ipynb) | V1 640 IMX500 보정 50·200장 재시도 | V1 | Colab CPU, Python 3.12 별도 환경 | 보정 ZIP, 환경·실패 로그 | 변환 실패 |
| 09 | [`09_v1_imx500_quantization_evaluation_640_cal50_gpu.ipynb`](09_v1_imx500_quantization_evaluation_640_cal50_gpu.ipynb) | V1 640 GPU 보정 50장 변환과 PT 비교 | V1 | Colab GPU (변환), CPU (저장된 평가) | 640 IMX ONNX·ZIP, 예측·평가표 | 완료 |
| 10 | [`10_v1_resolution_evaluation_320_vs_640.ipynb`](10_v1_resolution_evaluation_320_vs_640.ipynb) | V1 원본 가중치의 320·640 입력 비교 | V1 | Colab GPU | 320/640 비교 CSV·ZIP | 완료 |
| 11 | [`11_v1_imx500_export_320_cal50_delivery_packaging.ipynb`](11_v1_imx500_export_320_cal50_delivery_packaging.ipynb) | V1 320 IMX500 변환과 전달용 패키징 | V1 | Colab GPU (변환) | 320 IMX ONNX·ZIP, 전달 ZIP | 완료 |
| 12 | [`12_v1_finetuning_320_validation_comparison.ipynb`](12_v1_finetuning_320_validation_comparison.ipynb) | V1 320 추가 학습과 검증 비교 | V1 | Colab GPU (Tesla T4) | 320 가중치, val 비교 CSV | 완료 |
| 13 | [`13_real_hand_preprocessing_split_conversion.ipynb`](13_real_hand_preprocessing_split_conversion.ipynb) | 실제 촬영 887장 전처리와 영상 단위 분할 | V3 데이터 구축 | Colab CPU | COCO/YOLO, 분할·RLE 검사 | 완료 |
| 14 | [`14_real_hand_additional_data_merge_yolo_conversion.ipynb`](14_real_hand_additional_data_merge_yolo_conversion.ipynb) | 추가 실제 촬영 데이터 병합과 YOLO 변환 | V3·V4 데이터 구축 | Colab CPU | 병합 COCO/YOLO, manifest | 완료 |
| 15 | [`15_real_hand_kaggle_dataset_weights_packaging.ipynb`](15_real_hand_kaggle_dataset_weights_packaging.ipynb) | Kaggle 교차검증 전달용 자료 패키징 | V3 교차검증 준비 | Colab CPU (Kaggle 전달 준비) | Kaggle 전달 ZIP | 완료 |
| 16 | [`16_real_hand_5fold_split_config_preparation.ipynb`](16_real_hand_5fold_split_config_preparation.ipynb) | 실제 촬영 영상 단위 5-Fold 구성 | V3 교차검증 준비 | Colab CPU (분할·YAML 생성) | Fold 계획·검증 보고서·YAML | 완료 |
| 17 | [`17_real_hand_cv_fold3_fold4_training_640.ipynb`](17_real_hand_cv_fold3_fold4_training_640.ipynb) | 실제 데이터 Fold 3·4 학습 | V3 교차검증 | Colab GPU (Tesla T4) | Fold 3·4 가중치 및 학습 CSV | 완료 |
| 18 | [`18_real_hand_cv_fold5_training_640.ipynb`](18_real_hand_cv_fold5_training_640.ipynb) | 실제 데이터 Fold 5 학습 | V3 교차검증 | Colab GPU (Tesla T4) | Fold 5 가중치 및 학습 CSV | 완료 |
| 19 | [`19_real_hand_cv_5fold_results_audit.ipynb`](19_real_hand_cv_5fold_results_audit.ipynb) | 5-Fold 결과와 설정 대조 | V3 교차검증 | Colab (감사·그래프는 CPU 가능) | Fold 1–5 비교표·학습 곡선 | 완료 |
| 20 | [`20_real_hand_cv_fold4_video_evaluation_640.ipynb`](20_real_hand_cv_fold4_video_evaluation_640.ipynb) | 어려운 Fold 4의 영상별 오류 분석 | V3 교차검증 | Colab GPU (Tesla T4) | 영상별 지표 및 예측 이미지 | 완료 |
| 21 | [`21_v4_replay_ab_experiments_final_training_640.ipynb`](21_v4_replay_ab_experiments_final_training_640.ipynb) | 저학습률·Replay 비교와 V4 최종 학습 | V3 비교·V4 | Colab GPU (Tesla T4), 데이터 패키징은 CPU 가능 | A/B 결과, V4 가중치·학습 ZIP | 완료 |
| 22 | [`22_v4_test_prediction_review_model_verification.ipynb`](22_v4_test_prediction_review_model_verification.ipynb) | V4 예측 검토와 최종 가중치 검증 | V4 | Colab CPU (저장 결과 열람·검증) | V4 체크포인트 해시, 예측 자료 | 완료 |
| 23 | [`23_v4_imx500_quantization_evaluation_640_cal100.ipynb`](23_v4_imx500_quantization_evaluation_640_cal100.ipynb) | V4 640 INT8 변환과 원본 비교 | V4 | Colab GPU (보정·변환), CPU (저장된 정확도 비교) | 640 IMX 산출물, 짝 평가표 | 완료 |
| 24 | [`24_v4_imx500_quantization_evaluation_320_cal100.ipynb`](24_v4_imx500_quantization_evaluation_320_cal100.ipynb) | V4 320 INT8 변환과 CPU 평가 | V4 | Colab CPU, Python 3.12 별도 환경 | 320 IMX 산출물, 짝 평가표 | 완료 |
| 25 | [`25_hand_type_grouped_evaluation_background_check.ipynb`](25_hand_type_grouped_evaluation_background_check.ipynb) | 손 유형별 평가와 배경 오탐 확인 | V4 단계 진단 | Colab GPU (Tesla T4) | 손 유형별 평가지표, 배경 오탐표 | 완료 |
| 26 | [`26_simulation_glove_preprocessing_replay_dataset_preparation.ipynb`](26_simulation_glove_preprocessing_replay_dataset_preparation.ipynb) | 시뮬레이션 장갑 데이터 분할과 V5 Replay 구성 | V5 데이터 구축 | Colab CPU | 장갑 COCO/YOLO, 혼합 426장 | 완료 |
| 27 | [`27_v5_glove_replay_training_imx500_quantization_320.ipynb`](27_v5_glove_replay_training_imx500_quantization_320.ipynb) | V5 장갑 Replay 학습과 320 INT8 변환 | V5 | Colab GPU (학습·변환), 변환은 별도 Python 3.11 | V5 가중치, 복구한 ONNX·패커 ZIP | 완료·산출물 복구 |
| 28 | [`28_v5_imx500_quantization_evaluation_real_glove_320.ipynb`](28_v5_imx500_quantization_evaluation_real_glove_320.ipynb) | V5 320 INT8 실제·시뮬레이션 1차 짝 평가 | V5 | Colab CPU (batch 1) | 실제·장갑 PT·INT8 비교표 | 완료 |
| 29 | [`29_v1_v3_v4_v5_common_evaluation_320_640.ipynb`](29_v1_v3_v4_v5_common_evaluation_320_640.ipynb) | V1·V3·V4·V5 원본 가중치 공통 평가 | V1·V3·V4·V5 | Colab GPU (저장 실행, batch 8) | 원본 24조건 결과표·그래프 | 완료 |
| 30 | [`30_v5_int8_final_comparison_evaluation_320.ipynb`](30_v5_int8_final_comparison_evaluation_320.ipynb) | V5 320 INT8 최종 비교와 평가 통합 | V5 (통합 표는 V1·V3·V4·V5) | Colab CPU (짝 비교 batch 1) | 짝 비교 6조건, 통합 CSV/JSON | 저장 결과 완료·외부 스크립트 필요 |

## 실험 재현 방법

### 준비물과 경로

- **EgoHands.** 원본 전처리에는 이미지와 `metadata.mat`가 든 `EgoHands.zip`, V1 학습에는 `yolo11n-seg.pt`가 필요하다. 변환본은 `MyDrive/hand_seg_project/egohands_yolo_backup.zip`과 29번이 참조하는 `MyDrive/StillSafe_Hand/01_Datasets/EgoHands/EgoHands_YOLO_데이터셋.zip`에서 찾는다. Test600의 이미지·YOLO 라벨 및 `V1_최초학습_데이터분할_20261122/split_manifest.json`을 함께 확인한다.
- **실제 촬영.** 원본 전처리에는 `MyDrive/stillsafe/backups/real_hand_887_coco_original_20261128_185449.zip`과 14번의 `MyDrive/stillsafe/datasets/real_hand_additional_coco_20261128_220425_b08578/`이 필요하다. 학습·평가에는 `MyDrive/StillSafe_Hand/01_Datasets/Real_Hand/최종_1113장_Development943_Test170/`의 YOLO 이미지·라벨과 `split_manifest.json`, 또는 `MyDrive/stillsafe/transfer_packages/real_hand_kaggle_20261128_231706_69e584.zip`을 찾는다. 교차검증에는 16번의 `fold_plan.json`, Fold별 목록·YAML과 전달 ZIP의 `starting_weights/egohands_best.pt`가 필요하다.
- **장갑·Replay.** 장갑 COCO 원본의 기록 경로는 `MyDrive/stillsafe/datasets/hand_gloves_coco_20261204_055955_75dba3/`이다. 26·27번이 참조한 변환본과 혼합본은 `MyDrive/StillSafe_Hand/01_Datasets/Real_Hand/시뮬환경_장갑/`의 `hand_gloves_yolo_20261204_061024_798722/`, `hand_mixed_new213_real142_ego71_20261203_212229_935236/`이며, 이미지·라벨·`data.yaml`·분할 및 혼합 manifest를 함께 찾는다. 30번은 날짜 접미사가 없는 `hand_mixed_new213_real142_ego71/`를 읽으므로 실행 환경에서 해당 경로에 Test46 자료를 배치한다. 혼합 데이터 준비에는 같은 `01_Datasets`의 `Final_Dataset/Packages/V4_Real943_Ego472_640_Epoch40_Training_Package.zip`이 필요하다. 동일 보정 세트로 V5를 다시 변환하려면 27번의 `calibration/`과 `calibration_manifest.json`도 확보한다. V2 실험에는 별도로 `GlovEgo_Synth_only.zip`과 07번이 찾지 못한 `MyDrive/stillsafe/backups/v2_training_data_20261126_153225.zip`이 필요하다.
- **가중치.** 29번 공통 평가는 V1 `best.pt`, V3 40 epoch 최종 ZIP의 `last.pt`, V4 40 epoch `last.pt`, V5 `best.pt`를 사용한다. V5 재학습의 시작점은 V4 `last.pt`다. 29번과 30번에는 평가에 사용한 가중치의 SHA-256 확인 기록이 있다.
- Colab의 `drive.mount('/content/drive')` 이후 초기 기록의 `MyDrive/hand_seg_project`, 중간 실험의 `MyDrive/stillsafe`, 최종 실험의 `MyDrive/StillSafe_Hand`를 셀 설정과 대조한다. 공통·최종 평가 결과는 `MyDrive/StillSafe_Reevaluation`을 사용한다. 이름이 바뀐 자료는 실제 경로와 manifest를 함께 확인하고, `/content`에서 이전 실행의 임시 폴더를 참조하는 셀은 대응 ZIP을 먼저 복원한다.
- V1·교차검증·Replay·V5 학습에는 Colab GPU(Tesla T4 기록)가 필요하다. Fold 1·2의 원래 Kaggle 재현은 별도 GPU 세션의 학습 코드와 Kaggle 입력 경로가 필요하다. 15번 ZIP은 데이터 전달에, 16번 목록·YAML은 영상 분할을 확인하는 데 사용한다.
- 주요 기록 버전은 V1 학습 Ultralytics 8.4.216, V2 8.4.219, Fold 3–5·V4 8.4.220, V5 학습과 29·30 평가 8.4.226이다. 저장된 GPU 학습에서 Python 3.13과 PyTorch 2.14.1+cu130을 확인할 수 있다. 27번의 독립 변환 환경은 Python 3.11, Ultralytics 8.4.226, PyTorch 2.10.0+cu128, NumPy 2.3.5, MCT 2.5.1, IMX500 Converter 3.19.2와 Java를 확인한다. 27번에는 다른 변환 시도의 패키지 목록도 있으므로 각 실행의 버전 확인 셀을 함께 읽는다. 28·30번 CPU 평가는 ONNX Runtime과 IMX 모델 로딩에 필요한 MCT·edge-mdt 도구를 사용한다.

### 목적별 실행 경로

| 목표 | 필요한 노트북 또는 자료 |
| --- | --- |
| 기본 가중치와 실제 데이터 준비 | V1 학습과 EgoHands 백업은 [01번](01_v1_egohands_preprocessing_training_640.ipynb). 실제 원본은 [13번](13_real_hand_preprocessing_split_conversion.ipynb) → [14번](14_real_hand_additional_data_merge_yolo_conversion.ipynb). 교차검증 재현에는 [15번](15_real_hand_kaggle_dataset_weights_packaging.ipynb) → [16번](16_real_hand_5fold_split_config_preparation.ipynb) 후 Fold 3–5는 [17번](17_real_hand_cv_fold3_fold4_training_640.ipynb)·[18번](18_real_hand_cv_fold5_training_640.ipynb), Fold 1·2는 외부 Kaggle 학습 소스가 필요하다 |
| 실제 적응 및 V4 Replay 학습 | V3는 기존 `development943_640_ep40.zip`의 40 epoch run을 사용한다. [19번](19_real_hand_cv_5fold_results_audit.ipynb)의 Fold 기록을 근거로 한 V3 설정은 [21번](21_v4_replay_ab_experiments_final_training_640.ipynb)에 보존돼 있다. [21번](21_v4_replay_ab_experiments_final_training_640.ipynb)의 최종 V4 경로는 V1 시작 가중치, 실제 development, EgoHands train/val과 패키지 준비 셀이 필요하다. V3 ZIP은 기준 자료 확인 및 비교에 사용한다 |
| 최종 V5 학습과 INT8 산출물 | 보존된 V4 `last.pt`와 학습 데이터가 있으면 [26번](26_simulation_glove_preprocessing_replay_dataset_preparation.ipynb)에서 혼합 데이터를 만들고 [27번](27_v5_glove_replay_training_imx500_quantization_320.ipynb)의 320 학습·보정·변환·복구 단계를 사용한다 |
| 저장된 모델로 평가 | 원본 공통 비교는 [29번](29_v1_v3_v4_v5_common_evaluation_320_640.ipynb). INT8의 실제·장갑 짝 비교는 [28번](28_v5_imx500_quantization_evaluation_real_glove_320.ipynb). [30번](30_v5_int8_final_comparison_evaluation_320.ipynb)의 마지막 코드 셀은 `MyDrive/StillSafe_Reevaluation/20261206_164911_065202/New_Test46_*/all_datasets_results.csv`, `V5_INT8_Final_20261206_172035_383963/`의 `v5_quantization_results.json`과 `protocol.json`, V5 PT·INT8 ONNX, 장갑 Test46 이미지·라벨을 읽는다. 처음부터 실행할 때는 아래의 외부 스크립트도 필요하다 |
| 독립 비교와 진단 | 02–12의 Grad-CAM·V1/V2 비교, 20의 어려운 Fold 분석, 22–25의 V4 예측·양자화·손 유형별 평가는 목적별 기록이다 |

### IMX500 배포 산출물

아래 네 파일은 저장소 외부 산출물이다. 제출 범위에 해당하는 파일을 평가자에게 읽기 권한이 있는 Drive 폴더나 별도 제출 첨부로 제공하고, 파일별 SHA-256과 원본 경로를 함께 기록한다. 저장된 결과만 검토할 때는 노트북 출력과 README 표를 열람할 수 있다.

| 파일 | 필요한 작업 | 노트북이 기록한 경로 또는 제공 방법 |
| --- | --- | --- |
| V5 `best.pt` | 원본 PT 평가 및 INT8 변환 입력 | `MyDrive/StillSafe_Hand/02_Training/Models/V5_GloveReplay320_20261204_063033/weights/best.pt` |
| `model_imx.onnx` | Colab에서 INT8 정확도 평가 | `MyDrive/StillSafe_Hand/04_Deployment/IMX500/V5_imx320_mse64_noRefine_20261204_075352_720307/recovered_export_20261204_001801_985087/` |
| `packerOut.zip` | Raspberry Pi에서 카메라용 RPK 생성 | ONNX와 같은 복구 폴더로 기록돼 있다. 27번에는 원본 `partial_export/` 및 ZIP 검사 기록도 있다 |
| `network.rpk` | Pi A 카메라 추론 | Pi의 `/home/linux/models/imx500/v5_320/packaged/network.rpk`에서 확보하거나 아래 명령으로 생성한 파일을 해당 경로에 배치한다 |

보존한 ZIP의 무결성과 출처를 확인한 뒤 Raspberry Pi OS의 `imx500-tools`에서 패키징하면 출력 디렉터리에 `network.rpk`가 생성된다. [Raspberry Pi AI Camera 패키징 문서](https://www.raspberrypi.com/documentation/accessories/ai-camera.html#packaging)

```bash
imx500-package -i /path/to/packerOut.zip -o /path/to/packaged
```

## Pi A 운영 코드와 연계

`hand/imx500_angle_integrated_320.py`는 `/home/linux/models/imx500/v5_320/packaged/network.rpk`를 사용하고, 클래스 0의 손 마스크를 복원해 지령각별 위험구역과 비교한다. 운영 설정의 confidence는 0.75다. Pi A는 손·구역 상태를 MQTT로 Pi C에 보내고 최종 정지·재가동 판단은 중앙 장치에서 처리한다. [Pi A 운영 README](../../hand/README.md) · [운영 진입점](../../hand/imx500_angle_integrated_320.py)

## 남은 자료와 해석 범위

| 항목 | 저장소에서 확인된 사실 | 외부에서 찾을 파일과 예상 위치 |
| --- | --- | --- |
| V3 최종 학습 소스 | 21번의 `MyDrive/development943_640_ep40.zip` 조회 출력에 `args.yaml`, `planned_train_args.yaml`, `development_all.yaml`, `training_protocol.json`과 체크포인트가 남아 있다. 29번은 `MyDrive/StillSafe_Hand/02_Training/Models/V3_Development943_Ego472_640_Epoch40.zip` 안의 `development943_640_ep40_20261129_013758/weights/last.pt`를 사용했다. development 943장 최종 학습 셀은 현재 30개에 없다 | 원본 Colab `.ipynb` 또는 실행 `.py`의 이름·위치는 미확인이다. Drive의 `MyDrive/Colab Notebooks/`와 21번의 저장 경로 `MyDrive/stillsafe/final_training_runs/development943_640_ep40_20261129_013758/`를 run 이름으로 검색한다 |
| Kaggle Fold 1·2 | 15번은 전달 ZIP 생성, 16번은 분할·설정, 19번은 `MyDrive/stillsafe/cross_validation_results/stillsafe_fold1_2_results.zip`의 가중치·CSV·설정 집계다. 원본 Kaggle 학습 코드는 현재 저장소에서 확인되지 않았다 | Kaggle의 해당 실행 버전에서 원본 `.ipynb` 또는 `.py`와 연결된 Input 버전·경로를 찾는다. 19번에 기록된 검색 단서는 `fold1_egohands_640_seed42_20261129_002351_ca5673`, `fold2_egohands_640_seed42_20261129_003215_69435f`다. Kaggle 노트북 이름과 링크는 미확인이다 |
| V2 재개 | 06번에 부분 학습 로그와 V1 시작 체크포인트 경로가 있다. 07번은 필요한 데이터 백업 ZIP을 찾지 못했다 | 데이터 백업의 현재 위치, 완료 모델, 독립 test 결과는 미확인이다 |
| V5 최종 비교 스크립트 | 30번 두 번째 코드 셀은 `/content/v5_quantization_final.py`를 읽어 Drive에 복사한 뒤 실행한다. 저장 출력은 320 입력에서 PT·INT8 × 실제 Test170·EgoHands Test600의 4조건 평가다. 세 번째 코드 셀은 스크립트를 `executed_evaluation.py`로 복사해 증빙 ZIP에 포함한다 | Drive의 `MyDrive/StillSafe_Reevaluation/v5_quantization_final_20261206.py` 또는 저장해 둔 `StillSafe_V5_Executed_Evidence.zip` 안의 `executed_evaluation.py`를 찾는다. 확보한 원본을 Colab의 `/content/v5_quantization_final.py`로 배치한다. 변환은 27번에서 수행했다 |

위 Drive·Kaggle 경로는 코드와 저장 출력에 근거한다. 외부 파일의 현재 존재, 내용과 평가자 접근 권한, Pi의 실제 `network.rpk` 및 동작은 미확인이다.

- 29번에서 접근 가능한 원본을 SHA-256으로 대조했을 때 정확히 일치하는 중복은 0건이었다. EgoHands manifest의 일부는 수동 확인 항목이 남았고, 재인코딩·근접 프레임·사람 단위 중복의 확인 범위는 제한적이다. 이전 시험 점수를 V4 탐색에 참고한 이력이 있으므로 공통 평가를 동일 조건의 재현 비교로 읽는다.
- 실제 배경 오탐 확인은 25번의 14장과 confidence 0.5 조건에 한정된다. 촬영 환경·작업복·장갑 종류를 늘린 일반화 검증과 Pi A 운영 임계값에서의 오탐·미탐, 카메라 추론 및 장치 전체 지연의 추가 확인이 남아 있다.
