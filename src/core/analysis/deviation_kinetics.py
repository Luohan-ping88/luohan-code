"""频率偏离的条件动能 —— LSK 范式扩展，回答「偏离之后后续如何调整」。

## 定位

`local_state_kinetics.py` 的签名特征是 parity / size（二值），覆盖不到「某数字频率偏离」。
本模块把签名扩展为 `(位置, 数字 d, 短期偏离档)`，回答：

> 某数字在最近 W 期偏高/偏低之后，后续 K 期的占比会怎么走？

## 铁律（沿用 2026-09-10 客户范式修订）

- ⛔ **不产出任何否决型裁定**（无 NO_EDGE / BELOW_GATE / =噪声 / 不可预测）
- ⛔ **不做二项 / FDR / 置换检验作为判据**
- ✅ 只给：状态签名 → 同签名类比集 → 条件分布 + 波动范围 + 当前分位
- ✅ 只回答：当下这个偏离状态，历史同签名条件下后续 K 期的区间有多宽、在哪

## ⛔ 指标陷阱（本模块强制的第一条纪律）

K 小时（如 K=5），`f_K` 取值只有 0, 0.2, 0.4, 0.6, 0.8, 1.0 六种，
**中位数会退化到 0 而失去分辨力**（2026-10-30 实测：900 行明细全是 0.00pp）。

⇒ 主指标**必须用均值**。带宽可用 P25/P75，但不得用 P50 描述「典型调整量」。

纯只读，不接主链。
"""

from __future__ import annotations

from typing import Any

import numpy as np

DEFAULT_BANDS_PP = (-1.5, 0.0, 1.5)
BAND_NAMES = ("低_lt_-1.5pp", "平_neg", "平_pos", "高_gt_1.5pp")


def rolling_mean(b: np.ndarray, w: int) -> np.ndarray:
    """第 t 个元素 = mean(b[t-w+1..t])；不足处 NaN。"""
    cs = np.concatenate([[0.0], np.cumsum(b)])
    out = np.full(len(b), np.nan)
    out[w - 1 :] = (cs[w:] - cs[:-w]) / w
    return out


def forward_mean(b: np.ndarray, k: int) -> np.ndarray:
    """第 t 个元素 = mean(b[t+1..t+k])；尾部不足处 NaN。"""
    cs = np.concatenate([[0.0], np.cumsum(b)])
    n = len(b)
    out = np.full(n, np.nan)
    idx = np.arange(0, max(n - k, 0))
    if len(idx):
        out[idx] = (cs[idx + k + 1] - cs[idx + 1]) / k
    return out


def band_of(delta_pp: float, edges: tuple[float, ...] = DEFAULT_BANDS_PP) -> int:
    """把偏离（pp）映射到档位索引 0..3。"""
    return int(np.digitize([delta_pp], edges)[0])


def analyze_digit(values: np.ndarray, digit: int, w: int, k: int,
                  edges: tuple[float, ...] = DEFAULT_BANDS_PP,
                  min_analog: int = 100) -> dict[str, Any]:
    """
    单 (位置, 数字) 的条件动能分析。

    Returns:
        {
          "digit": d, "w": w, "k": k,
          "p_global": float,
          "bands": {档位: {"n", "mean", "adjust_pp", "p10", "p25", "p75", "p90", "band_pp"}},
          "current": {"last_w_freq", "delta_pp", "band", "analog_n",
                      "forward_mean", "adjust_pp", "band_p25_p75"}
        }
    """
    b = (np.asarray(values).astype(int) == digit).astype(float)
    n = len(b)
    p_glob = float(b.mean())

    f_w = rolling_mean(b, w)
    f_k = forward_mean(b, k)
    delta_pp = (f_w - p_glob) * 100.0

    valid = np.isfinite(delta_pp) & np.isfinite(f_k)
    dl = delta_pp[valid]
    fk = f_k[valid]
    band_idx = np.digitize(dl, edges)

    bands: dict[str, Any] = {}
    for bi, name in enumerate(BAND_NAMES):
        sel = band_idx == bi
        if int(sel.sum()) < min_analog:
            continue
        sub = fk[sel]
        n_sub = int(sel.sum())
        mean = float(sub.mean())
        q = np.percentile(sub, [10, 25, 75, 90])
        # ⛔ 离散化警告：K 小时 f_K 只有 K+1 个取值，P25/P75 会落在格点上
        #    （K=5 时 P25=0%、P75=20%，带宽 20pp），不能当作不确定性度量。
        #    真正的不确定性用均值的标准误（二值序列解析式）。
        se = float(np.sqrt(max(mean * (1 - mean), 1e-12) / n_sub))
        bands[name] = {
            "n": n_sub,
            # 主指标：均值
            "mean": round(mean, 5),
            "mean_se_pp": round(se * 100.0, 3),
            "mean_ci95_pp": [round((mean - 1.96 * se) * 100, 3),
                             round((mean + 1.96 * se) * 100, 3)],
            "adjust_pp": round((mean - p_glob) * 100.0, 3),
            # 以下分位仅供看形态，不参与判断
            "p10": round(float(q[0]), 4),
            "p25": round(float(q[1]), 4),
            "p75": round(float(q[2]), 4),
            "p90": round(float(q[3]), 4),
            "discrete_band_p25_p75_pp": round(float(q[2] - q[1]) * 100.0, 2),
        }

    last_w = float(b[-w:].mean()) if n >= w else float("nan")
    cur_delta = (last_w - p_glob) * 100.0
    cur_band = BAND_NAMES[band_of(cur_delta, edges)] if np.isfinite(cur_delta) else None

    return {
        "digit": digit,
        "w": w,
        "k": k,
        "p_global": round(p_glob, 5),
        "bands": bands,
        "current": {
            "last_w_freq": round(last_w, 4),
            "delta_pp": round(cur_delta, 3),
            "band": cur_band,
            "analog_n": bands.get(cur_band, {}).get("n"),
            "forward_mean": bands.get(cur_band, {}).get("mean"),
            "forward_mean_ci95_pp": bands.get(cur_band, {}).get("mean_ci95_pp"),
            "adjust_pp": bands.get(cur_band, {}).get("adjust_pp"),
        },
    }


def analyze_position(values: np.ndarray, w: int = 20, k: int = 5,
                     edges: tuple[float, ...] = DEFAULT_BANDS_PP) -> dict[str, Any]:
    """一个位置的全部 10 个数字。"""
    return {
        "w": w,
        "k": k,
        "digits": [analyze_digit(values, d, w, k, edges) for d in range(10)],
    }


def aggregate_adjust(per_digit: dict[str, Any], band: str) -> dict[str, Any]:
    """
    跨数字聚合某档位的调整量分布（用于判断「方向是否一致」）。

    Returns:
        {"n_series", "median_adjust_pp", "p25_pp", "p75_pp", "direction_agree"}
        direction_agree = 调整方向与该档位符号一致的比例（高偏离期望为正）。
    """
    adj = [
        d["bands"][band]["adjust_pp"]
        for d in per_digit["digits"]
        if band in d["bands"]
    ]
    if not adj:
        return {"n_series": 0}
    arr = np.asarray(adj)
    expect_pos = band.startswith("高")
    expect_neg = band.startswith("低")
    if expect_pos:
        agree: float | None = float((arr > 0).mean())
    elif expect_neg:
        agree = float((arr < 0).mean())
    else:
        agree = None
    return {
        "n_series": len(adj),
        "median_adjust_pp": round(float(np.median(arr)), 3),
        "p25_pp": round(float(np.percentile(arr, 25)), 3),
        "p75_pp": round(float(np.percentile(arr, 75)), 3),
        "direction_agree": None if agree is None else round(agree, 3),
    }
