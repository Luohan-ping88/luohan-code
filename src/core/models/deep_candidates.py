"""P2 表示层候选与 walk-forward 对照（不引入 torch/TF）。

设计依据：《深度学习能力加强设计》§3 P2 / §5 验证协议。约束：

- 只用 sklearn（生产 venv 已装），不新增依赖；
- **walk-forward 唯一**：时间顺序扩展窗口、purge 1 期，禁止随机切分；
- 候选只作为对照/影子，不直接替换生产模型；过不了门就登记「无技能」；
- 指标必须与均匀基线并列（NLL / Top-8 / Brier），禁止只报命中率。

本模块是纯计算与门控，训练/落盘的编排见
``scripts/deep_walkforward_eval.py`` 与 :mod:`src.core.models.shadow_registry`。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

import numpy as np

N_DIGITS = 10
UNIFORM_NLL = float(np.log(N_DIGITS))


def _mlp(seed: int = 0, **kw):
    from sklearn.neural_network import MLPClassifier

    params = dict(
        hidden_layer_sizes=(64, 32),
        activation="relu",
        alpha=1e-3,
        max_iter=400,
        early_stopping=True,
        n_iter_no_change=20,
        random_state=seed,
    )
    params.update(kw)
    return MLPClassifier(**params)


def _hist_gb(seed: int = 0, **kw):
    from sklearn.ensemble import HistGradientBoostingClassifier

    params = dict(max_iter=200, learning_rate=0.05, max_depth=6, random_state=seed)
    params.update(kw)
    return HistGradientBoostingClassifier(**params)


def _extra_trees(seed: int = 0, **kw):
    from sklearn.ensemble import ExtraTreesClassifier

    params = dict(n_estimators=200, max_depth=8, min_samples_leaf=20,
                  random_state=seed, n_jobs=-1)
    params.update(kw)
    return ExtraTreesClassifier(**params)


def _logreg(seed: int = 0, **kw):
    from sklearn.linear_model import LogisticRegression

    params = dict(C=0.5, max_iter=400)
    params.update(kw)
    return LogisticRegression(**params)


CANDIDATE_FACTORIES: dict[str, Callable[..., Any]] = {
    "mlp": _mlp,
    "hist_gb": _hist_gb,
    "extra_trees": _extra_trees,
    "logreg": _logreg,
}


@dataclass
class WalkForwardResult:
    candidate: str
    position: str
    folds: list[dict[str, Any]] = field(default_factory=list)
    n_test: int = 0
    nll: float = float("nan")
    top8: float = float("nan")
    brier: float = float("nan")
    delta_nll_vs_uniform: float = float("nan")
    gate: str = "PENDING"

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate,
            "position": self.position,
            "folds": self.folds,
            "n_test": self.n_test,
            "nll": self.nll,
            "top8": self.top8,
            "brier": self.brier,
            "delta_nll_vs_uniform": self.delta_nll_vs_uniform,
            "gate": self.gate,
        }


def _fold_metrics(proba: np.ndarray, y: np.ndarray) -> dict[str, float]:
    proba = np.clip(proba, 1e-12, 1.0)
    n = y.size
    if n == 0:
        return {"nll": float("nan"), "top8": float("nan"), "brier": float("nan")}
    p_true = proba[np.arange(n), y]
    nll = float(-np.mean(np.log(p_true)))
    top8 = float(np.mean([int(y[i]) in set(np.argsort(-proba[i])[:8]) for i in range(n)]))
    onehot = np.zeros_like(proba)
    onehot[np.arange(n), y] = 1.0
    brier = float(np.mean(np.sum((proba - onehot) ** 2, axis=1)))
    return {"nll": nll, "top8": top8, "brier": brier}


def walk_forward_eval(
    X: np.ndarray,
    y: np.ndarray,
    factory: Callable[..., Any],
    *,
    candidate: str = "candidate",
    position: str = "",
    min_train: int = 500,
    test_block: int = 60,
    max_folds: int = 10,
    purge: int = 1,
    seed: int = 0,
) -> WalkForwardResult:
    """时间顺序 walk-forward 评估（扩窗，purge 先于训练末端切掉泄漏样本）。

    仅评估 10 类逐位置分类；样本量不足 ``min_train`` 时返回 ``gate=INSUFFICIENT``。
    """
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=int)
    res = WalkForwardResult(candidate=candidate, position=position)
    n = len(y)
    if n < min_train + test_block:
        res.gate = "INSUFFICIENT"
        return res

    preds: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    start = min_train
    fold = 0
    while start + test_block <= n and fold < max_folds:
        train_end = start - purge
        if train_end <= 0:
            break
        X_tr, y_tr = X[:train_end], y[:train_end]
        X_te, y_te = X[start:start + test_block], y[start:start + test_block]
        try:
            model = factory(seed=seed)
            model.fit(X_tr, y_tr)
            proba = model.predict_proba(X_te)
        except (ValueError, RuntimeError) as e:  # 单折失败不掩盖：记录后继续
            res.folds.append({"train_end": train_end, "test_start": start, "error": repr(e)})
            start += test_block
            fold += 1
            continue
        # 对齐类别列（缺失类补 0）
        classes = list(getattr(model, "classes_", range(N_DIGITS)))
        full = np.zeros((len(X_te), N_DIGITS))
        for j, c in enumerate(classes):
            if 0 <= int(c) < N_DIGITS:
                full[:, int(c)] = proba[:, j]
        row_sums = full.sum(axis=1, keepdims=True)
        full = np.divide(full, row_sums, out=np.full_like(full, 1 / N_DIGITS), where=row_sums > 0)
        m = _fold_metrics(full, y_te)
        res.folds.append({"train_end": train_end, "test_start": start, **m})
        preds.append(full)
        ys.append(y_te)
        start += test_block
        fold += 1

    if not preds:
        res.gate = "INSUFFICIENT"
        return res
    proba_all = np.vstack(preds)
    y_all = np.concatenate(ys)
    agg = _fold_metrics(proba_all, y_all)
    res.n_test = int(y_all.size)
    res.nll = round(agg["nll"], 6)
    res.top8 = round(agg["top8"], 6)
    res.brier = round(agg["brier"], 6)
    res.delta_nll_vs_uniform = round(agg["nll"] - UNIFORM_NLL, 6)
    return res


def gate_candidate(
    result: WalkForwardResult | dict,
    *,
    delta_nll_edge: float = -0.005,
    top8_baseline: float = 0.80,
    max_top8_drop: float = 0.02,
) -> str:
    """候选门控：EDGE / NO_SKILL / INSUFFICIENT。

    EDGE 条件（同时满足）：
    - 相对均匀 ΔNLL ≤ ``delta_nll_edge``（有真实信息增益）；
    - Top-8 ≥ 基线 − ``max_top8_drop``。
    否则 ``NO_SKILL``（登记，不晋升）。
    """
    d = result.as_dict() if isinstance(result, WalkForwardResult) else dict(result)
    if d.get("gate") == "INSUFFICIENT" or not d.get("n_test"):
        return "INSUFFICIENT"
    delta = d.get("delta_nll_vs_uniform")
    top8 = d.get("top8")
    if delta is None or top8 is None or not np.isfinite(delta) or not np.isfinite(top8):
        return "INSUFFICIENT"
    if delta <= delta_nll_edge and top8 >= top8_baseline - max_top8_drop:
        return "EDGE"
    return "NO_SKILL"


def evaluate_candidates(
    X: np.ndarray,
    y: np.ndarray,
    *,
    position: str = "",
    candidates: Sequence[str] | None = None,
    **kw,
) -> list[WalkForwardResult]:
    """批量评测候选并写入门控结论。"""
    out: list[WalkForwardResult] = []
    for name in candidates or list(CANDIDATE_FACTORIES):
        factory = CANDIDATE_FACTORIES[name]
        res = walk_forward_eval(X, y, factory, candidate=name, position=position, **kw)
        res.gate = gate_candidate(res)
        out.append(res)
    return out


__all__ = [
    "CANDIDATE_FACTORIES",
    "WalkForwardResult",
    "walk_forward_eval",
    "gate_candidate",
    "evaluate_candidates",
    "UNIFORM_NLL",
]
