#!/usr/bin/env python3
"""科研平台骨架端到端冒烟（只读真实数据，不污染生产台账）。

验证: 逻辑注册 -> 特征组合 -> 三重门(experiment_runner) -> 记录 -> 台账回环。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.research import (
    FeatureCombo,
    append_record,
    list_logics,
    load_ledger,
    run_experiment,
    summary,
)


def main():
    print("=== 1) 已注册逻辑 ===")
    for s in list_logics():
        print(f"  - {s.name}: tags={s.tags}")

    print("\n=== 2) 加载真实历史(截断最近 1500 期以加速冒烟) ===")
    hist = PL5DataCollector().load_processed_data().sort_values("period").reset_index(drop=True)
    hist = hist.tail(1500).reset_index(drop=True)
    print(f"  periods={len(hist)}, range={hist['period'].iloc[0]}..{hist['period'].iloc[-1]}")

    print("\n=== 3) 运行实验 (k=8, 含第四道门 置换零分布 n_perm=200) ===")
    recs = []
    for name in ("empirical_frequency", "recency_weighted_frequency"):
        rec = run_experiment(
            hypothesis=f"smoke:{name}",
            logic_name=name,
            combo=FeatureCombo(name="(none)"),
            history_df=hist,
            k=8,
            train_window=300,
            step=30,
            perm_enabled=True,
            n_perm=200,
            perm_seed=12345,
            perm_alpha=0.05,
        )
        recs.append(rec)
        print(f"  [{name}] verdict={rec.verdict} edge={rec.edge_detected}")
        print(f"      OOS hit={ {k: round(v,4) for k,v in rec.oos_hit_rate.items()} }")
        print(f"      pvals={ {k: round(v,4) for k,v in rec.pvals.items()} }")
        print(f"      perm_n={rec.perm_n} p_perm={rec.p_perm:.4f} perm_passed={rec.perm_passed}")

    print("\n=== 4) 台账读写回环(临时文件, 不碰 logs/research_ledger.jsonl) ===")
    tmp = os.path.join(tempfile.gettempdir(), "pl5_research_ledger_smoke.jsonl")
    import src.research.research_ledger as rl

    rl.LEDGER_PATH = tmp
    for r in recs:
        append_record(r)
    led = load_ledger()
    print(f"  ledger rows={len(led)}")
    print(f"  summary={json.dumps(summary(), ensure_ascii=False)}")
    os.remove(tmp)
    print("  temp ledger cleaned.")

    print("\n=== 5) 第四道门(置换零分布)健全性校验 ===")
    # 字段存在性 + p_perm 落在 [0,1] + 决策逻辑一致性
    ok_perm = True
    for r in recs:
        if not (0.0 <= r.p_perm <= 1.0):
            ok_perm = False
            print(f"  FAIL p_perm 越界: {r.p_perm}")
        if r.perm_passed and not (r.p_perm < 0.05):
            ok_perm = False
            print(f"  FAIL perm_passed 与 p_perm 矛盾: {r.logic}")
        # 第四门未通过时 verdict 必须诚实降级为 BELOW_GATE 且 edge_detected=False
        if r.edge_detected and "EDGE_DETECTED" not in r.verdict:
            ok_perm = False
            print(f"  FAIL edge_detected 与 verdict 矛盾: {r.logic}")
    print(f"  字段/区间/决策一致性 = {'PASS' if ok_perm else 'FAIL'}")

    print("\nSMOKE_OK" if ok_perm else "\nSMOKE_FAIL")


if __name__ == "__main__":
    main()
