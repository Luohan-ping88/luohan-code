"""PL5 模型侧接口契约层（L2）—— BaseModel 抽象基类 + 特征合约校验 + 温度校准器。

设计来源：2026-10-18「模型侧供算法支持训练推理纠偏和优化」四环设计（A 部分）。
定位：零风险新增旁路模块——不被生产调度自动调用，仅供 Adapter / 纠偏闭环 /
优化门控消费。不修改 enhanced_predictor.py 等生产主路径文件。

契约对齐（实测 2026-10-18，Explore 勘察）：
- 6 模型契约名：src/core/models/enhanced_predictor.py:1106 ``_CONTRACT_6``
  与 src/core/adaptive/signal_gate.py:50 ``MODEL_KEYS``
- 特征合约：models/feature_versions/latest.json（feature_count=171, feature_cols[171]）
  写侧 src/core/features/feature_version_manager.py:126-133
  契约锁读侧 src/core/features/engineer.py:~2657-2676
- 概率维度：每位置 10 位（fused_probs 10 维，见 models/prediction_history.json 实测）

核心立场（Top-8≈0.80 是**零假设参照**，不是不可超越的上限，也不是优化禁令）：
- 【2026-11-03 客户决策】不得以「数据近似 i.i.d.」为由判定「不可能更好」并据此放弃优化；
  0.80 仅用于构造无信息基准线（算 p 值/效应量时的参照点），不构成对模型能力的判决。
- predict_proba 输出的是「校准良好的概率分布」，不是 argmax；
- 合约校验失败必须报错，禁止静默降级（contract-lock 不弱化）；
- 温度校准目标是最小化 NLL / ECE，不是提升 top-1 accuracy。
"""
from __future__ import annotations

import json
import math
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

# ---------------------------------------------------------------- 路径与常量

PROJECT_ROOT = Path(__file__).resolve().parents[3]  # .../src/core/models -> F:\PL5
LATEST_JSON_PATH = PROJECT_ROOT / "models" / "feature_versions" / "latest.json"

#: 6 模型契约名 —— 对齐 enhanced_predictor.py:1106 与 signal_gate.py:50
MODEL_KEYS: tuple[str, ...] = (
    "stacking", "hmm", "copula", "bsts", "mamba", "itransformer",
)

N_POSITIONS = 5   # 万千百十固 → (wan, qian, bai, shi, ge)
N_DIGITS = 10
POSITION_KEYS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")

_PROB_EPS = 1e-9  # 概率截断下限，防 log(0)


class ContractViolationError(RuntimeError):
    """特征合约 / 输出契约校验失败。禁止静默降级，必须上抛。"""


# ---------------------------------------------------------------- 输出结构


@dataclass
class ModelOutput:
    """统一推理产物。proba 恒为校准后 (5, 10) 概率。"""

    proba: np.ndarray                       # (5, 10) 校准后概率，行和=1
    raw_proba: np.ndarray                   # (5, 10) 校准前原始概率
    epistemic: float                        # 认知不确定性（模型间分歧）0-1
    aleatoric: float                        # 偶然不确定性（输出熵归一化）0-1
    signal_features: dict[str, float] = field(default_factory=dict)
    calibrated: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        validate_proba_shape(self.proba, "ModelOutput.proba")
        validate_proba_shape(self.raw_proba, "ModelOutput.raw_proba")


def validate_proba_shape(arr: np.ndarray, label: str) -> None:
    """校验 (5,10) 概率矩阵：形状、有限、非负、行和≈1。失败抛 ContractViolationError。"""
    a = np.asarray(arr, dtype=float)
    if a.shape != (N_POSITIONS, N_DIGITS):
        raise ContractViolationError(
            f"{label}: 期望 shape ({N_POSITIONS}, {N_DIGITS}), 实际 {a.shape}"
        )
    if not np.all(np.isfinite(a)):
        raise ContractViolationError(f"{label}: 含 NaN/Inf")
    if np.any(a < 0):
        raise ContractViolationError(f"{label}: 含负概率")
    row_sums = a.sum(axis=1)
    if np.any(np.abs(row_sums - 1.0) > 1e-3):
        raise ContractViolationError(
            f"{label}: 行和偏离 1.0 (max dev={np.max(np.abs(row_sums - 1.0)):.4g})"
        )


# ---------------------------------------------------------------- 特征合约


class FeatureContract:
    """latest.json 特征合约（只读）。加载后校验 feature_count 与列数一致性。

    contract-lock 原则：只校验、不弱化；列集变更只能叠加，缺失列即报错。
    """

    def __init__(self, path: Path | str = LATEST_JSON_PATH) -> None:
        self._path = Path(path)
        self._data: dict[str, Any] | None = None

    # -- 加载 ----------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if self._data is None:
            if not self._path.exists():
                raise ContractViolationError(f"特征合约文件不存在: {self._path}")
            with self._path.open("r", encoding="utf-8") as fh:
                self._data = json.load(fh)
            count = self._data.get("feature_count")
            cols = self._data.get("feature_cols")
            if not isinstance(cols, list) or not cols:
                raise ContractViolationError("latest.json 缺少 feature_cols")
            if count is not None and int(count) != len(cols):
                raise ContractViolationError(
                    f"latest.json 不自洽: feature_count={count} != len(feature_cols)={len(cols)}"
                )
        return self._data

    # -- 属性 ----------------------------------------------------------

    @property
    def version_id(self) -> str:
        return str(self._load().get("version_id", "unknown"))

    @property
    def feature_cols(self) -> list[str]:
        return list(self._load()["feature_cols"])

    @property
    def feature_count(self) -> int:
        return len(self.feature_cols)

    # -- 校验 ----------------------------------------------------------

    def validate_columns(self, cols: Iterable[str]) -> None:
        """校验给定列集覆盖合约全列。缺失→报错；多余→报错（合约只能叠加，需先更新 latest.json）。"""
        expected = set(self.feature_cols)
        given = set(cols)
        missing = sorted(expected - given)
        extra = sorted(given - expected)
        if missing:
            raise ContractViolationError(
                f"特征合约[{self.version_id}] 缺失 {len(missing)} 列: {missing[:10]}..."
            )
        if extra:
            raise ContractViolationError(
                f"特征合约[{self.version_id}] 多出 {len(extra)} 列（禁止绕过 latest.json 叠加列）: "
                f"{extra[:10]}..."
            )

    def describe(self) -> dict[str, Any]:
        return {
            "path": str(self._path),
            "version_id": self.version_id,
            "feature_count": self.feature_count,
        }


# ---------------------------------------------------------------- 校准器


class TemperatureCalibrator:
    """逐位置温度校准：p'_d ∝ p_d^(1/T_pos)，T>1 削平过自信，T<1 锐化。

    i.i.d. 约束下这是「纠偏」的数学正确形态——修正模型系统性过/欠自信，
    不引入任何时序假设。拟合目标为多类 NLL（不是 top-1 accuracy）。
    """

    def __init__(self, temperatures: Sequence[float] | np.ndarray | None = None) -> None:
        if temperatures is None:
            self.temperatures = np.ones(N_POSITIONS, dtype=float)
        else:
            t = np.asarray(temperatures, dtype=float)
            if t.shape != (N_POSITIONS,) or np.any(t <= 0) or not np.all(np.isfinite(t)):
                raise ContractViolationError(f"温度向量非法: {t}")
            self.temperatures = t

    # -- 应用 ----------------------------------------------------------

    def apply(self, proba: np.ndarray) -> np.ndarray:
        """对单个 (5,10) 或批量 (N,5,10) 概率做逐位置温度变换并归一化。"""
        p = np.asarray(proba, dtype=float)
        single = p.ndim == 2
        if single:
            p = p[np.newaxis, ...]
        if p.ndim != 3 or p.shape[1:] != (N_POSITIONS, N_DIGITS):
            raise ContractViolationError(f"apply: 期望 (N,5,10) 或 (5,10), 实际 {p.shape}")
        t = self.temperatures[np.newaxis, :, np.newaxis]           # (1,5,1)
        out = np.power(np.clip(p, _PROB_EPS, 1.0), 1.0 / t)
        out = out / out.sum(axis=2, keepdims=True)
        return out[0] if single else out

    # -- 拟合 ----------------------------------------------------------

    def fit(self, proba: np.ndarray, y_digits: np.ndarray) -> "TemperatureCalibrator":
        """逐位置在 log 网格上搜索最小化 NLL 的 T。

        proba: (N,5,10)；y_digits: (N,5) 整数 0-9（实际开奖位数字）。
        确定性网格+局部细化，无随机性、无 scipy 依赖。
        """
        p = np.asarray(proba, dtype=float)
        y = np.asarray(y_digits, dtype=int)
        if p.ndim != 3 or p.shape[1:] != (N_POSITIONS, N_DIGITS):
            raise ContractViolationError(f"fit: 期望 (N,5,10), 实际 {p.shape}")
        if y.shape != (p.shape[0], N_POSITIONS):
            raise ContractViolationError(f"fit: y_digits 期望 ({p.shape[0]},5), 实际 {y.shape}")
        if np.any((y < 0) | (y >= N_DIGITS)):
            raise ContractViolationError("fit: y_digits 超出 0-9")

        for pos in range(N_POSITIONS):
            self.temperatures[pos] = self._fit_position(p[:, pos, :], y[:, pos])
        return self

    @staticmethod
    def _nll(p_pos: np.ndarray, y_pos: np.ndarray, t: float) -> float:
        adj = np.power(np.clip(p_pos, _PROB_EPS, 1.0), 1.0 / t)
        adj = adj / adj.sum(axis=1, keepdims=True)
        picked = np.clip(adj[np.arange(len(y_pos)), y_pos], _PROB_EPS, 1.0)
        return float(-np.mean(np.log(picked)))

    def _fit_position(self, p_pos: np.ndarray, y_pos: np.ndarray) -> float:
        grid = np.geomspace(0.3, 4.0, 60)
        nlls = [self._nll(p_pos, y_pos, float(t)) for t in grid]
        best = int(np.argmin(nlls))
        lo = grid[max(best - 1, 0)]
        hi = grid[min(best + 1, len(grid) - 1)]
        # 黄金分割细化
        gr = (math.sqrt(5) - 1) / 2
        a, b = float(lo), float(hi)
        c, d = b - gr * (b - a), a + gr * (b - a)
        for _ in range(30):
            if self._nll(p_pos, y_pos, c) < self._nll(p_pos, y_pos, d):
                b, d = d, c
                c = b - gr * (b - a)
            else:
                a, c = c, d
                d = a + gr * (b - a)
        return float((a + b) / 2)

    # -- 序列化（供纠偏闭环持久化到 models/calibration_state.json） ------

    def to_dict(self) -> dict[str, Any]:
        return {"temperatures": [float(t) for t in self.temperatures]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TemperatureCalibrator":
        return cls(temperatures=data["temperatures"])


# ---------------------------------------------------------------- 校准指标


def brier_full(proba: np.ndarray, y_digits: np.ndarray) -> float:
    """多类 Brier（逐位置对 one-hot），范围 [0,2]，越低越好。"""
    p = np.asarray(proba, dtype=float)
    y = np.asarray(y_digits, dtype=int)
    onehot = np.eye(N_DIGITS)[y]                                # (N,5,10)
    return float(np.mean(np.sum((p - onehot) ** 2, axis=2)))


def ece_top1(proba: np.ndarray, y_digits: np.ndarray, n_bins: int = 10) -> float:
    """top-1 置信度 ECE：按 argmax 置信度分箱，|conf - hit_rate| 加权均值。"""
    p = np.asarray(proba, dtype=float)
    y = np.asarray(y_digits, dtype=int)
    conf = p.max(axis=2).ravel()                                # (N*5,)
    hit = (p.argmax(axis=2) == y).astype(float).ravel()         # (N*5,)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    idx = np.clip(np.digitize(conf, edges) - 1, 0, n_bins - 1)
    total = len(idx)
    ece = 0.0
    for b in range(n_bins):
        m = idx == b
        if m.any():
            ece += m.sum() / total * abs(hit[m].mean() - conf[m].mean())
    return float(ece)


def normalized_entropy(proba_row: np.ndarray) -> float:
    """单位置 10 维分布的熵 / log(10)，∈[0,1]。1=完全均匀。"""
    p = np.clip(np.asarray(proba_row, dtype=float), _PROB_EPS, 1.0)
    p = p / p.sum()
    return float(-(p * np.log(p)).sum() / math.log(N_DIGITS))


# ---------------------------------------------------------------- 抽象基类


class BaseModel(ABC):
    """模型侧统一接口契约（L2 层）。

    所有模型 / Adapter 实现四方法；predict_proba 必须返回校准后概率的
    ModelOutput，缺失/不对齐 171 列 → ContractViolationError，不静默降级。
    """

    name: str = "base"

    def __init__(self, contract: FeatureContract | None = None) -> None:
        self.contract = contract or FeatureContract()
        self.calibrator = TemperatureCalibrator()
        self._fitted_at: str | None = None

    # -- 四环接口 -------------------------------------------------------

    @abstractmethod
    def fit(self, X: Any, y: Any, calibration_set: tuple[Any, Any] | None = None) -> "BaseModel":
        """训练。calibration_set=(X_cal, y_cal) 强制留出校准集，禁止用训练集自校准。"""

    @abstractmethod
    def predict_proba(self, X: Any, feature_cols: Sequence[str] | None = None) -> ModelOutput:
        """推理。feature_cols 提供时先过合约校验；返回校准后 ModelOutput。"""

    def calibrate(self, proba: np.ndarray, y_digits: np.ndarray) -> "BaseModel":
        """在线温度校准（纠偏闭环 B 的入口）。"""
        self.calibrator.fit(proba, y_digits)
        self._fitted_at = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
        return self

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        """元信息：版本、特征依赖、训练时间、校准参数。"""

    # -- 公共工具 -------------------------------------------------------

    def validate_features(self, feature_cols: Sequence[str] | None) -> None:
        if feature_cols is not None:
            self.contract.validate_columns(feature_cols)


__all__ = [
    "BaseModel",
    "ContractViolationError",
    "FeatureContract",
    "MODEL_KEYS",
    "ModelOutput",
    "N_DIGITS",
    "N_POSITIONS",
    "POSITION_KEYS",
    "TemperatureCalibrator",
    "brier_full",
    "ece_top1",
    "normalized_entropy",
    "validate_proba_shape",
]
