"""PL5 均匀参考模型（Uniform Reference Model）—— benchmark 对照锚。

为什么必须有它：2026-10-19 六模型实测（63期 n=335/模型）表明
- 全部模型 NLL ≥ 2.30 ≈ ln10=2.3026，Brier ≥ 0.9000；
- BH-FDR(q=0.05) 下零显著偏离 → 无任何模型含真实信息；
- 且 ensemble(fused) 因 itransformer 过度赋权而反校准（Brier 0.9101 / NLL 2.3454
  反而**劣于**输出均匀）。

在「与 i.i.d. 不可区分（未拒绝）」这一工作假设下，均匀分布的 Brier=0.9000、
NLL=ln10 是**参照红线**（2026-10-19 实测定论，见 iid-equivalence-audit-2026-10-29.md：
n=7762 下 CI 半宽 ±0.70pp、MDE≈0.95pp，非「已证相等」）。任何新模型/新权重集必须先打赢这条
红线才配上岗——本模块就是这条红线的可执行形态。

作用：作为对手牌进入 optimization_gate 与 weight_set_evaluator 的比较。
它不是"预测器"，是"审计基准"。
"""
from __future__ import annotations

import math
import time
from typing import Any, Sequence

import numpy as np

from src.core.models.base_model import (
    N_DIGITS,
    N_POSITIONS,
    BaseModel,
    FeatureContract,
    ModelOutput,
    normalized_entropy,
)


class UniformReferenceModel(BaseModel):
    """恒输出每位 0.1 的参考模型：完美校准、零信息、零算力。

    刻意不实现 fit 的训练语义——没有东西可学。calibrate 保留为幂等：
    均匀已经是完美校准，任何温度都不该改变它（用于拦截误改配置的回归测试）。
    """

    name = "uniform_reference"

    def __init__(self, contract: FeatureContract | None = None, version: str = "uniform-v1") -> None:
        super().__init__(contract=contract)
        self._version = version

    # -- 四环接口 -------------------------------------------------------

    def fit(self, X: Any, y: Any, calibration_set: tuple[Any, Any] | None = None) -> "UniformReferenceModel":
        """不训练。传 calibration_set 时也不在校准集合上拟合——见 calibrate 说明。"""
        self._fitted_at = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
        return self

    def calibrate(self, proba: np.ndarray, y_digits: np.ndarray) -> "UniformReferenceModel":
        """覆盖基类：均匀是温度变换的不动点，任何 T 都产出同一个均匀分布。

        因而在带给到来的是「并列最小」的退化损失曲面上做数值搜索毫无意义（会
        任意挑一个 T 出来）。这里显式保持 T=1，把这一数学事实写进代码而不是
        交给优化器。输出的 ECE 恒为 0 —— 均匀天生完美校准。
        """
        del proba, y_digits
        return self

    def predict_proba(self, X: Any, feature_cols: Sequence[str] | None = None) -> ModelOutput:
        self.validate_features(feature_cols)
        raw = np.full((N_POSITIONS, N_DIGITS), 1.0 / N_DIGITS)
        return ModelOutput(
            proba=raw.copy(),
            raw_proba=raw.copy(),
            epistemic=0.0,                    # 无模型分歧
            aleatoric=1.0,                    # 熵饱和：信息量为零的诚实声明
            calibrated=True,                  # 均匀天生完美校准，ECE=0
            signal_features={"uniform_entropy": normalized_entropy(raw[0])},
            meta={"model": self.name, "version": self._version},
        )

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self._version,
            "kind": "reference_baseline",
            "contract": self.contract.describe(),
            "calibration": self.calibrator.to_dict(),
            "fitted_at": self._fitted_at,
            "note": "均匀参考：Brier=0.9000 / NLL=ln10 为 i.i.d. 下不可逾越的红线",
        }


# ---------------------------------------------------------------- 参考红线常量


#: i.i.d. 均匀的理论下界（2026-10-19 实测复核）
UNIFORM_BRIER = 0.9                       # 9*(0.1)^2 + (0.9)^2
UNIFORM_NLL = math.log(N_DIGITS)          # ln10 ≈ 2.302585
UNIFORM_TOP1 = 1.0 / N_DIGITS
UNIFORM_TOP8 = 0.8
UNIFORM_ECE = 0.0


def beats_uniform(*, brier: float | None = None, nll: float | None = None,
                  tolerance: float = 1e-9) -> dict[str, Any]:
    """判定候选是否真正越过均匀红线（Brier 更小 / NLL 更小才算赢）。

    返回结构化结论；两者任一劣于即为 False，「严格优于」才可能 True。
    """
    checks: dict[str, Any] = {}
    if brier is not None:
        checks["brier"] = {"value": brier, "baseline": UNIFORM_BRIER,
                           "better": bool(brier < UNIFORM_BRIER - tolerance)}
    if nll is not None:
        checks["nll"] = {"value": nll, "baseline": UNIFORM_NLL,
                         "better": bool(nll < UNIFORM_NLL - tolerance)}
    if not checks:
        raise ValueError("至少要给 brier 或 nll 之一")
    return {
        "beats_uniform": bool(all(c["better"] for c in checks.values())),
        "checks": checks,
        "note": "2026-10-19 实测：当前 6 模型与 ensemble 均未能越过此红线",
    }


__all__ = [
    "UNIFORM_BRIER",
    "UNIFORM_ECE",
    "UNIFORM_NLL",
    "UNIFORM_TOP1",
    "UNIFORM_TOP8",
    "UniformReferenceModel",
    "beats_uniform",
]
