"""复检用：**只读**检测器 —— 本轮日循环跑的是不是「已提交的代码」。

背景（O-78，2026-10-15 首次发现）：
    2026-10-14 23:21:40 有会话对 109 个 .py 做了批量编辑并**未提交**，
    20 秒后 23:22:00 主链即拉起，生产实际运行的是工作树字节码。
    证据：主链日志出现「✓ 预测和邮件发送在21:16前完成」——该文案只存在于未提交的
    `src/app/analyze_and_send.py::_send_report_deadline_hm()`，
    HEAD(67ba7b1) 版本硬编码的是「在20:15前完成」。
    这类「未提交代码静默上生产」会同时造成：① 无回滚锚点 ② 无人审阅 ③ git 与生产不一致。

本脚本不做任何修复、不写仓库状态、不 commit，只出结论。

用法:
    venv/Scripts/python.exe scripts/_recheck_worktree_drift.py [--launch "YYYY-MM-DD HH:MM"]

退出码:
    0 = 无漂移（工作树与 HEAD 一致的 .py 未被本轮生产加载）
    2 = 存在漂移（有 .py 改动未提交，且改动时间早于/接近本轮主链启动）
    3 = 无法判定（git 不可用 / 不在仓库内）

约束：只读。subprocess 调用 git 只取 `status --porcelain` 与 `diff --numstat`。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GIT_TIMEOUT_SEC = 30


_GIT_CMD_CACHE: list[str] | None = None


def _git_cmd() -> list[str]:
    """返回可执行的 git 命令行。

    [O-67 2026-10-19 治本] 宿主 PATH 无 git.exe（计划任务上下文，实测 rc=-2）
    时，原实现恒返回 FileNotFoundError ⇒ 守卫整体降级成「无法判定」，
    O-78 漂移检测在自动化路径下**从来没有真正生效过**。此处按已知安装位回退，
    使守卫在计划任务上下文也能给出真判定。
    """
    global _GIT_CMD_CACHE
    if _GIT_CMD_CACHE is not None:
        return _GIT_CMD_CACHE
    import shutil
    cmd: list[str] = []
    which = shutil.which("git")
    if which:
        cmd = [which]
    else:
        for cand in (
            Path.home() / ".workbuddy" / "binaries" / "PortableGit"
            / "versions" / "1.3.0" / "cmd" / "git.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "WorkBuddy"
            / "resources" / "vendor" / "PortableGit" / "cmd" / "git.exe",
            Path(r"C:\Program Files\Git\cmd\git.exe"),
        ):
            try:
                if str(cand) and cand.is_file():
                    cmd = [str(cand)]
                    break
            except OSError:
                continue
    _GIT_CMD_CACHE = cmd or ["git"]
    return _GIT_CMD_CACHE


def _git(*args: str) -> tuple[int, str]:
    """执行只读 git 命令。返回 (rc, stdout)。异常一律退化为 rc=-1。"""
    try:
        cp = subprocess.run(
            [*_git_cmd(), "-C", str(REPO), *args],
            capture_output=True, text=True, timeout=GIT_TIMEOUT_SEC,
            encoding="utf-8", errors="replace",
        )
        return cp.returncode, (cp.stdout or "")
    except FileNotFoundError:
        # 宿主 PATH 无 git.exe（计划任务场景，见 O-67）：命令式调用恒失败
        return -2, ""
    except subprocess.TimeoutExpired:
        return -3, ""
    except OSError:
        return -1, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--launch", default="",
        help="本轮主链启动时刻 'YYYY-MM-DD HH:MM'；给出则额外判定「改动是否早于启动（已进入生产）」",
    )
    a = ap.parse_args()

    # [O-96 2026-10-19] 参数校验必须**先于**环境探测。
    # 原顺序先跑 git：当宿主无 git（O-67）时，`--launch not-a-time` 会被抢先
    # 覆盖成「无法判定：git 不可用」，真实原因（参数格式错误）永久丢失 ⇒
    # 守卫失败不可归因。先校参后探测，失败原因才是真的。
    # （兼容 HH:MM：日期锚到不晚于当前时刻的那一天）
    launch_dt = None
    if a.launch:
        try:
            launch_dt = datetime.strptime(a.launch, "%Y-%m-%d %H:%M")
        except ValueError:
            try:
                t = datetime.strptime(a.launch, "%H:%M")
            except ValueError:
                print(
                    "❓ 无法判定：--launch 格式无法解析（应为 "
                    "'YYYY-MM-DD HH:MM' 或 'HH:MM'），实际收到 %r" % a.launch
                )
                return 3
            now = datetime.now()
            for back in range(2):
                cand = (now - timedelta(days=back)).replace(
                    hour=t.hour, minute=t.minute, second=0, microsecond=0
                )
                if cand <= now:
                    launch_dt = cand
                    break

    rc, out = _git("rev-parse", "--abbrev-ref", "HEAD")
    if rc != 0:
        print("❓ 无法判定：git 不可用或非 git 仓库（rc=%s）" % rc)
        return 3
    branch = out.strip() or "(detached)"

    rc, porcelain = _git("status", "--porcelain")
    if rc != 0:
        print("❓ 无法判定：git status 失败（rc=%s）" % rc)
        return 3

    changed: list[str] = []
    untracked: list[str] = []
    for line in porcelain.splitlines():
        if not line.strip():
            continue
        # porcelain 格式严格为 XY<space>path（path 可能带引号含转义）
        st = line[:2].strip()
        path = line[3:].strip()
        if path.startswith('"') and path.endswith('"') and len(path) > 1:
            path = path[1:-1]
        if st == "??":
            untracked.append(path)
        else:
            changed.append(path)

    py_changed = [p for p in changed if p.endswith(".py")]
    # [O-87 2026-10-16] 原实现只取「已跟踪改动」的 .py，未跟踪(??)的新 .py **完全不参与**
    # 生产路径判定 ⇒ 一个「新建即上生产」的生产 .py 会被漏报（fail-open：判定 ✅ 无漂移）。
    # 现把 untracked 中的生产路径 .py 一并纳入，漂移判定对两类来源一致。
    py_untracked = [p for p in untracked if p.endswith(".py")]
    prod_py = [
        p
        for p in (py_changed + py_untracked)
        if p.startswith(("src/", "monitor/", "pl5_", "main.py"))
    ]

    # 统计改动规模（numstat 只取数字，不落盘）
    rc_n, numstat = _git("diff", "--numstat")
    add = dele = 0
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            try:
                add += int(parts[0])
                dele += int(parts[1])
            except ValueError:
                continue

    launch_dt = None
    if a.launch:
        # [O-96 2026-10-19] 参数已在 main() 入口处（git 探测之前）完成解析与
        # 校验；此处重算一次以保持本段自洽，两次结果必然一致（入口已保证可解析）。
        try:
            launch_dt = datetime.strptime(a.launch, "%Y-%m-%d %H:%M")
        except ValueError:
            t = datetime.strptime(a.launch, "%H:%M")
            now = datetime.now()
            for back in range(2):
                cand = (now - timedelta(days=back)).replace(
                    hour=t.hour, minute=t.minute, second=0, microsecond=0
                )
                if cand <= now:
                    launch_dt = cand
                    break

    # 生产路径 .py 的 mtime：整体最新 + 「不晚于本轮启动」的那批（后者才是真漂移）
    newest = None
    newest_path = ""
    pre_launch: list[tuple[str, datetime]] = []
    for p in prod_py:
        fp = REPO / p
        if not fp.exists():
            continue
        mt = datetime.fromtimestamp(fp.stat().st_mtime)
        if newest is None or mt > newest:
            newest, newest_path = mt, p
        if launch_dt is not None and mt <= launch_dt:
            pre_launch.append((p, mt))

    ran_in_prod = bool(pre_launch)
    pre_launch.sort(key=lambda x: x[1], reverse=True)

    print("[O-78] 工作树漂移检测（生产是否跑未提交代码）")
    print("       分支            : %s" % branch)
    print("       已跟踪改动文件  : %d（其中 .py %d，生产路径 .py %d）"
          % (len(changed), len(py_changed), len(prod_py)))
    print("       未跟踪文件      : %d" % len(untracked))
    print("       未提交 diff 规模: +%d / -%d 行" % (add, dele))
    if newest is not None:
        print("       生产 .py 最新改动: %s  %s"
              % (newest.strftime("%Y-%m-%d %H:%M:%S"), newest_path))
    if launch_dt is not None:
        print("       本轮主链启动    : %s" % launch_dt.strftime("%Y-%m-%d %H:%M"))
        print("       启动前已改动    : %d 个生产 .py（这批改动已被本轮加载）" % len(pre_launch))
        for p, mt in pre_launch[:3]:
            print("         · %s  %s" % (mt.strftime("%Y-%m-%d %H:%M:%S"), p))
        print("       ⚠ 已进入生产    : %s" % ("是（未提交代码已被本轮加载）" if ran_in_prod else "否"))

    if not prod_py:
        print("       判定            : ✅ 无漂移（生产路径 .py 与 HEAD 一致）")
        return 0

    print("       判定            : ❌ 漂移 —— 以下生产路径 .py 有未提交改动（前 10 条）")
    for p in prod_py[:10]:
        print("         - %s" % p)
    print("       处置提示        : ⛔ 本脚本只检测不改；自动 commit 工作树属红线。"
                                 "应由人工确认后提交，或明确回滚。")
    return 2


if __name__ == "__main__":
    sys.exit(main())
