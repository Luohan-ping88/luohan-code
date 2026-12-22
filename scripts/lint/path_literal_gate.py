#!/usr/bin/env python3
"""盘符字面量门（``F:/PL5``、``F:\\PL5`` 之类）—— 阻止跨平台硬编码回潮。

背景（P2-3）：上一轮把**测试侧**的 ``F:/PL5`` 硬编码清了（Linux CI 必 FileNotFound），
但 ``src/`` 与 ``monitor/`` 里仍有约 190 处历史遗留（Windows 计划任务专用路径）。
一次性全清风险太大（生产就在 Windows 上跑），故用**棘轮**：

* 基线 ``path_literal_baseline.json`` 记录每个文件的出现次数（已登记的历史债）；
* ``--check``：任何文件**增多**、或**新文件**出现盘符字面量 ⇒ 失败；
* 减少不需要改基线（门只挡新增，允许自然下降）。

发现口径：正则 ``[A-Za-z]:[\\\\/]PL5``（大小写不敏感），扫描 ``src/`` ``tests/``
``monitor/`` ``scripts/`` 下 ``*.py``（跳过 ``_archive`` 与 ``__pycache__``）。

用法：
    python scripts/lint/path_literal_gate.py --check
    python scripts/lint/path_literal_gate.py --snapshot
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "scripts" / "lint" / "path_literal_baseline.json"
SCAN_DIRS = ("src", "tests", "monitor", "scripts")
SKIP_PARTS = {"__pycache__", "_archive", ".venv", "venv"}
# 本门自己的用例必须以真实盘符字面量作为「夹具输入」（它测的是"能不能抓到"），
# 否则用例无法构造违规样本。除此之外没有第二个豁免——新增豁免必须有同等理由。
SKIP_FILES = {"tests/unit/test_path_literal_gate.py"}
PATTERN = re.compile(r"[A-Za-z]:[\\/]+PL5", re.IGNORECASE)


def _files() -> list[Path]:
    out: list[Path] = []
    for d in SCAN_DIRS:
        base = ROOT / d
        if base.is_dir():
            out.extend(
                p
                for p in base.rglob("*.py")
                if not (set(p.parts) & SKIP_PARTS)
                and str(p.relative_to(ROOT)).replace("\\", "/") not in SKIP_FILES
            )
    return sorted(out)


def scan() -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in _files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        n = len(PATTERN.findall(text))
        if n:
            counts[str(path.relative_to(ROOT)).replace("\\", "/")] = n
    return counts


def snapshot() -> int:
    counts = scan()
    BASELINE.write_text(json.dumps(counts, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    total = sum(counts.values())
    print(f"[path_literal_gate] snapshot -> {BASELINE.relative_to(ROOT)} "
          f"({len(counts)} 文件 / {total} 处)")
    return 0


def check() -> int:
    if not BASELINE.exists():
        print(f"[path_literal_gate] FAIL 基线缺失: {BASELINE.relative_to(ROOT)}（先 --snapshot）")
        return 1
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    cur = scan()
    violations: list[str] = []
    for rel, n in sorted(cur.items()):
        prev = int(base.get(rel, 0))
        if n > prev:
            kind = "新增文件" if rel not in base else f"基线 {prev}"
            violations.append(f"{rel}: {n} 处（{kind}）")
    total_cur = sum(cur.values())
    total_base = sum(int(v) for v in base.values())
    print(f"[path_literal_gate] 当前 {len(cur)} 文件 / {total_cur} 处；"
          f"基线 {len(base)} 文件 / {total_base} 处")
    if violations:
        print("\n[path_literal_gate] BLOCK: 盘符字面量新增（破坏 Linux/云端可移植性）：")
        for v in violations:
            print(f"  - {v}")
        print("  修复：改用仓库根相对路径（Path(__file__).resolve().parents[n]）"
              "或 WORKSPACE_ROOT 环境变量。")
        return 1
    print("[path_literal_gate] PASS（无新增盘符字面量）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="盘符字面量棘轮门")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--snapshot", action="store_true")
    args = ap.parse_args()
    if args.snapshot:
        return snapshot()
    if args.check:
        return check()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
