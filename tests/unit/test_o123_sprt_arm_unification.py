"""O-123 回归锁：SPRT 主臂唯一真源。

被锁的两条性质（任一被破坏都说明有人把口径改分叉了）：

  1. **唯一真源** —— 哨兵的 `PRIMARY_ARM_INDEX` 必须指向
     `prediction_quality_audit.PRIMARY_ARM_INDEX`。O-123 的根因正是两处各自硬编码：
     审计侧用 `SPRT_H1_GRID[1]`（0.110），哨兵侧用 `[0]`（0.105），
     同一指标在任务22/观测台报 −38.296、在哨兵报 −8.332。
  2. **判定跟随主臂** —— `audit_sequential()` 返回的 `verdict` 必须等于
     `grid[PRIMARY_ARM_INDEX]["verdict"]`，而不是某个次级档位的结论。

⛔ 不要为了「让数字好看」改 `PRIMARY_ARM_INDEX`：它是预注册的 α 归属臂，
   改动等于改判定口径，须重跑 scripts/_validate_sentinel_oc.py 复核 α 与 MDE80。
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import prediction_quality_audit as PQ  # noqa: E402


def _load_sentinel():
    """按路径加载哨兵模块（避免 scripts/ 被当成包）。"""
    if "information_sentinel" in sys.modules:
        return sys.modules["information_sentinel"]
    path = SCRIPTS / "information_sentinel.py"
    spec = importlib.util.spec_from_file_location("information_sentinel", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["information_sentinel"] = module
    spec.loader.exec_module(module)
    return module


def _samples(n_periods: int = 40, p_actual: float = 0.10) -> list[dict]:
    """合成样本：每期 5 个位置，实际开出数字的概率在 p_actual 附近抖动。

    ⛔ 必须给抖动：若每期 p_actual 完全相同，xs 方差为 0 ⇒ sigma=0 ⇒
    audit_sequential 走 DEGENERATE_SIGMA 早退、不出 grid，测试会假失败。
    """
    rng = np.random.default_rng(20261030)
    positions = ("wan", "qian", "bai", "shi", "ge")
    out: list[dict] = []
    for k in range(n_periods):
        p_k = float(np.clip(rng.normal(p_actual, 0.012), 0.04, 0.24))
        for pos in positions:
            actual = int(rng.integers(0, 10))
            rest = (1.0 - p_k) / 9.0
            probs = [rest] * 10
            probs[actual] = p_k
            out.append(
                {
                    "period": "2026%03d" % k,
                    "position": pos,
                    "fused_probs": probs,
                    "actual": actual,
                }
            )
    return out


def test_primary_arm_is_single_source() -> None:
    """⭐ 核心：哨兵与审计必须认同一个臂，不得各自硬编码。"""
    sentinel = _load_sentinel()
    assert sentinel.PRIMARY_ARM_INDEX == PQ.PRIMARY_ARM_INDEX
    assert 0 <= PQ.PRIMARY_ARM_INDEX < len(PQ.SPRT_H1_GRID)


def _code_only(path) -> str:
    """去掉注释与 docstring 的源码。

    ⛔ 2026-10-31（O-124）加固：原先用朴素 ``in src``，而修复后的注释里正写着被禁的
       字面量 ⇒ 只要有人写注释说明"这里以前是 X"，本锁就会假失败。改成 token 级重建。
    """
    import io
    import tokenize

    src = path.read_text(encoding="utf-8")
    kept = [t for t in tokenize.generate_tokens(io.StringIO(src).readline)
            if t.type not in (tokenize.COMMENT, tokenize.NL)]
    text = tokenize.untokenize(kept)
    try:
        tree = ast.parse(src)
    except SyntaxError:  # pragma: no cover - 语法坏了别的测试会先红
        return text
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            d = ast.get_docstring(node, clean=False)
            if d:
                text = text.replace(d, " ")
    return text


def test_no_hardcoded_secondary_arm_in_audit() -> None:
    """静态锁：审计侧不得再出现写死的次级臂下标。"""
    code = _code_only(SCRIPTS / "prediction_quality_audit.py")
    assert '"grid"][1]' not in code, "审计侧仍有硬编码次级臂下标（O-123/O-124 复发）"
    assert 'grid[1]["verdict"]' not in code, "main_verdict 仍取自硬编码次级臂（O-123 复发）"
    # 正向：必须真的引用了主臂常量
    assert "grid[PRIMARY_ARM_INDEX][\"verdict\"]" in code


def test_no_hardcoded_primary_arm_in_sentinel() -> None:
    """静态锁：哨兵不得写死 PRIMARY_ARM_INDEX = 0，必须引用 PQ 常量。"""
    code = _code_only(SCRIPTS / "information_sentinel.py")
    assert "PRIMARY_ARM_INDEX = PQ.PRIMARY_ARM_INDEX" in code
    assert "PRIMARY_ARM_INDEX = 0\n" not in code, "哨兵又写死了 0（O-123 复发）"


def test_verdict_follows_primary_arm() -> None:
    """行为锁：返回的 verdict 必须来自主臂档位。"""
    res = PQ.audit_sequential(_samples())
    assert "grid" in res, "样本量不足，未产出 grid"
    assert res["verdict"] == res["grid"][PQ.PRIMARY_ARM_INDEX]["verdict"]


def test_bayes_factor_and_sensitivity_use_primary_arm() -> None:
    """σ 敏感性与贝叶斯因子的基线档位必须与网格主臂一致。"""
    res = PQ.audit_sequential(_samples())
    base = next(s for s in res["sensitivity"] if s["sigma_mult"] == 1.0)
    assert base["llr"] == res["grid"][PQ.PRIMARY_ARM_INDEX]["llr_final"]
