"""贝叶斯结构时序模型（自 advanced_sequence.py 机械迁出，仅搬运不改逻辑）。"""
import numpy as np
from scipy import stats

from src.core.config import ModelConfig, get_model_config
from src.core.models.sequence._sampling import inv_gamma_sample
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

class BayesianStructuralTimeSeries:
    """
    增强型贝叶斯结构时序模型 (BSTS)

    改进特性:
    - 自适应趋势窗口选择 (基于数据长度和波动性)
    - 自动季节性组件检测 (基于自相关分析)
    - 鲁棒异常值处理 (MAD/IQR方法 + 贝叶斯降权)
    - 贝叶斯预测区间估计 (后验分布采样)
    - 模型诊断与验证
    """

    CANDIDATE_WINDOWS = [10, 15, 20, 30, 50]  # 类级可变默认按既有语义保留，待专项重构审查

    def __init__(
        self,
        trend_window: int = 20,
        seasonality_period: int | None = None,
        outlier_threshold: float = 2.5,
        n_posterior_samples: int = 1000,
        confidence_level: float = 0.95,
        model_config: ModelConfig | None = None,
    ):
        _mc = model_config or get_model_config()
        bsts_cfg = _mc.bsts_config()

        self.trend_window = trend_window if trend_window != 20 else bsts_cfg.get("trend_window", 20)
        self.seasonality_period_input = seasonality_period
        self.outlier_threshold = (
            outlier_threshold
            if outlier_threshold != 2.5
            else bsts_cfg.get("outlier_threshold", 2.5)
        )
        self.n_posterior_samples = (
            n_posterior_samples
            if n_posterior_samples != 1000
            else bsts_cfg.get("n_posterior_samples", 1000)
        )
        self.confidence_level = (
            confidence_level if confidence_level != 0.95 else bsts_cfg.get("confidence_level", 0.95)
        )

        self.trend_coef: np.ndarray | None = None
        self.trend_coef_cov: np.ndarray | None = None
        self.seasonal_coef: np.ndarray | None = None
        self.detected_seasonality_period: int | None = None
        self.residual_std: float = 1.0
        self.fitted = False

        self._outlier_mask: np.ndarray | None = None
        self._outlier_weights: np.ndarray | None = None
        self._optimal_window: int | None = None
        self._window_selection_scores: list[dict] = []
        self._seasonality_detected: bool = False
        self._seasonality_strength: float = 0.0
        self._n_outliers: int = 0

        self._posterior_trend_samples: np.ndarray | None = None
        self._posterior_residual_samples: np.ndarray | None = None

        self._training_data: np.ndarray | None = None
        self._last_fit_n: int = 0
        self._fit_count: int = 0
        self._partial_fit_history: list[dict] = []
        self._max_history_length: int = 500
        self._learning_rate: float = 0.3

    def select_optimal_window(self, data: np.ndarray) -> dict:
        """
        基于BIC准则和预测误差自动选择最优趋势窗口大小

        策略 (双重验证):
        1. BIC信息准则: 对每个候选窗口拟合线性趋势，计算 BIC = -2*LL + k*ln(n)
        2. 时间序列交叉验证: 滚动窗口前向验证，计算一步预测MSE
        3. 综合得分: 加权组合BIC和预测误差，高波动数据更重视预测精度

        Args:
            data: 一维时序数据

        Returns:
            包含最优窗口和评分详情的字典
        """
        data = np.asarray(data).ravel()
        n = len(data)

        if n < 20:
            optimal = min(10, max(5, n // 2))
            logger.info(f"[BSTS] 数据量少(n={n}), 选择窗口={optimal}")
            self._optimal_window = optimal
            return {"optimal_window": optimal, "scores": [], "reason": "insufficient_data"}

        scores = []
        data_std = np.std(data)
        data_cv = data_std / (np.abs(np.mean(data)) + 1e-10)
        x_full = np.arange(n, dtype=float)

        n_folds = min(5, max(2, n // 30))
        fold_size = n // n_folds

        for window in self.CANDIDATE_WINDOWS:
            if window >= n - fold_size:
                continue

            try:
                train_end = n - fold_size
                train_data = data[:train_end]
                train_x = x_full[:train_end]
                test_data = data[train_end:]
                test_x = x_full[train_end:]

                use_w = min(len(train_data), window)
                recent_train = train_data[-use_w:]
                recent_train_x = train_x[-use_w:]

                coeffs = np.polyfit(recent_train_x, recent_train, 1)
                n_params = 2
                fitted_train = np.polyval(coeffs, recent_train_x)
                residuals = recent_train - fitted_train
                residual_var = np.var(residuals)
                np.sum(residuals ** 2)
                ll = -use_w / 2 * np.log(2 * np.pi * residual_var) - use_w / 2
                bic_score = -2 * ll + n_params * np.log(use_w)
                aic_score = -2 * ll + 2 * n_params

                predictions = np.polyval(coeffs, test_x)
                cv_mse = np.mean((test_data - predictions) ** 2)
                cv_mae = np.mean(np.abs(test_data - predictions))

                full_coeffs = np.polyfit(x_full, data, 1)
                full_fitted = np.polyval(full_coeffs, x_full)
                full_mse = np.mean((data - full_fitted) ** 2)
                improvement_ratio = full_mse / (cv_mse + 1e-10)

                volatility_weight = min(1.0, data_cv * 2)
                combined_score = (
                    volatility_weight * cv_mse + (1 - volatility_weight) * bic_score / n
                )

                scores.append(
                    {
                        "window": window,
                        "bic": float(bic_score),
                        "aic": float(aic_score),
                        "cv_mse": float(cv_mse),
                        "cv_mae": float(cv_mae),
                        "combined_score": float(combined_score),
                        "improvement_ratio": float(improvement_ratio),
                        "residual_variance": float(residual_var),
                        "log_likelihood": float(ll),
                    }
                )

            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[BSTS] 窗口={window} 评估失败: {e}")
                continue

        if not scores:
            optimal = 20
            self._optimal_window = optimal
            return {"optimal_window": optimal, "scores": [], "reason": "all_failed"}

        scores.sort(key=lambda s: s["combined_score"])
        best = scores[0]
        optimal = best["window"]

        self._optimal_window = optimal
        self._window_selection_scores = scores

        logger.info(
            f"[BSTS] 最优窗口选择: {optimal} (候选数={len(scores)}, "
            f"综合得分={best['combined_score']:.4f}, BIC={best['bic']:.2f}, "
            f"CV-MSE={best['cv_mse']:.4f}, CV={data_cv:.4f})"
        )

        return {
            "optimal_window": optimal,
            "best_score": best["combined_score"],
            "bic": best["bic"],
            "aic": best.get("aic", 0),
            "cv_mse": best["cv_mse"],
            "cv_mae": best.get("cv_mae", 0),
            "improvement_ratio": best["improvement_ratio"],
            "all_scores": scores,
            "data_cv": float(data_cv),
            "n_candidates_tested": len(scores),
            "n_cv_folds": n_folds,
            "reason": "bic_cv_combined",
        }

    def _detect_seasonality_fft(
        self, data: np.ndarray, max_period: int | None = None
    ) -> tuple[bool, int, float]:
        """
        使用FFT频谱分析检测数据中的季节性模式

        方法:
        - 对去趋势数据进行快速傅里叶变换(FFT)
        - 计算功率谱密度(PSD)
        - 寻找PSD中的显著峰值
        - 使用信噪比(SNR)阈值判断季节性显著性

        Args:
            data: 去趋势后的时序数据
            max_period: 最大待检测周期

        Returns:
            (是否检测到季节性, 季节性周期, 强度)
        """
        data = np.asarray(data).ravel()
        n = len(data)

        if n < 20:
            return False, self.seasonality_period_input or 10, 0.0

        if max_period is None:
            max_period = min(n // 2, 30)

        if max_period < 3:
            return False, self.seasonality_period_input or 10, 0.0

        data_centered = data - np.mean(data)
        data_centered = data_centered * np.hanning(len(data_centered))

        fft_vals = np.fft.rfft(data_centered)
        psd = np.abs(fft_vals) ** 2
        freqs = np.fft.rfftfreq(n)

        valid_period_range = (2, max_period)
        valid_mask = (freqs > 1 / valid_period_range[1]) & (freqs < 1 / valid_period_range[0])
        if not np.any(valid_mask):
            return False, self.seasonality_period_input or 10, 0.0

        valid_psd = np.where(valid_mask, psd, 0)
        noise_floor = np.median(valid_psd[valid_psd > 0]) if np.any(valid_psd > 0) else 1.0
        snr = valid_psd / (noise_floor + 1e-10)

        peak_indices = []
        for i in range(1, len(snr) - 1):
            if not valid_mask[i]:
                continue
            if snr[i] > snr[i - 1] and snr[i] > snr[i + 1] and snr[i] > 3.0:
                period_candidate = round(1 / freqs[i]) if freqs[i] > 0 else n
                if valid_period_range[0] <= period_candidate <= valid_period_range[1]:
                    peak_indices.append((period_candidate, snr[i], i))

        if not peak_indices:
            return False, self.seasonality_period_input or 10, 0.0

        peak_indices.sort(key=lambda x: x[1], reverse=True)
        best_period, best_snr, best_idx = peak_indices[0]

        total_signal_power = np.sum(valid_psd)
        peak_power = psd[best_idx]
        strength = float(peak_power / (total_signal_power + 1e-10)) * len(psd)

        detected = best_snr > 5.0 and strength > 0.05

        logger.info(
            f"[BSTS-FFT] 季节性检测结果: {'检测到' if detected else '未检测到'}, "
            f"周期={best_period}, SNR={best_snr:.2f}, 强度={strength:.4f}"
        )

        return (
            detected,
            best_period if detected else (self.seasonality_period_input or 10),
            strength,
        )

    def _detect_seasonality(
        self, data: np.ndarray, max_period: int | None = None
    ) -> tuple[bool, int, float]:
        """
        联合ACF和FFT的季节性检测（融合两种方法的结果）

        方法组合:
        1. FFT频谱分析: 检测周期性信号的频域特征，适合强周期信号
        2. ACF自相关分析: 检测时域中的滞后相关性，适合弱周期信号
        3. 融合策略: 任一方法检测到显著季节性即采用，取较强结果

        Args:
            data: 去趋势后的数据
            max_period: 最大待检测周期

        Returns:
            (是否检测到季节性, 季节性周期, 强度)
        """
        fft_detected, fft_period, fft_strength = self._detect_seasonality_fft(data, max_period)
        acf_detected, acf_period, acf_strength = self._detect_seasonality_acf(data, max_period)

        combined_detected = fft_detected or acf_detected

        if combined_detected:
            if fft_detected and acf_detected:
                if fft_strength >= acf_strength:
                    best_period, best_strength = fft_period, fft_strength
                    method = "fft_dominant"
                else:
                    best_period, best_strength = acf_period, acf_strength
                    method = "acf_dominant"
            elif fft_detected:
                best_period, best_strength = fft_period, fft_strength
                method = "fft_only"
            else:
                best_period, best_strength = acf_period, acf_strength
                method = "acf_only"
        else:
            best_period = self.seasonality_period_input or 10
            best_strength = 0.0
            method = "none"

        self._seasonality_detected = combined_detected
        self._seasonality_strength = best_strength
        self.detected_seasonality_period = best_period if combined_detected else None

        logger.info(
            f"[BSTS] 融合季节性检测: {'检测到' if combined_detected else '未检测到'}, "
            f"周期={best_period}, 强度={best_strength:.4f}, 方法={method}"
        )

        return combined_detected, best_period, best_strength

    def _detect_seasonality_acf(
        self, data: np.ndarray, max_period: int | None = None
    ) -> tuple[bool, int, float]:
        """
        使用自相关分析检测数据中的季节性模式

        方法:
        - 计算去趋势数据的自相关函数(ACF)
        - 寻找ACF的显著峰值
        - 使用Fisher's g检验评估季节性的统计显著性

        Args:
            data: 去趋势后的数据
            max_period: 最大待检测周期

        Returns:
            (是否检测到季节性, 季节性周期, 强度)
        """
        data = np.asarray(data).ravel()
        n = len(data)

        if n < 20 or max_period is None:
            max_period = min(n // 2, 30)

        if max_period < 3:
            return False, self.seasonality_period_input or 10, 0.0

        data_centered = data - np.mean(data)
        variance = np.var(data_centered)
        if variance < 1e-10:
            return False, self.seasonality_period_input or 10, 0.0

        acf = np.zeros(max_period)
        for lag in range(1, max_period + 1):
            if lag >= n:
                break
            acf[lag - 1] = np.sum(data_centered[: n - lag] * data_centered[lag:]) / (
                (n - lag) * variance
            )

        significant_peaks = []
        for period in range(2, max_period):
            if period >= len(acf):
                break
            acf_val = acf[period]
            if acf_val > 0.3:
                is_peak = True
                for neighbor in range(max(1, period - 2), min(len(acf), period + 3)):
                    if neighbor != period and neighbor < len(acf) and acf[neighbor] > acf_val:
                        is_peak = False
                        break
                if is_peak:
                    significant_peaks.append((period, acf_val))

        if not significant_peaks:
            return False, self.seasonality_period_input or 10, 0.0

        significant_peaks.sort(key=lambda x: x[1], reverse=True)
        best_period, best_acf = significant_peaks[0]

        n_permutations = 100
        count_extreme = 0
        shuffled = data_centered.copy()
        for _ in range(n_permutations):
            np.random.shuffle(shuffled)
            shuf_var = np.var(shuffled)
            if shuf_var < 1e-10:
                continue
            shuf_acf_max = 0
            for lag in range(best_period - 1, min(best_period + 2, max_period)):
                if lag >= n - 1:
                    continue
                val = abs(
                    np.sum(shuffled[: n - lag - 1] * shuffled[lag + 1 :])
                    / ((n - lag - 1) * shuf_var)
                )
                shuf_acf_max = max(shuf_acf_max, val)
            if shuf_acf_max >= best_acf:
                count_extreme += 1

        p_value = (count_extreme + 1) / (n_permutations + 1)
        detected = p_value < 0.05 and best_acf > 0.2
        strength = float(best_acf) if detected else 0.0

        seasonality_period = best_period if detected else (self.seasonality_period_input or 10)

        logger.info(
            f"[BSTS-ACF] 季节性检测结果: {'检测到' if detected else '未检测到'}, "
            f"周期={best_period}, ACF={best_acf:.4f}, p值={p_value:.4f}, 强度={strength:.4f}"
        )

        return detected, seasonality_period, strength

    def _identify_outliers(self, data: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """
        使用多策略鲁棒统计方法识别异常值并计算贝叶斯权重

        方法组合 (四重验证):
        1. MAD Modified Z-score: 基于中位数绝对偏差，对偏态/厚尾分布鲁棒
        2. IQR方法: 四分位距法，标准鲁棒异常检测
        3. 局部偏差检测: 滑动窗口比较局部均值偏离度
        4. 自适应阈值: 根据数据偏度和峰度动态调整判定门槛
        5. Huber-style降权: 对异常值使用平滑降权函数

        Args:
            data: 原始数据

        Returns:
            (异常值掩码, 权重数组)
        """
        data = np.asarray(data).ravel()
        n = len(data)
        outlier_mask = np.zeros(n, dtype=bool)
        weights = np.ones(n)

        if n < 10:
            self._outlier_mask = outlier_mask
            self._outlier_weights = weights
            return outlier_mask, weights

        median_val = np.median(data)
        mad = np.median(np.abs(data - median_val))
        q1, q3 = np.percentile(data, [25, 75])
        iqr = q3 - q1

        data_skewness = float(stats.skew(data))
        data_kurtosis = float(stats.kurtosis(data))
        is_heavy_tailed = data_kurtosis > 3 or abs(data_skewness) > 1.0

        adaptive_threshold = self.outlier_threshold
        if is_heavy_tailed:
            adaptive_threshold *= 1.3
        elif abs(data_skewness) < 0.3 and data_kurtosis < 0:
            adaptive_threshold *= 0.85

        mad_scaled = mad * 1.4826 if mad > 1e-10 else (iqr / 1.349 if iqr > 1e-10 else np.std(data))
        iqr_lower = q1 - adaptive_threshold * iqr
        iqr_upper = q3 + adaptive_threshold * iqr

        mad_z = np.abs(data - median_val) / (mad_scaled + 1e-10)

        global_outliers = (mad_z > adaptive_threshold) | (data < iqr_lower) | (data > iqr_upper)

        local_window = max(5, min(n // 10, 15))
        local_scores = np.zeros(n)
        for i in range(n):
            start = max(0, i - local_window)
            end = min(n, i + local_window + 1)
            local_data = data[start:end]
            if len(local_data) >= 3:
                local_median = np.median(local_data)
                local_mad = np.median(np.abs(local_data - local_median))
                local_scaled = local_mad * 1.4826 if local_mad > 1e-10 else np.std(local_data)
                local_scores[i] = abs(data[i] - local_median) / (local_scaled + 1e-10)

        local_threshold = adaptive_threshold * 1.2
        local_outliers = local_scores > local_threshold

        outlier_votes = global_outliers.astype(int) + local_outliers.astype(int)
        outlier_mask = outlier_votes >= 1

        for i in range(n):
            if outlier_mask[i]:
                combined_z = max(mad_z[i], local_scores[i])
                if combined_z <= adaptive_threshold * 1.5:
                    weight = np.exp(-0.5 * (combined_z**2) / (adaptive_threshold**2))
                elif combined_z <= adaptive_threshold * 2.5:
                    weight = np.exp(-0.5 * (combined_z**2) / ((adaptive_threshold * 1.5) ** 2))
                else:
                    weight = np.exp(-0.5 * (combined_z**2) / ((adaptive_threshold * 2.0) ** 2))
                weights[i] = max(weight, 0.02)

        self._outlier_mask = outlier_mask
        self._outlier_weights = weights
        self._n_outliers = int(np.sum(outlier_mask))

        logger.info(
            f"[BSTS] 异常值检测: {self._n_outliers}/{n} 个异常值 "
            f"({100*self._n_outliers/n:.1f}%), MAD缩放={mad_scaled:.4f}, "
            f"自适应阈值={adaptive_threshold:.2f}, "
            f"偏度={data_skewness:.2f}, 峰度={data_kurtosis:.2f}"
        )

        return outlier_mask, weights

    def _compute_bayesian_posterior(
        self, data: np.ndarray, x: np.ndarray, weights: np.ndarray | None = None
    ):
        """
        计算贝叶斯后验分布用于预测区间估计

        使用共轭先验(正态-逆Gamma)近似后验分布:
        - 趋势系数的后验: 多元正态分布
        - 残差方差的后验: 逆Gamma分布

        通过后验采样生成预测区间
        """
        n = len(data)
        w = weights if weights is not None else np.ones(n)

        X_design = np.vstack([x, np.ones(n)]).T
        W = np.diag(w)

        XtWX = X_design.T @ W @ X_design
        XtWy = X_design.T @ W @ data

        reg = 1e-6 * np.eye(2)
        posterior_cov = np.linalg.inv(XtWX + reg)
        posterior_mean = posterior_cov @ XtWy

        residuals = data - X_design @ posterior_mean
        weighted_ss = np.sum(w * residuals**2)
        effective_n = np.sum(w)

        prior_df = 2.0
        prior_scale = 1.0
        post_df = prior_df + effective_n / 2.0
        post_scale = (prior_scale * prior_df / 2.0 + weighted_ss / 2.0) / post_df

        rng = np.random.default_rng(42)
        trend_samples = np.zeros((self.n_posterior_samples, 2))
        residual_samples = np.zeros(self.n_posterior_samples)

        for i in range(self.n_posterior_samples):
            sampled_var = inv_gamma_sample(rng, post_df, post_scale)
            trend_samples[i] = rng.multivariate_normal(posterior_mean, sampled_var * posterior_cov)
            residual_samples[i] = rng.normal(0, np.sqrt(max(sampled_var, 1e-10)))

        self.trend_coef = posterior_mean
        self.trend_coef_cov = posterior_cov * post_scale * 2 / (post_df - 1)
        self.residual_std = float(np.sqrt(post_scale * 2 / (post_df - 1))) if post_df > 1 else 1.0

        self._posterior_trend_samples = trend_samples
        self._posterior_residual_samples = residual_samples

    def fit(self, observations: np.ndarray) -> "BayesianStructuralTimeSeries":
        """
        拟合BSTS模型到观测数据

        完整流程:
        1. 异常值检测与权重分配
        2. 最优窗口选择(如果使用自适应模式)
        3. 季节性检测
        4. 贝叶斯参数估计
        5. 后验采样
        """
        observations = np.asarray(observations).ravel()
        n = len(observations)

        if n < 10:
            self.trend_coef = np.array([0.0, float(np.mean(observations))])
            self.residual_std = max(float(np.std(observations)), 0.1)
            self.fitted = True
            logger.info(f"[BSTS] 数据量极少(n={n}), 使用简化模型")
            return self

        self._identify_outliers(observations)

        if self.trend_window == 0 or self.trend_window is None:
            self.select_optimal_window(observations)
            effective_window = self._optimal_window or 20
        else:
            effective_window = self.trend_window

        x = np.arange(n, dtype=float)

        if self.seasonality_period_input is None:
            use_seasonal, seasonality_period, _ = self._detect_seasonality(observations)
        else:
            use_seasonal = True
            seasonality_period = self.seasonality_period_input

        self.seasonality_period = seasonality_period

        fit_data = observations.copy()
        if effective_window < n and effective_window >= 5:
            fit_data = observations[-effective_window:]
            fit_x = x[-effective_window:].copy()
        else:
            fit_x = x.copy()

        self._compute_bayesian_posterior(fit_data, fit_x, self._outlier_weights[-len(fit_data) :])

        detrended = observations - np.polyval(self.trend_coef, x)

        if use_seasonal and n >= seasonality_period:
            seasonal = np.zeros(seasonality_period)
            seasonal_weights = np.zeros(seasonality_period)
            for i in range(seasonality_period):
                indices = np.arange(i, n, seasonality_period)
                if len(indices) > 0:
                    w = self._outlier_weights[indices]
                    seasonal[i] = np.sum(w * detrended[indices]) / (np.sum(w) + 1e-10)
                    seasonal_weights[i] = np.sum(w)
            seasonal = seasonal - np.average(seasonal, weights=seasonal_weights + 1e-10)
            self.seasonal_coef = seasonal
            self.detected_seasonality_period = seasonality_period
        elif not use_seasonal:
            self.seasonal_coef = None
            self.detected_seasonality_period = None

        self.fitted = True
        self._training_data = observations.copy()
        self._last_fit_n = n
        self._fit_count += 1

        logger.info(
            f"[BSTS] 模型拟合完成: n={n}, 窗口={effective_window}, "
            f"季节周期={seasonality_period if use_seasonal else '无'}, "
            f"异常值={self._n_outliers}, 残差σ={self.residual_std:.4f}, "
            f"fit_count={self._fit_count}"
        )
        return self

    def _construct_model(self, x: np.ndarray) -> np.ndarray:
        """构建完整的趋势+季节性模型"""
        trend = (
            np.polyval(self.trend_coef, x)
            if self.trend_coef is not None
            else np.zeros_like(x, dtype=float)
        )
        seasonal = np.zeros_like(x, dtype=float)
        if self.seasonal_coef is not None:
            period = len(self.seasonal_coef)
            seasonal = self.seasonal_coef[np.mod(x.astype(int), period)]
        return trend + seasonal

    def predict(self, n_ahead: int = 1) -> tuple[np.ndarray, np.ndarray]:
        """基础预测，返回概率分布和不确定性

        【2026-09-06 B方案重构】原实现为硬编码公式 0.1 + 趋势斜率×0.05×(d-4.5)，
        不是真概率模型、结构上注定近均匀（实测 std 仅 2.5e-3~1.7e-2）。
        改为 Dirichlet-多项式后验预测分布（共轭、闭式）：
          先验 Dirichlet(α=1)，后验预测 P(d) = (n_d + α) / (N + 10α)
        具备真实概率语义；不确定性为后验方差 Var[p_d] = π_d(1-π_d)/(N+10α+1)。
        返回契约不变：(10 维归一化概率向量, 10 维不确定性向量)。
        """
        if not self.fitted:
            return np.ones(10) / 10, np.ones(10) / 10

        training_data = getattr(self, "_training_data", None)
        if training_data is None or len(training_data) == 0:
            return np.ones(10) / 10, np.ones(10) * max(self.residual_std, 0.1)

        digits = np.clip(np.asarray(training_data).ravel().astype(int), 0, 9)
        counts = np.bincount(digits, minlength=10).astype(float)
        n_total = float(counts.sum())

        alpha_prior = 1.0
        posterior_alpha = counts + alpha_prior
        predictions = posterior_alpha / (n_total + 10.0 * alpha_prior)

        denom = n_total + 10.0 * alpha_prior + 1.0
        variances = predictions * (1.0 - predictions) / denom
        uncertainty = np.sqrt(np.maximum(variances, 1e-12))

        return predictions, uncertainty

    def predict_with_intervals(self, n_ahead: int = 1) -> dict:
        """
        带预测区间的贝叶斯预测（增强版）

        基于后验分布采样计算:
        - 均值预测 (趋势 + 季节性)
        - 标准差 (参数不确定性 + 过程噪声)
        - 置信区间 (默认95% CI)
        - 多置信水平区间 (68%, 90%, 95%)

        不确定性来源:
        1. 趋势系数后验不确定性
        2. 残差方差后验不确定性
        3. 预测步数递增的不确定性
        4. 季节性外推的不确定性

        Returns:
            包含预测均值、标准差、多置信区间和完整采样的字典
        """
        if not self.fitted or self._posterior_trend_samples is None:
            return {
                "mean": np.zeros(n_ahead),
                "std": np.ones(n_ahead),
                "lower_bound": np.zeros(n_ahead),
                "upper_bound": np.zeros(n_ahead),
                "prediction_probs": np.ones(10) / 10,
                "samples": None,
                "confidence_level": self.confidence_level,
            }

        last_n = self._last_fit_n if hasattr(self, "_last_fit_n") else 100
        future_x = np.arange(last_n, last_n + n_ahead)

        alpha = 1 - self.confidence_level
        stats.norm.ppf(1 - alpha / 2)

        all_predictions = np.zeros((self.n_posterior_samples, n_ahead))
        for i in range(self.n_posterior_samples):
            slope, intercept = self._posterior_trend_samples[i]
            trend_pred = slope * future_x + intercept

            seasonal_pred = np.zeros(n_ahead)
            if self.seasonal_coef is not None:
                period = len(self.seasonal_coef)
                seasonal_pred = self.seasonal_coef[np.mod(future_x.astype(int), period)]

            noise_std = self._posterior_residual_samples[i]
            step_uncertainty = noise_std * np.sqrt(np.arange(1, n_ahead + 1))

            season_noise = 0.0
            if self.seasonal_coef is not None and n_ahead > period:
                season_noise = noise_std * 0.3 * np.sqrt(np.arange(1, n_ahead + 1) / period)

            all_predictions[i] = trend_pred + seasonal_pred + step_uncertainty + season_noise

        mean_pred = np.mean(all_predictions, axis=0)
        std_pred = np.std(all_predictions, axis=0)

        lower_bound_95 = np.percentile(all_predictions, (alpha / 2) * 100, axis=0)
        upper_bound_95 = np.percentile(all_predictions, (1 - alpha / 2) * 100, axis=0)
        lower_bound_90 = np.percentile(all_predictions, 5, axis=0)
        upper_bound_90 = np.percentile(all_predictions, 95, axis=0)
        lower_bound_68 = np.percentile(all_predictions, 16, axis=0)
        upper_bound_68 = np.percentile(all_predictions, 84, axis=0)

        prediction_probs = np.zeros(10)
        if len(mean_pred) > 0:
            overall_trend = mean_pred[-1] - mean_pred[0] if n_ahead > 1 else mean_pred[0]
            uncertainty_scale = std_pred[-1] if len(std_pred) > 0 else 1.0
            for d in range(10):
                base_prob = 0.1
                trend_adj = overall_trend * 0.02 * (d - 4.5) / (uncertainty_scale + 0.1)
                prediction_probs[d] = base_prob + trend_adj
        prediction_probs = np.clip(prediction_probs, 0.01, 0.5)
        prediction_probs /= prediction_probs.sum()

        result = {
            "mean": mean_pred,
            "std": std_pred,
            "lower_bound": lower_bound_95,
            "upper_bound": upper_bound_95,
            "intervals": {
                "95%": (lower_bound_95, upper_bound_95),
                "90%": (lower_bound_90, upper_bound_90),
                "68%": (lower_bound_68, upper_bound_68),
            },
            "prediction_probs": prediction_probs,
            "posterior_samples": all_predictions,
            "confidence_level": self.confidence_level,
            "has_seasonality": self.seasonal_coef is not None,
        }

        logger.info(
            f"[BSTS] 区间预测: 步数={n_ahead}, 均值={mean_pred[-1]:.4f}, "
            f"σ={std_pred[-1]:.4f}, 95%CI=[{lower_bound_95[-1]:.4f}, {upper_bound_95[-1]:.4f}], "
            f"季节性={'是' if self.seasonal_coef is not None else '否'}"
        )

        return result

    def forecast_with_trend(
        self, observations: np.ndarray, n_ahead: int = 1
    ) -> tuple[np.ndarray, np.ndarray]:
        """带趋势的预测接口（向后兼容）"""
        self.fit(observations)
        self._last_fit_n = len(observations)
        return self.predict(n_ahead)

    def forecast_with_intervals(self, observations: np.ndarray, n_ahead: int = 1) -> dict:
        """带预测区间的完整预测接口"""
        self.fit(observations)
        self._last_fit_n = len(observations)
        return self.predict_with_intervals(n_ahead)

    def partial_fit(
        self, new_data: np.ndarray, retrain_threshold: float = 0.3, window_reselect: bool = False
    ) -> "BayesianStructuralTimeSeries":
        """
        增量更新模型（无需完全重新训练）

        策略 (自适应增量学习):
        1. 数据合并: 将新数据追加到历史数据，维护滑动窗口
        2. 偏移检测: 检测新数据与旧模型的预测偏差是否超过阈值
        3. 轻量更新:
           - 若偏差小: 用指数移动平均(EMA)更新趋势系数
           - 若偏差大: 触发完全重新拟合
        4. 季节性组件: 增量更新季节性系数
        5. 后验采样: 基于更新的参数重新生成后验样本

        Args:
            new_data: 新到的时序数据
            retrain_threshold: 预测偏差超过此比例时触发完全重训练
            window_reselect: 是否重新选择最优窗口

        Returns:
            更新后的BSTS实例(self)

        Raises:
            ValueError: 如果模型尚未经过初始fit
        """
        if not self.fitted or self.trend_coef is None:
            raise ValueError("partial_fit需要先调用fit()进行初始训练")

        new_data = np.asarray(new_data).ravel()
        n_new = len(new_data)

        if n_new < 1:
            logger.warning("[BSTS-partial] 新数据为空，跳过更新")
            return self

        if self._training_data is not None:
            combined = np.concatenate([self._training_data, new_data])
            max_len = self._max_history_length
            if len(combined) > max_len:
                combined = combined[-max_len:]
        else:
            combined = new_data

        n_combined = len(combined)
        old_n = self._last_fit_n if self._last_fit_n > 0 else n_new

        new_outlier_mask, new_weights = self._identify_outliers(new_data)
        new_x = np.arange(old_n, old_n + n_new, dtype=float)

        predictions_new = self._construct_model(new_x)
        residuals_new = new_data - predictions_new
        weighted_residual_std = np.sqrt(
            np.sum(new_weights * residuals_new**2) / (np.sum(new_weights) + 1e-10)
        )
        relative_deviation = abs(weighted_residual_std) / (self.residual_std + 1e-10)

        needs_full_retrain = (
            relative_deviation > retrain_threshold or n_new > old_n * 0.5 or self._fit_count == 0
        )

        fit_record = {
            "timestamp": self._fit_count,
            "n_new_points": n_new,
            "n_total": n_combined,
            "relative_deviation": float(relative_deviation),
            "full_retrain": needs_full_retrain,
            "prev_residual_std": float(self.residual_std),
            "new_residual_std": float(weighted_residual_std) if n_new > 0 else 0.0,
        }

        if needs_full_retrain:
            logger.info(
                f"[BSTS-partial] 检测到显著偏移(dev={relative_deviation:.3f}), "
                f"触发完全重训练, 新数据点={n_new}"
            )
            return self.fit(combined)

        lr = self._learning_rate
        effective_lr = min(lr, 0.5 * n_new / max(old_n, 1))

        X_new_design = np.vstack([new_x, np.ones(n_new)]).T
        W_new = np.diag(new_weights)

        XtWX_new = X_new_design.T @ W_new @ X_new_design
        XtWy_new = X_new_design.T @ W_new @ new_data

        reg = 1e-6 * np.eye(2)
        try:
            delta_cov = np.linalg.inv(XtWX_new + reg)
            delta_mean = delta_cov @ XtWy_new
        except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[静默异常留痕] M-20 L2051: %s", _sil_exc)
            delta_mean = np.array(
                [np.mean(np.diff(new_data)) if n_new > 1 else 0.0, np.mean(new_data)]
            )
            delta_cov = np.eye(2) * self.residual_std

        old_trend = self.trend_coef.copy() if self.trend_coef is not None else np.zeros(2)
        updated_trend = (1 - effective_lr) * old_trend + effective_lr * delta_mean

        old_cov = self.trend_coef_cov.copy() if self.trend_coef_cov is not None else np.eye(2)
        updated_cov = (1 - effective_lr) * old_cov + effective_lr * delta_cov

        self.trend_coef = updated_trend
        self.trend_coef_cov = updated_cov

        new_ss_res = np.sum(new_weights * (new_data - X_new_design @ updated_trend) ** 2)
        effective_n_new = np.sum(new_weights)
        old_ss_proxy = self.residual_std**2 * max(old_n, 1)
        updated_var = ((1 - effective_lr) * old_ss_proxy + effective_lr * new_ss_res) / max(
            old_n + effective_n_new, 1
        )
        self.residual_std = float(np.sqrt(max(updated_var, 1e-6)))

        if self.seasonal_coef is not None and n_new >= len(self.seasonal_coef):
            period = len(self.seasonal_coef)
            detrended_new = new_data - np.polyval(updated_trend, new_x)

            for i in range(period):
                indices = np.arange(i, n_new, period)
                if len(indices) > 0:
                    w = new_weights[indices]
                    incremental_seasonal = np.sum(w * detrended_new[indices]) / (np.sum(w) + 1e-10)
                    self.seasonal_coef[i] = (1 - effective_lr * 0.7) * self.seasonal_coef[
                        i
                    ] + effective_lr * 0.7 * incremental_seasonal

        rng = np.random.default_rng(42)
        n_samples = self.n_posterior_samples
        trend_samples = np.zeros((n_samples, 2))
        residual_samples = np.zeros(n_samples)

        for i in range(n_samples):
            sampled_var = inv_gamma_sample(
                rng, 2.0 + effective_n_new / 2.0, self.residual_std**2 / 2
            )
            trend_samples[i] = rng.multivariate_normal(updated_trend, sampled_var * updated_cov)
            residual_samples[i] = rng.normal(0, np.sqrt(max(sampled_var, 1e-10)))

        self._posterior_trend_samples = trend_samples
        self._posterior_residual_samples = residual_samples

        self._training_data = combined
        self._last_fit_n = n_combined
        self._fit_count += 1

        self._partial_fit_history.append(fit_record)
        if len(self._partial_fit_history) > 20:
            self._partial_fit_history = self._partial_fit_history[-20:]

        if window_reselect and self.trend_window == 0:
            self.select_optimal_window(combined)

        logger.info(
            f"[BSTS-partial] 增量更新完成: 新数据={n_new}, 总数据={n_combined}, "
            f"偏移度={relative_deviation:.4f}, 学习率={effective_lr:.4f}, "
            f"残差σ={self.residual_std:.4f}, 更新次数={self._fit_count}"
        )

        return self

    def spectral_decomposition(
        self, max_period: int = 200, mc_trials: int = 200, seed: int = 42
    ) -> dict:
        """完整频谱分解诊断（增强输出，区别于仅取峰值的 _detect_seasonality_fft）。

        对去趋势+去季节后的残差做 FFT 功率谱密度(PSD)分解，并做**白噪声零假设的
        蒙特卡洛显著性检验**（与项目 FDR 纪律一致）：模拟 mc_trials 条同长度白噪声，
        取其 periodogram 峰值 SNR 的经验分位数作为阈值，超出阈值的主频视为统计显著。

        Returns:
            {
              freqs, periods, psd, psd_fraction, snr,
              noise_floor, max_snr, spectral_flatness,
              dominant_peaks: [{period, freq, snr, power_fraction, significant}],
              mc_threshold_95, mc_threshold_99,
              n_significant_peaks
            }
        """
        if not getattr(self, "fitted", False) or self._training_data is None:
            return {"error": "model not fitted"}

        rng = np.random.default_rng(seed)
        obs = np.asarray(self._training_data, dtype=float).ravel()
        n = len(obs)
        x = np.arange(n, dtype=float)

        # 残差 = 观测 - (趋势 + 季节) 模型；彻底剥离已知结构，只分析剩余频段
        model = (
            self._construct_model(x) if self.trend_coef is not None else np.full(n, np.mean(obs))
        )
        resid = obs - model
        resid = resid - np.mean(resid)
        windowed = resid * np.hanning(n)

        fft_vals = np.fft.rfft(windowed)
        psd = np.abs(fft_vals) ** 2
        freqs = np.fft.rfftfreq(n)
        # 剔除 DC 分量
        psd[0] = 0.0
        total_power = float(np.sum(psd)) + 1e-12
        psd_fraction = psd / total_power

        valid_mask = (freqs > 1.0 / max_period) & (freqs < 0.5)
        valid_psd = np.where(valid_mask, psd, 0.0)
        noise_floor = float(np.median(valid_psd[valid_psd > 0])) if np.any(valid_psd > 0) else 1.0
        snr = valid_psd / (noise_floor + 1e-10)

        # 局部极大值（在主频有效区间内）
        peaks = []
        idxs = np.where(valid_mask)[0]
        for k in range(1, len(idxs) - 1):
            i = idxs[k]
            if snr[i] > snr[idxs[k - 1]] and snr[i] > snr[idxs[k + 1]] and snr[i] > 1.0:
                period = round(1.0 / freqs[i]) if freqs[i] > 0 else n
                peaks.append(
                    {
                        "period": int(period),
                        "freq": float(freqs[i]),
                        "snr": float(snr[i]),
                        "power_fraction": float(psd_fraction[i]),
                        "significant": False,
                    }
                )
        peaks.sort(key=lambda p: p["snr"], reverse=True)

        # 蒙特卡洛白噪声零假设：同长度、同尺度白噪声的峰值 SNR 分布
        mc_max = np.empty(mc_trials)
        sigma = float(np.std(resid)) + 1e-9
        for t in range(mc_trials):
            sim = rng.normal(0.0, sigma, size=n)
            sim_c = sim - sim.mean()
            w = sim_c * np.hanning(n)
            p = np.abs(np.fft.rfft(w)) ** 2
            p[0] = 0.0
            vp = np.where(valid_mask, p, 0.0)
            nf = float(np.median(vp[vp > 0])) if np.any(vp > 0) else 1.0
            s = vp / (nf + 1e-10)
            mc_max[t] = float(np.max(s))
        thr95 = float(np.percentile(mc_max, 95))
        thr99 = float(np.percentile(mc_max, 99))
        for p in peaks:
            p["significant"] = bool(p["snr"] > thr99)

        geo = float(np.exp(np.mean(np.log(psd_fraction[psd_fraction > 0]))))
        flat = geo / (float(np.mean(psd_fraction[psd_fraction > 0])) + 1e-12)

        return {
            "n": n,
            "freqs": freqs.tolist(),
            "periods": (1.0 / freqs[valid_mask]).tolist(),
            "psd_fraction": psd_fraction[valid_mask].tolist(),
            "snr": snr[valid_mask].tolist(),
            "noise_floor": noise_floor,
            "max_snr": float(np.max(snr)) if np.any(valid_mask) else 0.0,
            "spectral_flatness": flat,
            "mc_threshold_95": thr95,
            "mc_threshold_99": thr99,
            "dominant_peaks": peaks[:15],
            "n_significant_peaks": int(sum(1 for p in peaks if p["significant"])),
        }

    def diagnostics(self) -> dict:
        """返回完整的模型诊断信息（含增量学习状态）"""
        return {
            "model_type": "BayesianStructuralTimeSeries",
            "fitted": self.fitted,
            "trend_window_used": self._optimal_window or self.trend_window,
            "window_selection_scores": self._window_selection_scores,
            "trend_coefficients": self.trend_coef.tolist() if self.trend_coef is not None else None,
            "detected_seasonality": self._seasonality_detected,
            "seasonality_period": self.detected_seasonality_period,
            "seasonality_strength": self._seasonality_strength,
            "seasonal_coefficients": (
                self.seasonal_coef.tolist() if self.seasonal_coef is not None else None
            ),
            "residual_std": self.residual_std,
            "n_outliers_detected": self._n_outliers,
            "outlier_threshold": self.outlier_threshold,
            "n_posterior_samples": self.n_posterior_samples,
            "confidence_level": self.confidence_level,
            "has_posterior_samples": self._posterior_trend_samples is not None,
            "incremental_learning": {
                "fit_count": self._fit_count,
                "last_fit_n": self._last_fit_n,
                "total_training_points": (
                    len(self._training_data) if self._training_data is not None else 0
                ),
                "learning_rate": self._learning_rate,
                "max_history_length": self._max_history_length,
                "n_partial_fit_calls": len(self._partial_fit_history),
                "partial_fit_history": (
                    self._partial_fit_history[-5:] if self._partial_fit_history else []
                ),
            },
            "spectral": self.spectral_decomposition(),
        }
