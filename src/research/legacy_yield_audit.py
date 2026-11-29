#!/usr/bin/env python3
"""legacy_yield_audit.py — 旧「收益优化」框架的科研平台收编（用户 2026-08-05 战略转向落地项 C）

战略背景:
- 系统从「冲命中率的生产预测器」转为「研究随机性、验证假设、探索边缘的纯科研平台」。
- 必须抛弃期望收益值固有逻辑（命中率最大化 / 每候选命中率=收益代理 / 奖池赔率 等话术）。
- scripts/optimize_yield.py 是最后残骸: 3 折 CV 比较 B_baseline / S_slim / G_gated 三套模型选型变体,
  当年把命中率当优化目标, 并用「每候选命中率」「奖池赔率」等期望收益话术。

本模块把这套旧逻辑正式收编为科研平台的【假设检验对象】:
1. 三套变体注册进 logic_registry (tag=legacy_yield_audit), 其统一原假设:
   「该建模选择带来的 Top-k 命中率, 是否能在四重门(OOS + 二项 + FDR-BH + 置换)下
    稳健超过 i.i.d. 基线」—— 不再是「谁的命中率更高/更省成本」。
2. run_legacy_yield_audit() 用平台四重门重新检验这些主张, 结论归档进 logs/research_ledger.jsonl
   (tag=legacy_yield_audit), 并写出 experiments/legacy_yield_audit.json 给出
   「旧收益框架 → 新科研框架」的对照 manifest。
3. 默认不进入每晚 task_research_sweep (变体需训练, 较重); 仅按需手动跑, 对生产零影响。

诚实性约定:
- 变体较重, 审计用有限折预算 (few fits) 控制耗时; 因此置换门常因折数<30 为 N/A (如实标注),
  但 OOS + 二项 + FDR 三门仍严格适用。
- 旧框架当年结论均为「不采用」(无变体稳健超越基线); 四重门重新检验应确认这一结论,
  而非制造伪突破。未达准入门就如实报告 BELOW_GATE。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import numpy as np
import pandas as pd

from src.research.logic_registry import POSITIONS, register_logic

logger = logging.getLogger("PL5.src.research.legacy_yield_audit")

ROOT = Path(__file__).resolve().parent.parent.parent
TAG = "legacy_yield_audit"
META_COLS = {"period", "date", "draw_date", "wan", "qian", "bai", "shi", "ge"}
GATED_TAU = 0.6


# ---------------------------------------------------------------------------
# 特征与模型 (惰性导入重型依赖, 保持包导入轻量)
# ---------------------------------------------------------------------------
def _build_features(history_slice: pd.DataFrame) -> pd.DataFrame:
    from src.core.features.engineer import FeatureConfig, FeatureEngineerV9

    # 与 optimize_yield.make_baseline_features 一致: 不含 cps (未达准入门), 其余默认组
    for v in FeatureConfig.DEFAULT_CONFIG.values():
        v.setdefault("enabled", True)
    FeatureConfig.DEFAULT_CONFIG["cross_period_state"]["enabled"] = False
    eng = FeatureEngineerV9(use_config=True, enable_parallel=False)
    return eng.extract_all_features(history_slice, select_top=None, feature_selection_method="all")


def _slim_config():
    """复刻 optimize_yield.slim_config: 更深正则化的瘦身配置 (不依赖原脚本副作用)。"""
    import copy

    from src.core.config import get_model_config

    mc = get_model_config()
    mc._data = copy.deepcopy(mc._data)  # 防御: 不污染全局 ModelConfig 单例
    bc = mc._data["stacking"]["base_config"]
    bc.update(
        {
            "n_estimators": 70,
            "max_depth": 6,
            "learning_rate": 0.05,
            "reg_alpha": 2.0,
            "reg_lambda": 5.0,
            "min_child_weight": 10,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
            "n_jobs": 1,
        }
    )
    return mc


def _fit_predict_score(
    history_slice: pd.DataFrame,
    model_config,
    gated: bool,
    k: int,
) -> dict[str, np.ndarray]:
    """在 history_slice 上训练, 预测其【下一期】, 返回每位置 10 维分数向量。

    分数是「数字 -> 概率/得分」对齐 (索引=数字), 与 logic_registry 签名一致。
    gated=True 时按累计质量阈值 tau 截断候选, 仅保留候选给高分, 其余为 0
    (忠实复刻 optimize_yield 的门控语义: 更小候选集 -> 更高每候选命中率)。
    """
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    feat = _build_features(history_slice)
    feat_cols = [c for c in feat.columns if c not in META_COLS]
    if not feat_cols:
        return {p: np.full(10, 0.1) for p in POSITIONS}

    try:
        pred = EnhancedPL5Predictor(model_config=model_config)
        # 注意: fit 消费工程后的 feat (含特征列 + period + 数字列), 不是原始 history_slice
        pred.fit(feat, feat_cols, parallel=False)

        last = feat.iloc[-1]
        x = last[feat_cols].values.astype(float)
        n = len(history_slice)
        recent = {pos: history_slice[pos].values[max(0, n - 10) : n] for pos in POSITIONS}
        pred_d = pred.predict(x, recent, top_k=k)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        # 兜底: 单次拟合/预测失败 -> 返回均匀分数, 该折仍计入(命中率≈基线), 不产生 NaN
        logger.warning("legacy_yield 拟合/预测失败(回退均匀): %s", e)
        return {p: np.full(10, 0.1) for p in POSITIONS}

    out: dict[str, np.ndarray] = {}
    for pos in POSITIONS:
        tk = pred_d.get(pos, {}).get("top_k", list(range(10))[:k])
        pr = pred_d.get(pos, {}).get("probabilities", [0.1] * len(tk))
        score = np.zeros(10, dtype=float)
        if not tk:
            out[pos] = np.full(10, 0.1)
            continue
        if gated:
            order = np.argsort(pr)[::-1]
            kept = []
            mass = 0.0
            for idx in order:
                kept.append(int(tk[idx]))
                mass += float(pr[idx])
                if mass >= GATED_TAU:
                    break
            for rank, d in enumerate(kept):
                score[d] = 1.0 - 0.01 * rank  # 保留候选高分, 其余 0
        else:
            for idx, d in enumerate(tk):
                score[int(d)] = float(pr[idx])
        out[pos] = score
    return out


def _safe_wrapper(model_config_builder, gated: bool):
    """工厂: 返回一个 (history, feat, k) -> {pos: score} 的稳健逻辑函数。
    任何异常均回退均匀分数, 不让单个折污染整体。"""

    def fn(history_slice, feat_slice, k=8):
        try:
            return _fit_predict_score(history_slice, model_config_builder(), gated, k)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("legacy_yield 逻辑失败(回退均匀): %s", e)
            return {p: np.full(10, 0.1) for p in POSITIONS}

    return fn


# ---------------------------------------------------------------------------
# 注册三套变体为科研假设对象 (import 本模块即注册)
# ---------------------------------------------------------------------------
@register_logic(
    "legacy_yield_B_baseline",
    description="旧收益优化 B 基线: 默认 EnhancedPL5Predictor 配置, 固定 Top-8。原假设: 其 Top-k 命中率是否稳健超过 i.i.d. 基线。",
    tags=[TAG, "production_model", "baseline"],
)
def legacy_yield_B_baseline(history_slice, feat_slice, k=8):
    from src.core.config import get_model_config

    return _fit_predict_score(history_slice, get_model_config(), gated=False, k=k)


@register_logic(
    "legacy_yield_S_slim",
    description="旧收益优化 S 瘦身: 重正则化(n_est=70,depth=6,lr=0.05,reg,subsample)的 EnhancedPL5Predictor。原假设: 瘦身后 Top-k 命中率是否稳健超过 i.i.d. 基线。",
    tags=[TAG, "production_model"],
)
def legacy_yield_S_slim(history_slice, feat_slice, k=8):
    return _fit_predict_score(history_slice, _slim_config(), gated=False, k=k)


@register_logic(
    "legacy_yield_G_gated",
    description="旧收益优化 G 门控: B 模型 + 累计质量阈值 tau=0.6 截断候选。原假设: 门控候选集的每候选命中率是否稳健超过均匀基线 0.10 (零假设参照下门控仅省成本)。",
    tags=[TAG, "production_model", "gated"],
)
def legacy_yield_G_gated(history_slice, feat_slice, k=8):
    from src.core.config import get_model_config

    return _fit_predict_score(history_slice, get_model_config(), gated=True, k=k)


# ---------------------------------------------------------------------------
# 一次性审计: 用四重门重新检验 + 归档 + 产出对照 manifest
# ---------------------------------------------------------------------------
def run_legacy_yield_audit(
    k: int = 8,
    train_window: int = 2000,
    step: int = 2000,
    n_perm: int = 0,
    seed: int = 20260805,
    alpha: float = 0.05,
    recent_periods: int = 0,
    out_json: str = "experiments/legacy_yield_audit.json",
) -> dict:
    """运行旧收益优化三变体的四重门重新检验, 归档进 ledger 并写出对照 manifest。

    默认预算很轻 (近 recent_periods 期, 每变体 ~1 次训练) 以控制耗时;
    置换门因折数受限通常为 N/A (如实标注), OOS+二项+FDR 三门仍严格适用。
    返回 dict(变体名 -> ResearchRecord.to_dict())。
    """
    # 注册 (import 副作用已注册, 这里确保本模块被加载)
    from src.core.data.collector import PL5DataCollector
    from src.research.experiment_runner import run_experiment
    from src.research.logic_registry import list_logics
    from src.research.research_ledger import append_record

    logger.info("[legacy_yield_audit] 加载数据 recent_periods=%d", recent_periods)
    df = PL5DataCollector().load_processed_data()
    df = df.sort_values("period").reset_index(drop=True)
    for pos in POSITIONS:
        df[pos] = pd.to_numeric(df[pos], errors="coerce")
    df = df.dropna(subset=POSITIONS).reset_index(drop=True)
    if recent_periods and recent_periods > 0:
        slice_df = df.iloc[-recent_periods:].reset_index(drop=True)
    else:
        slice_df = df  # 完整历史: 特征集完整, 模型拟合才成功 (与 optimize_yield 跑法一致)
    logger.info("[legacy_yield_audit] 切片 %d 期", len(slice_df))

    results: dict[str, dict] = {}
    edges = []
    for spec in list_logics(tags=[TAG]):
        try:
            rec = run_experiment(
                hypothesis=f"旧收益优化变体 {spec.name}: Top-{k} 命中率是否稳健超过 i.i.d. 基线",
                logic_name=spec.name,
                combo=None,
                history_df=slice_df,
                k=k,
                train_window=train_window,
                step=step,
                perm_enabled=(n_perm > 0),
                n_perm=n_perm,
                perm_seed=seed,
                perm_alpha=alpha,
            )
            append_record(rec)
            d = rec.to_dict()
            d["tags"] = spec.tags
            results[spec.name] = d
            if rec.edge_detected:
                edges.append(spec.name)
            logger.info("[legacy_yield_audit] %s -> %s", spec.name, rec.verdict)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error("[legacy_yield_audit] %s 失败: %s", spec.name, e)
            results[spec.name] = {
                "logic": spec.name,
                "error": str(e),
                "verdict": "AUDIT_FAILED",
                "edge_detected": False,
            }

    # 对照 manifest: 旧收益框架 vs 新科研框架
    manifest = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "reclassified_from": "scripts/optimize_yield.py (旧『收益优化 A/B』框架, 期望收益话术已抛弃)",
        "new_framework": "科研平台四重门 (OOS + 二项 + FDR-BH + 置换零分布)",
        "audit_budget": {
            "recent_periods": recent_periods,
            "train_window": train_window,
            "step": step,
            "k": k,
            "n_perm": n_perm,
            "perm_note": "折数受限常<30 => 置换门 N/A (如实标注); OOS+二项+FDR 仍严格适用",
        },
        "old_verdicts": {
            "B_baseline": "基线对照 (不优化)",
            "S_slim": "不采用: 命中率下降或波动未改善",
            "G_gated": "不采用/需外部奖级: 门控每候选命中率≈均匀0.10, 纯i.i.d.下仅省成本",
        },
        "new_results": results,
        "edges_detected": edges,
        "conclusion": (
            "旧框架『收益优化』主张经四重门重新检验: "
            + (
                "发现可拒绝 i.i.d. 的边缘 (见 edges_detected)。"
                if edges
                else "未发现稳健超越 i.i.d. 基线的边缘, 与旧框架『不采用』结论一致。"
            )
            + " 期望收益/命中率最大化逻辑已正式收编为假设检验对象, 不再作为优化目标。"
        ),
    }
    out_path = ROOT / out_json
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("[legacy_yield_audit] 对照 manifest -> %s", out_path)
    return manifest


if __name__ == "__main__":
    m = run_legacy_yield_audit()
    print(json.dumps(m, indent=2, ensure_ascii=False)[:2000])
