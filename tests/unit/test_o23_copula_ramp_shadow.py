# -*- coding: utf-8 -*-
"""O-23 copula 退化（top8 单调斜坡）影子打点 + np.math 死代码修复 —— 定向测试。

O-23 定性（2026-09-28，代码审查 + 零假设蒙特卡洛反证）：
    Gaussian copula 在 rho≈0 时 log c(u) 对目标坐标**严格单调**（生产
    max|rho_offdiag|=0.0251，极值点 |z*|=23.8~63.0 远在 digit 域之外），
    故 top8 必为单调斜坡 [0..7]/[9..2]。纯随机 rho=0 数据喂同一生产函数的
    斜坡率实测 89%~95%，生产 150 样本 98% —— 与「rho_hat 纯估计噪声」
    不可区分，属**结构性伪信号**而非编码 bug。

本测试与 O-18 同构：**不复刻实现**。判定/度量自 2026-12-29 重构起由纯函数
`src/core/models/inference_stages.py::detect_copula_ramp` 提供（生产唯一真源），
告警/去重/计数块仍从生产文件原样切出 exec，两者组合即生产实际执行路径。
打点为纯只读，不改变任何数值。

配套修复：src/core/models/advanced_sequence.py 的 np.math.gamma/lgamma
（numpy 2.4.4 已移除 np.math -> AttributeError -> t-copula 分支静默返回 0.1）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC_PRED = ROOT / "src" / "core" / "models" / "enhanced_predictor.py"
SRC_SEQ = ROOT / "src" / "core" / "models" / "sequence" / "copula.py"

_START = "                    # === [O-23 影子观测 2026-09-28] copula 退化检测（纯只读，不改数值）==="
_END_ANCHOR = "[O-23][COPULA-RAMP] probe skipped"


def _extract_snippet() -> str:
    lines = SRC_PRED.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln == _START)
    end = next(i for i, ln in enumerate(lines) if _END_ANCHOR in ln and i > start)
    block = lines[start : end + 1]
    return "\n".join(ln[20:] if ln.startswith(" " * 20) else ln.lstrip() for ln in block)


class _FakeLogger:
    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.debugs: list[str] = []

    def warning(self, msg, *args, **kwargs):
        self.warnings.append(msg % args if args else msg)

    def debug(self, msg, *args, **kwargs):
        self.debugs.append(msg % args if args else msg)


@pytest.fixture()
def prod_state():
    sys.path.insert(0, str(ROOT))
    import src.core.models.enhanced_predictor as ep

    ep._O23_RAMP_SEEN.clear()
    ep._O23_RAMP_CNT[0] = 0
    ep._O23_RAMP_CNT[1] = 0
    return ep


def _run(pos, p_copula, ep, logger):
    ns = {
        "np": np,
        "logger": logger,
        "pos": pos,
        "p_copula": np.asarray(p_copula, dtype=float),
        "_stages": ep._stages,
        "_O23_RAMP_SEEN": ep._O23_RAMP_SEEN,
        "_O23_RAMP_CNT": ep._O23_RAMP_CNT,
    }
    exec(_extract_snippet(), ns)  # 有意执行生产源码片段，非动态求值注入
    return ns


def _desc_p():
    """p 随 digit 单调递减 -> argsort(-p) 得 [0..7]（升序斜坡）。"""
    return np.linspace(0.19, 0.01, 10)


def _asc_p():
    """p 随 digit 单调递增 -> argsort(-p) 得 [9..2]（降序斜坡）。"""
    return np.linspace(0.01, 0.19, 10)


def _peaked_p():
    """非单调（有峰）-> 不判为斜坡。"""
    p = np.linspace(0.05, 0.15, 10)
    p[3] = 0.30  # 峰值打断单调
    return p


def test_asc_ramp_emits_once_with_dir_asc(prod_state):
    log = _FakeLogger()
    p = _desc_p()
    before = np.asarray(p).copy()
    _run("wan", p, prod_state, log)
    assert np.array_equal(p, before), "打点不得修改 p_copula（纯只读）"
    assert prod_state._O23_RAMP_CNT == [1, 1]
    assert len(log.warnings) == 1
    assert "dir=asc" in log.warnings[0]
    assert "expected_steady_state=1" in log.warnings[0]


def test_desc_ramp_dir_desc(prod_state):
    log = _FakeLogger()
    _run("shi", _asc_p(), prod_state, log)
    assert len(log.warnings) == 1
    assert "dir=desc" in log.warnings[0]
    assert prod_state._O23_RAMP_CNT == [1, 1]


def test_non_monotonic_not_counted(prod_state):
    log = _FakeLogger()
    _run("bai", _peaked_p(), prod_state, log)
    assert log.warnings == []
    assert prod_state._O23_RAMP_CNT == [0, 1], "非斜坡只计 total，不计 hits"


def test_dedup_but_counter_keeps_true_rate(prod_state):
    """去重抑制 WARNING，但 hits/total 必须继续累计（否则无法复测 98% 命中率）。"""
    log = _FakeLogger()
    for _ in range(4):
        _run("wan", _desc_p(), prod_state, log)
    assert len(log.warnings) == 1, "同 pos 只告警一次（进程级去重）"
    assert prod_state._O23_RAMP_CNT == [4, 4], "影子命中率需含被抑制的计数"


def test_process_warning_cap_is_five(prod_state):
    """单进程 5 位置各跑 10 次 -> WARNING ≤5（与 O-15 叠加后单周期 ≤10，守 O-18 目标）。"""
    log = _FakeLogger()
    for _ in range(10):
        for pos in ("wan", "qian", "bai", "shi", "ge"):
            _run(pos, _desc_p(), prod_state, log)
    assert len(log.warnings) <= 5
    assert prod_state._O23_RAMP_CNT == [50, 50]


def test_probe_never_raises(prod_state):
    """任何异常只留痕，绝不阻断预测。

    注意：2026-12-29 把判定抽到 ``inference_stages.detect_copula_ramp`` 后，
    ``None`` 不再触发异常（纯函数视作非斜坡返回 None），故用无法转 float 的
    字符串来真实走到 except 分支，锁仍然是"打点块内部异常不外泄"。
    """
    log = _FakeLogger()
    ns = {
        "np": np,
        "logger": log,
        "pos": "wan",
        "p_copula": "not-a-probability-vector",  # 非法输入：float 转换必失败
        "_stages": prod_state._stages,
        "_O23_RAMP_SEEN": prod_state._O23_RAMP_SEEN,
        "_O23_RAMP_CNT": prod_state._O23_RAMP_CNT,
    }
    exec(_extract_snippet(), ns)
    assert any("probe skipped" in d for d in log.debugs)
    assert log.warnings == []


def test_np_math_removed():
    """numpy 2.4.4 已移除 np.math；t-copula 分支不得再引用。"""
    text = SRC_SEQ.read_text(encoding="utf-8")
    assert "np.math" not in text
    assert "import math" in text
    assert text.count("math.lgamma") + text.count("math.gamma") >= 6


def test_t_copula_branch_no_longer_silent():
    """修复前 np.math.gamma 抛 AttributeError -> except 静默返回 0.1（死代码）。
    修复后 t 分支必须返回真实密度而非 0.1。"""
    sys.path.insert(0, str(ROOT))
    from src.core.models.advanced_sequence import MultivariateCopula

    mc = MultivariateCopula.__new__(MultivariateCopula)
    mc.copula_type = "t"
    mc.correlation_matrix = np.eye(5) * 0.1 + 0.9 * np.eye(5)
    mc.regularization = 0.01
    mc._df = 5
    mc.n_positions = 5
    val = mc._compute_copula_density(np.full(5, 0.5))
    assert np.isfinite(val), f"t-copula 密度应为有限值，实得 {val}"
    assert val != 0.1, "仍返回静默兜底值 0.1 -> t 分支依旧是死代码"
