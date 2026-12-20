"""假设挖掘器：机械枚举「非常规但可检验」的假设，用双段复制挡住自我欺骗。

## 为什么需要它

客户把迭代权限交给 AI 之后，真正的风险不是"想不到新点子"，而是**想到太多点子、
再从中挑一个事后看起来不错的**（多重比较 + 事后选择 = 必然出现假发现）。所以这里
把"跳出常规"定义成两件可执行的事：

1. **机械枚举，而不是人工灵感**：lag1–lag8、期号模 m、和值模 m、日期分桶、
   星期奇偶、数字模 3 等，共 24 类假设 × 5 个位置；每期轮换一个批次（默认 4 批），
   保证"每期都在挖"，成本可控。
2. **双段复制，而不是单段显著**：在**前段**（35%–70%）发现，必须在**后段**（70%–100%）
   独立复现，且方向仍为 ΔNLL<0、单侧 p≤0.05、覆盖率≥95%，才登记为 survivor。
   发现段做 BH 校正，复制段是确认性检验（不再校正）。

结论只有两种，都是有效产出：
* ``survivors`` 非空 → 该假设进入候选通道台账，交给 ``regime_policy`` 作为 FIT 证据；
* ``survivors`` 为空 → 这一批假设在样本外不成立，继续轮换挖掘下一批。

台账：``models/hypothesis_mining.json``（保留最近 N 轮）。只读数据、只写台账。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import pandas as pd

from src.core.evaluation import proper_scoring_gate as psg
from src.core.stats import bh_qvalues
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
LEDGER_PATH = Path(__file__).resolve().parents[3] / "models" / "hypothesis_mining.json"

BATCHES = 4                 # 每期只挖 1/BATCHES 的假设空间
DISCOVERY_SPAN = (0.35, 0.70)
REPLICATION_SPAN = (0.70, 1.00)
MIN_SAMPLES = 200
ALPHA = 0.05
_WARMUP = 30
_SMOOTH = 0.5


def _period_ints(df: pd.DataFrame) -> list[int]:
    out = []
    for p in df["period"].astype(str).str.replace(r"\D", "", regex=True):
        try:
            out.append(int(p))
        except ValueError:
            out.append(-1)
    return out


def candidates(df: pd.DataFrame, pos: str) -> Iterable[tuple[str, list]]:
    """机械生成某一位置的候选假设通道：名字 + 逐期取值（缺失为 None）。"""
    n = len(df)
    digits = df[pos].to_numpy(dtype=int) if pos in df.columns else np.zeros(n, dtype=int)
    prev = np.roll(digits, 1)
    prev[0] = -1
    period = _period_ints(df)

    for k in range(1, 9):
        lag = np.roll(digits, k)
        lag[:k] = -1
        yield f"lag{k}", [None if x < 0 else int(x) for x in lag]

    for m in (2, 3, 4, 5, 6, 7, 8, 9, 10):
        yield f"period_mod{m}", [None if p < 0 else p % m for p in period]

    total = df[list(POSITIONS)].sum(axis=1).to_numpy(dtype=int) if set(POSITIONS) <= set(df.columns) else None
    if total is not None:
        prev_total = np.roll(total, 1)
        prev_total[0] = -1
        for m in (3, 4, 5, 7):
            yield f"prev_sum_mod{m}", [None if x < 0 else int(x) % m for x in prev_total]

    yield "prev_digit_mod3", [None if x < 0 else int(x) % 3 for x in prev]

    dates = None
    for col in ("date", "draw_date"):
        if col in df.columns:
            dates = pd.to_datetime(df[col], errors="coerce")
            break
    if dates is not None:
        yield "day_of_month_bucket", [None if pd.isna(x) else int(x) // 5 for x in dates.dt.day]
        yield "iso_week_parity", [None if pd.isna(x) else int(x) % 2 for x in dates.dt.isocalendar().week]


def _segment_deltas(keys: list, digits: np.ndarray, start: int, end: int) -> tuple[list[float], int]:
    """仅在 [start, end) 计分的滚动样本外 ΔNLL；只用 t 之前的样本估计条件分布。"""
    counts: dict[Any, np.ndarray] = {}
    deltas: list[float] = []
    missing = 0
    for t in range(min(end, len(digits))):
        key = keys[t] if t < len(keys) else None
        if key is not None:
            bucket = counts.get(key)
            if bucket is not None and bucket.sum() >= _WARMUP and t >= start:
                probs = (bucket + _SMOOTH) / (bucket.sum() + _SMOOTH * 10)
                deltas.append(psg.delta_nll(probs, int(digits[t])) or 0.0)
            elif t >= start:
                missing += 1
            counts.setdefault(key, np.zeros(10))[int(digits[t])] += 1
        elif t >= start:
            missing += 1
    return deltas, missing


def _summarize(deltas: list[float], missing: int, min_samples: int) -> dict | None:
    if not deltas:
        return None
    summary = psg.summarize(
        len(deltas), float(np.sum(deltas)), float(np.sum(np.square(deltas))),
        alpha=ALPHA, min_samples=min_samples,
    )
    summary["coverage"] = round(len(deltas) / max(len(deltas) + missing, 1), 4)
    return summary


def mine(
    df: pd.DataFrame,
    batch: int = 0,
    batches: int = BATCHES,
    min_samples: int = MIN_SAMPLES,
    alpha: float = ALPHA,
) -> dict:
    """挖掘一个批次：发现段显著 → 复制段独立复现 → 才登记 survivor。"""
    if df is None or len(df) < 3 * _WARMUP + min_samples:
        return {"verdict": "INSUFFICIENT", "survivors": [], "n_tests": 0}
    df = df.sort_values("period").reset_index(drop=True)
    n = len(df)
    d0, d1 = int(n * DISCOVERY_SPAN[0]), int(n * DISCOVERY_SPAN[1])
    r0, r1 = int(n * REPLICATION_SPAN[0]), int(n * REPLICATION_SPAN[1])

    # 先展开全部假设（顺序稳定），按序号均匀轮换批次，保证每期覆盖的假设数相近
    pool: list[tuple[str, str, list]] = []
    for pos in POSITIONS:
        if pos not in df.columns:
            continue
        for name, keys in candidates(df, pos):
            pool.append((pos, name, keys))

    discovered: list[dict] = []
    for idx, (pos, name, keys) in enumerate(pool):
        if idx % max(int(batches), 1) != int(batch) % max(int(batches), 1):
            continue
        digits = df[pos].to_numpy(dtype=int)
        deltas, missing = _segment_deltas(keys, digits, d0, d1)
        summary = _summarize(deltas, missing, min_samples)
        if summary is None:
            continue
        discovered.append({"channel": name, "position": pos, "discovery": summary, "_keys": keys})

    if not discovered:
        return {"verdict": "NO_SURVIVOR", "survivors": [], "n_tests": 0, "n_rows": n}

    qvals = bh_qvalues([float(d["discovery"]["p_value"]) for d in discovered])
    for d, q in zip(discovered, qvals):
        d["discovery"]["q_value"] = round(float(q), 6)
        d["discovery_pass"] = bool(
            d["discovery"]["verdict"] == "ACCEPT"
            and float(q) <= alpha
            and d["discovery"]["coverage"] >= 0.95
        )

    survivors: list[dict] = []
    for d in discovered:
        if not d["discovery_pass"]:
            continue
        deltas, missing = _segment_deltas(d["_keys"], df[d["position"]].to_numpy(dtype=int), r0, r1)
        rep = _summarize(deltas, missing, min_samples)
        if rep is None:
            continue
        rep_pass = bool(
            rep["verdict"] == "ACCEPT" and rep["coverage"] >= 0.95 and (rep["delta_nll"] or 0) < 0
        )
        if rep_pass:
            survivors.append(
                {
                    "channel": d["channel"],
                    "position": d["position"],
                    "discovery": {k: v for k, v in d["discovery"].items() if k != "_keys"},
                    "replication": rep,
                }
            )

    return {
        "generated_at": now_utc8().isoformat(),
        "verdict": "SURVIVOR_FOUND" if survivors else "NO_SURVIVOR",
        "batch": int(batch),
        "batches": int(batches),
        "n_rows": n,
        "n_tests": len(discovered),
        "survivors": survivors,
    }


def run_cycle(
    df: pd.DataFrame | None = None,
    path: Path | None = None,
    keep: int = 60,
    miner: Callable[..., dict] = mine,
) -> dict:
    """每期一次：读取游标 → 挖下一批 → 追加台账 → 游标 +1。"""
    if df is None:
        from src.core.data.collector import PL5DataCollector

        df = PL5DataCollector().load_processed_data()
    p = Path(path) if path else LEDGER_PATH
    history: list = []
    try:
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            history = raw if isinstance(raw, list) else [raw]
    except Exception as exc:  # 边界统一捕获：台账不可读按空历史处理
        logger.warning(f"[假设挖掘] 台账读取失败(按空历史): {exc}")
        history = []

    batch = int((history[-1].get("batch", -1) + 1) % BATCHES) if history else 0
    report = miner(df, batch=batch)
    report["batch"] = batch
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, (history + [report])[-int(keep):])
    except Exception as exc:  # 边界统一捕获：写失败不阻断，但必须留痕
        logger.warning(f"[假设挖掘] 台账写入失败(结果仍返回): {exc}")
    logger.info(
        "[假设挖掘] batch=%s/%s tests=%s verdict=%s survivors=%s",
        batch, BATCHES, report.get("n_tests"), report.get("verdict"),
        [s.get("channel") for s in report.get("survivors", [])],
    )
    return report


__all__ = ["BATCHES", "candidates", "mine", "run_cycle"]
