"""工作目录边界护栏：AI 自动化只允许在云端仓库内提交。

背景
----
本地 F:\\PL5 由客户把控，云端 F:\\cloud\\luohan-code 由 AI 全权自主迭代。
两者刻意隔离，互不同步。护栏只做一件事：在提交前确认
「当前仓库根 == 云端仓库根」，且暂存区里没有任何路径逃逸到仓库外。

只校验仓库根与暂存路径，不读取本地项目内容，也不依赖本地工作区状态。
退出码：0 = 通过，1 = 越界（提交应被拒绝）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

EXPECTED_ROOT = Path(__file__).resolve().parents[2]
# 仅用于字符串比对，不访问该目录
FORBIDDEN_PREFIX = "f:\\pl5"


def _git(root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def staged_paths(root: Path) -> list[str]:
    """返回暂存区文件名列表（-z 分隔，避免中文/空格路径被转义）。"""
    out = _git(root, "diff", "--cached", "--name-only", "-z")
    if not out:
        return []
    return [name for name in out.split("\0") if name]


def check(root: Path, staged: list[str]) -> list[str]:
    """返回越界错误列表；空列表表示通过。"""
    root = root.resolve()
    errors: list[str] = []

    if root != EXPECTED_ROOT.resolve():
        errors.append(f"wrong_root: {root} != {EXPECTED_ROOT.resolve()}")

    top = _git(root, "rev-parse", "--show-toplevel")
    if not top:
        errors.append("not_a_git_repo")
    elif Path(top.strip()).resolve() != root:
        errors.append(f"nested_repo: toplevel={top.strip()}")

    for name in staged:
        path = Path(name)
        resolved = (path if path.is_absolute() else root / path).resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            errors.append(f"outside_root: {name}")
        # 原始暂存名与解析后路径都要查：POSIX 上 "F:\PL5\..." 会被 resolve 成
        # 项目内的相对路径，只看 resolved 会漏判本地工作区路径混入提交。
        _raw_norm = name.replace("/", "\\").lower()
        if _raw_norm.startswith(FORBIDDEN_PREFIX) or str(resolved).lower().startswith(
            FORBIDDEN_PREFIX
        ):
            errors.append(f"local_workspace: {name}")

    return errors


def main() -> int:
    root = Path.cwd()
    staged = staged_paths(root)
    errors = check(root, staged)
    result = {
        "ok": not errors,
        "root": str(root),
        "expected_root": str(EXPECTED_ROOT.resolve()),
        "staged_count": len(staged),
        "errors": errors,
    }
    print(json.dumps(result, ensure_ascii=False))
    if errors:
        print(
            "[boundary] 提交被拒绝：当前不在云端仓库边界内，请 cd 到 "
            f"{EXPECTED_ROOT} 后重试。",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
