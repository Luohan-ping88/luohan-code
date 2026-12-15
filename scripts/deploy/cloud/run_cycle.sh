#!/usr/bin/env bash
# 方案 A：云端日循环统一入口（systemd timer / cron / 人工都调这个）。
#
# 顺序：拉取代码 -> 幂等执行（含缺跑补跑判定）-> 回写产物 -> 失败告警
# 退出码：0 正常 / 无需执行；1 本轮失败；3 环境错误。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

PYTHON="${PL5_PYTHON:-$ROOT/.venv-cloud/bin/python}"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3 || true)"
fi
if [ -z "$PYTHON" ]; then
  echo "[pl5-cycle] 找不到 python3，请先执行 bootstrap.sh" >&2
  exit 3
fi

cd "$ROOT" || exit 3
mkdir -p logs

log() { echo "[pl5-cycle] $(date '+%F %T') $*"; }

log "repo=$ROOT python=$PYTHON"

# 1) 拉取最新代码。失败不阻断本轮（漏跑比跑旧代码更糟），但必须留痕。
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  if ! git pull --ff-only --quiet origin main; then
    log "WARN: git pull --ff-only 失败，继续用当前工作树执行"
  fi
else
  log "WARN: 不是 git 仓库，跳过拉取"
fi

# 2) 幂等执行：当天已跑则跳过；已过计划时刻仍未跑则补跑。
"$PYTHON" scripts/cloud/guard_run.py
rc=$?
log "guard_run exit=$rc"

# 3) 写心跳（方案 B 在 CI 里只能读这个已跟踪的小文件），再回写产物。
"$PYTHON" - <<'PY' || log "WARN: 心跳写入失败"
import sys
from pathlib import Path

sys.path.insert(0, ".")
from scripts.cloud.heartbeat import write_heartbeat

print("[pl5-cycle] heartbeat ->", write_heartbeat(Path(".")))
PY
bash scripts/deploy/cloud/publish_results.sh || log "WARN: 产物回写失败"

# 4) 失败告警（邮件不可用也不影响退出码）。
if [ "$rc" -ne 0 ]; then
  "$PYTHON" scripts/cloud/daily_healthcheck.py --alert || true
fi

exit "$rc"
