"""运行态回滚护栏：阻止 ``git restore --worktree -- data models`` 抹掉日循环更新。

2026-12-05 实证（第十九/二十轮）：迭代收尾执行 ``git restore --worktree -- data models``
后，``data/raw/pl5_history.txt`` 从 7798 行回退到 7794 行（mtime 与 restore 同一秒
08:24:53），归档 ``prediction_archive.json`` 从含 2026320+ 预测回退到 245 期
（2026319）。日循环当天运行态被永久抹除，长期跟踪出现无法补回的缺口。

根因：``.gitignore`` 的 ``/data/`` 与 ``/models/*`` 仅对**未跟踪**文件生效；初始快照
提交 ``0c2e7ab`` 把 data/models 下若干文件纳入了 git 跟踪，因此 ``git restore`` 会
把它们回滚到 HEAD。

用法（提交前，且**禁止**再执行裸 restore）::

    python scripts/lint/runtime_restore_guard.py --check

退出码：0=安全；1=有被跟踪运行态文件的未提交改动（此时禁止 restore，改为只按显式
路径 ``git add``）；2=git 调用失败。
"""

from __future__ import annotations

import argparse
import subprocess
import sys

# 运行态目录前缀：其中的"被跟踪"文件若被 restore，会丢失日循环当天写入的更新
RUNTIME_PREFIXES = ("data/", "models/", "logs/", "deliverables/")


def classify_restore_risk(porcelain_lines):
    """从 ``git status --porcelain`` 行中挑出被跟踪运行态文件的改动。

    Args:
        porcelain_lines: git status --porcelain 的逐行输出。

    Returns:
        [(status, path), ...]；``??`` 未跟踪文件不参与（restore 不影响它们）。
    """
    risky = []
    for raw in porcelain_lines:
        line = raw.rstrip("\n")
        if len(line) < 4:
            continue
        status = line[:2]
        path = line[3:].strip()
        if status.strip() in ("", "??"):
            continue
        # 重命名行形如 "R  old -> new"，取新路径
        path = path.split(" -> ")[-1].strip().strip('"')
        if any(path.startswith(p) for p in RUNTIME_PREFIXES):
            risky.append((status, path))
    return risky


def _git_status_porcelain(cwd=None):
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "git status 失败")
    return proc.stdout.splitlines()


def main(argv=None):
    ap = argparse.ArgumentParser(description="运行态回滚护栏（P0-6）")
    ap.add_argument("--check", action="store_true", help="检测被跟踪运行态文件的未提交改动")
    ap.add_argument("--cwd", default=None, help="仓库根目录（默认当前目录）")
    args = ap.parse_args(argv)

    try:
        risky = classify_restore_risk(_git_status_porcelain(args.cwd))
    except Exception as e:  # 环境/权限问题不误判为安全
        print(f"[guard] git 调用失败：{e}")
        return 2

    if not risky:
        print("[guard] PASS：无被跟踪运行态文件的未提交改动")
        return 0

    print(f"[guard] RISK：{len(risky)} 个被跟踪运行态文件有未提交改动")
    print("        禁止执行 `git restore --worktree -- data models logs`（会抹掉日循环运行态）")
    print("        改为：只按显式路径 git add，运行态文件保持工作树现状。")
    for status, path in risky[:30]:
        print(f"        {status!r:6s} {path}")
    if len(risky) > 30:
        print(f"        … 其余 {len(risky) - 30} 个省略")
    return 1


if __name__ == "__main__":
    sys.exit(main())
