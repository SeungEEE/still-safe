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
    """UR Fall 공식 파일명 규칙으로 직접 다운로드 URL 목록 생성"""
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