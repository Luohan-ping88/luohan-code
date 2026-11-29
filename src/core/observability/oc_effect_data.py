"""OC effect_data 只读组装器（P0-1，ADR-03 缺口②）。

为双门提供 effect_data：
- 门一 ``pairs`` = ``[(period, s, {pos: hit}), ...]``
- 门二 ``paired_diffs`` = ``[cand_hit - base_hit, ...]`` ∈ {-1,0,+1}

纪律：
- **纯只读、无前视**：门一复用 ``signal_gate.build_historical_pairs()``（读 history/archive/
  raw_model_scores，标签仅来自开奖后真值，不进特征）；门二复用 ``strategy_evaluator``
  的 held-out 前缀记忆化回测（无前视）。
- **可注入**：以 ``EffectDataProvider`` Protocol 解耦，测试可注入合成 provider。
- **fail-closed**：任何缺失输入（df_raw / feature_cols / evaluator / 权重文件）→ 返回空
  ⇒ 双门 NO_DATA ⇒ 不回写（绝不零填充绕过门）。

铁律：不 import monitor.*；纯 stdlib（重模块仅在方法内 lazy import）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol, runtime_checkable


@runtime_checkable
class EffectDataProvider(Protocol):
    """effect_data 提供者接口。"""

    def pairs(self, actuator: str) -> list:
        """门一输入：``[(period, s, {pos: hit}), ...]``。"""
        ...

    def paired_diffs(self, actuator: str) -> list:
        """门二输入：``[cand_hit - base_hit, ...]``（∈ {-1,0,+1}）。"""
        ...


class NullEffectDataProvider:
    """fail-closed：恒空（与改造前行为一致，双门 NO_DATA → 不回写）。"""

    #: W2：门二候选覆盖度标注（恒空 ⇒ 未接数据源）
    last_gate2_status = "no_data_transient"
    last_gate2_reason = "null provider（未接数据源）"

    def pairs(self, actuator: str) -> list:
        return []

    def paired_diffs(self, actuator: str) -> list:
        return []


class Gate2Status:
    """W2：门二候选**覆盖度**四态（只读标注，**不参与放行判定**）。

    存在的理由：把「没测」与「没法测/测不出」区分开，避免把结构性不适用渲染成
    "已测且无效应"（违反 ADR-01「保守优先」）。

      * ``WIRED``：已接线且有真实 6 模型权重候选（``regret`` / ``ensemble_weights``）。
      * ``NOT_WIRED``：**有权重型候选但本路径未接线物化**（``experience_replay`` 的
        ``decisions[]`` 权重增量）—— 诚实声明缺口，不冒充"无数据"。
      * ``NOT_APPLICABLE``：**结构性不适用**（``regime`` 的 top-8 集合覆盖 /
        ``orientation_head`` 的 Δ 修正）：候选**不是权重向量**，廉价门二的"权重重组"
        路径在数学上不适用。**硬造代理 = 捏造被检验对象 ⇒ 明令禁止**。
      * ``NO_DATA_TRANSIENT``：已接线但文件缺失/为空/融合输入不全（可恢复的**瞬时**缺数据）。
    """

    WIRED = "wired"
    NOT_WIRED = "not_wired"
    NOT_APPLICABLE = "not_applicable_no_weight_candidate"
    NO_DATA_TRANSIENT = "no_data_transient"


#: W2：候选**非权重向量** ⇒ 廉价门二路径结构性不适用（原因必须机器可读 + 人类可读）
_NO_WEIGHT_CANDIDATE: dict[str, str] = {
    "regime": (
        "候选为 trailing-R 热号 top-8 集合覆盖（regime_exploiter.candidate_top8），非 6 模型"
        "权重向量 ⇒ 权重重组路径在数学上不适用；且当前休眠（active=false，候选为空）"
    ),
    "orientation_head": (
        "候选为逐位 Δ 修正 p∝p_base·exp(w·Δ)（非 6 模型权重向量）⇒ 不适用；"
        "且为影子/关闭态（enabled=false、apply_weight=0）"
    ),
}

#: W2：**有权重型候选但本路径未接线**（诚实声明缺口，不冒充 no_data）
_NOT_WIRED_CANDIDATE: dict[str, str] = {
    "experience_replay": (
        "候选为 experience_replay_policy.decisions[] 的 6 模型权重增量（可经 "
        "enhanced_predictor._apply_replay_weight_decisions 物化），但本只读巡检路径"
        "**未接线**物化器 —— 避免把重模型栈拉进巡检（实测导入 1.85s）。"
        "覆盖缺口已在 ADR-06 §2/§8 记录，接线属后续可选立项"
    ),
}


def _fuse_dists(dists: dict, weights: dict) -> list | None:
    """按权重融合 6 模型 10 维分布 → 归一化 10 维。缺任一模型或权重和≤0 → ``None``。"""
    total = 0.0
    fused = [0.0] * 10
    for k, w in weights.items():
        d = dists.get(k)
        if not isinstance(d, (list, tuple)) or len(d) != 10:
            return None
        wf = float(w)
        total += wf
        for i in range(10):
            fused[i] += wf * float(d[i])
    if total <= 0:
        return None
    return [v / total for v in fused]


def _top8(dist) -> set | None:
    """10 维分布的 top-8 索引集合（并列按索引序，稳定）。"""
    if not dist:
        return None
    return set(sorted(range(len(dist)), key=lambda i: -dist[i])[:8])


class FileBackedEffectDataProvider:
    """只读 provider：门一复用 ``build_historical_pairs()``；门二按执行器读候选权重算命中差。

    - ``paired_diffs``（**廉价/默认**）：用 ``raw_model_scores.jsonl`` 逐期 6 模型分布按
      base/cand 权重**重组** → 零拟合、秒级、无泄漏，直接度量「权重改动」效应。
    - ``paired_diffs_full``（**重活/opt-in**）：注入 ``evaluator``/``df_raw``/``feature_cols``
      做 held-out 拟合回测（实测 >15min，慎用）。
    """

    # 候选权重来源：执行器 -> (日志文件, 取值路径)
    _WEIGHT_FILES: dict[str, tuple[str, tuple[str, ...]]] = {
        "ensemble_weights": ("applied_strategy_weights.json", ("weights",)),
        "regret": ("regret_weights.json", ("weights",)),
    }

    def __init__(
        self,
        repo_root,
        *,
        evaluator=None,
        df_raw=None,
        feature_cols=None,
        test_window: int = 20,
    ):
        self.repo_root = Path(repo_root)
        self._evaluator = evaluator
        self._df_raw = df_raw
        self._feature_cols = feature_cols
        self._test_window = int(test_window)
        # W2：门二候选覆盖度标注（由 paired_diffs 写入；oc_control 读入 detail.gate2_status）
        self.last_gate2_status = None
        self.last_gate2_reason = None

    # -- 门一 ---------------------------------------------------------------
    def pairs(self, actuator: str) -> list:
        """门一：复用 signal_gate 的真实历史对（共享集成信号）。任何异常 fail-closed 返回 []。"""
        try:
            from src.core.adaptive.signal_gate import build_historical_pairs
            return build_historical_pairs()
        except Exception:
            return []

    # -- 门二 ---------------------------------------------------------------
    def _cand_weights(self, actuator: str):
        spec = self._WEIGHT_FILES.get(actuator)
        if spec is None:
            return None
        fname, keys = spec
        try:
            obj = json.loads((self.repo_root / "logs" / fname).read_text(encoding="utf-8"))
        except Exception:
            return None
        node = obj
        for k in keys:
            if isinstance(node, dict) and k in node:
                node = node[k]
            else:
                return None
        if isinstance(node, dict) and node:
            try:
                return {str(k): float(v) for k, v in node.items()}
            except (TypeError, ValueError):
                return None
        return None

    def _cand_weights_with_status(self, actuator: str):
        """W2：``(weights, status, reason)`` —— 在 ``_cand_weights`` 之上补**覆盖度**语义。

        只读、零副作用；**不扩展** ``_WEIGHT_FILES``（扩面须另立项：新统计量口径 + 预注册）。
        优先级：非权重候选 > 未接线 > 已登记取值 > 瞬时缺数据。
        """
        if actuator in _NO_WEIGHT_CANDIDATE:
            return None, Gate2Status.NOT_APPLICABLE, _NO_WEIGHT_CANDIDATE[actuator]
        if actuator in _NOT_WIRED_CANDIDATE:
            return None, Gate2Status.NOT_WIRED, _NOT_WIRED_CANDIDATE[actuator]
        if actuator not in self._WEIGHT_FILES:
            return None, Gate2Status.NOT_APPLICABLE, "未登记的执行器（无 6 模型权重候选来源）"
        w = self._cand_weights(actuator)
        if not w:
            return None, Gate2Status.NO_DATA_TRANSIENT, "候选权重文件缺失/为空（瞬时缺数据）"
        return w, Gate2Status.WIRED, "6 模型权重向量（绝对档，_WEIGHT_FILES 登记）"

    def paired_diffs(self, actuator: str) -> list:
        """**廉价门二**（零拟合、秒级、无泄漏）：``raw_model_scores.jsonl`` 逐期 6 模型分布
        按 base/cand 权重重组 → top-8 → 命中差（∈ {-1,0,+1}）。

        数据源复用 ``signal_gate._load_raw_model_dists``（逐期开奖前 6 模型分布，无前视）+
        ``_load_history``（开奖后真值标签）。base = ``DEFAULT_MODEL_WEIGHTS``。
        缺候选权重 / 数据源 → fail-closed 返回 ``[]``。

        W2：同时把候选覆盖度写入 ``last_gate2_status`` / ``last_gate2_reason``
        （调用方据此在 ``detail.gate2_status`` 上区分"不适用/未接线"与"瞬时无数据"）。
        """
        cand, status, reason = self._cand_weights_with_status(actuator)
        self.last_gate2_status = status
        self.last_gate2_reason = reason
        if not cand:
            return []
        try:
            from src.core.adaptive.signal_gate import _load_history, _load_raw_model_dists
            from src.core.self_learn_guidance.constants import DEFAULT_MODEL_WEIGHTS
        except Exception:
            return []
        try:
            raw = _load_raw_model_dists()   # {period: {pos: {model: [10]}}}
            hist = _load_history()          # {period: {pos: digit}}
        except Exception:
            return []
        base = DEFAULT_MODEL_WEIGHTS
        diffs: list[float] = []
        for period, by_pos in raw.items():
            actual_by_pos = hist.get(period)
            if not actual_by_pos:
                continue
            for pos, dists in by_pos.items():
                if pos not in actual_by_pos:
                    continue
                b = _top8(_fuse_dists(dists, base))
                c = _top8(_fuse_dists(dists, cand))
                if b is None or c is None:
                    continue
                actual = actual_by_pos[pos]
                diffs.append(float((1 if actual in c else 0) - (1 if actual in b else 0)))
        return diffs

    def paired_diffs_full(self, actuator: str) -> list:
        """**重活**门二（实测 >15min，慎用）：注入 evaluator/df_raw/feature_cols 做 held-out 拟合回测。

        缺 evaluator / df_raw / feature_cols / 候选权重 → fail-closed 返回 ``[]``。
        """
        if self._evaluator is None or self._df_raw is None or self._feature_cols is None:
            return []
        cand, status, reason = self._cand_weights_with_status(actuator)
        self.last_gate2_status = status
        self.last_gate2_reason = reason
        if not cand:
            return []
        try:
            from src.core.self_learn_guidance.constants import DEFAULT_MODEL_WEIGHTS
            return self._evaluator.backtest_paired_diffs(
                cand, DEFAULT_MODEL_WEIGHTS, self._df_raw, self._feature_cols,
                self._test_window,
            )
        except Exception:
            return []


def build_production_effect_data_provider(
    repo_root, *, test_window: int = 20, evaluator_factory=None
) -> EffectDataProvider:
    """构造**已接线** evaluator / df_raw / feature_cols 的只读 provider（门二真实回测）。

    复用生产参考式（`guidance_bridge.run_admission_for_cards`）：`df_raw =
    evaluator.collector.load_processed_data()`、`feature_cols = evaluator.prediction_feature_cols`
    （特征契约列），`backtest_paired_diffs(cand, DEFAULT_MODEL_WEIGHTS, df_raw, feature_cols, tw)`。

    ⚠️ **较重**：会加载处理后的历史数据与特征契约列，且门二回测需拟合 held-out 预测器 →
    单次可能数十秒~分钟级。仅离线 / 晨间窗使用。任一输入缺失 → **fail-closed** 返回
    ``NullEffectDataProvider``（绝不零填充绕过门）。
    """
    try:
        if evaluator_factory is None:
            from src.core.strategy_evaluator import StrategyEvaluator
            evaluator_factory = StrategyEvaluator
        ev = evaluator_factory()
        df_raw = ev.collector.load_processed_data()
        feature_cols = list(getattr(ev, "prediction_feature_cols", None) or [])
        if not feature_cols:
            ensure = getattr(ev, "_ensure_prediction_features", None)
            if callable(ensure):
                ensure()
                feature_cols = list(getattr(ev, "prediction_feature_cols", None) or [])
    except Exception:
        return NullEffectDataProvider()
    if df_raw is None or not feature_cols:
        return NullEffectDataProvider()
    return FileBackedEffectDataProvider(
        repo_root, evaluator=ev, df_raw=df_raw, feature_cols=feature_cols,
        test_window=test_window,
    )


def load_effect_data_provider(repo_root, *, kind: str = "null", **kwargs) -> EffectDataProvider:
    """工厂：``null`` → 恒空；``file`` → 轻量只读（门一真实/门二 fail-closed）；
    ``prod`` → 生产接线（门二真实回测，较重）。"""
    if kind == "prod":
        return build_production_effect_data_provider(repo_root, **kwargs)
    if kind == "file":
        return FileBackedEffectDataProvider(repo_root, **kwargs)
    return NullEffectDataProvider()
