"""
数据分布漂移检测器 (DriftDetector)  V11.0

能力：
  - 对数值特征计算 PSI（群体稳定性指数，基于参考分位数分箱）；
  - 对特征分布计算 KS 检验、KL 散度、JS 散度；
  - 对标签(0-9 号码)分布计算分布漂移（PSI / 卡方近似）；
  - 综合给出漂移等级（stable / mild / severe）与全局 drift_score；
  - recommend_learning_mode()：在数据漂移时**自主**切换学习模式
    (normal → incremental → drift_adapted) 并输出正则化/训练窗口调整建议。

参考基线持久化到 models/drift_baseline.json，每轮报告追加到 models/drift_history.json。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import ModelConfig, get_model_config
from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

_BASELINE_PATH = Path(__file__).parent.parent.parent.parent / "models" / "drift_baseline.json"
_HISTORY_PATH = Path(__file__).parent.parent.parent.parent / "models" / "drift_history.json"


class DriftLevel(str, Enum):
    STABLE = "stable"
    MILD = "mild"
    SEVERE = "severe"


@dataclass
class FeatureDrift:
    name: str
    psi: float = 0.0
    ks: float = 0.0
    kl: float = 0.0
    js: float = 0.0
    kind: str = "numeric"


class DriftDetector:
    """分布漂移检测器。"""

    def __init__(self, model_config: ModelConfig | None = None):
        self._mc = model_config or get_model_config()
        cfg = self._mc.get_dict("drift_detection", {})
        self.psi_threshold_mild = float(cfg.get("psi_threshold_mild", 0.1))
        self.psi_threshold_severe = float(cfg.get("psi_threshold_severe", 0.25))
        self.ks_threshold = float(cfg.get("ks_threshold", 0.05))
        self.n_bins = int(cfg.get("n_bins", 10))
        # 【2026-12-18】KS 判定阈值必须高于「分箱 CDF 还原」的分辨率下限
        # （每箱约 1/n_bins 质量，箱内均匀假设带来的 CDF 误差上界 ≈ 1/(2·n_bins)）。
        # 直接用 0.05 会把同分布样本的还原误差当漂移（实测同分布 KS≈0.05）。
        self.ks_flag_threshold = self.ks_threshold + 1.0 / (2.0 * max(1, self.n_bins))
        self.reference: dict[str, Any] | None = None
        self._load_baseline()

    # ------------------------------------------------------------------
    def _load_baseline(self) -> None:
        try:
            if _BASELINE_PATH.exists():
                with open(_BASELINE_PATH, "r", encoding="utf-8") as f:
                    self.reference = json.load(f)
        except Exception:  # 边界统一捕获全部异常（兜底）
            self.reference = None

    def _save_baseline(self) -> None:
        try:
            _BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(_BASELINE_PATH, "w", encoding="utf-8") as f:
                json.dump(self.reference, f, ensure_ascii=False, indent=2)
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[Drift] 基线保存失败(忽略): {exc}")

    # ------------------------------------------------------------------
    @staticmethod
    def _bin_edges(ref: np.ndarray, n_bins: int) -> np.ndarray:
        ref = np.asarray(ref, dtype=float)
        ref = ref[np.isfinite(ref)]
        if ref.size == 0:
            return np.linspace(0, 1, n_bins + 1)
        qs = np.linspace(0, 100, n_bins + 1)
        edges = np.nanpercentile(ref, qs)
        # 避免边界重合
        if np.any(np.diff(edges) == 0):
            edges = np.linspace(ref.min(), ref.max() + 1e-9, n_bins + 1)
        return edges

    @staticmethod
    def _psi(ref_counts: np.ndarray, cur_counts: np.ndarray) -> float:
        ref_p = ref_counts / max(1, ref_counts.sum())
        cur_p = cur_counts / max(1, cur_counts.sum())
        ref_p = np.clip(ref_p, 1e-6, 1.0)
        cur_p = np.clip(cur_p, 1e-6, 1.0)
        return float(np.sum((cur_p - ref_p) * np.log(cur_p / ref_p)))

    @staticmethod
    def _kl_js(p: np.ndarray, q: np.ndarray) -> tuple[float, float]:
        p = np.clip(p / max(1, p.sum()), 1e-12, 1.0)
        q = np.clip(q / max(1, q.sum()), 1e-12, 1.0)
        kl = float(np.sum(p * np.log(p / q)))
        m = 0.5 * (p + q)
        js = 0.5 * np.sum(p * np.log(p / m)) + 0.5 * np.sum(q * np.log(q / m))
        return kl, float(js)

    @staticmethod
    def _ks_vs_reference(x: np.ndarray, edges: np.ndarray, hist: np.ndarray) -> float:
        """当前样本相对**参考分箱 CDF** 的 KS 统计量（双样本 KS 的单样本化近似）。

        【2026-12-18 修复】原实现对 `col` 与自身做 ``ks_2samp``（变量 rq 恒等于 col，
        中间还有 `if False` 死分支），统计量恒为 0.0：KS 漂移通道永久 no-op，
        配置键 ``drift_detection.ks_threshold`` 也从未被消费。

        基线只落盘 edges+hist（不保留原始样本），因此在「箱内均匀」假设下把参考分布
        还原为分段线性 CDF：F(x) 在箱内按计数比例线性插值，箱外取 0/1。再按标准
        单样本 KS 定义取 sup_x |F_n(x) - F(x)|（在样本点处求值）。该近似对箱宽内的
        形状不敏感（每箱约 1/n_bins 质量），足以检测整体位移/尺度漂移。

        已知分辨率下限：10 分位箱的线性还原在尾部箱（如正态最高十分位跨越
        [1.28σ, max]）会带来约 3~5% 的 CDF 偏差，实测同分布 KS≈0.05。故**判定**
        不使用原始 ks_threshold，而用 ks_flag_threshold = ks_threshold + 1/(2·n_bins)
        （见 __init__），避免把还原误差当漂移。
        """
        x = np.sort(np.asarray(x, dtype=float))
        x = x[np.isfinite(x)]
        if x.size < 2:
            return 0.0
        edges = np.asarray(edges, dtype=float)
        hist = np.asarray(hist, dtype=float)
        if edges.size < 2 or hist.size != edges.size - 1 or hist.sum() <= 0:
            return 0.0
        # 【2026-12-18】退化参考（常量列/重复边界/单一非空箱）上分箱 CDF 不是分布，
        # KS 会算出 1.0 的假报警；此时交由 PSI 通道判断，KS 返回 0。
        if not np.isfinite(edges).all() or edges[-1] - edges[0] <= 1e-12:
            return 0.0
        if int(np.count_nonzero(hist)) <= 1:
            return 0.0
        cdf = np.concatenate([[0.0], np.cumsum(hist) / hist.sum()])
        idx = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, hist.size - 1)
        lo, hi = edges[idx], edges[idx + 1]
        frac = np.clip((x - lo) / np.maximum(hi - lo, 1e-12), 0.0, 1.0)
        f_ref = cdf[idx] + frac * (cdf[idx + 1] - cdf[idx])
        f_ref = np.where(x < edges[0], 0.0, f_ref)
        f_ref = np.where(x > edges[-1], 1.0, f_ref)
        n = x.size
        i = np.arange(1, n + 1, dtype=float)
        return float(max(np.max(i / n - f_ref), np.max(f_ref - (i - 1.0) / n), 0.0))

    # ------------------------------------------------------------------
    def fit_reference(
        self,
        X: np.ndarray,
        feature_names: list[str] | None = None,
        y: np.ndarray | None = None,
        update: bool = True,
    ) -> dict[str, Any]:
        """建立参考基线（用于后续 drift 对比）。"""
        X = np.asarray(X, dtype=float)
        n, d = X.shape
        names = feature_names or [f"f{i}" for i in range(d)]
        ref: dict[str, Any] = {"n_samples": int(n), "features": {}, "label": None}
        for j in range(d):
            col = X[:, j]
            col = col[np.isfinite(col)]
            # 【2026-12-18】原实现把 _bin_edges() 算了两遍（一次取边界、一次喂 histogram），
            # 171 特征 × 6000 样本的重复百分位计算纯属浪费；抽出一次复用。
            edges = self._bin_edges(col, self.n_bins)
            ref["features"][names[j]] = {
                "edges": edges.tolist(),
                "hist": np.histogram(col, bins=edges)[0].tolist(),
                "mean": float(np.mean(col)) if col.size else 0.0,
                "std": float(np.std(col)) if col.size else 0.0,
            }
        if y is not None:
            y = np.asarray(y).ravel()
            # 号码 0-9 固定分布
            hist, _ = np.histogram(y, bins=np.linspace(-0.5, 9.5, 11))
            ref["label"] = {"hist": hist.tolist()}
        if update:
            self.reference = ref
            self._save_baseline()
        return ref

    def detect(
        self,
        X: np.ndarray,
        feature_names: list[str] | None = None,
        y: np.ndarray | None = None,
        cycle: str | None = None,
    ) -> dict[str, Any]:
        """检测当前窗口相对参考基线的漂移。"""
        if self.reference is None:
            # 没有基线则把当前当作基线（首次运行）
            logger.info("[Drift] 无参考基线，将当前窗口设为基线")
            self.fit_reference(X, feature_names, y)
            return {
                "level": DriftLevel.STABLE.value,
                "drift_score": 0.0,
                "max_psi": 0.0,
                "n_features": X.shape[1] if X.ndim == 2 else 0,
                "features": [],
                "label_drift": 0.0,
                "baseline_initialized": True,
            }

        X = np.asarray(X, dtype=float)
        n, d = X.shape
        names = feature_names or [f"f{i}" for i in range(d)]
        feats: list[dict[str, Any]] = []
        psis: list[float] = []

        for j in range(d):
            fname = names[j] if j < len(names) else f"f{j}"
            rmeta = self.reference["features"].get(fname)
            if rmeta is None:
                continue
            edges = np.array(rmeta["edges"], dtype=float)
            cur_hist, _ = np.histogram(X[:, j], bins=edges)
            ref_hist = np.array(rmeta["hist"], dtype=float)
            psi = self._psi(ref_hist, cur_hist)
            # KS（相对参考分箱 CDF；不再依赖 scipy，也不再与自身比较）
            col = X[:, j][np.isfinite(X[:, j])]
            ks = self._ks_vs_reference(col, edges, ref_hist)
            # KL / JS
            kl, js = self._kl_js(ref_hist.astype(float), cur_hist.astype(float))
            feats.append(
                {
                    "name": fname,
                    "psi": round(psi, 5),
                    "ks": round(ks, 5),
                    "ks_flagged": bool(ks > self.ks_flag_threshold),
                    "kl": round(kl, 5),
                    "js": round(js, 5),
                    "kind": "numeric",
                }
            )
            psis.append(psi)

        max_psi = float(np.max(psis)) if psis else 0.0
        mean_psi = float(np.mean(psis)) if psis else 0.0

        # 标签漂移
        label_drift = 0.0
        if y is not None and self.reference.get("label"):
            y = np.asarray(y).ravel()
            cur_hist, _ = np.histogram(y, bins=np.linspace(-0.5, 9.5, 11))
            label_drift = self._psi(
                np.array(self.reference["label"]["hist"], dtype=float), cur_hist
            )

        drift_score = float(max(max_psi, label_drift))
        if drift_score >= self.psi_threshold_severe:
            level = DriftLevel.SEVERE
        elif drift_score >= self.psi_threshold_mild:
            level = DriftLevel.MILD
        else:
            level = DriftLevel.STABLE

        report = {
            "level": level.value,
            "drift_score": round(drift_score, 5),
            "max_psi": round(max_psi, 5),
            "mean_psi": round(mean_psi, 5),
            "label_drift": round(label_drift, 5),
            # KS 通道汇总（消费 model_config.yaml 的 drift_detection.ks_threshold，
            # 原该配置键为死键：KS 恒 0 且无处使用）。仅诊断，不参与 level 判定。
            "ks_threshold": self.ks_threshold,
            "ks_flag_threshold": round(self.ks_flag_threshold, 5),
            "max_ks": round(max((f["ks"] for f in feats), default=0.0), 5),
            "ks_flagged_count": int(sum(1 for f in feats if f.get("ks_flagged"))),
            "n_features": d,
            "features": sorted(feats, key=lambda f: -abs(f["psi"]))[:30],
            "cycle": cycle,
            "timestamp": __import__("datetime").datetime.now().isoformat(),
        }
        self._append_history(report)
        logger.info(
            f"[Drift] 漂移等级={level.value} drift_score={drift_score:.4f} "
            f"label_drift={label_drift:.4f} max_ks={report['max_ks']:.4f} "
            f"ks_flagged={report['ks_flagged_count']}/{d}"
        )
        return report

    def _append_history(self, report: dict[str, Any]) -> None:
        try:
            hist: list[dict] = []
            if _HISTORY_PATH.exists():
                with open(_HISTORY_PATH, "r", encoding="utf-8") as f:
                    hist = json.load(f)
            hist.append(
                {
                    k: report[k]
                    for k in ("level", "drift_score", "label_drift", "cycle", "timestamp")
                }
            )
            with open(_HISTORY_PATH, "w", encoding="utf-8") as f:
                json.dump(hist[-200:], f, ensure_ascii=False, indent=2)
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[Drift] 历史追加失败(忽略): {exc}")

    # ------------------------------------------------------------------
    def recommend_learning_mode(
        self, report: dict[str, Any], current_mode: str = "normal"
    ) -> dict[str, Any]:
        """根据漂移等级**自主**决定学习模式与超参调整。"""
        level = report.get("level", DriftLevel.STABLE.value)
        if level == DriftLevel.SEVERE.value:
            mode = "drift_adapted"
            adjustments = {
                "regularization_multiplier": 1.5,
                "train_window_scale": 0.6,
                "enable_incremental": True,
                "feature_selection": "rfe",
                "note": "严重漂移：启用漂移自适应模式，加强正则、缩小训练窗口、启用增量学习",
            }
        elif level == DriftLevel.MILD.value:
            mode = "incremental"
            adjustments = {
                "regularization_multiplier": 1.2,
                "train_window_scale": 0.85,
                "enable_incremental": True,
                "feature_selection": "auto",
                "note": "中度漂移：启用增量学习，适度加强正则",
            }
        else:
            mode = "normal"
            adjustments = {
                "regularization_multiplier": 1.0,
                "train_window_scale": 1.0,
                "enable_incremental": False,
                "feature_selection": "auto",
                "note": "分布稳定：常规训练模式",
            }
        return {
            "mode": mode,
            "changed": mode != current_mode,
            "previous_mode": current_mode,
            "adjustments": adjustments,
            "drift_score": report.get("drift_score", 0.0),
        }
