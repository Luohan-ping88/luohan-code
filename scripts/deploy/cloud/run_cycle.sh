#!/usr/bin/env bash
# 方案 A：云端日循环统一入口（systemd timer / cron / 人工都调这个）。
#
# 顺序：拉取代码 -> 幂等执行（含缺跑补跑）-> 写心跳 -> 回写产物 -> 失败告警
#
# 退出码（由 scripts/cloud/exit_code.py 统一合成，任一阶段失败都不再是 0）：
#   1 日循环失败 / 2 心跳写入失败 / 3 产物回写失败 / 4 代码拉取失败 / 0 全部正常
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

# 1) 拉取最新代码。失败不阻断本轮（漏跑比跑旧代码更糟），但必须计入退出码。
pull_rc=0
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  if ! git pull --ff-only --quiet origin main; then
    pull_rc=1
    log "ERROR: git pull --ff-only 失败，本轮使用当前工作树代码（结果可能已过期）"
  fi
else
  pull_rc=1
  log "ERROR: 当前目录不是 git 仓库，跳过拉取"
fi

# 2) 幂等执行：当天已跑则跳过；已过计划时刻仍未跑则补跑。
"$PYTHON" scripts/cloud/guard_run.py
cycle_rc=$?
log "guard_run exit=$cycle_rc"

# 3) 写心跳（方案 B 在 CI 里只能读这个已跟踪的小文件）。
heartbeat_rc=0
"$PYTHON" - <<'PY' || heartbeat_rc=1
import sys
from pathlib import Path

sys.path.insert(0, ".")
from scripts.cloud.heartbeat import write_heartbeat

print("[pl5-cycle] heartbeat ->", write_heartbeat(Path("."), enabled=True))
PY
if [ "$heartbeat_rc" -ne 0 ]; then
  log "ERROR: 心跳写入失败（方案 B 将判定为断档）"
fi

# 4) 回写产物（data/models/docs/reports）。失败必须计入退出码。
publish_rc=0
bash scripts/deploy/cloud/publish_results.sh || publish_rc=$?
if [ "$publish_rc" -ne 0 ]; then
  log "ERROR: 产物回写失败（仓库未拿到新产物）"
fi

# 5) 合成最终退出码：任一阶段失败都为非 0，unit 不会再"绿着漏报"。
final_rc="$("$PYTHON" scripts/cloud/exit_code.py \
  --cycle "$cycle_rc" --heartbeat "$heartbeat_rc" \
  --publish "$publish_rc" --pull "$pull_rc")"
note="cycle=$cycle_rc heartbeat=$heartbeat_rc publish=$publish_rc pull=$pull_rc final=$final_rc"
log "$note"

# 6) 失败告警（邮件不可用也不影响退出码）。
if [ "$final_rc" -ne 0 ]; then
  "$PYTHON" scripts/cloud/daily_healthcheck.py --alert --note "$note" || true
fi

exit "$final_rc"
