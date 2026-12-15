#!/usr/bin/env bash
# 方案 A：把当天产物回写到代码仓库（data/ models/ docs/reports/）。
#
# 设计取舍：只回写这三类，logs/ 不入库（.gitignore 已排除），避免仓库无限膨胀。
# 提交前跑工作目录护栏，防止在错误副本上提交。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
PYTHON="${PL5_PYTHON:-$ROOT/.venv-cloud/bin/python}"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3 || true)"
fi

cd "$ROOT" || exit 1

git add -A -- data models docs/reports 2>/dev/null
if git diff --cached --quiet; then
  echo "[publish] 无产物变更，跳过提交"
  exit 0
fi

if [ -n "$PYTHON" ]; then
  if ! "$PYTHON" scripts/guard/workdir_boundary.py; then
    echo "[publish] 工作目录护栏未通过，放弃提交" >&2
    git reset --quiet
    exit 1
  fi
fi

git -c user.name="${PL5_GIT_USER:-pl5-cloud-bot}" \
    -c user.email="${PL5_GIT_EMAIL:-pl5-cloud-bot@local}" \
    commit --quiet -m "chore(cloud): daily artifacts $(date +%F)"

if [ -n "${PL5_GIT_TOKEN:-}" ]; then
  REPO="${PL5_GIT_REPO:-Luohan-ping88/luohan-code}"
  git push --quiet "https://x-access-token:${PL5_GIT_TOKEN}@github.com/${REPO}.git" HEAD:main
else
  git push --quiet origin HEAD:main
fi

echo "[publish] 已回写并推送"
