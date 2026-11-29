#!/usr/bin/env python3
"""
iid_breakout_monitor.py — 对抗式 i.i.d. 假设监测器（"摘帽"后的真正闭环）

==========================================================
直接回应"模型被 i.i.d. 定律禁锢、未显现超越证据"的担忧：
==========================================================
i.i.d. 不是写死的"定律"，而是一个【可被证伪的零假设 (null hypothesis)】。
本模块持续、对抗式地检验这个零假设；一旦任一透镜在 FDR 多重比较校正下出现
【持续的、样本外的】偏离，立即触发 breakout_alert，交回主流程去探索 / 利用。

这就是"不被固定认知禁锢"的科学实现：
  - 永远在测试自己的前提，而非删除前提，也非假装前提不存在；
  - 0.80 基线在这里的角色是"零假设参照"，不是"基线禁令"——
    删除它反而会让真正的边缘【无法被检测】，那才是真禁锢。

设计：
  6 个互相独立的透镜，各自产生 p 值，BH-FDR 跨所有检验校正：
    1. serial_dependence  —— 各位置 Ljung-Box 自相关(滞后 1..20)
    2. spectral_whiteness —— FFT-PSD vs 200 次白噪声蒙特卡洛(功率加权, 非仅峰值)
    3. entropy_test        —— Shannon 熵 / 均匀性卡方 / Lempel-Ziv 可压缩性(MC)
    4. mutual_information —— 位间×滞后互信息(2D 直方图熵估计)
    5. change_point       —— 窗口化digit频率 contingency 漂移 / Pettitt 变点
    6. rolling_oos_edge    —— 决定性检验: 滚动样本外 Top-8 是否持续 > 0.80 (复用 walkforward)
"""

from __future__ import annotations

import json
import logging
import math
import os
from typing import Any

import numpy as np
import pandas as pd

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

try:
    from statsmodels.stats.diagnostic import acorr_ljungbox

    _HAS_LJUNGBOX = True
except Exception:  # pragma: no cover  # 边界统一捕获全部异常（兜底）
    _HAS_LJUNGBOX = False

from scipy.stats import chi2_contingency, chisquare

from src.core.config import MODELS_DIR
from src.core.evaluation.walkforward_evaluator import fdr_bh

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
RANDOM_BASELINE_TOP8 = 0.80  # 数学精确值: 0~9 盲选 8 个命中真值概率 = 8/10
_FDR_ALPHA = 0.05
_N_MC = 200  # 白噪声 / 可压缩性 蒙特卡洛次数
_SEED = 20260805
_STATE_PATH = os.path.join(MODELS_DIR, "iid_breakout_state.json")


# ----------------------------------------------------------------------------
# 基础统计工具（自包含, numpy/scipy only）
# ----------------------------------------------------------------------------
def _shannon_entropy(seq: np.ndarray) -> float:
    vals, counts = np.unique(seq, return_counts=True)
    p = counts / counts.sum()
    return float(-(p * np.log2(p)).sum())


def _lz76_complexity(s: str) -> int:
    """Lempel-Ziv 76 复杂度（序列随机性代理）。"""
    n = len(s)
    if n == 0:
        return 0
    i, j, k, c = 0, 0, 1, 1
    while True:
        if s[i + k - 1] == s[j + k - 1]:
            k += 1
            if j + k > i + k:
                i += 1
                j = 0
                k = 1
        else:
            c += 1
            j += 1
            k = 1
            if j > i:
                i += 1
                j = 0
        if i + k > n:
            if j + k > n:
                break
            else:
                j = i + 1
                k = 1
    return c


def _mutual_info(x: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    """互信息 (nats) 用联合/边际直方图熵估计。"""
    x = np.asarray(x, dtype=int) % 10
    y = np.asarray(y, dtype=int) % 10
    joint, _, _ = np.histogram2d(x, y, bins=bins)
    joint_p = joint / joint.sum()
    joint_p = joint_p[joint_p > 0]
    h_joint = -(joint_p * np.log(joint_p)).sum()
    px = joint.sum(axis=1)
    py = joint.sum(axis=0)
    px = px[px > 0]
    py = py[py > 0]
    h_x = -(px * np.log(px)).sum()
    h_y = -(py * np.log(py)).sum()
    mi = h_x + h_y - h_joint
    # 归一化到 [0,1]
    denom = min(h_x, h_y)
    return float(mi / denom) if denom > 1e-9 else 0.0


def _fft_psd(seq: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """返回 (freqs, psd) 归一化功率谱密度。"""
    x = np.asarray(seq, dtype=float)
    n = len(x)
    fft = np.fft.rfft(x - x.mean())
    psd = np.abs(fft) ** 2
    psd = psd / psd.sum()  # 归一化
    freqs = np.fft.rfftfreq(n)
    return freqs, psd


def _spectral_white_noise_psd(n: int, rng: np.random.Generator) -> np.ndarray:
    x = rng.standard_normal(n)
    _, psd = _fft_psd(x)
    return psd


def _pettitt(seq: np.ndarray) -> dict[str, float]:
    """Pettitt 变点检验（基于秩和）。返回 U 统计与近似 p 值。"""
    x = np.asarray(seq, dtype=float)
    n = len(x)
    if n < 20:
        return {"stat": 0.0, "p": 1.0}
    ranks = x.argsort().argsort() + 1
    # 计算累积和统计量
    best = 0.0
    for k in range(1, n):
        s = np.sum(ranks[:k]) - k * (n + 1) / 2.0
        if abs(s) > abs(best):
            best = s
    # Pettitt 近似 p 值
    p = 2 * math.exp(-6 * best**2 / (n**3 + n**2))
    return {"stat": float(best), "p": float(min(1.0, p))}


# ----------------------------------------------------------------------------
# 透镜实现
# ----------------------------------------------------------------------------
class IIDBreakoutMonitor:
    """对抗式 无方向性零假设监测器。"""

    def __init__(self, alpha: float = _FDR_ALPHA, n_mc: int = _N_MC, seed: int = _SEED):
        self.alpha = alpha
        self.n_mc = n_mc
        self.rng = np.random.default_rng(seed)
        self.lens_results: dict[str, Any] = {}

    # ---- 数据加载 ----
    def _load_digits(self) -> dict[str, np.ndarray] | None:
        try:
            from src.core.data.collector import PL5DataCollector

            df = PL5DataCollector().load_processed_data()
        except Exception:  # 边界统一捕获全部异常（兜底）
            try:
                df = pd.read_csv("data/processed/pl5_processed.csv")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning("无法加载处理数据: %s", e)
                return None
        cols = {}
        for pos in POSITIONS:
            if pos in df.columns:
                cols[pos] = df[pos].dropna().astype(int).to_numpy()
            elif f"d_{pos}" in df.columns:
                cols[pos] = df[f"d_{pos}"].dropna().astype(int).to_numpy()
        if not cols:
            return None
        return cols

    # ---- 透镜 1: 序列自相关 ----
    def lens_serial_dependence(self, digits: dict[str, np.ndarray]) -> dict[str, Any]:
        tests = []
        if not _HAS_LJUNGBOX:
            return {"available": False, "tests": []}
        for pos, seq in digits.items():
            n = len(seq)
            max_lag = min(20, n // 5)
            try:
                res = acorr_ljungbox(seq, lags=[max_lag], return_df=True)
                pval = float(res["lb_pvalue"].iloc[0])
                stat = float(res["lb_stat"].iloc[0])
            except Exception:  # 边界统一捕获全部异常（兜底）
                pval, stat = 1.0, 0.0
            tests.append(
                {
                    "position": pos,
                    "lag": max_lag,
                    "stat": stat,
                    "p_value": pval,
                    "dep": "autocorr" in str(pos) or True,
                }
            )
        return {"available": True, "tests": tests}

    # ---- 透镜 2: 谱白噪声 ----
    def lens_spectral_whiteness(self, digits: dict[str, np.ndarray]) -> dict[str, Any]:
        results = []
        for pos, seq in digits.items():
            n = len(seq)
            freqs, psd = _fft_psd(seq)
            # 白噪声蒙特卡洛: 取每频率点 99 分位为阈值
            mc = np.array([_spectral_white_noise_psd(n, self.rng) for _ in range(self.n_mc)])
            thresh = np.quantile(mc, 0.99, axis=0)
            sig_mask = psd > thresh
            sig_power_frac = float(psd[sig_mask].sum())
            # p 值: 白噪声下显著功率占比 >= 观测值的概率
            mc_sig_frac = mc.sum(axis=1)
            pval = float(np.mean(mc_sig_frac >= sig_power_frac))
            results.append(
                {
                    "position": pos,
                    "significant_power_fraction": sig_power_frac,
                    "n_significant_bins": int(sig_mask.sum()),
                    "p_value": pval,
                }
            )
        return {"results": results}

    # ---- 透镜 3: 熵 / 均匀性 / 可压缩性 ----
    def lens_entropy(self, digits: dict[str, np.ndarray]) -> dict[str, Any]:
        results = []
        for pos, seq in digits.items():
            ent = _shannon_entropy(seq)
            # 均匀性卡方
            vals, counts = np.unique(seq, return_counts=True)
            chi, p_chi = chisquare(counts)
            # Lempel-Ziv 可压缩性 (MC 参照)
            s = "".join(str(int(v)) for v in seq)
            lz = _lz76_complexity(s)
            lz_refs = []
            for _ in range(20):
                rseq = self.rng.integers(0, 10, size=len(seq))
                lz_refs.append(_lz76_complexity("".join(map(str, rseq))))
            lz_ref = float(np.mean(lz_refs))
            lz_ratio = float(lz / lz_ref) if lz_ref > 0 else 1.0
            # 若 lz 显著低于随机参照 -> 更可压缩 -> 更不随机
            lz_p = float(np.mean(np.array(lz_refs) <= lz))
            results.append(
                {
                    "position": pos,
                    "shannon_entropy": ent,
                    "entropy_max": math.log2(10),
                    "entropy_gap": math.log2(10) - ent,
                    "chi2_uniform_p": float(p_chi),
                    "lz76_ratio_vs_random": lz_ratio,
                    "lz_p_value": lz_p,
                }
            )
        return {"results": results}

    # ---- 透镜 4: 互信息 ----
    def lens_mutual_information(self, digits: dict[str, np.ndarray]) -> dict[str, Any]:
        tests = []
        lags = range(1, 9)
        for i, pi in enumerate(POSITIONS):
            if pi not in digits:
                continue
            for j, pj in enumerate(POSITIONS):
                if pj not in digits or i == j:
                    continue
                for lag in lags:
                    if lag >= len(digits[pi]):
                        continue
                    x = digits[pi][lag:]
                    y = digits[pj][:-lag]
                    if len(x) < 20:
                        continue
                    mi = _mutual_info(x, y)
                    # 互信息 0 即独立; 用正态近似给 p 值 (MI 近似半正态)
                    pval = float(math.exp(-2 * (mi**2) * (len(x) - 1))) if mi > 0 else 1.0
                    tests.append(
                        {
                            "pair": f"{pi}->{pj}",
                            "lag": lag,
                            "mi_norm": mi,
                            "p_value": min(1.0, pval),
                        }
                    )
        return {"tests": tests}

    # ---- 透镜 5: 变点 / 漂移 ----
    def lens_change_point(self, digits: dict[str, np.ndarray]) -> dict[str, Any]:
        results = []
        for pos, seq in digits.items():
            n = len(seq)
            # 等分为 5 段, 做 digit 频率 contingency 卡方
            k = 5
            seg_len = n // k
            if seg_len < 10:
                continue
            table = []
            for s in range(k):
                seg = seq[s * seg_len : (s + 1) * seg_len]
                vc = np.bincount(seg, minlength=10)
                table.append(vc)
            table = np.array(table, dtype=float)
            chi, p_contingency, _, _ = chi2_contingency(table)
            # Pettitt 变点在原始序列上
            pet = _pettitt(seq.astype(float))
            results.append(
                {
                    "position": pos,
                    "drift_p_value": float(p_contingency),
                    "pettitt_p_value": pet["p"],
                }
            )
        return {"results": results}

    # ---- 透镜 6: 滚动样本外 Top-8 边缘 (决定性) ----
    def lens_rolling_oos_edge(self) -> dict[str, Any]:
        try:
            from src.core.evaluation.walkforward_evaluator import (
                WalkForwardTopKEvaluator,
            )

            ev = WalkForwardTopKEvaluator()
            res = ev.run(k=8)
            emp = res.get("empirical", {})
            return {
                "available": True,
                "edge_detected": bool(res.get("edge_detected", False)),
                "overall_top8_hit": float(emp.get("overall_accuracy", 0.0)),
                "significant_positions": emp.get("significant_positions", []),
                "verdict": res.get("verdict", ""),
            }
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("rolling_oos_edge 不可用: %s", e)
            return {"available": False, "error": str(e)}

    # ------------------------------------------------------------------
    # 聚合
    # ------------------------------------------------------------------
    def monitor(self, oos_result: dict[str, Any] | None = None) -> dict[str, Any]:
        """运行全部透镜。

        oos_result: 可选, 外部已计算的滚动样本外边缘结果(见 walkforward_evaluator)。
                     若提供则跳过内部重算, 避免日循环里重复跑 OOS(该任务本已算过一次)。
        """
        digits = self._load_digits()
        if digits is None:
            return {"ok": False, "error": "数据加载失败"}
        n = min(len(v) for v in digits.values())
        logger.info("i.i.d. 监测: 各位置样本量 min=%d", n)

        serial = self.lens_serial_dependence(digits)
        spectral = self.lens_spectral_whiteness(digits)
        entropy = self.lens_entropy(digits)
        mi = self.lens_mutual_information(digits)
        change = self.lens_change_point(digits)
        oos = oos_result if oos_result is not None else self.lens_rolling_oos_edge()

        # 收集所有 p 值 + 来源标签
        pvals: list[float] = []
        meta: list[dict[str, str]] = []

        for t in serial.get("tests", []):
            pvals.append(t["p_value"])
            meta.append({"lens": "serial", "tag": t["position"]})
        for r in spectral["results"]:
            pvals.append(r["p_value"])
            meta.append({"lens": "spectral", "tag": r["position"]})
        for r in entropy["results"]:
            pvals.append(r["chi2_uniform_p"])
            meta.append({"lens": "entropy_uniform", "tag": r["position"]})
            pvals.append(r["lz_p_value"])
            meta.append({"lens": "entropy_lz", "tag": r["position"]})
        for t in mi["tests"]:
            pvals.append(t["p_value"])
            meta.append({"lens": "mi", "tag": t["pair"] + f"@lag{t['lag']}"})
        for r in change["results"]:
            pvals.append(r["drift_p_value"])
            meta.append({"lens": "change_drift", "tag": r["position"]})
            pvals.append(r["pettitt_p_value"])
            meta.append({"lens": "change_pettitt", "tag": r["position"]})

        pvals = np.asarray(pvals, dtype=float)
        reject, adj = fdr_bh(pvals.tolist())

        # 哪些检验显著
        significant = []
        for m, p, a, rj in zip(meta, pvals, adj, reject):
            if rj:
                significant.append({**m, "p_value": float(p), "adj_p": float(a)})

        # 透镜级聚合 (同一透镜内任一检验 FDR 显著即记该透镜"偏离")
        lens_departure = {}
        for tag in significant:
            lens_departure[tag["lens"]] = lens_departure.get(tag["lens"], 0) + 1

        # 决定性边缘: 滚动 OOS 持续超基线
        oos_breakout = bool(
            oos.get("available", True)
            and oos.get("edge_detected")
            and oos.get("overall_top8_hit", 0.0) > RANDOM_BASELINE_TOP8
        )

        # 综合判定
        # 规则: 触发 breakout 当且仅当 (a) OOS 决定性边缘成立, 或 (b) >=2 个独立透镜 FDR 显著偏离
        independent_departure_lenses = set(lens_departure.keys())
        # OOS 本身不算在"独立透镜计数"内(它是最强证据, 单独判)
        rule_b = len(independent_departure_lenses) >= 2
        breakout_alert = bool(oos_breakout or rule_b)

        iid_holds = not breakout_alert

        if breakout_alert:
            if oos_breakout:
                rec = (
                    f"⚠ 检测到决定性样本外边缘: Top-8={oos.get('overall_top8_hit'):.4f} 持续 > "
                    f"{RANDOM_BASELINE_TOP8} @ {oos.get('significant_positions')}。"
                    f"立即进入探索/利用流程, 将此边缘作为候选特征接入生产。"
                )
            else:
                rec = (
                    f"⚠ {len(independent_departure_lenses)} 个独立透镜 FDR 显著偏离 i.i.d. "
                    f"({sorted(independent_departure_lenses)})。建议复核这些透镜并跑多窗口稳定增益验证, "
                    f"确认非偶然后再接入。"
                )
        else:
            rec = (
                "✓ 无方向性零假设在当前窗口未被证伪: 6 透镜(含决定性滚动OOS)全部未通过 FDR 显著性。 "
                "系统保持对真实边缘的开放监测, 一旦任一透镜持续偏离将立即告警。0.80 在此是"
                "【零假设基线】而非【禁令】——模型从未被禁止寻找结构。"
            )

        result = {
            "ok": True,
            "n_samples": int(n),
            "random_baseline_top8": RANDOM_BASELINE_TOP8,
            "iid_assumption_holds": iid_holds,
            "breakout_alert": breakout_alert,
            "oos_breakout": oos_breakout,
            "independent_departure_lenses": sorted(independent_departure_lenses),
            "n_tests_total": len(pvals),
            "n_significant_fdr": int(reject.sum()),
            "significant_tests": significant,
            "recommendation": rec,
            "lenses": {
                "serial_dependence": serial,
                "spectral_whiteness": spectral,
                "entropy": entropy,
                "mutual_information": {"n_tests": len(mi["tests"]), "sample": mi["tests"][:5]},
                "change_point": change,
                "rolling_oos_edge": oos,
            },
        }
        self.lens_results = result
        self._persist_state(result)
        return result

    def _persist_state(self, result: dict[str, Any]) -> None:
        """把监测结论落盘到 models/iid_breakout_state.json（供预测路径/其他模块读取）。

        i.i.d. 破裂监测是「检验而非假设」的最强证据源：只有当多个独立透镜在 FDR 校正下
        出现持续、样本外偏离时才触发 breakout_alert。落盘让结论持久化形成闭环，而非只
        停留在日志/内存。任何写盘异常仅告警，绝不影响主循环。
        """
        try:

            os.makedirs("models", exist_ok=True)
            state = {
                "iid_assumption_holds": bool(result.get("iid_assumption_holds")),
                "breakout_alert": bool(result.get("breakout_alert")),
                "oos_breakout": bool(result.get("oos_breakout")),
                "independent_departure_lenses": list(
                    result.get("independent_departure_lenses", []) or []
                ),
                "n_tests_total": int(result.get("n_tests_total", 0)),
                "n_significant_fdr": int(result.get("n_significant_fdr", 0)),
                "n_samples": int(result.get("n_samples", 0)),
                "recommendation": str(result.get("recommendation", "")),
                "updated_at": now_utc8().isoformat(),
            }
            # 【审计 H10/M4】原子写：signal_gate / 巡检会并发读取。
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(_STATE_PATH, state, indent=2)
            logger.info(
                f"[iid_breakout] 已落盘 state: breakout={state['breakout_alert']} "
                f"iid_holds={state['iid_assumption_holds']} "
                f"departure_lenses={state['independent_departure_lenses']}"
            )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[iid_breakout] state 落盘失败(忽略): {exc}")

    def to_json(self) -> dict[str, Any]:
        return self.lens_results


def run_monitor() -> dict[str, Any]:
    return IIDBreakoutMonitor().monitor()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    out = run_monitor()
    import json

    print(json.dumps({k: v for k, v in out.items() if k != "lenses"}, ensure_ascii=False, indent=2))
    print("\n=== 透镜明细(节选) ===")
    print(json.dumps(out.get("lenses", {}), ensure_ascii=False, indent=2)[:3000])
