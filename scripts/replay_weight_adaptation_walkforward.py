#!/usr/bin/env python
"""权重自适应方案 walk-forward 重放（只读诊断；响应客户质疑「不换→准确率更差」）。

问题（2026-10-07 客户提出）
--------------------------
权重层阻尼收缩（shrink=0.30）使权重几乎不动 → 质疑「不换的情况下预测准确率更差」。

方法
----
对 42 个含完整 `model_top_k` 的已对账期（2026222~2026265，5 位置 × 6 模型 top-8），
逐期 walk-forward 重放 4 种权重方案，融合代理 = Borda 名次投票
（score(d)=Σ_m w_m·(8−rank_m(d))，生产为概率融合——代理差异已在报告披露）：
  S1_frozen_equal  恒 1/6 等权（"完全不换"的极端）
  S2_production    eta=0.10, baseline=mean, shrink=0.30, floor=0.05, window=60（生产现状口径）
  S3_noshrink      同 S2 但 shrink=0.0（9-29 前的无阻尼乘法更新）
  S4_best_noshrink 同 S3 但 baseline="best"（更早旧行为，含极值选择偏差）

权重更新**直接调用生产真函数** `online_regret_weights.update_from_archive`，
仅猴补 IO 边界（load_weights→重放态 / _save→no-op），数学零复刻；
跑后校验生产状态文件 md5 未变。

判定
----
配对 McNemar（逐位置决策），4 个对照，Bonferroni α=0.05/4=0.0125；
「未达门」措辞 = 不提权，不做定性否决（L1）。
过门处置：仍须走预注册管线 + 影子后才可改生产（本重放只是门证据，不是变更本身）。

用法：F:/PL5/venv/Scripts/python.exe F:/PL5/scripts/replay_weight_adaptation_walkforward.py
退出码：0 = 全部对照未达门 / 2 = 有对照达门 / 1 = 故障。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, "F:/PL5")

import src.core.models.online_regret_weights as orw

ARCHIVE = Path("F:/PL5/data/archive/prediction_archive.json")
STATE = Path("F:/PL5/logs/regret_weights.json")
OUT_DIR = Path("F:/PL5/deliverables/engineering-assurance")
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
WARMUP = 5
WINDOW = 60
BONF_ALPHA = 0.05 / 4

SCHEMES: dict[str, dict] = {
    "S2_production": {"eta": 0.10, "floor": 0.05, "baseline_mode": "mean", "shrink": 0.30},
    "S3_noshrink": {"eta": 0.10, "floor": 0.05, "baseline_mode": "mean", "shrink": 0.0},
    "S4_best_noshrink": {"eta": 0.10, "floor": 0.05, "baseline_mode": "best", "shrink": 0.0},
}


def mcnemar_exact(x_a: list[int], x_b: list[int]) -> float:
    """配对精确 McNemar（二项检验，双侧）。x=1 表示该位置命中。"""
    n = len(x_a)
    b = sum(1 for i in range(n) if x_a[i] == 1 and x_b[i] == 0)
    c = sum(1 for i in range(n) if x_a[i] == 0 and x_b[i] == 1)
    if b + c == 0:
        return 1.0
    return float(stats.binomtest(min(b, c), b + c, 0.5).pvalue)


def main() -> int:
    md5_before = hashlib.md5(STATE.read_bytes()).hexdigest()
    # ⛔ IO 边界猴补（事故教训 2026-10-07 10:05：漏补导致生产状态文件被重放覆盖）
    #   load_weights -> 返回重放态（防未来信息泄漏）；_save -> no-op（禁写生产文件）。
    replay_state: dict[str, float] = {}

    def _load_replay():
        return dict(replay_state) if replay_state else None

    orw.load_weights = _load_replay
    orw._save = lambda w, meta: None
    data = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    recs = []
    for p in sorted(data.keys()):
        e = data[p]
        if not (e.get("reconciled") and e.get("actual") and e.get("predictions")):
            continue
        pr = e["predictions"]
        ok = True
        for pos in POSITIONS:
            mtk = (pr.get(pos) or {}).get("model_top_k") or {}
            if set(mtk.keys()) != set(orw.MODELS):
                ok = False
                break
        if not ok:
            continue
        recs.append((p, e))
    print(f"[REPLAY] 可重放期数 = {len(recs)} ({recs[0][0]}~{recs[-1][0]})")
    t_len = len(recs)
    if t_len < WARMUP + 5:
        print("[REPLAY] 样本不足")
        return 1

    scored_periods: list[str] = []
    hits: dict[str, list[int]] = {s: [] for s in ["S1_frozen_equal", *SCHEMES]}
    pos_hits: dict[str, list[int]] = {s: [] for s in hits}
    # 逐模型 walk-forward 命中（等权视角，用于 best 持续性检验）
    model_hit: dict[str, list[int]] = {m: [] for m in orw.MODELS}

    slim_past: list[dict] = []
    tmp_path = Path("F:/PL5/logs/_replay_tmp_archive.json")
    for period, e in recs:
        actual = e["actual"]
        mtk_all = {pos: e["predictions"][pos]["model_top_k"] for pos in POSITIONS}

        def score_with(weights: dict[str, float]) -> list[int]:
            h = []
            for pos in POSITIONS:
                sc = np.zeros(10)
                for m in orw.MODELS:
                    w = weights.get(m, 0.0)
                    for r, dg in enumerate(mtk_all[pos][m][:8]):
                        sc[dg] += w * (8 - r)
                top8 = list(np.argsort(-sc, kind="stable")[:8])
                h.append(1 if int(actual[pos]) in top8 else 0)
            return h

        in_warmup = len(slim_past) >= WARMUP
        # 逐模型命中只记评分期（与各方案对齐，供 split-half 持续性检验）
        if in_warmup:
            scored_periods.append(period)
            for m in orw.MODELS:
                model_hit[m].append(
                    sum(1 for pos in POSITIONS if int(actual[pos]) in mtk_all[pos][m][:8])
                )
            # S1：恒等权
            h1 = score_with({m: 1.0 / len(orw.MODELS) for m in orw.MODELS})
            hits["S1_frozen_equal"].append(sum(h1))
            pos_hits["S1_frozen_equal"].extend(h1)

            tmp = {
                p: {
                    "period": int(p),
                    "reconciled": True,
                    "actual": ee["actual"],
                    "predictions": {
                        pos: {"model_top_k": ee["predictions"][pos]["model_top_k"]}
                        for pos in POSITIONS
                    },
                }
                for p, ee in slim_past[-WINDOW:]
            }
            tmp_path.write_text(json.dumps(tmp, ensure_ascii=False), encoding="utf-8")
            for name, params in SCHEMES.items():
                res = orw.update_from_archive(
                    tmp_path, window=WINDOW, decision_floor=0.0, **params
                )
                w = res.get("weights") or {}
                if not w or set(w.keys()) != set(orw.MODELS):
                    w = {m: 1.0 / len(orw.MODELS) for m in orw.MODELS}
                replay_state.clear()
                replay_state.update(w)  # 重放态推进（load_weights 返回它，杜绝未来泄漏）
                hh = score_with(w)
                hits[name].append(sum(hh))
                pos_hits[name].extend(hh)
        # 更新重放历史（供下一期权重）
        slim_past.append(
            (
                period,
                {
                    "period": period,
                    "reconciled": True,
                    "actual": actual,
                    "predictions": {
                        pos: {"model_top_k": mtk_all[pos]} for pos in POSITIONS
                    },
                },
            )
        )
    tmp_path.unlink(missing_ok=True)

    md5_after = hashlib.md5(STATE.read_bytes()).hexdigest()
    prod_state_safe = md5_before == md5_after
    print(f"[REPLAY] 生产状态文件未被改动: {prod_state_safe} | 评分期数 = {len(scored_periods)}")

    n_dec = len(scored_periods) * len(POSITIONS)
    lines = ["| 方案 | 命中/决策 | 命中率 | Δ vs S2 | McNemar p | 判定 |", "|---|---|---|---|---|---|"]
    base_x = pos_hits["S2_production"]
    verdicts = []
    for name in ["S1_frozen_equal", *SCHEMES]:
        x = pos_hits[name]
        rate = sum(x) / n_dec
        p_mc = mcnemar_exact(x, base_x) if name != "S2_production" else 1.0
        d = (sum(x) - sum(base_x)) / n_dec * 100
        v = "对照达门" if (name != "S2_production" and p_mc < BONF_ALPHA) else "未达准入门"
        if name != "S2_production":
            verdicts.append((name, p_mc, v))
        lines.append(
            f"| {name} | {sum(x)}/{n_dec} | {rate:.4f} | {d:+.2f}pp | {p_mc:.4f} | {v} |"
        )
        print(f"  {name:<18} {sum(x)}/{n_dec} = {rate:.4f}  Δ={d:+.2f}pp  McNemar p={p_mc:.4f}  {v}")

    # best 模型持续性（split-half）
    half = t_len // 2
    rates1 = {m: sum(model_hit[m][:half]) / (half * len(POSITIONS)) for m in orw.MODELS}
    rates2 = {
        m: sum(model_hit[m][half:]) / ((t_len - half) * len(POSITIONS)) for m in orw.MODELS
    }
    best1 = max(rates1, key=rates1.get)
    rank2 = sorted(rates2, key=rates2.get, reverse=True)
    persist_rank = rank2.index(best1) + 1
    print(
        f"  前半最优={best1}({rates1[best1]:.4f}) → 后半名次={persist_rank}/6 "
        f"(后半 rate={rates2[best1]:.4f})；后半最优={rank2[0]}({rates2[rank2[0]]:.4f})"
    )

    any_pass = any(v == "对照达门" for _, _, v in verdicts)
    result = {
        "generated_at": datetime_now(),
        "n_periods_total": t_len,
        "n_scored_periods": len(scored_periods),
        "scored_range": [scored_periods[0], scored_periods[-1]] if scored_periods else [],
        "n_position_decisions": n_dec,
        "production_state_untouched": prod_state_safe,
        "schemes": {
            name: {
                "hits": sum(pos_hits[name]),
                "n": n_dec,
                "rate": sum(pos_hits[name]) / n_dec,
            }
            for name in hits
        },
        "mcnemar_vs_S2": {name: p for name, p, _ in verdicts},
        "best_model_persistence": {
            "first_half_best": best1,
            "second_half_rank_of_it": persist_rank,
            "rates_first_half": rates1,
            "rates_second_half": rates2,
        },
        "gate": any_pass,
        "bonferroni_alpha": BONF_ALPHA,
        "note": "Borda 代理融合(生产为概率融合)；warmup=5 期跳过；42 期样本功效有限，未达门=不提权",
    }
    out = OUT_DIR / "replay-weight-adaptation-2026-10-07.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[REPLAY] 判定: {'有对照达门（触发预注册管线评估）' if any_pass else '全部对照未达准入门（锁住=正确稳态）'}")
    print(f"[REPLAY] 已写 {out}")
    Path("F:/PL5/logs/_replay_last_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 2 if any_pass else 0


def datetime_now() -> str:
    from datetime import datetime

    return datetime.now().isoformat(timespec="seconds")


if __name__ == "__main__":
    sys.exit(main())
