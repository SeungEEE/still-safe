#!/usr/bin/env bash
set -euo pipefail

# 이 .sh 파일이 있는 위치(= fall 최상위)를 기준으로 경로 고정
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FALL_ROOT="$SCRIPT_DIR"
BENCH_SCRIPT="$FALL_ROOT/deploy/bench_pi.py"

# 파이썬 실행기 자동 탐색: PYTHON_BIN 환경변수 > conda still-safe > python3 > python
if [ -n "${PYTHON_BIN:-}" ]; then
  PY="$PYTHON_BIN"
elif [ -x "/c/Users/MSI/anaconda3/envs/still-safe/python.exe" ]; then
  PY="/c/Users/MSI/anaconda3/envs/still-safe/python.exe"
elif [ -x "/c/Users/MSI/miniconda3/envs/still-safe/python.exe" ]; then
  PY="/c/Users/MSI/miniconda3/envs/still-safe/python.exe"
elif command -v python3 >/dev/null 2>&1; then
  PY="python3"
else
  PY="python"
fi

# fall 루트를 PYTHONPATH에 추가해 configs / core 모듈을 항상 찾게 함
export PYTHONPATH="$FALL_ROOT${PYTHONPATH:+:$PYTHONPATH}"

WARMUP=10
RUNS=100
CSV_OUT="$FALL_ROOT/deploy/bench_pi_results.csv"
PNG_OUT="$FALL_ROOT/deploy/bench_summary.png"

echo "[INFO] FALL_ROOT : $FALL_ROOT"
echo "[INFO] PYTHON_BIN: $PY"
echo "[INFO] CSV_OUT   : $CSV_OUT"

echo "[1/4] Sweep (threads: 1,2,4 x level: DISABLE,ALL) + Plot"
"$PY" "$BENCH_SCRIPT" \
  --target sweep \
  --threads-list 1 2 4 \
  --levels DISABLE ALL \
  --warmup "$WARMUP" \
  --runs "$RUNS" \
  --csv "$CSV_OUT" \
  --plot \
  --out-png "$PNG_OUT"

echo "[2/4] Batch benchmark (batches: 1,4,8)"
"$PY" "$BENCH_SCRIPT" \
  --target batch \
  --batches 1 \
  --threads 2 \
  --level ALL \
  --warmup "$WARMUP" \
  --runs "$RUNS" \
  --csv "$CSV_OUT"

echo "[3/4] E2E pipeline stages"
"$PY" "$BENCH_SCRIPT" \
  --target e2e \
  --threads 2 \
  --level ALL \
  --warmup "$WARMUP" \
  --runs "$RUNS" \
  --csv "$CSV_OUT"

echo "[4/4] Operator profiling Top-5 (YOLO & FALL)"
"$PY" "$BENCH_SCRIPT" --target profile --model yolo --threads 2 --level ALL --warmup "$WARMUP" --runs "$RUNS" --top-k 5
"$PY" "$BENCH_SCRIPT" --target profile --model fall --threads 2 --level ALL --warmup "$WARMUP" --runs "$RUNS" --top-k 5

echo "[DONE] Saved -> $CSV_OUT, $PNG_OUT"