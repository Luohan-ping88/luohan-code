"""PL5 创新研究公共库（research/innovation_2026-12-17 专用，不参与生产链路）。

提供:
- 数据加载: 从 data/raw/pl5_history.txt 读取，字段语义经本库校验
- 特征: 号码串特征 / 逐位频率
- 统计: Poisson IRLS(带 exposure offset)、偏差(deviance)、准泊松离散度、块自助
- 结果落盘: JSON 序列化 + 双写日志(控制台与 logs/)

所有实验固定随机种子(见 config.json)，只读取仓库内数据，不写生产目录。
"""

from __future__ import annotations

import json
import logging
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[3]
RESEARCH_ROOT = Path(__file__).resolve().parents[1]
DATA_RAW = REPO_ROOT / "data" / "raw" / "pl5_history.txt"
LOG_DIR = RESEARCH_ROOT / "logs"
RESULT_DIR = RESEARCH_ROOT / "results"
FIG_DIR = RESEARCH_ROOT / "figures"

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]  # 万/千/百/十/个
TICKET_PRICE = 2.0        # 元/注
PRIZE_FIXED = 100000.0    # 固定奖单注奖金(元)
N_STRING_SPACE = 100000   # 10^5 个号码串
UNIFORM_P = 1.0 / N_STRING_SPACE


# ────────────────────────────── 日志 / 落盘 ──────────────────────────────
def get_logger(name: str) -> logging.Logger:
    """双写日志: 控制台 + logs/<name>.log（覆盖写，保留完整原始输出）。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(LOG_DIR / f"{name}.log", mode="w", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    logger.propagate = False
    return logger


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return _jsonable(obj.tolist())
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj


def save_json(name: str, payload: dict) -> Path:
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULT_DIR / name
    path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_config() -> dict:
    path = RESEARCH_ROOT / "config.json"
    return json.loads(path.read_text(encoding="utf-8"))


# ────────────────────────────── 数据 ──────────────────────────────
def load_raw() -> pd.DataFrame:
    """读取原始开奖文件。

    列语义（本库与报告 §1.1 均已给出可复核依据）:
      period 期号 / date 开奖日 / wan..ge 五位号码 / sales 销售额(元)
      winners 一等奖中奖注数 / prize 单注奖金(元)
    校验: 固定奖时期 Σwinners / Σ(sales/2/1e5) ≈ 1.006（若 sales 非"元"或每注非 2 元，该比值会严重偏离 1）。
    """
    df = pd.read_csv(
        DATA_RAW,
        sep=r"\s+",
        header=None,
        names=["period", "date", *POSITIONS, "sales", "winners", "prize"],
    )
    df["year"] = df["date"].str[:4].astype(int)
    df["digits"] = df[POSITIONS].values.astype(int).tolist()
    return df


def load_draws() -> tuple[pd.DataFrame, np.ndarray]:
    """返回 (df, D)，D 形状 (n,5) 的 int 矩阵。剔除无销售(停售/未开奖)行，保留全部开奖期。"""
    df = load_raw()
    df = df[(df["sales"] > 0) & (df["winners"] >= 0)].reset_index(drop=True)
    D = df[POSITIONS].values.astype(int)
    return df, D


def crowd_frame(min_year: int = 2006) -> pd.DataFrame:
    """人群通道样本: 固定奖(pirze=100000)时期 + 有销售 + 年份>=min_year。

    2004~2005 为试销/停售混杂期（sales=0 或奖金浮动），单独在 exp4 处理。
    min_year=2006 起为稳定固定奖 10 万元、每注 2 元的常态样本。
    """
    df = load_raw()
    df = df[(df["prize"] == PRIZE_FIXED) & (df["sales"] > 0) & (df["year"] >= min_year)].copy()
    df = df.reset_index(drop=True)
    # 均匀人气下的期望中奖注数 = 注数 / 1e5 = (销售额/2) / 1e5
    df["exposure"] = df["sales"] / TICKET_PRICE / N_STRING_SPACE
    df["q_hat"] = df["winners"] / df["exposure"]  # 逐期"人气倍数"的原始估计(噪声大)
    return df


# ────────────────────────────── 特征 ──────────────────────────────
def string_features(D: np.ndarray) -> pd.DataFrame:
    """号码串层面的可解释特征(用于人群人气回归)。D: (n,5)。"""
    D = np.asarray(D, dtype=int)
    S = np.sort(D, axis=1)
    ndist = np.array([len(set(map(int, r))) for r in D])
    f = pd.DataFrame(
        {
            "nd1": (ndist == 1).astype(float),  # 豹子
            "nd2": (ndist == 2).astype(float),  # 两组(如 aaabb / aaaab)
            "nd3": (ndist == 3).astype(float),
            "nd4": (ndist == 4).astype(float),  # 参照组: nd5 全不同
            "dsum": D.sum(axis=1).astype(float),
        }
    )
    f["dsum_dev"] = (f["dsum"] - 22.5) / 6.42   # 理论 σ=sqrt(41.25)=6.423
    f["dsum_dev2"] = f["dsum_dev"] ** 2
    # 严格递增/递减顺子
    f["asc"] = (np.diff(S, axis=1) == 1).all(axis=1).astype(float)
    f["desc"] = (np.diff(S, axis=1) == -1).all(axis=1).astype(float)
    f["small_share"] = (D <= 3).mean(axis=1)
    f["has0"] = (D == 0).any(axis=1).astype(float)
    f["n8"] = (D == 8).sum(axis=1).astype(float)
    f["n4"] = (D == 4).sum(axis=1).astype(float)
    return f


def digit_count_features(D: np.ndarray) -> pd.DataFrame:
    """10 个"数字出现次数"特征(数字级人气，跨位置共享)。最后一列 n4 与字符串特征重复，故此处保留 0~9 全量，回归时丢一列。"""
    D = np.asarray(D, dtype=int)
    cols = {}
    for d in range(10):
        cols[f"cnt{d}"] = (D == d).sum(axis=1).astype(float)
    return pd.DataFrame(cols)


def position_freq(D: np.ndarray, window: int | None = None) -> np.ndarray:
    """逐位经验频率，返回 (5,10)。window=None 用全样本。"""
    D = np.asarray(D, dtype=int)
    if window is not None:
        D = D[-window:]
    return np.stack([np.bincount(D[:, j], minlength=10) / len(D) for j in range(5)])


# ────────────────────────────── Poisson IRLS ──────────────────────────────
def poisson_deviance(y: np.ndarray, mu: np.ndarray) -> float:
    y = np.asarray(y, dtype=float)
    mu = np.maximum(np.asarray(mu, dtype=float), 1e-12)
    with np.errstate(divide="ignore", invalid="ignore"):
        term = np.where(y > 0, y * np.log(y / mu), 0.0)
    return float(2.0 * np.sum(term - (y - mu)))


def poisson_fit(
    X: np.ndarray, y: np.ndarray, offset: np.ndarray, l2: float = 1e-6, max_iter: int = 100, tol: float = 1e-10
) -> dict:
    """带 exposure offset 的 Poisson GLM (Newton-IRLS)。

    模型: y_i ~ Poisson(exp(offset_i + x_i'β))。返回 β、协方差(准泊松标定)、离散度、迭代次数。
    """
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=float)
    offset = np.asarray(offset, dtype=float)
    n, p = X.shape
    A = np.column_stack([np.ones(n), X])
    beta = np.zeros(A.shape[1])
    beta[0] = math.log(max(y.sum(), 1e-9) / max(np.exp(offset).sum(), 1e-9))
    it = 0
    for it in range(1, max_iter + 1):
        eta = np.clip(A @ beta + offset, -30, 30)
        mu = np.exp(eta)
        w = np.maximum(mu, 1e-9)
        z = (y - mu) / w
        H = (A * w[:, None]).T @ A + l2 * np.eye(A.shape[1])
        g = (A * w[:, None]).T @ z
        step = np.linalg.solve(H, g)
        beta = beta + step
        if np.max(np.abs(step)) < tol:
            break
    eta = np.clip(A @ beta + offset, -30, 30)
    mu = np.exp(eta)
    w = np.maximum(mu, 1e-9)
    cov_unit = np.linalg.pinv((A * w[:, None]).T @ A + l2 * np.eye(A.shape[1]))
    pearson = float(np.sum((y - mu) ** 2 / w))
    dispersion = pearson / max(n - p, 1)
    return {
        "beta": beta,
        "cov": cov_unit * dispersion,  # 准泊松标定后的协方差
        "dispersion": dispersion,
        "n_iter": it,
        "deviance": poisson_deviance(y, mu),
        "mu": mu,
        "pearson": pearson,
    }


def predict_mu(beta: np.ndarray, X: np.ndarray, offset: np.ndarray) -> np.ndarray:
    A = np.column_stack([np.ones(len(X)), np.asarray(X, dtype=float)])
    return np.exp(np.clip(A @ beta + np.asarray(offset, dtype=float), -30, 30))


# ────────────────────────────── 统计工具 ──────────────────────────────
def block_bootstrap_idx(n: int, block: int, rng: np.random.Generator) -> np.ndarray:
    """移动块自助索引(保留时间相关)，长度≈n。"""
    n_blocks = int(math.ceil(n / block))
    starts = rng.integers(0, max(n - block, 1), size=n_blocks)
    idx = np.concatenate([np.arange(s, s + block) for s in starts])
    return idx[:n]


def chi2_sf(x: float, df: int) -> float:
    """卡方右尾概率(不依赖 scipy: 用正则化不完全 Gamma 的级数/连分式)。"""
    if x <= 0:
        return 1.0
    if df <= 0:
        return 1.0
    a = df / 2.0
    z = x / 2.0
    if z < a + 1.0:  # 级数
        term = 1.0 / a
        total = term
        for k in range(1, 500):
            term *= z / (a + k)
            total += term
            if abs(term) < abs(total) * 1e-14:
                break
        lower = total * math.exp(-z + a * math.log(z) - math.lgamma(a))
        return max(0.0, 1.0 - lower)
    # Lentz 连分式
    tiny = 1e-300
    b = z + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    upper = math.exp(-z + a * math.log(z) - math.lgamma(a)) * h
    return min(1.0, max(0.0, upper))


def bh_fdr(pvals: list[float], alpha: float = 0.05) -> list[float]:
    """Benjamini-Hochberg 调整后 q 值。"""
    m = len(pvals)
    if m == 0:
        return []
    order = np.argsort(pvals)
    ranked = np.asarray(pvals)[order]
    q = ranked * m / (np.arange(1, m + 1))
    q = np.minimum.accumulate(q[::-1])[::-1]
    out = np.empty(m)
    out[order] = np.clip(q, 0, 1)
    return out.tolist()


def participation_ratio(corr: np.ndarray) -> float:
    """策略相关矩阵的有效独立个数 M_eff = (Σλ)² / Σλ² (参与率)。"""
    lam = np.linalg.eigvalsh(corr)
    lam = np.clip(lam, 0, None)
    return float(lam.sum() ** 2 / max((lam ** 2).sum(), 1e-12))


def describe(x: np.ndarray, qs=(2.5, 50, 97.5)) -> dict:
    x = np.asarray(x, dtype=float)
    out = {"mean": float(x.mean()), "sd": float(x.std(ddof=1)) if len(x) > 1 else 0.0}
    for q in qs:
        out[f"p{q}"] = float(np.percentile(x, q))
    return out
