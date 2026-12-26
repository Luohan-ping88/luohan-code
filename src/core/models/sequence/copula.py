"""多元 Copula 模型（自 advanced_sequence.py 机械迁出，仅搬运不改逻辑）。"""
import math

import numpy as np
from scipy import stats

from src.core.config import ModelConfig, get_model_config
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

class MultivariateCopula:
    """
    增强型多元Copula模型 - 支持多种Copula类型和自动选择

    支持的Copula类型:
    - gaussian: Gaussian Copula (对称尾部依赖)
    - t: Student-t Copula (厚尾, 对称尾部依赖)
    - clayton: Clayton Copula (强下尾依赖)
    - gumbel: Gumbel Copula (强上尾依赖)

    特性:
    - 自动Copula类型选择 (AIC/BIC准则)
    - 数值稳定性优化 (正则化, 边界处理)
    - 尾部依赖系数计算和评估
    """

    VALID_COPULA_TYPES = ["gaussian", "t", "clayton", "gumbel"]  # 类级可变默认按既有语义保留，待专项重构审查

    def __init__(
        self,
        copula_type: str = "gaussian",
        regularization: float = 1e-6,
        auto_select: bool = False,
        model_config: ModelConfig | None = None,
    ):
        _mc = model_config or get_model_config()
        copula_cfg = _mc.copula_config()

        self.copula_type = (
            copula_type.lower() if copula_type != "gaussian" else copula_cfg.get("type", "gaussian")
        ).lower()
        if self.copula_type not in self.VALID_COPULA_TYPES:
            self.copula_type = "gaussian"
        reg_value = copula_cfg.get("regularization", 1e-6)
        try:
            self.regularization = float(regularization if regularization != 1e-6 else reg_value)
        except (TypeError, ValueError) as _sil_exc:
            logger.debug("[静默异常留痕] M-20 L471: %s", _sil_exc)
            self.regularization = 1e-6
        self.auto_select = (
            auto_select if auto_select is not False else copula_cfg.get("auto_select", False)
        )

        self.correlation_matrix: np.ndarray | None = None
        self.marginals: dict[int, dict] = {}
        self.fitted = False
        self.n_positions = 5

        self._df: float | None = None
        self._theta: float | None = None
        self._copula_params: dict = {}

        self.tail_dependence: dict[str, float] = {}
        self.selection_info: dict = {}

    def _compute_kendall_tau(self, data: np.ndarray) -> np.ndarray:
        """计算Kendall's tau相关矩阵"""
        n_vars = data.shape[1]
        kendall_tau = np.eye(n_vars)

        for i in range(n_vars):
            for j in range(i + 1, n_vars):
                tau, _ = stats.kendalltau(data[:, i], data[:, j])
                if not np.isnan(tau):
                    kendall_tau[i, j] = tau
                    kendall_tau[j, i] = tau

        return kendall_tau

    def _regularize_matrix(self, matrix: np.ndarray) -> np.ndarray:
        """
        正则化相关矩阵确保正定性

        添加对角线扰动并使用特征值分解修正
        """
        reg_matrix = matrix.copy()
        np.fill_diagonal(reg_matrix, 1.0 + self.regularization)

        try:
            eigenvalues, eigenvectors = np.linalg.eigh(reg_matrix)
            eigenvalues = np.maximum(eigenvalues, self.regularization)
            reg_matrix = eigenvectors @ np.diag(eigenvalues) @ eigenvectors.T

            reg_matrix = (reg_matrix + reg_matrix.T) / 2
        except (np.linalg.LinAlgError, ValueError) as e:
            logger.warning(f"[Copula] 矩阵正则化失败: {e}, 使用单位矩阵")
            n = len(matrix)
            reg_matrix = np.eye(n) * 0.1

        clipped = np.clip(reg_matrix, -0.9999, 0.9999)
        # 【O-26 2026-09-28】对角线是合法的相关矩阵主元（1.0+reg > 0.9999），
        # 不得被上限削平：削平后对角线 0.9999 < 1，产出**非合法相关矩阵**，
        # 并给 (R⁻¹−I)_jj（copula 密度的二次项系数 a）引入 +1e-4 伪下限。
        # 只 clip 非对角相关系数（防奇异），对角线恢复正则化后的原值。
        np.fill_diagonal(clipped, np.diag(reg_matrix))
        return clipped

    def _fit_gaussian_copula(self, data: np.ndarray, kendall_tau: np.ndarray):
        """拟合Gaussian Copula"""
        rho = np.sin(np.pi / 2 * kendall_tau)
        self.correlation_matrix = self._regularize_matrix(rho)
        self._copula_params["rho"] = self.correlation_matrix.copy()

    def _fit_t_copula(self, data: np.ndarray, kendall_tau: np.ndarray):
        """拟合Student-t Copula (厚尾分布)"""
        from scipy.optimize import minimize_scalar

        rho = np.sin(np.pi / 2 * kendall_tau)
        self.correlation_matrix = self._regularize_matrix(rho)

        def neg_log_likelihood(df):
            if df <= 2:
                return 1e10
            try:
                u = np.zeros_like(data)
                for i in range(data.shape[1]):
                    u[:, i] = stats.rankdata(data[:, i]) / (len(data) + 1)

                z = stats.norm.ppf(np.clip(u, 1e-6, 1 - 1e-6))
                n, p = z.shape

                log_det = np.log(np.linalg.det(self.correlation_matrix) + 1e-10)
                inv_corr = np.linalg.inv(self.correlation_matrix + self.regularization * np.eye(p))

                mahal = np.sum(z @ inv_corr * z, axis=1)

                ll = (
                    math.lgamma((df + p) / 2)
                    - math.lgamma(df / 2)
                    - (p / 2) * np.log(df * np.pi)
                    - 0.5 * log_det
                    - ((df + p) / 2) * np.log(1 + mahal / df)
                )

                return -np.sum(ll)
            except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug("[静默异常留痕] M-20 L563: %s", _sil_exc)
                return 1e10

        result = minimize_scalar(neg_log_likelihood, bounds=(2.1, 50), method="bounded")
        self._df = max(2.1, result.x)
        self._copula_params["df"] = self._df
        self._copula_params["rho"] = self.correlation_matrix.copy()

    def _fit_clayton_copula(self, data: np.ndarray, kendall_tau: np.ndarray):
        """拟合Clayton Copula (强下尾依赖)"""
        from scipy.optimize import minimize_scalar

        mean_tau = np.mean(kendall_tau[kendall_tau != 1.0]) if np.any(kendall_tau != 1.0) else 0.0

        def neg_log_likelihood(theta):
            if theta <= 0:
                return 1e10
            try:
                u = np.zeros_like(data)
                for i in range(data.shape[1]):
                    u[:, i] = stats.rankdata(data[:, i]) / (len(data) + 1)

                u = np.clip(u, 1e-10, 1 - 1e-10)
                ll = 0.0

                for idx in range(len(u)):
                    u_sum = np.sum(u[idx] ** (-theta))
                    log_c = (
                        -(theta + 1) * np.sum(np.log(u[idx]))
                        - (theta + 1) * np.log(u_sum)
                        - (len(u[idx]) - 1) * np.log(theta)
                    )
                    ll += log_c

                return -ll
            except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug("[静默异常留痕] M-20 L598: %s", _sil_exc)
                return 1e10

        max(0.1, 2 * mean_tau / (1 - mean_tau)) if abs(mean_tau) < 1 else 1.0
        result = minimize_scalar(neg_log_likelihood, bounds=(0.01, 20), method="bounded")

        self._theta = max(0.01, result.x)
        self._copula_params["theta"] = self._theta

        pseudo_rho = np.zeros_like(kendall_tau)
        for i in range(len(kendall_tau)):
            for j in range(len(kendall_tau)):
                if i != j and kendall_tau[i, j] != 1.0:
                    tau_ij = kendall_tau[i, j]
                    theta_ij = max(0.01, 2 * abs(tau_ij) / (1 - abs(tau_ij)))
                    pseudo_rho[i, j] = theta_ij / (theta_ij + 2) * np.sign(tau_ij)

        self.correlation_matrix = self._regularize_matrix(pseudo_rho)

    def _fit_gumbel_copula(self, data: np.ndarray, kendall_tau: np.ndarray):
        """拟合Gumbel Copula (强上尾依赖)"""
        from scipy.optimize import minimize_scalar

        mean_tau = np.mean(kendall_tau[kendall_tau != 1.0]) if np.any(kendall_tau != 1.0) else 0.0

        def neg_log_likelihood(theta):
            if theta < 1:
                return 1e10
            try:
                u = np.zeros_like(data)
                for i in range(data.shape[1]):
                    u[:, i] = stats.rankdata(data[:, i]) / (len(data) + 1)

                u = np.clip(u, 1e-10, 1 - 1e-10)
                ll = 0.0

                for idx in range(len(u)):
                    log_u = np.log(u[idx])
                    sum_log_u_neg = np.sum((-log_u) ** theta)
                    c_val = sum_log_u_neg ** (1 / theta)

                    log_c = (
                        -c_val
                        + (1 / theta - 1) * np.log(sum_log_u_neg)
                        - (len(u[idx]) - 1) * np.log(theta)
                        - np.sum(log_u)
                    )
                    ll += log_c

                return -ll
            except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug("[静默异常留痕] M-20 L648: %s", _sil_exc)
                return 1e10

        max(1.01, 1 / (1 - abs(mean_tau))) if abs(mean_tau) < 0.99 else 2.0
        result = minimize_scalar(neg_log_likelihood, bounds=(1.01, 15), method="bounded")

        self._theta = max(1.01, result.x)
        self._copula_params["theta"] = self._theta

        pseudo_rho = np.zeros_like(kendall_tau)
        for i in range(len(kendall_tau)):
            for j in range(len(kendall_tau)):
                if i != j and kendall_tau[i, j] != 1.0:
                    tau_ij = kendall_tau[i, j]
                    theta_ij = max(1.01, 1 / (1 - abs(tau_ij)))
                    pseudo_rho[i, j] = (theta_ij - 1) / theta_ij * np.sign(tau_ij)

        self.correlation_matrix = self._regularize_matrix(pseudo_rho)

    def fit(self, data: np.ndarray) -> "MultivariateCopula":
        """
        拟合Copula模型到数据

        Args:
            data: 形状为 (n_samples, n_positions) 的数据矩阵
        """
        data = np.asarray(data)
        if len(data.shape) == 1:
            data = data.reshape(-1, 1)

        n_samples, self.n_positions = data.shape

        for i in range(self.n_positions):
            margin_data = data[:, i]
            std_val = float(np.std(margin_data))
            self.marginals[i] = {
                "mean": float(np.mean(margin_data)),
                "std": max(std_val, 1e-8),
                "skewness": float(stats.skew(margin_data)),
                "kurtosis": float(stats.kurtosis(margin_data)),
                "min": float(np.min(margin_data)),
                "max": float(np.max(margin_data)),
            }

        kendall_tau = self._compute_kendall_tau(data)

        if self.copula_type == "auto" or self.auto_select:
            return self.select_best_copula(data)

        fit_methods = {
            "gaussian": self._fit_gaussian_copula,
            "t": self._fit_t_copula,
            "clayton": self._fit_clayton_copula,
            "gumbel": self._fit_gumbel_copula,
        }

        if self.copula_type in fit_methods:
            fit_methods[self.copula_type](data, kendall_tau)

        self.fitted = True
        self._compute_tail_dependence()

        logger.info(
            f"[Copula] {self.copula_type} copula拟合完成, " f"{self.n_positions}维, {n_samples}样本"
        )
        return self

    def select_best_copula(self, data: np.ndarray) -> "MultivariateCopula":
        """
        自动选择最优Copula类型

        使用AIC/BIC准则评估每种Copula类型的拟合质量

        Args:
            data: 训练数据

        Returns:
            最优Copula实例
        """
        data = np.asarray(data)
        results = []

        for copula_type in self.VALID_COPULA_TYPES:
            try:
                temp_copula = MultivariateCopula(
                    copula_type=copula_type, regularization=self.regularization
                )
                temp_copula.fit(data)

                if temp_copula.fitted:
                    aic, bic = self._compute_criteria(temp_copula, data)
                    results.append(
                        {
                            "type": copula_type,
                            "aic": aic,
                            "bic": bic,
                            "fitted": True,
                            "params": temp_copula._copula_params.copy(),
                        }
                    )
                    logger.info(f"[Copula选择] {copula_type}: AIC={aic:.2f}, BIC={bic:.2f}")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[Copula选择] {copula_type} 拟合失败: {e}")
                continue

        if not results:
            logger.warning("[Copula选择] 所有Copula类型均失败，使用Gaussian作为默认")
            self._fit_gaussian_copula(data, self._compute_kendall_tau(data))
            self.fitted = True
            self.selection_info = {"selected_type": "gaussian", "reason": "fallback"}
            return self

        results.sort(key=lambda x: x["bic"])
        best = results[0]

        self.copula_type = best["type"]
        fit_method = {
            "gaussian": self._fit_gaussian_copula,
            "t": self._fit_t_copula,
            "clayton": self._fit_clayton_copula,
            "gumbel": self._fit_gumbel_copula,
        }[best["type"]]
        fit_method(data, self._compute_kendall_tau(data))
        self.fitted = True

        self.selection_info = {
            "selected_type": best["type"],
            "selection_reason": f"最低BIC={best['bic']:.2f}",
            "all_candidates": results,
            "aic_ranking": sorted(results, key=lambda x: x["aic"]),
            "bic_ranking": results,
        }

        self._compute_tail_dependence()

        logger.info(f"[Copula选择] 最优类型: {best['type']} (BIC={best['bic']:.2f})")
        return self

    def _compute_criteria(
        self, copula: "MultivariateCopula", data: np.ndarray
    ) -> tuple[float, float]:
        """计算AIC和BIC准则值"""
        try:
            u = np.zeros_like(data)
            for i in range(data.shape[1]):
                u[:, i] = stats.rankdata(data[:, i]) / (len(data) + 1)
            u = np.clip(u, 1e-10, 1 - 1e-10)

            log_likelihood = self._compute_log_likelihood(copula, u)
            n_samples = len(data)

            if copula.copula_type == "gaussian":
                n_params = self.n_positions * (self.n_positions - 1) / 2
            elif copula.copula_type == "t":
                n_params = self.n_positions * (self.n_positions - 1) / 2 + 1
            elif copula.copula_type in ["clayton", "gumbel"]:
                n_params = 1
            else:
                n_params = self.n_positions

            aic = -2 * log_likelihood + 2 * n_params
            bic = -2 * log_likelihood + n_params * np.log(n_samples)

            return aic, bic
        except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[静默异常留痕] M-20 L812: %s", _sil_exc)
            return float("inf"), float("inf")

    def _compute_log_likelihood(self, copula: "MultivariateCopula", u: np.ndarray) -> float:
        """计算给定均匀数据下的对数似然"""
        try:
            if copula.copula_type == "gaussian":
                z = stats.norm.ppf(u)
                n, p = z.shape
                log_det = np.log(abs(np.linalg.det(copula.correlation_matrix)) + 1e-10)
                inv_corr = np.linalg.inv(
                    copula.correlation_matrix + self.regularization * np.eye(p)
                )
                mahal = np.sum(z @ inv_corr * z, axis=1)
                ll = -0.5 * (n * p * np.log(2 * np.pi) + n * log_det + np.sum(mahal))
                return ll

            elif copula.copula_type == "t":
                z = stats.norm.ppf(u)
                df = copula._df if copula._df else 5
                n, p = z.shape
                log_det = np.log(abs(np.linalg.det(copula.correlation_matrix)) + 1e-10)
                inv_corr = np.linalg.inv(
                    copula.correlation_matrix + self.regularization * np.eye(p)
                )
                mahal = np.sum(z @ inv_corr * z, axis=1)
                ll = np.sum(
                    math.lgamma((df + p) / 2)
                    - math.lgamma(df / 2)
                    - (p / 2) * np.log(df * np.pi)
                    - 0.5 * log_det
                    - ((df + p) / 2) * np.log(1 + mahal / df)
                )
                return ll

            elif copula.copula_type == "clayton":
                theta = copula._theta if copula._theta else 1.0
                ll = 0.0
                for idx in range(len(u)):
                    u_sum = np.sum(u[idx] ** (-theta))
                    log_c = (
                        -(theta + 1) * np.sum(np.log(u[idx]))
                        - (theta + 1) * np.log(u_sum)
                        - (len(u[idx]) - 1) * np.log(theta)
                    )
                    ll += log_c
                return ll

            elif copula.copula_type == "gumbel":
                theta = copula._theta if copula._theta else 2.0
                ll = 0.0
                for idx in range(len(u)):
                    log_u = np.log(u[idx])
                    sum_log_u_neg = np.sum((-log_u) ** theta)
                    c_val = sum_log_u_neg ** (1 / theta)
                    log_c = (
                        -c_val
                        + (1 / theta - 1) * np.log(sum_log_u_neg)
                        - (len(u[idx]) - 1) * np.log(theta)
                        - np.sum(log_u)
                    )
                    ll += log_c
                return ll

            else:
                return -1e10
        except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[静默异常留痕] M-20 L878: %s", _sil_exc)
            return -1e10

    def _compute_tail_dependence(self):
        """
        计算尾部依赖系数

        下尾依赖 (Lower Tail Dependence): 当所有变量同时取极小值的趋势
        上尾依赖 (Upper Tail Dependence): 当所有变量同时取极大值的趋势
        """
        if not self.fitted:
            return

        if self.copula_type == "gaussian":
            self.tail_dependence = {
                "lower": 0.0,
                "upper": 0.0,
                "description": "Gaussian Copula无尾部依赖",
            }
        elif self.copula_type == "t":
            df = self._df if self._df else 5
            lambda_l = lambda_u = 2 * stats.t.sf(
                df
                * np.sqrt(
                    (df + 1)
                    / (
                        df
                        + self.correlation_matrix[0, 1] ** 2 * (df + 1)
                        - self.correlation_matrix[0, 1] ** 2
                    )
                ),
                df=df,
            )
            self.tail_dependence = {
                "lower": round(float(lambda_l), 4),
                "upper": round(float(lambda_u), 4),
                "degrees_of_freedom": round(float(df), 2),
                "description": f"t-Copula具有对称尾部依赖 (λ={lambda_l:.4f})",
            }
        elif self.copula_type == "clayton":
            theta = self._theta if self._theta else 1.0
            lambda_l = 2 ** (-1 / theta)
            self.tail_dependence = {
                "lower": round(float(lambda_l), 4),
                "upper": 0.0,
                "theta": round(float(theta), 4),
                "description": f"Clayton Copula具有强下尾依赖 (λ_L={lambda_l:.4f})",
            }
        elif self.copula_type == "gumbel":
            theta = self._theta if self._theta else 2.0
            lambda_u = 2 - 2 ** (1 / theta)
            self.tail_dependence = {
                "lower": 0.0,
                "upper": round(float(lambda_u), 4),
                "theta": round(float(theta), 4),
                "description": f"Gumbel Copula具有强上尾依赖 (λ_U={lambda_u:.4f})",
            }
        else:
            self.tail_dependence = {"lower": 0.0, "upper": 0.0, "description": "未知Copula类型"}

    def get_tail_dependence_strength(self) -> str:
        """
        评估尾部依赖强度

        Returns:
            描述性字符串
        """
        if not self.tail_dependence:
            return "未计算"

        lower = self.tail_dependence.get("lower", 0)
        upper = self.tail_dependence.get("upper", 0)
        max_dep = max(lower, upper)

        if max_dep >= 0.7:
            return "极强"
        elif max_dep >= 0.5:
            return "强"
        elif max_dep >= 0.3:
            return "中等"
        elif max_dep >= 0.1:
            return "弱"
        else:
            return "极弱/无"

    def simulate(self, n_samples: int) -> np.ndarray:
        """
        从Copula模型生成模拟样本

        Args:
            n_samples: 要生成的样本数量

        Returns:
            形状为 (n_samples, n_positions) 的模拟数据
        """
        if not self.fitted:
            raise ValueError("Copula未拟合")

        try:
            if self.copula_type == "gaussian":
                uniform_samples = self._simulate_gaussian(n_samples)
            elif self.copula_type == "t":
                uniform_samples = self._simulate_t(n_samples)
            elif self.copula_type == "clayton":
                uniform_samples = self._simulate_clayton(n_samples)
            elif self.copula_type == "gumbel":
                uniform_samples = self._simulate_gumbel(n_samples)
            else:
                uniform_samples = np.random.rand(n_samples, self.n_positions)

            uniform_samples = np.clip(uniform_samples, 1e-6, 1 - 1e-6)

            result = np.zeros((n_samples, self.n_positions))
            for i in range(self.n_positions):
                std = self.marginals[i].get("std", 1.0)
                mean = self.marginals[i].get("mean", 0.0)
                result[:, i] = stats.norm.ppf(uniform_samples[:, i]) * std + mean

            return result

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"[Copula] 模拟失败: {e}")
            return np.random.randn(n_samples, self.n_positions)

    def _simulate_gaussian(self, n_samples: int) -> np.ndarray:
        """Gaussian Copula模拟"""
        z = np.random.multivariate_normal(
            mean=np.zeros(self.n_positions), cov=self.correlation_matrix, size=n_samples
        )
        return stats.norm.cdf(z)

    def _simulate_t(self, n_samples: int) -> np.ndarray:
        """Student-t Copula模拟"""
        df = self._df if self._df else 5
        z = np.random.multivariate_normal(
            mean=np.zeros(self.n_positions), cov=self.correlation_matrix, size=n_samples
        )
        chi2 = np.random.chisquare(df, size=n_samples)
        t_samples = z * np.sqrt(df / chi2).reshape(-1, 1)
        return stats.t.cdf(t_samples, df=df)

    def _simulate_clayton(self, n_samples: int) -> np.ndarray:
        """Clayton Copula模拟"""
        theta = self._theta if self._theta else 1.0
        u = np.random.rand(n_samples, self.n_positions)
        v = np.random.gamma(shape=1 / theta, scale=1, size=(n_samples, 1))
        clayton_sim = (u ** (-theta / v) - 1 + 1) ** (-1 / theta)
        return np.clip(clayton_sim, 1e-6, 1 - 1e-6)

    def _simulate_gumbel(self, n_samples: int) -> np.ndarray:
        """Gumbel Copula模拟"""
        theta = self._theta if self._theta else 2.0
        u = np.random.rand(n_samples, self.n_positions)
        v = np.random.gamma(shape=1, scale=1 / theta, size=(n_samples, 1))
        gumbel_sim = np.exp(-((-np.log(u) / v.reshape(-1, 1)) ** (1 / theta)))
        return np.clip(gumbel_sim, 1e-6, 1 - 1e-6)

    def get_joint_probability(self, values: np.ndarray) -> float:
        """计算联合概率密度"""
        if not self.fitted:
            return 1.0

        values = np.asarray(values).reshape(-1, self.n_positions)

        try:
            # 经验(离散均匀)边际：与训练端 rankdata 一致。
            # 修正(2026-08-19)：旧实现用 norm.cdf((d-mean)/std) 把均匀数字当高斯，
            # 注入"中值更可能"的虚假钟形先验(反信息)。彩票每位 0-9 均匀，应取经验 CDF。
            u = np.zeros(self.n_positions)
            for i in range(self.n_positions):
                v = float(values[0, i])
                # 离散均匀经验 CDF：digit d -> (d+0.5)/10
                u[i] = np.clip((v + 0.5) / 10.0, 1e-6, 1 - 1e-6)

            u = np.clip(u, 1e-6, 1 - 1e-6)
            density = self._compute_copula_density(u)

            if np.isnan(density) or density <= 0:
                return 0.1

            return float(np.clip(density, 1e-10, 1e10))
        except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[静默异常留痕] M-20 L1059: %s", _sil_exc)
            return 0.1

    def _compute_copula_density(self, u: np.ndarray) -> float:
        """计算Copula密度函数值"""
        try:
            if self.copula_type == "gaussian":
                z = stats.norm.ppf(u)
                cov = self.correlation_matrix + self.regularization * np.eye(self.n_positions)
                det = np.linalg.det(cov)
                inv_cov = np.linalg.inv(cov)
                mahal = z @ inv_cov @ z
                # 分子：φ_R(z)（MVN 密度）
                num = (1 / np.sqrt((2 * np.pi) ** self.n_positions * abs(det) + 1e-10)) * np.exp(
                    -0.5 * mahal
                )
                # 修正(2026-08-19)：正确 copula 密度 = φ_R(z) / ∏φ(z_i)。
                # 旧实现漏掉分母，返回钟形 φ_R(z)(反信息)。R≈I 时 c(u)≈1(中性)，
                # 真实依赖时 c(u) 偏离 1 反映结构。分母=各维标准正态边际密度之积。
                marg_dens = float(np.prod(stats.norm.pdf(z)))
                if marg_dens <= 0:
                    return 1.0
                return float(np.clip(num / marg_dens, 1e-10, 1e10))

            elif self.copula_type == "t":
                z = stats.norm.ppf(u)
                df = self._df if self._df else 5
                cov = self.correlation_matrix + self.regularization * np.eye(self.n_positions)
                det = np.linalg.det(cov)
                inv_cov = np.linalg.inv(cov)
                mahal = z @ inv_cov @ z
                p = self.n_positions
                density = (
                    math.gamma((df + p) / 2)
                    / (math.gamma(df / 2) * (df * np.pi) ** (p / 2) * np.sqrt(abs(det) + 1e-10))
                ) * (1 + mahal / df) ** (-(df + p) / 2)
                # 修正(2026-08-19)：同 gaussian，除以标准正态边际密度之积 -> 正确 copula 密度≈1
                marg_dens = float(np.prod(stats.norm.pdf(z)))
                if marg_dens <= 0:
                    return 1.0
                return float(np.clip(density / marg_dens, 1e-10, 1e10))

            elif self.copula_type == "clayton":
                theta = self._theta if self._theta else 1.0
                u_prod = np.prod(u)
                u_theta_sum = np.sum(u ** (-theta))
                density = (
                    (theta + 1)
                    * (u_prod ** -(theta + 1))
                    * (u_theta_sum - 1) ** (-(2 * theta + 1) / theta)
                )
                return density

            elif self.copula_type == "gumbel":
                theta = self._theta if self._theta else 2.0
                log_u = np.log(u)
                sum_log_u_neg = np.sum((-log_u) ** theta)
                c = sum_log_u_neg ** (1 / theta)
                density = (
                    c ** (theta - self.n_positions + 1)
                    * np.prod(u ** (-1))
                    * np.prod((-log_u) ** (theta - 1))
                    / (sum_log_u_neg ** ((self.n_positions - 1) / theta))
                )
                return density

            else:
                return 0.1
        except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[静默异常留痕] M-20 L1127: %s", _sil_exc)
            return 0.1

    def get_conditional_probability(
        self, target_position: int, target_value: int, conditioning_values: dict[int, int]
    ) -> float:
        """计算条件概率"""
        if not self.fitted:
            return 0.1

        margin_probs = np.zeros(10)
        for d in range(10):
            test_values = np.zeros(self.n_positions)
            for pos, val in conditioning_values.items():
                if 0 <= pos < self.n_positions:
                    test_values[pos] = val
            test_values[target_position] = d

            prob = self.get_joint_probability(test_values.reshape(1, -1))
            margin_probs[d] = prob

        return float(margin_probs[target_value] / (margin_probs.sum() + 1e-10))

    def diagnostics(self) -> dict:
        """返回模型诊断信息"""
        return {
            "copula_type": self.copula_type,
            "n_dimensions": self.n_positions,
            "fitted": self.fitted,
            "parameters": self._copula_params,
            "tail_dependence": self.tail_dependence,
            "tail_strength": self.get_tail_dependence_strength(),
            "selection_info": self.selection_info,
            "correlation_matrix_shape": (
                self.correlation_matrix.shape if self.correlation_matrix is not None else None
            ),
            "regularization_used": self.regularization,
        }
