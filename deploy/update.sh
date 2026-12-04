#!/usr/bin/env bash
# ===================================================
#  Pi C 코드 받기 + 바뀐 것만 빌드 + 바뀐 서비스만 다시 켜기
#
#    bash deploy/update.sh          # 레포 어디서 실행해도 됨
#    bash deploy/update.sh --all    # 바뀐 것과 상관없이 전부 빌드하고 전부 다시 켜기 (꼬였을 때)
#
#  - "바뀐 것" = 마지막으로 이 스크립트가 끝까지 성공한 커밋과 지금 커밋의 차이 (.git/stillsafe-deployed 에 기억)
#    그래서 손으로 git pull 을 해 뒀거나, 지난번에 빌드가 실패해 다시 돌려도 빠뜨리지 않는다. 처음 실행은 전부
#  - git pull --ff-only: 이 Pi 에서 고친 파일이 있으면 받지 않고 멈춘다 (덮어쓰지 않게)
#  - 웹·3D 는 임시 폴더에 빌드한 뒤 성공하면 dist 와 바꾼다. 빌드가 실패해도 웹은 이전 화면 그대로 뜬다
#  - 무엇이든 실패하면 그 자리에서 멈추고, 그때까지 다시 켠 서비스는 없다 (빌드 → 재시작 순서)
#  - 서비스 파일(.service), 7인치 화면 설정(labwc-autostart)은 바뀌었다고 알려 주기만 한다 (deploy/README.md)
# ===================================================
set -euo pipefail

cd "$(dirname "$0")/.."
ALL=0
[ "${1:-}" = "--all" ] && ALL=1

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

# ---------- 1. 코드 받기 ----------
say "코드 받기 ($(git rev-parse --abbrev-ref HEAD))"
git pull --ff-only
now=$(git rev-parse HEAD)

state=$(git rev-parse --git-path stillsafe-deployed)   # 마지막으로 끝까지 성공한 커밋
last=$(cat "$state" 2>/dev/null || true)
changed=""
if [ "$ALL" = 1 ]; then
  echo "--all: 전부 빌드하고 전부 다시 켬"
elif [ -z "$last" ] || ! git cat-file -e "$last^{commit}" 2>/dev/null; then
  echo "처음 실행: 전부 빌드하고 전부 다시 켬"
  ALL=1
elif [ "$last" = "$now" ]; then
  echo "지난번 뒤로 바뀐 커밋 없음"
else
  changed=$(git diff --name-only "$last" "$now")
  echo "지난번 뒤로 바뀐 커밋:"
  git log --oneline "$last..$now"
fi

# 바뀐 파일 중 이 경로로 시작하는 게 있으면 참 (--all 이면 늘 참)
changed_in() {
  [ "$ALL" = 1 ] && return 0
  local p
  for p in "$@"; do
    grep -q "^$p" <<<"$changed" && return 0
  done
  return 1
}

# ---------- 2. 빌드 (web, viz_3d) ----------
build() {   # build <폴더>
  local dir=$1
  if ! changed_in "$dir/" && [ -f "$dir/dist/index.html" ]; then
    echo "$dir: 바뀐 것 없음"
    return
  fi
  say "$dir 빌드"
  if changed_in "$dir/package.json" "$dir/package-lock.json" || [ ! -d "$dir/node_modules" ]; then
    (cd "$dir" && npm ci)
  fi
  local tmp
  tmp=$(mktemp -d)
  (cd "$dir" && npm run build -- --outDir "$tmp" --emptyOutDir) || { rm -rf "$tmp"; echo "$dir 빌드 실패: 이전 화면을 그대로 둠"; exit 1; }
  rm -rf "$dir/dist"
  mv "$tmp" "$dir/dist"
  chmod 755 "$dir/dist"     # mktemp 폴더는 700 이라 웹 서버가 못 읽지 않게
  echo "$dir: 빌드 완료"
}

build web
build viz_3d

# ---------- 3. 서비스 다시 켜기 ----------
restart=()
changed_in central/ common/          && restart+=(stillsafe-central)
changed_in deploy/web_server.py      && restart+=(stillsafe-web)
changed_in speaker/                  && restart+=(stillsafe-speaker)
changed_in recorder/                 && restart+=(stillsafe-recorder)

say "서비스"
for s in "${restart[@]}"; do
  if systemctl is-enabled --quiet "$s" 2>/dev/null; then
    sudo systemctl restart "$s"
    echo "$s: 다시 켬"
  else
    echo "$s: 자동 실행이 꺼져 있어서 건너뜀"
  fi
done
[ ${#restart[@]} -eq 0 ] && echo "다시 켤 서비스 없음 (웹 화면은 새로고침하면 바로 반영)"

# ---------- 4. 손으로 해야 하는 것 ----------
if changed_in deploy/stillsafe-; then
  echo
  echo "※ 서비스 파일이 바뀜. 적용하려면:"
  echo "   sudo cp deploy/stillsafe-*.service /etc/systemd/system/ && sudo systemctl daemon-reload"
fi
if changed_in deploy/labwc-autostart; then
  echo
  echo "※ 7인치 화면 설정이 바뀜. ~/.config/labwc/autostart 와 deploy/labwc-autostart 를 비교해 고친 뒤 재부팅"
fi

echo "$now" > "$state"      # 여기까지 왔으면 성공

# ---------- 5. 지금 상태 ----------
say "지금 상태"
for s in stillsafe-central stillsafe-web stillsafe-speaker stillsafe-recorder; do
  printf '%-20s %s\n' "$s" "$(systemctl is-active "$s" 2>/dev/null || true)"
done
