# -*- coding: utf-8 -*-
"""Δ-head 取向特征影子模块（orientation_head shadow，2026-10-01）。

定位（红线锚定，逐条可验收）：
- 纯旁路影子管道（sidecar shadow pipeline）：产出 5 位置 × 8 窗口 × 3 统计量
  （share / z / top2_hot，共 120 维）的因果取向特征，交给内置影子 Δ-head
  学习器（p ∝ p_base·exp(temp·Δ)，在线梯度 + shrink 收缩，沿用
  online_regret_weights 8fd4c45 方案 A 范式），每期影子预测（per-position Δ、
  Top-8）写独立影子目录 ``logs/shadow/orientation_head/``，并经
  ``SelfLearningSystem._log_observation`` 复用生产观察通道写
  ``logs/self_learning_observations.jsonl``（观察类，绝不入 apply，C3）。
- 生产数值行为零改动（C2）：影子记录 ``applied`` 恒为 False；不触碰
  fused_probs / 生产台账 / suggestion_history 的 apply 通道。
- 默认 enabled=false（C4）：``is_enabled()`` 只读配置 JSON 即返回；
  ``run_shadow()`` 在关闭态直接返回 None，不读历史数据、不写任何文件。
- 三硬约束（C5）：``is_enabled()`` 读配置失败 fail-closed（宁可不跑影子，
  不可碰生产）；``run_shadow()`` 内部任何异常只 warning 并返回 None
  （fail-open，绝不阻断主链）；对 ``data/processed/pl5_processed.csv`` 只读。

特征因果性（S1，由构造保证并用单测锁死）：
- 全部统计量只使用截至上一期（t-1）的累计计数 C[t-1, d, p]；当期开奖绝不
  进入特征。窗口 s ∈ {10,20,30,50,100,200,300,500} 为嵌套滑动窗口
  ``win_s(t,d,p) = C[t-1,d,p] - C[t-1-s,d,p]``（T-1-s < 0 时窗口不足，
  share/z 置 NaN=影子报告 null、top2_hot 置 0，缺数不补零）。

统计量口径（对 ARCH §3.1 的工程化落地；每 (p,s) 格 3 个标量，数字聚合维度
取「窗口最热数字 d*」，保持特征数字无关 digit-agnostic——这是零假设参照
（合成均匀序列）下期望梯度为零、Δ 不自激励发散的关键，见 ``_FEATURE_SCALE``
说明）：

- share    = ``win_s(d*) / s``
- z        = ``(win_s(d*) - s·p̂_d*) / sqrt(s·p̂_d*(1-p̂_d*))``，
             长期边际 ``p̂_d = C[t-1,d,p] / T``；p̂_d ∉ (0,1) 时 NaN
- top2_hot = ``1{d* ∈ 长期边际 top-2 数字集}``（T < 60 时置 0）

对 ARCH 公式的两处工程偏差（实现报告已记录）：
1. ARCH 的 share/z 公式写作 per-digit 形式（win_1、p̂_d）；因 120 维预算下
   每 (p,s) 格只能放 3 个标量，本实现把数字维度聚合为「窗口最热数字 d*」。
   若把特征绑定到上一期开奖数字（d = d_last），零假设合成序列下会形成自激励
   动量偏差（数值仿真实测 |Δ| 发散至 O(1)），违背 S3 收缩 sanity。
2. 新增特征尺度常数 ``_FEATURE_SCALE = 0.05``（仅学习器内部生效，影子报告
   的 features / features_flat 始终输出未缩放原始统计量）：把 O(1) 尺度的
   z / share 统计量压到 shrink=0.30 收缩平衡点 |Δ|≪0.05 量级。数值仿真
   （零假设合成序列 1000 期 × 5 种子）：无尺度 max|Δ|≈1.4~5.0 发散；
   0.05 尺度 max|Δ| ≤ 0.026。属模型定义的一部分，不影响生产数值路径。

3.【2026-10-01 复查 · 增益标定的数学性恒等（判据级，如实记录）】有效增益 =
   eta(0.10) × _FEATURE_SCALE(0.05) × 每期单步更新 ÷ shrink(0.30)，且学习
   速率 = 1 样本/日（每期主链仅消费上一期 1 个样本）。仿真实测（seed=7）：
   零假设参照（合成均匀序列）Δ 稳态 mean=0.00530；注入 +10% 强惯性信号后
   Δ 稳态 mean=0.00537 —— **与噪声底不可区分**；apply(exp(0.1·Δ)) 概率修正
   ≈0.05%，低于 Top-8 相邻 margin（中位 ≈0.7%）约两个数量级 ⇒ 当前标定下
   apply 通道**数学上近似恒等**（通道贯通、审计齐全，但幅度恒小于决策阈值）。
   这与 v1–v5「不可分辨区」结论自洽：在不注入伪方向偏移的前提下，任何在线
   学习器的稳态 Δ 都 ≪ 决策阈值。要获得可观测的参与幅度必须重标定增益
   （replay_max 批量回放 / eta / _FEATURE_SCALE / apply_weight）。

   增益重标定的取舍（**证据型表述，不依赖任何分布假设**，2026-10-01 客户
   纠正后定稿）：重标定放大的修正分量，按当前证据状态（v1–v5 全部未显出
   方向性）无法确认其方向性；其中无方向性分量造成的 Top-8 换号 churn 是
   **确定发生的成本**（换号率随幅度单调上升），而方向性收益在全部历史检验
   中未显出 ⇒ 按当前证据状态，预期净效应为负。反转条件：影子数据积累 +
   人工审读给出方向性证据后，收益侧才成立，届时重标定另附预注册。
   ⛔ 措辞纪律：i.i.d. 只作效验基线/零假设参照（PRD O8），禁止把它当现实
   前提做代价/收益核算（「i.i.d. 下 X 是代价/噪声」为违规句式）。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

# ── 契约常量 ────────────────────────────────────────────────────────────────
SCHEMA_VERSION = "orientation_head_shadow.v1"
OBSERVATION_FAMILY = "orientation_head_shadow"  # 信号族英文名（「取向偏离影子族」）

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
SCALES: tuple[int, ...] = (10, 20, 30, 50, 100, 200, 300, 500)
STATS: tuple[str, ...] = ("share", "z", "top2_hot")

N_POSITIONS = len(POSITIONS)  # 5
N_DIGITS = 10
FEATS_PER_POSITION = len(SCALES) * len(STATS)  # 24
FEAT_DIM = N_POSITIONS * FEATS_PER_POSITION  # 120

MIN_TOP2_HIST = 60  # top2_hot 的最小历史期数（ARCH §3.1）

# 特征尺度归一化常数：仅学习器内部生效（见模块 docstring 偏差 #2）
_FEATURE_SCALE = 0.05

# ── 路径常量（_PATH/_DIR 后缀：tests/conftest.py 反射隔离自动覆盖）─────────
ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
_CONFIG_PATH = ROOT_DIR / "config" / "scheduler_config_v8.json"
_CSV_PATH = ROOT_DIR / "data" / "processed" / "pl5_processed.csv"
_SHADOW_DIR = ROOT_DIR / "logs" / "shadow" / "orientation_head"
_STATE_PATH = _SHADOW_DIR / "state.json"

# 配置段默认值（真源 config/scheduler_config_v8.json 的 orientation_head 段）
_SECTION_DEFAULTS: dict[str, Any] = {
    # 【2026-10-04 标注】enabled=False 为**故意关闭**，非待激活。
    # 源码实测 apply 近似恒等（零假设 Δ=0.00530 vs 注入+10%信号 Δ=0.00537 不可区分，
    # 修正≈0.05% << margin 0.7%），i.i.d. 下无方向性增益。状态须如实标注「未激活/占位」，
    # 不得在产品/运行报告中误读为「已生效」。启用须先有方向性证据并重标定，否则保持关闭。
    "enabled": False,
    "mode": "shadow",
    "eta": 0.10,
    "shrink": 0.30,
    "min_hist": 60,
    "temp": 1.0,
    "ledger_dir": "logs/shadow/orientation_head",
    "observation_family": OBSERVATION_FAMILY,
}

_STATE_SCHEMA = "orientation_head_state.v1"


# ── 配置读取（is_enabled 的唯一数据源，只读 JSON，不读历史数据）─────────────
def _load_section() -> dict[str, Any]:
    """读 scheduler_config_v8.json 的 orientation_head 段并与默认值合并。

    读取/解析失败时返回纯默认值（enabled=False，fail-closed 到影子纪律）。
    """
    section: dict[str, Any] = dict(_SECTION_DEFAULTS)
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        sec = raw.get("orientation_head") if isinstance(raw, dict) else None
        if isinstance(sec, dict):
            section.update({k: v for k, v in sec.items() if v is not None})
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(
            "[orientation_head] 配置读取失败, 影子保持关闭(fail-closed): %s", exc
        )
    return section


def is_enabled() -> bool:
    """配置开关（C4 零开销路径：只读配置 JSON，不读历史数据、不 import 重路径）。

    任何异常（文件缺失/JSON 损坏/键缺失）一律返回 False —— fail-closed：
    宁可不跑影子，不可碰生产。
    """
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        sec = raw.get("orientation_head") if isinstance(raw, dict) else None
        if not isinstance(sec, dict):
            return False
        return bool(sec.get("enabled", False))
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(
            "[orientation_head] 配置读取失败, 影子保持关闭(fail-closed): %s", exc
        )
        return False


# ── 历史数据只读加载 ────────────────────────────────────────────────────────
def _period_key(period: str) -> tuple[int, str]:
    """期号排序键：纯数字期号按整数比较，异常格式退化为字符串比较。"""
    try:
        return (int(str(period)), "")
    except (TypeError, ValueError):
        return (-1, str(period))


class OrientationFeatures:
    """取向特征提取器（5 位置 × 8 窗口 × 3 统计量 = 120 维，因果）。"""

    SCALES: tuple[int, ...] = SCALES
    STATS: tuple[str, ...] = STATS
    POSITIONS: tuple[str, ...] = POSITIONS

    @staticmethod
    def load_history() -> tuple[list[str], np.ndarray]:
        """只读加载 pl5_processed.csv。

        Returns:
            (periods, digits)：期号字符串列表（按文件顺序，升序）与
            (T, 5) int64 逐期开奖数字矩阵（列序 = POSITIONS）。
        """
        periods: list[str] = []
        rows: list[list[int]] = []
        with open(_CSV_PATH, "r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                periods.append(str(row["period"]))
                rows.append([int(row[pos]) for pos in POSITIONS])
        return periods, np.asarray(rows, dtype=np.int64).reshape(-1, N_POSITIONS)

    @staticmethod
    def extract(counts: np.ndarray, T: int) -> tuple[np.ndarray, dict[str, Any]]:
        """提取截至第 T 期之前（含第 T-1 期、不含第 T 期及以后）的取向特征。

        Args:
            counts: (T_total, 5) 逐期开奖数字矩阵（可长于 T，内部只取前 T 行，
                保证前缀不变性——截断数据集重算特征逐值相等）。
            T: 参与特征计算的历史期数（使用 counts[:T]）。

        Returns:
            (f_flat, nested)：f_flat 为 (120,) float64 展平特征（展平顺序
            p → s → stat；窗口不足时 share/z 为 NaN、top2_hot 为 0），
            nested 为 {position: {str(scale): {"share", "z", "top2_hot"}}}
            嵌套字典（不足窗口 share/z 为 None）。
        """
        digits = np.asarray(counts, dtype=np.int64)[:T]
        f_flat = np.full(FEAT_DIM, np.nan, dtype=np.float64)
        nested: dict[str, dict[str, dict[str, Any]]] = {
            pos: {} for pos in POSITIONS
        }
        if T < 2:
            # 不足 2 期：所有窗口不足，缺数不补零（share/z 全 NaN、top2_hot 0）
            for pi, pos in enumerate(POSITIONS):
                for s in SCALES:
                    nested[pos][str(s)] = {"share": None, "z": None, "top2_hot": 0}
            return f_flat, nested

        onehot = (
            digits[:, None, :] == np.arange(N_DIGITS)[None, :, None]
        ).astype(np.float64)  # (T, 10, 5)
        cum = np.cumsum(onehot, axis=0)  # C[t, d, p]
        c_end = cum[T - 1]  # 截至上一期的累计计数 (10, 5)
        p_hat = c_end / float(T)  # 长期边际 (10, 5)

        for pi, pos in enumerate(POSITIONS):
            top2 = set(np.argsort(-p_hat[:, pi])[:2].tolist())
            for si, s in enumerate(SCALES):
                idx = pi * FEATS_PER_POSITION + si * len(STATS)
                if T - 1 - s < 0:
                    # 窗口不足：缺数不补零（share/z 报告 null，top2_hot 0）
                    nested[pos][str(s)] = {"share": None, "z": None, "top2_hot": 0}
                    continue
                win = c_end[:, pi] - cum[T - 1 - s, :, pi]  # (10,) 窗口计数
                d_hot = int(np.argmax(win))
                share = float(win[d_hot]) / float(s)
                ph = float(p_hat[d_hot, pi])
                if 0.0 < ph < 1.0:
                    z = float(win[d_hot] - s * ph) / float(
                        np.sqrt(s * ph * (1.0 - ph))
                    )
                else:
                    z = float("nan")
                top2_hot = 1.0 if (T >= MIN_TOP2_HIST and d_hot in top2) else 0.0
                f_flat[idx] = share
                f_flat[idx + 1] = z
                f_flat[idx + 2] = top2_hot
                nested[pos][str(s)] = {
                    "share": None if np.isnan(share) else round(share, 6),
                    "z": None if np.isnan(z) else round(z, 6),
                    "top2_hot": int(top2_hot),
                }
        return f_flat, nested

    @staticmethod
    def to_payload(features: np.ndarray) -> list[Any]:
        """展平特征 → JSON 可序列化列表（NaN → null，缺数不补零）。"""
        out: list[Any] = []
        for v in np.asarray(features, dtype=np.float64).ravel():
            out.append(None if np.isnan(v) else round(float(v), 6))
        return out


def _long_run_marginal(digits: np.ndarray, T: int) -> np.ndarray:
    """长期边际 p_base：p̂_{p,d} = C[T-1, d, p] / T。

    Returns:
        (5, 10) float64，每行（每位置）和为 1；T=0 时回退均匀 0.1。
    """
    if T <= 0:
        return np.full((N_POSITIONS, N_DIGITS), 1.0 / N_DIGITS, dtype=np.float64)
    d = np.asarray(digits, dtype=np.int64)[:T]
    onehot = (d[:, None, :] == np.arange(N_DIGITS)[None, :, None]).astype(
        np.float64
    )  # (T, 10, 5)
    counts_end = onehot.sum(axis=0)  # (10, 5)
    pb = counts_end / float(T)  # (10, 5)
    return pb.T.copy()  # (5, 10)


class OrientationHeadLearner:
    """影子 Δ-head 学习器：p ∝ p_base·exp(temp·Δ)，在线梯度 + shrink 收缩。

    收缩范式沿用 online_regret_weights 8fd4c45 方案 A：每次更新后
    ``W ← (1 - shrink)·W``（锚点 = 0 = 无方向性零假设）。零假设参照下期望
    梯度为零，乘性收缩把 Δ 拉回 0（单测 sanity 锁死 max|Δ| < 0.05）。
    """

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        section = dict(_SECTION_DEFAULTS)
        if isinstance(cfg, dict):
            section.update({k: v for k, v in cfg.items() if v is not None})
        self.eta: float = float(section.get("eta", 0.10))
        self.shrink: float = float(section.get("shrink", 0.30))
        self.temp: float = float(section.get("temp", 1.0))
        self.W: np.ndarray = np.zeros(
            (N_POSITIONS, N_DIGITS, FEATS_PER_POSITION), dtype=np.float64
        )
        self.n_updates: int = 0
        self.write_failures: int = 0
        # 幂等保护：最近一次已学习的期号（主链补跑/重跑同日期不重复 update+shrink）
        self.last_learned_period: str | None = None

    # ── 基线 ────────────────────────────────────────────────────────────
    def p_base(self, counts: np.ndarray, T: int) -> np.ndarray:
        """长期边际基线 p_base（(5, 10)，每行和为 1）。"""
        return _long_run_marginal(counts, T)

    # ── 预测 / 更新 ─────────────────────────────────────────────────────
    def predict(
        self, features: np.ndarray, p_base: np.ndarray
    ) -> tuple[np.ndarray, list[list[int]]]:
        """影子预测：Δ = einsum(W, f) → p ∝ p_base·exp(temp·Δ)。

        Args:
            features: (120,) 展平特征（NaN 视为 0，不足窗口不贡献）。
            p_base: (5, 10) 长期边际基线。

        Returns:
            (delta, top8)：delta (5, 10) per-position per-digit 偏移；
            top8 为每位置按 p ∝ p_base·exp(temp·Δ) 降序的前 8 个数字。
        """
        f_p = self._prepare_features(features)
        # Δ[p,d] = Σ_k W[p,d,k]·f[p,k]（ARCH 写作 einsum('pyd->py') 的展开式）
        delta = np.einsum("pdk,pk->pd", self.W, f_p)
        p_pred = np.asarray(p_base, dtype=np.float64) * np.exp(self.temp * delta)
        sums = p_pred.sum(axis=1, keepdims=True)
        safe = np.where(sums > 0, sums, 1.0)
        p_pred = np.where(sums > 0, p_pred / safe, p_base)
        top8 = [
            np.argsort(-p_pred[pi])[:8].astype(int).tolist()
            for pi in range(N_POSITIONS)
        ]
        return delta, top8

    def update(
        self, features: np.ndarray, actual: np.ndarray,
        learned_period: str | None = None,
    ) -> dict[str, Any]:
        """在线更新一步：∇NLL 梯度 + 收缩（W ← (1-shrink)·W）。

        Args:
            features: (120,) 展平特征（对应上一期之前的因果窗口）。
            actual: (5,) 上一期真实开奖数字（逐位置）。
            learned_period: 本步学习对应的已开奖期号；与上次相同则跳过
                （幂等保护：主链补跑/重跑同一天不重复 update+shrink）。

        Returns:
            更新信息 dict（n_updates / max_abs_delta / skipped，供日志与对账）。
        """
        if learned_period is not None and learned_period == self.last_learned_period:
            return {
                "n_updates": self.n_updates,
                "max_abs_delta": 0.0,
                "skipped": True,
                "reason": "idempotent_same_period",
            }
        f_p = self._prepare_features(features)
        delta = np.einsum("pdk,pk->pd", self.W, f_p)
        # 数值稳定 softmax(temp·Δ)
        logits = self.temp * delta
        logits = logits - logits.max(axis=1, keepdims=True)
        q = np.exp(logits)
        q = q / q.sum(axis=1, keepdims=True)
        onehot = np.zeros((N_POSITIONS, N_DIGITS), dtype=np.float64)
        act = np.asarray(actual, dtype=np.int64).ravel()[:N_POSITIONS]
        onehot[np.arange(N_POSITIONS), act] = 1.0
        grad = (q - onehot)[:, :, None] * f_p[:, None, :]  # (5, 10, 24)
        self.W = self.W - self.eta * grad
        self.W = self.W * (1.0 - self.shrink)  # 8fd4c45 方案 A 收缩
        self.n_updates += 1
        self.last_learned_period = learned_period
        return {
            "n_updates": self.n_updates,
            "max_abs_delta": float(np.max(np.abs(delta))),
            "skipped": False,
        }

    # ── 状态持久化（状态文件与影子证据同域，不污染生产 models/）──────────
    def load_state(self) -> None:
        """从 state.json 恢复 W（缺失/损坏回零态，fail-open）。"""
        try:
            state_path = _STATE_PATH  # 调用期取模块全局（conftest 隔离可重定向）
            if not state_path.exists():
                return
            data = json.loads(state_path.read_text(encoding="utf-8"))
            w = np.asarray(data.get("W"), dtype=np.float64)
            if w.shape != self.W.shape:
                raise ValueError(f"状态 W 形状不匹配: {w.shape} != {self.W.shape}")
            self.W = w
            self.n_updates = int(data.get("n_updates", 0))
            self.write_failures = int(data.get("write_failures", 0))
            self.last_learned_period = data.get("last_learned_period")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(
                "[orientation_head] 状态文件读取失败, 影子学习器回零态(fail-open): %s",
                exc,
            )
            self.W = np.zeros_like(self.W)

    def save_state(self) -> bool:
        """把 W / 计数持久化到 state.json（影子域内，失败仅 warning）。"""
        try:
            state_path = _STATE_PATH  # 调用期取模块全局（conftest 隔离可重定向）
            state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema": _STATE_SCHEMA,
                "W": self.W.tolist(),
                "n_updates": int(self.n_updates),
                "write_failures": int(self.write_failures),
                "last_learned_period": self.last_learned_period,
                "updated_at": now_utc8().isoformat(timespec="seconds"),
            }
            state_path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            return True
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(
                "[orientation_head] 状态写盘失败(仅计数, 不阻断): %s", exc
            )
            return False

    # ── 内部 ────────────────────────────────────────────────────────────
    def _prepare_features(self, features: np.ndarray) -> np.ndarray:
        """(120,) 展平特征 → (5, 24) 逐位置矩阵（NaN→0、应用尺度归一）。"""
        f = np.nan_to_num(
            np.asarray(features, dtype=np.float64).ravel(), nan=0.0
        )
        if f.size != FEAT_DIM:
            raise ValueError(f"特征维数不符: {f.size} != {FEAT_DIM}")
        return f.reshape(N_POSITIONS, FEATS_PER_POSITION) * _FEATURE_SCALE


class ShadowLedger:
    """影子台账：逐期 JSONL 追加写（只增不改）+ 观察记录组装。"""

    def __init__(self, ledger_dir: str | Path | None = None) -> None:
        if ledger_dir is not None:
            self.ledger_dir = Path(ledger_dir)
        else:
            self.ledger_dir = _SHADOW_DIR  # 调用期取模块全局（conftest 隔离）
        self.write_failures = 0

    def daily_file(self) -> Path:
        """当日影子文件路径：orientation_head_<YYYYMMDD>.jsonl。"""
        return self.ledger_dir / f"orientation_head_{now_utc8():%Y%m%d}.jsonl"

    def append(self, record: dict[str, Any]) -> bool:
        """追加一条影子记录（JSONL 只增不改；失败仅 warning 并计数）。"""
        try:
            self.ledger_dir.mkdir(parents=True, exist_ok=True)
            with open(self.daily_file(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            return True
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            self.write_failures += 1
            logger.warning(
                "[orientation_head] 影子记录写盘失败(累计 %d 次): %s",
                self.write_failures,
                exc,
            )
            return False

    def observation_record(self, record: dict[str, Any]) -> dict[str, Any]:
        """组装观察类信号记录（与 _log_observation 的 {ts, period, category,
        payload} schema 对齐；source_metrics.period 供台账取期号）。"""
        period = str(record.get("period", ""))
        return {
            "ts": now_utc8().isoformat(),
            "period": period,
            "category": OBSERVATION_FAMILY,
            "source_metrics": {"period": period},
            "payload": record,
        }


# ── 模块 API：run_shadow（主链唯一调用入口，全异常 fail-open）───────────────
def _count_history_before(periods: list[str], period: str) -> int:
    """统计严格早于 period 的历史期数（期号升序假设，遇首个不小于即止）。"""
    key = _period_key(period)
    n = 0
    for p in periods:
        if _period_key(p) < key:
            n += 1
        else:
            break
    return n


def run_shadow(period: str) -> dict[str, Any] | None:
    """单期影子运行（R1/R3 主链入口）。

    流程：配置门（关闭即 None，零开销）→ 只读 CSV → 特征提取（因果）→
    p_base → 影子预测 → 上一期对账回填 + 学习器更新（梯度+shrink）→
    状态/影子落盘 → 返回观察记录。

    Returns:
        观察记录 dict（交给 SelfLearningSystem._log_observation 写
        observations.jsonl）；关闭 / 历史不足 / 任何异常 → None。
    """
    cfg = _load_section()
    if not bool(cfg.get("enabled", False)):
        return None  # C4：关闭态零开销，不读历史数据、不写任何文件
    try:
        min_hist = int(cfg.get("min_hist", 60))
        periods, digits = OrientationFeatures.load_history()
        n = _count_history_before(periods, str(period))
        if n < min_hist:
            logger.info(
                "[orientation_head] 历史不足跳过本期影子: period=%s n_hist=%d "
                "< min_hist=%d（缺数不补零）",
                period,
                n,
                min_hist,
            )
            return None

        learner = OrientationHeadLearner(cfg)
        learner.load_state()
        ledger = ShadowLedger()

        # 特征（因果：只用 counts[:n]，含上一期、绝不含当期）
        f_flat, nested = OrientationFeatures.extract(digits, n)
        f_learn = np.nan_to_num(f_flat, nan=0.0)
        pb = learner.p_base(digits, n)
        delta, top8 = learner.predict(f_learn, pb)

        # 上一期对账回填（学习闭环证据）：用上一期之前的特征 + 上一期真实开奖
        prev_result: dict[str, Any] | None = None
        if n >= 2:
            f_prev, _ = OrientationFeatures.extract(digits, n - 1)
            f_prev_learn = np.nan_to_num(f_prev, nan=0.0)
            pb_prev = learner.p_base(digits, n - 1)
            _delta_prev, top8_prev = learner.predict(f_prev_learn, pb_prev)
            actual = digits[n - 1]
            learner.update(f_prev_learn, actual, learned_period=str(periods[n - 1]))
            prev_result = {
                "period": str(periods[n - 1]),
                "hit_top8": {
                    pos: bool(int(actual[pi]) in top8_prev[pi])
                    for pi, pos in enumerate(POSITIONS)
                },
            }

        learner.save_state()

        insufficient = bool(np.isnan(f_flat).any())
        record: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "period": str(period),
            "ts": now_utc8().isoformat(),
            "n_hist": int(n),
            "features": nested,
            "features_flat": OrientationFeatures.to_payload(f_flat),
            "p_base": {
                pos: [round(float(x), 6) for x in pb[pi]]
                for pi, pos in enumerate(POSITIONS)
            },
            "delta": {
                pos: [round(float(x), 6) for x in delta[pi]]
                for pi, pos in enumerate(POSITIONS)
            },
            "delta_top8": {
                pos: [int(d) for d in top8[pi]]
                for pi, pos in enumerate(POSITIONS)
            },
            "prev_period_result": prev_result,
            "applied": False,  # C2 验收锚点：恒为 False
            "insufficient": insufficient,
            "config": {
                "eta": float(cfg.get("eta", 0.10)),
                "shrink": float(cfg.get("shrink", 0.30)),
                "temp": float(cfg.get("temp", 1.0)),
                "scales": list(SCALES),
            },
            "degraded": False,
            "degrade_reason": "",
        }
        ledger.append(record)
        max_abs = float(np.nanmax(np.abs(delta))) if delta.size else 0.0
        logger.info(
            "[orientation_head] 影子运行完成: period=%s n_hist=%d max|Δ|=%.6f "
            "applied=false write_failures=%d",
            period,
            n,
            max_abs,
            ledger.write_failures,
        )
        return ledger.observation_record(record)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[orientation_head] 影子运行跳过(fail-open): %s", exc)
        return None


logger.info("[orientation_head] 影子模块加载(旁路影子管道, 默认 enabled=false)")


# ── 模块 API：apply 真接入（apply_correction / get_apply_weight）────────────
def get_apply_weight() -> float:
    """读配置的 apply_weight（接线门：<=0 或读取失败一律 0.0 = 纯影子熔断）。

    与 ``is_enabled()`` 同风格：只读配置 JSON，不读历史数据、不 import 重路径。
    """
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        sec = raw.get("orientation_head") if isinstance(raw, dict) else None
        if not isinstance(sec, dict):
            return 0.0
        w = float(sec.get("apply_weight", 0.0) or 0.0)
        return w if w > 0.0 else 0.0
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(
            "[orientation_head] apply_weight 读取失败, 熔断为纯影子: %s", exc
        )
        return 0.0


def apply_correction(prediction: dict, period: str) -> dict[str, Any] | None:
    """Δ-head apply 真接入（客户 2026-10-01 指示）。

    在生产预测字典（``{位置: {"fused_probs", "top_k", "probabilities", ...}}``）
    落盘前做取向校正：复用 120 维因果取向特征提取与影子学习器权重，对每位置
    算 10 维 Δ_d（clip [−3,+3]），按 ``fp_new[d] = fp[d]·exp(apply_weight·Δ_d)``
    修正 fused_probs 并 rescale 守恒（Σ(fp_new) == Σ(fp 原)），重算 top-8 与
    对齐概率（Σ=1），回写三件套（fused_probs/top_k/probabilities）+ 审计键
    （orientation_applied / orientation_top_k_changed / orientation_weight）。

    - 熔断 = apply_weight=0 回纯影子（get_apply_weight 与本函数双重门）；
    - i.i.d. 仅作效验基线（PRD O8），不是「禁止偏离基线」的禁令；
    - 防御 fail-open：fp 缺失/长度≠10/Σ≤0、Δ 含 NaN/Inf、state 损坏 →
      返回 None 且 prediction 原样（两阶段提交：先全量计算校验、后原子回写）；
    - 学习器全零/无数据时 Δ≡0 → 恒等退化（冷启动安全，top_k 不变）。

    Args:
        prediction: 生产预测字典（成功时就地修改；失败时保证未被触碰）。
        period: 目标期号字符串（特征只取严格早于该期的历史，因果）。

    Returns:
        审计摘要 dict（applied/weight/period/top_k_changed/changed_positions/
        max_abs_delta）；熔断或任何防御失败 → None。
    """
    try:
        cfg = _load_section()
        weight = float(cfg.get("apply_weight", 0.0) or 0.0)
        if not (weight > 0.0):
            return None  # 熔断：apply_weight<=0 回纯影子，prediction 原样

        # state 预检：损坏（非法 JSON/形状不符/含 NaN）→ fail-open 返回 None，
        # 而非静默零态（零态会把「state 损坏」伪装成冷启动恒等）。
        if _STATE_PATH.exists():
            try:
                raw_state = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
                w_arr = np.asarray(raw_state.get("W"), dtype=np.float64)
                if w_arr.shape != (
                    N_POSITIONS,
                    N_DIGITS,
                    FEATS_PER_POSITION,
                ) or not bool(np.all(np.isfinite(w_arr))):
                    return None
            except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(
                    "[orientation_head] apply 状态预检失败(fail-open): %s", exc
                )
                return None

        learner = OrientationHeadLearner(cfg)
        learner.load_state()  # 预检通过后：成功加载或文件缺失回零态（Δ≡0）
        periods, digits = OrientationFeatures.load_history()
        n = _count_history_before(periods, str(period))
        f_flat, _ = OrientationFeatures.extract(digits, n)
        f_p = learner._prepare_features(f_flat)  # NaN→0 + 尺度归一（冷启动 Δ≡0）
        delta = np.einsum("pdk,pk->pd", learner.W, f_p)
        if not bool(np.all(np.isfinite(delta))):
            return None  # Δ 含 NaN/Inf：fail-open
        delta = np.clip(delta, -3.0, 3.0)  # 10 维 Δ_d 截断到 [−3,+3]

        # 两阶段提交·阶段一：全位置计算并校验，任一失败 → 整体放弃（原样）
        updates: dict[str, dict[str, Any]] = {}
        for pi, pos in enumerate(POSITIONS):
            pd_ = prediction.get(pos)
            if not isinstance(pd_, dict) or pd_.get("fused_probs") is None:
                return None  # fp 缺失
            fp = np.asarray(pd_["fused_probs"], dtype=np.float64).ravel()
            if fp.size != N_DIGITS or not bool(np.all(np.isfinite(fp))):
                return None  # fp 长度≠10 或含非有限值
            s_fp = float(fp.sum())
            if not (s_fp > 0.0):
                return None  # Σ(fp)≤0
            fp_new = fp * np.exp(weight * delta[pi])
            s_new = float(fp_new.sum())
            if not (s_new > 0.0) or not bool(np.all(np.isfinite(fp_new))):
                return None
            fp_new = fp_new * (s_fp / s_new)  # 守恒：Σ(fp_new) == Σ(fp 原)
            top8 = np.argsort(-fp_new)[:8].astype(int).tolist()
            old_top8 = [int(x) for x in (pd_.get("top_k") or [])][:8]
            top_k_changed = top8 != old_top8
            p8 = fp_new[top8]
            s8 = float(p8.sum())
            if not (s8 > 0.0):
                return None
            updates[pos] = {
                # 禁 round fused_probs：全精度浮点，不做任何舍入
                "fused_probs": [float(x) for x in fp_new],
                "top_k": [int(d) for d in top8],
                # Σ=1 且与 top_k 逐位对齐（F4-4 不变量）
                "probabilities": [float(x) for x in (p8 / s8)],
                "orientation_top_k_changed": bool(top_k_changed),
            }

        # 两阶段提交·阶段二：原子回写三件套 + 审计键
        changed_positions: list[str] = []
        for pos in POSITIONS:
            upd = updates[pos]
            pd_ = prediction[pos]
            pd_["fused_probs"] = upd["fused_probs"]
            pd_["top_k"] = upd["top_k"]
            pd_["probabilities"] = upd["probabilities"]
            pd_["orientation_applied"] = True
            pd_["orientation_top_k_changed"] = upd["orientation_top_k_changed"]
            pd_["orientation_weight"] = weight
            if upd["orientation_top_k_changed"]:
                changed_positions.append(pos)
        return {
            "applied": True,
            "weight": weight,
            "period": str(period),
            "top_k_changed": {
                pos: bool(updates[pos]["orientation_top_k_changed"])
                for pos in POSITIONS
            },
            "changed_positions": changed_positions,
            "max_abs_delta": float(np.max(np.abs(delta))),
        }
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(
            "[orientation_head] apply 校正失败(fail-open, prediction 原样): %s", exc
        )
        return None
