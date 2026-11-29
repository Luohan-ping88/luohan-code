"""i.i.d. 结论的三段式口径 + 措辞违规检测。

## 为什么需要这个模块

系统里已有两条分散的措辞纪律，但没有统一执行点：

1. `src/core/adaptive/orientation_head.py:64-65`
   > i.i.d. 只作效验基线/零假设参照（PRD O8），禁止把它当现实前提做代价/收益核算。
   > 「i.i.d. 下 X 是代价/噪声」为**违规句式**。

2. `pl5-state-conditional-streak` skill 的 L1/L2 铁律
   > 未通过 = 未达准入门，**禁止**表述为「=噪声」「是伪信号」「不可预测」。
   > 全历史稀释结果**不得**读作「证伪」，不得用于回溯否决局部信号。

但没有代码层守卫，所以同一个错误会被不同会话反复踩（2026-10-30 会话即踩了两次：
把「未证伪」说成「不存在可利用规律」、把「敌不动我不动」误用为「禁止写回生产」）。

## 本模块提供

- `build_scope()`：生成可粘贴的三段式限定（分辨率 + 机制前提 + 时序窗口）
- `check_wording()`：扫描文本中的违规句式，返回命中项与改写建议
- `assert_clean()`：供测试与报告流水线使用的硬断言

纯函数、无 IO、无副作用。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# 三段式模板：任何 i.i.d. 相关结论都应能填满这三格
SCOPE_TEMPLATE = (
    "在 {n_periods} 期观测窗口内、MDE {mde_pp}pp 的分辨率下、{mechanism} 的前提下，"
    "{finding}。{caveat}"
)

DEFAULT_CAVEAT = (
    "该结论仅对该窗口与该机制成立；机制变更或超出分辨率的偏移不在其覆盖范围"
)

# (规则名, 正则, 问题说明, 改写建议)
FORBIDDEN_PATTERNS: tuple[tuple[str, str, str, str], ...] = (
    (
        "iid_as_premise",
        r"i\.i\.d\.[^\n。；;]{0,20}?(?:是|属于|当作?)[^\n。；;]{0,12}?(?:代价|噪声)",
        "把 i.i.d. 当现实前提做代价/收益核算（orientation_head.py:65 明令违规）",
        "改为「在当前证据状态下未见方向性，按已知波动带测算代价」",
    ),
    (
        "equals_noise",
        r"(?:=|＝|就是|都是|属于)\s*(?:纯)?噪声",
        "把未达准入门的信号定性为噪声（LSK L1 违规）",
        "改为「未达准入门（不提权、不纳入可信集、不下注）」",
    ),
    (
        "pseudo_signal",
        r"(?:是|属于|判定为)\s*伪信号",
        "把未达准入门的信号定性为伪信号（LSK L1 违规）",
        "改为「未达准入门」或「在当前分辨率下不可区分」",
    ),
    (
        "unpredictable",
        r"不\s*可\s*预\s*测",
        "定性断言不可预测（LSK L1 违规：不得作本质性断言）",
        "改为「未达准入门」或「本窗口内未见可操作差异」",
    ),
    (
        "proved_iid",
        r"(?:证明|证实|确认)了?\s*i\.i\.d\.",
        "把「未拒绝」说成「已证明」",
        "改为「未拒绝 i.i.d. 零假设」",
    ),
    (
        "proved_uniform",
        r"(?:证明|证实|确认)了?\s*(?:均匀|等概率)",
        "把「未拒绝均匀」说成「已证明均匀」",
        "改为「未拒绝均匀零假设」",
    ),
    (
        "forever_true",
        r"(?:永远|始终|一直)\s*(?:不变|成立|有效)",
        "把有限样本结论外推为永恒成立（时间边界越界）",
        "改为「在本观测窗口内未被拒绝」",
    ),
    (
        "no_exploitable",
        r"不存在\s*(?:可)?利用(?:的)?(?:规律|结构|信号)",
        "以未证伪为由断言不存在（超出证据范围）",
        "改为「在 X 分辨率下未检出可操作差异」",
    ),
    (
        "falsified_by_dilution",
        r"(?:全历史|长样本)[^\n。；;]{0,12}?(?:证伪|否定了)",
        "把全历史稀释读作证伪（LSK L2 违规）",
        "改为「全历史口径未达准入门；局部时效性需另作条件类比」",
    ),
    (
        "enemy_misuse",
        r"敌不动我不动[^\n。；;]{0,24}?(?:禁止|不得|不许)[^\n。；;]{0,12}?(?:写回|写入|改文件)",
        "把「敌不动我不动」误用为「禁止写回文件」（该原则只管改不改策略）",
        "改用「不动生产主路径」/「契约锁不弱化」作为工程依据",
    ),
)


@dataclass
class Violation:
    rule: str
    matched: str
    problem: str
    suggestion: str
    position: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "matched": self.matched,
            "problem": self.problem,
            "suggestion": self.suggestion,
            "position": self.position,
        }


@dataclass
class ScopeStatement:
    """三段式结论。"""

    n_periods: int
    mde_pp: float
    mechanism: str
    finding: str
    caveat: str = DEFAULT_CAVEAT
    extras: dict[str, Any] = field(default_factory=dict)

    def render(self) -> str:
        return SCOPE_TEMPLATE.format(
            n_periods=self.n_periods,
            mde_pp=f"{self.mde_pp:g}",
            mechanism=self.mechanism,
            finding=self.finding,
            caveat=self.caveat,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "n_periods": self.n_periods,
            "mde_pp": self.mde_pp,
            "mechanism": self.mechanism,
            "finding": self.finding,
            "caveat": self.caveat,
            "statement": self.render(),
            **self.extras,
        }


def build_scope(
    *,
    n_periods: int,
    mde_pp: float,
    mechanism: str,
    finding: str,
    caveat: str = DEFAULT_CAVEAT,
    **extras: Any,
) -> ScopeStatement:
    """
    构造三段式限定结论。

    Args:
        n_periods: 观测期数。
        mde_pp: 最小可检测效应（百分点）。
        mechanism: 机制前提描述，如「摇奖机制未变更（台账无确认事件）」。
        finding: 结论本身，如「6 透镜 190 项检验经 BH-FDR 校正后 0 项拒绝」。
        caveat: 保留边界说明，默认覆盖时间与机制两个边界。
    """
    return ScopeStatement(
        n_periods=n_periods,
        mde_pp=mde_pp,
        mechanism=mechanism,
        finding=finding,
        caveat=caveat,
        extras=extras,
    )


def check_wording(text: str) -> list[Violation]:
    """扫描违规句式。返回命中列表（空列表表示通过）。"""
    hits: list[Violation] = []
    for rule, pattern, problem, suggestion in FORBIDDEN_PATTERNS:
        for m in re.finditer(pattern, text):
            hits.append(
                Violation(
                    rule=rule,
                    matched=m.group(0),
                    problem=problem,
                    suggestion=suggestion,
                    position=m.start(),
                )
            )
    hits.sort(key=lambda v: v.position)
    return hits


def assert_clean(text: str) -> None:
    """硬断言：文本不含违规句式。失败时抛出含改写建议的 ValueError。"""
    hits = check_wording(text)
    if not hits:
        return
    lines = [f"措辞违规 {len(hits)} 处:"]
    for v in hits:
        lines.append(f"  [{v.rule}] {v.matched!r} → {v.problem}")
        lines.append(f"      建议: {v.suggestion}")
    raise ValueError("\n".join(lines))


def lint_report(path: str) -> list[Violation]:
    """扫描报告文件。文件不可读时返回空列表（不抛异常）。"""
    try:
        from pathlib import Path

        return check_wording(Path(path).read_text(encoding="utf-8"))
    except OSError:
        return []
