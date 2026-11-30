"""周期归属判定：找出 F:\\PL5 下在跑的 pl5_daily.py 流水线 PID，比较 create_time 与今日 23:01 锚点。

用法： venv/Scripts/python.exe scripts/_cycle_ownership_probe.py
输出： 单行 JSON 摘要 + 人类可读表格
"""
import json
import logging  # noqa: F401  # O-32 保留历史导入
import os
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from datetime import datetime
from pathlib import Path as _p5_Path

import psutil

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = r"F:\PL5"
CURRENT_CYCLE_START = datetime.now().replace(hour=23, minute=1, second=0, microsecond=0)

# [O-55 2026-10-10] psutil 遍历全系统进程时，对 System / smss / csrss / 受保护服务等
# 调用 exe() / cmdline() / cwd() 必然抛 AccessDenied（Windows 固有限制，非缺陷）。
# 旧实现把这批**预期**异常与真异常一并按 WARNING 落 system.log，实测 **19 条/轮**、
# 占本轮窗口 WARNING 的 45%，严重稀释告警信噪比。
# 处置：预期异常只累计计数（stdout 汇总可见），真异常仍走 WARNING，静默加固语义不变。
_SKIPPED_SYSTEM_PROCS = 0

# [O-55 哨兵 2026-10-10] 纯降噪会带来 fail-open 风险：若某天**PL5 自身的** guard /
# keepalive / pipeline 进程也因权限问题被拒访问，逐条静默会让判定静默退化成
# NO_PIPELINE / STALE_MUST_KILL 而无人察觉。故设阈值哨兵：跳过数显著超出历史基线
# （实测 19/轮）时打**一条**汇总 WARNING——既保留可观测性，又不回到 19 条/轮噪声。
_SKIP_WARN_THRESHOLD = 40

_EXPECTED_PROC_ERRORS = (
    psutil.AccessDenied,
    psutil.NoSuchProcess,
    psutil.ZombieProcess,
)


def _note_expected():
    """记录一次「因系统进程权限限制而无法读取」的预期跳过。"""
    global _SKIPPED_SYSTEM_PROCS
    _SKIPPED_SYSTEM_PROCS += 1


def classify(proc, anchor):
    """返回 (kind, create_time) 或 (None, None)。"""
    try:
        if proc.pid == os.getpid():
            return None, None
        exe = ""
        try:
            exe = proc.exe() or ""
        except _EXPECTED_PROC_ERRORS:
            _note_expected()
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/cycle_ownership_probe.py:classify(exe) in classify: Exception 异常被静默吞掉，已留痕', exc_info=True)
        cmdline = []
        try:
            cmdline = proc.cmdline() or []
        except _EXPECTED_PROC_ERRORS:
            _note_expected()
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/cycle_ownership_probe.py:classify(cmdline) in classify: Exception 异常被静默吞掉，已留痕', exc_info=True)
        cwd = ""
        try:
            cwd = proc.cwd() or ""
        except _EXPECTED_PROC_ERRORS:
            _note_expected()
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/cycle_ownership_probe.py:classify(cwd) in classify: Exception 异常被静默吞掉，已留痕', exc_info=True)

        in_pl5 = ROOT.lower() in exe.lower() or ROOT.lower() in cwd.lower() or any(
            ROOT.lower() in str(a).lower() for a in cmdline
        )
        if not in_pl5:
            return None, None

        cl = " ".join(cmdline)
        # 流水线本体：pl5_daily.py + schedule（spawn worker 会继承父 cmdline，属正常）
        if "pl5_daily.py" in cl and "schedule" in cl:
            ct = datetime.fromtimestamp(proc.create_time())
            # 排除本探测脚本自身（命令行含脚本名）
            if "_cycle_ownership_probe" in cl or "python.exe -c" in cl:
                return None, None
            return ("pipeline", ct)
        if "pl5_guard.py" in cl:
            ct = datetime.fromtimestamp(proc.create_time())
            return ("guard", ct)
        if "pl5_keepalive.py" in cl:
            ct = datetime.fromtimestamp(proc.create_time())
            return ("keepalive", ct)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return None, None
    return None, None


def main():
    found = {"pipeline": [], "guard": [], "keepalive": []}
    for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        kind, ct = classify(p, CURRENT_CYCLE_START)
        if kind:
            try:
                rss = round(p.memory_info().rss / 1024 / 1024)
            except Exception:
                rss = -1
            found[kind].append({
                "pid": p.pid,
                "create": ct.strftime("%Y-%m-%d %H:%M:%S"),
                "age_min": round((datetime.now() - ct).total_seconds() / 60, 1),
                "rss_mb": rss,
                "own_cycle": ct >= CURRENT_CYCLE_START,
            })

    anchor_str = CURRENT_CYCLE_START.strftime("%Y-%m-%d %H:%M:%S")
    print(f"== 周期归属判定  now={datetime.now():%Y-%m-%d %H:%M:%S}  anchor={anchor_str} ==")
    # [O-55] 预期跳过（系统进程无权访问）汇总：保留可观测性但不落 19 条/轮 WARNING 噪声
    print(f"== 跳过无权访问的系统进程: {_SKIPPED_SYSTEM_PROCS} 次(预期, 非缺陷) ==")
    verdict = None
    for kind in ("pipeline", "guard", "keepalive"):
        items = found[kind]
        print(f"\n[{kind}] 计数={len(items)}")
        for it in items:
            tag = "本周期(≥锚点)" if it["own_cycle"] else "★上周期残留(<锚点)"
            print(f"   PID {it['pid']:>7}  create={it['create']}  age={it['age_min']}min  RSS={it['rss_mb']}MB  → {tag}")
        if kind == "pipeline" and items:
            own = [i for i in items if i["own_cycle"]]
            stale = [i for i in items if not i["own_cycle"]]
            if own:
                verdict = "OWN_CYCLE_KEEP"
            elif stale:
                verdict = "STALE_MUST_KILL"

    if verdict is None:
        verdict = "NO_PIPELINE"

    # [O-55 哨兵] 跳过数异常升高 = 可能有 PL5 自身进程也被拒访问 -> 必须留痕
    # （放在 verdict 确定之后，汇总信息才完整）
    if _SKIPPED_SYSTEM_PROCS > _SKIP_WARN_THRESHOLD:
        get_logger(__name__).warning(
            f"[cycle_ownership_probe][O-55] 无权访问的进程跳过数异常: "
            f"{_SKIPPED_SYSTEM_PROCS} 次 > 阈值 {_SKIP_WARN_THRESHOLD}（历史基线 19/轮）；"
            f"可能是 PL5 自身进程被拒访问，本次判定 {verdict} 的完整性需人工复核"
        )

    print(f"\n判定: {verdict}")
    print("JSON=" + json.dumps({"anchor": anchor_str, "found": found, "verdict": verdict}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
