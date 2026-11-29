# -*- coding: utf-8 -*-
"""只读快照加载与四类可控扰动构造。

纪律：
- 只对**已有真实记录**施加可控退化，⛔ 不生成新标签、⛔ 不引入
  imblearn / SMOTE、⛔ 不把 280 行完全重复记录当作「模式」或可利用结构。
- 22 处 ``period.diff()!=1`` 跳空仅作「不完整记录」强度锚并放大、标注；
  ⛔ 不判为可利用模式，⛔ 不复活归档的 ``src.core.data.augmentation``。
- i.i.d. 在本项目中一律为「工作假设 / 未拒绝」，不是已证事实。
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .config import PROJECT_ROOT, SSLStageError

__all__ = [
    "Snapshot",
    "PerturbSpec",
    "PerturbedBatch",
    "PerturbationBuilder",
    "load_snapshot",
    "POSITIONS",
    "DIGIT_COLUMNS",
    "DEFAULT_CSV",
    "HOLDOUT_SIZE",
]

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
PERIOD_COLUMN = "period"
DIGIT_COLUMNS: list[str] = list(POSITIONS)
DEFAULT_CSV = "data/processed/pl5_processed.csv"
HOLDOUT_SIZE = 1000
DUPLICATE_NOTE = (
    "i.i.d. 正常现象（7770/100000 组合下生日问题预期量级），非模式、不喂给预训练目标"
)


@dataclass
class Snapshot:
    """数据快照：只读、可校验、含表观 / 样本外切分点。

    Attributes:
        csv_path: 快照文件路径。
        digits: (N,5) int64，5 位数字 0–9。
        periods: (N,) int64，期号。
        sha256: 整个 CSV 文件的 sha256（只读校验和）。
        n_rows: 行数。
        gap_indices: ``period.diff()!=1`` 的 22 处跳空索引（行号，从 1 起）。
        duplicate_extra_rows: 5 位组合重复的「额外副本」行数（实测 280）。
        duplicate_involved_rows: 涉及重复的全部行数（实测 553）。
        duplicate_note: 重复行「非模式」标注。
        split_index: 表观窗 / 留出窗切分点。
        holdout_size: 留出窗期数。
        distribution_baseline: 逐位均值 / 香农熵 / 偏离均匀的最大幅度等。
    """

    csv_path: str
    digits: np.ndarray
    periods: np.ndarray
    sha256: str
    n_rows: int
    gap_indices: np.ndarray
    duplicate_extra_rows: int
    duplicate_involved_rows: int
    duplicate_note: str
    split_index: int
    holdout_size: int
    distribution_baseline: dict

    def train_slice(self) -> slice:
        """表观（训练 / 标定）窗切片。"""
        return slice(0, self.split_index)

    def holdout_slice(self) -> slice:
        """样本外（留出）窗切片。"""
        return slice(self.split_index, self.n_rows)

    def summary(self) -> dict:
        """JSON 友好的快照摘要（不含 (N,5) 大矩阵）。"""
        return {
            "csv_path": self.csv_path,
            "sha256": self.sha256,
            "n_rows": self.n_rows,
            "period_range": [int(self.periods[0]), int(self.periods[-1])],
            "gap_count": int(self.gap_indices.size),
            "gap_indices_head": [int(v) for v in self.gap_indices[:10]],
            "duplicate_extra_rows": self.duplicate_extra_rows,
            "duplicate_involved_rows": self.duplicate_involved_rows,
            "duplicate_note": self.duplicate_note,
            "split_index": self.split_index,
            "holdout_size": self.holdout_size,
            "distribution_baseline": self.distribution_baseline,
        }


def _resolve_csv(csv_path: str) -> Path:
    """把相对路径解析到仓库根，绝对路径原样返回。"""
    path = Path(csv_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _distribution_baseline(digits: np.ndarray) -> dict:
    """计算逐位分布基线（只读、可对标零假设参照）。"""
    means: list[float] = []
    variances: list[float] = []
    entropies: list[float] = []
    max_dev_pp: list[float] = []
    for j in range(5):
        col = digits[:, j]
        means.append(float(col.mean()))
        variances.append(float(col.var()))
        counts = np.bincount(col, minlength=10).astype(float)
        prob = counts / counts.sum()
        nonzero = prob[prob > 0.0]
        entropies.append(float(-(nonzero * np.log2(nonzero)).sum()))
        max_dev_pp.append(float(np.max(np.abs(prob - 0.1)) * 100.0))
    return {
        "means_per_position": [round(v, 6) for v in means],
        "variances_per_position": [round(v, 6) for v in variances],
        "shannon_entropy_bits_per_position": [round(v, 6) for v in entropies],
        "uniform_theory_entropy_bits": round(float(math.log2(10)), 6),
        "uniform_theory_prob": 0.1,
        "max_deviation_from_uniform_pp": [round(v, 6) for v in max_dev_pp],
        "note": (
            "零假设参照：逐位均匀 p=0.1、熵 log2(10)≈3.3219 bits；"
            "分布基线为工作参照，非能力量。"
        ),
    }


def load_snapshot(csv_path: str = DEFAULT_CSV) -> Snapshot:
    """读取 ``data/processed/pl5_processed.csv`` 的只读快照。

    只取 ``period,wan,qian,bai,shi,ge`` 六列；返回 (N,5) 数字矩阵、文件
    sha256、行数、22 处 ``period.diff()!=1`` 跳空索引、280 行重复「非模式」标注，
    以及表观 / 样本外切分点。

    Raises:
        SSLStageError: 文件缺失、列缺失、含 NaN、非 0–9 整数或行数不足。
    """
    path = _resolve_csv(csv_path)
    if not path.is_file():
        raise SSLStageError(f"数据快照不存在：{path}；⛔ 拒绝伪造数据")
    try:
        raw_bytes = path.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()
        frame_all = pd.read_csv(path)
    except (OSError, ValueError, pd.errors.ParserError, UnicodeDecodeError) as exc:
        raise SSLStageError(f"读取快照失败：{path}（{exc}）") from exc

    required = [PERIOD_COLUMN] + DIGIT_COLUMNS
    missing = [col for col in required if col not in frame_all.columns]
    if missing:
        raise SSLStageError(f"快照缺少必需列 {missing}；实际列={list(frame_all.columns)}")
    frame = frame_all[required]
    if bool(frame.isna().any().any()):
        raise SSLStageError(f"快照含 NaN：{path}；⛔ 拒绝补零")

    try:
        digits = frame[DIGIT_COLUMNS].to_numpy(dtype=np.int64)
        periods = frame[PERIOD_COLUMN].to_numpy(dtype=np.int64)
    except (TypeError, ValueError) as exc:
        raise SSLStageError(f"快照列无法转为 int64：{path}（{exc}）") from exc

    if digits.ndim != 2 or digits.shape[1] != 5:
        raise SSLStageError(f"快照数字矩阵形状非法：{digits.shape}，期望 (N,5)")
    n_rows = int(digits.shape[0])
    if n_rows < 100:
        raise SSLStageError(f"快照行数不足：{n_rows}；至少需要 100 期")
    if int(digits.min()) < 0 or int(digits.max()) > 9:
        raise SSLStageError(
            f"快照含越界数字：min={digits.min()} max={digits.max()}，期望 0–9"
        )

    gap_indices = np.flatnonzero(np.diff(periods) != 1) + 1
    duplicate_extra_rows = int(
        frame.duplicated(subset=DIGIT_COLUMNS, keep="first").sum()
    )
    duplicate_involved_rows = int(
        frame.duplicated(subset=DIGIT_COLUMNS, keep=False).sum()
    )
    holdout_size = min(HOLDOUT_SIZE, max(1, n_rows // 2))
    split_index = n_rows - holdout_size

    return Snapshot(
        csv_path=str(path),
        digits=digits,
        periods=periods,
        sha256=digest,
        n_rows=n_rows,
        gap_indices=gap_indices.astype(np.int64),
        duplicate_extra_rows=duplicate_extra_rows,
        duplicate_involved_rows=duplicate_involved_rows,
        duplicate_note=DUPLICATE_NOTE,
        split_index=split_index,
        holdout_size=holdout_size,
        distribution_baseline=_distribution_baseline(digits),
    )


@dataclass(frozen=True)
class PerturbSpec:
    """一次扰动的可复核规格（预注册，⛔ 不事后挑档）。"""

    key: str
    kind: str
    level: int
    param_name: str
    param_value: float
    intensity: float
    anchor: str
    seed: int
    note: str = ""

    def as_dict(self) -> dict:
        """JSON 友好表示。"""
        return {
            "key": self.key,
            "kind": self.kind,
            "level": self.level,
            "param_name": self.param_name,
            "param_value": self.param_value,
            "intensity": self.intensity,
            "anchor": self.anchor,
            "seed": self.seed,
            "note": self.note,
        }


@dataclass
class PerturbedBatch:
    """清洁样本与对应退化样本（同一真实记录的可控退化）。

    ``clean`` 与 ``perturbed`` 形状均为 (N,5)；``-1`` 表示位掩码缺失。
    """

    clean: np.ndarray
    perturbed: np.ndarray
    spec: PerturbSpec
    intensity: float

    @property
    def key(self) -> str:
        """批次唯一键。"""
        return self.spec.key


_KINDS: tuple[str, ...] = ("distribution", "pattern", "noise", "incomplete")
_KIND_CODE: dict[str, int] = {
    "distribution": 11,
    "pattern": 23,
    "noise": 37,
    "incomplete": 41,
}
_PARAM_NAME: dict[str, str] = {
    "distribution": "λ",
    "pattern": "w",
    "noise": "ε",
    "incomplete": "ρ",
}


class PerturbationBuilder:
    """四类可控扰动构造器（λ0–λ3 / ε / ρ / w 四档）。

    四类：
      ① 分布变化：按强度把某位数字向指定值偏移（合成漂移）；
      ② 模式差异：跨子窗结构切换（合成，⛔ 不使用 280 重复行）；
      ③ 噪声：位翻转 / 加性噪声，RNG 可复现；
      ④ 不完整记录：位掩码为 -1 / 时段截取，以真实 22 跳空为强度锚并放大。

    ⛔ 不生成新标签；⛔ 不引入 imblearn / SMOTE；⛔ 不把 280 重复行当模式。
    """

    def __init__(
        self,
        clean: np.ndarray,
        gap_indices: np.ndarray,
        seed: int,
        drift_lambda: tuple[float, ...] = (0.0, 0.05, 0.10, 0.20),
        profile: str = "all",
    ) -> None:
        arr = np.asarray(clean)
        if arr.ndim != 2 or arr.shape[1] != 5:
            raise SSLStageError(f"扰动输入形状非法：{arr.shape}，期望 (N,5)")
        if int(arr.min()) < 0 or int(arr.max()) > 9:
            raise SSLStageError("扰动输入必须是 0–9 的清洁数字矩阵")
        if len(drift_lambda) != 4:
            raise SSLStageError(f"强度档必须恰好 4 档，实际={drift_lambda}")
        if profile not in _ALLOWED_PROFILE_VALUES:
            raise SSLStageError(f"未知扰动 profile：{profile!r}")

        self.clean: np.ndarray = arr.astype(np.int64).copy()
        self.gap_indices: np.ndarray = np.asarray(gap_indices, dtype=np.int64)
        self.seed: int = int(seed)
        self.drift_lambda: tuple[float, ...] = tuple(float(v) for v in drift_lambda)
        self.profile: str = profile
        self.n_rows: int = int(self.clean.shape[0])
        self.real_gap_rate: float = float(self.gap_indices.size) / max(1, self.n_rows)
        # ε / ρ 与 λ 共用同一预注册阶梯（语义不同、强度同阶）；w 为子窗长度。
        self.eps_ladder: tuple[float, ...] = self.drift_lambda
        self.rho_ladder: tuple[float, ...] = self.drift_lambda
        self.window_ladder: tuple[float, ...] = (0.0, 100.0, 250.0, 500.0)

    def _rng(self, kind: str, level: int) -> np.random.Generator:
        """按 (主种子, 扰动类编码, 档位) 派生可复现 RNG。"""
        return np.random.default_rng([self.seed, _KIND_CODE[kind], int(level)])

    def distribution(self, level: int) -> np.ndarray:
        """① 分布变化：按概率 λ 把固定某位数字向指定值 0 偏移（合成）。"""
        out = self.clean.copy()
        lam = self.drift_lambda[level]
        if lam <= 0.0:
            return out
        rng = self._rng("distribution", level)
        position = self.seed % 5
        target = 0
        mask = rng.random(self.n_rows) < lam
        out[mask, position] = target
        return out

    def pattern(self, level: int) -> np.ndarray:
        """② 模式差异：跨子窗结构切换（合成，⛔ 不读重复行）。"""
        out = self.clean.copy()
        window = self.window_ladder[level]
        if window <= 0.0:
            return out
        rng = self._rng("pattern", level)
        win = int(min(window, self.n_rows))
        if win <= 0:
            return out
        switch_probability = 0.5 * self.drift_lambda[level] + 0.05
        for start in range(0, self.n_rows, win):
            stop = min(start + win, self.n_rows)
            sub_rows = stop - start
            position = (int(start // win) + self.seed) % 5
            target = int(rng.integers(0, 10))
            mask = rng.random(sub_rows) < switch_probability
            segment = out[start:stop].copy()
            segment[mask, position] = target
            out[start:stop] = segment
        return out

    def noise(self, level: int) -> np.ndarray:
        """③ 噪声：以概率 ε 对已有记录施加加性位翻转（RNG 可复现）。"""
        out = self.clean.copy()
        eps = self.eps_ladder[level]
        if eps <= 0.0:
            return out
        rng = self._rng("noise", level)
        mask = rng.random(out.shape) < eps
        steps = rng.integers(1, 10, size=out.shape)
        out[mask] = (out[mask] + steps[mask]) % 10
        return out

    def incomplete(self, level: int) -> np.ndarray:
        """④ 不完整记录：位掩码为 -1 + 以真实 22 跳空为锚的时段截取。"""
        out = self.clean.copy()
        rho = self.rho_ladder[level]
        if rho <= 0.0:
            return out
        rng = self._rng("incomplete", level)
        mask = rng.random(out.shape) < rho
        out[mask] = -1
        # 真实跳空锚：每提升一档，多取一处真实 period 跳空，整段做时段截取。
        anchor_count = min(level, int(self.gap_indices.size))
        for i in range(anchor_count):
            gap = int(self.gap_indices[i])
            low = max(0, gap - 2)
            high = min(self.n_rows, gap + 3)
            out[low:high, :] = -1
        return out

    def build(self) -> list[PerturbedBatch]:
        """构造全部预注册批次（4 类 × 4 档；λ0/ε0/ρ0/w0 档 = 清洁对照）。"""
        kinds: tuple[str, ...] = (
            _KINDS if self.profile == "all" else (self.profile,)
        )
        batches: list[PerturbedBatch] = []
        for kind in kinds:
            for level in range(4):
                if kind == "distribution":
                    perturbed = self.distribution(level)
                    param_value = self.drift_lambda[level]
                    anchor = "合成"
                    note = "逐位类别概率向指定值 0 偏移；不生成新标签"
                elif kind == "pattern":
                    perturbed = self.pattern(level)
                    param_value = self.window_ladder[level]
                    anchor = "合成"
                    note = "跨子窗目标位/目标值切换；⛔ 不把 280 重复行当模式"
                elif kind == "noise":
                    perturbed = self.noise(level)
                    param_value = self.eps_ladder[level]
                    anchor = "合成"
                    note = "加性位翻转 (d+Δ) mod 10；作用于已有真实记录"
                else:
                    perturbed = self.incomplete(level)
                    param_value = self.rho_ladder[level]
                    anchor = "真实锚(22 跳空)"
                    multiplier = (
                        param_value / self.real_gap_rate
                        if self.real_gap_rate > 0.0
                        else 0.0
                    )
                    note = (
                        f"位掩码 -1 + 真实跳空时段截取；真实缺口率="
                        f"{self.real_gap_rate:.6f}，本档放大≈{multiplier:.1f}×；"
                        "⛔ 不判为可利用模式"
                    )
                spec = PerturbSpec(
                    key=f"{kind}_L{level}",
                    kind=kind,
                    level=level,
                    param_name=_PARAM_NAME[kind],
                    param_value=float(param_value),
                    intensity=level / 3.0,
                    anchor=anchor,
                    seed=self.seed + _KIND_CODE[kind] * 100 + level,
                    note=note,
                )
                batches.append(
                    PerturbedBatch(
                        clean=self.clean,
                        perturbed=perturbed,
                        spec=spec,
                        intensity=level / 3.0,
                    )
                )
        return batches


_ALLOWED_PROFILE_VALUES: tuple[str, ...] = (
    "all",
    "distribution",
    "pattern",
    "noise",
    "incomplete",
)
