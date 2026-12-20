"""无信号门控（No-Signal Gate）：8 码集合的「影响力必须被样本外证据赢得」。

## 为什么需要这个门（实测证据，2026-12-20）

用生产归档 `data/archive/prediction_archive.json` 的 125 期对账记录（480 个
位置-期样本）回测生产自身输出：

* 每一位取 8 个号码，**期望覆盖率恒为 0.80**（8 个互不相同的数字、真值在 0–9
  均匀时是数学恒等式，与被选中的是哪 8 个数字无关）。实测 368/480 = **0.7667**。
* 真实数字在 fused_probs 中的平均名次 **5.4833**（零假设 5.5），top1 命中 0.0979
  （0.1）、top3 0.3333（0.3）——排位无信息。
* 概率校准：逐样本 ΔNLL(模型 − 均匀) = **+0.0198**（se 0.00995, t=+1.99），
  即融合分布在**对数损失上劣于「一律 10%」**。
* 结构检验（7794 期、38920 个位置-期）：边际均匀性、一阶转移、冷热滚动频率、
  遗漏期、自相关、跨位置一阶关联、同日跨位置、和值条件、星期/月效应，经 FDR
  校正后**全部为零**（详见 `scripts/analysis/prediction_kernel_audit.py`）。

结论：当前内核不是「差一点」，而是**没有可证实的样本外技能**，却仍然用噪声
排序去决定「排除哪 2 个数字」。概率侧已有 α=0.1 收缩把校准拉回红线附近，
但收缩是严格单调变换 ⇒ 对 `top_k` 排序零影响，8 码集合仍由未收缩的噪声决定。

## 门的语义（可回滚、可自证）

每期预测时，门只做一件事：**决定这一期的 8 码集合该不该由模型排序决定**。

* `EDGE_DETECTED`：样本外证据显示融合分布显著优于均匀（ΔNLL < 0 且 t ≤ -t_crit）
  → 模型排序被采纳，输出按拟合的收缩系数 λ 校准后的分布（`top_k` 与模型排序一致）。
* `BELOW_GATE`：证据不支持（当前状态）→ 不再让噪声决定排除哪两位，改为**按期号
  确定性轮转**排除一对数字。每个数字长期被排除的次数均等 ⇒ 每位覆盖率期望仍为
  0.80，但不制造「某个数字被系统性排除」的伪结构，也不再把噪声包装成置信度。
* `INSUFFICIENT`：对账样本不足 → 原样放行（fail-open，冷启动零行为改动）。

一旦真实技能出现，门会自动切回 `EDGE_DETECTED` —— 这就是「训练必须赢得影响力」
的闭环，而不是靠理论断言「0.8 是恒等式所以永远无法改进」。

配置：`config/scheduler_config_v8.json` → `prediction_enhancements.no_signal_gate`。
回滚：`enabled=false`（或 `PL5_NO_SIGNAL_GATE=0`）。
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
from pathlib import Path

import numpy as np

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
ARCHIVE_PATH = REPO_ROOT / "data" / "archive" / "prediction_archive.json"
CONFIG_PATH = REPO_ROOT / "config" / "scheduler_config_v8.json"

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10
UNIFORM_NLL = math.log(N_DIGITS)  # 2.302585...

DEFAULT_CFG = {
    "enabled": True,
    "window": 120,          # 证据窗口：最近 N 个已对账期
    "min_periods": 40,      # 少于此期数 → INSUFFICIENT（fail-open）
    "lambda_grid": 21,      # λ 扫描点数（[0,1] 等距）
    "edge_t": -2.0,         # ΔNLL 的 t 统计量门限（单侧）
    "flat_epsilon": 0.0012,  # BELOW_GATE 时入选/排除数字的概率间隙（保证 top_k 契约）
}

_CFG_CACHE: dict = {"key": None, "cfg": None}
_ARCH_CACHE: dict = {"key": None, "data": None, "rows": None}
_EV_CACHE: dict = {"key": None, "ev": None}


# ──────────────────────────────────────────────────────────────
#  配置 / 归档读取（只读，按 mtime 缓存）
# ──────────────────────────────────────────────────────────────


def load_cfg() -> dict:
    """读取 no_signal_gate 配置；任何异常 → 默认配置（fail-open 语义由调用方保证）。"""
    if os.environ.get("PL5_NO_SIGNAL_GATE", "1") == "0":
        return {**DEFAULT_CFG, "enabled": False}
    try:
        mtime = CONFIG_PATH.stat().st_mtime_ns
    except OSError:
        return dict(DEFAULT_CFG)
    key = ("cfg", mtime)
    if _CFG_CACHE["key"] == key:
        return _CFG_CACHE["cfg"]
    cfg = dict(DEFAULT_CFG)
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        sec = (raw.get("prediction_enhancements") or {}).get("no_signal_gate") or {}
        if isinstance(sec, dict):
            cfg.update({k: v for k, v in sec.items() if k in DEFAULT_CFG})
    except Exception as exc:  # 边界统一捕获：配置坏了不得影响预测主链
        logger.debug("[no_signal_gate] 配置读取失败，用默认值: %s", exc)
    _CFG_CACHE["key"] = key
    _CFG_CACHE["cfg"] = cfg
    return cfg


def _load_archive() -> dict:
    try:
        mtime = ARCHIVE_PATH.stat().st_mtime_ns
    except OSError:
        return {}
    if _ARCH_CACHE["key"] == mtime:
        return _ARCH_CACHE["data"]
    try:
        data = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except Exception as exc:  # 边界统一捕获：归档不可读 = 无证据，不作为错误
        logger.debug("[no_signal_gate] 归档读取失败: %s", exc)
        data = {}
    _ARCH_CACHE.update({"key": mtime, "data": data, "rows": None})
    return data


def _archive_rows(window: int) -> list[tuple[list[float], int]]:
    """从归档取最近 window 个已对账期的 (模型分布, 真值) 样本。

    优先读 ``no_signal_gate.p_model``（门控前的原始模型分布），使证据链不被门自身
    的输出污染；历史期（门未启用）回落到 ``fused_probs``。
    """
    arch = _load_archive()
    if not arch:
        return []
    rows: list[tuple[list[float], int]] = []
    periods = sorted(arch)
    used = 0
    for key in reversed(periods):
        rec = arch.get(key) or {}
        if not rec.get("reconciled"):
            continue
        if not (rec.get("reconciliation") or {}).get("valid", False):
            continue
        actual = rec.get("actual") or {}
        preds = rec.get("predictions") or {}
        if not actual or not preds:
            continue
        got = False
        for pos in POSITIONS:
            p = preds.get(pos) or {}
            raw = (p.get("no_signal_gate") or {}).get("p_model") or p.get("fused_probs")
            a = actual.get(pos)
            if not raw or len(raw) != N_DIGITS or a is None:
                continue
            v = np.asarray(raw, dtype=float)
            total = float(v.sum())
            if not np.isfinite(total) or total <= 0:
                continue
            rows.append((list(v / total), int(a)))
            got = True
        if got:
            used += 1
            if used >= window:
                break
    return rows


# ──────────────────────────────────────────────────────────────
#  证据：ΔNLL 配对检验 + λ 扫描
# ──────────────────────────────────────────────────────────────


def paired_evidence(rows, lambda_grid: int = 21) -> dict:
    """配对证据：融合分布 vs 均匀分布的 NLL 差 + λ 收缩扫描。纯函数。"""
    n = len(rows)
    if n == 0:
        return {"n": 0, "verdict": "INSUFFICIENT"}
    p_true = np.array([float(r[0][r[1]]) for r in rows], dtype=float)
    d = -np.log(np.clip(p_true, 1e-12, None)) - UNIFORM_NLL
    mean = float(d.mean())
    sd = float(d.std(ddof=1)) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n > 1 else float("inf")
    t_stat = mean / se if se > 0 else 0.0

    grid = np.linspace(0.0, 1.0, max(2, int(lambda_grid)))
    best_lam, best_nll = 0.0, UNIFORM_NLL
    for lam in grid:
        nll = float(
            np.mean(
                [
                    -math.log(max(lam * float(r[0][r[1]]) + (1.0 - lam) / N_DIGITS, 1e-12))
                    for r in rows
                ]
            )
        )
        if nll < best_nll:
            best_nll, best_lam = nll, float(lam)
    return {
        "n": int(n),
        "delta_nll": mean,
        "t": float(t_stat),
        "se": float(se),
        "lambda": best_lam,
        "nll_at_best": float(best_nll),
    }


def collect_evidence(cfg: dict | None = None) -> dict | None:
    """生产入口：读归档 + 算证据（进程内按归档 mtime 缓存）。无样本 → None。"""
    cfg = cfg or load_cfg()
    window = int(cfg.get("window", 120))
    min_periods = int(cfg.get("min_periods", 40))
    try:
        mtime = ARCHIVE_PATH.stat().st_mtime_ns
    except OSError:
        return None
    key = (mtime, window, min_periods, int(cfg.get("lambda_grid", 21)))
    if _EV_CACHE["key"] == key:
        return _EV_CACHE["ev"]
    rows = _archive_rows(window)
    ev = None
    if len(rows) >= min_periods * len(POSITIONS):
        ev = paired_evidence(rows, cfg.get("lambda_grid", 21))
        ev["verdict"] = (
            "EDGE_DETECTED"
            if (ev["delta_nll"] < 0 and ev["t"] <= float(cfg.get("edge_t", -2.0)))
            else "BELOW_GATE"
        )
    _EV_CACHE["key"] = key
    _EV_CACHE["ev"] = ev
    return ev


# ──────────────────────────────────────────────────────────────
#  门控落地
# ──────────────────────────────────────────────────────────────


def window_evidence(window: int = 30, min_periods: int = 5) -> dict | None:
    """按「最近 window 个已对账期」计算配对 ΔNLL 证据，供自学习记录/学习契约复用。

    与 :func:`collect_evidence` 的区别：不套用生产门限 ``min_periods=40``（门控要
    足够样本才敢改输出），样本少时也返回数值与裁决，便于把「当前是否真有技能」
    逐周期写进学习历史。返回 ``None`` 表示归档不可读或样本不足。
    """
    try:
        rows = _archive_rows(int(window))
        if len(rows) < int(min_periods) * len(POSITIONS):
            return None
        return paired_evidence(rows)
    except Exception as exc:  # 边界统一捕获：证据计算失败 = 无证据，不阻断主链
        logger.debug("[no_signal_gate] 窗口证据计算失败: %s", exc)
        return None


def rotation_excluded(period, pos: str, k: int, seed_text: str = "") -> list[int]:
    """确定性轮转：按期号（缺失时用模型分布的摘要）选出被排除的 ``10−k`` 个数字。

    用 sha1 而非内置 hash()：跨进程/跨平台稳定，且不受 PYTHONHASHSEED 影响。
    """
    material = f"{period}|{pos}|{k}|{seed_text}"
    h = hashlib.sha1(material.encode("utf-8")).digest()
    n_ex = max(0, N_DIGITS - int(k))
    if n_ex <= 0:
        return []
    combos = list(itertools.combinations(range(N_DIGITS), n_ex))
    return sorted(combos[int.from_bytes(h[:8], "big") % len(combos)])


def _flat_with_gap(k: int, excluded: list[int], epsilon: float) -> np.ndarray:
    """均匀 10 维分布：被排除数字低 epsilon、入选数字等量抬高，保证 argsort 恰为入选集。"""
    out = np.full(N_DIGITS, 1.0 / N_DIGITS, dtype=float)
    eps = max(0.0, float(epsilon))
    if k >= N_DIGITS or not excluded:
        return out
    drop = eps
    out[list(excluded)] = 1.0 / N_DIGITS - drop
    keep = [d for d in range(N_DIGITS) if d not in excluded]
    out[keep] = 1.0 / N_DIGITS + drop * len(excluded) / max(len(keep), 1)
    return out / out.sum()


def apply_gate(p_final, pos: str | None = None, period=None, k: int = 8,
               cfg: dict | None = None, evidence: dict | None = None):
    """对单个位置施加门控；返回 (新分布, 门控留痕信息)。

    fail-open：关闭 / 样本不足 / 输入非法 / 任何异常 → 原分布 + ``None``。
    """
    cfg = cfg or load_cfg()
    if not cfg.get("enabled", True):
        return p_final, None
    try:
        p = np.asarray(p_final, dtype=float)
        if p.ndim != 1 or p.size != N_DIGITS or not np.all(np.isfinite(p)):
            return p_final, None
        total = float(p.sum())
        if total <= 0:
            return p_final, None
        p = np.clip(p / total, 0.0, None)
        ev = evidence if evidence is not None else collect_evidence(cfg)
        if not ev:
            return p_final, {"verdict": "INSUFFICIENT"}
        info = {
            "verdict": ev.get("verdict"),
            "lambda": float(ev.get("lambda", 0.0)),
            "delta_nll": round(float(ev.get("delta_nll", 0.0)), 6),
            "t": round(float(ev.get("t", 0.0)), 4),
            "n": int(ev.get("n", 0)),
            "window": int(cfg.get("window", 120)),
            "k": int(k),
            "p_model": [round(float(x), 6) for x in p],
        }
        if ev.get("verdict") == "EDGE_DETECTED":
            lam = float(np.clip(ev.get("lambda", 1.0), 0.0, 1.0))
            out = lam * p + (1.0 - lam) / N_DIGITS
            info["excluded"] = [
                int(d) for d in np.argsort(-out, kind="stable")[k:]
            ]
            return out / out.sum(), info
        seed = "" if period is not None else ",".join(f"{x:.4f}" for x in p)
        excluded = rotation_excluded(period, pos or "na", int(k), seed)
        out = _flat_with_gap(int(k), excluded, cfg.get("flat_epsilon", 0.0012))
        info["excluded"] = [int(d) for d in excluded]
        return out, info
    except Exception as exc:  # 边界统一捕获：门控失败绝不阻断预测
        logger.debug("[no_signal_gate] 门控异常，维持原分布: %s", exc)
        return p_final, None
