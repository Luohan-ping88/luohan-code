"""回归锁：覆盖门（``coverage_guard``）的**语义**与**纯度**。

为什么要锁这把门
----------------
Top-8 覆盖率 = 384/505 = 0.7604（真实盘前预测，2026191–2026296），比等概率
基线 0.80 低 3.96pp。这是**噪声还是亏空**？i.i.d. 下命中数严格服从
Binomial(n, 0.80)，检出 4pp 真实亏空需要 ≈785 期 —— 而 505 期不够。
因此最危险的失效模式**不是**漏报，而是把这 4pp 噪声**误报成机制性缺陷**，
进而诱发"改模型/改权重"的连锁动作（那是本仓库最贵的犯错方式）。

本文件锁住四件事：

1. **数值口径**：``n_required_to_detect`` 三档（4/2/1pp）= 785 / 3140 / 12558；
2. **三值语义**：真实数据 384/505 必须判 ``INSUFFICIENT_EVIDENCE``；
   把同一 76% 比率放大到 n=10000 才允许 ``DEFICIT_CONFIRMED``
   （样本够了才敢判 —— 反向注入，证明"不是永远判证据不足"的假门）；
3. **边界安全**：``n == 0`` 不抛异常、``delta_pp <= 0`` 抛 ValueError；
4. **纯度锁**：本模块 import 根只允许 ``{__future__, math}``，无 ``open(``、
   无模块级 logger —— 保证它永远只能**测量**，不可能写生产权重。

⛔ 本文件只读源码与纯函数：不触碰生产数据、不写任何文件（O-8 生产零写入）。
"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from src.core.evaluation import coverage_guard as cg
from src.core.evaluation.coverage_guard import (
    ALPHA,
    P0,
    POWER,
    VERDICT_BASELINE,
    VERDICT_DEFICIT,
    VERDICT_INSUFFICIENT,
    _z,
    explain,
    guard_verdict,
    n_required_to_detect,
    sprt_binomial,
)

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "src" / "core" / "evaluation" / "coverage_guard.py"

#: 允许的 import 根（纯度锁）
ALLOWED_IMPORT_ROOTS = {"__future__", "math"}
#: 出现即视为违反纯度的调用名（内置 I/O 与动态执行入口）
FORBIDDEN_CALL_NAMES = {"open", "input", "exec", "eval", "compile", "__import__", "print"}


def _tree() -> ast.Module:
    assert MODULE_PATH.exists(), f"被测模块不存在：{MODULE_PATH}"
    return ast.parse(MODULE_PATH.read_text(encoding="utf-8"), filename=str(MODULE_PATH))


def _import_roots(tree: ast.Module) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # 相对导入：本包内，允许（当前没有）
                continue
            if node.module:
                roots.add(node.module.split(".")[0])
    return roots


# ============================================================ 1. 公开常量口径


def test_public_constants_are_frozen() -> None:
    """常数是三值判定的语义载体，任何漂移都必须显式改在这里。"""
    assert P0 == 0.80
    assert ALPHA == 0.05
    assert POWER == 0.80
    assert VERDICT_INSUFFICIENT == "INSUFFICIENT_EVIDENCE"
    assert VERDICT_DEFICIT == "DEFICIT_CONFIRMED"
    assert VERDICT_BASELINE == "CONSISTENT_WITH_BASELINE"


# ============================================================ 2. 样本量口径


@pytest.mark.parametrize(
    ("delta_pp", "expected"),
    [(4.0, 785), (2.0, 3140), (1.0, 12558)],
)
def test_n_required_to_detect_reference_values(delta_pp: float, expected: int) -> None:
    """4/2/1pp 三档的验收数值（解析值 784.888 / 3139.552 / 12558.208）。"""
    assert n_required_to_detect(delta_pp) == expected


def test_n_required_to_detect_is_monotonically_decreasing_in_delta() -> None:
    """要检出的亏空越小，所需样本量越大（防止公式符号写反）。"""
    assert n_required_to_detect(8.0) < n_required_to_detect(4.0)
    assert n_required_to_detect(4.0) < n_required_to_detect(2.0)
    assert n_required_to_detect(2.0) < n_required_to_detect(1.0)


@pytest.mark.parametrize("delta_pp", [0.0, -1.0, -4.0])
def test_n_required_to_detect_rejects_nonpositive_delta(delta_pp: float) -> None:
    """⛔ delta_pp <= 0 时样本量发散，必须抛 ValueError 而不是返回 inf/0。"""
    with pytest.raises(ValueError):
        n_required_to_detect(delta_pp)


# ============================================================ 3. z 分位数精度


def test_z_matches_reference_quantiles() -> None:
    """纯度锁禁用 statistics，故用 math.erfc 二分求逆 —— 必须逐位可比。"""
    assert _z(0.975) == pytest.approx(1.959964, abs=1e-6)
    assert _z(0.80) == pytest.approx(0.841621, abs=1e-6)
    assert _z(0.50) == pytest.approx(0.0, abs=1e-12)
    assert _z(0.05) == pytest.approx(-1.644854, abs=1e-6)


@pytest.mark.parametrize("p", [0.0, 1.0, -0.1, 1.5])
def test_z_rejects_out_of_range(p: float) -> None:
    with pytest.raises(ValueError):
        _z(p)


# ============================================================ 4. SPRT 边界


def test_sprt_empty_sample_does_not_raise() -> None:
    """n == 0（对账脚本可能遇到 0 期）必须安全返回「继续观测」。"""
    out = sprt_binomial(0, 0)
    assert out["decision"] == "CONTINUE"
    assert out["llr"] == 0.0


def test_sprt_boundaries_and_llr_match_formula() -> None:
    """上下界与 LLR 必须严格等于 Wald 公式，不能有隐藏的连续性修正。"""
    out = sprt_binomial(7600, 10000)
    assert out["boundary_upper"] == pytest.approx(math.log(0.80 / 0.05))
    assert out["boundary_lower"] == pytest.approx(math.log(0.20 / 0.95))
    expected_llr = 7600 * math.log(0.76 / 0.80) + 2400 * math.log(0.24 / 0.20)
    assert out["llr"] == pytest.approx(expected_llr)
    assert out["decision"] == "DEFICIT"


def test_sprt_at_truth_p0_does_not_cross_upper_bound() -> None:
    """恰好 80% 的数据不得越过亏空上界（防"默认判缺陷"的假门）。"""
    out = sprt_binomial(4000, 5000)
    assert out["llr"] < out["boundary_upper"]
    assert out["decision"] == "BASELINE"


# ============================================================ 5. 三值语义（核心）


def test_real_101_period_data_is_insufficient() -> None:
    """⛔ 本次真实数据 384/505：必须判「证据不足」，不得判成缺陷。

    这是整个模块存在的理由：101 期检出 4pp 真实亏空需要 ≈785 期。
    """
    out = guard_verdict(384, 505)
    assert out["verdict"] == VERDICT_INSUFFICIENT
    assert out["n"] == 505
    assert out["n_required"] == 785
    assert out["observed_rate"] == pytest.approx(0.760396, abs=1e-6)
    assert out["diff_pp"] == pytest.approx(-3.96, abs=0.01)


def test_real_101_period_data_note_is_readable() -> None:
    """note 必须是人能直接读的中文结论（含所需期数与缺口倍数）。"""
    note = guard_verdict(384, 505)["note"]
    assert "505" in note and "785" in note
    assert "证据不足" in note
    assert "1.55" in note  # 785 / 505 = 1.554


def test_same_rate_at_10000_is_deficit() -> None:
    """反向注入：同一 76% 比率，样本放大到 10000 才允许判「亏空确认」。"""
    out = guard_verdict(7600, 10000)
    assert out["n_required"] == 785
    assert out["verdict"] == VERDICT_DEFICIT
    assert out["sprt_decision"] == "DEFICIT"
    assert out["llr"] > out["boundary_upper"]


def test_baseline_rate_at_5000_periods_is_consistent() -> None:
    """样本够且恰为 80%：必须判「与基线一致」，而不是含糊的"没问题"。"""
    out = guard_verdict(4000, 5000)
    assert out["n"] >= out["n_required"]
    assert out["verdict"] == VERDICT_BASELINE
    assert out["sprt_decision"] == "BASELINE"


def test_insufficient_overrides_sprt_deficit() -> None:
    """⛔ 语义核心：n < n_required 时，即使 SPRT 已越上界也必须判「证据不足」。

    60/100（60%）会让 SPRT 立刻越过上界，但 100 期远不够 785 期 ——
    这种"小样本越界"正是必须被压住的那类误报。
    """
    sprt = sprt_binomial(60, 100)
    assert sprt["decision"] == "DEFICIT"  # SPRT 本身确实越界了

    out = guard_verdict(60, 100)
    assert out["sprt_decision"] == "DEFICIT"  # 如实记录 SPRT 的看法
    assert out["verdict"] == VERDICT_INSUFFICIENT  # 但判定仍是证据不足
    assert "证据不足" in out["note"]


def test_zero_sample_is_safe_and_insufficient() -> None:
    """0 期（可能发生在归档为空/全部被筛掉时）不得抛异常、不得判缺陷。"""
    out = guard_verdict(0, 0)
    assert out["verdict"] == VERDICT_INSUFFICIENT
    assert out["observed_rate"] == 0.0
    assert out["shortfall_ratio"] is None
    assert out["llr"] == 0.0


def test_guard_result_carries_all_documented_keys() -> None:
    """CLI 与 --json 消费这些键，缺一个都会让对账输出静默变空。"""
    out = guard_verdict(384, 505)
    for key in (
        "verdict",
        "observed_rate",
        "expected_rate",
        "diff_pp",
        "n",
        "n_required",
        "shortfall_ratio",
        "llr",
        "boundary_upper",
        "boundary_lower",
        "sprt_decision",
        "note",
    ):
        assert key in out, f"缺少键：{key}"
    assert out["shortfall_ratio"] == pytest.approx(785 / 505)


def test_guard_rejects_impossible_counts() -> None:
    """hits 超过 n、或 n 为负，属调用方 bug，必须立刻抛错而不是静默夹取。"""
    with pytest.raises(ValueError):
        guard_verdict(506, 505)
    with pytest.raises(ValueError):
        guard_verdict(0, -1)


def test_explain_is_single_line_with_verdict() -> None:
    """CLI 直接 print(explain(...))，必须是单行且首字段即判定值。"""
    line = explain(guard_verdict(384, 505))
    assert "\n" not in line
    assert line.count(VERDICT_INSUFFICIENT) == 1
    assert "0.7604" in line and "0.8000" in line


def test_explain_rejects_non_dict() -> None:
    with pytest.raises(TypeError):
        explain("INSUFFICIENT_EVIDENCE")  # type: ignore[arg-type]


# ============================================================ 6. 纯度锁（ast）


def test_import_roots_are_only_future_and_math() -> None:
    """⛔ 只测量：禁 numpy / scipy / io / logging / pathlib / json / os / sys。"""
    roots = _import_roots(_tree())
    assert roots == ALLOWED_IMPORT_ROOTS, f"越界 import 根：{sorted(roots)}"


def test_no_io_or_dynamic_execution_calls() -> None:
    """⛔ 无文件 I/O、无动态执行入口：本模块永不写生产。"""
    offenders: list[str] = []
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in FORBIDDEN_CALL_NAMES:
                offenders.append(node.func.id)
    assert offenders == [], f"发现禁止的调用：{sorted(set(offenders))}"


def test_no_module_level_logger() -> None:
    """⛔ 无模块级 logger：日志会引入 handlers/文件写，破坏纯测量边界。"""
    tree = _tree()
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Name) and "log" in target.id.lower():
                pytest.fail(f"模块级 logger 变量：{target.id}")
        # 模块级 getLogger(...) 调用同样禁止
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                if sub.func.attr in {"getLogger", "basicConfig", "FileHandler"}:
                    pytest.fail(f"模块级日志调用：{sub.func.attr}")


def test_module_documents_insufficient_semantics() -> None:
    """文档必须写明「证据不足 ≠ 没有问题」与「不产生生产权重」（防误读）。"""
    doc = cg.__doc__ or ""
    assert "INSUFFICIENT_EVIDENCE" in doc
    assert "不等于" in doc
    assert "不产生任何生产权重" in doc
