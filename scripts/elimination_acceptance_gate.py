"""【R5】杀号组件验收门（对照验证报告 2026-10-05 整改项 R5）。

验收标准（报告 §2.4.2）：启用前须过「200 期杀号精度 ≥80% + 触发率 ≥30%」回测门；
不过门则组件保持闲置（当前 fast_elimination_predictor 不在生产主链，保持现状）。

口径（保守取严）：
  * 杀号语义 = 被杀数字不出现在下期开奖五位中（全局语义，随机基线 0.50）；
    逐位语义（被杀数字≠该位下期数字，随机基线 0.90）仅作参考列。
  * 精度门按全局语义 ≥0.80 判定——随机 0.50，门有意义；
    若按逐位语义 0.90 基线则 80% 门弱于随机、无判别力。
  * 触发率 = (期×位置) 机会中被杀号置信触发(min_prob < θ)的比例，按 θ 分位数扫描。

退出码：0=PASS(可提请接入评审) / 1=KEEP_IDLE(不过门，保持闲置) / 2=运行故障。
报告落 docs/audit/elimination_acceptance_<YYYYMMDD>.md + .json。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROCESSED = ROOT / "data" / "processed" / "pl5_processed.csv"
OUT_DIR = ROOT / "docs" / "audit"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
GATE_PRECISION = 0.80
GATE_TRIGGER_RATE = 0.30
RANDOM_BASELINE_GLOBAL = 0.50  # P(随机数字 ∉ 下期五位)
RANDOM_BASELINE_POSITIONAL = 0.90  # P(随机数字 ≠ 该位下期数字)
TEST_PERIODS = 200
QUANTILES = (0.30, 0.50, 0.70)  # θ 扫描：min_prob 分位数


def collect_opportunities(df: pd.DataFrame, test_periods: int = TEST_PERIODS) -> list[dict]:
    """逐(期×位置)收集杀号机会：min_prob、被杀数字、下期实际命中情况。

    walk-forward：第 i 期预测仅用 df.iloc[:i]（predict_proba 内部取 tail(30)，无泄漏）。
    """
    from src.core.models.fast_elimination_predictor import FastEliminationPredictor

    train_df = df.iloc[: len(df) - test_periods]
    predictor = FastEliminationPredictor()
    predictor.fit(train_df)

    digits_per_period = df[POSITIONS].to_numpy(dtype=int)
    n = len(df)
    opps: list[dict] = []
    for i in range(n - test_periods, n):
        hist = df.iloc[:i]
        next_digits = set(int(x) for x in digits_per_period[i])
        for pos in POSITIONS:
            probs = np.asarray(predictor.predict_proba(hist, pos), dtype=float)
            if probs.size != 10 or not np.all(np.isfinite(probs)):
                continue
            order = np.argsort(probs)
            kill = int(order[0])  # 最低概率数字
            opps.append(
                {
                    "period": int(df["period"].iloc[i]),
                    "pos": pos,
                    "min_prob": float(probs[kill]),
                    "kill": kill,
                    "hit_global": kill not in next_digits,  # True=杀对
                    "hit_positional": kill != int(digits_per_period[i][POSITIONS.index(pos)]),
                }
            )
    return opps


def evaluate(opps: list[dict]) -> dict:
    """按 θ 分位数扫描触发率/精度，产出验收指标。"""
    min_probs = np.array([o["min_prob"] for o in opps], dtype=float)
    out: dict = {"n_opportunities": len(opps), "operating_points": []}
    for q in QUANTILES:
        theta = float(np.quantile(min_probs, q))
        sel = [o for o in opps if o["min_prob"] < theta]
        n_sel = len(sel)
        rate = n_sel / len(opps) if opps else 0.0
        gp = float(np.mean([o["hit_global"] for o in sel])) if n_sel else None
        pp = float(np.mean([o["hit_positional"] for o in sel])) if n_sel else None
        out["operating_points"].append(
            {
                "theta_quantile": q,
                "theta": round(theta, 6),
                "trigger_rate": round(rate, 4),
                "kill_precision_global": round(gp, 4) if gp is not None else None,
                "kill_precision_positional": round(pp, 4) if pp is not None else None,
                "n_triggered": n_sel,
            }
        )
    # 验收操作点：θ=30% 分位（触发率≈30%，对齐验收条件），其全局精度作门判定
    primary = next(
        (p for p in out["operating_points"] if p["theta_quantile"] == QUANTILES[0]),
        out["operating_points"][0] if out["operating_points"] else None,
    )
    out["primary"] = primary
    out["gate_precision"] = GATE_PRECISION
    out["gate_trigger_rate"] = GATE_TRIGGER_RATE
    out["random_baseline_global"] = RANDOM_BASELINE_GLOBAL
    out["random_baseline_positional"] = RANDOM_BASELINE_POSITIONAL
    return out


def decide(metrics: dict) -> str:
    """验收判定：PASS=过门可提请接入评审；KEEP_IDLE=不过门保持闲置。"""
    p = metrics.get("primary") or {}
    gp = p.get("kill_precision_global")
    rate = p.get("trigger_rate")
    if gp is None or rate is None:
        return "KEEP_IDLE"
    return "PASS" if (gp >= GATE_PRECISION and rate >= GATE_TRIGGER_RATE) else "KEEP_IDLE"


def render_report(metrics: dict, verdict: str, n_periods: int) -> str:
    lines = [
        "# 杀号组件验收门报告（R5）",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- 回测窗：最近 {n_periods} 期（walk-forward，仅用期前数据）",
        f"- 杀号语义：被杀数字不出现在下期五位（全局，随机基线 {RANDOM_BASELINE_GLOBAL:.2f}）",
        f"- 验收门：全局杀号精度 ≥{GATE_PRECISION:.2f} 且 触发率 ≥{GATE_TRIGGER_RATE:.2f}",
        "",
        "| θ 分位 | θ | 触发率 | 全局精度 | 逐位精度(参考) | 触发数 |",
        "|-------:|---:|-------:|---------:|---------------:|-------:|",
    ]
    for p in metrics.get("operating_points", []):
        lines.append(
            f"| {p['theta_quantile']:.2f} | {p['theta']:.4f} | {p['trigger_rate']:.4f} "
            f"| {p['kill_precision_global']} | {p['kill_precision_positional']} | {p['n_triggered']} |"
        )
    lines += [
        "",
        f"## 判定：**{verdict}**",
        "",
    ]
    if verdict == "PASS":
        lines.append("过门 → 可提请接入生产评审（仍须拍板 + 灰度）;")
    else:
        lines.append(
            "不过门 → **组件保持闲置**（fast_elimination_predictor 不接产线；"
            "本报告作为留档证据，禁止在未过门状态下启用）。"
        )
    lines += [
        "",
        "> 口径说明：逐位语义随机基线 0.90，其 80% 门弱于随机、无判别力，故门判定只取全局语义。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    try:
        df = pd.read_csv(PROCESSED)
        df = df.sort_values("period").reset_index(drop=True)
        print(f"[R5] 数据 {len(df)} 期，回测最近 {TEST_PERIODS} 期 ...")
        opps = collect_opportunities(df, TEST_PERIODS)
        if len(opps) < TEST_PERIODS * len(POSITIONS) * 0.5:
            print(f"[R5] 机会样本不足: {len(opps)}")
            return 2
        metrics = evaluate(opps)
        verdict = decide(metrics)
        print(f"[R5] 主操作点: {metrics['primary']}")
        print(f"[R5] 判定: {verdict}")

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d")
        (OUT_DIR / f"elimination_acceptance_{stamp}.md").write_text(
            render_report(metrics, verdict, TEST_PERIODS), encoding="utf-8"
        )
        (OUT_DIR / f"elimination_acceptance_{stamp}.json").write_text(
            json.dumps({"verdict": verdict, **metrics}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"[R5] 报告落盘 docs/audit/elimination_acceptance_{stamp}.md/.json")
        return 0 if verdict == "PASS" else 1
    except Exception as e:
        print(f"[R5] 运行故障: {e!r}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
