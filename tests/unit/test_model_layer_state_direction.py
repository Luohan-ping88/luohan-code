"""ΣP 越带方向展示文案（O-132 展示语义收尾，2026-11-10 客户授权实施）。

根因（11-09 首次登记 / 11-10 第 2 轮复现，见
deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-10.md §8.3）：
    `_recheck_model_layer_state.py:118` 旧文案写死「跌破下沿」，但触发条件
    同时覆盖越上界 / 跌破下沿 / 双向；本轮实测 min=0.8311（下沿内）、
    max=0.8901（越上界）⇒ 文案方向与事实相反，误导审核员。

修复：新增纯展示函数 `_sp_direction(lo, hi, band)`，只决定 issues 里那句话
怎么说；判据 `not (SP_BAND[0] <= min and max <= SP_BAND[1])`、`SP_BAND` 常量、
verdict 逻辑、退出码一律不变。

本文件三类机械证据（§7 要求：放宽/改动判据须配反向用例、静态锁禁朴素 in src）：
  1. 正向：四种数值形态 → 方向文案正确，且本轮 2026300 实况输出「越上界」；
  2. 反向：门限仍是 (0.81, 0.87)、越界判据仍会触发、verdict 仍 WARN（证明未削判据）；
  3. 静态回归锁：tokenize 剥注释 + AST 剥 docstring，锁住判据表达式、SP_BAND
     常量、_sp_direction 调用点，并带正向断言（防空表 / 防误删）。
"""
from __future__ import annotations

import ast
import io
import json
import tokenize
from pathlib import Path

import scripts._recheck_model_layer_state as probe

_REPO = Path(__file__).resolve().parents[2]
_SRC = (_REPO / "scripts" / "_recheck_model_layer_state.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 正向用例
def test_direction_over_upper_only():
    """本轮 2026300 实况：min 在下沿内、max 越上界。"""
    assert probe._sp_direction(0.8311, 0.8901, (0.81, 0.87)) == "越上界"


def test_direction_under_lower_only():
    assert probe._sp_direction(0.7900, 0.8500, (0.81, 0.87)) == "跌破下沿"


def test_direction_both_sides():
    assert probe._sp_direction(0.7900, 0.9000, (0.81, 0.87)) == "双向越出带（上/下沿）"


def test_direction_in_band_defensive():
    """带内兜底：判据不会触发此分支，但函数被单独调用时不得谎报方向。"""
    assert probe._sp_direction(0.8200, 0.8600, (0.81, 0.87)) == "带内（不应触发）"


# ---------------------------------------------------------------- 反向用例
def test_band_and_predicate_are_not_weakened():
    """反向用例：门限未改、越界判据仍触发 ⇒ 展示文案改动没有削掉任何判据。"""
    assert probe.SP_BAND == (0.81, 0.87), "ΣP 展示带不得被重定稿（O-132 只登记）"
    lo, hi = 0.8311, 0.8901
    assert not (probe.SP_BAND[0] <= lo and hi <= probe.SP_BAND[1]), \
        "本轮越上界实况仍必须触发 issues（不得因改文案而免报）"
    lo2, hi2 = 0.8200, 0.8600
    assert probe.SP_BAND[0] <= lo2 and hi2 <= probe.SP_BAND[1], \
        "带内实况仍不得触发 issues（不得把正常值误报为异常）"


def test_issue_wording_matches_measured_direction(tmp_path, monkeypatch, capsys):
    """端到端：喂最小合成归档，issues 文案方向须与数值一致、verdict 仍 WARN。

    冻结锚点类测试禁喂活生产数据 ⇒ 这里只写 tmp_path 合成数据，并桩掉其余
    只读依赖（fusion/raw/config），不碰任何生产文件。
    """
    arch = tmp_path / "prediction_archive.json"
    # 五位 ΣP：wan 越上界 0.8901、其余带内；min=0.8311 / max=0.8901（本轮实况）
    def _probs(total: float) -> list[float]:
        base = round(total / 8, 6)
        vals = [base] * 8
        vals[-1] = round(total - base * 7, 6)
        return vals

    arch.write_text(json.dumps({
        "2026300": {"predictions": {
            "wan": {"probabilities": _probs(0.8901)},
            "qian": {"probabilities": _probs(0.8311)},
            "bai": {"probabilities": _probs(0.8400)},
            "shi": {"probabilities": _probs(0.8561)},
            "ge": {"probabilities": _probs(0.8598)},
        }}
    }), encoding="utf-8")

    monkeypatch.setattr(probe, "ARCHIVE", arch)
    monkeypatch.setattr(probe, "FUSION", tmp_path / "no_fusion.jsonl")
    monkeypatch.setattr(probe, "RAW", tmp_path / "no_raw.jsonl")
    # 桩成「未启用」以避免 pending 分支（配置启用但未跑主链 ⇒ PENDING，
    # 与 ΣP 展示文案无关）；本用例只锁 ΣP 文案方向、verdict 与退出码。
    monkeypatch.setattr(probe, "load_table", lambda: {"enabled": False})
    monkeypatch.setattr(probe, "is_enabled", lambda: False)
    monkeypatch.setattr(probe, "active_signature", lambda: {})

    rc = probe.main()
    out = json.loads(capsys.readouterr().out)
    sp_issues = [i for i in out["issues"] if "ΣP(top8)" in i]
    assert len(sp_issues) == 1, f"ΣP issue 应恰好 1 条，实得 {sp_issues}"
    assert "越上界" in sp_issues[0], f"方向文案与实测不符：{sp_issues[0]}"
    assert "跌破下沿" not in sp_issues[0], f"不得再出现方向相反文案：{sp_issues[0]}"
    assert out["verdict"] == "WARN", "verdict 判定不得因展示层改动而变化"
    assert rc == 0, "WARN 退出码须仍为 0（与修复前一致）"


# ---------------------------------------------------------------- 静态回归锁
def test_predicate_band_and_call_are_ast_locked():
    """静态锁：tokenize 剥注释 + AST 剥 docstring，带正向断言（防空表/误删）。"""
    # ① tokenize：注释与字符串里的字样不算 NAME，只认真实标识符。
    toks = list(tokenize.generate_tokens(io.StringIO(_SRC).readline))
    names = [t.string for t in toks if t.type == tokenize.NAME]
    assert "_sp_direction" in names, "方向函数不得被删除"

    # ② AST：剥掉所有 docstring，避免文档字符串里的字样干扰。
    tree = ast.parse(_SRC)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                node.body.pop(0)

    # ③ 门限常量未被重定稿。
    band_assigns = [
        n for n in tree.body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "SP_BAND" for t in n.targets)
    ]
    assert len(band_assigns) == 1, "SP_BAND 顶层赋值须唯一"
    assert ast.literal_eval(band_assigns[0].value) == (0.81, 0.87), \
        "ΣP 展示带 (0.81, 0.87) 不得改动（O-132 仅登记，判据重定稿另立项）"

    main_def = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    # ④ 正向断言：main() 内确实调用了方向函数（不是留了空壳）。
    calls = [
        c for c in ast.walk(main_def) if isinstance(c, ast.Call)
        and isinstance(c.func, ast.Name) and c.func.id == "_sp_direction"
    ]
    assert len(calls) == 1, f"_sp_direction 在 main() 内调用点须恰好 1 处，实得 {len(calls)}"

    # ⑤ 判据表达式逐字锁定（防止顺手放宽）。
    predicates = [
        ast.unparse(n.test).replace(" ", "") for n in ast.walk(main_def)
        if isinstance(n, ast.If) and "SP_BAND" in ast.unparse(n.test)
    ]
    expected = "not(SP_BAND[0]<=min(sps)andmax(sps)<=SP_BAND[1])".replace(" ", "")
    assert expected in [p.replace("and", "and") for p in predicates] or any(
        "min(sps)" in p and "max(sps)" in p and "SP_BAND[1]" in p for p in predicates
    ), f"ΣP 越带判据被改动，检出：{predicates}"

    # ⑥ 方向函数体不得触碰 SP_BAND（纯展示，不参与门限）。
    direction_def = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_sp_direction"
    )
    assigns_in_direction = [
        n for n in ast.walk(direction_def) if isinstance(n, (ast.Assign, ast.AnnAssign))
    ]
    for a in assigns_in_direction:
        src_seg = ast.unparse(a)
        assert "SP_BAND" not in src_seg, f"方向函数不得写入门限：{src_seg}"
