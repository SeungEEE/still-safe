"""
fall_training/download_mcfd.py
------------------------------
[역할]
수동으로 내려받은 MCFD(Multiple Cameras Fall Dataset) 시나리오 ZIP 파일(`chute01.zip` ~ `chute24.zip`)을
`data/raw_mcfd/scenarios/` 하위에 시나리오별 폴더로 일괄 압축 해제하고 디렉터리 구조를 확인합니다.
"""

import os
import glob
import zipfile
from tqdm import tqdm

from configs.config import BASE_DIR

RAW_MCFD_DIR = os.path.join(BASE_DIR, "data", "raw_mcfd")
ZIP_DIR = os.path.join(RAW_MCFD_DIR, "zips")
EXTRACT_DIR = os.path.join(RAW_MCFD_DIR, "scenarios")


def main():
    """
    `data/raw_mcfd/zips/*.zip` 파일들을 시나리오별 폴더로 압축 해제하고 내부 트리 미리보기를 출력합니다.

    - 입력 (Input): 없음 (`data/raw_mcfd/zips/` 내 로컬 ZIP 파일 참조)
    - 처리 역할: 이미 해제된 시나리오는 건너뛰어 재실행 시 멱등성(Idempotency) 보장, 실패 ZIP은 경고 후 계속 진행
    - 출력 (Output): None (`data/raw_mcfd/scenarios/<chuteXX>/` 생성 및 구조 요약 콘솔 출력)
    """
    os.makedirs(ZIP_DIR, exist_ok=True)
    os.makedirs(EXTRACT_DIR, exist_ok=True)

    zip_files = sorted(glob.glob(os.path.join(ZIP_DIR, "*.zip")))
    if not zip_files:
        print(f"[안내] {ZIP_DIR} 폴더에 ZIP 파일이 없습니다.")
        print("브라우저에서 받은 chute01.zip ~ chute24.zip 파일을 위 폴더에 넣고 다시 실행해 주세요.")
        return

    ok_cnt = 0
    for zip_path in tqdm(zip_files, desc="MCFD 로컬 ZIP 압축 해제"):
        seq_name = os.path.splitext(os.path.basename(zip_path))[0]
        target_dir = os.path.join(EXTRACT_DIR, seq_name)

        # 이미 압축이 풀려 있으면 건너뜀
        if os.path.isdir(target_dir) and any(files for _, _, files in os.walk(target_dir)):
            ok_cnt += 1
            continue

        try:
            os.makedirs(target_dir, exist_ok=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(target_dir)
            ok_cnt += 1
        except Exception as e:
            print(f"\n[경고] 압축 해제 실패 ({os.path.basename(zip_path)}): {e}")

    print(f"\n[완료] {ok_cnt}/{len(zip_files)}개 시나리오 압축 해제 완료 -> {EXTRACT_DIR}")
    print("\n[내부 구조 미리보기]")
    # 전처리 스크립트(`prep_mcfd.py`)가 기대하는 `chuteXX/camY.avi` 경로 확인용으로 깊이 3까지만 출력
    for root, dirs, files in os.walk(RAW_MCFD_DIR):
        rel = os.path.relpath(root, RAW_MCFD_DIR)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if depth <= 3:
            indent = "  " * depth
            print(f"{indent}{os.path.basename(root)}/ (폴더 {len(dirs)}개, 파일 {len(files)}개)")
            for fn in sorted(files)[:5]:
                print(f"{indent}  - {fn}")


if __name__ == "__main__":
    main()

# python -m train_pipeline.download_mcfd