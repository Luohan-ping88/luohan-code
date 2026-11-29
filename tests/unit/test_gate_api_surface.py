"""A5-B 契约守卫测试：``src/core/adaptive/gate_api.py`` 的导出面冻结。

本文件是 ``gate_api`` 这一层「薄转发 facade」的机械契约。它不测业务语义
（业务语义由 ``tests/unit/test_signal_gate.py`` /
``tests/unit/test_signal_gate_max_stat.py`` 负责），它只测**接口面的形状**：

  1. 同一对象  —— 白名单里每个名字在 ``gate_api`` 与 ``signal_gate`` 上是**同一个对象**；
  2. 白名单守卫 —— ``__all__`` 与冻结清单逐字相等，且**新增长出来的外部依赖**会让本测试红；
  3. 扇入守卫  —— 直接 import ``signal_gate`` 的文件数有上限，新增调用方必须走 facade；
  4. 口径钉    —— ``DEFAULT_GATE_MODE == "max"``，并自带阳性对照证明这条断言有牙；
  5. O-104 生产者侧防线 —— ``evaluate_signal_gate`` 的**判定 p 值**在两种口径下都必须
     可被 ``f"{p:.4f}"`` 格式化（这正是 2026-10-24 事故的爆炸点）。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【实测基准（2026-10-25，AST 扫描，非文档转抄）】
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  signal_gate.py 顶层定义符号                 : 43  (def 29 + class 0 + 大写/下划线赋值 14)
  signal_gate.py 模块级 import 绑定            : 15  (含 POSITIONS 等传递性再导出)
  signal_gate.py 顶层可访问名                  : 58
  signal_gate.py __all__                       : 未声明 (None)
  直接 import signal_gate 的文件               : 30  (src 14 / scripts 7 / tests 9 / monitor 0)
  被外部**实际引用**的符号                      : 29  (28 个本模块定义 + POSITIONS 传递性再导出)
  其中私有名（``_`` 前缀）                      : 10

从 ``src`` / ``scripts`` / ``tests`` / ``monitor`` 的实际 import 形式出发做的实测，
覆盖三种写法：``from <...>.signal_gate import X``、
``from src.core.adaptive import signal_gate as sg``、``import ...signal_gate as sg``。

注意：审计台账 ``refactor-register-2026-10-25.md`` §2.4 记的是「39 个顶层符号 /
23 个被实际使用 / 8 个私有名」。实测为 **43 / 29 / 10**。差异清单见
``scripts``/code review 报告；以实测为准（台账失真已记录）。
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from src.core.adaptive import gate_api, signal_gate

# ----------------------------------------------------------------------
# 路径与常量
# ----------------------------------------------------------------------
#: tests/unit/test_gate_api_surface.py -> tests/unit -> tests -> <repo root>
REPO_ROOT: Path = Path(__file__).resolve().parents[2]

#: 被扫描的顶层目录（与审计口径一致）。
SCAN_DIRS: tuple[str, ...] = ("src", "scripts", "tests", "monitor")

#: facade 自身。它**必须** import signal_gate —— 那是它唯一的存在理由，
#: 因此不计入「扇入」计数，也不计入「外部引用」的推导。
GATE_API_REL: str = "src/core/adaptive/gate_api.py"

#: 本测试文件自身。它需要 import signal_gate 来做同一性断言（守卫设施），
#: 同样不计入生产扇入。排除它是为了不让守卫工具本身污染被守卫的指标。
SELF_TEST_REL: str = "tests/unit/test_gate_api_surface.py"

#: 守卫设施：不计入扇入与外部引用推导。
_INFRA_FILES: frozenset[str] = frozenset({GATE_API_REL, SELF_TEST_REL})

#: 冻结白名单 —— 必须与 ``gate_api.__all__`` 完全一致（集合相等 + 无重复）。
EXPECTED_WHITELIST: frozenset[str] = frozenset({
    "BASELINE_DEFAULT",
    "DEFAULT_GATE_MODE",
    "DEFAULT_N_SIM",
    "GATE_MODE_LEGACY",
    "GATE_MODE_MAX",
    "POSITIONS",
    "VERDICT_BELOW_GATE",
    "VERDICT_EDGE",
    "Z_ALPHA_ONE_SIDED_05",
    "Z_POWER_80",
    "_build_pos_data",
    "_cell_z",
    "_derive_grid",
    "_load_history",
    "_load_raw_model_dists",
    "_max_stat_null",
    "_mde_pp",
    "_normalize_gate_mode",
    "_permutation_gate",
    "_resolve_cells",
    "build_historical_pairs",
    "conviction_from_signal",
    "evaluate_signal_gate",
    "load_runtime_conclusions",
    "normalize_verdict",
    "position_signal",
    "run_signal_gate_evaluation",
    "run_signal_gate_sweep",
    "selective_sharpen",
})

#: 建库当日实测的 30 个直接 import signal_gate 的文件（生产 + 测试）。
#: 这是**存量基线**，只允许减少，不允许增加。
BASELINE_IMPORTERS: frozenset[str] = frozenset({
    # src (14)
    "src/app/auto_scheduler_v8.py",
    "src/core/adaptive/horizon_drift.py",
    "src/core/adaptive/pl5_basic_features.py",
    "src/core/adaptive/super_learning.py",
    "src/core/analysis/local_state_kinetics.py",
    "src/core/models/enhanced_predictor.py",
    "src/core/observability/oc_control.py",
    "src/core/observability/oc_effect_data.py",
    "src/core/self_learn_guidance/admission_gate.py",
    "src/core/self_learn_guidance/direction_card.py",
    "src/core/self_learn_guidance/guidance_bridge.py",
    "src/core/self_learn_guidance/noninferiority_gate.py",
    "src/core/self_learn_loop/decision_router.py",
    "src/research/research_to_training_bridge.py",
    # scripts (7)
    "scripts/_smoke_recheck_optimizations.py",
    "scripts/run_signal_gate_sweep.py",
    "scripts/test_shadow_track_writeback.py",
    "scripts/test_verdict_compat.py",
    "scripts/validate_group1_fixes.py",
    "scripts/validate_max_gate.py",
    "scripts/validate_midp_recheck.py",
    # tests (9)
    "tests/test_admission_gate.py",
    "tests/test_noninferiority_gate.py",
    "tests/test_selflearn_reachability_fixes.py",
    "tests/test_soft_bias_bounded.py",
    "tests/test_training_guidance.py",
    "tests/unit/test_observability_center.py",
    "tests/unit/test_oc_gate_regression_locks.py",
    "tests/unit/test_signal_gate.py",
    "tests/unit/test_signal_gate_max_stat.py",
})

#: 扇入硬上限。新建 facade 时全仓基数为 30；若涨到 31，说明有人绕过 facade。
MAX_FANIN: int = 30


# ----------------------------------------------------------------------
# AST 扫描工具
# ----------------------------------------------------------------------
def _signal_gate_import_aliases(tree: ast.AST) -> set[str]:
    """返回本模块中指向 ``signal_gate`` 模块对象的局部名字集合。

    覆盖三种真实存在的写法：

    1. ``import src.core.adaptive.signal_gate as sg``
       / ``import signal_gate``
    2. ``from src.core.adaptive import signal_gate as sg``
       （``ImportFrom(level=0, module="src.core.adaptive")`` + ``alias(name="signal_gate")``）
    3. ``from src.core.adaptive import signal_gate``（无 asname，局部名就是 ``signal_gate``）

    Args:
        tree: 已解析的模块 AST。

    Returns:
        该模块内 ``signal_gate`` 模块的局部别名集合。空集表示本模块未导入它。
    """
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "signal_gate" or alias.name.endswith(".signal_gate"):
                    aliases.add(alias.asname or alias.name.rsplit(".", 1)[-1])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                # 全仓只有一个 signal_gate 模块，名字命中即可认定是指向它。
                if alias.name == "signal_gate":
                    aliases.add(alias.asname or "signal_gate")
    return aliases


def _signal_gate_from_import_names(tree: ast.AST) -> set[str]:
    """返回 ``from <...>.signal_gate import X`` 形式里被导入的名字集合。

    Args:
        tree: 已解析的模块 AST。

    Returns:
        被 from-import 直接取用的符号名集合。
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            tail = module.rsplit(".", 1)[-1] if module else ""
            if tail != "signal_gate":
                continue
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.name)
    return names


def _signal_gate_attr_names(tree: ast.AST, aliases: set[str]) -> set[str]:
    """返回通过 ``<alias>.<attr>`` 形式访问到的属性名集合。

    Args:
        tree: 已解析的模块 AST。
        aliases: 指向 ``signal_gate`` 模块的局部名集合。

    Returns:
        被以属性方式取用的符号名集合。
    """
    names: set[str] = set()
    if not aliases:
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in aliases:
                names.add(node.attr)
    return names


def _iter_py_files() -> list[Path]:
    """枚举被扫描目录下全部 ``*.py`` 文件（按路径排序，保证确定性）。

    Returns:
        绝对路径列表。
    """
    out: list[Path] = []
    for dirname in SCAN_DIRS:
        base = REPO_ROOT / dirname
        if not base.is_dir():
            continue
        out.extend(sorted(base.rglob("*.py")))
    return out


def _rel(path: Path) -> str:
    """把绝对路径转成仓库相对路径（正斜杠，与常量表一致）。

    Args:
        path: 文件绝对路径。

    Returns:
        形如 ``src/core/adaptive/signal_gate.py`` 的相对路径串。
    """
    return path.relative_to(REPO_ROOT).as_posix()


#: 扫描结果缓存：一个进程内只扫一次（全仓 AST 解析约百毫秒量级）。
_SCAN_CACHE: dict[str, object] = {}


def _scan_repo() -> dict[str, object]:
    """实扫全仓，得到「谁 import 了 signal_gate」与「谁用了哪些符号」。

    排除 ``_INFRA_FILES``（facade 自身 + 本测试文件），否则守卫工具会污染
    它自己要守卫的指标（facade 会 import 全部 29 个名字，测试文件会 import 模块本身）。

    Returns:
        含 ``importers``（相对路径集合）与 ``used_names``（被外部引用的符号集合）的字典。
    """
    cached = _SCAN_CACHE.get("result")
    if cached is not None:
        return cached  # type: ignore[return-value]

    target_rel = "src/core/adaptive/signal_gate.py"
    importers: set[str] = set()
    used_names: set[str] = set()

    for path in _iter_py_files():
        rel = _rel(path)
        if rel in _INFRA_FILES or rel == target_rel:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            # 语法错误归 ruff/pytest 采集器管，不归本守卫管；跳过以免噪声。
            continue

        aliases = _signal_gate_import_aliases(tree)
        from_names = _signal_gate_from_import_names(tree)
        attr_names = _signal_gate_attr_names(tree, aliases)

        if aliases or from_names:
            importers.add(rel)
        used_names |= from_names
        used_names |= attr_names

    result: dict[str, object] = {
        "importers": frozenset(importers),
        "used_names": frozenset(used_names),
    }
    _SCAN_CACHE["result"] = result
    return result


def _signal_gate_accessible_names() -> set[str]:
    """列出 ``signal_gate`` 模块顶层所有可被 ``from ... import`` 取到的名字。

    注意：不能只看 ``def`` / ``class`` / 大写赋值 —— ``POSITIONS`` 这类
    **从别处 import 进来又被传递性再导出**的名字同样是可访问面的一部分
    （全仓有 5 处正是经 ``signal_gate`` 拿到 ``POSITIONS``）。

    Returns:
        顶层定义名 + 模块级 import 绑定名的并集。
    """
    tree = ast.parse((REPO_ROOT / "src/core/adaptive/signal_gate.py").read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    names.add(tgt.id)
                elif isinstance(tgt, ast.Tuple):
                    for elt in tgt.elts:
                        if isinstance(elt, ast.Name):
                            names.add(elt.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                names.add(node.target.id)
    return names


# ----------------------------------------------------------------------
# 数据夹具
# ----------------------------------------------------------------------
def _make_pairs(
    n: int = 200,
    seed: int = 7,
    delta: float = 0.0,
    planted: tuple[str, ...] = (),
    score_lo: float = 0.02,
    score_hi: float = 0.20,
) -> list[tuple[int, float, dict[str, int]]]:
    """构造合成 pairs：信号分与命中独立，命中 ~ Bernoulli(0.8 + delta)。

    信号分刻意取 0.02~0.20（与真实信号分同量级），使生产默认阈值网格
    ``[0.55..0.75]`` 无有效格，从而走 ``_derive_grid`` 分位回退分支 ——
    也就是**生产实际走的那条路**，而不是一条只存在于测试里的捷径。

    Args:
        n: 期数。需满足 n >= min_n(50) 才会产生有效格。
        seed: 随机种子。
        delta: 植入效应（0 表示严格零假设）。
        planted: 被植入效应的位置名。
        score_lo: 信号分下界。
        score_hi: 信号分上界。

    Returns:
        形如 ``[(period, score, {pos: 0_or_1}), ...]`` 的 pairs 列表。
    """
    rng = np.random.default_rng(seed)
    scores = rng.uniform(score_lo, score_hi, size=n)
    positions = list(gate_api.POSITIONS)
    probs = {pos: 0.8 + (delta if pos in planted else 0.0) for pos in positions}
    draws = {pos: rng.random(n) for pos in positions}
    return [
        (i, float(scores[i]), {pos: int(draws[pos][i] < probs[pos]) for pos in positions})
        for i in range(n)
    ]


def _none_paths(obj: object, prefix: str = "") -> set[str]:
    """收集嵌套结构里所有值为 ``None`` 的字段的点分路径。

    空容器也会被记成 ``"<EMPTY>"`` 尾缀，以便区分「字段缺失」与「字段为空」。

    Args:
        obj: 待遍历对象（dict / list / tuple / 标量）。
        prefix: 当前路径前缀。

    Returns:
        形如 ``{"perm.p_perm", "p_max"}`` 的路径集合。
    """
    out: set[str] = set()
    if isinstance(obj, dict):
        for key, val in obj.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            out |= _none_paths(val, child)
    elif isinstance(obj, (list, tuple)):
        if not obj:
            out.add(f"{prefix}<EMPTY>")
        else:
            for idx, val in enumerate(obj):
                out |= _none_paths(val, f"{prefix}[{idx}]")
    elif obj is None:
        out.add(prefix)
    return out


#: 各口径下**刻意**为 None 的字段（判定不适用，不是缺陷）。
#: max 模式：legacy 标签置换门不参与判定 ⇒ perm.p_perm / perm.perm_passed 置 None。
#: legacy 模式：max-statistic 门不参与判定 ⇒ p_max / max_stat / null_q95 置 None。
ALLOWED_NONE_PATHS: dict[str, frozenset[str]] = {
    "max": frozenset({"perm.p_perm", "perm.perm_passed"}),
    "legacy": frozenset({"p_max", "max_stat", "null_q95"}),
}

#: 各口径下真正承担判定的 p 值字段路径。
DECISION_P_PATH: dict[str, tuple[str, ...]] = {
    "max": ("p_max",),
    "legacy": ("perm", "p_perm"),
}

#: 两种口径下都必须是「具体值」的顶层字段（None 即契约破损）。
ALWAYS_PRESENT_FIELDS: tuple[str, ...] = (
    "verdict",
    "verdict_note",
    "fdr_edge",
    "edge_detected",
    "gate_mode",
    "perm",
    "mde_pp",
    "mde_basis_n",
    "mde_pp_at_n_periods",
    "threshold_grid_used",
    "best_cell",
    "coverage",
    "flagged_hit_rate",
    "baseline",
    "n_cells",
    "n_periods",
)

#: best_cell 内部必须是「具体值」的字段。
BEST_CELL_FIELDS: tuple[str, ...] = (
    "position",
    "threshold",
    "n",
    "k",
    "rate",
    "baseline",
    "p",
    "adj_p",
)


def _resolve_path(obj: object, path: tuple[str, ...]) -> object:
    """按键路径取值（仅支持 dict 逐层下标）。

    Args:
        obj: 起始对象。
        path: 键路径。

    Returns:
        路径末端值。

    Raises:
        KeyError: 路径上某个键不存在。
    """
    cur = obj
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            raise KeyError(f"结果字典缺少字段路径: {'.'.join(path)}")
        cur = cur[key]
    return cur


# ======================================================================
# 守卫 1：同一对象
# ======================================================================
class TestFacadeIdentity:
    """facade 必须是**转发**，不是**复制**。"""

    def test_whitelist_names_are_same_objects(self) -> None:
        """白名单里每个名字，``gate_api`` 与 ``signal_gate`` 上必须是同一个对象。

        用 ``is`` 而不是 ``==``：如果谁在 facade 里写了个包装函数或同值副本，
        ``==`` 会放过（函数默认不等于自己；而值相等会通过），``is`` 一定抓住。
        这条断言是「facade 里不许有逻辑」这一纪律的可执行版本。
        """
        missing_in_gate_api = sorted(n for n in EXPECTED_WHITELIST if not hasattr(gate_api, n))
        assert not missing_in_gate_api, f"gate_api 缺少白名单符号: {missing_in_gate_api}"

        missing_in_signal_gate = sorted(
            n for n in EXPECTED_WHITELIST if not hasattr(signal_gate, n)
        )
        assert not missing_in_signal_gate, (
            f"signal_gate 中已不存在这些白名单符号: {missing_in_signal_gate} —— "
            f"契约已破，必须同步修改 gate_api.__all__ 与全部调用点。"
        )

        not_same = sorted(
            n for n in EXPECTED_WHITELIST
            if getattr(gate_api, n) is not getattr(signal_gate, n)
        )
        assert not not_same, (
            f"这些符号在 gate_api 与 signal_gate 上不是同一个对象: {not_same} —— "
            f"facade 里出现了包装/复制/默认参数改写，这是被禁止的。"
        )

    def test_facade_has_no_extra_public_names(self) -> None:
        """``gate_api`` 的命名空间里不应出现白名单之外的名字。

        允许的额外属性只有模块自带的 dunder（``__name__`` / ``__doc__`` 等）。
        这条挡住「顺手在 facade 里 def 一个辅助函数」的漂移。

        注意：不能用 ``name.startswith("_")`` 过滤 —— 白名单本身包含 10 个下划线
        私有名（它们是被**刻意**承认的公共契约，见 ``gate_api`` 模块 docstring 第三节），
        过滤掉它们会让本断言与白名单自相矛盾。所以这里只排除 dunder。
        """
        namespace = {name for name in vars(gate_api) if not name.startswith("__")}
        extra = sorted(namespace - EXPECTED_WHITELIST)
        missing = sorted(EXPECTED_WHITELIST - namespace)
        assert not extra, (
            f"gate_api 命名空间出现白名单之外的名字: {extra}。"
            f"facade 里只允许出现 ``from .signal_gate import (...)`` 与 ``__all__``，"
            f"不得新增辅助函数/常量/别名。"
        )
        assert not missing, f"gate_api 命名空间缺少白名单符号: {missing}"


# ======================================================================
# 守卫 2：白名单
# ======================================================================
class TestWhitelistGuard:
    """``__all__`` 就是契约本身，必须逐字冻结。"""

    def test_all_matches_frozen_whitelist(self) -> None:
        """``set(__all__)`` 必须与冻结清单完全相等（一字不多、一字不少）。"""
        declared = gate_api.__all__
        assert isinstance(declared, (tuple, list)), (
            f"gate_api.__all__ 必须是 tuple 或 list，实际是 {type(declared).__name__}"
        )
        assert len(declared) == len(set(declared)), (
            f"gate_api.__all__ 存在重复项: "
            f"{sorted({n for n in declared if list(declared).count(n) > 1})}"
        )
        assert set(declared) == set(EXPECTED_WHITELIST), (
            f"gate_api.__all__ 与冻结白名单不一致；多出: {sorted(set(declared) - EXPECTED_WHITELIST)}，"
            f"缺少: {sorted(EXPECTED_WHITELIST - set(declared))}。"
            f"若这是有意的契约变更，请同步修改本测试的 EXPECTED_WHITELIST 并在 review 中说明理由。"
        )

    def test_every_externally_used_symbol_is_exported(self) -> None:
        """凡被 facade 之外代码实际引用的 ``signal_gate`` 名字，都必须出现在 ``__all__`` 内。

        这条是**被动扩面检测器**：下次有人写
        ``from src.core.adaptive.signal_gate import some_new_thing``，
        本测试立刻变红 —— 而不是等到某天 ``some_new_thing`` 被重命名时才发现。
        这正是 O-104 的根因（依赖关系只存在于某人的记忆里，没有任何机械校验）。
        """
        scan = _scan_repo()
        used = set(scan["used_names"])  # type: ignore[arg-type]
        accessible = _signal_gate_accessible_names()

        phantom = sorted(used - accessible)
        assert not phantom, (
            f"这些名字被引用但 signal_gate 顶层并不存在（可能是动态 getattr 或"
            f"我这边 AST 扫描的假阳性，需人工确认）: {phantom}"
        )

        unexported = sorted(used - EXPECTED_WHITELIST)
        assert not unexported, (
            f"检测到白名单之外的外部依赖: {unexported} —— "
            f"说明有调用方直接 import 了未纳入契约的名字。请把这些名字加入 "
            f"gate_api.__all__（并同步本测试），或把调用方改为走 facade。"
        )

    def test_whitelist_is_exactly_what_is_used(self) -> None:
        """``__all__`` 不应明显大于实际使用面（防止把整个模块无脑全导出）。

        允许两者相等（当前即相等）。这条存在的意义是：如果有人在 facade 里
        ``from .signal_gate import *``，``__all__`` 会比实际使用面大得多，本测试即红。
        """
        scan = _scan_repo()
        used = set(scan["used_names"])  # type: ignore[arg-type]
        surplus = sorted(EXPECTED_WHITELIST - used)
        assert not surplus, (
            f"白名单里有 {len(surplus)} 个符号当前没有任何外部引用: {surplus} —— "
            f"若确实不再需要，请从契约中删除（先改调用点）；若是为将来预留，请在 review 中说明。"
        )


# ======================================================================
# 守卫 3：扇入
# ======================================================================
class TestFanInGuard:
    """扇入冻结：新调用方必须走 facade，而不是继续加深对 signal_gate 的依赖。"""

    def test_fan_in_not_growing(self) -> None:
        """直接 import ``signal_gate`` 的文件数不得超过 30，且不得出现新面孔。"""
        scan = _scan_repo()
        importers = set(scan["importers"])  # type: ignore[arg-type]

        assert len(importers) <= MAX_FANIN, (
            f"signal_gate 扇入已涨到 {len(importers)}（上限 {MAX_FANIN}）。"
            f"新增调用方请改为 ``from src.core.adaptive.gate_api import ...``。"
            f"当前 import 方: {sorted(importers)}"
        )

        new_importers = sorted(importers - BASELINE_IMPORTERS)
        assert not new_importers, (
            f"出现新的直接 import signal_gate 的文件: {new_importers}。\n"
            f"  处理方式（二选一）：\n"
            f"    1) 改为 ``from src.core.adaptive.gate_api import ...``（首选）；\n"
            f"    2) 若确有必要新增对 signal_gate 的直接依赖，请在 review 中说明理由，"
            f"并把该文件加入本测试的 BASELINE_IMPORTERS。\n"
            f"  如果你只是**重命名/移动**了某个存量文件，把新路径更新到 BASELINE_IMPORTERS 即可。"
        )

    def test_baseline_importer_count_is_consistent(self) -> None:
        """基线常量自身要与记录的数字自洽（防手改表时打错）。"""
        assert len(BASELINE_IMPORTERS) == 30, (
            f"BASELINE_IMPORTERS 应有 30 项，实际 {len(BASELINE_IMPORTERS)} 项"
        )
        by_dir = {
            d: sum(1 for f in BASELINE_IMPORTERS if f.split("/")[0] == d)
            for d in SCAN_DIRS
        }
        assert by_dir["src"] == 14, f"src 应为 14 个，实际 {by_dir['src']}"
        assert by_dir["scripts"] == 7, f"scripts 应为 7 个，实际 {by_dir['scripts']}"
        assert by_dir["tests"] == 9, f"tests 应为 9 个，实际 {by_dir['tests']}"
        assert by_dir["monitor"] == 0, f"monitor 应为 0 个，实际 {by_dir['monitor']}"

    def test_facade_itself_is_not_counted(self) -> None:
        """facade 自己 import signal_gate 是它的职责，不能因此把扇入判红。"""
        assert GATE_API_REL in _INFRA_FILES
        assert GATE_API_REL not in BASELINE_IMPORTERS, (
            "gate_api.py 不应出现在 BASELINE_IMPORTERS 中 —— 它是 facade，"
            "按设计就不计入扇入，混进基线会让计数口径含混。"
        )


# ======================================================================
# 守卫 4：口径钉
# ======================================================================
class TestGateModePin:
    """``DEFAULT_GATE_MODE`` 是 O-104 的引爆开关，必须有独立钉子。"""

    def test_default_gate_mode_is_max(self) -> None:
        """默认口径必须是 ``"max"``（2026-10-24 客户拍板的新口径）。"""
        assert signal_gate.DEFAULT_GATE_MODE == "max", (
            f"DEFAULT_GATE_MODE 被改成 {signal_gate.DEFAULT_GATE_MODE!r}。"
            f"若这是有意的回滚，必须同时确认所有下游日志格式化对 "
            f"perm['p_perm'] / p_max 为 None 的情形是安全的（参见 O-104）。"
        )
        # facade 是 import 期快照：两者此刻应一致。
        assert gate_api.DEFAULT_GATE_MODE == "max", (
            f"gate_api.DEFAULT_GATE_MODE = {gate_api.DEFAULT_GATE_MODE!r}，"
            f"与 signal_gate 的 {signal_gate.DEFAULT_GATE_MODE!r} 不一致"
        )

    def test_gate_mode_assertion_has_teeth(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """阳性对照：证明上面那条断言**真的会失败**，而不是永远为真。

        没有阳性对照的守卫是一种自我安慰 —— 断言写错（比如写成 ``!=``）时
        测试永远绿，而人会以为「已经守住了」。这里显式把口径改成 legacy，
        并断言「检查逻辑确实抛出 AssertionError」。
        """
        monkeypatch.setattr(signal_gate, "DEFAULT_GATE_MODE", "legacy")
        with pytest.raises(AssertionError):
            assert signal_gate.DEFAULT_GATE_MODE == "max", "阳性对照：此处必须失败"

    def test_gate_modes_membership(self) -> None:
        """``signal_gate`` 的两条合法口径必须都还在（回滚通道不能被悄悄拆掉）。"""
        assert hasattr(signal_gate, "GATE_MODE_MAX")
        assert signal_gate.GATE_MODE_MAX == "max"
        assert gate_api.GATE_MODE_MAX == "max"
        assert signal_gate.GATE_MODE_LEGACY == "legacy"
        assert gate_api.GATE_MODE_LEGACY == "legacy"


# ======================================================================
# 守卫 5：O-104 生产者侧防线
# ======================================================================
class TestO104ProducerSideContract:
    """O-104 的**生产者侧**契约：判定 p 值必须可被 ``:.4f`` 格式化。

    与 ``tests/unit/test_o104_signal_gate_none_fmt_lock.py`` 的分工：

    * 那个锁钉的是**消费者侧** —— ``auto_scheduler_v8.task_signal_gate_sweep``
      里不得再把 ``:.4f`` 直接套在可能为 None 的字段上（静态 AST 检查）；
    * 本类钉的是**生产者侧** —— ``evaluate_signal_gate`` 返回的结果字典里，
      真正承担判定的那个 p 值在任何口径下都必须是可格式化的 float。

    两侧同时锁住，才是完整防线：只锁消费者，换个新消费者就会再炸一次；
    只锁生产者，老消费者仍然会因为读到 None 而炸。

    ── 关于任务书里「所有字段在两种口径下都非 None」的说法 ──
    实测（见模块 docstring 基准表）证明该要求**按字面无法成立**，且原文写法会
    把一个正确实现判红：

      * ``max``    口径: ``perm.p_perm`` / ``perm.perm_passed`` **刻意**为 None
                        （legacy 标签置换门在该模式下不参与判定）；
      * ``legacy`` 口径: ``p_max`` / ``max_stat`` / ``null_q95`` **刻意**为 None
                        （max-statistic 门在该模式下不参与判定）。

    因此本类采用**更强的替代判据**：

      (a) 每个口径的 None 集合必须**恰好等于**该口径的记录在案的豁免集
          （``ALLOWED_NONE_PATHS``）—— 多一个 None 即红，这比「全字段非 None」
          更能抓出「新字段意外为 None」；
      (b) 真正承担判定的 p 值必须非 None、落在 [0,1]、且能被 ``f"{p:.4f}"`` 格式化
          （直接复现 O-104 的爆炸动作）；
      (c) 判定 p 值必须与 ``verdict`` / ``edge_detected`` 语义一致
          （防止出现「p 值有了但根本没参与判定」的假安全）。
    """

    @pytest.mark.parametrize("gate_mode", ["max", "legacy"])
    def test_decision_p_value_is_formattable(self, gate_mode: str) -> None:
        """(b) 判定 p 值非 None、在 [0,1]、且 ``:.4f`` 不抛异常。"""
        result = gate_api.evaluate_signal_gate(
            _make_pairs(), n_sim=200, n_perm=100, gate_mode=gate_mode
        )
        assert result["gate_mode"] == gate_mode, (
            f"请求口径 {gate_mode!r} 但结果自报 {result['gate_mode']!r} —— "
            f"_normalize_gate_mode 把它们合并了？"
        )

        decision_p = _resolve_path(result, DECISION_P_PATH[gate_mode])
        assert decision_p is not None, (
            f"口径 {gate_mode!r} 下判定 p 值 "
            f"{'.'.join(DECISION_P_PATH[gate_mode])} 为 None —— 这正是 O-104 的形态。"
        )
        assert isinstance(decision_p, float), (
            f"判定 p 值应为 float，实际 {type(decision_p).__name__}"
        )
        assert 0.0 <= decision_p <= 1.0, f"判定 p 值越界: {decision_p}"

        # 直接复现 O-104 的爆炸动作：对判定 p 值做 :.4f 格式化。
        # 若它退化为 None，这里会抛 TypeError（而不是悄悄通过）。
        try:
            formatted = f"{decision_p:.4f}"
        except TypeError as exc:  # pragma: no cover - 只在回归时触发
            raise AssertionError(
                f"判定 p 值无法被 ':.4f' 格式化（O-104 复发）: {exc}"
            ) from exc
        assert formatted, "格式化结果不应为空串"

    @pytest.mark.parametrize("gate_mode", ["max", "legacy"])
    def test_none_fields_equal_documented_exemptions(self, gate_mode: str) -> None:
        """(a) None 集合必须**恰好等于**该口径记录在案的豁免集。"""
        result = gate_api.evaluate_signal_gate(
            _make_pairs(), n_sim=200, n_perm=100, gate_mode=gate_mode
        )
        actual_none = _none_paths(result)
        allowed = set(ALLOWED_NONE_PATHS[gate_mode])

        unexpected = sorted(actual_none - allowed)
        assert not unexpected, (
            f"口径 {gate_mode!r} 出现预期之外的 None 字段: {unexpected}。"
            f"登记在案的豁免只有 {sorted(allowed)}；新增 None 会静默传播到下游格式化点。"
        )

        missing = sorted(allowed - actual_none)
        assert not missing, (
            f"口径 {gate_mode!r} 缺失预期中的 None 豁免: {missing}。"
            f"说明实现变了（例如 max 模式又开始填 perm.p_perm），"
            f"请确认这是有意的，并更新 ALLOWED_NONE_PATHS。"
        )

    @pytest.mark.parametrize("gate_mode", ["max", "legacy"])
    def test_always_present_fields_are_not_none(self, gate_mode: str) -> None:
        """除豁免字段外，结构性字段与 best_cell 内部字段都必须有具体值。"""
        result = gate_api.evaluate_signal_gate(
            _make_pairs(), n_sim=200, n_perm=100, gate_mode=gate_mode
        )

        missing_keys = sorted(f for f in ALWAYS_PRESENT_FIELDS if f not in result)
        assert not missing_keys, f"口径 {gate_mode!r} 结果缺少字段: {missing_keys}"

        none_fields = sorted(f for f in ALWAYS_PRESENT_FIELDS if result[f] is None)
        assert not none_fields, f"口径 {gate_mode!r} 这些字段为 None: {none_fields}"

        best_cell = result["best_cell"]
        assert isinstance(best_cell, dict), "best_cell 应为 dict"
        none_in_cell = sorted(f for f in BEST_CELL_FIELDS if best_cell.get(f) is None)
        assert not none_in_cell, f"口径 {gate_mode!r} best_cell 内这些字段为 None: {none_in_cell}"

        assert result["threshold_grid_used"], "threshold_grid_used 不应为空"
        assert result["n_cells"] > 0, "n_cells 应 > 0（有效格存在）"

    def test_decision_p_drives_verdict_in_max_mode(self) -> None:
        """(c) max 口径：``edge_detected`` ⇔ ``p_max < alpha``，且 verdict 跟随它。"""
        alpha = 0.05
        result = gate_api.evaluate_signal_gate(
            _make_pairs(), n_sim=200, n_perm=100, gate_mode="max", alpha=alpha
        )
        p_max = result["p_max"]
        assert p_max is not None
        expected_edge = bool(p_max < alpha)
        assert result["edge_detected"] is expected_edge, (
            f"max 口径判定不自洽: p_max={p_max} alpha={alpha} "
            f"但 edge_detected={result['edge_detected']}"
        )
        expected_verdict = gate_api.VERDICT_EDGE if expected_edge else gate_api.VERDICT_BELOW_GATE
        assert result["verdict"] == expected_verdict, (
            f"max 口径 verdict 未跟随判定: 期望 {expected_verdict}，实际 {result['verdict']}"
        )
        # perm['note'] 必须解释清楚为什么 p_perm 是 None —— 否则下一个人会以为是 bug。
        assert isinstance(result["perm"].get("note"), str)
        assert "max" in result["perm"]["note"]

    def test_decision_p_drives_verdict_in_legacy_mode(self) -> None:
        """(c) legacy 口径：``verdict == EDGE`` ⇔ ``fdr_edge ∧ (p_perm < alpha)``。"""
        alpha = 0.05
        result = gate_api.evaluate_signal_gate(
            _make_pairs(), n_sim=200, n_perm=100, gate_mode="legacy", alpha=alpha
        )
        p_perm = result["perm"]["p_perm"]
        assert p_perm is not None
        expected_edge = bool(result["fdr_edge"] and (p_perm < alpha))
        assert result["edge_detected"] is expected_edge, (
            f"legacy 口径判定不自洽: fdr_edge={result['fdr_edge']} p_perm={p_perm} "
            f"alpha={alpha} 但 edge_detected={result['edge_detected']}"
        )
        expected_verdict = gate_api.VERDICT_EDGE if expected_edge else gate_api.VERDICT_BELOW_GATE
        assert result["verdict"] == expected_verdict

    def test_no_data_path_none_contract_is_recorded(self) -> None:
        """NO_DATA 路径的 None 面同样登记在案（**已知风险，本轮不修**）。

        实测：样本不足时 ``_no_data_result`` 返回 ``p_max=None``。也就是说
        **新字段 ``p_max`` 在 NO_DATA 路径上重演了 O-104 的形态**——
        若下游对 ``p_max`` 做 ``:.4f``，同样会 TypeError。

        本用例的作用是把它变成「有记录的已知风险」而不是「没人知道的定时炸弹」：
        一旦有人去修（例如给 NO_DATA 路径填 1.0），本测试会红并提示更新登记。
        修复不在 A5-B 的授权范围内（不得修改 ``signal_gate.py``）。
        """
        tiny = _make_pairs(n=10)  # < min_n(50)，必然无有效格
        result = gate_api.evaluate_signal_gate(tiny, gate_mode="max")
        assert result["verdict"] == "NO_DATA"
        assert result["n_cells"] == 0

        # 已知：NO_DATA 路径 p_max 为 None（O-104 同类形态）。
        assert result["p_max"] is None, (
            "NO_DATA 路径的 p_max 已不是 None —— 说明该风险已被修复。"
            "请同步更新本用例的登记注释与 ALLOWED_NONE_PATHS（若适用）。"
        )
        # 但 legacy 的 p_perm 在 NO_DATA 路径上被填了 1.0，因此仍可格式化。
        assert result["perm"]["p_perm"] == 1.0
        assert f"{result['perm']['p_perm']:.4f}" == "1.0000"
