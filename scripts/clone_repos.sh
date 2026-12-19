#!/usr/bin/env sh
# 12개 공개 하위 레포(엔진 5 + 스킬 팩 7)를 한 번에 shallow clone한다.
#
# 사용법:
#   sh scripts/clone_repos.sh                 # <이 저장소>/vendor/<repo> 로 받는다
#   sh scripts/clone_repos.sh /some/dir       # 지정한 디렉터리 밑에 받는다
#   FILM_PIPELINE_REPOS_DIR=/some/dir sh scripts/clone_repos.sh   # 환경변수로도 지정
#
# * 이미 받아 둔(git 체크아웃인) 레포는 건드리지 않고 건너뛴다.
# * --depth 1이라 .git은 얕지만 `git rev-parse HEAD`는 40-hex 커밋 핀을 그대로
#   돌려주므로 trace/1 `skill_packs` 기록에 문제가 없다.
# * loader.py는 env(FILM_PIPELINE_REPOS_DIR) → vendor/ 순으로 찾는다.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
TARGET=${1:-${FILM_PIPELINE_REPOS_DIR:-$ROOT/vendor}}
OWNER=ymchominzzo

# 디렉터리 이름은 GitHub 레포 이름 그대로다 (Stillframe·Canvaslint·Framecheck 대문자 주의).
REPOS="choreo Stillframe Canvaslint Framecheck stillgen affectskill characterskill danceskill directingskill scenarioskill swordskill worldskill"

mkdir -p "$TARGET"

ok=0
failed=0
for repo in $REPOS; do
  dest="$TARGET/$repo"
  if [ -d "$dest/.git" ]; then
    sha=$(git -C "$dest" rev-parse --short HEAD 2>/dev/null || echo "?")
    echo "skip  $repo (already cloned, $sha)"
    ok=$((ok + 1))
    continue
  fi
  if [ -e "$dest" ]; then
    echo "FAIL  $repo (: $dest exists and is not a git checkout)" >&2
    failed=$((failed + 1))
    continue
  fi
  if git clone --depth 1 --quiet "https://github.com/$OWNER/$repo.git" "$dest"; then
    sha=$(git -C "$dest" rev-parse --short HEAD 2>/dev/null || echo "?")
    echo "ok    $repo ($sha)"
    ok=$((ok + 1))
  else
    echo "FAIL  $repo (git clone https://github.com/$OWNER/$repo.git)" >&2
    failed=$((failed + 1))
  fi
done

echo "---"
echo "cloned/ready: $ok / 12  failed: $failed  target: $TARGET"
if [ "$failed" -ne 0 ]; then
  echo "일부 레포를 받지 못했습니다. 네트워크와 위 URL을 확인한 뒤 다시 실행하세요." >&2
  exit 1
fi
echo "이제 다음을 실행하세요: pip install -r \"$ROOT/requirements.txt\" && python3 \"$ROOT/tests/test_pipeline.py\""
