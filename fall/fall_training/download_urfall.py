"""
fall_training/download_urfall.py
--------------------------------
[역할]
UR Fall Detection Dataset 공식 서버에서 RGB 시퀀스 ZIP(낙상 30개×2카메라 + 일상 ADL 40개)과
프레임별 라벨 CSV 2종을 자동 다운로드하고 `data/raw_urfall/rgb/`에 압축 해제합니다.
"""

import os
import zipfile
import urllib.request
from tqdm import tqdm

from configs.config import BASE_DIR

BASE_URL = "https://fenix.ur.edu.pl/mkepski/ds"
RAW_URFALL_DIR = os.path.join(BASE_DIR, "data", "raw_urfall")
ZIP_DIR = os.path.join(RAW_URFALL_DIR, "zips")
IMG_DIR = os.path.join(RAW_URFALL_DIR, "rgb")
CSV_DIR = os.path.join(RAW_URFALL_DIR, "csv")


def build_target_urls() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """
    UR Fall 공식 파일명 규칙에 따라 다운로드 대상 RGB ZIP 및 라벨 CSV `(파일명, URL)` 목록을 생성합니다.

    - 입력 (Input): 없음
    - 처리 역할: 낙상 30시퀀스(`cam0`, `cam1` = 60개) + 일상 ADL 40시퀀스(`cam0` = 40개) + 라벨 CSV 2개 URL 조합
    - 출력 (Output): `(zip_targets: list[tuple[str, str]], csv_targets: list[tuple[str, str]])`
    """
    csv_targets = [
        ("urfall-cam0-falls.csv", f"{BASE_URL}/data/urfall-cam0-falls.csv"),
        ("urfall-cam0-adls.csv", f"{BASE_URL}/data/urfall-cam0-adls.csv"),
    ]

    zip_targets = []
    # 낙상 30개 (cam0 + cam1)
    for i in range(1, 31):
        for cam in (0, 1):
            fname = f"fall-{i:02d}-cam{cam}-rgb.zip"
            zip_targets.append((fname, f"{BASE_URL}/data/{fname}"))

    # 일상 ADL 40개 (cam0만 존재)
    for i in range(1, 41):
        fname = f"adl-{i:02d}-cam0-rgb.zip"
        zip_targets.append((fname, f"{BASE_URL}/data/{fname}"))

    return zip_targets, csv_targets


def download_file(url: str, dst_path: str):
    """
    단일 URL 파일을 임시 `.part` 파일로 스트리밍 다운로드한 뒤 원자적으로 목적지 경로로 교체합니다.

    - 입력 (Input): url (str — 다운로드 URL), dst_path (str — 저장할 로컬 경로)
    - 처리 역할: 이미 정상 크기로 존재하면 건너뛰고, 전송 중 중단 시 깨진 파일 잔류를 막기 위해 `.part` -> `os.replace` 적용
    - 출력 (Output): None
    """
    if os.path.exists(dst_path) and os.path.getsize(dst_path) > 0:
        return
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    tmp_path = dst_path + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_path, "wb") as f:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp_path, dst_path)


def extract_zip(zip_path: str, out_dir: str):
    """
    시퀀스 RGB ZIP 파일을 시퀀스명 하위 폴더로 압축 해제합니다.

    - 입력 (Input): zip_path (str — ZIP 파일 경로), out_dir (str — 압축 해제 상위 디렉터리)
    - 처리 역할: 대상 폴더 내 `.png` 프레임이 이미 존재하면 중복 압축 해제를 건너뜀
    - 출력 (Output): None
    """
    seq_name = os.path.splitext(os.path.basename(zip_path))[0]
    target_dir = os.path.join(out_dir, seq_name)
    if os.path.isdir(target_dir) and any(
        fn.endswith(".png") for _, _, files in os.walk(target_dir) for fn in files
    ):
        return
    os.makedirs(target_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(target_dir)


def main():
    """
    UR Fall 라벨 CSV 2종과 RGB 시퀀스 ZIP 100종을 순차 다운로드하고 압축 해제합니다.

    - 입력 (Input): 없음
    - 처리 역할: `data/raw_urfall/{zips,rgb,csv}` 디렉터리 생성 후 개별 실패 항목은 경고 출력하며 전체 진행
    - 출력 (Output): None (로컬 데이터셋 저장 및 성공 건수 요약 출력)
    """
    os.makedirs(ZIP_DIR, exist_ok=True)
    os.makedirs(IMG_DIR, exist_ok=True)
    os.makedirs(CSV_DIR, exist_ok=True)

    zip_targets, csv_targets = build_target_urls()
    print(f"[대상 목록] RGB ZIP: {len(zip_targets)}개 | 라벨 CSV: {len(csv_targets)}개")

    for fname, url in csv_targets:
        dst = os.path.join(CSV_DIR, fname)
        try:
            download_file(url, dst)
            print(f"  CSV 저장 완료 -> {dst}")
        except Exception as e:
            print(f"[에러] CSV 다운로드 실패 ({url}): {e}")

    ok_cnt = 0
    for fname, url in tqdm(zip_targets, desc="UR Fall RGB 다운로드 & 압축해제"):
        zip_path = os.path.join(ZIP_DIR, fname)
        try:
            download_file(url, zip_path)
            extract_zip(zip_path, IMG_DIR)
            ok_cnt += 1
        except Exception as e:
            print(f"\n[경고] 실패 ({fname}): {e}")

    print(f"[완료] 성공: {ok_cnt}/{len(zip_targets)}개 -> {RAW_URFALL_DIR}")


if __name__ == "__main__":
    main()