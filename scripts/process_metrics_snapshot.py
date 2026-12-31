#!/usr/bin/env python3
"""统一过程量快照 —— 客户 2026-11-19 新授权唯一验收口径的每周期固定产物。

口径（30 天复盘 §六 P0 落地）
----------------------------
客户 2026-11-19 拍板：**唯一验收口径 = 持续值 + 切换频率两类值**。本脚本把这两类
过程量做成每周期固定产物，供下游稳定读取，不接生产主链、不改任何生产状态。

    * 持续值：C(k) 条件曲线（含二项/置换描述量、随 k 的加权趋势）+ LSK 动能分位。
      ⛔ 判据是 **C(k) 随 k 的走向**（正 = 连号惯性 / 负 = 均值回归），
      不是「C 是否 = 0.5」。
    * 切换频率：状态转移率/持续率、游程统计（run≥3 / run≥5 占比）、
      块级 lag-1 依赖（多个窗口全报）。

安全边界（生产模式·硬约束）
---------------------------
- **新增独立只读产物脚本**：不改 pkl/权重/171 列契约/门限/配置；不写
  models/、config/、data/、health/；只写 ``logs/process_metrics_*.json``。
- 结构 = **纯计算核心 + 薄 I/O 外壳**：
  ``compute_process_metrics`` 是零 I/O 纯函数（不读盘、不落盘、不调用任何会
  读历史的入口），回归测试只测它；``load_hist_from_csv`` / ``build_snapshot`` /
  ``main`` 是薄外壳，负责唯一一次 CSV 读与唯一一次 logs 落盘。
- ⛔ **纯描述**：不产出「有信号/无信号/可否下注」裁决，不产权重，不带
  NO_EDGE / BELOW_GATE / edge_detected 之类否决字段；``verdict_style`` 恒为
  ``"descriptive"``。p / q / 置换 p 只是描述性读数，不承担准入或否决职责。
- ⛔ **不混入任何合成/占位/造假读数**：全部数值来自真实 CSV 逐行解析后的 0/1 序列。
- ⛔ **两条实测纠偏（2026-11-19 主理人 trust-but-verify）**：
  ① ``C(k) trend.slope`` 的符号**不是稳健的惯性判据**（拼接长游程序列 C(1) 已饱和
  ≈0.96、斜率反而轻微为负；i.i.d. 斜率可为正）。C(k) 曲线与斜率照常落盘，但只作
  「随 k 走向」的描述读数，不作硬判；稳健判据是转移率 / 平均游程 / max|C-0.5| / 置换门。
  ② LSK ``continuation.satisfied`` 已被证伪（纯随机满足率 47.37%），**不得**当持续值
  判据或裁决依据。口径声明随产物 ``reading_notes`` 落盘。
- **双源真实性**：计算源 = ``data/processed/pl5_processed.csv``；生产唯一真源 =
  ``data/raw/pl5_history.txt``（无表头、空格分隔 10 列、7783 期、无尾换行）。两者行数 /
  sha256 前 16 / 末期号都记录进 ``data_source``；末期号不一致只标 ``severity``，不抛异常。
- **旁路只读 + 永不阻塞**：``main()`` **恒返回 0**，任意异常收敛为产物里的
  ``severity`` 字段；落盘走 ``_atomic_write``（uuid tmp → ``os.replace`` → 4 次退避重试），
  规避 2026-10-25 双触发 Windows 共享冲突。

复用而非重造
------------
- ``src.core.adaptive.state_conditional``：``cond_curve`` / ``cond_curve_test`` /
  ``block_dependence`` / ``weighted_trend``（纯 numpy，无 I/O）。
- ``src.core.analysis.local_state_kinetics``：``build_series`` / ``run_lengths`` /
  ``evaluate_signature``（纯算子，零 I/O）。⛔ **不调用** ``compute_lsk()``——它内部
  ``_load_history()`` 会读盘，且顶层 ``import signal_gate`` 关联日志 sink；本模块
  把该 import 做成 **函数体内惰性导入**，确保 pytest 收集期零副作用、纯函数零 I/O。
- ``src.core.utils.time_utils.now_utc8``：统一 +08:00 时区时间戳。

CLI
---
    python scripts/process_metrics_snapshot.py [--date YYYYMMDD] [--csv PATH]

返回码：**恒为 0**（旁路只读产物绝不打断日循环）；数据不足 / 双源不一致 / 计算异常
一律写进产物 ``severity``（ok / warning / error / unknown）与 ``severity_reasons``。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import numpy as np

# 直接以 ``python scripts/process_metrics_snapshot.py`` 运行时 sys.path[0] 是
# scripts/，拿不到 src 包；照 scripts/short_term_tv_audit.py 的既有范式把项目根
# 放进 sys.path（⛔ 只放 ROOT，不放 scripts/，避免同名文件遮蔽标准库）。
# 被 pytest 以 ``import scripts.xxx`` 导入时 ROOT 已在路径里，此判断不产生副作用。
_ROOT: Path = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.adaptive.state_conditional import (  # noqa: E402
    block_dependence,
    cond_curve,
    cond_curve_test,
    weighted_trend,
)
from src.core.utils.time_utils import now_utc8  # noqa: E402

# 位置/特征名与 src.core.analysis.local_state_kinetics 的常量保持一致。
# 这里只保留「名字常量」（不 import 该模块，理由见模块 docstring 的惰性导入说明），
# 且 RNG offset 一律以本模块的固定次序计算 —— 与 prereg 里实际计算的子集无关，
# 从而保证「只算 B」与「先算 A 再算 B」拿到完全相同的 B 随机流。
POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
FEATURES: tuple[str, ...] = ("parity", "size")

_LOG_DIR: Path = _ROOT / "logs"
_DEFAULT_CSV: Path = _ROOT / "data" / "processed" / "pl5_processed.csv"
_RAW_TRUTH: Path = _ROOT / "data" / "raw" / "pl5_history.txt"

# 顶层 schema 版本常量（照 scripts/data_quality_gate.py:45 的黄金范式）。
SCHEMA: str = "pl5.process_metrics/1.0"

# 描述性读数口径声明。⛔ 两条实测纠偏（主理人 2026-11-19 trust-but-verify）：
#  ① C(k) trend.slope 的**符号不是稳健的惯性判据**：拼接长游程序列 C(1)≈0.96 已饱和，
#     随 k 增大事件数骤减、C(k) 轻微回落 ⇒ 斜率轻微为负（实测 -0.00201），
#     而 i.i.d. 序列斜率反而可为正（+0.00653）。斜率只作「随 k 走向」的描述读数。
#  ② LSK continuation.satisfied 已被证伪：纯随机下满足率 47.37%
#     （local_state_kinetics.NULL_CONTINUATION_SATISFIED_RATE），不得当持续值判据/裁决。
_READING_NOTES: dict[str, str] = {
    "c_curve_trend": (
        "trend.slope 仅描述 C(k) 随 k 的走向，不作惯性/反惯性硬判据"
        "（实测拼接长游程序列斜率可为负、i.i.d. 可为正）；拐点/量级以 C(k) 曲线本身为准"
    ),
    "lsk_continuation": (
        "continuation.satisfied 为描述性读数，纯随机下满足率 47.37%"
        "（NULL_CONTINUATION_SATISFIED_RATE），不得作持续值判据或裁决依据"
    ),
    "usage_policy": (
        "无显著性裁决；全部读数 descriptive；不作放行/否决依据、不产权重、不产生下注建议"
    ),
}

# ── 预注册切法（全部原样落盘，禁止事后挑好看的）───────────────────────────────
# 来源 ① 客户 2026-11-19 新原则：唯一验收口径只看「持续值 + 切换频率」两类值，
#        故 kmax / min_events / min_run_options / block_windows / features / positions
#        全部事前冻结，两档连长（run≥3 与 run≥5）与两个块窗口都报、不挑。
# 来源 ② 2026-11-07 RNG 流污染教训：共享单 rng 贯穿多个检验时，先跑阶段会消耗随机数、
#        把后跑阶段的置换零分布整体移位（同 seed 实测 p=0.9281 vs 0.9182）。
#        ⇒ 每条序列 × 每个置换检验各取独立同种子派生生成器（见 _independent_rng）。
# 来源 ③ LSK 切法敏感实证：同一信号用「连长≥3」类比得分位 79%，用「连长≥5」
#        类比得分位 53%（79% vs 53%）⇒ 判据不稳定，两档必须并列呈现。
PREREG: dict[str, Any] = {
    "schema_version": "1.0",
    "kmax": 8,
    "min_events": 30,
    "min_run_options": [3, 5],
    "block_windows": [20, 50],
    "n_perm": 2000,
    "features": ["parity", "size"],
    "positions": ["wan", "qian", "bai", "shi", "ge"],
    "seed": 20261119,
    "rng_dispatch": "per-series-independent-seed",
    # 以下 5 项与 local_state_kinetics.DEFAULT_CFG 同值，显式列出以便全部预注册落盘。
    "kinetic_windows": [10, 20],
    "forward_k": 5,
    "continuation_pct": 0.75,
    "min_analogue": 30,
    "primary_window": 10,
    "provenance": (
        "客户 2026-11-19 新原则（唯一验收口径=持续值+切换频率，切法事前预注册）；"
        "2026-11-07 RNG 流污染教训（共享单 rng 使先跑阶段消耗随机数、后跑零分布整体移位，"
        "同 seed p=0.9281 vs 0.9182）；LSK 连长切法敏感（run>=3 分位 79% vs run>=5 53%）。"
    ),
}

# (metric, w) -> 稳定整数码。⛔ 不使用 Python 内置 hash（跨进程随机化会破坏可复现性）。
_METRIC_CODE: dict[str, int] = {
    "cond_curve_test": 1,
    "block_dependence": 2,
}

_DISCLAIMER: str = (
    "本产物基于真实开奖数据 data/processed/pl5_processed.csv 逐行解析计算，仅给出"
    "【描述性过程量】：持续值（C(k) 条件曲线、随 k 的加权趋势、LSK 动能分位）与"
    "切换频率（状态转移率/持续率、游程统计、块级 lag-1 依赖）。所有切法均在 prereg "
    "中事前预注册并原样落盘。不做显著性裁决、不判定信号真伪、不作放行或否决依据、"
    "不产出任何模型权重或下注建议；p 值/置换 p 值仅作描述性读数。"
)


# ── 纯计算核心辅助 ────────────────────────────────────────────────────────────


def _rng_offset(prereg: dict[str, Any], pos: str, feat: str, metric: str, w: int = 0) -> int:
    """把 (pos, feature, metric, w) 稳定映射为整数 offset。

    采用结构化定长组合而非字符串 hash，保证跨进程、跨 Python 版本逐位一致；
    offset 与「本次实际计算了哪些序列」无关，只由该检验自身的四元组决定。

    Args:
        prereg: 预注册切法字典（用到 ``block_windows``）。
        pos: 位置名，取值必须在 :data:`POSITIONS` 内。
        feat: 特征名，取值必须在 :data:`FEATURES` 内。
        metric: 检验名，取值必须在 :data:`_METRIC_CODE` 内。
        w: 块窗口；``0`` 表示该检验不带窗口维度（如 C(k) 条件曲线）。

    Returns:
        非负整数 offset。
    """
    pos_i: int = POSITIONS.index(pos)
    feat_i: int = FEATURES.index(feat)
    metric_i: int = _METRIC_CODE[metric]
    w_i: int = 0
    if w:
        w_i = int(list(prereg["block_windows"]).index(int(w))) + 1
    return pos_i * 100_000 + feat_i * 10_000 + metric_i * 1_000 + w_i * 100


def _independent_rng(
    prereg: dict[str, Any], pos: str, feat: str, metric: str, w: int = 0
) -> np.random.Generator:
    """为「一条序列 × 一个置换检验」取一个独立同种子派生生成器。

    ⛔⛔ RNG 流分派铁律（2026-11-07 实证教训，勿改）：
    **绝不能让一个 rng 贯穿多个检验**。共享单 rng 时，先跑阶段消耗的随机数会把
    后跑阶段的置换零分布整体移位（同 seed 下 p=0.9281 vs 0.9182），使结论依赖
    执行顺序、不可复现。此处每次调用都从 ``seed + offset`` 重新构造生成器，
    offset 只由 (pos, feature, metric, w) 决定 ⇒ 计算顺序不影响任何单项结果。

    Args:
        prereg: 预注册切法字典（用到 ``seed`` / ``block_windows``）。
        pos: 位置名。
        feat: 特征名。
        metric: 检验名（``cond_curve_test`` / ``block_dependence``）。
        w: 块窗口，非块检验传 0。

    Returns:
        全新的 ``numpy.random.Generator``。
    """
    return np.random.default_rng(int(prereg["seed"]) + _rng_offset(prereg, pos, feat, metric, w))


def _run_stats(rl: np.ndarray) -> dict[str, float | int]:
    """由 ``run_lengths(b)`` 导出游程数/平均长度/最长游程/run≥3 与 run≥5 占比。

    Args:
        rl: ``run_lengths`` 返回的「截至 t 的连续同状态长度」数组。

    Returns:
        描述性游程统计字典。
    """
    starts: np.ndarray = np.flatnonzero(rl == 1)
    if starts.size == 0:
        return {
            "n_runs": 0,
            "mean_run_length": 0.0,
            "max_run": 0,
            "frac_runs_ge_3": 0.0,
            "frac_runs_ge_5": 0.0,
        }
    lengths: np.ndarray = np.diff(np.append(starts, int(rl.size)))
    return {
        "n_runs": int(lengths.size),
        "mean_run_length": round(float(lengths.mean()), 4),
        "max_run": int(lengths.max()),
        "frac_runs_ge_3": round(float((lengths >= 3).mean()), 4),
        "frac_runs_ge_5": round(float((lengths >= 5).mean()), 4),
    }


def _trend_all_finite(b: np.ndarray, kmax: int) -> dict[str, Any]:
    """全部有限 C(k) 层的加权趋势（与 cond_curve_test 的 min_events 过滤版互补）。

    客户判据是「C(k) 随 k 的走向」，故额外给出不过 ``min_events`` 过滤的全层斜率，
    让下游能同时看到「有效层趋势」与「全层趋势」。纯描述，不参与任何裁决。

    Args:
        b: 0/1 状态序列。
        kmax: 最大连长层数。

    Returns:
        含 ``n_layers``/``slope``/``r`` 的字典；有限层不足 2 时斜率为 ``None``
        并附 ``note``（诚实标注「不可定义」，不填零、不造假）。
    """
    c, m = cond_curve(b, kmax)
    keep: np.ndarray = np.isfinite(c) & (m > 0)
    n_layers: int = int(keep.sum())
    if n_layers < 2:
        return {
            "n_layers": n_layers,
            "slope": None,
            "r": None,
            "note": "有限 C(k) 层不足 2，斜率不可定义（描述性，非裁决）",
        }
    ks: np.ndarray = np.arange(1, kmax + 1)
    t: dict[str, float] = weighted_trend(ks[keep], c[keep], m[keep])
    slope: float = float(t["slope"])
    r: float = float(t["r"])
    return {
        "n_layers": n_layers,
        "slope": round(slope, 5) if math.isfinite(slope) else None,
        "r": round(r, 5) if math.isfinite(r) else None,
    }


def _lsk_signatures(
    b: np.ndarray,
    cur_state: int,
    cur_run: int,
    prereg: dict[str, Any],
    evaluate_signature: Any,
) -> list[dict[str, Any]]:
    """用 LSK 现成纯算子在传入 hist 上复算动能分位（⛔ 不调用 compute_lsk）。

    ``run≥3`` 与 ``run≥5`` 两档**都报**，不因 ``current_run`` 不足而静默丢弃
    （LSK 79% vs 53% 切法敏感教训）；是否「当前触发」以布尔字段如实标注。

    Args:
        b: 0/1 状态序列。
        cur_state: 末位当前状态。
        cur_run: 末位当前连长。
        prereg: 预注册切法字典。
        evaluate_signature: ``local_state_kinetics.evaluate_signature`` 函数对象
            （由调用方惰性导入后传入，保持本模块顶层零 I/O）。

    Returns:
        每个 min_run 一档的签名读数列表。
    """
    cfg: dict[str, Any] = {
        "kinetic_windows": list(prereg["kinetic_windows"]),
        "forward_k": int(prereg["forward_k"]),
        "continuation_pct": float(prereg["continuation_pct"]),
        "min_analogue": int(prereg["min_analogue"]),
        "primary_window": int(prereg["primary_window"]),
    }
    pw_key: str = "W%d" % int(prereg["primary_window"])
    out: list[dict[str, Any]] = []
    for raw_mr in prereg["min_run_options"]:
        mr: int = int(raw_mr)
        sig: dict[str, Any] = evaluate_signature(b, cur_state, cur_run, mr, cfg)
        kin: dict[str, Any] = dict((sig.get("kinetics") or {}).get(pw_key) or {})
        out.append(
            {
                "min_run": mr,
                "current_run": int(cur_run),
                "current_run_triggered": bool(cur_run >= mr),
                "state": int(cur_state),
                "analogue_n": int(sig.get("analogue_n", 0)),
                "kinetic_now": kin.get("kinetic_now"),
                "percentile_now": kin.get("percentile_now"),
                "band": kin.get("band", "NA"),
                "continuation": sig.get("continuation", {}),
                "verdict_style": "descriptive",
            }
        )
    return out


def compute_process_metrics(hist: dict, prereg: dict) -> dict:
    """纯计算核心：由 ``hist`` 计算 5 位置 × 2 特征的「持续值 + 切换频率」。

    ⛔ **零 I/O 硬约束**：不读任何文件、不写任何文件、不调用 ``compute_lsk()``
    （它会 ``_load_history()`` 读盘）、不产时间戳。所有随机数由
    :func:`_independent_rng` 按 (pos, feature, metric, w) 独立派生，同一
    ``prereg`` 两次调用结果逐位相同。

    Args:
        hist: ``{period: {pos: digit}}``，period 为可排序的期号键（int 或等宽 str），
            digit 为 0-9 整数；与 :func:`load_hist_from_csv` 的输出一致。
        prereg: 预注册切法字典（默认 :data:`PREREG`），原样回显到 ``prereg_echo``。

    Returns:
        ``{"persistence": {...}, "switch_frequency": {...},
        "prereg_echo": prereg, "n_series": <位置数×特征数>,
        "verdict_style": "descriptive"}``。两级键均为 ``[pos][feature]``。

    Raises:
        ValueError: ``hist`` 为空，或某条序列长度 < 2。
    """
    if not hist:
        raise ValueError("hist 为空：无法构造任何 0/1 序列")

    # 惰性导入 LSK **纯算子**：local_state_kinetics 顶层会 import signal_gate
    # （关联日志 sink）。把 import 放到函数体内可确保 pytest 收集期不触发它；
    # 且这里只用纯算子在传入的 hist 上复算，绝不调用会读历史的 compute_lsk()。
    from src.core.analysis.local_state_kinetics import (
        build_series,
        evaluate_signature,
        run_lengths,
    )

    positions: list[str] = list(prereg["positions"])
    features: list[str] = list(prereg["features"])
    kmax: int = int(prereg["kmax"])
    min_events: int = int(prereg["min_events"])
    n_perm: int = int(prereg["n_perm"])
    windows: list[int] = [int(w) for w in prereg["block_windows"]]

    persistence: dict[str, dict[str, Any]] = {}
    switch_frequency: dict[str, dict[str, Any]] = {}

    for pos in positions:
        persistence[pos] = {}
        switch_frequency[pos] = {}
        for feat in features:
            b: np.ndarray = build_series(hist, pos, feat)
            if b.size < 2:
                raise ValueError(
                    "序列长度不足 2（pos=%s feat=%s n=%d）" % (pos, feat, int(b.size))
                )

            # ── 持续值 ──────────────────────────────────────────────────
            # ⛔ 每个置换检验独立派生 rng，绝不共享流（见 _independent_rng docstring）。
            rng_cc: np.random.Generator = _independent_rng(prereg, pos, feat, "cond_curve_test")
            cct: dict[str, Any] = cond_curve_test(
                b, kmax, rng_cc, n_perm=n_perm, min_events=min_events
            )
            trend: dict[str, Any] = dict(cct.get("trend") or {})
            rl: np.ndarray = run_lengths(b)
            cur_state: int = int(b[-1])
            cur_run: int = int(rl[-1])
            persistence[pos][feat] = {
                "cond_curve_test": cct,
                "trend_slope": trend.get("slope"),
                "trend_r": trend.get("r"),
                "trend_all_finite": _trend_all_finite(b, kmax),
                "lsk": {
                    "current_state": cur_state,
                    "current_run": cur_run,
                    "signatures": _lsk_signatures(
                        b, cur_state, cur_run, prereg, evaluate_signature
                    ),
                },
            }

            # ── 切换频率 ────────────────────────────────────────────────
            n_switches: int = int(np.count_nonzero(b[1:] != b[:-1]))
            n_steps: int = int(b.size - 1)
            transition_rate: float = n_switches / n_steps
            blocks: dict[str, Any] = {}
            for w in windows:
                rng_blk: np.random.Generator = _independent_rng(
                    prereg, pos, feat, "block_dependence", w
                )
                blocks["W%d" % w] = block_dependence(
                    b, w, rng_blk, n_perm=n_perm
                )
            switch_frequency[pos][feat] = {
                "transition_rate": round(float(transition_rate), 6),
                "persistence_rate": round(float(1.0 - transition_rate), 6),
                "n_transitions": n_switches,
                "n_steps": n_steps,
                "run_stats": _run_stats(rl),
                "block_dependence": blocks,
            }

    return {
        "persistence": persistence,
        "switch_frequency": switch_frequency,
        "prereg_echo": prereg,
        "n_series": len(positions) * len(features),
        "verdict_style": "descriptive",
        # ⛔ 描述性口径声明随产物落盘：斜率符号与 LSK 延续布尔都**不是**判据。
        "reading_notes": dict(_READING_NOTES),
    }


# ── 薄 I/O 外壳 ──────────────────────────────────────────────────────────────


def load_hist_from_csv(path: str | Path) -> tuple[dict, str]:
    """从真实 CSV 读出 ``hist`` 与末行期号（唯一一次生产数据读）。

    表头固定为 ``period,date,wan,qian,bai,shi,ge,parse_line``（CRLF）。
    只读，绝不写该文件。

    Args:
        path: CSV 路径。

    Returns:
        ``(hist, last_period)``：``hist = {int(period): {pos: int(digit)}}``，
        ``last_period`` 为末行期号的原始字符串。

    Raises:
        ValueError: 文件不存在 / 缺列 / 期号非整数或空 / 期号非单调递增 /
            期号重复 / 任一位非 0-9 整数 / 无数据行。
    """
    csv_path: Path = Path(path)
    if not csv_path.exists():
        raise ValueError("CSV 不存在: %s" % csv_path)

    required: list[str] = ["period"] + list(POSITIONS)
    hist: dict[int, dict[str, int]] = {}
    prev_period: int | None = None
    last_period: str = ""

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames: list[str] = [str(x) for x in (reader.fieldnames or [])]
        missing: list[str] = [col for col in required if col not in fieldnames]
        if missing:
            raise ValueError("CSV 缺必需列 %s（实际表头 %s）" % (missing, fieldnames))

        for line_no, row in enumerate(reader, start=2):
            raw_period: str = str(row.get("period") or "").strip()
            if not raw_period:
                raise ValueError("第 %d 行 period 为空" % line_no)
            try:
                period: int = int(raw_period)
            except ValueError as exc:
                raise ValueError(
                    "第 %d 行 period 非整数: %r" % (line_no, raw_period)
                ) from exc
            if prev_period is not None and period <= prev_period:
                raise ValueError(
                    "第 %d 行 period 非单调递增或重复（前值 %d，当前 %d）"
                    % (line_no, prev_period, period)
                )
            prev_period = period

            digits: dict[str, int] = {}
            for pos in POSITIONS:
                raw_digit: str = str(row.get(pos) or "").strip()
                if not raw_digit or not raw_digit.isdecimal():
                    raise ValueError(
                        "第 %d 行 %s 非整数: %r" % (line_no, pos, raw_digit)
                    )
                digit: int = int(raw_digit)
                if not 0 <= digit <= 9:
                    raise ValueError(
                        "第 %d 行 %s 超出 0-9: %d" % (line_no, pos, digit)
                    )
                digits[pos] = digit
            hist[period] = digits
            last_period = raw_period

    if not hist:
        raise ValueError("CSV 无数据行: %s" % csv_path)
    return hist, last_period


def _raw_source_meta() -> dict[str, Any]:
    """只读生产真源 ``data/raw/pl5_history.txt``，取行数/sha256_16/末期号/末行 5 位号。

    生产唯一真源口径：无表头、空格分隔 10 列、``parts[0]``=期号、
    ``parts[2:7]``=5 位开奖号、7783 期、无尾换行。⛔ 只读，绝不写；缺失或解析失败
    一律降级为 ``status`` 字段而不抛异常（日循环不可被旁路只读产物打断）。
    """
    meta: dict[str, Any] = {
        "file": str(_RAW_TRUTH).replace("\\", "/"),
        "role": "production_truth",
        "splitlines": 0,
        "data_rows": 0,
        "sha256_16": "",
        "last_period": "",
        "last_digits": [],
        "status": "missing",
    }
    if not _RAW_TRUTH.exists():
        return meta
    try:
        raw: bytes = _RAW_TRUTH.read_bytes()
        lines: list[str] = raw.decode("utf-8").splitlines()
        meta["splitlines"] = int(len(lines))
        meta["data_rows"] = int(len(lines))  # 无表头 => 行数即数据行数
        meta["sha256_16"] = hashlib.sha256(raw).hexdigest()[:16]
        if lines:
            parts: list[str] = lines[-1].split()
            meta["last_period"] = str(parts[0]) if parts else ""
            try:
                meta["last_digits"] = [int(x) for x in parts[2:7]]
            except (ValueError, IndexError):
                meta["last_digits"] = []
        meta["status"] = "ok"
    except Exception as exc:  # 只读真源失败也要收敛，不抛
        meta["status"] = "error: %s: %s" % (type(exc).__name__, exc)
    return meta


def _atomic_write(path: Path, text: str) -> None:
    """原子写：uuid 唯一 ``.tmp`` → ``os.replace`` → 4 次退避重试。

    照 ``scripts/data_quality_gate.py:268`` 黄金范式，规避 2026-10-25 双触发导致的
    Windows 共享冲突：多个进程各写各的唯一 tmp，读者只会看到完整 JSON。

    Args:
        path: 目标文件（本脚本只在 logs/ 下调用）。
        text: 已序列化的完整 UTF-8 文本。

    Raises:
        OSError: 4 次退避重试后仍无法 replace。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path = path.with_name("%s.%s.tmp" % (path.name, uuid.uuid4().hex[:8]))
    try:
        tmp.write_text(text, encoding="utf-8")
        last_exc: OSError | None = None
        for attempt in range(4):
            try:
                os.replace(str(tmp), str(path))
                last_exc = None
                break
            except OSError as exc:
                last_exc = exc
                time.sleep(0.05 * (attempt + 1))
        if last_exc is not None:
            raise last_exc
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def build_snapshot(csv_path: str | Path) -> dict:
    """薄外壳：读 CSV → 调纯计算核心 → 组装顶层产物（不落盘）。

    Args:
        csv_path: 真实 CSV 路径。

    Returns:
        顶层快照字典，字段见模块 docstring / 验收口径。
    """
    path: Path = Path(csv_path)
    hist, last_period = load_hist_from_csv(path)
    core: dict[str, Any] = compute_process_metrics(hist, PREREG)

    raw: bytes = path.read_bytes()
    text: str = raw.decode("utf-8")
    lines: list[str] = text.splitlines()
    csv_rows: int = sum(1 for _ in csv.DictReader(lines))
    csv_sha16: str = hashlib.sha256(raw).hexdigest()[:16]
    csv_last_digits: list[int] = [int(hist[max(hist)][pos]) for pos in POSITIONS]

    # ── 双源真实性核对（只读）：processed CSV 是计算源，data/raw/pl5_history.txt 是生产真源 ──
    raw_meta: dict[str, Any] = _raw_source_meta()
    raw_last: str = str(raw_meta.get("last_period") or "")
    raw_digits: list[int] = list(raw_meta.get("last_digits") or [])
    if raw_meta.get("status") == "ok" and raw_last:
        consistency_status: str = (
            "consistent" if raw_last == last_period else "inconsistent"
        )
    else:
        consistency_status = "unverifiable"
    if consistency_status == "consistent":
        if not raw_digits:
            digits_status: str = "unverifiable"
        else:
            digits_status = (
                "consistent" if raw_digits == csv_last_digits else "inconsistent"
            )
    else:
        digits_status = "unverifiable"

    # ⛔ 不一致 / 不可核对只标 severity，绝不抛异常（旁路只读产物不得打断日循环）。
    severity: str = "ok"
    severity_reasons: list[str] = []
    if consistency_status == "inconsistent":
        severity = "warning"
        severity_reasons.append(
            "生产真源与 processed CSV 末期号不一致：raw=%s csv=%s"
            % (raw_last, last_period)
        )
    elif consistency_status == "unverifiable":
        severity = "warning"
        severity_reasons.append(
            "生产真源末期号不可核对（status=%s）" % raw_meta.get("status")
        )
    if digits_status == "inconsistent":
        severity = "warning"
        severity_reasons.append("生产真源末行 5 位号与 CSV 末行不一致")
    if len(hist) < 200:
        severity = "error"
        severity_reasons.append("数据不足：n_periods=%d (<200)" % len(hist))
    if not severity_reasons:
        severity_reasons.append("真实 CSV 与生产真源双源核对通过；全部读数 descriptive")

    # 【跨年重置 2026-12-31】目标期 = 下一开奖期号：跨年归零（2026351→2027001），
    # 不能直接 int+1（会算成不存在的 2026352）。CSV 有 date 列时走开奖日历；
    # 取不到日期/异常则保守回退 +1。
    target_period: str = str(int(last_period) + 1)
    try:
        _last_line = [ln for ln in lines if ln.strip()][-1]
        _last_fields = next(csv.reader([_last_line]))
        if len(_last_fields) >= 2 and _last_fields[0].strip() == str(last_period).strip():
            from src.core.adaptive.period_calendar import compute_next_period

            target_period = str(
                compute_next_period(int(last_period), _last_fields[1].strip())
            )
    except Exception:
        pass

    return {
        "schema": SCHEMA,
        "schema_version": str(PREREG["schema_version"]),
        "generated_at": now_utc8().isoformat(),
        "severity": severity,
        "severity_reasons": severity_reasons,
        "n_periods": int(len(hist)),
        "last_period": last_period,
        # ⛔ 现算不复制：目标期由开奖日历从末行期号现算（跨年归零），不读别处「下期」字段。
        "target_period": target_period,
        "data_source": {
            # 兼容旧字段，下游按这些键稳定读取
            "file": str(path).replace("\\", "/"),
            "splitlines": int(len(lines)),
            "csv_rows": csv_rows,
            "sha256_16": csv_sha16,
            "primary": "data/processed/pl5_processed.csv",
            "production_truth": "data/raw/pl5_history.txt",
            "files": {
                "processed_csv": {
                    "file": str(path).replace("\\", "/"),
                    "role": "compute_source",
                    "splitlines": int(len(lines)),
                    "data_rows": csv_rows,
                    "sha256_16": csv_sha16,
                    "last_period": last_period,
                    "last_digits": csv_last_digits,
                    "status": "ok",
                },
                "raw_history_txt": raw_meta,
            },
            "last_period_consistency": {
                "processed_csv": last_period,
                "raw_history_txt": raw_last,
                "status": consistency_status,
                "digits_status": digits_status,
                "conclusion": (
                    "两源末期号均为 %s，一致" % last_period
                    if consistency_status == "consistent"
                    else "两源末期号不一致或不可核对，仅标 severity，不抛异常"
                ),
            },
        },
        "data_authenticity": "real_csv",
        "prereg": PREREG,
        "persistence": core["persistence"],
        "switch_frequency": core["switch_frequency"],
        "n_series": int(core["n_series"]),
        "verdict_style": "descriptive",
        "reading_notes": core["reading_notes"],
        "disclaimer": _DISCLAIMER,
    }


def _range_str(values: list[float], fmt: str = "%.5f") -> str:
    """把一组真实读数格式化为 ``[min,max]``；空集合诚实返回 ``NA``（不填数）。"""
    if not values:
        return "NA"
    return ("[" + fmt + "," + fmt + "]") % (min(values), max(values))


def _snapshot_readings(snap: dict[str, Any]) -> dict[str, Any]:
    """从产物中汇总 4 组真实读数（供 CLI 打印与验收取证，绝不编造）。

    Args:
        snap: :func:`build_snapshot` 的输出。

    Returns:
        含 trend 斜率 / 转移率 / block r_lag1 的列表与 LSK 触发签名数。
    """
    slopes: list[float] = []
    transition_rates: list[float] = []
    r_lag1: list[float] = []
    lsk_triggered: int = 0
    for pos in PREREG["positions"]:
        for feat in PREREG["features"]:
            p: dict[str, Any] = snap["persistence"][pos][feat]
            s: Any = p.get("trend_slope")
            if isinstance(s, (int, float)) and math.isfinite(float(s)):
                slopes.append(float(s))
            sf: dict[str, Any] = snap["switch_frequency"][pos][feat]
            transition_rates.append(float(sf["transition_rate"]))
            for blk in sf["block_dependence"].values():
                v: Any = blk.get("r_lag1")
                if isinstance(v, (int, float)) and math.isfinite(float(v)):
                    r_lag1.append(float(v))
            lsk_triggered += sum(
                1
                for sig in p["lsk"]["signatures"]
                if bool(sig["current_run_triggered"])
            )
    return {
        "trend_slopes": slopes,
        "transition_rates": transition_rates,
        "r_lag1": r_lag1,
        "lsk_triggered": lsk_triggered,
    }


def _safe_snapshot(csv_path: str) -> dict[str, Any]:
    """包装 :func:`build_snapshot`：任意异常收敛成 ``severity=unknown`` 的产物。

    ⛔ 绝不抛出 —— 本脚本是旁路只读产物，任何失败都不能打断日循环（照
    ``scripts/data_quality_gate.py:302`` 的 run() 范式）。
    """
    try:
        return build_snapshot(csv_path)
    except Exception as exc:  # 永不抛出：失败也留下一份诚实标注的降级产物
        return {
            "schema": SCHEMA,
            "schema_version": str(PREREG["schema_version"]),
            "generated_at": now_utc8().isoformat(),
            "severity": "unknown",
            "severity_reasons": [
                "快照计算失败: %s: %s" % (type(exc).__name__, exc)
            ],
            "error": "%s: %s" % (type(exc).__name__, exc),
            "n_periods": 0,
            "last_period": "",
            "target_period": "",
            "data_source": {
                "file": str(csv_path).replace("\\", "/"),
                "splitlines": 0,
                "csv_rows": 0,
                "sha256_16": "",
                "primary": "data/processed/pl5_processed.csv",
                "production_truth": "data/raw/pl5_history.txt",
                "files": {},
                "last_period_consistency": {
                    "processed_csv": "",
                    "raw_history_txt": "",
                    "status": "unverifiable",
                    "digits_status": "unverifiable",
                    "conclusion": "快照计算失败，未做双源核对",
                },
            },
            "data_authenticity": "unavailable",
            "prereg": PREREG,
            "persistence": {},
            "switch_frequency": {},
            "n_series": 0,
            "verdict_style": "descriptive",
            "reading_notes": dict(_READING_NOTES),
            "disclaimer": _DISCLAIMER,
        }


def main() -> int:
    """CLI 入口：**恒返回 0**（调用方据此判定「快照已执行」，而非「数据合格」）。

    照 ``scripts/data_quality_gate.py:338`` 黄金范式：任意异常都被
    :func:`_safe_snapshot` 收敛进产物的 ``severity`` 字段；数据不足
    （n_periods<200）只标 ``severity=error``，不再用退出码 3 打断日循环。
    落盘一律走 :func:`_atomic_write`（uuid tmp + os.replace + 4 次退避重试）。
    """
    parser = argparse.ArgumentParser(
        description="PL5 统一过程量快照（持续值 + 切换频率，纯描述只读产物）"
    )
    parser.add_argument(
        "--date",
        default=None,
        help="产物日期标记 YYYYMMDD；默认取 now_utc8() 当天",
    )
    parser.add_argument(
        "--csv",
        default=str(_DEFAULT_CSV),
        help="真实开奖 CSV 路径；默认 data/processed/pl5_processed.csv",
    )
    args = parser.parse_args()
    date_str: str = args.date or now_utc8().strftime("%Y%m%d")

    snap: dict[str, Any] = _safe_snapshot(args.csv)
    payload: str = json.dumps(snap, ensure_ascii=False, indent=2)
    dated_path: Path = _LOG_DIR / ("process_metrics_%s.json" % date_str)
    latest_path: Path = _LOG_DIR / "process_metrics_latest.json"
    for target in (dated_path, latest_path):
        try:
            _atomic_write(target, payload)
        except Exception as exc:  # 写失败也只警告，绝不抛、绝不改退出码
            print(
                "PROCESS_METRICS_WRITE_WARN target=%s err=%s: %s"
                % (target.name, type(exc).__name__, exc)
            )

    if snap["severity"] == "unknown":
        print(
            "PROCESS_METRICS_DEGRADED severity=unknown error=%s"
            % snap.get("error", "")
        )
        return 0
    if snap["severity"] == "error" and snap["n_periods"] < 200:
        print(
            "PROCESS_METRICS_NO_DATA n_periods=%d (<200) severity=error"
            % snap["n_periods"]
        )
        return 0

    readings: dict[str, Any] = _snapshot_readings(snap)
    consistency: dict[str, Any] = snap["data_source"]["last_period_consistency"]
    print(
        "PROCESS_METRICS_OK last_period=%s n_periods=%d target_period=%s "
        "trend_slope=%s transition_rate=%s block_r_lag1=%s "
        "lsk_triggered=%d sha256_16=%s severity=%s truth_consistency=%s"
        % (
            snap["last_period"],
            snap["n_periods"],
            snap["target_period"],
            _range_str(readings["trend_slopes"], "%.5f"),
            _range_str(readings["transition_rates"], "%.4f"),
            _range_str(readings["r_lag1"], "%.4f"),
            readings["lsk_triggered"],
            snap["data_source"]["sha256_16"],
            snap["severity"],
            consistency["status"],
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
