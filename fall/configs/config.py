"""
configs/config.py
-----------------
[역할 — SSOT (Single Source of Truth)]
PC 학습 파이프라인(`train_pipeline/`)과 Raspberry Pi 4 실시간 추론(`deploy/`)이
100% 동일한 하이퍼파라미터·임계값·통신 규격을 참조하도록 단일 진실 공급원으로 관리하는 전역 설정 모듈입니다.

[설계 의도]
- 학습과 추론에서 `IMG_SIZE`, `WINDOW_SIZE`, `CONF_THRESH`, `NUM_FEATURES` 등이 어긋나면
  Train-Inference Skew(학습-추론 입력 분포 불일치)가 발생하므로, 모든 모듈이 이 파일의 상수만 임포트합니다.
- 이 파일은 실행 로직 없이 상수·경로 정의만 포함하며, 출력은 각 모듈이 임포트하는 전역 설정 변수들입니다.
"""

import os

# ===========================================================================
# 1. 프로젝트 루트 경로 자동 계산 (`fall/`)
# ===========================================================================
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ===========================================================================
# 2. 데이터 경로 (PC 학습 파이프라인용)
# ===========================================================================
PROCESSED_DIR = os.path.join(BASE_DIR, "data", "processed")
PROCESSED_PATH = os.path.join(PROCESSED_DIR, "stage3_dataset.npz")

# ===========================================================================
# 3. 모델 경로 (PC 원본 학습 가중치 vs Pi 4 배포용 ONNX 분리)
# ===========================================================================
TRAIN_MODEL_DIR = os.path.join(BASE_DIR, "train_pipeline", "weights")
POSE_PT_PATH = os.path.join(TRAIN_MODEL_DIR, "yolo11n-pose_int8.pt")
FALL_PTH_PATH = os.path.join(TRAIN_MODEL_DIR, "fall_arfdnet.pth")

DEPLOY_MODEL_DIR = os.path.join(BASE_DIR, "deploy", "models")
POSE_ONNX_PATH = os.path.join(DEPLOY_MODEL_DIR, "yolo26n-pose_field_ft_int8.onnx")
FALL_ONNX_PATH = os.path.join(DEPLOY_MODEL_DIR, "fall_stgcn_le.onnx")

# ===========================================================================
# 4. 전처리 & Stage 2 시계열 하이퍼파라미터 (SSOT)
# ===========================================================================
IMG_SIZE = 320
TARGET_FPS = 10
FRAME_INTERVAL = 1.0 / TARGET_FPS

WINDOW_SIZE = 20       # 2.0초 (10 FPS * 2초) — Stage 2 시계열 모델 입력 길이 T
STRIDE = 2             # 학습 시 공개 데이터셋 슬라이딩 간격 (0.2초 단위 윈도우 추출)
NUM_FEATURES = 38      # 골반 기준 정규화 17관절 좌표(34) + 전역 기하·속도 피처(4)

CONF_THRESH = 0.3          # 관절 유효 신뢰도 임계값 (학습·추론 공용 유지 — Skew 방지)
PERSON_CONF_THRESH = 0.5   # 사람 박스 검출 최소 신뢰도 (배경 오검출 유령 박스 방지용)
IOU_THRESH = 0.7           # YOLO 포즈 1단계 IoU NMS 중복 억제 임계값

NUM_CLASSES = 3
CLASS_NAMES = ["normal", "falling", "fallen"]

# ===========================================================================
# 5. 카메라 및 MQTT / GPIO 통신 설정 (Raspberry Pi 4 — Still Safe 통신 규격)
# ===========================================================================
VIDEO = 0
MQTT_HOST = os.getenv("MQTT_HOST", "192.168.20.18")  # Wi-Fi: 192.168.20.18 / 유선: 192.168.10.10
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
TOPIC_FALL = "stillsafe/fall"
TOPIC_STATUS = "stillsafe/status/fall"

GPIO_FALL_PIN = 17           # Pi B GPIO17 -> Pi C GPIO22 & ESP32 GPIO26 (안전=HIGH, 위험=LOW)
FALL_CONFIRM_SEC = 5.0       # 쓰러짐 확정 기준 시간 (누운 자세 5.0초 이상 지속 시 최종 경보)

# ===========================================================================
# 6. 상태 머신 (`FallStateTracker`) 상수 및 히스테리시스 임계값
# ===========================================================================
STATE_NORMAL = "NORMAL"
STATE_FALLING = "FALLING"
STATE_FALLEN = "FALLEN"

TRIGGER_STREAK = 2          # NORMAL -> FALLING 전이 연속 감지 프레임 수 (0.2초, 단발 스파이크 차단)
STATIC_LYING_FRAMES = 30    # 정적 바닥 방치 직접 진입 프레임 수 (10 FPS 기준 3.0초, 초기 누움/느린 낙상 구제)
RECOVER_FRAMES = 10         # FALLEN -> NORMAL 기립 복귀 확정 프레임 수 (1.0초, 일시적 몸 뒤척임 오해제 방지)
LOST_GRACE_FRAMES = 15      # 쓰러진 후 관절 가림 유예 프레임 수 (1.5초, 엎드림 가림 시 경보 조기 리셋 방지)

LYING_TORSO_DEG = 50.0      # 누움 판정 몸통 각도 기준 (이상, 0°=직립 / 90°=수평)
LYING_ASPECT_RATIO = 1.0    # 누움 판정 관절 종횡비(H/W) 기준 (미만이면 가로로 긴 누운 형태)
STAND_TORSO_DEG = 45.0      # 기립 복귀 몸통 각도 기준 (미만)
STAND_ASPECT_RATIO = 1.3    # 기립 복귀 관절 종횡비(H/W) 기준 (초과이면 세로로 긴 직립 형태)
STATIC_MOTION_THRESH = 0.05 # 바닥 방치 정지 판정 움직임 상한 (중앙값 관절 변위)

# ===========================================================================
# 7. 작업 구역 ROI 및 다중 인원 트래커 (`MultiPersonFallManager`) 설정
# ===========================================================================
WORK_ZONE_ROI = (0.0, 0.0, 1.0, 1.0)  # (xmin, ymin, xmax, ymax) 정규화 좌표 (카메라 설치 후 현장 캘리브레이션)
MIN_BOX_AREA_RATIO = 0.005            # 화면 면적 대비 0.5% 미만 노이즈 박스 제거
TRACK_MATCH_THRESH = 0.25             # IoU(50%) + 정규화 중심점 거리(50%) 혼합 매칭 임계값
TRACK_MAX_MISSED = 10                 # 정상 상태 미검출 트랙 삭제 유예 (10 FPS 기준 1.0초)