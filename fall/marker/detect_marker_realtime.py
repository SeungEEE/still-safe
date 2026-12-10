"""
marker/detect_marker_realtime.py
--------------------------------
[역할]
웹캠 영상에서 `DICT_4X4_50` ArUco 마커를 실시간으로 검출하고,
검출된 모든 마커 코너의 외접 사각형(ROI 영역)을 화면에 시각화하는 테스트 스크립트입니다.
"""

import cv2
import cv2.aruco as aruco
import numpy as np

def detect_marker_realtime():
    """
    웹캠 스트림을 열어 CLAHE 대비 보정 및 ArUco 마커 실시간 검출·시각화를 수행합니다.

    - 입력 (Input): 없음 (기본 카메라 인덱스 `0` 사용, `'q'` 키로 종료)
    - 처리 역할: 적응형 이진화·서브픽셀 코너 정밀화 파라미터로 `ArucoDetector` 구성 후
                 검출된 마커 전체를 감싸는 바운딩 박스를 프레임에 오버레이 출력
    - 출력 (Output): None (OpenCV 창 표시)
    """
    # 웹캠 열기
    cap = cv2.VideoCapture(0)

    aruco_dict = aruco.getPredefinedDictionary(aruco.DICT_4X4_50)
    parameters = aruco.DetectorParameters()
    # 1. 적응형 이진화(Adaptive Threshold) 윈도우 크기 스텝을 촘촘하게 설정 (조명 변화 대응)
    parameters.adaptiveThreshWinSizeMin = 3
    parameters.adaptiveThreshWinSizeMax = 23
    parameters.adaptiveThreshWinSizeStep = 4

    # 2. 작은 마커나 멀리 있는 마커도 놓치지 않도록 최소 둘레 비율 완화 (기본값 0.03)
    parameters.minMarkerPerimeterRate = 0.015

    # 3. 코너 정밀화(Subpixel) 활성화 -> 흔들리는 프레임에서 코너 검출 안정화
    parameters.cornerRefinementMethod = aruco.CORNER_REFINE_SUBPIX

    detector = aruco.ArucoDetector(aruco_dict, parameters)

    # 조명 불균일 환경에서 마커 경계 대비를 높이기 위한 국소 히스토그램 평활화(CLAHE)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    while True:
        ret, frame = cap.read()
        if not ret: break

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = clahe.apply(gray)

        corners, ids, rejected = detector.detectMarkers(gray)

        if ids is not None and len(corners) > 0 and len(ids):
            # 검출된 마커 테두리 및 ID 그리기

            all_pts = np.concatenate(corners, axis=1).reshape(-1, 2)

            minX, minY = all_pts.min(axis=0).astype(int)
            maxX, maxY = all_pts.max(axis=0).astype(int)

            # 4개의 cv2.line 대신 cv2.rectangle 한 줄로 사각형 그리기
            cv2.rectangle(frame, (minX, minY), (maxX, maxY), (0, 255, 0), thickness=2)

        cv2.imshow('ArUco Detection', frame)
        
        if cv2.waitKey(1) & 0xFF == ord('q'):
            break

    cap.release()
    cap.destroyAllWindows()

if __name__ == "__main__":
    detect_marker_realtime()