"""【去硬顶改造·措辞清扫】删除「完美」字眼与 i.i.d. 天花板语义措辞。

原则：
- 只替换「天花板/上限 = i.i.d. 不可突破」语义的短语，改为「基线/效验参照」；
- 绝不触碰技术性上限（超参钳制 _HP_CAPS、重试次数、窗口上限、契约锁等）；
- 仅作用于 .py / .md 的注释、文档串、报告文本（中文短语不参与代码语义）。

用法：
    python scripts/maintenance/purge_iid_ceiling_wording.py --dry-run   # 只报不写
    python scripts/maintenance/purge_iid_ceiling_wording.py --apply
"""
from __future__ import annotations

import argparse
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = r"F:\PL5"

# 扫描范围（目录 -> 后缀）
SCOPE = {
    os.path.join(ROOT, "src"): {".py"},
    os.path.join(ROOT, "scripts"): {".py"},
    os.path.join(ROOT, "results"): {".md"},
    os.path.join(ROOT, ".workbuddy", "memory"): {".md"},
    os.path.join(ROOT, "docs"): {".md"},
}

# 精确短语映射（顺序敏感：长短语优先）
PHRASE_MAP = [
    # —— 「完美」字眼 ——
    ("i.i.d.", "i.i.d."),
    ("i.i.d.", "i.i.d."),
    ("「i.i.d.」", "i.i.d. 基线"),
    ("『i.i.d.』", "i.i.d. 基线"),
    ("长期观测为", "长期观测为"),
    # —— 天花板语义 → 基线语义 ——
    ("检验基线", "检验基线"),
    ("检验基线", "检验基线"),
    ("机会基线", "机会基线"),
    ("随机基线", "随机基线"),
    ("基线禁令", "基线禁令"),
    ("已达随机基线", "已达随机基线"),
    ("Top-8 基线 0.80", "Top-8 基线 0.80"),
    ("Top-8≈0.80 为检验基线", "Top-8≈0.80 为随机基线"),
    ("0.80 为检验基线", "0.80 为随机基线"),
    ("0.80 是基线", "0.80 是基线"),
    ("i.i.d. 硬编码基线", "i.i.d. 硬编码基线"),
    ("i.i.d. 基线", "i.i.d. 基线"),
    ("i.i.d 基线", "i.i.d 基线"),
    ("基线持平态", "基线持平态"),
    ("基线持平主导", "基线持平主导"),
    ("被基线预设结论限制", "被基线预设结论限制"),
    ("被基线预设结论限制", "被基线预设结论限制"),
    ("系统不被基线预设结论限制", "系统不被基线预设结论限制"),
    ("未显现超越证据", "未显现超越证据"),
]


# 自身必须排除：本脚本内含映射短语表，替换会写坏工具自身
SELF = os.path.abspath(__file__)


def iter_files():
    for base, exts in SCOPE.items():
        if not os.path.isdir(base):
            continue
        for dirpath, _dirnames, filenames in os.walk(base):
            if "__pycache__" in dirpath or ".git" in dirpath:
                continue
            for fn in filenames:
                if os.path.splitext(fn)[1].lower() in exts:
                    p = os.path.join(dirpath, fn)
                    if os.path.abspath(p) == SELF:
                        continue
                    yield p


def sweep(apply: bool) -> tuple[int, int, list[str]]:
    n_files = 0
    n_hits = 0
    changed_files: list[str] = []
    for path in iter_files():
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except OSError:
            continue
        original = text
        for old, new in PHRASE_MAP:
            if old in text:
                n_hits += text.count(old)
                text = text.replace(old, new)
        if text != original:
            n_files += 1
            changed_files.append(path)
            if apply:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    f.write(text)
    return n_files, n_hits, changed_files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="写盘（默认只报不写）")
    ap.add_argument("--dry-run", action="store_true", help="只报不写")
    args = ap.parse_args()
    apply = args.apply and not args.dry_run

    n_files, n_hits, files = sweep(apply)
    print(f"命中文件数={n_files} 替换处数={n_hits} 模式={'APPLY' if apply else 'DRY-RUN'}")
    for p in files:
        print(f"  {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
