"""周期翻页前快照 workflow_state —— 为 ETA 基线法保住历轮末段耗时数据。

背景（2026-08-18 实测发现的空隙）：
  日循环有两条拉起路径，归档行为不同：
    1) pl5_launcher.py  -> _reset_workflow_state() 会把 workflow_state.{json,pkl}
       **rename** 成 .bak_{ts}，天然留下历轮副本。
    2) pl5_guard._maybe_restart / cycle_sentinel -> 直接起 pl5_daily.py，
       **刻意不归档**（保留 catch-up「续跑未完成周期」语义，见 launcher
       docstring L82-85）。这是正确设计，不应改动。
  当 22:00 闸门翻页瞬间由自愈层（路径 2）拉起新周期时，orchestrator 会按新的
  cycle_date 重置 workflow_state，于是**上一轮的末态被静默覆盖且无归档**。
  2026-08-18 22:00 实测即如此：08-17 轮（目标 2026220）的末段耗时基线丢失。

本脚本的定位：与两条拉起路径完全解耦的旁路快照。
  - 只**复制**（shutil.copy2），绝不 rename / 删除原件 —— 因此不会破坏
    catch-up 语义，也不会干扰正在运行的 pipeline。
  - 由计划任务在每晚 21:50（22:00 翻页之前）执行一次。
  - 仅在 workflow_state 已有足够进度（completed >= MIN_COMPLETED）时才快照，
    避免把刚启动的空状态存成垃圾基线。
  - 自动保留最近 KEEP 份，更旧的删除（os.remove，不走 shell）。

用法：
    venv/Scripts/python.exe scripts/snapshot_workflow_state.py [--dry-run]
"""

import datetime
import glob
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = os.path.join(ROOT, "logs")

MIN_COMPLETED = 8  # 低于此进度视为无基线价值，不快照
KEEP = 20  # 每种文件保留的快照份数
SUFFIX = ".snap_"

DRY = "--dry-run" in sys.argv


LOG_FILE = os.path.join(LOGS, "workflow_snapshot.log")


def _log(msg):
    line = "%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    # 同时落盘，便于计划任务无人值守时回溯（失败绝不影响主流程）
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as _e:
        # [Tier-3 2026-09-04] 此处不能调用 _log（会递归），退化为 stderr。
        # 落盘失败意味着无人值守场景下该条日志彻底丢失，必须可见。
        print("[WARN] 日志落盘失败(仅输出到 stdout): %s" % _e, file=sys.stderr)


def _completed_count(json_path):
    """返回 (completed, in_progress, pending)；解析失败返回 (-1,-1,-1)。"""
    try:
        with open(json_path, encoding="utf-8", errors="replace") as f:
            data = json.load(f)
    except Exception as exc:
        _log("[WARN] 解析 workflow_state.json 失败: %s" % exc)
        return -1, -1, -1
    tasks = data.get("tasks", data) if isinstance(data, dict) else {}
    c = i = p = 0
    if isinstance(tasks, dict):
        for v in tasks.values():
            if not isinstance(v, dict):
                continue
            st = v.get("status")
            if st == "completed":
                c += 1
            elif st == "in_progress":
                i += 1
            elif st == "pending":
                p += 1
    return c, i, p


def _prune(base_name):
    """只保留最近 KEEP 份快照。"""
    pat = os.path.join(LOGS, base_name + SUFFIX + "*")
    files = sorted(glob.glob(pat))
    extra = files[:-KEEP] if len(files) > KEEP else []
    for fp in extra:
        if DRY:
            _log("[DRY] 将删除旧快照 %s" % os.path.basename(fp))
            continue
        try:
            os.remove(fp)
            _log("已删除旧快照 %s" % os.path.basename(fp))
        except OSError as exc:
            _log("[WARN] 删除 %s 失败: %s" % (os.path.basename(fp), exc))


def main():
    js = os.path.join(LOGS, "workflow_state.json")
    if not os.path.exists(js):
        _log("workflow_state.json 不存在 -> 无事可做")
        return 0

    c, i, p = _completed_count(js)
    _log("当前 workflow_state: completed=%d in_progress=%d pending=%d" % (c, i, p))
    if c < MIN_COMPLETED:
        _log("进度 completed=%d < %d，无基线价值 -> 跳过快照" % (c, MIN_COMPLETED))
        return 0

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    made = []
    for fn in ("workflow_state.json", "workflow_state.pkl"):
        src = os.path.join(LOGS, fn)
        if not os.path.exists(src):
            continue
        dst = os.path.join(LOGS, fn + SUFFIX + ts)
        if DRY:
            _log("[DRY] 将快照 %s -> %s" % (fn, os.path.basename(dst)))
            continue
        try:
            shutil.copy2(src, dst)  # 复制，绝不动原件
            if os.path.getsize(dst) != os.path.getsize(src):
                raise OSError("快照大小与原件不一致")
            made.append(os.path.basename(dst))
            _log("快照完成 %s (%.1f KB)" % (os.path.basename(dst), os.path.getsize(dst) / 1024.0))
        except Exception as exc:
            _log("[FAIL] 快照 %s 失败: %s" % (fn, exc))
            if os.path.exists(dst):
                try:
                    os.remove(dst)
                except OSError as _e:
                    # [Tier-3 2026-09-04] 残留的半截快照可能被误当作有效备份恢复，须可见
                    _log("[WARN] 清理损坏快照 %s 失败(残留可能被误当作有效备份): %s"
                         % (os.path.basename(dst), _e))

    for fn in ("workflow_state.json", "workflow_state.pkl"):
        _prune(fn)

    if made or DRY:
        _log("OK 本次快照 %d 个文件" % len(made))
    return 0


if __name__ == "__main__":
    sys.exit(main())
