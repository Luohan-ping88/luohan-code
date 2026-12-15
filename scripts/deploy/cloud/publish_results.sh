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

# data/ 在 .gitignore 中，新增文件默认被忽略；心跳必须强制加入，
# 否则方案 B 在 CI 里永远读不到（会每天误判断档）。
git add -A -- data models docs/reports 2>/dev/null
git add -f data/archive/cloud_cycle_heartbeat.json 2>/dev/null || true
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

if ! git -c user.name="${PL5_GIT_USER:-pl5-cloud-bot}" \
        -c user.email="${PL5_GIT_EMAIL:-pl5-cloud-bot@local}" \
        commit --quiet -m "chore(cloud): daily artifacts $(date +%F)"; then
  echo "[publish] 提交失败" >&2
  exit 1
fi

if [ -n "${PL5_GIT_TOKEN:-}" ]; then
  REPO="${PL5_GIT_REPO:-Luohan-ping88/luohan-code}"
  if ! git push --quiet "https://x-access-token:${PL5_GIT_TOKEN}@github.com/${REPO}.git" HEAD:main; then
    echo "[publish] 推送失败（token 或网络）" >&2
    exit 1
  fi
else
  if ! git push --quiet origin HEAD:main; then
    echo "[publish] 推送失败（网络或凭据）" >&2
    exit 1
  fi
fi

echo "[publish] 已回写并推送"
