"""模型进化纪律 · 可执行守门（CI 可跑，也可单独跑）。

背景：2026-11-03 客户要求「把今早的优化方案做成往后的模型进化纪律，避免又重走老路」。
纪律若只写进文档，一定会被下一次"看起来合理"的推理覆盖，所以此处做成**可执行检查**：
每次跑 pytest 都会连带检查，违反即失败。

纪律分两类检查：
  A. 表述层：禁止把「无信息基线」写成「上限/目标/不可能超越」（会诱导停止优化）
  B. 结构层：关键机制必须存在（否则优化会悄悄退化回老路）

用法：
    python scripts/check_evolution_discipline.py          # 人读输出，违规时 exit 1
    python scripts/check_evolution_discipline.py --quiet  # 只返回码，供 pytest 调用
"""
from __future__ import annotations

import sys
from pathlib import Path

# 【跨平台 2026-12-20】原实现写死 Path(r"F:\PL5")：在 Linux/CI/云端副本上
# ROOT 不存在 ⇒ check_wording() 扫不到任何文件（假绿），check_structure() 则把
# 所有规则判成 file missing（6 条假红），纪律门在非 Windows 环境完全失效。
# 改为按本文件位置反推仓库根（scripts/<this> → parents[1]），Windows 下等价于 F:\PL5。
ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------- A. 表述层
# (违禁短语, 为什么禁, 正确表述)
FORBIDDEN = [
    ("不可能更好", "以分布假设判定「不可达」，会直接终止优化", "「当前窗口未检出」+ 说明功效"),
    ("无法超越", "把无信息基线当成能力上限", "「参照线」/「未检出」"),
    ("无需优化", "以已达基线为由停止优化", "「已达基线 ≠ 已到顶」"),
    ("不必优化", "同上", "「已达基线 ≠ 已到顶」"),
    ("i.i.d.上限", "应表述为无信息参照", "「无信息参照」"),
    ("i.i.d. 上限", "同上", "「无信息参照」"),
    ("i.i.d. 天花板", "「天花板」暗示不可突破", "「参照线」/「覆盖基线」"),
    ("i.i.d.天花板", "同上", "「参照线」/「覆盖基线」"),
    ("确认无可用边缘", "未检出 ≠ 不存在（功效问题 ≠ 本体结论）", "「当前窗口未检出边缘」"),
    ("数学上限", "0.80 是零假设参照，不是数学上限", "「零假设参照」"),
]

# 出现这些词的行视为「正在说明纪律本身」或「已在纠正/否定用法」，不算违规
ALLOW_CTX = [
    "参照", "非上限", "非禁令", "禁止", "不得", "零假设", "违反",
    "应为", "已改", "旧表述", "客户决策", "纪律",
    "废弃", "不再是", "不是", "≠", "高于",
]

SCAN_DIRS = [ROOT / "src", ROOT / "scripts", ROOT / "monitor"]
SCAN_EXTS = {".py", ".md"}
SKIP_PARTS = {"__pycache__", "_archive", "backups", ".git", ".tmp"}

# 已知豁免（附理由，新增须写明确原因）
EXEMPT_FILES = {
    # 本检查器自身必然包含违禁短语
    "scripts/check_evolution_discipline.py",
    # 专门的措辞清理工具
    "scripts/maintenance/purge_iid_ceiling_wording.py",
    # 历史审计报告：记录当时状态，不构成现行纪律
    "docs/audit/",
}

# ---------------------------------------------------------------- B. 结构层
# (文件, 必须含有的片段, 缺失意味着什么)
STRUCTURE_RULES = [
    (
        "src/core/models/enhanced_predictor.py",
        'os.environ.get("PL5_FUSION_MODE"',
        "融合口径必须可开关回退，否则改动无法回滚",
    ),
    (
        "src/core/models/enhanced_predictor.py",
        "p_final_source",
        "融合口径必须落盘留痕，否则无法判断用的是哪套",
    ),
    (
        "scripts/param_bank.py",
        "outperform_baseline",
        "参数库验收必须与同期基线比较，不得用「无明显缺陷」当通过",
    ),
    (
        "scripts/param_bank.py",
        "_baseline_hits",
        "验收必须真的算出基线，不能只是名义上有对照",
    ),
    (
        "scripts/signal_pool.py",
        "judged_as_noise",
        "信号池必须显式记录不判噪声（客户 2026-11-03 决策）",
    ),
    (
        "src/core/feedback_learning.py",
        "BASELINE_TOP8",
        "基线变量不得命名为 TARGET（会诱导「到基线即达标」）",
    ),
]


def _iter_files():
    for d in SCAN_DIRS:
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if not p.is_file() or p.suffix not in SCAN_EXTS:
                continue
            if any(part in SKIP_PARTS for part in p.parts):
                continue
            rel = str(p.relative_to(ROOT)).replace("\\", "/")
            if any(rel.startswith(e) for e in EXEMPT_FILES):
                continue
            yield p, rel


def line_violates(line: str) -> list[tuple[str, str, str]]:
    """返回该行命中的 (短语, 原因, 改法)；空列表 = 合规。供扫描与单测共用。"""
    out: list[tuple[str, str, str]] = []
    for phrase, why, fix in FORBIDDEN:
        if phrase in line and not any(a in line for a in ALLOW_CTX):
            out.append((phrase, why, fix))
    return out


def check_wording() -> list[dict]:
    """扫表述层违规。只报「命中违禁短语且该行没有纪律/纠正语境」的行。"""
    bad: list[dict] = []
    for p, rel in _iter_files():
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            continue
        for i, line in enumerate(lines, start=1):
            hits = line_violates(line)
            if not hits:
                continue
            for phrase, why, fix in hits:
                bad.append(
                    {
                        "kind": "wording",
                        "file": rel,
                        "line": i,
                        "phrase": phrase,
                        "why": why,
                        "fix": fix,
                        "text": line.strip()[:140],
                    }
                )
    return bad


def check_structure() -> list[dict]:
    """扫结构层：关键机制片段必须存在。"""
    bad: list[dict] = []
    for rel, need, why in STRUCTURE_RULES:
        p = ROOT / rel
        if not p.exists():
            bad.append({"kind": "structure", "file": rel, "line": 0,
                        "phrase": "(file missing)", "why": why, "fix": "恢复该文件", "text": ""})
            continue
        try:
            s = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if need not in s:
            bad.append({"kind": "structure", "file": rel, "line": 0,
                        "phrase": need, "why": why, "fix": "恢复该机制或同步更新规则", "text": ""})
    return bad


def run() -> list[dict]:
    return check_wording() + check_structure()


def main() -> int:
    quiet = "--quiet" in sys.argv
    bad = run()
    if not bad:
        if not quiet:
            print("[discipline] ✅ 未发现违规（表述层 %d 条规则 / 结构层 %d 条规则已生效）"
                  % (len(FORBIDDEN), len(STRUCTURE_RULES)))
        return 0
    if not quiet:
        print("[discipline] ❌ 发现 %d 处违规：" % len(bad))
        for b in bad:
            if b["kind"] == "wording":
                print("  %s:%d  「%s」" % (b["file"], b["line"], b["phrase"]))
                print("      为什么禁: %s" % b["why"])
                print("      应改为  : %s" % b["fix"])
                print("      原文    : %s" % b["text"])
            else:
                print("  %s  缺少「%s」" % (b["file"], b["phrase"]))
                print("      风险: %s" % b["why"])
    return 1


if __name__ == "__main__":
    sys.exit(main())
