# -*- coding: utf-8 -*-
"""② 待办收口：`p_voted` 权重是否过度的**单假设 + 家族最大统计量**复检（只读）。

为什么不能直接拿「fused_only p=0.044」当结论
    那个 p 是 **12 个候选里挑最小** 得到的。事后挑最优再按单检验 α 判定，就是把
    「多重比较」洗成「单假设」——正是 forking paths。正确做法有两条：
      (a) 预注册后用**新数据**检验（本轮做不到，需样本外）；
      (b) 用**家族最大统计量（max-stat）**做 FWER 校正——直接回答
          「12 个候选里最好的那个，整体上是真效应还是抽样噪声」。
    本脚本做 (b)，并把 (a) 的条件（MDE / 所需期数）一并算出来。

方法
    12 个消融变体共用同一批 68 期样本 ⇒ 差异高度相关。故用**联合符号翻转**：
    每期对所有候选同时乘同一个 ±1（保持候选间相关结构），重算 12 个候选的
    平均 NLL 改善量，取最大值构造零分布；观测值同样是 12 个候选的最大值。
    p_fwer = (1 + #{null_max ≥ obs_max}) / (n_perm + 1)。

输出
    logs/pvoted_single_hypothesis.json
退出码
    0 = 未达门（保留观察）　2 = 达门（建议降权，需影子后执行）　3 = 无法判定
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from model_capability_pruning_audit import ablations  # noqa: E402

from src.core.evaluation.weight_set_evaluator import load_records  # noqa: E402
from src.core.models.model_inference_calibration import active_signature  # noqa: E402

ALPHA = 0.05


def main(n_perm: int = 20000, seed: int = 20261024) -> int:
    recs = load_records()
    sig = active_signature()
    units = ablations(recs, sig)
    base = np.asarray(units["__baseline__"]["period_nll"], dtype=float)
    names = [k for k in units if k != "__baseline__"]
    # 改善量：基线 NLL − 变体 NLL（>0 表示移除/替换后更好）
    imp = np.column_stack([
        base - np.asarray(units[k]["period_nll"], dtype=float) for k in names
    ])                                            # (n_period, n_candidates)
    n_period, n_cand = imp.shape
    obs = imp.mean(axis=0)
    j_best = int(np.argmax(obs))
    obs_max = float(obs[j_best])

    rng = np.random.default_rng(seed)
    null_max = np.empty(n_perm)
    for b in range(n_perm):
        signs = rng.choice(np.array([-1.0, 1.0]), size=(n_period, 1))
        null_max[b] = float((imp * signs).mean(axis=0).max())
    p_fwer = float((1 + int((null_max >= obs_max).sum())) / (n_perm + 1))

    # 单检验 p（仅供对照，不用于判定）
    p_single = {}
    for j, k in enumerate(names):
        d = imp[:, j]
        signs = rng.choice(np.array([-1.0, 1.0]), size=(n_perm, n_period))
        null = (signs * d).mean(axis=1)
        p_single[k] = float((1 + int((null >= d.mean()).sum())) / (n_perm + 1))

    # 功效：要把 ΔNLL=obs_max 检出到 80%，需要多少期
    se = float(imp[:, j_best].std(ddof=1) / math.sqrt(n_period))
    z_a, z_b = 1.959963985, 0.8416212336
    mde_now = (z_a + z_b) * se
    n_needed = int(math.ceil(((z_a + z_b) * imp[:, j_best].std(ddof=1) / obs_max) ** 2)) \
        if obs_max > 0 else None

    verdict = ("达门（建议降权，需影子后执行）" if p_fwer < ALPHA
               else "未达门（保留观察；预注册后等样本外复检）")

    out = {
        "schema": "pvoted_single_hypothesis.v1",
        "n_periods": n_period,
        "n_candidates": n_cand,
        "candidates": names,
        "observed_improvement_nll": {k: round(float(v), 6) for k, v in zip(names, obs)},
        "best_candidate": names[j_best],
        "best_improvement_nll": round(obs_max, 6),
        "single_test_p": {k: round(v, 5) for k, v in p_single.items()},
        "max_stat_p_fwer": round(p_fwer, 5),
        "n_perm": n_perm,
        "power": {
            "se_of_improvement": round(se, 6),
            "mde80_now": round(mde_now, 6),
            "periods_needed_for_80pct": n_needed,
            "note": ("ΔNLL 小于 mde80_now 时本期数有 >20% 概率检不出" if obs_max < mde_now
                     else "观测效应已高于 MDE，功效充足"),
        },
        "verdict": verdict,
        "decision_rule": "p_fwer<0.05 才可降 p_voted 权重；否则按 KEEP-3 保留并预注册待样本外",
    }
    (ROOT / "logs").mkdir(exist_ok=True)
    (ROOT / "logs" / "pvoted_single_hypothesis.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "n_periods": n_period, "n_candidates": n_cand,
        "best": names[j_best], "best_dNLL": round(obs_max, 6),
        "p_single_fused_only": p_single.get("fused_only"),
        "p_single_voted_only": p_single.get("voted_only"),
        "p_fwer": round(p_fwer, 5),
        "mde80": round(mde_now, 6),
        "periods_needed": n_needed,
        "verdict": verdict,
    }, ensure_ascii=False, indent=2))
    return 2 if p_fwer < ALPHA else 0


if __name__ == "__main__":
    raise SystemExit(main())
