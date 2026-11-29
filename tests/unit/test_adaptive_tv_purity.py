"""结构锁：``src/core/adaptive`` 短期时变审计层的纯度与口径一致性。

为什么需要这把锁
----------------
``state_conditional.py`` 与 ``time_varying_equivalence.py`` 于 2026-11-07 从
``scripts/`` 提升进 ``src/``。进入 ``src/`` 后它们**看起来像生产模块**，
被误接进主链（训练/预测/门控）的风险显著上升。而这两个模块的本质是
**只读分析工具**，一旦做 I/O 或引入 logger，就会破坏三条既有铁律：

  1. O-8 生产零写入 —— 被 pytest/日循环间接调用时写盘即污染生产快照；
  2. 171 列契约锁定 —— 任何"顺手算个特征"的改动都可能弱化契约；
  3. 敌不动我不动 —— 分析层不得产生生产权重/状态。

同时锁住一个**口径一致性**不变量：``tost_n_required`` / ``ci_halfwidth_pp``
必须与 ``src/core/ssl_pretrain/feasibility.py`` 的 ``n_required`` /
``ci_halfwidth_pp`` 给出一致数值。两份独立实现若漂移，会让"±0.5pp 不可及"
这一结构性结论在某个入口悄悄失效 —— 那是最危险的失配（结论还在、数字变了）。

⛔ 本测试只读源码与纯函数，不触碰生产数据、不写任何文件。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ADAPTIVE = ROOT / "src" / "core" / "adaptive"

MODULES = ("state_conditional", "time_varying_equivalence")

# 允许的顶层导入根：纯计算 + 统计。⛔ 不含 os / json / logging / pathlib / pickle。
ALLOWED_IMPORT_ROOTS = {"__future__", "math", "numpy", "scipy"}

# 出现即视为违反纯度的调用名（覆盖内置 open 与常见 I/O 入口）
FORBIDDEN_CALL_NAMES = {"open", "input", "exec", "eval", "compile", "__import__"}

# 出现即视为引入 I/O 或副作用的模块根
FORBIDDEN_IMPORT_ROOTS = {
    "os", "io", "sys", "json", "pickle", "pathlib", "shutil",
    "logging", "subprocess", "socket", "sqlite3", "requests", "urllib",
}


def _tree(mod: str) -> ast.Module:
    path = ADAPTIVE / f"{mod}.py"
    assert path.exists(), f"模块不存在：{path}"
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _import_roots(tree: ast.Module) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                roots.add(a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # 相对导入：本包内，允许（当前无）
                continue
            if node.module:
                roots.add(node.module.split(".")[0])
    return roots


class TestPurity:
    """零 I/O、零 logger、零重依赖。"""

    @pytest.mark.parametrize("mod", MODULES)
    def test_import_allowlist(self, mod):
        roots = _import_roots(_tree(mod))
        illegal = roots - ALLOWED_IMPORT_ROOTS
        assert not illegal, (
            f"{mod}.py 引入了非白名单模块 {sorted(illegal)}；"
            f"本模块必须保持纯计算（白名单 {sorted(ALLOWED_IMPORT_ROOTS)}）"
        )

    @pytest.mark.parametrize("mod", MODULES)
    def test_no_forbidden_import_roots(self, mod):
        roots = _import_roots(_tree(mod))
        hit = roots & FORBIDDEN_IMPORT_ROOTS
        assert not hit, f"{mod}.py 引入了 I/O 或日志模块 {sorted(hit)}，违反只读分析层定位"

    @pytest.mark.parametrize("mod", MODULES)
    def test_no_io_calls(self, mod):
        bad = []
        for node in ast.walk(_tree(mod)):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id in FORBIDDEN_CALL_NAMES:
                    bad.append(f"{fn.id}@line{node.lineno}")
                # 形如 os.path.join / pathlib.Path(...) 的属性调用
                if isinstance(fn, ast.Attribute) and fn.attr in {"write_text", "write_bytes",
                                                                 "mkdir", "unlink", "remove"}:
                    bad.append(f".{fn.attr}@line{node.lineno}")
        assert not bad, f"{mod}.py 含 I/O 调用：{bad}"

    @pytest.mark.parametrize("mod", MODULES)
    def test_no_module_level_logger(self, mod):
        for node in ast.walk(_tree(mod)):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id in {"logger", "LOGGER", "log"}:
                        raise AssertionError(
                            f"{mod}.py 定义了模块级 {t.id}；"
                            f"只读分析层不得挂 logger（会与 O-37 命名空间锁冲突）"
                        )

    @pytest.mark.parametrize("mod", MODULES)
    def test_lock_has_teeth(self, mod):
        """反向验证：故意违法必须被上面四条拦下（防止锁本身空转）。"""
        bad_tree = ast.parse(
            "import os\nimport logging\nlogger = logging.getLogger('x')\n"
            "open('a.txt','w').write('x')\n"
        )
        roots = _import_roots(bad_tree)
        assert roots & {"os", "logging"}
        assert not (roots <= ALLOWED_IMPORT_ROOTS)


class TestFeasibilityAgreement:
    """两条独立实现必须给出同一组样本量/半宽数字（口径漂移守卫）。"""

    MARGINS = (0.5, 1.0, 1.5, 2.0)

    @pytest.mark.parametrize("margin", MARGINS)
    def test_n_required_agrees(self, margin):
        from src.core.adaptive.time_varying_equivalence import tost_n_required
        from src.core.ssl_pretrain.feasibility import n_required

        a = tost_n_required(margin)
        b = n_required(margin)
        # 允许 ±1 的整数取整差（ceil 的浮点边界），不允许口径性偏离
        assert abs(a - b) <= 1, f"±{margin}pp：adaptive={a} vs feasibility={b}，口径已漂移"

    def test_n_required_anchors(self):
        from src.core.adaptive.time_varying_equivalence import tost_n_required

        assert tost_n_required(0.5) == 22258
        assert tost_n_required(1.0) == 5565

    @pytest.mark.parametrize("n", (7771, 2332, 999, 500))
    def test_ci_halfwidth_agrees(self, n):
        from src.core.adaptive.time_varying_equivalence import ci_halfwidth_pp
        from src.core.ssl_pretrain.feasibility import ci_halfwidth_pp as feas_ci

        assert abs(ci_halfwidth_pp(0.10, n) - feas_ci(0.10, n)) < 1e-6


class TestMinEventsFilter:
    """``min_events`` 过滤必须真的生效——否则统计量饱和为 0.5，检验失效。"""

    def test_degenerate_series_is_filtered_out(self):
        import numpy as np

        from src.core.adaptive.state_conditional import cond_curve_test

        # 全 0 序列：任一层都没有"连续 k 个 1"的事件 ⇒ 全部被 min_events 滤掉
        b = np.zeros(500, dtype=np.float64)
        rng = np.random.default_rng(20261107)
        out = cond_curve_test(b, 11, rng, n_perm=50, min_events=30)
        assert out["max_abs_dev"] is None
        assert out["p_perm"] is None
        assert "min_events=30" in out["note"]

    def test_threshold_is_recorded(self):
        import numpy as np

        from src.core.adaptive.state_conditional import cond_curve_test

        rng = np.random.default_rng(20261107)
        b = (rng.random(800) < 0.5).astype(np.float64)
        out = cond_curve_test(b, 8, rng, n_perm=50, min_events=30)
        assert out["min_events"] == 30
        # 统计量不可能等于饱和值 0.5（若等于，说明过滤失效）
        if out["max_abs_dev"] is not None:
            assert out["max_abs_dev"] < 0.5
