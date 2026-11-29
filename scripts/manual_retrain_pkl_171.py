"""一次性修复脚本（2026-10-06 事故方案 A，客户已批准）：
隔离 186 维污染 pkl，并按生产路径全量重训回契约 171。

背景：
    00:21 深训由旧代码长生命周期进程(pid 12908)执行，训练侧当时无 ride-along
    净化，产出 enhanced_predictor_v10.pkl trained_feature_dim=186（混入 15 个
    R8 契约外遗漏池列）。缺口①②修复后，增量训练任务(auto_scheduler_v8
    task_incremental_train)对「模型正常」判定的 pkl 只校验不重训（校验预测
    异常被 :2635 捕获仅记 warning，任务不失败），续跑无法自愈。故按方案 A
    手动触发重训。

生产路径复刻声明（零偏差原则）：
    1. 训练配置 = 生产契约锁 load_contract_lock()（select_top=171, rfe），
       与 task_incremental_train :2525 _get_best_feature_config 的契约锁路径
       完全一致。
    2. 特征工程 = extract_all_features(honor_contract=True)，同 :2531-2536。
    3. 特征对齐 = 复刻 _ensure_feature_consistency :1947-2022（含净化 +
       >20% 缺失抛错护栏），不静默 0 填充。
    4. 训练列推导 + purge_ridealong_from_contract，同 :2541-2564。
    5. 训练与保存 = predictor.fit(parallel=True) + save_models()，
       同兜底分支 :2582-2583。

安全设计：
    - pkl 先复制备份到 models/model_backups/backup_<ts>.pkl（既有命名惯例），
      再改名隔离为 .quarantined_186dim（零删除，可回滚）。
    - 重训后断言 feature_cols==171 且 trained_period==数据末尾期号，失败即
      非零退出。
"""

from __future__ import annotations

import logging
import shutil
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("manual_retrain_pkl_171")
logger.propagate = False

ROOT = Path(__file__).resolve().parents[1]
PKL_PATH = ROOT / "models" / "enhanced_predictor_v10.pkl"
BACKUP_DIR = ROOT / "models" / "model_backups"

EXPECTED_DIM = 171  # 生产契约锁 select_top=171


def snapshot_pkl(tag: str) -> None:
    import pickle

    with open(PKL_PATH, "rb") as f:
        st = pickle.load(f)
    fc = st.get("feature_cols") or []
    logger.info(
        "[%s] pkl 快照: trained_period=%s trained_feature_dim=%s feature_cols=%d",
        tag,
        st.get("trained_period"),
        st.get("trained_feature_dim"),
        len(fc),
    )


def quarantine_pkl() -> Path:
    """备份 + 改名隔离（零删除）。返回隔离后路径。"""
    ts = time.strftime("%Y%m%d_%H%M%S")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = BACKUP_DIR / f"backup_{ts}.pkl"
    shutil.copy2(PKL_PATH, backup_path)
    logger.info("已备份污染 pkl: %s", backup_path)

    quarantine_path = PKL_PATH.with_suffix(".pkl.quarantined_186dim")
    PKL_PATH.rename(quarantine_path)
    logger.info("已隔离污染 pkl: %s", quarantine_path)
    return quarantine_path


def align_features(
    df_features: pd.DataFrame, expected_feature_cols: list[str]
) -> pd.DataFrame:
    """复刻 auto_scheduler_v8._ensure_feature_consistency :1947-2022。"""
    base_cols = [
        "date",
        "period",
        "full_number",
        "parse_line",
        "wan",
        "qian",
        "bai",
        "shi",
        "ge",
    ]
    existing_base_cols = [c for c in base_cols if c in df_features.columns]
    result_df = df_features[existing_base_cols].copy()

    available_count = 0
    missing_count = 0
    for feat_col in expected_feature_cols:
        if feat_col in df_features.columns:
            result_df[feat_col] = df_features[feat_col]
            available_count += 1
        else:
            result_df[feat_col] = 0.0
            missing_count += 1

    if missing_count > 0:
        missing_ratio = missing_count / len(expected_feature_cols)
        if missing_ratio > 0.2:
            from src.core.utils.errors import ModelError

            raise ModelError(
                f"特征契约严重不一致: 期望 {len(expected_feature_cols)} 列, "
                f"缺失 {missing_count} 列 (占比 {missing_ratio:.0%} > 20%)。"
                f"特征版本与当前特征工程已分叉, 拒绝 0 填充。"
            )
        logger.warning(
            "缺失 %d 个特征(占比 %.0f%% <= 20%%)，已用0填充 (可用: %d)",
            missing_count,
            missing_ratio * 100,
            available_count,
        )
    logger.info(
        "特征列对齐完成: 输出特征=%d个 (可用:%d, 填充:%d)",
        len(expected_feature_cols),
        available_count,
        missing_count,
    )
    return result_df


def main() -> int:
    from src.core.data.collector import PL5DataCollector
    from src.core.features.engineer import (
        FeatureEngineer,
        purge_ridealong_from_contract,
    )
    from src.core.features.feature_version_manager import (
        get_feature_version_manager,
        load_contract_lock,
    )
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    if not PKL_PATH.exists():
        logger.error("目标 pkl 不存在: %s", PKL_PATH)
        return 2
    snapshot_pkl("修复前")

    # 1) 隔离污染 pkl → 兜底分支条件 not loaded 成立（同 :2579）
    quarantine_pkl()

    # 2) 数据加载（同 :2516-2521）
    collector = PL5DataCollector()
    df = collector.update_data()
    if df is None or len(df) == 0:
        logger.error("无法加载训练数据")
        return 2
    latest_period = int(df["period"].iloc[-1])
    logger.info("数据加载完成: %d 条记录, 最新期号: %d", len(df), latest_period)

    # 3) 训练配置 = 生产契约锁（同 :2525 _get_best_feature_config 契约锁路径）
    lock = load_contract_lock()
    if not lock:
        logger.error("契约锁未锁定，拒绝在无契约状态下重训")
        return 2
    best_config = lock["feature_config"]
    logger.info("契约锁配置: %s", best_config)

    # 4) 特征工程（同 :2530-2536）
    engineer = FeatureEngineer()
    df_features = engineer.extract_all_features(
        df,
        select_top=best_config["select_top"],
        feature_selection_method=best_config["feature_selection_method"],
        honor_contract=True,
    )

    # 5) 特征版本对齐（复刻 _ensure_feature_consistency :1947-2022，含净化）
    expected_feature_cols: list[str] = []
    try:
        feature_manager = get_feature_version_manager()
        latest_version = feature_manager.load_feature_version()
        if latest_version:
            expected_feature_cols = list(
                latest_version.get("feature_cols") or []
            )
            version_id = latest_version.get("version_id", "unknown")
            if expected_feature_cols:
                expected_feature_cols, removed = purge_ridealong_from_contract(
                    expected_feature_cols
                )
                if removed:
                    logger.warning(
                        "特征版本 %s 含 %d 个契约外 ride-along 列，对齐前已净化 "
                        "(%d -> %d 列)",
                        version_id,
                        len(removed),
                        len(expected_feature_cols) + len(removed),
                        len(expected_feature_cols),
                    )
                logger.info(
                    "从特征版本 %s 加载期望特征列: %d 个",
                    version_id,
                    len(expected_feature_cols),
                )
    except Exception as e:
        logger.warning("加载特征版本失败: %s", e)

    if expected_feature_cols:
        df_features = align_features(df_features, expected_feature_cols)

    # 6) 训练列推导 + 净化（同 :2541-2564）
    feature_cols = [
        col
        for col in df_features.columns
        if col
        not in [
            "date",
            "period",
            "full_number",
            "parse_line",
            "wan",
            "qian",
            "bai",
            "shi",
            "ge",
        ]
    ]
    feature_cols, ridealong = purge_ridealong_from_contract(feature_cols)
    if ridealong:
        logger.info(
            "[训练侧] 剔除 %d 个 R8 契约外遗漏池列: 契约 %d 列",
            len(ridealong),
            len(feature_cols),
        )
    logger.info("特征工程完成: %d 个特征", len(feature_cols))
    if len(feature_cols) != EXPECTED_DIM:
        logger.error(
            "训练列数 %d != 契约 %d，中止（不训练不保存）", len(feature_cols), EXPECTED_DIM
        )
        return 2

    # 7) 全量训练兜底（同 :2582-2586）
    predictor = EnhancedPL5Predictor()
    t0 = time.time()
    predictor.fit(df_features, feature_cols, parallel=True)
    predictor.save_models()
    logger.info(
        "全量训练完成: 截止期号 %s, 预测目标期 %s, 耗时 %.1f 分钟",
        predictor.trained_period,
        (predictor.trained_period or 0) + 1,
        (time.time() - t0) / 60,
    )

    # 8) 验证新 pkl
    import pickle

    with open(PKL_PATH, "rb") as f:
        st = pickle.load(f)
    fc = st.get("feature_cols") or []
    dim = st.get("trained_feature_dim")
    tp = st.get("trained_period")
    logger.info(
        "修复后 pkl: trained_period=%s trained_feature_dim=%s feature_cols=%d",
        tp,
        dim,
        len(fc),
    )
    ok = len(fc) == EXPECTED_DIM and dim == EXPECTED_DIM and tp == latest_period
    if not ok:
        logger.error(
            "验证失败: 期望 dim=%d trained_period=%d", EXPECTED_DIM, latest_period
        )
        return 1
    logger.info("验证通过: pkl 已回契约 %d 维", EXPECTED_DIM)
    return 0


if __name__ == "__main__":
    sys.exit(main())
