"""O-124 回归锁：SPRT **主臂口径必须贯穿到每一个消费方**。

背景（2026-10-31 复检发现）
--------------------------
O-116 预注册了主臂（H1=0.105）独占 α 与 exit 2；O-123 修掉了审计侧写死的
``SPRT_H1_GRID[1]``。但当时只修了**一个**文件，下面三个消费方仍各自从
"网格中间那一格"取值，于是同一轮里同一个指标报出两个数：

===================================  ==================  ==================
消费方（修复前）                      取到的臂             n=66 实测值
===================================  ==================  ==================
``information_sentinel.py`` BF 头行   ``h1_grid[len//2]``  BF01 ≈ 19.5
``prediction_quality_audit.py`` 打印  ``sq["grid"][1]``    LLR −40.008
``learning_artifact_observatory``     ``grid[len//2]``     LLR −40.008
-----------------------------------  ------------------  ------------------
预注册主臂（应当报的数）               ``[PRIMARY_ARM_INDEX]``  LLR −9.098 / BF01 ≈ 17.8
===================================  ==================  ==================

⛔ 这不是"换个更好看的数"：α 预算归属在主臂（O-116），备择假设必须与 α 归属一致，
   否则「LLR 用 0.105、BF 用 0.110」等于同一次推断里换了一次先验。

⛔ 静态扫描必须**先剥掉注释**：修完的文件里，注释正写着被禁的字面量（"这里曾用
   grid[len(grid) // 2]"），朴素 ``"..." in src`` 会误报复发。

⛔ 不要为通过本锁去改 ``PRIMARY_ARM_INDEX``：那是预注册口径，改动须重跑
   ``scripts/_validate_sentinel_oc.py`` 复核 α 与 MDE80。
"""

from __future__ import annotations

import ast
import importlib.util
import io
import sys
import tokenize
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import prediction_quality_audit as PQ  # noqa: E402


# --------------------------------------------------------------------------
# 工具
# --------------------------------------------------------------------------
def _code_only(path: Path) -> str:
    """返回去掉注释与文档字符串的源码（只留可执行代码）。

    ⛔ 用 tokenize 重建（而不是 join(tok.string)）：join 会在每个 token 之间塞空格，
       把 ``sq["grid"][PRIMARY_ARM_INDEX]`` 拆成 ``sq [ "grid" ] [ ... ]``，
       让"必须包含"这类断言假失败。untokenize 能保住原始邻接关系。
    """
    src = path.read_text(encoding="utf-8")
    kept: list[tokenize.TokenInfo] = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type in (tokenize.COMMENT, tokenize.NL):
            continue
        kept.append(tok)
    text = tokenize.untokenize(kept)
    # 剥掉 docstring：注释里出现的同名片段不该被当成代码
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


def _samples(n_periods: int = 40, p_actual: float = 0.10) -> list[dict]:
    """合成样本（与 O-123 同构）：必须给抖动，否则 σ=0 走 DEGENERATE_SIGMA 早退。"""
    rng = np.random.default_rng(20261031)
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


def _load(name: str, rel: str):
    if name in sys.modules:
        return sys.modules[name]
    path = SCRIPTS / rel
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------
# 静态锁：三个消费方不得再用"中间那一格"
# --------------------------------------------------------------------------
def test_audit_print_branch_uses_primary_arm() -> None:
    """审计打印分支不得再写死 sq['grid'][1]（O-123 静态锁的漏网点）。"""
    code = _code_only(SCRIPTS / "prediction_quality_audit.py")
    assert 'sq["grid"][1]' not in code, "审计头行又写死了 grid[1]（O-124 复发）"
    assert '"grid"][1]' not in code
    assert 'sq["grid"][PRIMARY_ARM_INDEX]' in code


def test_sentinel_bayes_factor_uses_primary_arm() -> None:
    """哨兵 BF 的备择必须与预注册主臂一致；位置臂则必须显式走次级常量。

    ⛔ 位置臂保留在次级是 O-116 的设计（留痕不告警、不占 α），**不是**本次要修的缺陷；
       本轮只要求它别再靠"中位下标"隐式表达 —— 中位下标会随网格长度漂移。
    """
    code = _code_only(SCRIPTS / "information_sentinel.py")
    assert "len(h1_grid) // 2" not in code, "哨兵又用中位下标取臂（O-124 复发）"
    assert "h1_grid[PRIMARY_ARM_INDEX]" in code, "BF 未走主臂（O-124 复发）"
    assert "h1_grid[EXPLORATORY_POS_ARM_INDEX]" in code, "位置臂应显式走次级常量"


def test_exploratory_arm_is_not_the_primary_arm() -> None:
    """次级位置臂与主臂必须分离（合并即重演 O-116 的 α 8 重并集）。"""
    sentinel = _load("information_sentinel", "information_sentinel.py")
    assert sentinel.EXPLORATORY_POS_ARM_INDEX != sentinel.PRIMARY_ARM_INDEX
    assert 0 <= sentinel.EXPLORATORY_POS_ARM_INDEX < len(PQ.SPRT_H1_GRID)


def test_observatory_no_mid_index_pick() -> None:
    """观测台不得再按中位下标取 SPRT 档位。"""
    code = _code_only(SCRIPTS / "learning_artifact_observatory.py")
    assert "len(grid) // 2" not in code, "观测台又按中位下标取臂（O-124 复发）"
    assert "_pick_primary_arm(grid)" in code


# --------------------------------------------------------------------------
# 行为锁：按 μ1 匹配主臂，且网格顺序/长度被改写时仍然成立
# --------------------------------------------------------------------------
def test_pick_primary_arm_matches_mu1_even_if_shuffled() -> None:
    lao = _load("learning_artifact_observatory", "learning_artifact_observatory.py")
    want_mu1 = PQ.SPRT_H1_GRID[PQ.PRIMARY_ARM_INDEX]

    shuffled = [
        {"mu1": 0.12, "llr_final": -167.266, "verdict": "NO_INFORMATION"},
        {"mu1": want_mu1, "llr_final": -9.098, "verdict": "NO_INFORMATION"},
        {"mu1": 0.11, "llr_final": -40.008, "verdict": "NO_INFORMATION"},
    ]
    picked = lao._pick_primary_arm(shuffled)
    assert picked["mu1"] == want_mu1, picked
    assert picked["llr_final"] == -9.098

    ordered = sorted(shuffled, key=lambda c: c["mu1"])
    assert lao._pick_primary_arm(ordered)["llr_final"] == -9.098


def test_pick_primary_arm_differs_from_mid_index() -> None:
    """正向对照：主臂 = 中位臂 时本锁无意义，故显式断言两者不同。"""
    grid = [
        {"mu1": 0.105, "llr_final": -9.098, "verdict": "NO_INFORMATION"},
        {"mu1": 0.11, "llr_final": -40.008, "verdict": "NO_INFORMATION"},
        {"mu1": 0.12, "llr_final": -167.266, "verdict": "NO_INFORMATION"},
    ]
    mid = grid[len(grid) // 2]
    assert mid["llr_final"] == -40.008          # 旧口径确实取到次级臂
    lao = _load("learning_artifact_observatory", "learning_artifact_observatory.py")
    assert lao._pick_primary_arm(grid)["llr_final"] != mid["llr_final"]


@pytest.mark.parametrize(
    "grid",
    [
        [],
        [{"verdict": "X"}, {"verdict": "Y"}, {"verdict": "Z"}],
        [{"mu1": None, "llr_final": 1.0}],
    ],
)
def test_pick_primary_arm_never_raises(grid) -> None:
    """观测台绝不能因为网格畸形而抛出（会打断任务22）。"""
    lao = _load("learning_artifact_observatory", "learning_artifact_observatory.py")
    lao._pick_primary_arm(grid)


# --------------------------------------------------------------------------
# 数值锁：主臂档位与次级档位必须真的不同（否则上面所有锁都是空的）
# --------------------------------------------------------------------------
def test_grid_arms_are_distinct_on_synthetic_samples() -> None:
    res = PQ.audit_sequential(_samples())
    grid = res["grid"]
    assert len(grid) == len(PQ.SPRT_H1_GRID)
    prim = grid[PQ.PRIMARY_ARM_INDEX]
    others = [g for i, g in enumerate(grid) if i != PQ.PRIMARY_ARM_INDEX]
    assert all(abs(g["llr_final"] - prim["llr_final"]) > 1e-6 for g in others)
    assert prim["mu1"] == PQ.SPRT_H1_GRID[PQ.PRIMARY_ARM_INDEX]
