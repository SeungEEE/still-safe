import os

# 1. 프로젝트 루트 경로 자동 계산 (fall/)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 2. 데이터 경로 (PC 학습 파이프라인용)
DATA_DIR = os.path.join(BASE_DIR, "data", "raw_le2i")
CLEAN_DIR = os.path.join(BASE_DIR, "data", "1_clean_10fps")
VIS_DIR = os.path.join(BASE_DIR, "data", "2_pose_vis")
PROCESSED_DIR = os.path.join(BASE_DIR, "data", "processed")
PROCESSED_PATH = os.path.join(PROCESSED_DIR, "stage3_dataset.npz")
TEST_DATA = os.path.join(BASE_DIR, "data", "video (1).mp4")

# 3. 모델 경로 (PC 원본 가중치 vs Pi 4 배포용 ONNX 분리)
TRAIN_MODEL_DIR = os.path.join(BASE_DIR, "train_pipeline", "weights")
POSE_PT_PATH = os.path.join(TRAIN_MODEL_DIR, "yolo11n-pose.pt")
FALL_PTH_PATH = os.path.join(TRAIN_MODEL_DIR, "fall_arfdnet.pth")

DEPLOY_MODEL_DIR = os.path.join(BASE_DIR, "deploy", "models")
POSE_ONNX_PATH = os.path.join(DEPLOY_MODEL_DIR, "yolo11n-pose.onnx")
FALL_ONNX_PATH = os.path.join(DEPLOY_MODEL_DIR, "fall_arfdnet.onnx")

# 4. 전처리 & ARFDNet 시계열 하이퍼파라미터 (SSOT)
IMG_SIZE = 320
TARGET_FPS = 10
FRAME_INTERVAL = 1.0 / TARGET_FPS

WINDOW_SIZE = 20       # 2.0초 (10 FPS * 2초) — ARFDNetLite 시퀀스 길이
STRIDE = 2             # 학습 시 슬라이딩 간격 (0.2초)
NUM_FEATURES = 38      # 정규화 관절 34 + 수학 피처 4

CONF_THRESH = 0.3          # 관절 유효 신뢰도 임계값 (학습·추론 공용 유지)
PERSON_CONF_THRESH = 0.5   # 사람 박스 검출 최소 신뢰도 (유령 박스 방지용 신규 추가)
IOU_THRESH = 0.7       # YOLO 포즈 NMS IoU 임계값

NUM_CLASSES = 3
CLASS_NAMES = ["normal", "falling", "fallen"]

# 5. 카메라 및 MQTT 통신 설정 (Raspberry Pi 4 — Still Safe 통신 약속 기준)
VIDEO = 0
MQTT_HOST = os.getenv("MQTT_HOST", "192.168.20.18")  # Wi-Fi: 192.168.20.18 / 유선: 192.168.10.10
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
TOPIC_FALL = "stillsafe/fall"
TOPIC_STATUS = "stillsafe/status/fall"

GPIO_FALL_PIN = 17           # Pi B GPIO17 -> Pi C GPIO22 & ESP32 GPIO26 (안전=HIGH, 위험=LOW)
FALL_CONFIRM_SEC = 5.0       # 쓰러짐 확정 기준 시간 (누운 자세 5.0초 지속)

# 6. 상태 머신 (FallStateTracker) 상수 및 임계값
STATE_NORMAL = "NORMAL"
STATE_FALLING = "FALLING"
STATE_FALLEN = "FALLEN"

TRIGGER_STREAK = 2          # 연속 감지 프레임 수 (0.2초)
STATIC_LYING_FRAMES = 30    # 정적 바닥 방치 진입 프레임 수 (10 FPS 기준 3.0초)
RECOVER_FRAMES = 10         # 정상 기립 복귀 프레임 수 (1.0초)
LOST_GRACE_FRAMES = 15      # 쓰러진 후 관절 가림 유예 프레임 수 (1.5초)

LYING_TORSO_DEG = 50.0      # 누움 판정 몸통 각도 기준 (이상)
LYING_ASPECT_RATIO = 1.0    # 누움 판정 종횡비(H/W) 기준 (미만)
STAND_TORSO_DEG = 45.0      # 기립 복귀 몸통 각도 기준 (미만)
STAND_ASPECT_RATIO = 1.3    # 기립 복귀 종횡비(H/W) 기준 (초과)
STATIC_MOTION_THRESH = 0.05 # 바닥 방치 정지 판정 움직임 상한

# 7. 작업 구역 ROI 및 다중 인원 트래커 설정
WORK_ZONE_ROI = (0.0, 0.0, 1.0, 1.0)  # (xmin, ymin, xmax, ymax) 정규화 좌표 (카메라 설치 후 조정)
MIN_BOX_AREA_RATIO = 0.005            # 화면 면적 대비 0.5% 미만 노이즈 박스 제거
TRACK_MATCH_THRESH = 0.25             # IoU + 중심점 거리 혼합 매칭 임계값
TRACK_MAX_MISSED = 10                 # 정상 상태 미검출 트랙 삭제 유예 (1.0초)