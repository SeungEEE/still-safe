"""
marker/generate_marker.py
-------------------------
[역할]
작업 구역 ROI 캘리브레이션 등에 사용할 `DICT_4X4_50` 규격 ArUco 마커 이미지(`.png`)를 생성해 저장합니다.
"""

import os
import cv2
import cv2.aruco as aruco

# 마커 생성 코드
def generate_marker(id_num=0):
    """
    지정된 ID의 `4x4` ArUco 마커 이미지(`200x200 px`)를 생성해 로컬 `fall/marker` 폴더에 저장합니다.

    - 입력 (Input): id_num (int, 기본 0) — 생성할 ArUco 마커 ID (`0 ~ 49`)
    - 처리 역할: `DICT_4X4_50` 딕셔너리에서 마커 비트맵 생성 후 `marker_4x4_<id>.png`로 저장
    - 출력 (Output): None (PNG 파일 생성 및 경로 출력)
    """
    # Dict_4X4_50, 4x4 격자
    aruco_dict = aruco.getPredefinedDictionary(aruco.DICT_4X4_50)

    img = aruco.generateImageMarker(aruco_dict, id_num, 200)

    path = r'C:\Users\user\Desktop\folders\github\still-safe\fall\marker'
    filename = f"marker_4x4_{id_num}.png"
    filepath = os.path.join(path, filename)
    cv2.imwrite(filepath, img)
    print(f"{filepath} 생성 완료")

generate_marker(0)