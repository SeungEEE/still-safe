"""위험구역 표식 실험에 쓰던 ArUco 마커 PNG를 생성하는 도구다."""

from pathlib import Path

import cv2


def main():
    # 이 파일이 있는 위치에 출력 폴더 생성
    """DICT_4X4_50 마커를 로컬 출력 폴더에 저장한다."""
    output_dir = Path(__file__).resolve().parent / "aruco_markers"
    output_dir.mkdir(parents=True, exist_ok=True)

    dictionary = cv2.aruco.getPredefinedDictionary(
        cv2.aruco.DICT_4X4_50
    )

    for marker_id in range(6):
        marker = cv2.aruco.generateImageMarker(
            dictionary,
            marker_id,
            600,
        )

        # 검출을 위해 검은 테두리 바깥에 흰 여백 추가
        image = cv2.copyMakeBorder(
            marker,
            100, 100, 100, 100,
            cv2.BORDER_CONSTANT,
            value=255,
        )

        output_path = output_dir / f"marker_{marker_id}.png"

        if not cv2.imwrite(str(output_path), image):
            raise RuntimeError(f"저장 실패: {output_path}")

        print(f"생성 완료: {output_path}")

    print("마커 6개 생성 완료")


if __name__ == "__main__":
    main()