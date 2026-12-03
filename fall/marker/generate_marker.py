import os
import cv2
import cv2.aruco as aruco

# 마커 생성 코드
def generate_marker(id_num=0):
    # Dict_4X4_50, 4x4 격자
    aruco_dict = aruco.getPredefinedDictionary(aruco.DICT_4X4_50)

    img = aruco.generateImageMarker(aruco_dict, id_num, 200)

    path = r'C:\Users\user\Desktop\folders\github\still-safe\fall\marker'
    filename = f"marker_4x4_{id_num}.png"
    filepath = os.path.join(path, filename)
    cv2.imwrite(filepath, img)
    print(f"{filepath} 생성 완료")

generate_marker(0)