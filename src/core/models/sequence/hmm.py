"""隐马尔可夫模型（自 advanced_sequence.py 机械迁出，仅搬运不改逻辑）。"""
import logging  # noqa: F401

import numpy as np
from sklearn.mixture import GaussianMixture

from src.core.config import ModelConfig, get_model_config
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

class HiddenMarkovModel:
    """
    真正的隐马尔可夫模型 - 使用GMM发射概率
    支持自适应状态数选择 (BIC/AIC准则) 和模型诊断
    """

    def __init__(
        self,
        n_states: int = 4,
        n_mixtures: int = 2,
        auto_select: bool = False,
        criterion: str = "bic",
        model_config: ModelConfig | None = None,
    ):
        _mc = model_config or get_model_config()
        hmm_cfg = _mc.hmm_config()

        self._n_states_input = n_states if n_states != 4 else hmm_cfg.get("n_states", 4)
        self._n_mixtures_input = n_mixtures if n_mixtures != 2 else hmm_cfg.get("n_mixtures", 2)
        self._auto_select = (
            auto_select if auto_select is not False else hmm_cfg.get("auto_select", False)
        )
        self._criterion = (
            criterion.lower() if criterion != "bic" else hmm_cfg.get("criterion", "bic")
        ).lower()

        self.n_states = n_states if isinstance(n_states, int) else 4
        self.n_mixtures = n_mixtures if isinstance(n_mixtures, int) else 2
        self.transition_matrix: np.ndarray | None = None
        self.emission_models: list[GaussianMixture] = []
        self.initial_probs: np.ndarray | None = None
        self.fitted = False

        self.log_likelihood: float = float("-inf")
        self.bic_value: float = float("inf")
        self.aic_value: float = float("inf")
        self.converged: bool = False
        self.n_iterations: int = 0
        self._selection_history: list[dict] = []

    def _count_free_params(self) -> int:
        """计算HMM模型的自由参数数量"""
        n_feat = 1
        k_params = self.n_states * (self.n_states - 1)
        pi_params = self.n_states - 1
        emission_params = 0
        for s in range(self.n_states):
            if s < len(self.emission_models) and hasattr(self.emission_models[s], "n_components"):
                nc = self.emission_models[s].n_components
                emission_params += nc - 1
                emission_params += nc * n_feat
                emission_params += nc * n_feat
        return k_params + pi_params + emission_params

    def _compute_bic_aic(self, observations: np.ndarray) -> tuple[float, float]:
        """计算当前模型的BIC和AIC值"""
        n_obs = len(observations)
        n_params = self._count_free_params()
        ll = self.log_likelihood
        bic = -2 * ll + n_params * np.log(n_obs)
        aic = -2 * ll + 2 * n_params
        return bic, aic

    def select_optimal_states(
        self, data: np.ndarray, max_states: int = 8, min_states: int = 2
    ) -> dict:
        """
        使用BIC/AIC准则自动选择最优隐状态数

        Args:
            data: 观测数据
            max_states: 最大候选状态数
            min_states: 最小候选状态数

        Returns:
            包含选择结果的字典: {best_n_states, criteria_scores, ...}
        """
        data = np.asarray(data).reshape(-1, 1)
        max_states = min(max_states, max(min_states, len(data) // 10))
        results = []

        for n_s in range(min_states, max_states + 1):
            try:
                candidate = HiddenMarkovModel(
                    n_states=n_s,
                    n_mixtures=(
                        self.n_mixtures if isinstance(self._n_mixtures_input, int) else "auto"
                    ),
                )
                candidate.fit(data)

                if candidate.fitted and not np.isinf(candidate.log_likelihood):
                    bic_val, aic_val = candidate._compute_bic_aic(data)
                    score = bic_val if self._criterion == "bic" else aic_val
                    results.append(
                        {
                            "n_states": n_s,
                            "log_likelihood": candidate.log_likelihood,
                            "bic": bic_val,
                            "aic": aic_val,
                            "score": score,
                            "converged": candidate.converged,
                            "n_iterations": candidate.n_iterations,
                        }
                    )
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[HMM] n_states={n_s} 训练失败: {e}")
                continue

        if not results:
            logger.warning("[HMM] 所有候选状态数均训练失败，使用默认值")
            return {"best_n_states": 4, "criteria_scores": [], "criterion": self._criterion}

        results.sort(key=lambda x: x["score"])
        best = results[0]
        self._selection_history = results

        logger.info(
            f"[HMM] 最优状态数选择完成: n_states={best['n_states']}, "
            f"{self._criterion.upper()}={best['score']:.2f}, "
            f"LL={best['log_likelihood']:.2f}"
        )
        return {
            "best_n_states": best["n_states"],
            "criteria_scores": results,
            "criterion": self._criterion,
            "all_results": results,
        }

    def select_optimal_mixtures(
        self, data: np.ndarray, max_mixtures: int = 5, min_mixtures: int = 1
    ) -> int:
        """
        为每个隐状态选择最优GMM混合成分数

        Args:
            data: 观测数据
            max_mixtures: 最大混合成分数
            min_mixtures: 最小混合成分数

        Returns:
            最优混合成分数
        """
        data = np.asarray(data).reshape(-1, 1)
        best_n_mix = 2
        best_score = float("inf")

        for n_m in range(min_mixtures, max_mixtures + 1):
            try:
                gm = GaussianMixture(
                    n_components=n_m, covariance_type="diag", random_state=42, n_init=1, max_iter=20
                )
                gm.fit(data)
                n_params = 2 * n_m + (n_m - 1)
                bic = -2 * gm.score(data) * len(data) + n_params * np.log(len(data))
                if bic < best_score:
                    best_score = bic
                    best_n_mix = n_m
            except Exception:
                logger.warning('[silent-except] src/core/models/advanced_sequence.py:L175 in select_optimal_mixtures: Exception 异常被静默吞掉，已留痕', exc_info=True)
                continue

        logger.info(f"[HMM] GMM最优混合成分数: {best_n_mix}")
        return best_n_mix

    def fit(self, observations: np.ndarray) -> "HiddenMarkovModel":
        observations = np.asarray(observations).reshape(-1, 1)
        n_obs = len(observations)

        auto_mode = self._n_states_input in ("auto", None) or self._auto_select

        if auto_mode and n_obs >= 20:
            selection_result = self.select_optimal_states(observations)
            optimal_n = selection_result.get("best_n_states", 4)
            self.n_states = optimal_n
            logger.info(f"[HMM] 自适应模式: 选择 n_states={optimal_n}")

        auto_mix = self._n_mixtures_input in ("auto", None)
        if auto_mix and n_obs >= 20:
            opt_mix = self.select_optimal_mixtures(observations)
            self.n_mixtures = opt_mix

        if n_obs < 10:
            logger.warning("[HMM] 数据太少，使用简化模型")
            self.transition_matrix = np.ones((self.n_states, self.n_states)) / self.n_states
            self.initial_probs = np.ones(self.n_states) / self.n_states
            self.emission_models = []
            self.fitted = True
            self.converged = True
            self.n_iterations = 0
            self.log_likelihood = float("-inf")
            self.bic_value, self.aic_value = float("inf"), float("inf")
            return self

        self.transition_matrix = np.random.rand(self.n_states, self.n_states)
        self.transition_matrix /= self.transition_matrix.sum(axis=1, keepdims=True)

        self.emission_models = []
        for _ in range(self.n_states):
            gm = GaussianMixture(
                n_components=min(self.n_mixtures, 5),
                covariance_type="diag",
                random_state=42,
                n_init=1,
                max_iter=20,
            )
            self.emission_models.append(gm)

        self.initial_probs = np.ones(self.n_states) / self.n_states
        self._last_ll = float("-inf")
        self.converged = False
        self.n_iterations = 0

        for iteration in range(50):
            gamma = self._e_step(observations)
            self._m_step(observations, gamma)
            self.n_iterations = iteration + 1

            ll = self._compute_log_likelihood(observations, gamma)
            self.log_likelihood = ll

            if iteration > 0:
                if abs(ll - self._last_ll) < 1e-6:
                    self.converged = True
                    break
            self._last_ll = ll

        self.fitted = True
        self.bic_value, self.aic_value = self._compute_bic_aic(observations)

        logger.info(
            f"[HMM] 模型拟合完成: {n_obs}观测, {self.n_states}状态, "
            f"{self.n_iterations}轮, 收敛={self.converged}, "
            f"LL={self.log_likelihood:.2f}, BIC={self.bic_value:.2f}, AIC={self.aic_value:.2f}"
        )
        return self

    def _e_step(self, observations: np.ndarray) -> np.ndarray:
        """E-step（向量化）: gamma[i,s] ∝ π_s · p(x_i|s)，按行归一化。

        【2026-09-06 B方案修复】原实现逐观测单样本调 score_samples（n_obs×n_states
        次调用）；GMM 修复后可正常评分，为控制训练耗时改为矩阵化批量评分，
        数学语义与原实现逐项等价。
        """
        n_obs = len(observations)
        emission_matrix = np.full((n_obs, self.n_states), 0.1)

        for s in range(self.n_states):
            if s < len(self.emission_models):
                try:
                    emission_matrix[:, s] = np.exp(
                        self.emission_models[s].score_samples(observations)
                    )
                except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug("[静默异常留痕] M-20 L269: %s", _sil_exc)
                    emission_matrix[:, s] = 0.1

        gamma = self.initial_probs[None, :] * emission_matrix
        gamma /= gamma.sum(axis=1, keepdims=True) + 1e-10

        return gamma

    def _m_step(self, observations: np.ndarray, gamma: np.ndarray):
        n_obs = len(observations)

        self.initial_probs = gamma[0].copy()
        self.initial_probs /= self.initial_probs.sum() + 1e-10

        xi = np.zeros((self.n_states, self.n_states))
        for i in range(n_obs - 1):
            xi += np.outer(gamma[i], gamma[i + 1])

        self.transition_matrix = xi / (xi.sum(axis=1, keepdims=True) + 1e-10)

        for s in range(self.n_states):
            if gamma[:, s].sum() > 1:
                weights = gamma[:, s] / (gamma[:, s].sum() + 1e-10)
                try:
                    # 【2026-09-06 B方案修复】新版 sklearn 已移除 fit(sample_weight) 参数，
                    # 原调用每轮抛 TypeError: BaseMixture.fit() got an unexpected keyword
                    # argument 'sample_weight'，被 except 静默吞掉 => GMM 从未被拟合 =>
                    # E-step/predict_proba 全部走 NotFittedError 兜底 0.1 => HMM 输出精确均匀。
                    # 改为按后验权重重采样后拟合（等价加权 MLE，保证 GMM 真正 fitted）。
                    w = weights / weights.sum()
                    rng = np.random.default_rng(42)
                    idx = rng.choice(n_obs, size=n_obs, replace=True, p=w)
                    self.emission_models[s].fit(observations[idx])
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[advanced_sequence.py:_m_step] GMM 加权重采样拟合失败: {e!r}")

    def _compute_log_likelihood(self, observations: np.ndarray, gamma: np.ndarray) -> float:
        """真实 mixture 对数似然: LL = Σ_i log Σ_s π_s·p(x_i|s)

        【2026-09-06 B方案修复】原实现为 gamma[i].sum()/n —— E-step 输出已按行归一化，
        gamma[i].sum() 恒等于 1，故 LL 恒为常数 -n·log(n)，任意两轮 |ΔLL|<1e-6
        必然触发假收敛（实测 n_iterations=2 即停），EM 优化完全失效。
        """
        if len(observations) == 0 or len(gamma) == 0:
            return float("-inf")

        emission_matrix = np.full((len(observations), self.n_states), 0.1)
        for s in range(self.n_states):
            if s < len(self.emission_models):
                try:
                    emission_matrix[:, s] = np.exp(
                        self.emission_models[s].score_samples(observations)
                    )
                except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug("[静默异常留痕] M-20 L322: %s", _sil_exc)
                    emission_matrix[:, s] = 0.1

        mixture_prob = emission_matrix @ gamma.mean(axis=0)
        return float(np.sum(np.log(mixture_prob + 1e-10)))

    def predict_proba(self, last_observations: np.ndarray) -> np.ndarray:
        if not self.fitted or not self.emission_models:
            return np.ones(10) / 10

        last_observations = np.asarray(last_observations).reshape(-1, 1)
        if len(last_observations) == 0:
            last_observations = np.array([[0]])

        alpha = self.initial_probs.copy()

        for obs in last_observations[-3:]:
            new_alpha = np.zeros(self.n_states)
            for s in range(self.n_states):
                try:
                    emission = (
                        np.exp(self.emission_models[s].score_samples(obs.reshape(1, -1))[0])
                        if self.emission_models
                        else 0.1
                    )
                except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug("[静默异常留痕] M-20 L347: %s", _sil_exc)
                    emission = 0.1

                new_alpha[s] = emission * np.sum(
                    alpha.reshape(-1, 1) * self.transition_matrix[:, s]
                )

            alpha = new_alpha / (new_alpha.sum() + 1e-10)

        emission_probs = np.zeros(10)
        for s in range(self.n_states):
            for d in range(10):
                try:
                    emission = (
                        np.exp(self.emission_models[s].score_samples(np.array([[d]]))[0])
                        if self.emission_models
                        else 0.1
                    )
                except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug("[静默异常留痕] M-20 L365: %s", _sil_exc)
                    emission = 0.1
                emission_probs[d] += alpha[s] * emission

        return emission_probs / (emission_probs.sum() + 1e-10)

    def state_posterior(self, last_observations: np.ndarray) -> np.ndarray:
        """返回**隐状态**后验分布（长度 = n_states），供报告层展示当前体制。

        【2026-11-03 新增·接口补齐】
        背景：`predict_proba` 返回的是**下一个观测（数字 0-9）的边缘分布**（10 维），
        并非隐状态后验。原报告层（`analyze_and_send.py`）误以为存在
        `predict_states / get_state_probabilities`，`hasattr` 恒 False ⇒ 五位状态
        恒 unknown(0.0) 且静默无告警。若拿 `predict_proba` 的 argmax 当状态，
        会把「HMM 最看好的数字」标成 cold/hot/transition/mean_reversion，语义错误。
        故此处显式暴露前向算法的 alpha（隐状态后验），与 `predict_proba` 共用同一
        前向递推，但返回语义不同。
        """
        n = int(getattr(self, "n_states", 0) or 0)
        if not self.fitted or not self.emission_models or n <= 0:
            return np.ones(max(n, 1)) / max(n, 1)

        obs = np.asarray(last_observations).reshape(-1, 1)
        if len(obs) == 0:
            obs = np.array([[0]])

        alpha = self.initial_probs.copy()
        for o in obs[-3:]:
            new_alpha = np.zeros(n)
            for s in range(n):
                try:
                    emission = (
                        np.exp(self.emission_models[s].score_samples(o.reshape(1, -1))[0])
                        if self.emission_models
                        else 0.1
                    )
                except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug("[静默异常留痕] state_posterior: %s", _sil_exc)
                    emission = 0.1
                new_alpha[s] = emission * np.sum(
                    alpha.reshape(-1, 1) * self.transition_matrix[:, s]
                )
            alpha = new_alpha / (new_alpha.sum() + 1e-10)
        return alpha

    def get_state_sequence_proba(self, sequence: np.ndarray) -> float:
        if not self.fitted:
            return 0.0

        sequence = np.asarray(sequence).reshape(-1, 1)
        prob = self.initial_probs[0] if len(sequence) > 0 else 1.0

        for i, obs in enumerate(sequence):
            state_probs = np.zeros(self.n_states)
            for s in range(self.n_states):
                try:
                    state_probs[s] = (
                        np.exp(self.emission_models[s].score_samples(obs.reshape(1, -1))[0])
                        if self.emission_models
                        else 0.1
                    )
                except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug("[静默异常留痕] M-20 L387: %s", _sil_exc)
                    state_probs[s] = 0.1

            if i > 0:
                prev_probs = state_probs.copy()
                state_probs = self.transition_matrix.T.dot(prev_probs)

            prob *= np.sum(state_probs) / self.n_states

        return prob

    def score(self, observations: np.ndarray) -> float:
        """计算模型对观测数据的对数似然值

        Args:
            observations: 观测数据

        Returns:
            对数似然值
        """
        observations = np.asarray(observations).reshape(-1, 1)
        if not self.fitted:
            return float("-inf")

        try:
            # 使用前向算法计算对数似然
            gamma = self._e_step(observations)
            return self._compute_log_likelihood(observations, gamma)
        except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[静默异常留痕] M-20 L415: %s", _sil_exc)
            return float("-inf")

    def diagnostics(self) -> dict:
        """返回模型诊断指标摘要"""
        return {
            "n_states": self.n_states,
            "n_mixtures": self.n_mixtures,
            "fitted": self.fitted,
            "log_likelihood": self.log_likelihood,
            "bic": self.bic_value,
            "aic": self.aic_value,
            "converged": self.converged,
            "n_iterations": self.n_iterations,
            "auto_selected": self._n_states_input in ("auto", None),
            "criterion_used": self._criterion,
            "selection_history": self._selection_history,
        }
