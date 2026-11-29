#!/usr/bin/env python
"""形态信号准入门（O-30）——把「形态耗散」作为新信号走 FDR/置换门。

背景
----
`pattern_exhaustion.detect_pattern_exhaustion` 已升级到 v2（5 类形态族），并经
`structural_break_monitor:381` → `enhanced_predictor._apply_short_window_break_blend`
对生产预测产生实际影响（**减法**：跳过 over-digit 提权）。但这条"减法"携带的
预测主张 —— **「被判耗散的 over-digit 在下期不会出现」** —— 从未被检验过。

本脚本把该主张形式化为一个可裁决的配对检验，走既有 admission_gate 设施：

  candidate_i = 1 - hit_i        （形态主张成立 → 该 digit 未出现 → 得分 1）
  baseline_i  = 1 - p0_i         （随机基线：p0 = |exhausted|/10 为期望出现概率）
  diff_i      = candidate_i - baseline_i = p0_i - hit_i

  E[diff] > 0  ⟺  形态耗散后的出现概率低于随机 ⟺  该信号有正增益。

无前视偏差：第 t 期只用截止 t-1 的 digit 序列做检测，判定影响第 t 期实际开奖。

统计纪律（2026-09-29 噪声悖论）强制要求：
  - 双报「表观（训练窗）」与「样本外」两个裁决，以样本外为准；
  - 给出 Type M 选择偏差估计 se × E[max of M]，防止账面幻觉；
  - 5 个形态族是**同一假设族的并列假设** ⇒ 一起进单族 FDR-BH
    （apply_fdr_grouped，族键统一为 "pattern_exhaustion"）。
    【D-01 修复 A-1】原实现把「假设本身」当族键 ⇒ 每族 m=1 ⇒ q≡p 校正空转。

立项定性（iid-gain-test-trap 决策树，2026-10-02 D-01 复查确立）：
  本检验在已验证 i.i.d. 的数据上属**历史遗留的增益类检验**，正式定性为
  **i.i.d. 前提守护监控**：预期态 = 永远未达准入门（BELOW_GATE），门锁住是
  系统正确稳态。全部价值在于「锁住被打破时第一时间发现」，而非发现增益。

过门处置预案（预写，任何一步命中即止，禁止现场解释成突破）：
  ① Bonferroni/BH 复核（含选择偏差扣除：报告增益须减 se × E[max of M]）；
  ② 数据覆盖完整性断言（触发样本回填/占位、`or []` 路径）；
  ③ 过拟合检查（表观 vs 样本外落差、符号翻转）；
  ④ i.i.d. 前提漂移检验（卡方/自相关/跨位相关重跑，含 MDE 不可检出区声明）。

只读：不写任何生产文件。退出码 0=可裁决 / 2=样本不足 / 3=故障。
"""

from __future__ import annotations

import argparse
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.analysis.pattern_exhaustion import (
    detect_pattern_exhaustion,
)
from src.core.self_learn_guidance.admission_gate import (
    N_PERM_RUN,
    adjudicate,
    apply_fdr_grouped,
)
from src.core.self_learn_guidance.constants import N_MIN
from src.core.self_learn_guidance.selection_bias import (
    dual_report,
    estimate_selection_bias,
    gate_verdict_advice,
)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
HISTORY = Path("F:/PL5/data/raw/pl5_history.txt")
DEFAULT_WINDOW = 10


def load_history(path: Path) -> tuple[list[str], dict[str, list[int]]]:
    """返回 (期号列表, {位置: digit 序列})。行格式：期号 日期 d1 d2 d3 d4 d5 ..."""
    periods: list[str] = []
    digits: dict[str, list[int]] = {p: [] for p in POSITIONS}
    if not path.exists():
        raise FileNotFoundError(f"历史文件不存在: {path}")
    raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in raw:
        parts = line.split()
        if len(parts) < 7:
            continue
        try:
            vals = [int(parts[i]) for i in range(2, 7)]
        except ValueError:
            continue
        if any(v < 0 or v > 9 for v in vals):
            continue
        periods.append(parts[0])
        for p, v in zip(POSITIONS, vals):
            digits[p].append(v)
    return periods, digits


def over_digits_of(seq_tail: list[int], window: int) -> list[int]:
    """SWB 主窗口径：窗口内 count > 期望(window/10) + 0.5 的 digit。

    生产里 over_digits 由 structural_break_monitor 计算；此处按同一口径复刻，
    已标注为复刻实现（若生产口径变更需同步）。
    """
    if not seq_tail:
        return []
    expect = len(seq_tail) / 10.0
    thr = expect + 0.5
    counts: dict[int, int] = defaultdict(int)
    for d in seq_tail:
        counts[d] += 1
    return sorted(d for d, c in counts.items() if c > thr)


def build_pairs(digits: dict[str, list[int]], window: int, min_history: int = 60):
    """回放全历史，产出逐样本 (period_idx, pos, kind, diff, p0, hit)。"""
    n = len(next(iter(digits.values())))
    samples: list[dict] = []
    for t in range(min_history, n):  # 第 t 期：只用截止 t-1 的数据
        for pos in POSITIONS:
            seq = digits[pos][:t]  # 截止 t-1，无泄漏
            tail = seq[-window:]
            over = over_digits_of(tail, window)
            if not over:
                continue
            res = detect_pattern_exhaustion(seq, over, window)
            if not res.get("exhausted"):
                continue
            ex = res.get("exhausted_digits") or []
            if not ex:
                continue
            actual = digits[pos][t]
            hit = 1 if actual in ex else 0  # 1 = 主张被违背（该 digit 出现了）
            p0 = len(ex) / 10.0             # 随机基线下的期望出现概率
            samples.append({
                "t": t,
                "pos": pos,
                "kind": res.get("kind") or "unknown",
                "diff": p0 - hit,           # >0 表示形态主张成立
                "p0": p0,
                "hit": hit,
            })
    return samples


def split_oos(samples: list[dict], train_frac: float = 0.7):
    """按时间顺序切分（不做随机切分，保持时序语义）。"""
    ts = sorted({s["t"] for s in samples})
    cut = ts[int(len(ts) * train_frac)] if ts else 0
    train = [s for s in samples if s["t"] <= cut]
    oos = [s for s in samples if s["t"] > cut]
    return train, oos


def run_gate(samples: list[dict], label: str, n_perm: int = N_PERM_RUN,
             seed: int = 12345, do_fdr: bool = True) -> dict:
    """按形态族分组做 FDR-BH，返回裁决汇总。"""
    if not samples:
        return {"label": label, "n": 0, "note": "无触发样本"}
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for s in samples:
        by_kind[s["kind"]].append(s)

    kinds = sorted(by_kind)
    verdicts, per_kind = [], {}
    for k in kinds:
        diffs = [s["diff"] for s in by_kind[k]]
        v, ev = adjudicate({"paired_diffs": diffs, "n_perm": n_perm, "seed": seed})
        verdicts.append((v, ev))
        per_kind[k] = {"n": len(diffs), "verdict": v, "evidence": ev,
                       "mean_diff": float(np.mean(diffs)) if diffs else None}

    if do_fdr:
        # 【D-01 修复 A-1】全部形态族 = 同一假设族（并列假设互担多重比较惩罚）。
        # 原实现 family_keys=形态族名 ⇒ 每族 m=1 ⇒ BH 校正 q≡p 空转
        # （实测 monotonic p=q=0.6747；同族 m=5 对照下 p=0.0140 会被校正到 q>α）。
        verdicts = apply_fdr_grouped(verdicts,
                                     ["pattern_exhaustion"] * len(verdicts))
        for (v, ev), k in zip(verdicts, kinds):
            per_kind[k]["verdict"] = v
            per_kind[k]["evidence"] = ev

    # 合并全族（不分组）裁决，作为总体结论
    all_diffs = [s["diff"] for s in samples]
    v_all, ev_all = adjudicate({"paired_diffs": all_diffs, "n_perm": n_perm,
                                "seed": seed})
    se = float(np.std(all_diffs, ddof=1)) / math.sqrt(len(all_diffs)) if len(all_diffs) > 1 else float("nan")
    bias = estimate_selection_bias(se, len(kinds))
    mean_diff = float(np.mean(all_diffs))
    return {
        "label": label,
        "n": len(samples),
        "kinds": kinds,
        "per_kind": per_kind,
        "overall_verdict": v_all,
        "overall_evidence": ev_all,
        "mean_diff": mean_diff,
        "se": se,
        "selection_bias_est": bias,
        "obs_hit_rate": float(np.mean([s["hit"] for s in samples])),
        "baseline_p0": float(np.mean([s["p0"] for s in samples])),
    }


def show(r: dict, advice: bool = False) -> None:
    """打印单口径裁决汇总。

    Args:
        r: ``run_gate`` 结果。
        advice: 是否打印门控取向建议。【D-01 修复 A-2】仅样本外/记录口径允许
            True —— 表观 mean_diff 含 +E[max of M]·se 的极值膨胀，代入
            真增益判据会系统性把「有害区」显示成「不确定/有益区」
            （实测 M=5 时恒定偏移 +1.16 se）。
    """
    if r.get("n", 0) == 0:
        print(f"[{r['label']}] {r.get('note')}")
        return
    print(f"\n=== {r['label']} ===")
    print(f"触发样本 n={r['n']} | 形态族 {r['kinds']}")
    print(f"实际出现率 {r['obs_hit_rate']:.4f} | 随机基线 p0 {r['baseline_p0']:.4f} "
          f"| 差值 {r['obs_hit_rate'] - r['baseline_p0']:+.4f}")
    bias = r.get("selection_bias_est")
    print(f"mean(diff)={r['mean_diff']:+.4f}  se={r['se']:.4f} "
          f"| Type M 选择偏差估计 ≈ "
          f"{'—' if bias is None else f'{bias*100:.2f}pp'}（族数 M={len(r['kinds'])}）")
    if advice:
        print(f"门控取向（样本外口径）: {gate_verdict_advice(r['mean_diff'], r['se'])}")
    else:
        print("门控取向: 已省略（本口径非样本外，表观 gain 含选择偏差膨胀，"
              "代入判据会系统性误判，见 D-01 复查 A-2）")
    print(f"总体裁决(探索性，未纳入 FDR 族校正): {r['overall_verdict']} | p_perm="
          f"{r['overall_evidence'].get('p_perm')} n={r['overall_evidence'].get('n')}")
    if r["overall_evidence"].get("insufficient_sample"):
        print(f"  ⚠️ {r['overall_evidence'].get('note')}")
    print(f"{'形态族':<16}{'n':<7}{'mean_diff':<12}{'p_perm':<12}{'fdr_q':<12}{'裁决':<16}")
    for k in r["kinds"]:
        d = r["per_kind"][k]
        ev = d["evidence"]
        md = d["mean_diff"]
        p_s = "" if ev.get("p_perm") is None else f"{ev['p_perm']:.4f}"   # 【B-3】固定 4 位小数，防 17 位小数撑破列宽
        q_s = "" if ev.get("fdr_q") is None else f"{ev['fdr_q']:.4f}"
        print(f"{k:<16}{d['n']:<7}{'' if md is None else f'{md:+.4f}':<12}"
              f"{p_s:<12}{q_s:<12}{d['verdict']:<16}")


def main() -> int:
    ap = argparse.ArgumentParser(description="形态信号准入门（O-30）")
    ap.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    ap.add_argument("--min-history", type=int, default=60)
    ap.add_argument("--n-perm", type=int, default=N_PERM_RUN)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--train-frac", type=float, default=0.7)
    args = ap.parse_args()

    try:
        periods, digits = load_history(HISTORY)
    except Exception as exc:  # 边界统一捕获并记录（含异常对象）
        print(f"[故障] 历史读取失败: {exc}")
        return 3

    print(f"历史期数 {len(periods)}（{periods[0]}–{periods[-1]}）"
          f" | 窗口 {args.window} | 起始历史 {args.min_history}")
    samples = build_pairs(digits, args.window, args.min_history)
    print(f"形态触发样本总数: {len(samples)}"
          f"（触发率 {len(samples) / max(1, (len(periods) - args.min_history) * 5):.4%} 位置-期）")

    if not samples:
        print("[结论] 无任何触发样本 -> 信号不可用，BELOW_GATE")
        return 2

    full = run_gate(samples, "全样本", args.n_perm, args.seed)
    show(full)

    train, oos = split_oos(samples, args.train_frac)
    print("\n" + "=" * 78)
    print("统计纪律（2026-09-29 噪声悖论）：门控结论必须双报表观与样本外，以样本外为准")
    print("=" * 78)
    rt = run_gate(train, "表观（训练窗 前70%）", args.n_perm, args.seed)
    show(rt)
    ro = run_gate(oos, "样本外（后30%）", args.n_perm, args.seed)
    show(ro, advice=True)  # 【A-2】取向建议只给样本外口径

    if rt.get("mean_diff") is not None and ro.get("mean_diff") is not None:
        dr = dual_report(rt, ro, m=len(rt.get("kinds") or []) or 1)
        print("\n双报（selection_bias.dual_report）：")
        print(f"  表观 mean_diff   = {dr['apparent']:+.4f}")
        print(f"  样本外 mean_diff = {dr['out_of_sample']:+.4f}   <- 记录口径")
        print(f"  落差（表观−样本外）= {dr['gap']:+.4f}")
        bias = dr.get("selection_bias_est")
        print(f"  选择偏差估计      = "
              f"{'—' if bias is None else f'{bias:+.4f}'}（M={len(rt.get('kinds') or []) or 1}）")
        print(f"  符号翻转          = {dr['sign_flip']}"
              f"{'  <- 表观增益不可信' if dr['sign_flip'] else ''}")
        print(f"  记录口径裁决      = {dr.get('verdict_of_record')}"
              f"  <- 以样本外为准（D-01 修复 A-3：overall_verdict 别名已接通）")
        if dr.get("note"):
            print(f"  判读: {dr['note']}")

    need = math.ceil(N_MIN / max(1e-9, len(samples) / max(1, (len(periods) - args.min_history) * 5)) / 5)
    # 【B-1 修复】原表述「需约 N 期才能凑够最低样本」属技能禁用的等待计划句式；
    # 改为守护场景功效声明，并显式声明「不构成等待计划」。
    print(f"\n守护功效声明：门限 N_MIN={N_MIN}；按当前触发率，单族最低样本对应约 {need} 期"
          f"（≈{need / 365:.1f} 年）。此为守护场景下的可检出功效声明，**不构成等待计划**："
          f"在已验证 i.i.d. 的数据上真效应≡0，检验拒绝率恒等于 α、与样本量无关，"
          f"门未打开是系统正确稳态。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
