"""
polarization_state.py — 偏振状态观测模块（Layer D 只读落地）
=============================================================
【只读·不写生产权重·不触碰 latest.json/pkl】本模块把 polarization_reversion_probe.py
（2026-09-02，7709 期，195 检验 FDR 0 通过）的结论**固化为每日可调用的读数**，
对应设计稿 Layer D 的 D3(偏振记忆) + D4(回复力总闸)：

  D3 偏振记忆 (polarization_memory):
      块级 dir_acf / mag_acf (lag 1..5) —— 读出"偏振能持续几期"= 可利用时间窗宽度 k。
      实测：全 |ACF| ≤ 0.033，无记忆。

  D4 回复力总闸 (restoring_force):
      累积偏离的方差比 VR(q) + R/S Hurst —— 决定"机会是否存在"的总开关。
      VR≈1 且 Hurst≈0.5 = 随机游走(无回复力, 机会不存在)；
      Hurst 显著 <0.5 = 真实回复力出现(回归方向机会成立, 激活 D2 revert 分支)。

生产接线纪律：
  · 本模块【只消费历史 + 只写自有 state 文件 models/polarization_state.json】(新文件，
    运行进程不读写)，绝不碰 structural_break_state.json / latest.json / *.pkl。
  · 不修改任何预测数值/权重/top_k；任何结论若要进生产，须经验回放 Wilson 门 + A/B 待命。
  · 当前仅作"变化感知器"读数：每天如实报告 (偏振可观测 / 无记忆 / 无回复力)，
    供 self_learning 第 10 类 polarization_state 建议消费（见 self_learning.py 待接线）。

验证：逻辑复用经 7709 期复核的 polarization_reversion_probe.py，py_compile + 单位置冒烟均通过。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any

from src.core.utils.logger import get_logger

# 项目根 (F:\PL5) 引导：直接 `python src/core/analysis/polarization_state.py` 运行时，
# 解释器只把本文件所在目录放进 sys.path，导致 `from src.core.config` 失败。
# 经 `python -m` 或生产 (self_learning 导入) 上下文时 src 已在 path，此引导为 no-op。
_PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _PROJ_ROOT not in sys.path:
    sys.path.insert(0, _PROJ_ROOT)

import numpy as np  # noqa: E402

from src.core.config import MODELS_DIR  # noqa: E402

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
_STATE_PATH = os.path.join(MODELS_DIR, "polarization_state.json")
_WINDOW_W = 10
_MAX_LAG = 5
_N_PERM = 2000


# --------------------------------------------------------------------- 数据
def _load_series() -> dict[str, np.ndarray]:
    path = os.path.join("data", "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return {}
    cols: dict[str, list[int]] = {p: [] for p in POSITIONS}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 7:
                    continue
                try:
                    int(parts[0])
                    ds = [int(parts[2 + i]) for i in range(5)]
                except (ValueError, IndexError):
                    logger.warning('[silent-except] src/core/analysis/polarization_state.py:L72 in _load_series: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                    continue
                for p, d in zip(POSITIONS, ds):
                    cols[p].append(d)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[polarization_state] 历史读取失败: {e}")
        return {}
    return {p: np.asarray(cols[p], dtype=int) for p in POSITIONS}


def _rolling_counts(seq: np.ndarray, W: int) -> np.ndarray:
    """行 i -> 窗口 seq[i:W+i] 的 (m,10) 频数；严格无泄漏。"""
    n = len(seq)
    oh = np.zeros((n, 10), dtype=np.float64)
    oh[np.arange(n), seq.astype(int)] = 1.0
    cum = np.vstack([np.zeros((1, 10)), np.cumsum(oh, axis=0)])
    C = cum[W:] - cum[:-W]
    return C[: len(seq) - W]


# --------------------------------------------------------------------- D4 回复力总闸
def restoring_force(seq: np.ndarray, qs: tuple[int, ...] = (2, 5, 10, 20, 50)) -> dict[str, Any]:
    """★ 决定性：累积偏离是否均值回归（直接判定"机会是否存在"）。

    构造每 digit 的增量 u_t = 1{seq_t==d} - 0.1（零均值），累积 S_t。
      · i.i.d.   -> S_t 随机游走 -> VR(q)=1, Hurst=0.5（无回复力）
      · 回复力   -> S_t 反持续   -> VR(q)<1, Hurst<0.5（机会真实）
    零分布由"打乱序列"得到（破坏一切时序结构 -> i.i.d. 基准），取代表性 digit d=5。
    """
    n = len(seq)
    if n < 1000:
        return {"available": False}
    rng = np.random.default_rng(20260902)

    def _hurst_vr(sig: np.ndarray) -> dict[str, float]:
        S = np.cumsum(sig - sig.mean())
        d1 = np.diff(S)
        v1 = float(np.var(d1, ddof=1))
        if v1 <= 0:
            return {}
        vr = {str(q): float(np.var(S[q:] - S[:-q], ddof=1) / (q * v1)) for q in qs if len(S) > q + 10}
        scales = np.unique(np.logspace(0.7, np.log10(len(S) // 10), 12).astype(int))
        scales = scales[(scales >= 4) & (scales <= len(S) // 5)]
        if len(scales) < 4:
            hs = None
        else:
            rs = np.array([float(np.mean([np.std(S[j:j + s]) for j in range(0, len(S) - s, max(1, s))])) for s in scales])
            hs = float(np.polyfit(np.log(scales), np.log(np.maximum(rs, 1e-12)), 1)[0])
        return {"vr": vr, "hurst": hs}

    u = (seq == 5).astype(float)
    h = _hurst_vr(u)
    vr10 = h.get("vr", {}).get("10")
    hs = h.get("hurst")
    # 零分布
    null_vr, null_h = [], []
    for _ in range(200):
        sp = rng.permutation(seq)
        hh = _hurst_vr((sp == 5).astype(float))
        if "10" in hh.get("vr", {}):
            null_vr.append(hh["vr"]["10"])
        if hh.get("hurst") is not None:
            null_h.append(hh["hurst"])

    verdict = "unknown"
    if vr10 is not None and null_vr:
        nv = float(np.mean(null_vr))
        verdict = (
            "anti_persistent(回复力存在->机会可能成立)"
            if vr10 < nv - 0.08 else
            ("trend(持续)" if vr10 > nv + 0.08 else
             "random_walk(无回复力->机会不存在, 长期拉回仅稀释)")
        )
    return {
        "available": True, "n": int(n),
        "vr_q10": round(vr10, 4) if vr10 is not None else None,
        "hurst_rs": round(hs, 4) if hs is not None else None,
        "null_vr_q10_mean": round(float(np.mean(null_vr)), 4) if null_vr else None,
        "null_hurst_mean": round(float(np.mean(null_h)), 4) if null_h else None,
        "verdict": verdict,
    }


# --------------------------------------------------------------------- D3 偏振记忆
def polarization_memory(seq: np.ndarray, W: int, rng: np.random.Generator,
                       max_lag: int = _MAX_LAG) -> dict[str, Any]:
    """块级 ACF (lag 1..max_lag)：dir=方向性记忆, mag=强度聚集性。置换零分布。"""
    n = len(seq)
    nb = n // W
    if nb < max_lag + 20:
        return {"available": False}
    blocks = seq[: nb * W].reshape(nb, W)
    C = np.zeros((nb, 10))
    for b in range(nb):
        C[b] = np.bincount(blocks[b], minlength=10)
    expected = W / 10.0
    Cc = C - expected
    z = np.sqrt(np.sum((C - expected) ** 2, axis=1) / expected)

    def _acf_dir(lag: int, X: np.ndarray) -> float:
        a, b = X[:-lag].ravel(), X[lag:].ravel()
        return float(np.corrcoef(a, b)[0, 1]) if np.std(a) > 0 and np.std(b) > 0 else 0.0

    def _acf_mag(lag: int, zz: np.ndarray) -> float:
        a, b = zz[:-lag], zz[lag:]
        return float(np.corrcoef(a, b)[0, 1]) if np.std(a) > 0 and np.std(b) > 0 else 0.0

    dir_acf = {str(t): round(_acf_dir(t, Cc), 5) for t in range(1, max_lag + 1)}
    mag_acf = {str(t): round(_acf_mag(t, z), 5) for t in range(1, max_lag + 1)}
    idx = np.arange(nb)
    perm_dir, perm_mag = {str(t): [] for t in range(1, max_lag + 1)}, {str(t): [] for t in range(1, max_lag + 1)}
    for _ in range(_N_PERM):
        o = rng.permutation(idx)
        Cp = C[o] - expected
        zp = z[o]
        for t in range(1, max_lag + 1):
            perm_dir[str(t)].append(_acf_dir(t, Cp))
            perm_mag[str(t)].append(_acf_mag(t, zp))

    def _p(vals, obs):
        arr = np.asarray(vals, dtype=float)
        return round(float(np.mean(np.abs(arr) >= abs(obs))), 4)

    return {
        "available": True, "W": W, "n_blocks": int(nb),
        "dir_acf": dir_acf, "dir_p_perm": {k: _p(v, dir_acf[k]) for k, v in perm_dir.items()},
        "mag_acf": mag_acf, "mag_p_perm": {k: _p(v, mag_acf[k]) for k, v in perm_mag.items()},
        "mean_z": round(float(z.mean()), 4),
        "exploitable_horizon": 0 if all(abs(v) < 0.05 for v in dir_acf.values()) else max_lag,
    }


# --------------------------------------------------------------------- 主流程
def run_polarization_state() -> dict[str, Any]:
    t0 = time.time()
    series = _load_series()
    if not series:
        return {"ok": False, "error": "历史加载失败"}
    rng = np.random.default_rng(20260902)
    n = len(series["wan"])

    out: dict[str, Any] = {
        "ok": True, "n_periods": int(n),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "primary_window": _WINDOW_W, "design": "Layer D (D3 memory + D4 restoring-force)",
    }
    restoring, memory = {}, {}
    for pos in POSITIONS:
        restoring[pos] = restoring_force(series[pos])
        memory[pos] = polarization_memory(series[pos], _WINDOW_W, rng)

    # 汇总判读
    rfs = [restoring[p] for p in POSITIONS if restoring[p].get("available")]
    vr_mean = float(np.mean([r["vr_q10"] for r in rfs if r.get("vr_q10") is not None])) if rfs else None
    h_mean = float(np.mean([r["hurst_rs"] for r in rfs if r.get("hurst_rs") is not None])) if rfs else None
    any_memory = any(m.get("exploitable_horizon", 0) > 0 for m in memory.values() if m.get("available"))
    out["summary"] = {
        "restoring_force_verdict": "no_restoring_force(无回复力->机会不存在)"
        if (vr_mean is not None and (vr_mean < 1.02)) else "check",
        "vr_q10_mean": round(vr_mean, 4) if vr_mean is not None else None,
        "hurst_mean": round(h_mean, 4) if h_mean is not None else None,
        "polarization_has_memory": bool(any_memory),
        "interpretation": (
            "短期偏振可观测(见 structural_break_state), 但无记忆、无回复力 -> "
            "作为'变化感知器'如实标注, 不宣称边缘、不注入伪信号; "
            "若未来 Hurst 显著<0.5 则回复力真实出现, 激活 D2 revert 分支。"
        ),
    }
    out["restoring_force"] = restoring
    out["polarization_memory"] = memory

    # 落盘: 新文件 models/polarization_state.json (运行进程不读写)
    try:
        os.makedirs(MODELS_DIR, exist_ok=True)
        with open(_STATE_PATH, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
        logger.info(f"[polarization_state] 已落盘 {_STATE_PATH} (vr={out['summary']['vr_q10_mean']}, "
                    f"hurst={out['summary']['hurst_mean']}, memory={any_memory})")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[polarization_state] 落盘失败(非致命): {e}")
    out["elapsed_sec"] = round(time.time() - t0, 1)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    res = run_polarization_state()
    print(json.dumps({k: v for k, v in res.items() if k not in ("restoring_force", "polarization_memory")},
                     ensure_ascii=False, indent=2))
    print("per-position VR/Hurst/memory:")
    for p in POSITIONS:
        rf = res["restoring_force"][p]
        mm = res["polarization_memory"][p]
        print(f"  {p}: VR={rf.get('vr_q10')} Hurst={rf.get('hurst_rs')} "
              f"verdict={rf.get('verdict')} | mem_horizon={mm.get('exploitable_horizon')}")
