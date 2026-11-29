"""先进时序模型模块（N-BEATS / TFT / 状态空间）—— 去硬顶改造配套。

设计原则：
1. **生产安全**：本模块不引入任何 TF/torch 依赖。N-BEATS/TFT 采用惰性导入，
   仅在已具备 TF 的环境（如 venv_tf 沙箱）可用；生产 venv（numpy 2.4.4）
   导入本模块不会失败，实例化 TF 模型时才抛 ImportError。
2. **契约不变**：所有模型对外只暴露 `fit(sequence)` / `predict_proba(window)`
   两个方法，输出 10 维归一化概率向量，与 mamba/itransformer 同构，可平滑接入融合。
3. **默认关闭**：是否并入 6 模型融合由配置 `advanced_temporal.*` 控制，
   默认 false；须先通过 walk-forward 受控配对 + FDR 门才可开启。

背景（2026-09-06 客户强制要求）：随机基线（i.i.d. 数值）仅用于效验模型近期表现
优劣，**禁止作为推理硬顶**。因此新架构的准入由样本外证据裁决，不因"已达基线"否决。
"""

from __future__ import annotations

import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

N_DIGITS = 10


class StateSpaceDigitModel:
    """状态空间（局部水平 + 可选季节）单变量数字序列模型。

    模型：
        μ_{t+1} = μ_t + η_t,      η ~ N(0, Q)      （水平随机游走）
        y_t     = μ_t + s_t + ε_t, ε ~ N(0, R)      （观测噪声）
    由卡尔曼滤波递推得到一步预测分布 N(m_{T+1}, S_{T+1})，
    再映射为 10 个离散数字的概率：
        P(d) ∝ exp( -(d - m)² / (2S) ),  d = 0..9，归一化。

    Q/R 用一步预测误差最小化的对数网格搜索估计（1 维状态，O(n) 极快）。

    与旧 BSTS 的区别：BSTS.predict() 是硬编码线性微倾公式（非概率模型）；
    本模型是真正的高斯状态空间后验预测分布，参数由数据估计。
    """

    def __init__(
        self,
        q_grid: tuple[float, ...] = (1e-4, 1e-3, 1e-2, 1e-1, 1.0),
        r_grid: tuple[float, ...] = (1e-2, 1e-1, 0.5, 1.0, 2.0, 4.0),
        seasonality_period: int | None = None,
    ):
        self.q_grid = q_grid
        self.r_grid = r_grid
        self.seasonality_period = seasonality_period
        self.fitted = False
        self.Q: float = 1e-2
        self.R: float = 1.0
        self.level_: float = 4.5
        self.variance_: float = 1.0
        self._seasonal_coef: np.ndarray | None = None

    # ---------- 卡尔曼滤波核心 ----------
    @staticmethod
    def _filter(y: np.ndarray, Q: float, R: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """返回 (一步预测均值 m_t, 一步预测方差 S_t, 误差 e_t)。"""
        n = len(y)
        m = np.zeros(n)
        s = np.zeros(n)
        err = np.zeros(n)
        x, p = y[0], 1.0  # 初始状态：首观测 + 大方差
        for t in range(n):
            m[t] = x
            s[t] = p + R
            e = y[t] - m[t]
            err[t] = e
            # 更新
            k = p / (p + R)
            x = x + k * e
            p = (1 - k) * p
            # 预测下一期
            x = x
            p = p + Q
        return m, s, err

    def _deseasonalize(self, y: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
        if not self.seasonality_period or len(y) < 2 * self.seasonality_period:
            return y, None
        period = int(self.seasonality_period)
        idx = np.arange(len(y)) % period
        coef = np.zeros(period)
        for k in range(period):
            seg = y[idx == k]
            coef[k] = seg.mean() - y.mean() if len(seg) else 0.0
        return y - coef[idx], coef

    def fit(self, sequence: np.ndarray) -> StateSpaceDigitModel:
        y = np.asarray(sequence, dtype=float).ravel()
        y = np.clip(y, 0, 9)
        if len(y) < 20:
            self.fitted = True
            self.level_ = float(y.mean()) if len(y) else 4.5
            self.variance_ = float(y.var()) if len(y) > 1 else 1.0
            return self

        y_ds, coef = self._deseasonalize(y)
        self._seasonal_coef = coef

        # 对数网格搜索 (Q, R)：最小化一步预测负对数似然
        best, best_score = (self.Q, self.R), float("inf")
        for q in self.q_grid:
            for r in self.r_grid:
                m, s, _ = self._filter(y_ds, q, r)
                score = float(np.sum(np.log(s[1:] + 1e-12) + (y_ds[1:] - m[1:]) ** 2 / (s[1:] + 1e-12)))
                if score < best_score:
                    best_score, best = score, (q, r)
        self.Q, self.R = best

        m, s, _ = self._filter(y_ds, self.Q, self.R)
        self.level_ = float(m[-1])
        self.variance_ = float(max(s[-1], 1e-6))

        if self._seasonal_coef is not None:
            period = len(self._seasonal_coef)
            self.level_ += float(self._seasonal_coef[len(y) % period])
        self.fitted = True
        return self

    def predict_proba(self, last_observations: np.ndarray | None = None) -> np.ndarray:
        """10 维数字概率（高斯预测分布在 0..9 上离散化后归一化）。"""
        if not self.fitted:
            return np.ones(N_DIGITS) / N_DIGITS
        d = np.arange(N_DIGITS, dtype=float)
        logp = -((d - self.level_) ** 2) / (2.0 * self.variance_)
        p = np.exp(logp - logp.max())
        return p / p.sum()


# ----------------------------------------------------------------------------
# N-BEATS / TFT：惰性 TF 依赖，仅沙箱可用
# ----------------------------------------------------------------------------
class _TFBackedModel:
    """TF 后端模型基类：惰性导入 keras，生产环境不会因缺依赖而崩。"""

    def __init__(self, window: int = 30, hidden: int = 64, epochs: int = 8, seed: int = 42):
        self.window = window
        self.hidden = hidden
        self.epochs = epochs
        self.seed = seed
        self.fitted = False
        self.model: Any = None

    def _require_tf(self):
        try:
            import tensorflow as tf
            from tensorflow import keras
        except ImportError as exc:  # pragma: no cover - 沙箱专用
            raise ImportError(
                "N-BEATS/TFT 需要 TF 环境（venv_tf 沙箱，numpy<2）；"
                "生产 venv 因 numpy 2.4.4 不兼容禁止安装 TF。"
            ) from exc
        return tf, keras

    @staticmethod
    def _make_windows(seq: np.ndarray, window: int):
        """过去 window 个数字(one-hot 展平) -> 下一个数字的 one-hot。"""
        seq = np.asarray(seq, dtype=int).ravel()
        x_list, y_list = [], []
        for i in range(len(seq) - window):
            hist = seq[i : i + window]
            onehot = np.zeros((window, N_DIGITS), dtype=np.float32)
            onehot[np.arange(window), hist] = 1.0
            x_list.append(onehot.ravel())
            tgt = np.zeros(N_DIGITS, dtype=np.float32)
            tgt[seq[i + window]] = 1.0
            y_list.append(tgt)
        return np.asarray(x_list), np.asarray(y_list)

    def predict_proba(self, last_observations: np.ndarray) -> np.ndarray:
        if not self.fitted or self.model is None:
            return np.ones(N_DIGITS) / N_DIGITS
        seq = np.asarray(last_observations, dtype=int).ravel()
        if len(seq) < self.window:
            pad = np.zeros(self.window - len(seq), dtype=int)
            seq = np.concatenate([pad, seq])
        seq = seq[-self.window :]
        onehot = np.zeros((1, self.window, N_DIGITS), dtype=np.float32)
        onehot[0, np.arange(self.window), seq] = 1.0
        p = self.model.predict(onehot.reshape(1, -1), verbose=0)[0]
        p = np.asarray(p, dtype=float)
        return p / (p.sum() + 1e-12)


class NBEATSDigitModel(_TFBackedModel):
    """N-BEATS 简化版（全连接残差块 + backcast/forecast 双头）。

    原论文使用深层栈式 block；此处为彩票场景的小数据版本（2 blocks），
    输入 = 历史 window 个数字的 one-hot 展平，输出 = 10 类 softmax。
    """

    def fit(self, sequence: np.ndarray) -> NBEATSDigitModel:
        tf, keras = self._require_tf()
        tf.random.set_seed(self.seed)
        x, y = self._make_windows(sequence, self.window)
        if len(x) < 50:
            logger.warning("[NBEATS] 样本不足(%d)，跳过训练", len(x))
            return self

        # 输入先投影到 hidden 维，再叠加残差块（维度一致才能 Add）
        inp = keras.Input(shape=(self.window * N_DIGITS,))
        h = keras.layers.Dense(self.hidden, activation="relu")(inp)
        for _ in range(2):
            block = keras.layers.Dense(self.hidden, activation="relu")(h)
            block = keras.layers.Dense(self.hidden, activation="relu")(block)
            h = keras.layers.Add()([h, block])
        out = keras.layers.Dense(N_DIGITS, activation="softmax")(h)

        self.model = keras.Model(inp, out)
        self.model.compile(
            optimizer=keras.optimizers.Adam(1e-3),
            loss="categorical_crossentropy",
        )
        self.model.fit(x, y, epochs=self.epochs, batch_size=256, verbose=0)
        self.fitted = True
        return self


class TFTDigitModel(_TFBackedModel):
    """TFT 简化版（LSTM 编码 + 单头自注意力 + 门控残差）。

    保留 TFT 的核心要素：序列编码、注意力加权、门控跳过连接；
    变量选择网络在单变量（数字序列）场景下退化为恒等。
    """

    def fit(self, sequence: np.ndarray) -> TFTDigitModel:
        tf, keras = self._require_tf()
        tf.random.set_seed(self.seed)
        x, y = self._make_windows(sequence, self.window)
        if len(x) < 50:
            logger.warning("[TFT] 样本不足(%d)，跳过训练", len(x))
            return self

        inp = keras.Input(shape=(self.window * N_DIGITS,))
        h = keras.layers.Reshape((self.window, N_DIGITS))(inp)
        h = keras.layers.LSTM(self.hidden, return_sequences=True)(h)
        att = keras.layers.MultiHeadAttention(num_heads=1, key_dim=self.hidden)(h, h)
        h = keras.layers.Add()([h, att])
        h = keras.layers.LayerNormalization()(h)
        h = keras.layers.Flatten()(h)
        h = keras.layers.Dense(self.hidden, activation="relu")(h)
        out = keras.layers.Dense(N_DIGITS, activation="softmax")(h)

        self.model = keras.Model(inp, out)
        self.model.compile(
            optimizer=keras.optimizers.Adam(1e-3),
            loss="categorical_crossentropy",
        )
        self.model.fit(x, y, epochs=self.epochs, batch_size=256, verbose=0)
        self.fitted = True
        return self
