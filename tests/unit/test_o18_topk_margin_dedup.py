# -*- coding: utf-8 -*-
"""O-18 Top-K 边界打点进程级去重 —— 直接 exec 生产源码片段的等价性/降噪验证。

背景（recheck_2026260_20260928）：
    去重集合原先挂在实例属性 `self._o15_margin_seen` 上，而每个预测步骤都会
    重新 load 一个新的 predictor 实例 -> 集合随实例一起丢弃，进程内去重完全
    失效，实测 2026-09-27 周期 system.log 仍产生 93 条 TOPK-MARGIN（目标 ≤10）。
    修复：改为模块级状态 + 键 (pos, k)，单进程每位置最多 1 条。

本测试**不复刻实现**：thin 判定来自 2026-12-29 重构后的纯函数
`src/core/models/inference_stages.py::compute_topk_margin`（生产唯一真源），
告警/去重块仍从 `src/core/models/enhanced_predictor.py` 原样切出 exec，
两者组合即生产实际执行路径。
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "core" / "models" / "enhanced_predictor.py"
STAGES_SRC = ROOT / "src" / "core" / "models" / "inference_stages.py"
# 【2026-12-27 冻结基线】不再读运行态 data/archive/prediction_archive.json（生产快照
# 是否保留某期决定测试成败）；改为读随仓库提交的冻结基线，换机器可复现。
FROZEN = ROOT / "deliverables" / "quality_closure_20261227" / "baselines" / "o18_fused_probs.json"

_START = '                        if _o15 is not None and _o15["thin"]:'
_END_ANCHOR = "_O15_MARGIN_SUPPRESSED[0],"


def _stages():
    """懒加载纯函数模块（判定真源，2026-12-29 起从 enhanced_predictor 抽出）。"""
    sys.path.insert(0, str(ROOT))
    from src.core.models import inference_stages

    return inference_stages


def _extract_snippet() -> str:
    """从生产源码中切出去重告警块（按起始行缩进整体剥离）。"""
    lines = SRC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln == _START)
    anchor = next(i for i, ln in enumerate(lines) if _END_ANCHOR in ln and i > start)
    end = anchor
    while lines[end].strip() != ")":
        end += 1
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = lines[start : end + 1]
    return "\n".join(ln[indent:] if len(ln) > indent else ln.strip() for ln in block)


class _FakeLogger:
    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.debugs: list[str] = []

    def warning(self, msg, *args, **kwargs):
        self.warnings.append(msg % args if args else msg)

    def debug(self, msg, *args, **kwargs):
        self.debugs.append(msg % args if args else msg)


def _run(pos, fused_probs, k, seen, suppressed, logger, period=None):
    """用真实 numpy 数据跑一次生产片段（判定取自 inference_stages 纯函数）。"""
    stages = _stages()
    p_final = np.asarray(fused_probs, dtype=float)
    ns = {
        "np": np,
        "logger": logger,
        "period": period,
        "pos": pos,
        "top_k": k,
        "_stages": stages,
        "_o15": stages.compute_topk_margin(p_final, k),
        "_O15_MARGIN_SEEN": seen,
        "_O15_MARGIN_SUPPRESSED": suppressed,
    }
    exec(_extract_snippet(), ns)  # 有意执行生产源码片段，非动态求值注入
    return ns


@pytest.fixture()
def prod_globals():
    """取真实模块的进程级状态（证明走的是模块级、不是实例级）。"""
    sys.path.insert(0, str(ROOT))
    import src.core.models.enhanced_predictor as ep

    ep._O15_MARGIN_SEEN.clear()
    ep._O15_MARGIN_SUPPRESSED[0] = 0
    return ep


def _real_fused(period: str = "2026260"):
    """读取冻结基线（原读 data/archive/prediction_archive.json 的运行态快照）。"""
    baseline = json.loads(FROZEN.read_text(encoding="utf-8"))
    preds = baseline[period]
    return {p: preds[p] for p in ("wan", "qian", "bai", "shi", "ge")}


def test_source_uses_module_level_state():
    """生产源码不得再引用实例属性（那正是失效根因）。"""
    text = SRC.read_text(encoding="utf-8")
    # 只允许出现在注释（说明失效根因），不得出现任何赋值/读取形式
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert "self._o15_margin_seen" not in line, line
    assert 'getattr(self, "_o15_margin_seen"' not in text
    assert "_O15_MARGIN_SEEN" in text
    # 2026-12-29 重构后 thin 判定唯一真源在 inference_stages；生产必须调用该纯函数，
    # 否则本文件切片执行的就是"已被掏空"的旧块。
    assert "_stages.compute_topk_margin(" in text
    assert "TOPK_MARGIN_THIN" in STAGES_SRC.read_text(encoding="utf-8")


def test_module_state_exists(prod_globals):
    assert isinstance(prod_globals._O15_MARGIN_SEEN, set)
    assert prod_globals._O15_MARGIN_SUPPRESSED[0] == 0


def test_same_position_emits_only_once_across_instances(prod_globals):
    """核心回归：模拟两个不同 predictor 实例（新 namespace）调用同一位置。"""
    fused = _real_fused()["ge"]  # 2026260 ge margin=8.01e-04 < 1e-3，真实 thin 样本
    log1, log2 = _FakeLogger(), _FakeLogger()
    _run("ge", fused, 8, prod_globals._O15_MARGIN_SEEN, prod_globals._O15_MARGIN_SUPPRESSED, log1)
    _run("ge", fused, 8, prod_globals._O15_MARGIN_SEEN, prod_globals._O15_MARGIN_SUPPRESSED, log2)
    assert len(log1.warnings) == 1, "首次触发应告警"
    assert len(log2.warnings) == 0, "换实例后同位置不得重复告警（旧实现的失效点）"
    assert prod_globals._O15_MARGIN_SUPPRESSED[0] == 1


def test_upper_bound_five_per_process(prod_globals):
    """单进程五位置各跑 20 次 -> 告警数 ≤5（目标 ≤10）。"""
    fused = _real_fused()
    logger = _FakeLogger()
    for _ in range(20):
        for pos in ("wan", "qian", "bai", "shi", "ge"):
            _run(pos, fused[pos], 8, prod_globals._O15_MARGIN_SEEN,
                 prod_globals._O15_MARGIN_SUPPRESSED, logger)
    thin_positions = sum(
        1
        for pos in ("wan", "qian", "bai", "shi", "ge")
        if np.sort(np.asarray(fused[pos], dtype=float))[::-1][7]
        - np.sort(np.asarray(fused[pos], dtype=float))[::-1][8]
        < 1e-3
    )
    assert len(logger.warnings) == thin_positions
    assert len(logger.warnings) <= 5


def test_healthy_margin_never_warns(prod_globals):
    """2026261 五位置 margin 均 ≥1.5e-3（健康），不得产生任何告警。"""
    fused = _real_fused("2026261")
    logger = _FakeLogger()
    for pos in ("wan", "qian", "bai", "shi", "ge"):
        _run(pos, fused[pos], 8, prod_globals._O15_MARGIN_SEEN,
             prod_globals._O15_MARGIN_SUPPRESSED, logger)
    assert len(logger.warnings) == 0


def test_capacity_guard(prod_globals):
    """容量护栏：seen 超过 512 会被清空，不无界增长。"""
    prod_globals._O15_MARGIN_SEEN.update(range(600))
    fused = _real_fused()["ge"]
    logger = _FakeLogger()
    _run("ge", fused, 8, prod_globals._O15_MARGIN_SEEN, prod_globals._O15_MARGIN_SUPPRESSED, logger)
    assert len(prod_globals._O15_MARGIN_SEEN) == 1


def _noop():  # pragma: no cover - 保持模块结构清晰
    return io.StringIO()
