"""P1-3 任务图契约（2026-12-15 第三十一轮）。

锁死三件事，防止“静默改链”回归：
  1. **主链存在性**：生产配置下 `custom_tasks` 必须恰好是 30 步且顺序固定
     （2026-12-15 起新增第 0 步 `math_theory`：数学理论阶段）；
     全关闭配置退化为 16 步核心链，全开启配置为 31 步（lateral_supply 追加）。
  2. **依赖无环**：`_build_task_dependencies()` 产出的图必须是无环 DAG，
     且不指向已关闭任务、键集合严格等于当前主链集合。
  3. **主链全覆盖**：主链每一步都有可调用处理器；除入口任务（math_theory / data_fetch）
     外无孤儿任务；每条依赖在 `custom_tasks` 中排在消费方之前（run_full_pipeline 严格按该
     顺序执行，DEP-GATE 只按“上游失败”阻断，不会因顺序错位而等待）。

math_theory **刻意不进入任何下游依赖**：数学阶段超时/失败必须不阻断日循环
（handler 恒返回 True），因此 data_fetch 的依赖仍为空，二者都是合法入口。

构造实例一律 `__new__` 跳过重型 `__init__`，orchestrator 置 None ⇒ 不读写任何运行态文件。
"""

import json
from pathlib import Path

import pytest

from src.app.auto_scheduler_v8 import AutoSchedulerV8

ROOT = Path(__file__).resolve().parents[2]

# 无条件核心链（代码字面量，与任何 config 开关无关）
CORE_CHAIN = [
    "data_fetch",
    "reconcile_archive",
    "evaluation",
    "optimization",
    "training",
    "self_evolve",
    "incremental_training",
    "first_prediction_verification",
    "second_prediction_verification",
    "third_prediction_verification",
    "deep_strategy_optimization",
    "prediction_preview",
    "final_prediction",
    "final_prediction_verification",
    "pre_sale_prediction",
    "send_report",
]

# 生产配置（config/scheduler_config_v8.json）实测主链（2026-12-15 与本文件同轮盘点）
PROD_CHAIN = [
    "math_theory",
    "data_fetch",
    "process_monitor",
    "reconcile_archive",
    "continuous_review",
    "evaluation",
    "optimization",
    "training",
    "self_evolve",
    "incremental_training",
    "first_prediction_verification",
    "second_prediction_verification",
    "third_prediction_verification",
    "deep_strategy_optimization",
    "prediction_preview",
    "final_prediction",
    "final_prediction_verification",
    "pre_sale_prediction",
    "research_sweep",
    "send_report",
    "signal_gate_sweep",
    "horizon_drift_sweep",
    "oc_decision_sweep",
    "direction_admission_shadow",
    "learning_artifact_sweep",
    "lockbox_sweep",
    "learning_contract",
    "supervisor_sweep",
    "auto_action_sweep",
    "observability_center_sweep",
]

# 全开启（含默认关闭的 lateral_supply / signal_gate / process_monitor / continuous_review）
ALL_ON_CHAIN = [
    "math_theory",
    "data_fetch",
    "process_monitor",
    "reconcile_archive",
    "continuous_review",
    "evaluation",
    "optimization",
    "training",
    "self_evolve",
    "incremental_training",
    "first_prediction_verification",
    "second_prediction_verification",
    "third_prediction_verification",
    "deep_strategy_optimization",
    "prediction_preview",
    "final_prediction",
    "final_prediction_verification",
    "pre_sale_prediction",
    "research_sweep",
    "send_report",
    "signal_gate_sweep",
    "lateral_supply",
    "horizon_drift_sweep",
    "oc_decision_sweep",
    "direction_admission_shadow",
    "learning_artifact_sweep",
    "lockbox_sweep",
    "learning_contract",
    "supervisor_sweep",
    "auto_action_sweep",
    "observability_center_sweep",
]

# 代码默认 True 的六个开关（配置缺键即挂链），"全关闭"场景必须显式置 False
_DEFAULT_ON_KEYS = [
    "learning_artifact_sweep",
    "prospective_lockbox",
    "learning_contract",
    "supervisory_subsystem",
    "closed_loop_auto_action",
    "observability_center",
]

_CONDITIONAL_KEYS = _DEFAULT_ON_KEYS + [
    "research_sweep",
    "signal_gate",
    "lateral_supply",
    "horizon_drift",
    "oc_decision",
    "direction_admission_shadow",
    "continuous_review",
    "process_monitor",
    "math_theory_phase",
]


def _build(config: dict) -> AutoSchedulerV8:
    """仅注入 config，构建主链与依赖图；不触碰 orchestrator / 状态文件。"""
    sched = AutoSchedulerV8.__new__(AutoSchedulerV8)
    sched.config = config
    sched.orchestrator = None
    sched.task_map = {}
    sched.custom_tasks = []
    sched._custom_tasks = []
    sched._build_task_map()
    return sched


def _all_off() -> dict:
    return {k: {"enabled": False} for k in _CONDITIONAL_KEYS}


def _all_on() -> dict:
    return {k: {"enabled": True} for k in _CONDITIONAL_KEYS}


def _prod() -> dict:
    return json.loads((ROOT / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8"))


# ── 不变量检查器（抽成纯函数，便于负对照证明“门有区分力”）──
def _missing_handlers(chain, task_map) -> list[str]:
    return [t for t in chain if t not in task_map]


def _dangling_deps(deps, active) -> dict[str, list[str]]:
    out = {t: [d for d in ds if d not in active] for t, ds in deps.items()}
    return {t: ds for t, ds in out.items() if ds}


def _find_cycle(deps) -> list[str] | None:
    WHITE, GREY, BLACK = 0, 1, 2
    color = {t: WHITE for t in deps}

    def dfs(node: str, stack: list[str]) -> list[str] | None:
        color[node] = GREY
        for dep in deps.get(node, []):
            if dep not in color:
                continue
            if color[dep] == GREY:
                return stack[stack.index(dep) :] + [dep]
            if color[dep] == WHITE:
                hit = dfs(dep, stack + [dep])
                if hit:
                    return hit
        color[node] = BLACK
        return None

    for task in deps:
        if color[task] == WHITE:
            hit = dfs(task, [task])
            if hit:
                return hit
    return None


def _order_violations(chain, deps) -> list[tuple[str, str]]:
    pos = {t: i for i, t in enumerate(chain)}
    return [
        (t, d) for t, ds in deps.items() for d in ds if d in pos and pos[d] >= pos[t]
    ]


def _orphans(deps) -> list[str]:
    return [t for t, ds in deps.items() if t not in ("data_fetch", "math_theory") and not ds]


@pytest.fixture(scope="module")
def prod_sched() -> AutoSchedulerV8:
    return _build(_prod())


class TestChainExistence:
    def test_production_chain_is_exactly_30_steps(self, prod_sched):
        assert prod_sched.custom_tasks == PROD_CHAIN, (
            "生产主链结构变化：如为有意调整，请同步更新本契约与 docs/analysis 记录；"
            f"实际={prod_sched.custom_tasks}"
        )

    def test_math_theory_is_first_step(self, prod_sched):
        # 数学理论阶段必须最先执行（在 data_fetch/训练/预测之前产出可复核输入）
        assert prod_sched.custom_tasks[0] == "math_theory"
        assert prod_sched.task_dependencies["math_theory"] == []
        # 且 data_fetch 不依赖它（超时/失败不得阻断日循环）
        assert prod_sched.task_dependencies["data_fetch"] == []

    def test_math_theory_disabled_restores_chain(self):
        cfg = _prod()
        cfg["math_theory_phase"] = {"enabled": False}
        assert _build(cfg).custom_tasks == [t for t in PROD_CHAIN if t != "math_theory"]

    def test_all_off_degrades_to_core_16(self):
        assert _build(_all_off()).custom_tasks == CORE_CHAIN

    def test_all_on_is_31_steps_with_lateral_supply(self):
        assert _build(_all_on()).custom_tasks == ALL_ON_CHAIN

    def test_insertion_anchors(self):
        chain = _build(_all_on()).custom_tasks
        assert chain[0] == "math_theory"  # 第 0 步：数学理论阶段
        assert chain[1] == "data_fetch"
        assert chain[2] == "process_monitor"  # 锚 data_fetch+1（治理门同周期证据）
        assert chain[chain.index("continuous_review") - 1] == "reconcile_archive"  # 对账之后
        assert chain[chain.index("research_sweep") + 1] == "send_report"  # 交付之前沉淀证据
        assert chain[-1] == "observability_center_sweep"  # OC 快照永远收尾
        for t in ("send_report",):
            assert chain.index(t) < chain.index("signal_gate_sweep")


class TestHandlerCoverage:
    def test_every_chain_task_has_callable_handler(self, prod_sched):
        assert _missing_handlers(prod_sched.custom_tasks, prod_sched.task_map) == []

    def test_handler_registry_covers_all_on_chain(self):
        sched = _build(_all_on())
        assert _missing_handlers(sched.custom_tasks, sched.task_map) == []


class TestDependencyGraph:
    @pytest.mark.parametrize("cfg_factory", [_prod, _all_on, _all_off])
    def test_keys_equal_active_tasks(self, cfg_factory):
        sched = _build(cfg_factory())
        assert set(sched.task_dependencies) == set(sched.custom_tasks)

    @pytest.mark.parametrize("cfg_factory", [_prod, _all_on, _all_off])
    def test_no_dependency_points_to_inactive_task(self, cfg_factory):
        sched = _build(cfg_factory())
        assert _dangling_deps(sched.task_dependencies, set(sched.custom_tasks)) == {}

    @pytest.mark.parametrize("cfg_factory", [_prod, _all_on, _all_off])
    def test_graph_is_acyclic(self, cfg_factory):
        assert _find_cycle(_build(cfg_factory()).task_dependencies) is None

    @pytest.mark.parametrize("cfg_factory", [_prod, _all_on, _all_off])
    def test_dependency_precedes_consumer_in_chain_order(self, cfg_factory):
        sched = _build(cfg_factory())
        assert _order_violations(sched.custom_tasks, sched.task_dependencies) == []

    @pytest.mark.parametrize("cfg_factory", [_prod, _all_on, _all_off])
    def test_no_orphan_except_entry(self, cfg_factory):
        assert _orphans(_build(cfg_factory()).task_dependencies) == []

    def test_delivery_depends_only_on_core_chain(self, prod_sched):
        assert prod_sched.task_dependencies["send_report"] == ["pre_sale_prediction"]

    def test_learning_contract_after_key_evidence(self, prod_sched):
        deps = prod_sched.task_dependencies["learning_contract"]
        assert deps == ["self_evolve", "evaluation"]
        pos = {t: i for i, t in enumerate(prod_sched.custom_tasks)}
        assert all(pos[d] < pos["learning_contract"] for d in deps)

    def test_oc_sweep_after_supervisor_and_auto_action(self, prod_sched):
        # O-111②: OC 快照若早于监督任务，pipeline.healthy 会结构性恒 False
        deps = prod_sched.task_dependencies["observability_center_sweep"]
        assert set(deps) == {"send_report", "supervisor_sweep", "auto_action_sweep"}


class TestNegativeControls:
    """负对照：证明上述检查器对真实违约有区分力，而不是恒真。"""

    def test_cycle_is_detected(self):
        assert _find_cycle({"a": ["b"], "b": ["c"], "c": ["a"]}) is not None

    def test_order_violation_is_detected(self):
        chain = ["a", "b"]
        assert _order_violations(chain, {"a": ["b"], "b": []}) == [("a", "b")]

    def test_dropped_handler_is_detected(self):
        assert _missing_handlers(["a"], {}) == ["a"]

    def test_dangling_dependency_is_detected(self):
        assert _dangling_deps({"a": ["gone"]}, {"a"}) == {"a": ["gone"]}

    def test_orphan_is_detected(self):
        assert _orphans({"data_fetch": [], "sweep": []}) == ["sweep"]

    def test_chain_mutation_would_break_existence_lock(self):
        # 模拟“静默删链”：从生产链移除 send_report 后，存在性断言必然不成立
        sched = _build(_prod())
        sched.custom_tasks = [t for t in sched.custom_tasks if t != "send_report"]
        assert sched.custom_tasks != PROD_CHAIN

