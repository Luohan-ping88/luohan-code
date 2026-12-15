#!/usr/bin/env bash
# 方案 A：安装 systemd 定时器（Persistent=true 保证关机期间漏掉的轮次开机后补跑）。
#
# 前置：已执行 bootstrap.sh，且机器时区为 Asia/Shanghai。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
UNIT_DIR="/etc/systemd/system"
SUDO=""
if [ "$(id -u)" -ne 0 ]; then SUDO="sudo"; fi

echo "[install] repo=$ROOT"

# systemd 的 OnCalendar 用系统本地时区，必须与业务时区一致，否则 01:00 会对不上。
CUR_TZ="$(timedatectl show -p Timezone --value 2>/dev/null || echo unknown)"
if [ "$CUR_TZ" != "Asia/Shanghai" ]; then
  echo "[install] 当前时区=$CUR_TZ，切换为 Asia/Shanghai"
  $SUDO timedatectl set-timezone Asia/Shanghai
fi

for unit in pl5-daily-cycle.service pl5-daily-cycle.timer; do
  $SUDO sed "s#@ROOT@#$ROOT#g" "$SCRIPT_DIR/$unit" > "/tmp/$unit"
  $SUDO cp "/tmp/$unit" "$UNIT_DIR/$unit"
  $SUDO chmod 644 "$UNIT_DIR/$unit"
done

$SUDO systemctl daemon-reload
$SUDO systemctl enable --now pl5-daily-cycle.timer

echo "[install] 已启用。查看排期： systemctl list-timers pl5-daily-cycle.timer"
echo "[install] 手动试跑： sudo systemctl start pl5-daily-cycle.service"
echo "[install] 查看日志： journalctl -u pl5-daily-cycle.service -n 100 --no-pager"
