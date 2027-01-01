#!/usr/bin/env python
"""日循环核心六段执行器（云端/离线可复现版）。

生产主链 ``AutoSchedulerV8.run_full_pipeline`` 含 16 步（其中评估 45 分钟、
深度策略优化在历史记录中曾达 9.6 小时）。本脚本执行需求定义的核心六段：

    采集 → 特征工程 → 训练 → 样本外验证 → 预测 → 报告

各段复用生产组件（``PL5DataCollector`` / ``FeatureEngineer`` /
``EnhancedPL5Predictor``），口径与 ``src/app/tasks/training.py`` 的 ``run_train``
一致：``select_top`` 取 ``models/best_feature_config.json``、RFE 选择、
``honor_contract=True``，并剔除 R8 契约外 ride-along 列。

用法::

    PL5_OFFLINE=1 python scripts/run_daily_core.py            # 离线历史数据
    python scripts/run_daily_core.py --holdout 320            # 指定样本外期数
    python scripts/run_daily_core.py --skip-oos               # 跳过样本外验证

产物：``results/daily_run_<ts>.json``（运行清单）、``results/oos_validation_<指纹>.json``、
``results/prediction_*.json``、``results/daily_report_*.md``，日志写入 ``logs/``。

幂等复用（2026-12-31）：样本外结果与全量训练按**输入指纹**（期数 + 最新期号 + 特征列 +
holdout + 末 512 期真值）落盘与复用；``--no-cache`` 强制重算。输入不变时二次运行
不再支付样本外验证（实测 727 s / 320 期）与训练开销。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
LABELS = {"date", "period", "full_number", "parse_line", *POSITIONS}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def input_fingerprint(df, cols=None, holdout=None) -> str:
    """输入指纹：期数 + 最新期号 +（可选）特征列与 holdout + 末 512 期真值。

    用途是**幂等重跑**：同一输入重复执行时，样本外验证（实测 727 s / 320 期）
    与全量训练可复用上次产物；输入一变（新开奖、列变化、holdout 变化）指纹即变，
    绝不会把旧结果贴到新数据上。
    """
    h = hashlib.sha256()
    h.update(f"rows={len(df)}|last={df['period'].iloc[-1]}".encode())
    if holdout is not None:
        h.update(f"|holdout={int(holdout)}".encode())
    if cols is not None:
        h.update(("|cols=" + "|".join(map(str, cols))).encode())
    h.update(b"|tail=" + df[POSITIONS].tail(512).to_csv(index=False).encode())
    return h.hexdigest()[:16]


def build_features(df):
    """按生产口径构造特征矩阵与契约列。"""
    from src.core.features.engineer import FeatureEngineer, purge_ridealong_from_contract

    best_cfg_path = ROOT / "models" / "best_feature_config.json"
    best = {"select_top": 171, "feature_selection_method": "rfe"}
    if best_cfg_path.exists():
        try:
            best = json.loads(best_cfg_path.read_text(encoding="utf-8")).get("best_config", best)
        except (OSError, json.JSONDecodeError):
            pass
    eng = FeatureEngineer()
    feats = eng.extract_all_features(
        df,
        select_top=best.get("select_top", 171),
        feature_selection_method=best.get("feature_selection_method", "rfe"),
        honor_contract=True,
    )
    cols = [c for c in feats.columns if c not in LABELS]
    cols, ridealong = purge_ridealong_from_contract(cols)
    # 【2027-01-01】和尾策略接入（默认关闭）：由 strategy_adaptation.sum_tail 控制，
    # 关闭时列集与数值零变化；启用时在契约净化后追加和尾列并并入训练/推理列。
    from src.core.adaptive.sum_tail_strategy import integrate as _integrate_sum_tail

    feats, cols, sum_tail_meta = _integrate_sum_tail(feats, cols)
    return feats, cols, {
        "feature_selection": best,
        "ridealong_dropped": len(ridealong),
        "sum_tail": sum_tail_meta,
    }


def evaluate_oos(df, feats, cols, holdout: int) -> dict:
    """样本外验证：前 n-holdout 训练，最后 holdout 期预测，比较均匀基线。"""
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    n = len(feats)
    split = n - holdout
    train = feats.iloc[:split]
    model = EnhancedPL5Predictor()
    model.fit(train, cols, parallel=False)

    top8_hits = {p: 0 for p in POSITIONS}
    rank_sum = {p: 0.0 for p in POSITIONS}
    logscore = {p: 0.0 for p in POSITIONS}
    cover_sum = 0.0
    count = 0
    for i in range(split, n):
        row = feats.iloc[i - 1][cols].values.astype(float)
        recent = {p: feats[p].values[: i] for p in POSITIONS}
        preds = model.predict(row, recent, top_k=10)
        for p in POSITIONS:
            true_digit = int(feats[p].iloc[i])
            order = list(preds[p]["top_k"])
            probs = list(preds[p]["probabilities"])
            rank = order.index(true_digit) if true_digit in order else 10
            rank_sum[p] += rank + 1
            top8_hits[p] += int(rank < 8)
            cover_sum += int(rank < 8)
            p_true = probs[order.index(true_digit)] if true_digit in order else 0.0
            logscore[p] += math.log(max(p_true, 1e-12))
        count += 1

    n_eval = max(count, 1)
    per_pos = {
        p: {
            "top8_coverage": top8_hits[p] / n_eval,
            "mean_rank": rank_sum[p] / n_eval,
            "mean_log_score": logscore[p] / n_eval,
            "delta_nll_vs_uniform": -(logscore[p] / n_eval) - math.log(10),
        }
        for p in POSITIONS
    }
    overall_cov = cover_sum / (n_eval * len(POSITIONS))
    # 二项标准误（零假设 0.8）
    se = math.sqrt(0.8 * 0.2 / (n_eval * len(POSITIONS)))
    return {
        "holdout": holdout,
        "n_eval": n_eval,
        "train_rows": split,
        "overall_top8_coverage": overall_cov,
        "uniform_expected": 0.8,
        "z_vs_uniform": (overall_cov - 0.8) / se if se > 0 else 0.0,
        "positions": per_pos,
        "verdict": (
            "NO_EDGE"
            if abs((overall_cov - 0.8) / se if se else 0) < 2
            else "EDGE_CANDIDATE_REQUIRES_GATE"
        ),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout", type=int, default=320)
    ap.add_argument("--skip-oos", action="store_true")
    ap.add_argument("--skip-email", action="store_true")
    ap.add_argument("--no-cache", action="store_true", help="禁用输入指纹复用（强制重算样本外与训练）")
    args = ap.parse_args()

    from src.core.config import LOGS_DIR, RESULTS_DIR
    from src.core.data.collector import PL5DataCollector

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest = {
        "script": "scripts/run_daily_core.py",
        "started_at": _now(),
        "offline_mode": os.environ.get("PL5_OFFLINE", "") in ("1", "true", "yes", "on"),
        "stages": {},
    }
    t_all = time.time()

    # ── 1. 采集 ────────────────────────────────────────────────
    t = time.time()
    collector = PL5DataCollector()
    df = collector.update_data()
    if df is None or len(df) == 0:
        manifest["stages"]["fetch"] = {"status": "FAILED", "reason": "no data"}
        _dump(manifest, RESULTS_DIR, ts)
        return 1
    ver_path = ROOT / "models" / "data_version.json"
    version = json.loads(ver_path.read_text(encoding="utf-8")) if ver_path.exists() else {}
    manifest["stages"]["fetch"] = {
        "status": "SUCCESS",
        "rows": len(df),
        "latest_period": str(df["period"].iloc[-1]),
        "data_source": version.get("source"),
        "data_version": version.get("version"),
        "elapsed_sec": round(time.time() - t, 1),
    }

    # ── 2. 特征工程 ────────────────────────────────────────────
    t = time.time()
    feats, cols, feat_meta = build_features(df)
    manifest["stages"]["features"] = {
        "status": "SUCCESS",
        "matrix_shape": list(feats.shape),
        "contract_cols": len(cols),
        "meta": feat_meta,
        "elapsed_sec": round(time.time() - t, 1),
    }

    # ── 3. 样本外验证 ─────────────────────────────────────────
    oos = None
    if not args.skip_oos:
        t = time.time()
        fp = input_fingerprint(df, cols, args.holdout)
        oos_path = RESULTS_DIR / f"oos_validation_{fp}.json"
        reused = (not args.no_cache) and oos_path.exists()
        if reused:
            oos = json.loads(oos_path.read_text(encoding="utf-8"))
        else:
            oos = evaluate_oos(df, feats, cols, args.holdout)
            oos["created_at"] = _now()
            oos["fingerprint"] = fp
            oos_path.write_text(json.dumps(oos, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest["stages"]["oos_validation"] = {
            "status": "SUCCESS",
            "path": str(oos_path.relative_to(ROOT)),
            "fingerprint": fp,
            "reused": reused,
            "overall_top8_coverage": oos["overall_top8_coverage"],
            "verdict": oos["verdict"],
            "elapsed_sec": round(time.time() - t, 1),
        }

    # ── 4. 训练（全量） ────────────────────────────────────────
    t = time.time()
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    fp_train = input_fingerprint(df, cols)
    train_info_path = LOGS_DIR / "training_info.json"
    reused_train = False
    predictor = EnhancedPL5Predictor()
    if not args.no_cache and train_info_path.exists():
        try:
            prev = json.loads(train_info_path.read_text(encoding="utf-8"))
            reused_train = prev.get("data_fingerprint") == fp_train and bool(predictor.load_models())
        except (OSError, json.JSONDecodeError, TypeError):
            reused_train = False
        if not reused_train:
            predictor = EnhancedPL5Predictor()
    if not reused_train:
        predictor.fit(feats, cols, parallel=False)
        predictor.save_models(training_samples=len(feats))
    train_info = {
        "model_version": "V10.4",
        "training_time": round(time.time() - t, 1),
        "feature_count": len(cols),
        "data_count": len(feats),
        "latest_period": str(df["period"].iloc[-1]),
        "training_status": "SUCCESS",
        "runner": "scripts/run_daily_core.py",
        "trained_at": _now(),
        "data_fingerprint": fp_train,
        "reused": reused_train,
    }
    train_info_path.write_text(
        json.dumps(train_info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest["stages"]["train"] = {
        "status": "SUCCESS",
        "feature_count": len(cols),
        "fingerprint": fp_train,
        "reused": reused_train,
        "elapsed_sec": round(time.time() - t, 1),
    }

    # 【2027-01-01 客户策略·和尾约束逐位候选】训练阶段同步拟合和尾分布模型
    # （和尾=(万+千+百+十+个)%10；经验边际+一阶转移+时间切分 OOS 门），落盘
    # models/sum_tail/model.json 供预测阶段按和尾分布约束逐位候选。失败不阻断主链。
    try:
        from src.core.adaptive.sum_tail_constraint import fit_and_save_from_df as _st_fit_df

        _st_model = _st_fit_df(df)
        if isinstance(_st_model, dict):
            manifest["stages"]["train"]["sum_tail_constraint_model"] = {
                "skill": _st_model.get("skill"),
                "edge_detected": _st_model.get("edge_detected"),
                "n_periods": _st_model.get("n_periods"),
                "oos": _st_model.get("oos"),
            }
    except (ImportError, ValueError, TypeError, KeyError, OSError) as _st_e:
        print(f"[daily_core] 和尾约束模型训练失败(不影响主链): {_st_e}")

    # ── 5. 预测 ────────────────────────────────────────────────
    t = time.time()
    last_period = int(df["period"].iloc[-1])
    # 【跨年重置 2026-12-31】期号只在同一年内 +1；跨年期号归零为 YYYY001
    # （2026-12-31 的下一期是 2027-01-01 开奖 → 2027001，而非 2026352）。
    # 与 src/app/analyze_and_send.py M-24 同口径：带开奖日历推算下一开奖期号；
    # df 缺 date 列（极简输入）或推算异常时退回旧行为 +1，不阻断主链。
    last_date = df["date"].iloc[-1] if "date" in df.columns else None
    try:
        from src.core.adaptive.period_calendar import compute_next_period

        next_period = str(compute_next_period(last_period, last_date))
    except Exception as _pce:  # 边界统一捕获异常并记录（含异常对象）
        print(f"[daily_core] compute_next_period 失败，回退 +1: {_pce}")
        next_period = str(last_period + 1)
    row = feats.iloc[-1][cols].values.astype(float)
    recent = {p: df[p].values for p in POSITIONS}
    preds = predictor.predict(row, recent, top_k=8, period=last_period)
    # 【2027-01-01 客户策略·和尾约束逐位候选】推理阶段按和尾分布对逐位候选做精确
    # 贝叶斯边缘化重加权，并把和尾预测回封自学习台账（counterfactual_ledger）。
    # 关闭/无模型/无技能(OOS 未胜均匀)/异常一律 fail-open，预测数值不变。
    _st_constraint_meta: dict = {"applied": False, "reason": "not_called"}
    try:
        from src.core.adaptive.sum_tail_constraint import apply_to_prediction as _st_apply
        from src.core.adaptive.sum_tail_constraint import last_tail_from_df as _st_last_tail
        from src.core.adaptive.sum_tail_constraint import record_prediction_to_ledger as _st_record

        preds, _st_constraint_meta = _st_apply(
            preds, period=next_period, last_tail=_st_last_tail(df)
        )
        _st_record(target_period=int(next_period), meta=_st_constraint_meta)
    except (ImportError, ValueError, TypeError, KeyError, OSError, AttributeError, IndexError) as _st_e:
        print(f"[daily_core] 和尾约束应用失败(fail-open): {_st_e}")
    result = {
        "period": next_period,
        "based_on_period": str(last_period),
        "predictions": {p: preds[p] for p in POSITIONS},
        "timestamp": _now(),
        "data_source": version.get("source"),
        "runner": "scripts/run_daily_core.py",
        "contract_cols": len(cols),
        "sum_tail_constraint": _st_constraint_meta,
    }
    pred_path = RESULTS_DIR / f"prediction_{next_period}.json"
    pred_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    manifest["stages"]["predict"] = {
        "status": "SUCCESS",
        "period": next_period,
        "path": str(pred_path.relative_to(ROOT)),
        "elapsed_sec": round(time.time() - t, 1),
    }

    # ── 5.5 和尾策略闭环回封（默认关闭；仅策略 enabled 时落盘，避免污染）──
    from src.core.adaptive.sum_tail_strategy import feedback as _sum_tail_feedback
    from src.core.adaptive.sum_tail_strategy import is_enabled as _sum_tail_enabled

    _sum_tail_meta = {"enabled": _sum_tail_enabled()}
    if _sum_tail_meta["enabled"]:
        _fb = _sum_tail_feedback(
            {
                "gates": (oos or {}).get("gates", {}),
                "metrics": {"overall_top8_coverage": (oos or {}).get("overall_top8_coverage")},
                "adopted": (oos or {}).get("verdict") == "EDGE_CANDIDATE_REQUIRES_GATE",
                "reason": str((oos or {}).get("verdict", "")),
            },
            score=(oos or {}).get("overall_top8_coverage"),
            cycle=ts,
            target_period=int(next_period),
        )
        _sum_tail_meta.update({"gate_state": _fb.get("gate_state"), "ledger": _fb.get("ledger")})
        manifest["stages"]["sum_tail_feedback"] = _sum_tail_meta

    # ── 6. 报告 ────────────────────────────────────────────────
    t = time.time()
    email_status = "skipped"
    if not args.skip_email:
        creds = any(os.environ.get(k) for k in ("SMTP_USER", "SMTP_PASSWORD", "EMAIL_USER", "EMAIL_PASSWORD"))
        if not creds:
            email_status = "skipped:no_credentials_in_env"
        else:
            try:
                from src.app.analyze_and_send import analyze_and_send

                email_status = "sent" if analyze_and_send() else "failed"
            except Exception as exc:  # 边界: 邮件不可用不阻断报告归档
                email_status = f"failed:{type(exc).__name__}"
    # 【2026-12-30 修复】先定格结束时间，再写报告：原顺序先写报告后置
    # finished_at，导致交付给运维的报告里「运行时间：… → 」右端永远为空。
    manifest["finished_at"] = _now()
    manifest["total_elapsed_sec"] = round(time.time() - t_all, 1)
    report_path = _write_report(
        manifest, oos if not args.skip_oos else None, next_period, last_period, df, cols, email_status
    )
    manifest["stages"]["report"] = {
        "status": "SUCCESS",
        "path": str(report_path.relative_to(ROOT)),
        "email_status": email_status,
        "elapsed_sec": round(time.time() - t, 1),
    }

    _dump(manifest, RESULTS_DIR, ts)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def _dump(manifest: dict, results_dir: Path, ts: str) -> None:
    path = results_dir / f"daily_run_{ts}.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"[daily_core] manifest -> {path}")


def _write_report(manifest, oos, next_period, last_period, df, cols, email_status="skipped") -> Path:
    from src.core.config import RESULTS_DIR

    lines = [
        f"# PL5 日循环核心六段运行报告 · {next_period} 期",
        "",
        f"- 运行时间：{manifest['started_at']} → {manifest.get('finished_at', '')}",
        f"- 数据来源：`{manifest['stages']['fetch'].get('data_source')}`（离线模式={manifest['offline_mode']}）",
        f"- 数据规模：{manifest['stages']['fetch']['rows']} 期，最新期号 {last_period}",
        f"- 特征：{len(cols)} 列（生产口径 select_top + RFE + 契约净化）",
        "",
        "## 一、样本外验证",
        "",
    ]
    if oos:
        lines += [
            f"- 训练 {oos['train_rows']} 期 → 样本外 {oos['n_eval']} 期",
            f"- Top-8 覆盖率：**{oos['overall_top8_coverage']:.4f}**（均匀基线 0.80，z={oos['z_vs_uniform']:+.2f}）",
            f"- 判定：`{oos['verdict']}`",
            "",
            "| 位置 | Top-8 覆盖率 | 平均名次 | 平均对数分 | ΔNLL vs 均匀 |",
            "|---|---|---|---|---|",
        ]
        for p, v in oos["positions"].items():
            lines.append(
                f"| {p} | {v['top8_coverage']:.4f} | {v['mean_rank']:.3f} | "
                f"{v['mean_log_score']:.4f} | {v['delta_nll_vs_uniform']:+.4f} |"
            )
    else:
        lines.append("- 本次运行跳过样本外验证（--skip-oos）。")

    lines += ["", "## 二、预测结果", "", "| 位置 | Top-8 | 概率 |", "|---|---|---|"]
    pred_path = RESULTS_DIR / f"prediction_{next_period}.json"
    if pred_path.exists():
        pred = json.loads(pred_path.read_text(encoding="utf-8"))
        for p in POSITIONS:
            item = pred["predictions"][p]
            probs = ", ".join(f"{x:.3f}" for x in item.get("probabilities", [])[:8])
            lines.append(f"| {p} | {item.get('top_k')} | {probs} |")
    lines += [
        "",
        "## 三、口径与降级说明",
        "",
        "- 本报告由 `scripts/run_daily_core.py` 生成；生产 16 步主链中的评估/深度策略优化/自学习等"
        "不在本次核心六段范围内，未执行。",
        f"- 邮件状态：`{email_status}`（无 SMTP 凭据时如实标注，不伪装发送）。",
        "",
    ]
    path = RESULTS_DIR / f"daily_report_{next_period}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


if __name__ == "__main__":
    raise SystemExit(main())
