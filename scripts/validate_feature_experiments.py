"""特征实验多窗口 OOS 增益门（FDR 校正）。

检验两项增强是否值得进入生产：
  A. 频谱周期候选（cyclic）：wan 周期5 / qian 周期2 的确定性谐波特征
  B. 特征去相关（decorrelate）：相关性剪枝，降冗余/降条件数，提升数值稳定性

严格协议（与生产 walkforward 一致，无未来泄漏）：
  - 基线 = 严格因果滞后特征（sample_size_saturation 的 build_causal_features，已知≈0.80）
  - 对每位置，在 8 个滚动（expanding）窗口上做纯 OOS Top-8 命中率
  - 逐位置 Wilcoxon 配对检验（变体 vs 基线），BH-FDR 跨 5 位置校正
  - 裁定按变体目的分层（2026-08-22 修复：原统一套"增益门"属类别错误，
    稳定性特征永远过不了增益门，导致"生产启用 decorrelate 但裁定恒不通过"的矛盾）：
      cyclic（预测假设）  → 增益门:  stable_gain >= +0.01 且 至少 1 位置 BH-q < 0.05
      decorrelate（稳定性）→ 稳定性门: 生产掩码条件数下降 >= 2x 且剪枝有效 且 OOS 增益无损(>= -0.01)
      both（组合）        → 双门:      增益门 且 稳定性门

输出：results/feature_experiment_verdict_<date>.json + .md
"""

import json
import os
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
import time
from pathlib import Path
from pathlib import Path as _p5_Path

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

import logging  # noqa: F401, E402  # O-32 保留历史导入

from lightgbm import LGBMClassifier  # noqa: E402

from src.core.features.cyclic_features import (  # noqa: E402
    DEFAULT_CYCLIC_CANDIDATES,
    add_cyclic_features,
)
from src.core.features.decorrelate import _condition_number, prune_correlated  # noqa: E402

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
TOP_K = 8
N_WINDOWS = 8
TEST_LEN = 200
SEED = 42

# 门控分层阈值（2026-08-22: 按变体目的分门）
ACCURACY_MIN_GAIN = 0.01  # 增益门: 平均稳定增益下限
ACCURACY_MIN_ALPHA = 0.05  # 增益门: BH-q 上限
STABILITY_MIN_COND_RATIO = 2.0  # 稳定性门: 条件数至少下降 2x
ACCURACY_NEUTRAL_FLOOR = -0.01  # 稳定性门: OOS 增益无损下限（不得显著拖累命中率）

# 【2026-09-03 修复·跨特征空间比较】生产掩码的可比性容差（列数倍差上限）。
# 生产掩码 store 按 schema_hash 多版本并存（实测 50~1918 列共 12 条，来自
# RFE/全量/契约/增量等不同调用路径）。本脚本评估的是每位置 16 列小集，
# 与 1918 列全量矩阵的条件数不属于同一特征空间，不可直接比较。
PROD_MASK_COMPARABLE_FACTOR = 4.0

# cyclic 候选按位置映射（仅该位置模型加对应谐波）
CYCLIC_BY_POS = {}
for pos, period in DEFAULT_CYCLIC_CANDIDATES:
    CYCLIC_BY_POS.setdefault(pos, []).append((pos, period))


def build_causal(df, pos):
    """严格因果特征（与 sample_size_saturation 一致，无泄漏）。"""
    d = df[pos].astype(int)
    feats = pd.DataFrame(index=df.index)
    for L in [1, 2, 3, 5, 8, 12]:
        feats[f"{pos}_lag{L}"] = d.shift(L)
    for W in [5, 10, 20]:
        feats[f"{pos}_rmean{W}"] = d.shift(1).rolling(W).mean()
        feats[f"{pos}_rstd{W}"] = d.shift(1).rolling(W).std()
    for op in POSITIONS:
        if op != pos:
            feats[f"{op}_lag1"] = df[op].astype(int).shift(1)
    return feats.fillna(0.0).astype(float)


def topk_hit(y_true, proba, k=TOP_K):
    order = np.argsort(-proba, axis=1)[:, :k]
    return sum(1 for i, t in enumerate(y_true) if t in order[i]) / len(y_true)


def train_eval(X, y, split, seed):
    """在 split 处切分，[split:split+TEST_LEN] 做 OOS。"""
    te_end = split + TEST_LEN
    if te_end > len(y):
        return None
    clf = LGBMClassifier(
        n_estimators=300,
        max_depth=6,
        num_leaves=31,
        learning_rate=0.05,
        n_jobs=1,
        random_state=seed,
        verbose=-1,
    )
    clf.fit(X[:split], y[:split])
    proba = clf.predict_proba(X[split:te_end])
    return topk_hit(y[split:te_end], proba)


def bh_fdr(pvals):
    """Benjamini-Hochberg 校正，返回 q 值（与输入等序）。"""
    p = np.asarray(pvals, float)
    n = p.size
    order = np.argsort(p)
    ranked = p[order]
    q = ranked * n / (np.arange(1, n + 1))
    # 单调化（从后往前取 min）
    q = np.minimum.accumulate(q[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.clip(q, 0, 1)
    return out


# ----------------------------------------------------------------------
# 稳定性门（2026-08-22 新增）: decorrelate 的裁定依据
# 核心证据 = 生产掩码（logs/feature_decorrelate_mask.json），脚本小集条件数次之。
#
# 【2026-09-03 修复·跨特征空间比较】原实现取 ``updated_at`` 最新的一条，而 store
# 按 schema_hash 多版本并存（实测 50~1918 列共 12 条，来自 RFE/全量/契约/增量等
# 不同调用路径）。于是裁定变成"哪条 schema 恰好最后写入"的随机函数：
#   0902 取到 ~1903 列掩码 (cond_ratio≈5.98e5) → 通过
#   0903 取到  1918 列掩码 (cond_ratio=1.03)   → 不通过
# 而本脚本自身证据两日**完全相同**（script_cond_ratio=1.0, script_removed=0），
# 证明跳变完全来自不可比的外部证据，而非 decorrelate 自身效果发生变化。
# 现改为：仅在"特征空间量级相当"时才采纳生产掩码证据；否则仅展示、不参与裁决。
# ----------------------------------------------------------------------
def _load_prod_mask_report():
    """读取生产去相关掩码。失败返回 None（降级不阻断）。"""
    try:
        from src.core.features.decorrelate import _load_mask_store

        store = _load_mask_store()
        masks = store.get("masks", {}) or {}
        if not masks:
            return None
        return max(masks.values(), key=lambda m: m.get("updated_at", ""))
    except Exception:
        return None


def _stability_metrics(cond, deco_reports, prod_mask, vname="decorrelate"):
    """汇总稳定性证据:
    - script_cond_ratio: 脚本小集条件数下降倍数（中位数, 基线/变体）
    - script_removed:    脚本小集剪枝列总数
    - prod:              生产掩码证据 {removed, cond_before, cond_after, cond_ratio,
                         updated_at, schema_hash, n_total, eval_n_cols, comparable}
                         comparable=False 表示与本次评估的特征空间不可比，
                         仅作展示、不参与裁决（2026-09-03 修复）。
    """
    ratios = []
    for pos in POSITIONS:
        try:
            b = float(cond["baseline"][pos])
            a = float(cond[vname][pos])
        except (KeyError, TypeError, ValueError):
            get_logger(__name__).warning('[silent-except] scripts/validate_feature_experiments.py:L162 in _stability_metrics: (KeyError, TypeError, ValueError) 异常被静默吞掉，已留痕', exc_info=True)
            continue
        if np.isfinite(b) and np.isfinite(a) and b > 0 and a > 0:
            ratios.append(b / a)
    script_cond_ratio = float(np.median(ratios)) if ratios else None
    script_removed = int(sum((r or {}).get("n_removed", 0) for r in deco_reports.values()))

    # 本次评估的特征空间规模（每位置小集列数，取中位数）
    eval_n_cols = None
    try:
        _ns = [int((r or {}).get("n_total", 0)) for r in deco_reports.values()]
        _ns = [x for x in _ns if x > 0]
        eval_n_cols = int(np.median(_ns)) if _ns else None
    except (TypeError, ValueError):
        eval_n_cols = None

    prod = {}
    if isinstance(prod_mask, dict):
        rep = prod_mask.get("report") or {}
        n_total = int(prod_mask.get("n_total", 0))
        n_kept = len(prod_mask.get("kept") or [])
        prod = {
            "removed": int(rep.get("n_removed", 0)) or max(n_total - n_kept, 0),
            "cond_before": rep.get("condition_before"),
            "cond_after": rep.get("condition_after"),
            "updated_at": prod_mask.get("updated_at"),
            "schema_hash": prod_mask.get("schema_hash"),
            "n_total": n_total,
            "eval_n_cols": eval_n_cols,
            "comparable": False,
        }
        try:
            cb, ca = float(prod["cond_before"]), float(prod["cond_after"])
            if np.isfinite(cb) and np.isfinite(ca) and cb > 0 and ca > 0:
                prod["cond_ratio"] = cb / ca
        except (TypeError, ValueError):
            prod["cond_ratio"] = None
        # 可比性：列数量级相当才视为同一特征空间
        if eval_n_cols and n_total:
            ratio = max(n_total / eval_n_cols, eval_n_cols / n_total)
            prod["comparable"] = ratio <= PROD_MASK_COMPARABLE_FACTOR
    return {
        "script_cond_ratio": script_cond_ratio,
        "script_removed": script_removed,
        "prod": prod,
    }


def _stability_gate_pass(stab):
    """稳定性门: 条件数下降 >= 2x（脚本小集或**可比**生产掩码任一成立）且 剪枝有效。

    2026-09-03: 生产掩码证据仅在 comparable=True 时参与裁决，避免跨特征空间比较
    使裁定随无关 schema 的写入顺序漂移。
    """
    cond_pass = False
    if (
        stab["script_cond_ratio"] is not None
        and stab["script_cond_ratio"] >= STABILITY_MIN_COND_RATIO
    ):
        cond_pass = True
    pr = stab["prod"] or {}
    if (
        pr.get("comparable")
        and pr.get("cond_ratio") is not None
        and pr["cond_ratio"] >= STABILITY_MIN_COND_RATIO
    ):
        cond_pass = True
    pruned = stab["script_removed"] > 0 or (
        pr.get("comparable", False) and pr.get("removed", 0) > 0
    )
    return cond_pass, pruned


def main():
    t0 = time.time()
    print("[1/5] 载入数据 + 构建基线因果特征 ...")
    df = pd.read_csv(ROOT / "data/processed/pl5_processed.csv")
    base = {pos: build_causal(df, pos) for pos in POSITIONS}
    y = {pos: df[pos].values.astype(int) for pos in POSITIONS}

    # cyclic 叠加（确定性，无泄漏）
    df_cyc = add_cyclic_features(df)
    cyc = {}
    for pos in POSITIONS:
        cands = CYCLIC_BY_POS.get(pos, [])
        extra = df_cyc[
            [
                c
                for p, _ in cands
                for c in [f"cyc_{p}_p{_}_h{h}_{s}" for h in [1, 2, 3] for s in ["sin", "cos"]]
                if c in df_cyc.columns
            ]
        ]
        cyc[pos] = pd.concat([base[pos], extra], axis=1) if len(extra.columns) else base[pos].copy()

    # decorrelate 叠加（相关性剪枝，降低条件数）
    deco = {}
    deco_report = {}
    for pos in POSITIONS:
        kept, rep = prune_correlated(base[pos], corr_thresh=0.95)
        deco[pos] = base[pos][kept]
        deco_report[pos] = rep

    # both
    both = {}
    for pos in POSITIONS:
        both[pos] = (
            pd.concat([cyc[pos], deco[pos]], axis=1)
            if len(cyc[pos].columns) > len(base[pos].columns)
            else deco[pos].copy()
        )

    variants = {
        "baseline": base,
        "cyclic": cyc,
        "decorrelate": deco,
        "both": both,
    }

    print("[2/5] 计算各变体特征矩阵条件数（稳定性指标）...")
    cond = {}
    for vname, vdict in variants.items():
        cond[vname] = {pos: float(_condition_number(vdict[pos].values)) for pos in POSITIONS}

    print(f"[3/5] 多窗口 OOS Top-8（{N_WINDOWS} 窗口 × {len(POSITIONS)} 位置 × 4 变体）...")
    n = len(df)
    splits = [int(n * (i + 1) / (N_WINDOWS + 1)) for i in range(N_WINDOWS)]
    acc = {v: {pos: [] for pos in POSITIONS} for v in variants}
    for si, sp in enumerate(splits, 1):
        for vname, vdict in variants.items():
            for pos in POSITIONS:
                X = vdict[pos].values
                r = train_eval(X, y[pos], sp, SEED)
                if r is not None:
                    acc[vname][pos].append(r)
        print(f"       窗口 {si}/{N_WINDOWS} (split={sp}) 完成")

    print("[4/5] 逐位置 Wilcoxon 配对检验 + BH-FDR 跨位置校正 + 分层门控 ...")
    verdict = {}
    per_pos = {}
    prod_mask = _load_prod_mask_report()
    for vname in ["cyclic", "decorrelate", "both"]:
        gains = []  # 每位置的 mean gain
        pvals = []  # 每位置的 Wilcoxon p
        for pos in POSITIONS:
            base_acc = np.array(acc["baseline"][pos])
            var_acc = np.array(acc[vname][pos])
            if len(base_acc) < 3:
                gains.append(float("nan"))
                pvals.append(1.0)
                continue
            diff = var_acc - base_acc
            gains.append(float(np.mean(diff)))
            try:
                stat, p = wilcoxon(var_acc, base_acc, alternative="greater")
            except ValueError:
                p = 1.0
            pvals.append(float(p))
        qvals = bh_fdr(np.array(pvals))
        per_pos[vname] = {
            "mean_gain_per_pos": {
                p: (round(g, 4) if not np.isnan(g) else None) for p, g in zip(POSITIONS, gains)
            },
            "wilcoxon_p_per_pos": {p: round(float(pv), 4) for p, pv in zip(POSITIONS, pvals)},
            "bh_q_per_pos": {p: round(float(q), 4) for p, q in zip(POSITIONS, qvals)},
            "stable_gain": float(np.nanmean(gains)),
            "min_bh_q": float(np.nanmin(qvals)),
            "n_sig_positions": int(np.sum(qvals < 0.05)),
        }

        # ---- 分层门控（2026-08-22: 按变体目的选门） ----
        gain_pass = (
            per_pos[vname]["stable_gain"] >= ACCURACY_MIN_GAIN
            and per_pos[vname]["min_bh_q"] < ACCURACY_MIN_ALPHA
        )
        if vname == "cyclic":
            gate = "accuracy"
            passed = gain_pass
            stab = None
        else:
            # decorrelate / both 先判稳定性门
            stab = _stability_metrics(cond, deco_report, prod_mask, vname)
            cond_pass, pruned = _stability_gate_pass(stab)
            per_pos[vname]["stability"] = {
                k: (None if isinstance(v, float) and not np.isfinite(v) else v)
                for k, v in stab.items()
            }
            if vname == "decorrelate":
                # 稳定性门的"无损"约束: 增益不得显著为负
                neutral = per_pos[vname]["stable_gain"] >= ACCURACY_NEUTRAL_FLOOR
                gate = "stability"
                passed = cond_pass and pruned and neutral
            else:  # both = 组合变体: 双门都过
                gate = "both"
                passed = gain_pass and cond_pass and pruned
        verdict[vname] = passed
        per_pos[vname]["gate"] = gate
        print(
            f"       {vname:12s} [{gate:9s}] "
            f'{"✅通过" if passed else "❌不通过(保持关闭)"} | '
            f'stable_gain={per_pos[vname]["stable_gain"]:+.4f} '
            f'min_BH_q={per_pos[vname]["min_bh_q"]:.4f} '
            f'sig_pos={per_pos[vname]["n_sig_positions"]}'
        )
        if stab is not None:
            st = per_pos[vname]["stability"]
            _pr = st["prod"] or {}
            _note = ""
            if _pr and not _pr.get("comparable"):
                _note = (
                    f'  ⚠️生产掩码 {_pr.get("n_total")} 列 vs 本次评估 {_pr.get("eval_n_cols")} 列'
                    f' → 跨特征空间不可比, 仅展示不参与裁决'
                )
            print(
                f'                  稳定性门: 脚本cond比={st["script_cond_ratio"]} '
                f'脚本剪枝={st["script_removed"]} 生产掩码={st["prod"]}{_note}'
            )

    print("[5/5] 汇总写出 ...")
    result = {
        "date": time.strftime("%Y-%m-%d"),
        "protocol": "多窗口滚动 OOS Top-8 + Wilcoxon 配对 + BH-FDR(跨5位置)",
        "n_windows": N_WINDOWS,
        "test_len": TEST_LEN,
        "top_k": TOP_K,
        "baseline_random_top8": 0.80,
        "verdict": verdict,
        "per_variant": per_pos,
        "condition_number": cond,
        "decorrelate_report": deco_report,
        "baseline_acc_per_pos": {
            pos: round(float(np.mean(acc["baseline"][pos])), 4) for pos in POSITIONS
        },
        "acc_windows": acc,
    }
    out_json = ROOT / "results" / f'feature_experiment_verdict_{time.strftime("%Y%m%d")}.json'
    out_md = ROOT / "results" / f'feature_experiment_verdict_{time.strftime("%Y%m%d")}.md'
    out_json.parent.mkdir(exist_ok=True)
    out_json.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    md = [
        f'# 特征实验 OOS 增益门裁定（{result["date"]}）',
        "",
        f'协议：{result["protocol"]}；窗口数={N_WINDOWS}，每窗 OOS={TEST_LEN} 期，Top-{TOP_K}。',
        "",
        "门控分层：cyclic=增益门(stable_gain>=+0.01 且 BH-q<0.05)；decorrelate=稳定性门(条件数下降>=2x 且剪枝有效 且 增益无损>=−0.01)；both=双门。",
        "",
        "## 裁定",
        "",
        "| 变体 | 门 | stable_gain | min_BH_q | 显著位置数 | 裁定 |",
        "|---|---|---|---|---|---|",
    ]
    for vname in ["cyclic", "decorrelate", "both"]:
        pv = per_pos[vname]
        md.append(
            f'| {vname} | {pv.get("gate", "?")} | {pv["stable_gain"]:+.4f} | {pv["min_bh_q"]:.4f} | {pv["n_sig_positions"]} | '
            f'{"✅通过" if verdict[vname] else "❌不通过"} |'
        )
    md += [
        "",
        "## 稳定性门依据（decorrelate/both）",
        "",
        "| 变体 | 脚本cond比(中位) | 脚本剪枝列数 | 生产掩码 |",
        "|---|---|---|---|",
    ]
    for vname in ["decorrelate", "both"]:
        st = per_pos[vname].get("stability", {})
        md.append(
            f'| {vname} | {st.get("script_cond_ratio")} | {st.get("script_removed")} | {st.get("prod")} |'
        )
    md += [
        "",
        "## 稳定性（条件数，越小越良态）",
        "",
        "| 位置 | baseline | cyclic | decorrelate | both |",
        "|---|---|---|---|---|",
    ]
    for pos in POSITIONS:
        md.append(
            f'| {pos} | {cond["baseline"][pos]:.2e} | {cond["cyclic"][pos]:.2e} | '
            f'{cond["decorrelate"][pos]:.2e} | {cond["both"][pos]:.2e} |'
        )
    md += ["", "## 基线 OOS Top-8（参照）", "| 位置 | baseline OOS Top-8 |", "|---|---|"]
    for pos in POSITIONS:
        md.append(f'| {pos} | {result["baseline_acc_per_pos"][pos]:.4f} |')
    out_md.write_text("\n".join(md), encoding="utf-8")

    print(f'\n基线 OOS Top-8: {result["baseline_acc_per_pos"]}')
    print(
        f'裁定: cyclic={verdict["cyclic"]}({per_pos["cyclic"]["gate"]})  '
        f'decorrelate={verdict["decorrelate"]}({per_pos["decorrelate"]["gate"]})  '
        f'both={verdict["both"]}({per_pos["both"]["gate"]})'
    )
    print(f"耗时 {time.time()-t0:.1f}s; 写出 {out_json} / {out_md}")
    return result


if __name__ == "__main__":
    main()
