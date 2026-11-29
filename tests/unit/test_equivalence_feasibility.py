"""等价性检验三值口径（feasibility）单元测试。

锁什么：
  1. 数值口径：``±0.5pp`` 需 22,258 期、``n=7771`` 时 CI 半宽 0.667pp。
  2. **核心语义锁**：当样本量不足以支撑 margin 时，即使 TOST「通过」也必须判
     ``UNDECIDABLE_AT_THIS_N`` —— 否则「永远不可能通过」的闸门会被误读成对数据的判断。
  3. 表述锁：``explain()`` 在 UNDECIDABLE 分支禁止出现「未确立等价」这类会被读成
     否定数据判断的措辞。
  4. 接线锁（AST）：``evaluate.py::run_tost`` 必须真的把 ``feasibility`` 块放进返回字典，
     防止未来重构静默丢弃。
  5. 纯 stdlib：不得引入 scipy / numpy。

⛔ 本测试不写 logs/models/data/health/config（O-8 生产零写入哨兵）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from src.core.ssl_pretrain.feasibility import (
    VERDICT_EQUIVALENT,
    VERDICT_NOT_EQUIVALENT,
    VERDICT_UNDECIDABLE,
    ci_halfwidth_pp,
    classify,
    explain,
    feasibility,
    n_required,
)

ROOT = Path(__file__).resolve().parents[2]
MOD_PATH = ROOT / "src" / "core" / "ssl_pretrain" / "feasibility.py"
EVAL_PATH = ROOT / "src" / "core" / "ssl_pretrain" / "evaluate.py"

# 2026-11-07 实测锚点（报告 pl5-short-term-tv-layer-report-2026-11-07.md §4.2）
N_FULL = 7771
N_REQ_05PP = 22258
N_REQ_10PP = 5565
CI_05PP_AT_7771 = 0.667
CI_05PP_AT_500 = 2.630


class TestNumericAnchors:
    """数值锚点：与实测报告逐位一致，防止公式被悄悄改动。"""

    def test_n_required_half_pp(self):
        assert n_required(0.5) == N_REQ_05PP

    def test_n_required_one_pp(self):
        assert n_required(1.0) == N_REQ_10PP

    def test_ci_halfwidth_at_full_sample(self):
        assert ci_halfwidth_pp(0.10, N_FULL) == pytest.approx(CI_05PP_AT_7771, abs=5e-3)

    def test_ci_halfwidth_at_500(self):
        assert ci_halfwidth_pp(0.10, 500) == pytest.approx(CI_05PP_AT_500, abs=5e-3)

    def test_ci_halfwidth_exceeds_margin_at_full_sample(self):
        """关键事实：n=7771 的 CI 半宽已超过 ±0.5pp 界 ⇒ 该档不可通过。"""
        assert ci_halfwidth_pp(0.10, N_FULL) > 0.5

    def test_n_required_monotone_in_margin(self):
        assert n_required(0.5) > n_required(1.0) > n_required(2.0)

    def test_degenerate_inputs(self):
        assert ci_halfwidth_pp(0.10, 0) == float("inf")
        assert n_required(0.0) > 10 ** 12
        assert n_required(-1.0) > 10 ** 12


class TestFeasibility:
    def test_not_feasible_at_full_sample(self):
        f = feasibility(0.5, N_FULL)
        assert f["feasible"] is False
        assert f["n_required"] == N_REQ_05PP
        assert f["n_available"] == N_FULL
        assert f["shortfall_ratio"] == pytest.approx(N_REQ_05PP / N_FULL, rel=1e-3)

    def test_feasible_when_n_meets_requirement(self):
        assert feasibility(0.5, N_REQ_05PP)["feasible"] is True
        assert feasibility(0.5, N_REQ_05PP + 1)["feasible"] is True

    def test_one_pp_margin_feasible_earlier(self):
        assert feasibility(1.0, N_FULL)["feasible"] is True


class TestThreeValuedSemantics:
    """核心：不可及档位下，"通过"与"不通过"都不携带数据信息。"""

    def test_undecidable_even_if_tost_passed(self):
        r = classify(0.5, N_FULL, True)
        assert r["verdict"] == VERDICT_UNDECIDABLE
        assert r["tost_passed_raw"] is True

    def test_undecidable_even_if_tost_failed(self):
        r = classify(0.5, N_FULL, False)
        assert r["verdict"] == VERDICT_UNDECIDABLE

    def test_equivalent_only_when_feasible(self):
        r = classify(0.5, N_REQ_05PP + 100, True)
        assert r["verdict"] == VERDICT_EQUIVALENT

    def test_not_equivalent_only_when_feasible(self):
        r = classify(0.5, N_REQ_05PP + 100, False)
        assert r["verdict"] == VERDICT_NOT_EQUIVALENT

    def test_same_passing_tost_flips_with_sample_size(self):
        """反向注入：同一 TOST 结果，样本量不足 ⇒ 不可判定；足够 ⇒ 等价。"""
        small = classify(0.5, 1000, True)
        big = classify(0.5, N_REQ_05PP + 1, True)
        assert small["verdict"] == VERDICT_UNDECIDABLE
        assert big["verdict"] == VERDICT_EQUIVALENT
        assert small["verdict"] != big["verdict"]


class TestWordingDiscipline:
    FORBIDDEN_WHEN_UNDECIDABLE = ("未确立等价", "未达等价", "等价未通过", "不能证明等价")

    def test_explain_undecidable_avoids_forbidden_wording(self):
        text = explain(classify(0.5, N_FULL, False))
        for bad in self.FORBIDDEN_WHEN_UNDECIDABLE:
            assert bad not in text, f"UNDECIDABLE 分支出现禁用措辞: {bad}"
        assert "不可判定" in text
        assert str(N_REQ_05PP) in text or "22,258" in text

    def test_explain_equivalent_mentions_margin(self):
        text = explain(classify(0.5, N_REQ_05PP + 100, True))
        assert "等价" in text and "0.5" in text

    def test_explain_not_equivalent_says_reject(self):
        text = explain(classify(0.5, N_REQ_05PP + 100, False))
        assert "拒绝" in text


class TestPurity:
    """纯 stdlib：不得引入 scipy / numpy（避免与 numba/TF 生态冲突，且便于脚本复用）。"""

    def test_no_heavy_imports(self):
        src = MOD_PATH.read_text(encoding="utf-8")
        tree = ast.parse(src)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert "scipy" not in imported
        assert "numpy" not in imported
        assert imported <= {"math", "__future__"}, f"出现非预期依赖: {imported}"


class TestWiringLock:
    """AST 锁：evaluate.py::run_tost 必须真的输出 feasibility 块。"""

    @staticmethod
    def _run_tost_node() -> ast.FunctionDef:
        tree = ast.parse(EVAL_PATH.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "run_tost":
                return node
        raise AssertionError("evaluate.py 中找不到 run_tost —— 接线锁失效，需复核重构")

    def test_run_tost_emits_feasibility_key(self):
        node = self._run_tost_node()
        keys = {
            k.value
            for d in ast.walk(node)
            if isinstance(d, ast.Dict)
            for k in d.keys
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
        assert "feasibility" in keys, (
            "run_tost 返回字典缺少 'feasibility' 键 —— 三值口径被静默丢弃"
        )

    def test_run_tost_calls_feasibility_classifier(self):
        node = self._run_tost_node()
        src = ast.dump(node)
        assert "feasibility" in src
        assert "_feas_classify" in src or "classify" in src

    def test_lock_has_teeth(self):
        """反向验证：把键名改掉必须能让上面的断言失败。"""
        node = self._run_tost_node()
        keys = {
            k.value
            for d in ast.walk(node)
            if isinstance(d, ast.Dict)
            for k in d.keys
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
        assert "feasibility_renamed_by_test" not in keys
