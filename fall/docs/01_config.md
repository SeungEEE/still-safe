 # config.config

PC와 라즈베리파이가 같은 규칙을 공유하도록 기준값들을 모아둔 설정 파일

## 1. 프로젝트 루트 경로 자동 계산 (fall/)

### BASE_DIR

- 실행 위치와 관계 없이 프로젝트 최상위 루트 폴더 경로

## 2. 데이터 경로 (PC 학습 파이프라인용)

### PROCESSED_DIR

- 전처리가 완료된 최종 학습용 데이터셋(stage3_dataset.npz)를 저장할 폴더 경로

### PROCESSED_PATH

- 전처리가 완료된 최종 학습용 데이터셋인 stage3_dataset.npz의 경로