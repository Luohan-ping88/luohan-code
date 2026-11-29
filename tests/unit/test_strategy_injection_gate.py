"""Regression tests for production strategy injection evidence gates.

【2026-09-25 O-13 方案B1·客户全权授权】margin_robust 语义升级为 B1 判据：
  margin_robust = (winner.wins > runner.wins) or (winner.wins == runner.wins and margin >= eps)
即「与 winner 的 (wins, mean) 字典序选择规则对齐」：wins 严格胜出即视为差值稳健，
wins 并列时才要求均值差 >= eps。消费端门槛表达式（robust ∧ margin_robust ∧
n_windows>=2）结构不变，margin_robust 字段语义随生成端自然更新。
"""

import json

import pytest


# ---------------------------------------------------------------------------
# 工具：构造 all_results（策略×窗口 top8 得分矩阵）
# ---------------------------------------------------------------------------
def _build_all_results(per_window_scores):
    """per_window_scores: {window: {strategy_name: top8_accuracy}} → all_results."""
    return [
        {
            "window": w,
            "result": {
                "strategies": {
                    name: {"success": True, "overall": {"top8_accuracy": score}}
                    for name, score in scores.items()
                }
            },
        }
        for w, scores in per_window_scores.items()
    ]


def _make_scheduler():
    import src.app.auto_scheduler_v8 as scheduler_module

    return object.__new__(scheduler_module.AutoSchedulerV8)


def _write_ds(tmp_path, ds):
    (tmp_path / "deep_strategy_optimization.json").write_text(
        json.dumps(ds, ensure_ascii=False), encoding="utf-8"
    )


def _fused_cfg():
    return {
        "name": "fused_multiwindow",
        "model_weights": {"stacking": 0.5, "voting": 0.5},
        "ensemble_method": "weighted_average",
        "feature_selection": "all",
        "fusion_details": {"dominant_strategy": "default"},
    }


# ---------------------------------------------------------------------------
# 消费端门槛（_resolve_selected_strategy_config）
# ---------------------------------------------------------------------------
def test_strategy_resolution_rejects_single_window_candidate(tmp_path, monkeypatch):
    import src.app.auto_scheduler_v8 as scheduler_module

    class FakeEvaluator:
        def define_strategies(self):
            return {
                "candidate": {
                    "model_weights": {"stacking": 1.0},
                    "ensemble_method": "weighted_average",
                    "feature_selection": "all",
                }
            }

    scheduler_module.StrategyEvaluator = (
        FakeEvaluator if hasattr(scheduler_module, "StrategyEvaluator") else None
    )
    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    (tmp_path / "deep_strategy_optimization.json").write_text(
        json.dumps(
            {
                "best_strategy": "candidate",
                "robust": True,
                "margin_robust": False,
                "selection_basis": "single_window",
                "cross_window_analysis": {"n_windows": 1, "margin": 0.001},
            }
        ),
        encoding="utf-8",
    )

    scheduler = object.__new__(scheduler_module.AutoSchedulerV8)
    assert scheduler._resolve_selected_strategy_config() is None


# 【B1 用例①】wins 严格胜出 + margin<0 → margin_robust=True、门槛通过
def test_b1_wins_strict_majority_passes_even_with_negative_margin(
    tmp_path, monkeypatch
):
    import src.app.auto_scheduler_v8 as scheduler_module

    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    monkeypatch.setenv("PL5_USE_FUSED_STRATEGY", "1")
    scheduler = _make_scheduler()

    # 3 窗：A 胜 2 窗但均值低于 B（margin<0）——旧判据下恒拒，B1 下应通过
    all_results = _build_all_results(
        {
            15: {"A": 0.90, "B": 0.80},
            25: {"A": 0.90, "B": 0.80},
            35: {"A": 0.50, "B": 0.90},
        }
    )
    selection = scheduler._select_strategy_cross_window(all_results, [15, 25, 35])

    assert selection["best_strategy_name"] == "A"
    assert selection["wins"] == 2
    assert selection["robust"] is True
    # B1 核心：wins 严格胜出 → margin_robust=True（尽管 margin ≈ -0.067 < 0）
    assert selection["margin_robust"] is True
    assert selection["cross_window_analysis"]["margin"] < 0

    # 消费端：门槛（robust ∧ margin_robust ∧ n_windows>=2）应通过 → 返回融合配置
    _write_ds(
        tmp_path,
        {
            "best_strategy": "A",
            "robust": selection["robust"],
            "margin_robust": selection["margin_robust"],
            "selection_basis": selection["selection_basis"],
            "cross_window_analysis": selection["cross_window_analysis"],
            "fused_strategy": _fused_cfg(),
        },
    )
    cfg = scheduler._resolve_selected_strategy_config()
    assert cfg is not None
    assert cfg["name"] == "fused_multiwindow"
    assert cfg["evidence"]["margin_robust"] is True


# 【B1 用例②】wins 并列 + margin>=eps → 通过
def test_b1_wins_tie_with_sufficient_margin_passes(tmp_path, monkeypatch):
    import src.app.auto_scheduler_v8 as scheduler_module

    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    monkeypatch.setenv("PL5_USE_FUSED_STRATEGY", "1")
    scheduler = _make_scheduler()

    # 2 窗各胜 1 窗（wins 并列），A 跨窗口均值高 0.05（>= eps=0.005）
    all_results = _build_all_results(
        {
            15: {"A": 0.90, "B": 0.70},
            25: {"A": 0.80, "B": 0.90},
        }
    )
    selection = scheduler._select_strategy_cross_window(all_results, [15, 25])

    assert selection["best_strategy_name"] == "A"
    assert selection["cross_window_analysis"]["margin"] >= 0.005
    assert selection["robust"] is True  # min_wins=(2+1)//2=1
    # B1：wins 并列 → 回退均值差判据，margin>=eps → margin_robust=True
    assert selection["margin_robust"] is True

    _write_ds(
        tmp_path,
        {
            "best_strategy": "A",
            "robust": selection["robust"],
            "margin_robust": selection["margin_robust"],
            "selection_basis": selection["selection_basis"],
            "cross_window_analysis": selection["cross_window_analysis"],
            "fused_strategy": _fused_cfg(),
        },
    )
    cfg = scheduler._resolve_selected_strategy_config()
    assert cfg is not None
    assert cfg["name"] == "fused_multiwindow"


# 【B1 用例③】wins 并列 + margin<eps → 拒绝
def test_b1_wins_tie_with_insufficient_margin_rejected(tmp_path, monkeypatch):
    import src.app.auto_scheduler_v8 as scheduler_module

    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    scheduler = _make_scheduler()

    # 2 窗各胜 1 窗，A 均值仅高 0.002（< eps=0.005）→ 临界抖动，拒绝
    all_results = _build_all_results(
        {
            15: {"A": 0.90, "B": 0.80},
            25: {"A": 0.804, "B": 0.90},
        }
    )
    selection = scheduler._select_strategy_cross_window(all_results, [15, 25])

    assert selection["best_strategy_name"] == "A"
    assert 0 < selection["cross_window_analysis"]["margin"] < 0.005
    # B1：wins 并列且 margin<eps → margin_robust=False
    assert selection["margin_robust"] is False

    _write_ds(
        tmp_path,
        {
            "best_strategy": "A",
            "robust": selection["robust"],
            "margin_robust": selection["margin_robust"],
            "selection_basis": selection["selection_basis"],
            "cross_window_analysis": selection["cross_window_analysis"],
            "fused_strategy": _fused_cfg(),
        },
    )
    assert scheduler._resolve_selected_strategy_config() is None


# 【B1 用例④】robust=False → 仍拒绝（B1 不放松一致性闸门）
def test_b1_does_not_relax_robust_gate(tmp_path, monkeypatch):
    import src.app.auto_scheduler_v8 as scheduler_module

    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    scheduler = _make_scheduler()

    # 3 窗三方各胜 1 窗：winner wins=1 < min_wins=2 → robust=False，即使
    # margin>eps（mean 排序兜底胜出）也必须拒绝。
    all_results = _build_all_results(
        {
            15: {"A": 0.95, "B": 0.10, "C": 0.10},
            25: {"A": 0.10, "B": 0.95, "C": 0.10},
            35: {"A": 0.10, "B": 0.10, "C": 0.95},
        }
    )
    selection = scheduler._select_strategy_cross_window(all_results, [15, 25, 35])

    assert selection["wins"] == 1
    assert selection["robust"] is False
    _write_ds(
        tmp_path,
        {
            "best_strategy": "A",
            "robust": selection["robust"],
            "margin_robust": True,  # 即使 B1 margin_robust=True，robust=False 仍拒
            "selection_basis": selection["selection_basis"],
            "cross_window_analysis": selection["cross_window_analysis"],
            "fused_strategy": _fused_cfg(),
        },
    )
    assert scheduler._resolve_selected_strategy_config() is None


# ---------------------------------------------------------------------------
# 【O-5 方案A】deep_strategy 测试窗口配置化（默认 [15, 25, 35]）
# ---------------------------------------------------------------------------
def test_deep_strategy_windows_default_when_config_missing():
    scheduler = _make_scheduler()
    scheduler.config = {}
    assert scheduler._get_deep_strategy_test_windows() == [15, 25, 35]


def test_deep_strategy_windows_explicit_config_honored():
    scheduler = _make_scheduler()
    scheduler.config = {"deep_strategy_test_windows": [15, 20, 25, 30, 35]}
    assert scheduler._get_deep_strategy_test_windows() == [15, 20, 25, 30, 35]


@pytest.mark.parametrize(
    "bad_cfg",
    [
        None,  # 缺失
        [],  # 空 list
        "15,25",  # 非 list
        [15],  # 长度 < 2
        [15, -25],  # 非正整数
        [15, 25.5],  # 元素非 int
        [True, False],  # bool 元素（bool 是 int 子类，须拒绝）
    ],
)
def test_deep_strategy_windows_invalid_config_falls_back_to_default(bad_cfg):
    scheduler = _make_scheduler()
    scheduler.config = {} if bad_cfg is None else {"deep_strategy_test_windows": bad_cfg}
    assert scheduler._get_deep_strategy_test_windows() == [15, 25, 35]


# 【O-5 × B1 交互】3 窗配置下 B1 判据计算正确：winner wins 2/3、runner wins 1 → 通过
def test_b1_interacts_correctly_with_three_window_config():
    scheduler = _make_scheduler()
    scheduler.config = {"deep_strategy_test_windows": [15, 25, 35]}
    windows = scheduler._get_deep_strategy_test_windows()
    assert windows == [15, 25, 35]

    all_results = _build_all_results(
        {
            15: {"A": 0.90, "B": 0.80},
            25: {"A": 0.85, "B": 0.82},
            35: {"A": 0.60, "B": 0.88},
        }
    )
    selection = scheduler._select_strategy_cross_window(all_results, windows)

    n = len(windows)
    assert n == 3
    assert selection["cross_window_analysis"]["min_wins_for_consensus"] == 2  # (3+1)//2
    assert selection["wins"] == 2
    assert selection["robust"] is True
    assert selection["margin_robust"] is True  # B1: wins 2 > 1
    # 门槛 n_windows>=2 在 3 窗下满足
    assert n >= 2
    assert selection["robust"] and selection["margin_robust"] and n >= 2
