#!/usr/bin/env python3
"""verify_selflearn_pattern_null.py — 智能自学习「数据模式/形态」检测器的零假设验伪。

客户质疑：「数据变化的模式和形态特征这类比较简单的总应该多多少少学到一点点吧」。

本脚本用**纯均匀随机数字**（i.i.d. 零假设，即"没有任何模式可学"）喂**真实生产函数**，
实测各检测器的阳性率。若在纯随机上仍报出大量"模式"，则证明它学到的 = 噪声。

检验对象（均为生产真实函数，禁止复刻实现）：
  A. src/core/analysis/changepoint_ledger.py:180  _post_verify        —— 变点突破口甄别
  B. src/core/analysis/local_state_kinetics.py:147 evaluate_signature  —— 局部状态动能延续

只读，不写任何生产文件。
"""
from __future__ import annotations

import collections
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core.analysis import changepoint_ledger as cpl  # noqa: E402
from src.core.analysis import local_state_kinetics as lsk  # noqa: E402

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
SEED = 20261006


# ─────────────────────────────────────────────────────────────────────────────
# A. 变点突破口甄别：_post_verify
# ─────────────────────────────────────────────────────────────────────────────
def null_changepoint(trials: int = 3000, n: int = 1200, win: int = 20, k: int | None = None):
    """完整复现生产流程：窗口内挑「超频数字」→ 关闭后 K 期回测 → _post_verify 判 verdict。

    零假设：数字纯均匀随机 ⇒ 后续 K 期任一数字频率期望恒 = 0.10，
    与「前段是否被检出超频」完全无关。故 continue 比例即为真实误报率。
    """
    if k is None:
        k = cpl._POST_VERIFY_K
    rng = np.random.default_rng(SEED)
    verdicts = collections.Counter()

    for _ in range(trials):
        # 纯均匀随机的一位数字序列（模拟某位置的历史）
        col = rng.integers(0, 10, size=n).tolist()
        # 事件在 [0, n-k-1) 之间随机关闭
        close_idx = int(rng.integers(win, n - k - 1))
        # —— 生产口径：在关闭点之前的窗口内挑「超频数字」（频率高于均匀 0.10 者）
        seg_win = col[close_idx - win: close_idx]
        cnt = collections.Counter(seg_win)
        over = sorted(d for d, c in cnt.items() if c / win > 0.10)
        if not over:
            continue  # 该窗口无超频数字 → 生产上不会开事件
        event = {"position": "wan", "over_digits": over, "close_index": close_idx}
        res = cpl._post_verify(event, list(range(n)), {"wan": col})
        verdicts[res.get("verdict", "?")] += 1

    tot = sum(verdicts.values())
    print("=" * 78)
    print("【A】变点突破口甄别 _post_verify （changepoint_ledger.py:180）")
    print("=" * 78)
    print(f"  零假设: 纯均匀随机数字, trials={trials}, N={n}, 事件窗 win={win}, 回测 K={k}")
    print(f"  判据: continue 阈值 mean_freq > {cpl._CONTINUE_THRESHOLD} "
          f"/ revert < {cpl._REVERT_THRESHOLD}")
    print()
    print("  verdict 分布（纯随机下）:")
    for v, c in verdicts.most_common():
        print(f"    {v:<10s}  {c:>5d}  {100.0*c/tot:6.2f}%")
    cont = verdicts.get("continue", 0)
    print()
    print(f"  >>> 纯随机下「突破口候选 continue」率 = {100.0*cont/tot:.2f}%")
    print("      （无任何真实结构可学时，仍有该比例被判为「疑似真结构」）")
    return 100.0 * cont / tot


# ─────────────────────────────────────────────────────────────────────────────
# B. 局部状态动能延续：evaluate_signature
# ─────────────────────────────────────────────────────────────────────────────
def null_lsk(trials: int = 400, n: int = 1200, cfg: dict | None = None):
    """纯随机二进制序列（parity）喂 evaluate_signature，统计延续条件与 band 分布。

    零假设：序列可交换 ⇒ 当前动能在「同类状态条件分布」中的分位均匀分布，
    故 P(延续条件满足) 应恒 ≈ 1 - continuation_pct，与数据内容无关（分位数自指）。
    """
    cfg = dict(lsk.DEFAULT_CFG if cfg is None else cfg)
    rng = np.random.default_rng(SEED + 1)
    bands = collections.Counter()
    cont_true = 0
    cont_tot = 0
    prs = []

    for _ in range(trials):
        b = rng.integers(0, 2, size=n).astype(float)   # 纯随机奇偶
        # 取序列末端的当前状态与连长（生产口径：对「当下」评估）
        cur_state = int(b[-1])
        run = 1
        for i in range(n - 2, -1, -1):
            if int(b[i]) == cur_state:
                run += 1
            else:
                break
        for min_run in cfg["min_run_options"]:
            if run < min_run:
                continue
            res = lsk.evaluate_signature(b, cur_state, run, int(min_run), cfg)
            if res.get("analogue_n", 0) == 0:
                continue
            kin = res.get("kinetics") or {}
            for _w, kv in kin.items():
                if "band" in kv:
                    bands[kv["band"]] += 1
                if kv.get("percentile_now") is not None:
                    prs.append(float(kv["percentile_now"]))
            cont = res.get("continuation") or {}
            sat = cont.get("satisfied")
            if sat is not None:  # None = 样本不足不判定
                cont_tot += 1
                cont_true += bool(sat)

    print()
    print("=" * 78)
    print("【B】局部状态动能延续 evaluate_signature （local_state_kinetics.py:147）")
    print("=" * 78)
    print(f"  零假设: 纯随机奇偶序列, trials={trials}, N={n}, "
          f"windows={cfg['kinetic_windows']}, continuation_pct={cfg['continuation_pct']}")
    print()
    bt = sum(bands.values())
    print("  band 分布（纯随机下）:")
    for v, c in bands.most_common():
        print(f"    {v:<14s} {c:>5d}  {100.0*c/bt:6.2f}%")
    if cont_tot:
        rate = 100.0 * cont_true / cont_tot
        print()
        print(f"  >>> 纯随机下「延续条件满足」率 = {rate:.2f}%")
        print(f"      理论值（分位数自指）= {100.0*(1-cfg['continuation_pct']):.2f}%")
    if prs:
        arr = np.asarray(prs, dtype=float)
        print()
        print(f"  分位数自指校验: percentile_now 均值={arr.mean():.4f} "
              f"(若≈0.5则当前值在条件分布中无位置偏向 ⇒ 纯描述)")
        print(f"    分位标准差={arr.std(ddof=1):.4f}  (均匀分布理论 std=0.2887)")
    return (100.0 * cont_true / cont_tot) if cont_tot else float("nan")


def main() -> int:
    print()
    print("#" * 78)
    print("# 智能自学习「数据模式/形态」检测器 —— 零假设（i.i.d. 纯随机）验伪")
    print("# 结论口径：纯随机下的阳性率 = 该检测器的真实误报率 = 它「学到」的噪声量")
    print("#" * 78)
    print()
    a = null_changepoint()
    b = null_lsk()
    print()
    print("=" * 78)
    print("【汇总】")
    print("=" * 78)
    print(f"  A 变点突破口 continue 误报率      : {a:6.2f}%")
    print(f"  B 局部状态动能「延续满足」率        : {b:6.2f}%"
          f"  (理论 {100.0*(1-lsk.DEFAULT_CFG['continuation_pct']):.2f}%)")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
