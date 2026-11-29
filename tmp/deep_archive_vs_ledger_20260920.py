# -*- coding: utf-8 -*-
"""深挖：archive(命中源) vs 台账冻结候选 的逐模型/时间/特征差异，定位漂移层级。"""
import json

ARCH = r"f:\PL5\data\archive\prediction_archive.json"
REPLAY = r"f:\PL5\logs\experience_replay\prediction_records.jsonl"
POS = ["wan", "qian", "bai", "shi", "ge"]
PERIODS = ["2026232", "2026234"]

arch = json.loads(open(ARCH, encoding="utf-8").read())
snap = {}
with open(REPLAY, encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        if r.get("kind") == "prediction":
            snap[int(r["target_period"])] = r

for sp in PERIODS:
    per = int(sp)
    a = arch.get(sp)
    s = snap.get(per)
    if not a or not s:
        print(f"{sp}: arch={bool(a)} snapshot={bool(s)}  -> 跳过")
        continue
    print("=" * 100)
    print(f"期号 {sp}  archive.predicted_at={a.get('predicted_at')}  台账快照.recorded_at={s.get('recorded_at')}")
    mi = a.get("model_info") or {}
    print(f"archive model_info: version={mi.get('model_version')} features={mi.get('feature_count')} "
          f"sel={mi.get('feature_selection_method')} strategy_driven={mi.get('strategy_driven')}")
    print(f"archive strategy={a.get('strategy')}")
    print(f"台账 feature_groups={s.get('feature_groups')}  contract特征数={len((s.get('contract_used') or {}).get('feature_cols') or [])}")
    # 逐模型对比
    print(f"{'pos':<5}| {'archive top_k':<22}| {'台账 ensemble':<22}| model_top_k一致? | fused_probs head")
    for p in POS:
        ap = (a.get("predictions") or {}).get(p) or {}
        sp_ens = (s.get("per_strategy_topk") or {}).get("ensemble") or {}
        amk = ap.get("model_top_k") or {}
        smk = (s.get("per_model_topk") or {}).get(p) or {}
        same_models = (sorted(amk) == sorted(smk)) and all(
            amk.get(m) == smk.get(m) for m in amk if m in smk
        )
        fp = (ap.get("fused_probs") or [])[:4]
        print(f"{p:<5}| {'['+','.join(map(str, ap.get('top_k') or []))+']':<22}| "
              f"{'['+','.join(map(str, sp_ens or []))+']':<22}| {same_models!s:<18}| {[round(x,4) for x in fp]}")
        # 详细 diff
        for m in sorted(set(amk) | set(smk)):
            if amk.get(m) != smk.get(m):
                print(f"     ^model {m}: archive={amk.get(m)} 台账={smk.get(m)}")
    # 命中核对（重算 archive 候选）
    act = a.get("actual") or {}
    hr = a.get("hits") or {}
    print("archive hits:", {p: hr.get(p) for p in POS})
    recalc = {}
    for p in POS:
        tk = (a.get("predictions") or {}).get(p, {}).get("top_k") or []
        recalc[p] = {"top8": int(act.get(p) in tk[:8]), "top5": int(act.get(p) in tk[:5]),
                     "top3": int(act.get(p) in tk[:3])}
    print("archive 重算 vs 记账:", {p: (recalc[p], {"top8": hr[p]["top8"], "top5": hr[p]["top5"], "top3": hr[p]["top3"]}) for p in POS if hr.get(p)})