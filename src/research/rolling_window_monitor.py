"""
滚动窗口短期变化监测模块（用户 2026-08-17 需求）

功能：
  - 一个长度可配置（默认 10 期）的滚动窗口，按固定周期（连续期数）滑动；
  - 对窗口内每位置的digit序列做统计/趋势分析，捕捉近期波动或异常变化；
  - 输出「变化指标（始终计算）+ 预警信号（阈值门控）」；
  - 与现有数据处理流程无缝集成（复用 data/processed/pl5_processed.csv，
    产物落盘 logs/review_kb/rolling_window.json，可被复盘知识库消费）。

设计纪律（与科研平台一致）：
  - 本模块是「监测/观测」层，只产出描述性指标与基于固定阈值的预警；
  - 预警信号仅作证据，绝不自动改写超参/权重/策略（避免注入伪信号）；
  - 全防御式：窗口过短、数据缺失、scipy 缺失均优雅降级，不抛异常中断主循环。
"""

from __future__ import annotations

import json
import logging
import math
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from src.core.utils.time_utils import now_utc8

# 【2026-09-24 O-9 批次C】模块级日志器：except 块禁止 print（客户硬约束）
_LOGGER = logging.getLogger("PL5.src.research.rolling_window_monitor")

# ── 路径 ───────────────────────────────────────────────────────────────
_ROOT = Path(__file__).resolve().parents[2]  # F:/PL5
_PROCESSED = _ROOT / "data" / "processed" / "pl5_processed.csv"
_KB_DIR = _ROOT / "logs" / "review_kb"
# O-8 隔离契约：本常量名必须以 _PATH 结尾，才会被 tests/conftest 的生产写路径反射重定向。
# 原名 `_OUT` 逃出隔离 ⇒ 全量 pytest 会真实覆写生产 logs/review_kb/rolling_window.json。
_OUT_PATH = _KB_DIR / "rolling_window.json"

_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 离散均匀分布 {0..9} 的均值与方差（i.i.d. 基线）
_DIGIT_MEAN = 4.5
_DIGIT_VAR = (10.0**2 - 1.0) / 12.0  # = 8.25


@dataclass
class WindowConfig:
    window_len: int = 10
    step: int = 1
    alpha: float = 0.05
    min_periods: int = 30  # 至少需要多少期才启动滑动历史
    z_threshold: float = 2.0  # 均值偏移 z 阈值
    trend_threshold: float = 0.5  # 窗口内线性趋势斜率阈值（digit/期）
    max_history: int = 50  # 保留最近多少个窗口供历史趋势
    stability_window_len: int = 100  # 【R7】稳定性专用长窗（命中率/CV 口径）
    stability_min_windows: int = 3  # 【R7】稳定性至少需要的非重叠窗数
    enabled: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> WindowConfig:
        d = d or {}
        return cls(
            window_len=int(d.get("window_len", 10)),
            step=max(1, int(d.get("step", 1))),
            alpha=float(d.get("alpha", 0.05)),
            min_periods=int(d.get("min_periods", 30)),
            z_threshold=float(d.get("z_threshold", 2.0)),
            trend_threshold=float(d.get("trend_threshold", 0.5)),
            max_history=int(d.get("max_history", 50)),
            stability_window_len=int(d.get("stability_window_len", 100)),
            stability_min_windows=int(d.get("stability_min_windows", 3)),
            enabled=bool(d.get("enabled", True)),
        )


def _safe_chi2_sf(chi2: float, df: int):
    """chi2 上尾 p 值；scipy 缺失时回退到正态近似（不致命）。"""
    try:
        from scipy import stats

        return float(stats.chi2.sf(chi2, df))
    except Exception:  # 边界统一捕获全部异常（兜底）
        # 粗略回退：用正态近似 chi2≈正态(mean=df, var=2df)
        z = (chi2 - df) / math.sqrt(2.0 * df)
        return float(0.5 * (1.0 + math.erf(-abs(z) / math.sqrt(2.0))))


def _safe_binom_p(x: int, n: int, p: float = 0.1):
    """二项分布（最大频次）双侧 p 值；scipy 缺失时回退（不致命）。"""
    try:
        from scipy import stats

        return float(stats.binomtest(x, n, p).pvalue)
    except Exception:  # 边界统一捕获全部异常（兜底）
        # 回退：用正态近似 binomial
        mu = n * p
        sd = math.sqrt(n * p * (1 - p))
        if sd <= 0:
            return 1.0
        z = (x - mu) / sd
        return float(0.5 * (1.0 + math.erf(-abs(z) / math.sqrt(2.0))))


def analyze_window(vals: np.ndarray, cfg: WindowConfig) -> dict:
    """对单个位置的窗口 digit 序列计算指标 + 预警信号。vals: int 0-9 数组。"""
    n = len(vals)
    arr = np.asarray(vals, dtype=float)
    mean = float(arr.mean())
    std = float(arr.std(ddof=0)) if n > 1 else 0.0

    # 均值偏移 z 分数（相对 i.i.d. 基线）
    se = math.sqrt(_DIGIT_VAR / n) if n > 0 else 0.0
    mean_z = (mean - _DIGIT_MEAN) / se if se > 0 else 0.0

    # 窗口内线性趋势斜率（digit 对期序）
    if n >= 2:
        x = np.arange(n, dtype=float)
        slope = float(np.polyfit(x, arr, 1)[0])
    else:
        slope = 0.0

    # digit 频次分布 vs 均匀（卡方拟合优度）
    counts = np.bincount(arr.astype(int), minlength=10).astype(float)
    expected = n / 10.0
    with np.errstate(divide="ignore", invalid="ignore"):
        chi2 = float(np.sum((counts - expected) ** 2 / expected))
    chi2_p = _safe_chi2_sf(chi2, df=9)

    # 最高频 digit 的二项检验（digit 集中度）
    max_digit = int(np.argmax(counts))
    max_count = int(counts[max_digit])
    max_digit_p = _safe_binom_p(max_count, n, 0.1) if n > 0 else 1.0

    warnings = []
    if n >= 10 and chi2_p < cfg.alpha:
        warnings.append("distribution_anomaly")
    if abs(mean_z) > cfg.z_threshold:
        warnings.append("mean_shift_" + ("up" if mean_z > 0 else "down"))
    if abs(slope) > cfg.trend_threshold:
        warnings.append("trend_drift_" + ("up" if slope > 0 else "down"))
    if n >= 10 and max_digit_p < cfg.alpha:
        warnings.append("digit_concentration")

    return OrderedDict(
        mean=round(mean, 4),
        std=round(std, 4),
        mean_z=round(mean_z, 4),
        trend_slope=round(slope, 4),
        chi2=round(chi2, 4),
        chi2_p=round(chi2_p, 6),
        max_digit=max_digit,
        max_count=max_count,
        max_digit_p=round(max_digit_p, 6),
        warnings=warnings,
    )


# ── 【R7】时间稳定性口径（对照验证报告 2026-10-05 整改项 R7） ──────────────
# 口径一: 跨窗口命中率(数字经验频率)标准差 < 5%（稳定性专用长窗，非短窗 10 期）；
# 口径二: 特征组重要性跨窗口 CV（轻量线性探针，研究域代理口径，非生产 171 列 PI）。
# 二者均为描述性指标 + 固定阈值预警，绝不自动改写超参/权重/策略（本模块铁律）。

_RATE_STD_THRESHOLD = 0.05  # 数字经验频率跨窗标准差阈值（5%）
_GROUP_CV_THRESHOLD = 0.5  # 特征组重要性跨窗 CV 阈值（对照报告 §2.2.5 参考值）


def digit_rate_std_across_windows(vals: np.ndarray, window_len: int) -> dict:
    """口径一：非重叠长窗内各 digit 经验频率，跨窗标准差。

    vals: 完整 digit 序列（int 0-9）。返回 {max_std, mean_std, per_digit_std,
    stable, n_windows}；stable = max_std < 5%。
    注：W=100 时均匀二项噪声 std≈3%，5% 阈值仅对显著结构性偏移报警。
    """
    n = len(vals)
    n_windows = n // window_len if window_len > 0 else 0
    if n_windows < 2:
        return {"ok": False, "reason": "insufficient_windows", "n_windows": n_windows}
    counts = np.zeros((n_windows, 10), dtype=float)
    for k in range(n_windows):
        seg = np.asarray(vals[k * window_len : (k + 1) * window_len], dtype=int)
        counts[k] = np.bincount(seg, minlength=10)
    rates = counts / float(window_len)
    per_digit_std = rates.std(axis=0, ddof=1)
    max_std = float(per_digit_std.max())
    return {
        "ok": True,
        "n_windows": n_windows,
        "window_len": int(window_len),
        "per_digit_std": [round(float(s), 4) for s in per_digit_std],
        "mean_std": round(float(per_digit_std.mean()), 4),
        "max_std": round(max_std, 4),
        "threshold": _RATE_STD_THRESHOLD,
        "stable": bool(max_std < _RATE_STD_THRESHOLD),
    }


_PROBE_GROUPS = ("freq10", "lag1", "lag2")


def _probe_features(series: np.ndarray) -> tuple[np.ndarray, np.ndarray, list[int]]:
    """轻量探针特征（仅历史数字，无泄漏）：freq10/lag1/lag2 三组，X[i]→y[i]。

    返回 (X, y, keep)；keep 为各样本对应的原序列行号（用于窗内样本筛选）。
    """
    n = len(series)
    X, y, keep = [], [], []
    for i in range(10, n):
        w = series[i - 10 : i]
        freq = np.bincount(w.astype(int), minlength=10) / 10.0
        lag1 = np.zeros(10)
        lag1[int(series[i - 1])] = 1.0
        lag2 = np.zeros(10)
        lag2[int(series[i - 2])] = 1.0
        X.append(np.concatenate([freq, lag1, lag2]))
        y.append(int(series[i]))
        keep.append(i)
    return np.asarray(X, dtype=float), np.asarray(y, dtype=int), keep


def group_importance_cv_across_windows(
    df: pd.DataFrame, window_len: int, min_windows: int = 3
) -> dict:
    """口径二：特征组重要性跨窗口 CV（轻量线性探针代理，研究域口径）。

    每个非重叠长窗内训练多项 LogisticRegression（逐位置），组重要性 =
    组内 |coef| 之和占三组总量的份额；跨窗 CV = std/mean。
    CV > 0.5 记 unstable（对照报告 §2.2.5 参考值）；sklearn 缺失优雅降级。
    """
    try:
        from sklearn.linear_model import LogisticRegression
    except Exception:  # 边界统一捕获全部异常（兜底）
        return {"ok": False, "reason": "sklearn_unavailable"}

    n_total = len(df)
    n_windows = n_total // window_len if window_len > 0 else 0
    if n_windows < min_windows:
        return {"ok": False, "reason": "insufficient_windows", "n_windows": n_windows}

    cv_rows: dict[str, list[float]] = {g: [] for g in _PROBE_GROUPS}
    for pos in _POSITIONS:
        series = df[pos].to_numpy()
        X, y, keep = _probe_features(series)
        # X[i] 对应原序列第 keep[i] 行 → 窗 k 覆盖原行 [k*W,(k+1)*W)
        keep_arr = np.asarray(keep)
        for k in range(n_windows):
            lo, hi = k * window_len, (k + 1) * window_len
            m = (keep_arr >= lo) & (keep_arr < hi)
            if m.sum() < 30:
                continue
            try:
                clf = LogisticRegression(max_iter=200)
                clf.fit(X[m], y[m])
                coef = np.abs(clf.coef_).sum(axis=0)  # 组内 |coef| 合计（跨类求和）
                g_imp = {
                    "freq10": float(coef[0:10].sum()),
                    "lag1": float(coef[10:20].sum()),
                    "lag2": float(coef[20:30].sum()),
                }
                tot = sum(g_imp.values())
                if tot <= 1e-9:
                    continue
                for g in _PROBE_GROUPS:
                    cv_rows[g].append(g_imp[g] / tot)
            except Exception as _fe:  # 单窗失败不影响整体（本模块防御式纪律）
                _LOGGER.warning(f"[R7 稳定性] {pos} 窗{k} 探针拟合失败(跳过): {_fe}")

    group_cv: dict[str, float | None] = {}
    unstable: list[str] = []
    for g in _PROBE_GROUPS:
        arr = np.asarray(cv_rows[g], dtype=float)
        if arr.size < min_windows:
            group_cv[g] = None
            continue
        mean = float(arr.mean())
        cv = float(arr.std(ddof=1) / mean) if mean > 1e-9 else None
        group_cv[g] = round(cv, 4) if cv is not None else None
        if cv is not None and cv > _GROUP_CV_THRESHOLD:
            unstable.append(g)

    return {
        "ok": True,
        "n_windows": n_windows,
        "window_len": int(window_len),
        "probe_note": "轻量线性探针(freq10/lag1/lag2)研究域代理口径，非生产171列PI",
        "group_cv": group_cv,
        "cv_threshold": _GROUP_CV_THRESHOLD,
        "unstable_groups": unstable,
    }


def stability_metrics(df: pd.DataFrame, cfg: "WindowConfig") -> dict:
    """【R7】两个稳定性口径的汇总入口（全防御式，任何异常降级为 ok=False）。"""
    W = max(20, int(cfg.stability_window_len))
    try:
        # 口径一逐位置补齐（取五位置最差者作为综合判定）
        per_pos_rate = {}
        for pos in _POSITIONS:
            per_pos_rate[pos] = digit_rate_std_across_windows(df[pos].to_numpy(), W)
        all_stable = all(
            v.get("ok") and v.get("stable") for v in per_pos_rate.values()
        )
        rate_summary = {
            "window_len": W,
            "per_position_max_std": {
                p: (v.get("max_std") if v.get("ok") else None) for p, v in per_pos_rate.items()
            },
            "threshold": _RATE_STD_THRESHOLD,
            "stable": bool(all_stable) if all(v.get("ok") for v in per_pos_rate.values()) else None,
        }
        cv = group_importance_cv_across_windows(df, W, cfg.stability_min_windows)
        return {
            "rate_std": rate_summary,
            "group_importance_cv": cv,
        }
    except Exception as _se:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning(f"[R7 稳定性] 稳定性指标计算失败(非阻断): {_se}")
        return {"ok": False, "reason": repr(_se)}


@dataclass
class RollingWindowMonitor:
    cfg: WindowConfig = field(default_factory=WindowConfig)
    # 【2026-10-14 修复】默认值不得在 import 期绑定为 _OUT_PATH：dataclass 默认值在类创建时
    # 求值一次，conftest 后续对模块常量的重定向对它无效（隔离"假生效"）。改 None + 调用期解析。
    out_path: Path | None = None

    def _resolve_out_path(self) -> Path:
        """落盘路径：实例未显式指定时取模块常量（延迟解析 ⇒ O-8 重定向始终生效）。"""
        return Path(self.out_path) if self.out_path else _OUT_PATH

    # ── 数据加载（复用现有流程的单一来源） ──────────────────────────────
    def load_data(self) -> pd.DataFrame:
        if not _PROCESSED.exists():
            raise FileNotFoundError(f"processed data not found: {_PROCESSED}")
        df = pd.read_csv(_PROCESSED, usecols=["period", "wan", "qian", "bai", "shi", "ge"])
        df["period"] = df["period"].astype(int)
        df = df.sort_values("period").reset_index(drop=True)
        return df

    # ── 滑动窗口核心 ───────────────────────────────────────────────────
    def run(self, df: pd.DataFrame | None = None, run_logger=None) -> dict:
        log = run_logger.info if run_logger else (lambda *a, **k: None)
        log(
            "[滚动窗口] 启动短期变化监测 ...",
        )
        if df is None:
            df = self.load_data()

        W = self.cfg.window_len
        n_total = len(df)
        if n_total < W:
            log(f"[滚动窗口] 数据期数 {n_total} < 窗口长度 {W}，跳过")
            return {
                "ok": False,
                "reason": "insufficient_periods",
                "n_total": n_total,
                "window_len": W,
            }

        # 历史滑动窗口（步长 cfg.step）
        windows = []
        # 仅当数据足够时才计算完整历史（避免超长计算）
        if n_total >= self.cfg.min_periods:
            for end in range(W - 1, n_total, self.cfg.step):
                start = end - W + 1
                windows.append((start, end))
        else:
            # 数据不足 min_periods：仅计算最后一个窗口
            windows = [(n_total - W, n_total - 1)]

        history = []
        for s, e in windows:
            wdf = df.iloc[s : e + 1]
            pos_stats = OrderedDict()
            for pos in _POSITIONS:
                pos_stats[pos] = analyze_window(wdf[pos].values, self.cfg)
            n_warn = sum(len(v["warnings"]) for v in pos_stats.values())
            signals = [f"{pos}:{w}" for pos, v in pos_stats.items() for w in v["warnings"]]
            history.append(
                OrderedDict(
                    end_period=int(wdf["period"].iloc[-1]),
                    n=W,
                    total_warnings=n_warn,
                    composite_alert=n_warn >= 2,
                    signals=signals,
                )
            )

        # 仅保留最近 max_history 个窗口
        if len(history) > self.cfg.max_history:
            history = history[-self.cfg.max_history :]

        # 最新窗口的详细指标
        latest = history[-1]
        latest_wdf = df.iloc[windows[-1][0] : windows[-1][1] + 1]
        latest_pos = OrderedDict()
        for pos in _POSITIONS:
            latest_pos[pos] = analyze_window(latest_wdf[pos].values, self.cfg)

        # 与上一窗口的均值变化（捕捉近期阶跃变化）
        mean_change = OrderedDict()
        if len(history) >= 2:
            prev_wdf = df.iloc[windows[-2][0] : windows[-2][1] + 1]
            for pos in _POSITIONS:
                cur = float(latest_wdf[pos].mean())
                prev = float(prev_wdf[pos].mean())
                mean_change[pos] = round(cur - prev, 4)

        all_signals = latest["signals"]
        # 【R7】时间稳定性口径（长窗命中率标准差 + 特征组重要性跨窗 CV）
        stability = stability_metrics(df, self.cfg)
        report = OrderedDict(
            config=OrderedDict(
                window_len=W,
                step=self.cfg.step,
                alpha=self.cfg.alpha,
                z_threshold=self.cfg.z_threshold,
                trend_threshold=self.cfg.trend_threshold,
                min_periods=self.cfg.min_periods,
            ),
            generated_at=now_utc8().strftime("%Y-%m-%dT%H:%M:%S"),
            ok=True,
            n_total=n_total,
            latest_window=OrderedDict(
                end_period=latest["end_period"],
                start_period=int(latest_wdf["period"].iloc[0]),
                n=W,
                positions=latest_pos,
                mean_change=mean_change,
                total_warnings=latest["total_warnings"],
                composite_alert=latest["composite_alert"],
                signals=all_signals,
            ),
            history=history,
            stability=stability,
            summary=OrderedDict(
                total_windows=len(history),
                alert_windows=sum(1 for h in history if h["composite_alert"]),
                latest_signal_count=len(all_signals),
                most_alerted_position=(
                    max(
                        _POSITIONS,
                        key=lambda p: sum(
                            1 for h in history for sig in h["signals"] if sig.startswith(p + ":")
                        ),
                    )
                    if history
                    else None
                ),
            ),
        )

        # 落盘（append-only 风格：整体覆盖写，结构稳定）
        try:
            out_path = self._resolve_out_path()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2, default=str)
            log(f"[滚动窗口] 已写出 {out_path}（窗口 {W} 期，历史 {len(history)} 窗）")
        except Exception as _we:  # 边界统一捕获异常并记录（含异常对象）
            log(f"[滚动窗口] 写出失败(非致命): {_we}")

        return report


# ── 独立运行入口 ────────────────────────────────────────────────────────
def main(cfg_dict: dict | None = None) -> dict:
    cfg = WindowConfig.from_dict(cfg_dict or {})
    if not cfg.enabled:
        return {"ok": False, "reason": "disabled"}
    mon = RollingWindowMonitor(cfg=cfg)
    return mon.run()


if __name__ == "__main__":
    import sys

    # 允许从命令行覆盖窗口长度： python rolling_window_monitor.py 12
    override = {}
    if len(sys.argv) > 1:
        try:
            override["window_len"] = int(sys.argv[1])
        except ValueError as e:
            _LOGGER.warning(
                "[rolling_window_monitor] 命令行窗口长度参数解析失败，沿用默认窗口: %r", e
            )
    out = main(override or None)
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str)[:2000])
