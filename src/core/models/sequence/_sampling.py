"""逆 Gamma 采样（自 advanced_sequence.py 机械迁出，仅搬运不改逻辑）。"""


def inv_gamma_sample(rng, df: float, scale: float) -> float:
    """从逆Gamma分布采样"""
    return scale / rng.chisquare(max(df, 0.1))
