# -*- coding: utf-8 -*-
"""
停掉「已过期的日循环轮次」——为 23:01 主自动化让路
=================================================
背景（时效性铁律）：排列五每晚 20:30 开奖。白天启动的补跑轮，其预测目标
当晚就开奖，跑完即过期；更糟的是 23:01 主自动化是幂等的（pipeline 在跑
则跳过），过期轮会顶掉当晚真正有价值的那一轮。
（主自动化启动锚点 2026-10-28 由 22:00 平移至 23:01。）

本脚本只做一件事：**按命令行精确匹配** F:\\PL5 下的 pl5_daily.py 主流水线
进程并优雅终止（先 terminate，超时再 kill）。

安全约束（项目纪律）：
  - 严禁裸 taskkill python.exe
  - 必须同时命中 "F:\\PL5" 前缀 与 "pl5_daily.py"，避免误伤
    * 外来 E:\\pailiewu-01 的进程
    * 本项目的 keepalive / guard（它们要留着继续守护）
用法：
  venv/Scripts/python.exe monitor/stop_stale_cycle.py            # 执行
  venv/Scripts/python.exe monitor/stop_stale_cycle.py --dry-run  # 只看不动
"""

import datetime
import logging
import os
import sys
import time

try:
    import psutil
except ImportError:
    print("[FATAL] psutil 未安装，放弃（绝不退化为裸 taskkill）")
    sys.exit(2)


_LOGGER = logging.getLogger("PL5.monitor.stop_stale_cycle")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, "logs", "stop_stale_cycle.log")
TARGET_SCRIPT = "pl5_daily.py"
# 两种分隔符都认（psutil 返回的 cmdline 可能是 F:\PL5\ 或 F:/PL5/）
ROOT_TOKENS = (ROOT.lower(), ROOT.lower().replace("\\", "/"))

DRY = "--dry-run" in sys.argv


def log(msg):
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        _LOGGER.error("[stop_stale_cycle] 日志行写入失败（已落盘原内容）: %r", e, exc_info=True)


def match(proc):
    """严格匹配：必须是 F:\\PL5 下的 pl5_daily.py 主流水线。"""
    try:
        if (proc.info.get("name") or "").lower() not in ("python.exe", "pythonw.exe"):
            return False
        cmd = " ".join(proc.info.get("cmdline") or []).lower()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    if TARGET_SCRIPT not in cmd:
        return False
    return any(tok in cmd for tok in ROOT_TOKENS)


def main():
    hits = []
    for p in psutil.process_iter(["name", "cmdline", "create_time"]):
        if match(p):
            hits.append(p)

    if not hits:
        log("无匹配的 pl5_daily 流水线进程，无需处理（23:01 可直接起新轮）")
        return 0

    for p in hits:
        try:
            age_h = (time.time() - p.info["create_time"]) / 3600.0
            log(f"匹配 PID={p.pid} 已运行 {age_h:.1f}h cmd={' '.join(p.info['cmdline'])[:160]}")
        except Exception as e:
            # [B-01 静默except加固] 控制流零变更：仍打印 PID 兜底行，仅把被丢弃的异常补进消息。
            log(f"匹配 PID={p.pid} (进程信息读取失败, 详情省略: {e!r})")

    if DRY:
        log("--dry-run：不执行终止")
        return 0

    for p in hits:
        pid = p.pid
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            log(f"PID={pid} 已自行退出")
            continue
        except Exception as e:
            log(f"PID={pid} terminate 异常：{e}")

    gone, alive = psutil.wait_procs(hits, timeout=20)
    for p in gone:
        log(f"PID={p.pid} 已优雅退出")
    for p in alive:
        try:
            p.kill()
            log(f"PID={p.pid} 超时未退，已强制 kill")
        except Exception as e:
            log(f"PID={p.pid} kill 异常：{e}")

    log("过期轮已清理，等待 23:01 主自动化拉起新轮（目标期 = 最新期号+1）")
    return 0


if __name__ == "__main__":
    sys.exit(main())