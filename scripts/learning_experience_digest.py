"""期级学习经验纪要生成器（只读 · 幂等 · 不接主链）。

按客户定义的四步对账链，为每期生成一条结构化经验：
  步骤1 覆盖对账：该位置预测 Top-8 是否包含实际开奖号码（含名次）
  步骤2 排位对账：实际号码在其 Top-8 中的名次、该位概率、与第 1 名的概率差
  步骤3 参数合理性：本期训推参数快照 + 结果 → 合理性/缺陷诊断（缺快照则显式标 MISSING）
  步骤4 经验纪要：本期教训 + 近 N 期累积模式（连失、miss 名次分布、边缘 vs 彻底落空）

数据源（全部只读）：
  data/archive/prediction_archive.json      预测(含 top_k/fused_probs/model_top_k) + actual + hits
  models/best_hyperparams.json              超参当前值（非期级快照）
  models/adaptive_lr_state.json             唯一带 cycle 的参数记录
  models/self_evolution_log.json            自进化决策（策略/lr/explored）

产物：
  logs/learn_digest/experience.jsonl        逐期经验（机器可读，按期幂等覆盖）
  logs/learn_digest/DIGEST.md               人类可读纪要（最近 20 期 + 累积教训）
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(r"F:\PL5")
ARCH = ROOT / "data" / "archive" / "prediction_archive.json"
HP = ROOT / "models" / "best_hyperparams.json"
LR = ROOT / "models" / "adaptive_lr_state.json"
SE = ROOT / "models" / "self_evolution_log.json"
OUT_DIR = ROOT / "logs" / "learn_digest"
JSONL = OUT_DIR / "experience.jsonl"
MD = OUT_DIR / "DIGEST.md"

POS = ["wan", "qian", "bai", "shi", "ge"]
POS_CN = {"wan": "万", "qian": "千", "bai": "百", "shi": "十", "ge": "个"}
MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
ROLL = 30  # 累积观察窗口


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


# χ² 临界值（df=7）：0.05 → 14.067，0.01 → 18.475
CHI2_CRIT_DF7_005 = 14.067
CHI2_CRIT_DF7_001 = 18.475  # 5 位做 Bonferroni(5) ⇒ α=0.01


def chi2_uniform(obs: list[int]) -> tuple[float | None, float]:
    """名次 8 桶 vs 均匀分布的 χ²（df=7）。返回 (统计量, 0.05 临界值)。"""
    n = sum(obs)
    if n == 0:
        return None, CHI2_CRIT_DF7_005
    exp = n / len(obs)
    chi = sum(((o - exp) ** 2) / exp for o in obs)
    return round(chi, 3), CHI2_CRIT_DF7_005


def is_seq_order(tk: list) -> bool:
    """top_k 是否为连续升/降序 —— 概率序不应如此，出现即为模型退化输出。"""
    if len(tk) < 8:
        return False
    asc = all(tk[i] + 1 == tk[i + 1] for i in range(len(tk) - 1))
    desc = all(tk[i] - 1 == tk[i + 1] for i in range(len(tk) - 1))
    return asc or desc


def _rank_of(actual_digit: int, top_k: list[int], fused: list[float]) -> dict:
    """实际号码在 Top-8 中的名次(1..8)；未入则 rank=None 且 in_top8=False。"""
    if actual_digit in top_k:
        r = top_k.index(actual_digit) + 1
        prob = None
        if fused and len(fused) >= 10 and actual_digit < len(fused):
            prob = fused[actual_digit]
        top1_digit = top_k[0] if top_k else None
        top1_prob = fused[top1_digit] if (fused and top1_digit is not None and top1_digit < len(fused)) else None
        return {
            "in_top8": True,
            "rank": r,
            "prob": round(prob, 5) if prob is not None else None,
            "top1_digit": top1_digit,
            "top1_prob": round(top1_prob, 5) if top1_prob is not None else None,
            "gap_pp": round((prob - top1_prob) * 100, 3) if (prob is not None and top1_prob is not None) else None,
            "edge": r >= 7,  # 名次落在 7~8 = 边缘命中
        }
    return {
        "in_top8": False,
        "rank": None,
        "prob": None,
        "top1_digit": top_k[0] if top_k else None,
        "top1_prob": None,
        "gap_pp": None,
        "edge": False,
    }


def build_param_index():
    """期级参数索引：adaptive_lr 的 cycle 记录 + 当前超参（标注非快照）。"""
    lr_state = _load(LR, {})
    hp = _load(HP, {})
    se = _load(SE, [])

    by_cycle = {}
    for rec in (lr_state.get("feedback_history") or []):
        try:
            c = int(str(rec.get("cycle")))
        except Exception:
            continue
        by_cycle.setdefault(c, rec)  # 每期 5 条(逐位置)，取首条即同一组超参

    by_se = {}
    if isinstance(se, list):
        for rec in se:
            try:
                c = int(str(rec.get("cycle")))
            except Exception:
                continue
            by_se[c] = rec

    cur_hp = ((hp.get("best_config") or {}).get("stacking") or {}).get("base_config") or {}
    return {
        "by_cycle": by_cycle,
        "by_se": by_se,
        "current_hp": cur_hp,
        "current_cv": hp.get("best_cv_score"),
        "hp_updated": hp.get("last_updated"),
    }


def diagnose_param(param: dict) -> dict:
    """步骤③ 参数合理性诊断：对「本期训推参数」给规则化评估（不下统计结论）。

    判据全部是**工程阈值**，不是拟合出的门限；命中即列入 issues，供人工复核。
    """
    issues: list[str] = []
    level = "OK"

    if param.get("snapshot") == "MISSING":
        return {
            "level": "DATA_GAP",
            "issues": ["无 cycle 级参数快照，本期不可评估（adaptive_lr 仅覆盖最近约 40 期）"],
        }

    gap = param.get("train_val_gap")
    if isinstance(gap, (int, float)) and gap > 0.05:
        issues.append(f"train_val_gap={gap:.4f} > 0.05（训练内部泛化衰减偏大）")
    if param.get("overfit") is True:
        issues.append("overfit=True（训练-验证差距已触发过拟合标记）")
    if param.get("explored") is False:
        issues.append("lr 未探索（继承上周期配置，无本轮寻优）")

    oof = param.get("oof_val_score")
    if isinstance(oof, (int, float)) and oof < 0.09:
        issues.append(f"oof_val_score={oof:.4f} < 0.09（低于随机基线 0.10）")

    if issues:
        level = "WARN"
    return {"level": level, "issues": issues}


def build_experience():
    arch = _load(ARCH, {})
    idx = build_param_index()
    recs = sorted(arch.values(), key=lambda r: int(r["period"]))

    # 预计算: 每期每位置命中(供滚动窗口)
    hit_map = {}
    for r in recs:
        per = int(r["period"])
        hits = r.get("hits") or {}
        hit_map[per] = {p: int(bool((hits.get(p) or {}).get("top8"))) for p in POS}

    periods = [int(r["period"]) for r in recs]
    out = []
    for r in recs:
        per = int(r["period"])
        if not (r.get("reconciled") and r.get("actual")):
            continue
        preds = r.get("predictions") or {}
        actual = r["actual"]

        step1, step2, step2b = {}, {}, {}
        for p in POS:
            pr = preds.get(p) or {}
            top_k = [int(x) for x in (pr.get("top_k") or [])[:8]]
            fused = pr.get("fused_probs") or []
            info = _rank_of(int(actual[p]), top_k, fused)
            step1[p] = {"hit": info["in_top8"], "rank": info["rank"]}
            step2[p] = info

            # ---- 步骤2b 模型共识对账（"参数→预测→实际"差异的核心归因）----
            # 回答：这一位是「融合作对了」还是「模型共识撑住的」？
            #      是不是「多数模型都对、融合却丢了」？
            mtk = pr.get("model_top_k") or {}
            _av = int(actual[p])
            _have = [m for m in MODELS if mtk.get(m)]
            _hitm = [m for m in _have if _av in [int(x) for x in (mtk.get(m) or [])[:8]]]
            step2b[p] = {
                "n_models": len(_have),
                "n_hit": len(_hitm),
                "hit_models": _hitm,
                "miss_models": [m for m in _have if m not in _hitm],
                "degenerate_models": [m for m in _have if is_seq_order([int(x) for x in (mtk.get(m) or [])])],
                "consensus": ("none" if not _hitm else
                              "weak" if len(_hitm) <= 2 else
                              "majority" if len(_hitm) < len(_have) else "unanimous"),
                # 融合丢弃：>=3 模型命中但融合未收录
                "fusion_loss": bool(len(_hitm) >= 3 and not info["in_top8"]),
            }

        hit_count = sum(1 for p in POS if step1[p]["hit"])

        # ---- 步骤3 参数合理性 ----
        lr_rec = idx["by_cycle"].get(per)
        se_rec = idx["by_se"].get(per)
        ti = r.get("training_info") or {}
        mi = r.get("model_info") or {}
        if lr_rec:
            param = {
                "snapshot": "CYCLE_LEVEL",
                "base_lr": lr_rec.get("base_lr"),
                "schedule": lr_rec.get("schedule_type"),
                "n_estimators": lr_rec.get("n_estimators"),
                "oof_val_score": lr_rec.get("oof_val_score"),
                "train_val_gap": lr_rec.get("train_val_gap"),
                "overfit": lr_rec.get("overfit"),
                "explored": (se_rec or {}).get("lr_recommendation", {}).get("explored"),
                "strategy": (se_rec or {}).get("strategy"),
                "learning_mode": (se_rec or {}).get("learning_mode"),
            }
        else:
            param = {
                "snapshot": "MISSING",
                "note": "本期无 cycle 级参数记录（adaptive_lr 仅覆盖最近约 40 期）",
                "fallback_current_hp": idx["current_hp"],
                "fallback_cv": idx["current_cv"],
            }
        param["model_version"] = mi.get("model_version") or ti.get("model_version")
        param["feature_count"] = mi.get("feature_count") or ti.get("feature_count")
        param["data_count"] = ti.get("data_count")
        param["training_time_s"] = ti.get("training_time")
        param["source"] = r.get("source")
        param["archive_snapshot"] = (ti.get("param_snapshot") or {}).get("snapshot_kind")
        param_diag = diagnose_param(param)

        # ---- 步骤4 经验：滚动 + miss 形态 ----
        i = periods.index(per)
        win = periods[max(0, i - ROLL + 1): i + 1]
        roll_rate = {
            p: round(sum(hit_map[x][p] for x in win) / len(win), 4) for p in POS
        }
        miss_pos = [p for p in POS if not step1[p]["hit"]]
        edge_hit = [p for p in POS if step1[p]["hit"] and step1[p]["rank"] >= 7]
        top_hit = [p for p in POS if step1[p]["hit"] and step1[p]["rank"] <= 2]

        # 该位连续未中长度
        streak = {}
        for p in POS:
            s = 0
            for x in reversed(win):
                if hit_map[x][p] == 0:
                    s += 1
                else:
                    break
            streak[p] = s

        out.append(
            {
                "period": per,
                "source": r.get("source"),
                "predicted_at": r.get("predicted_at"),
                "actual": {p: int(actual[p]) for p in POS},
                "step1_coverage": step1,
                "step2_rank": step2,
                "step2b_consensus": step2b,
                "step3_param": param,
                "step3_diagnosis": param_diag,
                "step4_lesson": {
                    "hit_count": hit_count,
                    "miss_positions": miss_pos,
                    "coverage_fail": miss_pos,   # 8 码不含实际号码 = 覆盖失败
                    "edge_hit": edge_hit,        # 命中但排第 7-8 名 = 勉强覆盖
                    "top_hit": top_hit,          # 命中且排第 1-2 名 = 排序靠前
                    "rolling_%d" % ROLL: roll_rate,
                    "miss_streak": streak,
                },
            }
        )
    return out


def render_md(rows):
    n = len(rows)
    lines = [
        "# PL5 学习经验纪要（四步对账链）",
        "",
        "> 生成规则：① 8 码覆盖 → ② 排位 → ③ 参数合理性 → ④ 经验累积。只读归档与模型状态，不写生产配置。",
        "> 生成时间：%s ｜ 覆盖 %d 期（%s ~ %s）" % (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"), n, rows[0]["period"], rows[-1]["period"]),
        "",
        "## 一、累积总览",
        "",
        "| 指标 | 值 |",
        "|---|---|",
    ]
    tot = sum(r["step4_lesson"]["hit_count"] for r in rows)
    obs = n * 5
    lines.append("| 逐位 Top-8 命中率 | %.4f（%d/%d） |" % (tot / obs, tot, obs))
    miss = sum(len(r["step4_lesson"]["coverage_fail"]) for r in rows)
    edge = sum(len(r["step4_lesson"]["edge_hit"]) for r in rows)
    lines.append("| 覆盖失败（8 码不含实际） | %d / %d 位 = %.2f%% |" % (miss, obs, 100 * miss / obs))
    if tot:
        lines.append("| 命中中「勉强覆盖」（第 7-8 名） | %d / %d = %.1f%%（均匀期望 25%%） |"
                     % (edge, tot, 100 * edge / tot))
    param_missing = sum(1 for r in rows if r["step3_param"].get("snapshot") == "MISSING")
    lines.append("| 参数快照缺失期数 | %d/%d |" % (param_missing, n))
    lines.append("")

    # 逐位排名分布 + 均匀性检验
    lines += ["## 二、逐位排位对账（实际号码在 Top-8 中的名次分布）", "",
              "> 判据：若模型有真排序能力，名次应偏向 1-2 名；若与均匀分布不可区分，则「排位」不含信息。",
              "",
              "| 位 | 命中 | 名次1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 未入Top8 | 命中率 | χ²(8桶,df=7) | 判定 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in POS:
        buckets = [0] * 8
        for r in rows:
            rk = r["step2_rank"][p]["rank"]
            if rk:
                buckets[rk - 1] += 1
        hit = sum(buckets)
        nmiss = sum(1 for r in rows if not r["step2_rank"][p]["in_top8"])
        chi, crit = chi2_uniform(buckets)
        if chi is None:
            verdict = "—"
        elif chi <= crit:
            verdict = "均匀(无排序信息)"
        elif chi <= CHI2_CRIT_DF7_001:
            verdict = "过 0.05 未过 Bonferroni(5) ⇒ 观察"
        else:
            verdict = "偏离均匀(有排序信号)"
        lines.append("| %s | %d | %s | %d | %.4f | %s | %s |"
                     % (POS_CN[p], hit, " | ".join(str(b) for b in buckets),
                        nmiss, hit / n, ("%.2f" % chi) if chi is not None else "—", verdict))
    # ---- 2b 模型共识 vs 融合结果（差异归因核心）----
    lines += ["## 二之二、模型共识 vs 融合结果（差异归因）", "",
              "> 回答：该位是「融合作对」还是「模型共识撑住」？是否出现「多数模型对、融合却丢掉」？", ""]
    by_cons: dict[int, list[int]] = {}
    loss_rows = []
    for r in rows:
        for p in POS:
            c = r["step2b_consensus"][p]
            if c["n_models"] < 4:
                continue
            d = by_cons.setdefault(c["n_hit"], [0, 0])
            d[1] += 1
            if r["step1_coverage"][p]["hit"]:
                d[0] += 1
            if c["fusion_loss"]:
                loss_rows.append((r["period"], p, c["n_hit"], c["n_models"]))
    if by_cons:
        lines += ["| 模型命中数 | 位次数 | 融合命中率 |", "|---|---|---|"]
        for k in sorted(by_cons):
            h, t = by_cons[k]
            lines.append("| %d | %d | %.4f |" % (k, t, h / t))
        _n_all = sum(t for _, t in by_cons.values())
        lines.append("")
        lines.append("- 样本：**%d 位次**（仅统计 ≥4 个模型有 top_k 记录的位次）" % _n_all)
        lines.append("- **融合丢弃共识**（≥3 模型命中但融合未收录）：**%d 位次 = %.2f%%**"
                     % (len(loss_rows), 100 * len(loss_rows) / _n_all))
        if loss_rows:
            top5 = "、".join("%s%s(命中%d)" % (r[0], POS_CN[r[1]], r[2]) for r in loss_rows[:5])
            lines.append("  - 样例：%s" % top5)
        # 退化模型：top_k 呈连续数字顺序 = 输出非概率序
        _dg = {m: 0 for m in MODELS}
        _dn = {m: 0 for m in MODELS}
        for r in rows:
            for p in POS:
                c = r["step2b_consensus"][p]
                if c["n_models"] < 4:
                    continue
                for m in (c.get("hit_models") or []) + (c.get("miss_models") or []):
                    _dn[m] = _dn.get(m, 0) + 1
                for m in c.get("degenerate_models") or []:
                    _dg[m] = _dg.get(m, 0) + 1
        lines.append("")
        lines.append("- **退化模型**（top_k 呈连续数字顺序 ⇒ 非概率序）：")
        for m in MODELS:
            if _dn.get(m):
                lines.append("  - %s：%d/%d = **%.1f%%**"
                             % (m, _dg.get(m, 0), _dn[m], 100 * _dg.get(m, 0) / _dn[m]))
        lines.append("")
    lines.append("")

    # 最近 20 期明细
    lines += ["## 三、最近 20 期纪要", "",
              "| 期号 | 实际 | 命中 | 覆盖失败位 | 融合丢弃 | 模型共识(命中/可用) | 参数快照 |",
              "|---|---|---|---|---|---|---|"]
    for r in rows[-20:]:
        a = "".join(str(r["actual"][p]) for p in POS)
        mm = "、".join(
            "%s%s" % (POS_CN[p], "落空" if r["step2_rank"][p]["prob"] is None
                      else "第%d名" % r["step2_rank"][p]["rank"])
            for p in r["step4_lesson"]["miss_positions"]
        ) or "—"
        fl = [p for p in POS if (r["step2b_consensus"][p] or {}).get("fusion_loss")]
        fl_s = "、".join(POS_CN[p] for p in fl) or "—"
        cons = " ".join(
            "%s%d/%d" % (POS_CN[p], r["step2b_consensus"][p]["n_hit"], r["step2b_consensus"][p]["n_models"])
            for p in POS if r["step2b_consensus"][p]["n_models"]
        ) or "—"
        snap = r["step3_param"].get("snapshot")
        lines.append("| %s | %s | %d/5 | %s | %s | %s | %s |"
                     % (r["period"], a, r["step4_lesson"]["hit_count"], mm, fl_s, cons, snap))
    lines.append("")

    # 参数合理性观察
    lines += ["## 四、参数合理性观察（步骤3）", ""]
    cyc = [r for r in rows if r["step3_param"].get("snapshot") == "CYCLE_LEVEL"]
    if cyc:
        lines.append("有 cycle 级参数记录的期数：**%d**（%s ~ %s）" % (
            len(cyc), cyc[0]["period"], cyc[-1]["period"]))
        lines.append("")
        lines.append("| 参数 | 取值分布 |")
        lines.append("|---|---|")
        for k in ("base_lr", "schedule", "n_estimators", "strategy", "learning_mode", "explored"):
            vals = {}
            for r in cyc:
                v = str(r["step3_param"].get(k))
                vals[v] = vals.get(v, 0) + 1
            lines.append("| %s | %s |" % (k, " / ".join("%s×%d" % (a, b) for a, b in sorted(vals.items(), key=lambda x: -x[1]))))
        gaps = [r["step3_param"]["train_val_gap"] for r in cyc
                if isinstance(r["step3_param"].get("train_val_gap"), (int, float))]
        if gaps:
            lines.append("| train_val_gap | %.4f ~ %.4f |" % (min(gaps), max(gaps)))
        lines.append("")

        # 步骤③ 诊断汇总（规则化，非统计结论）
        diag_cnt: dict[str, int] = {}
        issue_cnt: dict[str, int] = {}
        for r in cyc:
            d = r.get("step3_diagnosis") or {}
            diag_cnt[d.get("level", "?")] = diag_cnt.get(d.get("level", "?"), 0) + 1
            for iss in d.get("issues", []):
                issue_cnt[iss] = issue_cnt.get(iss, 0) + 1
        lines.append("**诊断分布**：" + " / ".join(
            "%s×%d" % (k, v) for k, v in sorted(diag_cnt.items(), key=lambda x: -x[1])))
        lines.append("")
        if issue_cnt:
            lines.append("| 诊断项 | 触发期数 |")
            lines.append("|---|---|")
            for iss, c in sorted(issue_cnt.items(), key=lambda x: -x[1])[:8]:
                lines.append("| %s | %d |" % (iss, c))
            lines.append("")
        # 归档侧参数快照覆盖（2026-11-03 起才写入）
        snap_ok = sum(1 for r in rows if r["step3_param"].get("archive_snapshot"))
        lines.append("> 归档侧 `param_snapshot` 覆盖：%d/%d 期（该字段自 2026-11-03 起写入；"
                     "历史期结构性缺失，不回填）。" % (snap_ok, n))
        lines.append("")
    lines.append("> ⚠️ 参数快照缺口：%d/%d 期无法回填「当期实际训练参数」，"
                 "原因见 `training_info` 仅 6 个元数据字段、无超参与 CV 分。"
                 "此缺口不补齐，步骤 3 无法对全历史做归因。" % (param_missing, n))
    lines.append("")

    # 教训提炼
    lines += ["## 五、自学习教训提炼（步骤4 → 自主动作）", ""]
    worst = min(POS, key=lambda p: sum(1 for r in rows if r["step2_rank"][p]["in_top8"]))
    deep_by_pos = {p: sum(1 for r in rows if not r["step2_rank"][p]["in_top8"]) for p in POS}
    lines.append("- 覆盖最弱位：**%s**（未入 Top-8 %d 期，占 %.1f%%）"
                 % (POS_CN[worst], deep_by_pos[worst], 100 * deep_by_pos[worst] / n))
    lines.append("- 覆盖失败 %d 位次 = 「8 码完全不含实际号码」，这是唯一的输赢开关；"
                 "命中率 ≈ 8/10 是**结构决定的**，不是模型能力。" % miss)
    if tot:
        lines.append("- 命中中「勉强覆盖」（第 7-8 名）占 **%.1f%%**（均匀期望 25%%）⇒ "
                     "**排位是否含信息，看第二节 χ² 判定**，不看单期观感。"
                     % (100 * edge / tot))
    lines.append("- 可执行动作（需人工裁决后生效）：")
    lines.append("  1. 若某位 χ² 未超临界 ⇒ 该位「排位」无信息，**不应据排位调权重**（只会拟合噪声）；")
    lines.append("  2. 若某位 χ² 超临界且偏向名次 1-2 ⇒ 该位排序有真信号，可作为选择性锐化候选；")
    lines.append("  3. 覆盖失败率显著高于 20% 的位，查该位 Top-8 尾部是否被固定号码长期占据；")
    lines.append("  4. 补齐 `training_info` 参数快照后，才能把「该位命中」与「当期超参」配对做步骤 3 归因。")
    return "\n".join(lines)


def main():
    rows = build_experience()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(JSONL, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    MD.write_text(render_md(rows), encoding="utf-8")
    print("[digest] 期数=%d -> %s" % (len(rows), JSONL))
    print("[digest] 纪要 -> %s (%.1f KB)" % (MD, MD.stat().st_size / 1024))
    tot = sum(r["step4_lesson"]["hit_count"] for r in rows)
    print("[digest] 逐位命中率 = %.4f (%d/%d)" % (tot / (len(rows) * 5), tot, len(rows) * 5))
    miss = sum(len(r["step4_lesson"]["coverage_fail"]) for r in rows)
    edge = sum(len(r["step4_lesson"]["edge_hit"]) for r in rows)
    tot_hit = sum(r["step4_lesson"]["hit_count"] for r in rows)
    print("[digest] 覆盖失败 %d 位次（%.2f%%）；命中中第7-8名 %d 位（%.1f%%，均匀期望25%%）"
          % (miss, 100 * miss / (len(rows) * 5), edge, 100 * edge / tot_hit if tot_hit else 0))


if __name__ == "__main__":
    main()
