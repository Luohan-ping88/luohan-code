"""
集成接入层 (integration)  V11.0

- run_self_evolution(): 供日循环 task_self_evolve 调用。
  全程故障隔离：任何异常都被捕获并返回状态字典，**绝不让日循环失败**。
- load_model_and_data(): 加载最新模型与处理后数据（best-effort）。
"""

from __future__ import annotations

import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import traceback
from pathlib import Path
from typing import Any

from src.core.utils.logger import get_logger

from .engine import SelfEvolutionEngine

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

_ROOT = Path(__file__).parent.parent.parent.parent
_PROCESSED = _ROOT / "data" / "processed" / "pl5_processed.csv"
_MODELS = _ROOT / "models"
_RESULTS = _ROOT / "results"
_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
_NON_FEATURE = set(
    _POSITIONS + ["period", "date", "draw_date", "draw_time", "weekday", "is_weekend"]
)


def load_model_and_data() -> tuple[Any | None, Any | None, list[str], str]:
    """加载最新模型与处理后数据。返回 (predictor, df, feature_cols, cycle)。

    feature_cols 优先采用模型训练时的真实特征列表(predictor.feature_cols, 646 维)，
    并通过特征工程管线从原始开奖数据重建对应的特征矩阵；这样解释器/漂移检测才能在
    正确的特征空间工作。模型不可用时回退到 CSV 数值列(轻量模式)。
    """
    predictor = None
    df = None
    feature_cols: list[str] = []
    cycle = "unknown"

    # 数据（原始开奖）
    try:
        import pandas as pd  # type: ignore

        if _PROCESSED.exists():
            df = pd.read_csv(_PROCESSED)
            cycle = str(int(df["period"].iloc[-1])) if "period" in df.columns else "unknown"
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[integration] 数据加载失败: {exc}")

    # 模型
    try:
        from src.core.models.enhanced_predictor import EnhancedPL5Predictor

        predictor = EnhancedPL5Predictor()
        ok = predictor.load_models(validate_integrity=False)
        if not ok or not getattr(predictor, "is_trained", False):
            logger.warning("[integration] 模型加载未成功，仅运行轻量模块")
            predictor = None
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[integration] 模型加载失败(忽略): {exc}")
        predictor = None

    # 若模型已加载，用其真实特征列表重建特征矩阵（解释器/漂移检测的正确特征空间）
    if predictor is not None and df is not None and getattr(predictor, "feature_cols", None):
        try:
            from src.core.features.engineer import FeatureEngineerV9

            fe = FeatureEngineerV9(enable_parallel=False)
            feat_df = fe.extract_all_features(df, select_top=None, enable_scaler=False)
            model_fc = list(predictor.feature_cols)
            missing = [c for c in model_fc if c not in feat_df.columns]
            if missing:
                logger.warning(
                    f"[integration] {len(missing)} 个模型特征无法重建，将以 0 填充: {missing[:5]}"
                )
                for c in missing:
                    feat_df[c] = 0.0
            # 保留位置/目标列(wan..ge 等)供解释器与漂移使用
            df = feat_df
            feature_cols = model_fc
            logger.info(f"[integration] 已重建特征矩阵 {feat_df.shape}，特征数={len(model_fc)}")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[integration] 特征重建失败(解释器将跳过): {exc}")
            # 回退：保留原始 df，但清空特征列使解释器安全跳过
            feature_cols = []
    else:
        # 轻量模式：用 CSV 数值列（无模型时不跑解释器）
        if df is not None:
            import pandas as pd  # type: ignore

            cols = [c for c in df.columns if c not in _NON_FEATURE]
            feature_cols = [c for c in cols if pd.api.types.is_numeric_dtype(df[c])]

    return predictor, df, feature_cols, cycle


def run_self_evolution(
    cycle: str | None = None, html_path: Path | None = None
) -> dict[str, Any]:
    """日循环「自进化」任务入口。永远返回 dict，不抛异常。"""
    result: dict[str, Any] = {"task": "self_evolve", "status": "SUCCESS"}
    try:
        predictor, df, feature_cols, auto_cycle = load_model_and_data()
        cycle = cycle or auto_cycle
        if df is None or not feature_cols:
            # 【F-3 修复·2026-09-03】数据/特征不可用时不再报 SUCCESS_WITH_WARNING
            # （该伪装曾导致自进化静默空转 5 周期却看似成功）。改为 FAILED 让调度器/
            # 报告如实记录，绝不伪装成功。task_self_evolve 仅记录 status 不据其 fail_task，
            # 故不会搞挂整轮；引擎层 engineer.py NaN 护栏已修，正常期 feature_cols 非空。
            result["status"] = "FAILED"
            result["warning"] = "数据/特征不可用，自进化无法执行（已如实标记 FAILED，非 SUCCESS_WITH_WARNING）"
            logger.error("[self_evolve] 数据/特征不可用，自进化跳过并标记 FAILED")
            return result

        engine = SelfEvolutionEngine()
        out_html = html_path or (_RESULTS / f"self_interpret_{cycle}.html")
        report = engine.run(predictor, df, feature_cols, cycle=cycle, html_path=out_html)
        result["report"] = {
            "drift_level": report.get("drift", {}).get("level"),
            "learning_mode": report.get("learning_mode", {}).get("mode"),
            "strategy": report.get("strategy", {}).get("strategy"),
            "lr_recommendation": report.get("adaptive_lr", {}).get("recommendation", {}),
            "module_status": report.get("modules", {}),
            "interpret_html": report.get("interpret_html"),
            "status": report.get("status"),
        }
        result["success"] = True
        logger.info(
            f"[self_evolve] 完成 cycle={cycle} drift={result['report']['drift_level']} "
            f"mode={result['report']['learning_mode']} strategy={result['report']['strategy']}"
        )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        # 绝不让日循环失败
        logger.error(f"[self_evolve] 异常(已隔离): {exc}\n{traceback.format_exc()}")
        result["status"] = "SUCCESS_WITH_WARNING"
        result["warning"] = f"自进化分析异常但已隔离: {exc}"
        result["success"] = False
    return result
