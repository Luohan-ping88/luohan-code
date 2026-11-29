# -*- coding: utf-8 -*-
"""StatAdapter：既有统计设施的**唯一防腐层出口**。

⛔ 不另起零分布、不事后换零分布、不静默降级、不自建替代实现。
逐个显式 import 并封装：
  1. ``scripts/_iid_equivalence_audit.py`` :: ``bh_reject`` / ``wilson``；
     TOST 与 50 格 ``cells_equivalent`` **仅参照**该文件 ``:142-171`` 的
     量纲与边界设定（±0.5pp / ±1.0pp、50 格口径、α=0.05、目标值 = 无差异）；
     公式**不是**同一实现：
       - 既有脚本：单臂 vs 固定 ``p=0.1`` 的单样本检验，
         ``se = sqrt(0.1*0.9/n)``；
       - 本防腐层：on/off **两样本差**检验，
         ``se = sqrt(p_a(1-p_a)/n_a + p_b(1-p_b)/n_b)``。
     零分布、se、统计量三处全不同 ⇒ 属**新增实现**，未替换任何既有统计
     设施；``reuse_checklist()`` 如实标注该差异，⛔ 不得写成「同公式复用」；
  2. ``statsmodels.stats.multitest.multipletests(method="fdr_bh")``；
  3. ``src/core/self_learn_health/metrics.py::uniformity_scan``（``drift_any``）；
  4. ``src/core/analysis/iid_breakout_monitor.py::IIDBreakoutMonitor``
     （``breakout_alert``）；
  5. ``scripts/selflearn_null_mc_harness.py``（``ALPHA`` / ``DIGITS_PER_REPEAT``
     与 ``[α−3SE, α+3SE]`` 阴性对照口径）。

任何一项 import 失败 ⇒ 显式抛 :class:`SSLStageError` 并写明缺失项；
⛔ 禁止静默降级或自建替代实现（客户对静默成功零容忍）。

**日志边界**：本类不修改任何外部 logger 的级别。离线 CLI 的日志静默
由调用方在受控作用域内负责（见 ``stage.py::_run_active`` 的 try/finally
复原 ``logging.root.manager.disable``）。
"""
from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Sequence

import numpy as np
from scipy import stats as scipy_stats

from .config import PROJECT_ROOT, SSLStageError

__all__ = ["StatAdapter"]

_POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")


def _ensure_root_on_syspath(root: Path) -> None:
    """保证仓库根在 sys.path 上（便于 import ``src.*`` 既有设施）。"""
    text = str(root)
    if text not in sys.path:
        sys.path.insert(0, text)


def _load_module(root: Path, relpath: str, module_name: str) -> ModuleType:
    """从文件路径显式加载既有模块；任何失败都带缺失项信息抛出。"""
    path = root / relpath
    if not path.is_file():
        raise SSLStageError(
            f"既有统计设施缺失：{relpath}（文件不存在）；⛔ 禁止静默降级"
        )
    try:
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise ImportError("spec_from_file_location 返回空 spec/loader")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as exc:
        raise SSLStageError(
            f"既有统计设施导入失败：{relpath}（缺失项=模块主体；原因="
            f"{type(exc).__name__}: {exc}）；⛔ 禁止静默降级"
        ) from exc
    return module


class StatAdapter:
    """封装全部既有统计设施；evaluate.py 只能通过本类取数。"""

    def __init__(self, root: Path | None = None) -> None:
        self.root: Path = Path(root) if root is not None else PROJECT_ROOT
        _ensure_root_on_syspath(self.root)

        audit = _load_module(
            self.root,
            "scripts/_iid_equivalence_audit.py",
            "_pl5_iid_equivalence_audit",
        )
        for attr in ("bh_reject", "wilson"):
            if not hasattr(audit, attr):
                raise SSLStageError(
                    f"既有统计设施导入失败：scripts/_iid_equivalence_audit.py"
                    f"（缺失项={attr}）；⛔ 禁止静默降级"
                )
        self._bh_reject = audit.bh_reject
        self._wilson = audit.wilson
        self._audit_z95 = float(getattr(audit, "Z95", 1.959963984540054))

        harness = _load_module(
            self.root,
            "scripts/selflearn_null_mc_harness.py",
            "_pl5_null_mc_harness",
        )
        for attr in ("ALPHA", "DIGITS_PER_REPEAT"):
            if not hasattr(harness, attr):
                raise SSLStageError(
                    f"既有统计设施导入失败：scripts/selflearn_null_mc_harness.py"
                    f"（缺失项={attr}）；⛔ 禁止静默降级"
                )
        self._harness_alpha = float(harness.ALPHA)
        self._harness_digits = int(harness.DIGITS_PER_REPEAT)

        try:
            from statsmodels.stats.multitest import multipletests
        except Exception as exc:
            raise SSLStageError(
                "既有统计设施导入失败：statsmodels.stats.multitest.multipletests"
                "（缺失项=method='fdr_bh' 校正器）；⛔ 禁止静默降级"
            ) from exc
        self._multipletests = multipletests

        try:
            from src.core.self_learn_health.metrics import uniformity_scan
        except Exception as exc:
            raise SSLStageError(
                "既有统计设施导入失败："
                "src/core/self_learn_health/metrics.py"
                "（缺失项=uniformity_scan / drift_any 守护统计量）；"
                "⛔ 禁止静默降级或新建替代检测器"
            ) from exc
        self._uniformity_scan = uniformity_scan

        try:
            from src.core.analysis.iid_breakout_monitor import IIDBreakoutMonitor
        except Exception as exc:
            raise SSLStageError(
                "既有统计设施导入失败："
                "src/core/analysis/iid_breakout_monitor.py"
                "（缺失项=IIDBreakoutMonitor / breakout_alert）；"
                "⛔ 禁止静默降级或新建替代检测器"
            ) from exc
        if not hasattr(IIDBreakoutMonitor, "monitor"):
            raise SSLStageError(
                "既有统计设施契约失败：IIDBreakoutMonitor 缺少 monitor() 方法"
                "（缺失项=breakout_alert 聚合结果）；⛔ 禁止静默降级"
            )
        self._breakout_cls = IIDBreakoutMonitor

        # ⛔ 本类不修改任何外部 logger 的级别。
        # 历史实现在此对 ``src.core.analysis.iid_breakout_monitor``（缺 PL5. 前缀）
        # 调用 setLevel(WARNING)：那是一个**孤立 logger**（生产真实通道是
        # ``PL5.src.core.analysis.iid_breakout_monitor``，见 utils/logger.py 的
        # ``getLogger(f"PL5.{name}")``），既无效、又属越界改他人 logger，
        # 已删除。INFO 静默由调用方在受控作用域内负责
        # （stage.py::_run_active 的 try/finally 复原 manager.disable）。
        self.last_breakout_detail: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # 1. BH-FDR / Wilson（直接复用 _iid_equivalence_audit.py）
    # ------------------------------------------------------------------
    def bh_reject(self, pvals: Sequence[float], q: float = 0.05) -> tuple[np.ndarray, np.ndarray]:
        """复用 ``bh_reject``：返回 (校正后 q 值数组, 是否拒绝数组)。"""
        values = [float(v) for v in pvals]
        if not values:
            raise SSLStageError("bh_reject 输入 p 值为空；⛔ 禁止静默降级")
        qv, reject = self._bh_reject(values, q=q)
        return np.asarray(qv, dtype=float), np.asarray(reject, dtype=bool)

    def wilson(self, k: int, n: int) -> tuple[float, float]:
        """复用 ``wilson``：返回 (下限, 上限)。"""
        if n <= 0:
            raise SSLStageError(f"wilson 样本量非法：n={n}；⛔ 禁止静默降级")
        low, high = self._wilson(int(k), int(n))
        return float(low), float(high)

    # ------------------------------------------------------------------
    # 2. TOST 等价性 / 50 格（参照 _iid_equivalence_audit.py 的量纲与边界，
    #    公式为两样本差 —— 属新增实现，未替换既有设施）
    # ------------------------------------------------------------------
    def cells_equivalent(
        self, a: np.ndarray, b: np.ndarray, bound_pp: float = 0.5
    ) -> list[dict[str, Any]]:
        """50 格（5 位 × 10 类别）**两样本差** TOST 逐格结果。

        每一格用两比例双单侧 z 检验：
          H01: diff >= +δ  -> p1 = Φ((diff−δ)/se)
          H02: diff <= −δ  -> p2 = 1−Φ((diff+δ)/se)
          max(p1,p2) < 0.05 ⇒ 该格等价（目标值 = 无差异 / 不劣化）。

        ``se`` 为**两样本合并**标准误
        ``sqrt(p_a(1−p_a)/n_a + p_b(1−p_b)/n_b)``；α=0.05、δ 的 pp 口径与
        ``scripts/_iid_equivalence_audit.py`` 一致，但该脚本是「单臂 vs 固定
        p=0.1、se=sqrt(0.1*0.9/n)」的单样本检验，两者零分布 / se / 统计量
        全不同 ⇒ 本方法是**新增实现**，⛔ 不构成对既有设施的复用或替换。
        ⛔ 目标不是「on 更优」。
        """
        left = np.asarray(a, dtype=np.int64)
        right = np.asarray(b, dtype=np.int64)
        if left.ndim != 2 or left.shape[1] != 5 or right.ndim != 2 or right.shape[1] != 5:
            raise SSLStageError(
                f"TOST 输入形状非法：a={left.shape} b={right.shape}，期望 (N,5)"
            )
        delta = float(bound_pp) / 100.0
        cells: list[dict[str, Any]] = []
        for j in range(5):
            col_a = left[:, j]
            col_b = right[:, j]
            n_a = float(np.count_nonzero((col_a >= 0) & (col_a <= 9)))
            n_b = float(np.count_nonzero((col_b >= 0) & (col_b <= 9)))
            if n_a <= 0.0 or n_b <= 0.0:
                raise SSLStageError(
                    f"TOST 第 {j} 位无有效样本；⛔ 禁止静默降级"
                )
            for digit in range(10):
                count_a = float(np.count_nonzero(col_a == digit))
                count_b = float(np.count_nonzero(col_b == digit))
                prob_a = count_a / n_a
                prob_b = count_b / n_b
                diff = prob_a - prob_b
                variance = prob_a * (1.0 - prob_a) / n_a + prob_b * (1.0 - prob_b) / n_b
                se = math.sqrt(max(variance, 1e-12))
                p_upper = float(scipy_stats.norm.cdf((diff - delta) / se))
                p_lower = float(scipy_stats.norm.sf((diff + delta) / se))
                p_tost = max(p_upper, p_lower)
                cells.append(
                    {
                        "position": _POSITIONS[j],
                        "digit": digit,
                        "count_a": int(count_a),
                        "count_b": int(count_b),
                        "freq_a": round(prob_a, 6),
                        "freq_b": round(prob_b, 6),
                        "diff_pp": round(diff * 100.0, 6),
                        "p_tost": round(p_tost, 8),
                        "equivalent": bool(p_tost < 0.05),
                    }
                )
        return cells

    def tost_equivalence(
        self, a: np.ndarray, b: np.ndarray, bound_pp: float = 0.5
    ) -> dict[str, Any]:
        """汇总 50 格 TOST；返回 ``cells_equivalent`` 计数与最差格。"""
        cells = self.cells_equivalent(a, b, bound_pp=bound_pp)
        equivalent = [c for c in cells if c["equivalent"]]
        worst = max(cells, key=lambda c: c["p_tost"])
        return {
            "bound_pp": float(bound_pp),
            "alpha": 0.05,
            "target": "无差异 / 不劣化（TOST 通过 = 等价，⛔ 非 on 更优）",
            "n_cells": len(cells),
            "cells_equivalent": f"{len(equivalent)}/{len(cells)}",
            "n_equivalent": len(equivalent),
            "equivalent_at_0.05": bool(len(equivalent) == len(cells)),
            "worst_cell": f"{worst['position']}数字{worst['digit']}",
            "worst_p": float(worst["p_tost"]),
            "max_abs_diff_pp": round(
                max(abs(c["diff_pp"]) for c in cells), 6
            ),
            "cells": cells,
        }

    # ------------------------------------------------------------------
    # 3. statsmodels fdr_bh
    # ------------------------------------------------------------------
    def fdr_bh(self, pvals: Sequence[float], alpha: float = 0.05) -> dict[str, Any]:
        """复用 ``multipletests(method="fdr_bh", alpha=...)``。"""
        values = np.asarray([float(v) for v in pvals], dtype=float)
        if values.size == 0:
            raise SSLStageError("fdr_bh 输入 p 值为空；⛔ 禁止静默降级")
        reject, pvals_corrected, _, _ = self._multipletests(
            values, method="fdr_bh", alpha=float(alpha)
        )
        return {
            "reject": [bool(v) for v in reject],
            "qvalues": [float(v) for v in pvals_corrected],
            "alpha": float(alpha),
            "method": "fdr_bh",
        }

    # ------------------------------------------------------------------
    # 4. 既有守护统计量
    # ------------------------------------------------------------------
    def drift_any(self, series: Sequence[int] | np.ndarray) -> bool:
        """复用 ``uniformity_scan`` 的 ``drift_any``（⛔ 不新建检测器）。"""
        flat = np.asarray(series).ravel()
        digits = [int(v) for v in flat if 0 <= int(v) <= 9]
        if not digits:
            raise SSLStageError("drift_any 输入无有效数字；⛔ 禁止静默降级")
        result = self._uniformity_scan(digits)
        return bool(result.get("drift_any") is True)

    def breakout_alert(self, series: np.ndarray) -> bool:
        """复用 ``IIDBreakoutMonitor.monitor()`` 的 ``breakout_alert``。

        通过实例级注入把合成序列喂给既有监控器、把状态落盘重定向为不写盘，
        ⛔ 从不修改检测器本身的聚合规则，⛔ 绝不写 ``models/``。
        ``oos_result`` 显式传入以跳过既有滚动 OOS 重算（离线对照不需要）。
        """
        array = np.asarray(series, dtype=np.int64)
        if array.ndim != 2 or array.shape[1] != 5:
            raise SSLStageError(
                f"breakout_alert 输入形状非法：{array.shape}，期望 (N,5)"
            )
        digits = {name: array[:, j] for j, name in enumerate(_POSITIONS)}
        monitor = self._breakout_cls()
        monitor._load_digits = lambda: digits
        monitor._persist_state = lambda result: None
        oos_result = {
            "available": False,
            "edge_detected": False,
            "overall_top8_hit": 0.0,
        }
        result = monitor.monitor(oos_result=oos_result)
        if "breakout_alert" not in result:
            raise SSLStageError(
                "既有 IIDBreakoutMonitor.monitor() 未返回 breakout_alert 字段；"
                "⛔ 禁止静默降级"
            )
        self.last_breakout_detail = {
            "n_tests_total": int(result.get("n_tests_total", 0)),
            "n_significant_fdr": int(result.get("n_significant_fdr", 0)),
            "independent_departure_lenses": list(
                result.get("independent_departure_lenses", []) or []
            ),
        }
        return bool(result["breakout_alert"])

    # ------------------------------------------------------------------
    # 5. 阴性对照（复用 selflearn_null_mc_harness.py 口径）
    # ------------------------------------------------------------------
    def null_mc_harness(self, repeats: int, seed: int) -> dict[str, Any]:
        """H0 蒙特卡洛空报率标定，口径逐项复用既有 harness。

        H0：600 位纯均匀随机数字；重复 N 次；``drift_any`` 触发率须落在
        ``[α−3SE, α+3SE]``，``SE=sqrt(α(1−α)/N)``；越界 ⇒ 退出码 2 语义。
        同时把 N 次重复按前后各半拆成「表观 / 样本外」两个数字。
        """
        n = int(repeats)
        if n < 20:
            raise SSLStageError(
                f"阴性对照重复次数过小：N={n}（需 ≥20）；⛔ 禁止静默降级"
            )
        half = n // 2
        second = n - half
        alpha = self._harness_alpha
        width = self._harness_digits
        rng = np.random.default_rng(int(seed))
        hits_first = 0
        hits_second = 0
        for index in range(n):
            digits = rng.integers(0, 10, width).tolist()
            hit = bool(self._uniformity_scan(digits).get("drift_any") is True)
            if index < half:
                hits_first += int(hit)
            else:
                hits_second += int(hit)
        hits = hits_first + hits_second
        rate = hits / n
        se = math.sqrt(alpha * (1.0 - alpha) / n)
        low = alpha - 3.0 * se
        high = alpha + 3.0 * se
        in_band = bool(low <= rate <= high)
        low_ci, high_ci = self.wilson(hits, n)
        return {
            "harness_reference": "scripts/selflearn_null_mc_harness.py",
            "h0": "i.i.d. uniform digits (H0 蒙特卡洛，未拒绝假设下工作参照)",
            "alpha": alpha,
            "repeats": n,
            "digits_per_repeat": width,
            "seed": int(seed),
            "hits": hits,
            "false_positive_rate": round(rate, 6),
            "se": round(se, 6),
            "band": [round(low, 6), round(high, 6)],
            "in_band": in_band,
            "wilson_ci": [round(low_ci, 6), round(high_ci, 6)],
            "hits_apparent": hits_first,
            "hits_oos": hits_second,
            "fpr_apparent": round(hits_first / half, 6),
            "fpr_oos": round(hits_second / second, 6),
            "exit_code": 0 if in_band else 2,
            "note": "退出码 2 = 空报率越界禁准入；⛔ 其余指标结论一律作废",
        }

    # ------------------------------------------------------------------
    # 6. 基础检验（scipy 标准函数，非「既有零分布设施」）
    # ------------------------------------------------------------------
    def ttest_greater(self, values: Sequence[float]) -> float:
        """单样本 t 检验（H1: 均值 > 0），返回单侧 p 值。"""
        array = np.asarray([float(v) for v in values], dtype=float)
        if array.size < 2 or float(np.std(array)) == 0.0:
            return 1.0
        result = scipy_stats.ttest_1samp(array, 0.0, alternative="greater")
        pvalue = float(result.pvalue)
        return float(pvalue) if math.isfinite(pvalue) else 1.0

    def binom_greater(self, k: int, n: int, p: float) -> float:
        """二项检验（H1: 真实比例 > p），返回单侧 p 值。"""
        if n <= 0:
            raise SSLStageError(f"binom_greater 样本量非法：n={n}")
        result = scipy_stats.binomtest(int(k), int(n), float(p), alternative="greater")
        return float(result.pvalue)

    def reuse_checklist(self) -> dict[str, str]:
        """§4.6 复用清单逐项签核（已复用 / 未替换，D8；新增实现如实标注）。"""
        return {
            "scripts/_iid_equivalence_audit.py::bh_reject": "已复用 / 未替换",
            "scripts/_iid_equivalence_audit.py::wilson": "已复用 / 未替换",
            "scripts/_iid_equivalence_audit.py::TOST(±0.5pp/±1.0pp,50格)": (
                "未复用同公式：仅参照其 ±0.5pp / ±1.0pp 边界与 50 格口径；"
                "既有脚本为单臂 vs 固定 p=0.1（se=sqrt(0.1*0.9/n)），"
                "本实现为 on/off 两样本差（合并 se）⇒ 属新增实现，未替换既有设施"
            ),
            "statsmodels.stats.multitest.multipletests(fdr_bh)": "已复用 / 未替换",
            "src/core/self_learn_health/metrics.py::uniformity_scan": "已复用 / 未替换",
            "src/core/analysis/iid_breakout_monitor.py::IIDBreakoutMonitor": (
                "已复用 / 未替换（仅注入数据与重定向落盘，未改聚合规则）"
            ),
            "scripts/selflearn_null_mc_harness.py": (
                "已复用口径（ALPHA / DIGITS_PER_REPEAT / [α−3SE, α+3SE]）/ 未替换"
            ),
            "scripts/verify_o9_equivalence.py": (
                "off 臂 AST 等价性证明参照其范式（含自检变异注入）；"
                "该参照不参与本类计算"
            ),
            "zero_distribution_discipline": (
                "零改动：未另起零分布、未事后换零分布、未删除既有统计工具"
            ),
        }
