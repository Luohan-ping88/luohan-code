"""
PL5 预测器 V9.0 — 重构优化版
优化项：
1. 并行模型训练
2. 多级缓存集成
3. 预测结果缓存
4. 代码结构优化
"""

from __future__ import annotations

import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import pickle  # nosec B403 -- 内部受控 pkl 持久化(不可信源走 safe_pickle 受限反序列化)
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import (
    ExtraTreesClassifier,
    GradientBoostingClassifier,
    RandomForestClassifier,
)
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import TimeSeriesSplit

from src.core.cache import get_global_cache
from src.core.models import conformal_set_builder as _conformal
from src.core.models.online_regret_weights import load_weights as _load_regret_weights
from src.core.models.prediction_enhancements_config import load_cfg as _enh_load_cfg
from src.core.monitoring.performance_monitor import track_performance
from src.core.utils.logger import get_logger
from src.core.utils.parallel import ParallelExecutor, get_optimal_n_jobs
from src.core.utils.safe_pickle import safe_pickle_load  # 【C-02 2026-09-07】RCE 防护

warnings.filterwarnings("ignore")

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
DIGITS = list(range(10))


# ═══════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════


def _safe_proba(proba: np.ndarray, n_classes: int = 10) -> np.ndarray:
    """确保 proba 形状为 (n_classes,)，不足则补零。"""
    out = np.zeros(n_classes)
    valid = min(len(proba), n_classes)
    out[:valid] = proba[:valid]
    return out / (out.sum() + 1e-12)


def _top_k_from_proba(proba: np.ndarray, k: int = 8) -> list[int]:
    """从概率向量取 top-k 数字。"""
    idx = np.argsort(proba)[::-1][:k]
    return [int(i) for i in idx]


# ═══════════════════════════════════════════════════════════════
# HMM 模型（条件频率 + 平滑）
# ═══════════════════════════════════════════════════════════════


class HMMModel:
    """隐马尔可夫近似：把历史序列的 lag-1 条件频率当转移矩阵使用。"""

    def __init__(self, n_states: int = 4):
        self.n_states = n_states
        self.transition: dict[int, np.ndarray] = {}
        self._alpha = 1.0  # Laplace 平滑

    def fit(self, data: np.ndarray) -> HMMModel:
        data = np.asarray(data, dtype=int).ravel()
        counts: dict[int, np.ndarray] = {d: np.ones(10) * self._alpha for d in DIGITS}
        for i in range(len(data) - 1):
            prev, nxt = int(data[i]), int(data[i + 1])
            if 0 <= prev <= 9 and 0 <= nxt <= 9:
                counts[prev][nxt] += 1
        self.transition = {d: v / v.sum() for d, v in counts.items()}
        return self

    def predict(self, data: np.ndarray) -> np.ndarray:
        data = np.asarray(data, dtype=int).ravel()
        last = int(data[-1]) if len(data) > 0 else 0
        if last not in self.transition:
            return np.ones(10) / 10
        return self.transition[last]

    def predict_proba(self, prev_digit: int) -> np.ndarray:
        d = int(prev_digit)
        if d in self.transition:
            return self.transition[d].copy()
        return np.ones(10) / 10


# ═══════════════════════════════════════════════════════════════
# Copula 模型（位置相关性校正）
# ═══════════════════════════════════════════════════════════════


class CopulaModel:
    """Copula 近似：计算各位置间的 Kendall τ 相关矩阵。"""

    def __init__(self):
        self.kendall_tau: np.ndarray | None = None
        self._fitted = False

    def fit(self, data: np.ndarray) -> CopulaModel:
        data = np.asarray(data, dtype=float)
        n = data.shape[1]
        tau = np.eye(n)
        for i in range(n):
            for j in range(i + 1, n):
                xi, xj = data[:, i], data[:, j]
                concordant = 0
                discordant = 0
                N = len(xi)
                for k in range(N - 1):
                    di = xi[k + 1 :] - xi[k]
                    dj = xj[k + 1 :] - xj[k]
                    concordant += int(np.sum(di * dj > 0))
                    discordant += int(np.sum(di * dj < 0))
                n_pairs = N * (N - 1) // 2
                tau[i, j] = tau[j, i] = (concordant - discordant) / (n_pairs + 1e-12)
        self.kendall_tau = tau
        self._fitted = True
        return self

    def predict(self, data: np.ndarray) -> np.ndarray:
        if self._fitted:
            return self.kendall_tau
        return np.eye(5)


# ═══════════════════════════════════════════════════════════════
# BSTS 模型（局部线性趋势近似）
# ═══════════════════════════════════════════════════════════════


class BSTSModel:
    """贝叶斯结构时序近似：用指数加权频率代替完整贝叶斯推断。"""

    def __init__(self, alpha: float = 0.05):
        self.alpha = alpha
        self.proba = np.ones(10) / 10
        self._fitted = False

    def fit(self, data: np.ndarray) -> BSTSModel:
        data = np.asarray(data, dtype=int).ravel()
        weights = np.exp(self.alpha * np.arange(len(data)))
        weights /= weights.sum()
        counts = np.ones(10) * 0.1
        for i, d in enumerate(data):
            if 0 <= d <= 9:
                counts[d] += weights[i]
        self.proba = counts / counts.sum()
        self._fitted = True
        return self

    def predict(self, data: np.ndarray) -> np.ndarray:
        return self.proba if self._fitted else np.ones(10) / 10


# ═══════════════════════════════════════════════════════════════
# 极值模型（遗漏统计）
# ═══════════════════════════════════════════════════════════════


class ExtremeValueModel:
    """遗漏统计极值模型：遗漏越大，概率越高（归一化）。"""

    def __init__(self, threshold: float = 9.0):
        self.threshold = threshold
        self.omission: np.ndarray = np.zeros(10)
        self._fitted = False

    def fit(self, data: np.ndarray) -> ExtremeValueModel:
        data = np.asarray(data, dtype=int).ravel()
        last_seen = {d: -1 for d in DIGITS}
        omission = np.zeros(10)
        for i, d in enumerate(data):
            if 0 <= d <= 9:
                last_seen[d] = i
        n = len(data)
        for d in DIGITS:
            omission[d] = n - last_seen[d] - 1 if last_seen[d] >= 0 else n
        self.omission = omission
        self._fitted = True
        return self

    def predict(self, data: np.ndarray) -> np.ndarray:
        if not self._fitted:
            return np.ones(10) / 10
        w = self.omission + 1.0
        return w / w.sum()


# ═══════════════════════════════════════════════════════════════
# Stacking 集成模型（每位置独立）- 并行优化版
# ═══════════════════════════════════════════════════════════════


class StackingEnsemble:
    """
    Stacking 集成：RF + GBM + ET + AdaBoost 作为 base learners，
    LogisticRegression 作为元学习器，TimeSeriesSplit 交叉验证。
    优化：支持并行训练
    """

    BASE_MODELS = {  # 类级可变默认按既有语义保留，待专项重构审查
        "rf": RandomForestClassifier(n_estimators=50, max_depth=8, random_state=42, n_jobs=-1),
        "gbm": GradientBoostingClassifier(n_estimators=50, max_depth=4, random_state=42),
        "et": ExtraTreesClassifier(n_estimators=50, max_depth=8, random_state=42, n_jobs=-1),
    }

    def __init__(self, n_jobs: int = -1):
        self.position_models: dict[str, dict] = {}
        self.meta_models: dict[str, LogisticRegression] = {}
        self._fitted = False
        self.n_jobs = get_optimal_n_jobs(n_jobs)
        self._parallel_executor = ParallelExecutor(n_jobs=self.n_jobs)

    def fit_position_models(
        self, data: pd.DataFrame, feature_cols: list[str]
    ) -> StackingEnsemble:
        X = data[feature_cols].fillna(0).values
        tscv = TimeSeriesSplit(n_splits=3)

        logger.info(f"使用并行训练模式 (n_jobs={self.n_jobs})")

        def fit_single_position(pos):
            y = data[pos].values.astype(int)
            return self._fit_single_position(X, y, tscv, pos)

        results = self._parallel_executor.map(fit_single_position, POSITIONS)

        for pos, (base_fitted, meta_clf) in zip(POSITIONS, results):
            self.position_models[pos] = base_fitted
            self.meta_models[pos] = meta_clf

        self._fitted = True
        return self

    def _fit_single_position(self, X, y, tscv, pos):
        """训练单个位置的模型"""
        logger.info(f"[Stacking] 训练位置 {pos}...")

        n_base = len(self.BASE_MODELS)
        meta_X = np.zeros((len(X), n_base * 10))

        base_fitted: dict[str, Any] = {}
        for b_idx, (name, base_clf) in enumerate(self.BASE_MODELS.items()):
            import copy

            clf = copy.deepcopy(base_clf)
            oof_proba = np.zeros((len(X), 10))

            for fold_tr, fold_val in tscv.split(X):
                clf_fold = copy.deepcopy(clf)
                clf_fold.fit(X[fold_tr], y[fold_tr])
                raw = clf_fold.predict_proba(X[fold_val])
                classes = clf_fold.classes_
                for i, val_idx in enumerate(fold_val):
                    p = np.zeros(10)
                    for ci, c in enumerate(classes):
                        if 0 <= c <= 9:
                            p[c] = raw[i, ci]
                    oof_proba[val_idx] = _safe_proba(p)

            meta_X[:, b_idx * 10 : (b_idx + 1) * 10] = oof_proba
            clf.fit(X, y)
            base_fitted[name] = clf

        meta_clf = LogisticRegression(max_iter=300, C=1.0, solver="lbfgs", random_state=42)
        meta_clf.fit(meta_X, y)

        return base_fitted, meta_clf

    def predict_proba_position(self, pos: str, x: np.ndarray) -> np.ndarray:
        if pos not in self.position_models:
            return np.ones(10) / 10

        x2d = x.reshape(1, -1)
        n_base = len(self.BASE_MODELS)
        meta_x = np.zeros((1, n_base * 10))

        for b_idx, (name, clf) in enumerate(self.position_models[pos].items()):
            try:
                raw = clf.predict_proba(x2d)[0]
            except AttributeError as e:
                if "monotonic_cst" in str(e):
                    for est in getattr(clf, "estimators_", []):
                        if hasattr(est, "tree_") and not hasattr(est, "monotonic_cst"):
                            est.monotonic_cst = None
                    raw = clf.predict_proba(x2d)[0]
                else:
                    raise
            classes = clf.classes_
            p = np.zeros(10)
            for ci, c in enumerate(classes):
                if 0 <= c <= 9:
                    p[c] = raw[ci]
            meta_x[0, b_idx * 10 : (b_idx + 1) * 10] = _safe_proba(p)

        meta_clf = self.meta_models[pos]
        try:
            raw_meta = meta_clf.predict_proba(meta_x)[0]
        except AttributeError as e:
            if "monotonic_cst" in str(e):
                for est in getattr(meta_clf, "estimators_", []):
                    if hasattr(est, "tree_") and not hasattr(est, "monotonic_cst"):
                        est.monotonic_cst = None
                raw_meta = meta_clf.predict_proba(meta_x)[0]
            else:
                raise
        classes = meta_clf.classes_
        p = np.zeros(10)
        for ci, c in enumerate(classes):
            if 0 <= c <= 9:
                p[c] = raw_meta[ci]
        return _safe_proba(p)


# ═══════════════════════════════════════════════════════════════
# 主预测器 V9.0 - 重构优化版
# ═══════════════════════════════════════════════════════════════

MODEL_WEIGHTS = {
    "stacking": 0.55,
    "hmm": 0.10,
    "bsts": 0.12,
    "evm": 0.15,
    "copula": 0.08,
}


class PL5PredictorV9:
    """
    PL5 主预测器 V9.0 - 重构优化版
    整合 StackingEnsemble / HMM / BSTS / ExtremeValueModel / Copula。
    优化：并行训练、缓存集成
    """

    MODELS_DIR = Path(__file__).parent.parent.parent.parent / "models"

    def __init__(self, n_jobs: int = -1):
        self.stacking: dict[str, StackingEnsemble] = {}
        self.hmm_models: dict[str, HMMModel] = {}
        self.bsts_models: dict[str, BSTSModel] = {}
        self.evm_models: dict[str, ExtremeValueModel] = {}
        self.copula: CopulaModel | None = None
        self.feature_cols: list[str] = []
        self.is_trained = False
        self.weights = MODEL_WEIGHTS.copy()
        self.n_jobs = get_optimal_n_jobs(n_jobs)
        self._parallel_executor = ParallelExecutor(n_jobs=self.n_jobs)
        self._cache = get_global_cache()
        # 【C 在线regret权重】若启用，用持久化的动态权重覆盖静态默认
        try:
            _ec = _enh_load_cfg()
            if _ec.get("regret_enabled"):
                _rw = _load_regret_weights()
                if _rw and all(k in _rw for k in ("stacking", "hmm", "bsts", "evm")):
                    self.weights = MODEL_WEIGHTS.copy()
                    self.weights.update(
                        {k: float(_rw[k]) for k in ("stacking", "hmm", "bsts", "evm")}
                    )
                    logger.info(f"[PL5PredictorV9] 已加载在线regret权重: {self.weights}")
        except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[PL5PredictorV9] 加载regret权重失败(用静态): {_re}")

    @track_performance
    def fit(self, df: pd.DataFrame, feature_cols: list[str]) -> PL5PredictorV9:
        """
        Args:
            df: 含 ['period','wan','qian','bai','shi','ge'] + feature_cols 的 DataFrame
            feature_cols: 特征列名列表
        """
        self.feature_cols = feature_cols
        logger.info("[PL5PredictorV9] 开始训练所有子模型...")

        # 并行训练不同类型的模型
        def train_stacking():
            stacking = StackingEnsemble(n_jobs=self.n_jobs)
            stacking.fit_position_models(df, feature_cols)
            return ("stacking", stacking)

        def train_copula():
            position_matrix = df[POSITIONS].values.astype(float)
            return ("copula", CopulaModel().fit(position_matrix))

        def train_position_models(pos):
            seq = df[pos].values
            return (
                pos,
                {
                    "hmm": HMMModel().fit(seq),
                    "bsts": BSTSModel().fit(seq),
                    "evm": ExtremeValueModel().fit(seq),
                },
            )

        # 【修复】lambda 闭包无法 pickle，改用直接调用避免 pickling 错误
        train_tasks = [train_stacking, train_copula] + [
            (lambda p=pos: train_position_models(p)) for pos in POSITIONS
        ]
        try:
            # 尝试并行执行
            results = self._parallel_executor.map(lambda fn: fn(), train_tasks)
        except Exception as parallel_error:  # 边界统一捕获异常并记录（含异常对象）
            # 【降级】并行失败时使用串行执行
            logger.warning(f"[PL5PredictorV9] 并行训练失败，降级为串行执行: {parallel_error}")
            results = [fn() for fn in train_tasks]

        # 处理结果
        for result in results:
            if result[0] == "stacking":
                # 【修复】StackingEnsemble 包含所有位置的模型，按位置拆解后赋值
                # 原始代码将整个 StackingEnsemble 对象赋给每个 position，导致调用
                # self.stacking[pos].predict_proba_position() 时类型不匹配
                stacking_ensemble = result[1]
                for pos in POSITIONS:
                    if pos in stacking_ensemble.position_models:
                        # 为每个位置创建独立的 StackingEnsemble 引用
                        # 这样 self.stacking[pos].predict_proba_position(pos, features) 可正常调用
                        self.stacking[pos] = stacking_ensemble
            elif result[0] == "copula":
                self.copula = result[1]
            else:
                pos = result[0]
                models = result[1]
                self.hmm_models[pos] = models["hmm"]
                self.bsts_models[pos] = models["bsts"]
                self.evm_models[pos] = models["evm"]

        self.is_trained = True
        logger.info("[PL5PredictorV9] 所有子模型训练完成")
        return self

    @track_performance
    def predict(
        self,
        features: np.ndarray,
        recent_original_data: dict[str, np.ndarray] | None = None,
        top_k: int = 8,
    ) -> dict[str, dict[str, Any]]:
        """
        Args:
            features: 特征向量 (n_features,)
            recent_original_data: {pos: np.ndarray} 最近 N 期的原始号码序列
            top_k: 返回前 k 个推荐号码

        Returns:
            {pos: {'top_k': [...], 'probabilities': [...]}}
        """
        if not self.is_trained:
            logger.warning("[PL5PredictorV9] 模型未训练，返回均匀分布")
            return {
                pos: {"top_k": list(range(10))[:top_k], "probabilities": [0.1] * top_k}
                for pos in POSITIONS
            }

        # 检查缓存
        cache_key = f"pred_{hash(features.tobytes())}_{top_k}"
        cached, _ = self._cache.get(cache_key)
        if cached is not None:
            logger.debug("预测结果缓存命中")
            return cached

        result: dict[str, dict[str, Any]] = {}

        # 【A 保形 / C regret】读取增强配置（轻量，已带默认值与缓存语义）
        _ec = _enh_load_cfg()
        _use_conformal = bool(_ec.get("conformal_enabled"))

        for pos in POSITIONS:
            p_stacking = (
                self.stacking[pos].predict_proba_position(pos, features)
                if pos in self.stacking
                else np.ones(10) / 10
            )
            seq = (recent_original_data or {}).get(pos, np.array([0]))
            p_hmm = self.hmm_models.get(pos, HMMModel()).predict(seq)
            p_bsts = self.bsts_models.get(pos, BSTSModel()).predict(seq)
            p_evm = self.evm_models.get(pos, ExtremeValueModel()).predict(seq)

            w = self.weights
            p_fused = (
                w["stacking"] * p_stacking
                + w["hmm"] * p_hmm
                + w["bsts"] * p_bsts
                + w["evm"] * p_evm
            )
            p_fused = p_fused / (p_fused.sum() + 1e-12)

            # 【C regret】逐模型 Top-k（用于在线权重更新的命中率统计）
            model_top_k = {
                "stacking": _top_k_from_proba(p_stacking, 8),
                "hmm": _top_k_from_proba(p_hmm, 8),
                "bsts": _top_k_from_proba(p_bsts, 8),
                "evm": _top_k_from_proba(p_evm, 8),
            }

            # 【A 保形】若启用且该校准可用，用保形覆盖集替换固定 Top-k；否则回退
            if _use_conformal:
                try:
                    _cset, _ccov, _csrc = _conformal.predict_set(pos, p_fused)
                    top_indices = _cset
                    _conformal_src = _csrc
                except Exception as _ce:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[PL5PredictorV9] 保形预测失败(回退Top{top_k}): {_ce}")
                    top_indices = _top_k_from_proba(p_fused, top_k)
                    _conformal_src = "fallback"
            else:
                top_indices = _top_k_from_proba(p_fused, top_k)
                _conformal_src = "disabled"

            result[pos] = {
                "top_k": top_indices,
                "probabilities": [float(p_fused[i]) for i in top_indices],
                # 增强可观测性：融合概率 + 逐模型Top-k（供归档/regret/conformal校准使用）
                # 【F4-1 口径修复 2026-09-21】原为 round(float(p_fused[i]), 6)：fused_probs 是
                # 唯一真源（probability_export.CANONICAL_PROB_FIELD），round 会量化真源，
                # 污染 τ 门/校准/回测口径。改为原样透传（永不 round）；显示层再格式化。
                # 注：本类非生产活路径（生产用 EnhancedPL5Predictor），但 `PL5Predictor`
                # 别名仍导出于 src/core/models/__init__.py，任何误用都会带出量化污染。
                "fused_probs": [float(p_fused[i]) for i in range(10)],
                "model_top_k": model_top_k,
                "conformal_source": _conformal_src,
            }

        # 存入缓存
        self._cache.put(cache_key, result, ttl=300)  # 5分钟TTL

        return result

    def save_models(self) -> None:
        """保存所有模型到 models/ 目录。"""
        self.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        save_path = self.MODELS_DIR / "pl5_predictor_v9.joblib"

        try:
            import joblib

            joblib.dump(
                {
                    "stacking": self.stacking,
                    "hmm": self.hmm_models,
                    "bsts": self.bsts_models,
                    "evm": self.evm_models,
                    "copula": self.copula,
                    "feature_cols": self.feature_cols,
                    "weights": self.weights,
                    "is_trained": self.is_trained,
                    "version": "v9.0",
                },
                save_path,
                compress=3,
            )
            logger.info(f"[PL5PredictorV9] 模型已保存: {save_path}")
        except ImportError:
            save_path = self.MODELS_DIR / "pl5_predictor_v9.pkl"
            with open(save_path, "wb") as f:
                pickle.dump(
                    {
                        "stacking": self.stacking,
                        "hmm": self.hmm_models,
                        "bsts": self.bsts_models,
                        "evm": self.evm_models,
                        "copula": self.copula,
                        "feature_cols": self.feature_cols,
                        "weights": self.weights,
                        "is_trained": self.is_trained,
                        "version": "v9.0",
                    },
                    f,
                )
            logger.info(f"[PL5PredictorV9] 模型已保存 (pickle): {save_path}")

    def load_models(self) -> bool:
        """从 models/ 目录加载模型。返回是否成功。"""
        load_path = self.MODELS_DIR / "pl5_predictor_v9.joblib"
        if load_path.exists():
            try:
                import joblib

                state = joblib.load(load_path)
                self._load_state(state)
                logger.info(f"[PL5PredictorV9] 模型已加载: {load_path}")
                return True
            except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"[PL5PredictorV9] 加载joblib模型失败: {exc}")

        load_path = self.MODELS_DIR / "pl5_predictor_v9.pkl"
        if load_path.exists():
            try:
                state = safe_pickle_load(load_path)  # 【C-02 2026-09-07】受限反序列化，防 RCE
                self._load_state(state)
                logger.info(f"[PL5PredictorV9] 模型已加载: {load_path}")
                return True
            except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"[PL5PredictorV9] 加载模型失败: {exc}")

        return False

    def _load_state(self, state: dict):
        """加载状态"""
        self.stacking = state.get("stacking", {})
        self.hmm_models = state.get("hmm", {})
        self.bsts_models = state.get("bsts", {})
        self.evm_models = state.get("evm", {})
        self.copula = state.get("copula")
        self.feature_cols = state.get("feature_cols", [])
        self.weights = state.get("weights", MODEL_WEIGHTS.copy())
        self.is_trained = state.get("is_trained", False)

    # 向后兼容旧接口
    def save(self, path: str | None = None) -> None:  # 需人工确认（隐式 Optional）
        self.save_models()

    def load(self, path: str | None = None) -> None:  # 需人工确认（隐式 Optional）
        self.load_models()

    def train(self, data: pd.DataFrame, feature_cols: list[str]) -> None:
        """向后兼容旧接口名称。"""
        self.fit(data, feature_cols)


# 向后兼容
PL5Predictor = PL5PredictorV9
