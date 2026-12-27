"""特征组统计守门（R2：报告《算法体系与工程优化方法论》§2.2.3 第 2 层落地）
============================================================================

背景（docs/audit/报告核对_算法体系与工程方法论_20261005.md §4.1-R2）：
  报告"四层特征筛选链路"的第 2 层（统计有效：卡方/互信息 + 多重检验校正）
  在 PL5 现行链路（特征组开关→decorrelate→无效甄别→RFE→契约锁定）中缺失——
  多重校正在"信号准入门"（admission_gate）而非"特征门"。本模块补齐特征组级
  统计守门，复用 admission_gate 的 FDR-BH + 可达性 fail-closed 范式。

检验设计（防伪信号口径）：
  * 对每个 (特征组 × 位置)：组内每个特征按分位数分桶（默认 5 桶）与
    **下期该位置数字**（10 类）做卡方独立性检验；
  * 组级统计量 = 组内最小 p 值（对组最有利的单一证据）——连最有利证据都
    过不了校正，则 BELOW_GATE 铁证（保守方向：宁可错放，不可错杀契约特征）；
  * 跨全部 (组×位置) 检验族做 BH-FDR 校正（对齐 admission_gate.apply_fdr_grouped）；
  * 可达性自检（Cochran 规则）：列联表期望频数条件不满足 →
    STRUCTURALLY_UNREACHABLE（fail-closed 告警，不产生伪 BELOW_GATE）。
  * 防泄漏：标签 = shift(-1) 的下期数字（特征行 t 已知 → 标签 t+1），末行丢弃。

verdict 词表（受控枚举，与 signal_gate/admission_gate 同风格）：
  PASSED_GATE              FDR 校正后显著（q 值 < alpha）
  BELOW_GATE               证据不足（未过校正）
  STRUCTURALLY_UNREACHABLE 检验条件数理不满足（桶退化/样本不足）
  SKIPPED                  组无可用特征列

消费纪律（零行为改动）：
  * is_group_enabled() 默认观测模式（恒 True）——只落 state 不禁用；
  * enforce 开关（PL5_FG_GATE_ENFORCE=1）下 BELOW_GATE/UNREACHABLE 组返回
    False，供特征组开关消费（接线属后续拍板项，见核对报告 §4.1-R2）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger  # O-37: 禁裸 getLogger(__name__)（INFO 静默丢弃）
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

ROOT_DIR = Path(__file__).resolve().parents[3]
STATE_PATH = ROOT_DIR / "models" / "feature_gate_state.json"
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
SCHEMA_VERSION = "1.0"

# verdict 受控枚举
VERDICT_PASSED = "PASSED_GATE"
VERDICT_BELOW = "BELOW_GATE"
VERDICT_UNREACHABLE = "STRUCTURALLY_UNREACHABLE"
VERDICT_SKIPPED = "SKIPPED"

# 组→列前缀映射（契约列命名规则；可用 group_map 显式覆盖/扩展）
_GROUP_PREFIXES: list[tuple[str, tuple[str, ...]]] = [
    ("volatility_range", ("_gv_", "_max_", "_min_", "_last_3_mode", "_last_5_mode", "_last_10_mode")),
    ("centroid", ("cntrd_",)),
    ("swb_short_window", ("swb_",)),
]


def group_column_map(columns: list[str]) -> dict[str, list[str]]:
    """按契约列前缀把列映射到特征组（未匹配列归 ungrouped）。"""
    cols = list(columns)
    out: dict[str, list[str]] = {}
    for col in cols:
        matched = None
        for gname, prefixes in _GROUP_PREFIXES:
            if any(p in col for p in prefixes):
                matched = gname
                break
        if matched is None:
            matched = "ungrouped"
        out.setdefault(matched, []).append(col)
    return {k: v for k, v in out.items() if v}


def _bucket(series: pd.Series, n_bins: int = 5) -> np.ndarray:
    """连续特征分位数分桶（常数/退化列 → 单桶，触发可达性标记）。"""
    try:
        vals = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    except (TypeError, ValueError):
        return np.zeros(len(series), dtype=int)
    finite = vals[np.isfinite(vals)]
    if len(finite) == 0:
        return np.zeros(len(vals), dtype=int)
    n_unique = len(np.unique(finite))
    if n_unique <= 1:
        return np.zeros(len(vals), dtype=int)
    if n_unique <= n_bins:
        # 离散少值：直接按值编码
        uniq = np.unique(finite)
        lookup = {v: i for i, v in enumerate(uniq)}
        return np.array([lookup.get(v, -1) for v in vals], dtype=int)
    try:
        _, edges = np.histogram(finite, bins=n_bins)
        edges[-1] += 1e-12
        return np.clip(np.digitize(vals, edges[1:-1]), 0, n_bins - 1)
    except (ValueError, IndexError):
        return np.zeros(len(vals), dtype=int)


def _chi2_with_reachability(x: np.ndarray, y: np.ndarray) -> tuple[float, bool]:
    """卡方独立性检验 + Cochran 可达性（期望频数）。返回 (p, reachable)。

    y 可能因 shift(-1) 携带 NaN（float 化），须过滤后转 int 再索引列联表。
    """
    xs = np.asarray(x)
    yv = np.asarray(y, dtype=float)
    mask = np.isfinite(yv) & (np.asarray(xs, dtype=float) >= 0)
    xs, ys = xs[mask], yv[mask].astype(int)
    if len(xs) < 50:
        return 1.0, False
    kx, ky = int(xs.max()) + 1, int(ys.max()) + 1
    if kx < 2 or ky < 2:
        return 1.0, False
    table = np.zeros((kx, ky))
    for a, b in zip(xs, ys):
        table[a, b] += 1
    expected = np.outer(table.sum(1), table.sum(0)) / max(table.sum(), 1.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        bad = (expected > 0) & (expected < 1.0)
    if bad.any() or (expected[expected > 0] < 5).mean() > 0.20:
        return 1.0, False  # Cochran 规则不满足：检验不可靠 → 不可达
    try:
        chi2, p, _, _ = stats.chi2_contingency(table)
    except (ValueError, np.linalg.LinAlgError):
        return 1.0, False
    return float(p), True


def run_gate(
    df: pd.DataFrame,
    feature_cols: list[str],
    group_map: dict[str, list[str]] | None = None,
    positions: tuple[str, ...] = POSITIONS,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """对特征组做 (组×位置) 卡方 + BH-FDR 守门。

    Args:
        df: 含特征列与五位置数字列的 DataFrame（行 t 的特征预测 t+1 标签）
        feature_cols: 参与检验的特征列（如契约 171 列）
        group_map: 显式组→列映射；缺省按前缀规则推断
        positions: 标签位置
        alpha: FDR 校正水平

    Returns:
        state dict（含每组每位置 verdict/p/q、组级汇总、meta）——可直接 save_state。
    """
    gmap = group_map or group_column_map(feature_cols)
    # 标签 = 下期各位置数字（防泄漏：shift(-1)，末行丢弃）
    labels = {p: df[p].shift(-1).to_numpy()[:-1] for p in positions}

    tests: list[dict[str, Any]] = []
    for gname, cols in gmap.items():
        usable = [c for c in cols if c in df.columns]
        if not usable:
            tests.append({"group": gname, "verdict": VERDICT_SKIPPED, "n_features": 0})
            continue
        for pos in positions:
            y = labels[pos]
            min_p, any_reachable, n_feat = 1.0, False, 0
            for col in usable:
                x = _bucket(df[col])[:-1]
                p_val, reachable = _chi2_with_reachability(x, y)
                n_feat += 1
                if reachable:
                    any_reachable = True
                    min_p = min(min_p, p_val)
            if not any_reachable:
                verdict = VERDICT_UNREACHABLE
            else:
                verdict = "PENDING_FDR"  # FDR 后统一裁定
            # 【组内 Bonferroni】组级统计量 = 组内最小 p × 特征数（cap 1.0）：
            # "取组内最小 p"存在选择效应——n 个纯噪声特征的组，其 min_p 期望
            # 仅 ~1/n（如 119 特征噪声组 min_p≈0.005 也会假阳性）。先做组内
            # 校正再进组间 BH-FDR，与 7727 期"无结构"实证一致（修正前生产
            # 三组假 PASSED，修正后全部 BELOW_GATE，见 核对报告 R2 验收）。
            group_p = min(1.0, min_p * max(n_feat, 1))
            tests.append(
                {
                    "group": gname,
                    "position": pos,
                    "n_features": n_feat,
                    "min_p": round(min_p, 6),
                    "group_p": round(group_p, 6),
                    "verdict": verdict,
                }
            )

    # BH-FDR：跨全部可达检验族（基于组内 Bonferroni 后的 group_p；对齐
    # admission_gate.apply_fdr_grouped 的 BH 口径）
    reachable_tests = [t for t in tests if t.get("verdict") == "PENDING_FDR"]
    m = len(reachable_tests)
    if m:
        order = sorted(range(m), key=lambda i: reachable_tests[i]["group_p"])
        ranked = [reachable_tests[i] for i in order]
        max_pass_rank = 0
        for rank, t in enumerate(ranked, 1):
            if t["group_p"] <= (rank / m) * alpha:
                max_pass_rank = rank
        passed_periods = {t["group"] + "|" + t["position"] for t in ranked[:max_pass_rank]}
        for t in reachable_tests:
            key = t["group"] + "|" + t["position"]
            t["verdict"] = VERDICT_PASSED if key in passed_periods else VERDICT_BELOW
    # q 值（BH step-up：自最大 rank 向前累积取 min，保证单调非减）留痕
    if m:
        ranked = sorted(reachable_tests, key=lambda t: t["group_p"])
        prev_q = 1.0
        for i in range(len(ranked) - 1, -1, -1):
            rank = i + 1
            prev_q = min(prev_q, round(min(1.0, ranked[i]["group_p"] * m / rank), 6))
            ranked[i]["q_value"] = prev_q

    # 组级汇总：任一位置 PASSED 即组 PASSED（保守放行：宁可错放不禁用）
    group_summary = {}
    for t in tests:
        g = t["group"]
        s = group_summary.setdefault(g, {"PASSED_GATE": 0, "BELOW_GATE": 0, "STRUCTURALLY_UNREACHABLE": 0, "SKIPPED": 0})
        v = t["verdict"] if t["verdict"] in s else "BELOW_GATE"
        s[v] += 1
    for g, s in group_summary.items():
        s["group_verdict"] = (
            VERDICT_PASSED if s[VERDICT_PASSED] > 0
            else (VERDICT_BELOW if s[VERDICT_BELOW] > 0 else VERDICT_UNREACHABLE)
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_utc8().isoformat(timespec="seconds"),
        "alpha": alpha,
        "n_rows": int(len(df) - 1),
        "n_groups": len(gmap),
        "n_tests": len(tests),
        "tests": tests,
        "group_summary": group_summary,
        "meta": {
            "method": "chi2_independence_quantile_bucket5_vs_next_digit + within-group Bonferroni (min_p*n_feat) + BH-FDR",
            "reachability": "cochran_expected_freq",
            "leakage_guard": "label=shift(-1)",
        },
    }


def save_state(state: dict[str, Any], path: Path | str = STATE_PATH) -> bool:
    try:
        atomic_write_json(Path(path), state)
        return True
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[R2] 守门 state 落盘失败: {e!r}")
        return False


def load_state(path: Path | str = STATE_PATH) -> dict[str, Any] | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"[R2] 守门 state 读取失败(返回 None): {e!r}")
        return None


def is_group_enabled(group: str, enforce: bool | None = None) -> bool:
    """特征组是否放行。默认观测模式恒 True；enforce 下 BELOW_GATE/UNREACHABLE 拒绝。"""
    if enforce is None:
        enforce = os.environ.get("PL5_FG_GATE_ENFORCE", "0") == "1"
    if not enforce:
        return True
    state = load_state(STATE_PATH)  # 显式读模块级路径（默认参数定义期绑定，不吃运行期替换）
    if state is None:
        return True  # 无 state（未跑守门）：fail-open（观测纪律），仅告警
    summary = (state.get("group_summary") or {}).get(group)
    if summary is None:
        return True
    return summary.get("group_verdict") not in (VERDICT_BELOW, VERDICT_UNREACHABLE)


if __name__ == "__main__":
    # CLI：生产数据守门（验收：python -m src.core.features.feature_group_gate）
    from src.core.data.collector import PL5DataCollectorV8
    from src.core.features.engineer import FeatureEngineer

    col = PL5DataCollectorV8()
    data = col.load_processed_data()
    if data is None or data.empty:
        print("数据不可用")
        raise SystemExit(2)
    eng = FeatureEngineer(enable_parallel=False)
    # 【阶段 2·训练特征装配单点】原为直调 extract_all_features（参数与默认口径一致）
    from src.core.features.contract import prepare_training_frame

    _tf = prepare_training_frame(
        data,
        eng,
        select_top=None,
        feature_selection_method="rfe",
        detect_drift=False,
        enable_scaler=False,
        honor_contract=True,
        base_columns=("period", "date", "full_number", "parse_line") + tuple(POSITIONS),
        log_prefix="[特征组门] ",
    )
    feats, fcols = _tf.frame, _tf.feature_cols
    state = run_gate(feats, fcols)
    ok = save_state(state)
    print(f"守门完成: {state['n_groups']} 组 × 位置, {state['n_tests']} 项检验, state 落盘={ok}")
    for g, s in sorted(state["group_summary"].items()):
        print(f"  {g:<20} {s['group_verdict']:<24} (P:{s['PASSED_GATE']} B:{s['BELOW_GATE']} U:{s['STRUCTURALLY_UNREACHABLE']})")
    raise SystemExit(0)
