#!/usr/bin/env python
"""
PL5 V10.4 主程序 - 统一入口
整合传统编排器和Agent编排器，支持6模型融合预测

用法:
  python main.py train          # 执行训练流程
  python main.py predict        # 执行预测流程
  python main.py analyze        # 执行分析并发送邮件
  python main.py schedule       # 启动自动调度器
  python main.py schedule --once # 执行单次完整流程
  python main.py status         # 查看系统状态
  python main.py --help         # 显示帮助
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.core.config import init_dirs
from src.core.utils.logger import logger

# 【C-22 修复 2026-09-07】显式初始化核心目录（替代原 config.py 模块级 mkdir 导入副作用）
init_dirs()

# 【审计 H5 2026-10-25】启动即生成有效配置快照，供排障/审计/下游消费。
try:
    from src.core.config_effective import snapshot_effective_config

    snapshot_effective_config()
except Exception as _cfg_err:  # 边界统一捕获异常并记录（含异常对象）
    logger.warning(f"[effective_config] 启动快照失败(非阻断): {_cfg_err!r}")


def check_environment():
    """检查运行环境"""
    checks = {
        "python_version": sys.version_info >= (3, 8),
        "data_dir": Path("data").exists(),
        "models_dir": Path("models").exists(),
        "logs_dir": Path("logs").exists(),
        "config_dir": Path("config").exists(),  # 【修复BUG-M02】src/config → config/
    }

    all_passed = all(checks.values())

    if not all_passed:
        logger.warning("环境检查未通过:")
        for name, passed in checks.items():
            if not passed:
                logger.warning(f"  {name}: FAIL")

        if not checks["data_dir"]:
            Path("data/raw").mkdir(parents=True, exist_ok=True)
            Path("data/processed").mkdir(parents=True, exist_ok=True)
            logger.info("  已自动创建 data 目录")

        if not checks["models_dir"]:
            Path("models").mkdir(parents=True, exist_ok=True)
            logger.info("  已自动创建 models 目录")

        if not checks["logs_dir"]:
            Path("logs").mkdir(parents=True, exist_ok=True)
            logger.info("  已自动创建 logs 目录")

        # 自动创建缺失目录后重新判定，避免因"已自愈"而仍报失败
        checks = {
            "python_version": sys.version_info >= (3, 8),
            "data_dir": Path("data").exists(),
            "models_dir": Path("models").exists(),
            "logs_dir": Path("logs").exists(),
            "config_dir": Path("config").exists(),
        }

    # 【M-25】原实现恒 return True（函数名与返回值不符）：调用方无法据此决定是否继续，
    # 环境缺失时流程照跑，最终在与环境无关的深处报错，难以定位。改为返回真实结果。
    return all(checks.values())


def _resolve_contract_feature_cols(df_features, positions: list[str]) -> list[str]:
    """把特征矩阵对齐到生产契约列集（手动入口专用）。

    与 ``auto_scheduler_v8.task_train`` 的契约净化逻辑共用同一真源：
      1) 优先使用 ``models/feature_versions/latest.json`` 的 ``feature_cols``（当前 171 列）；
      2) 缺失列补 0.0（不引入新语义），多余列丢弃；
      3) 无契约快照时回退到 ``purge_ridealong_from_contract`` 剔除 R8 遗漏池列。

    背景：原实现直接取「全部非标签列」作为训练特征，未剔除契约外 ride-along 列，
    会产出 186 列模型并覆盖生产模型（与主链 171 列契约不一致）。
    """
    from src.core.features.engineer import purge_ridealong_from_contract
    from src.core.features.feature_version_manager import get_feature_version_manager

    vm = get_feature_version_manager()
    latest = vm.load_feature_version() or {}
    contract = list(latest.get("feature_cols") or [])

    labels = ["period", "date", "full_number", *positions]
    if contract:
        missing = [c for c in contract if c not in df_features.columns]
        for col in missing:
            df_features[col] = 0.0
        dropped = [c for c in df_features.columns if c not in contract and c not in labels]
        if missing:
            logger.warning(f"[CONTRACT] 补齐缺失契约列 {len(missing)} 个（置 0）")
        if dropped:
            logger.warning(f"[CONTRACT] 丢弃契约外列 {len(dropped)} 个: {dropped[:10]}")
        return contract

    cols = [c for c in df_features.columns if c not in labels]
    cols, ridealong = purge_ridealong_from_contract(cols)
    if ridealong:
        logger.info(f"[CONTRACT] 无契约快照，已剔除 R8 遗漏池列 {len(ridealong)} 个")
    return cols


def _save_models_guarded(
    predictor, feature_cols: list[str], *, force: bool, allow_no_contract: bool | None = None
) -> bool:
    """保存模型前校验特征列数；不一致时默认拒绝，``force=True`` 先备份再覆盖。"""
    from src.core.features.feature_version_manager import get_feature_version_manager

    latest = get_feature_version_manager().load_feature_version() or {}
    expect = int(latest.get("feature_count") or 0)
    if not expect:
        from src.core.features.training_frame import allow_no_contract_flag

        if not (force or allow_no_contract_flag(allow_no_contract)):
            logger.error(
                "[CONTRACT-GUARD] 契约快照缺失（expect=0），拒绝静默写入 models/ 以免产出"
                "与生产契约不可互换的模型。确需覆盖请加 --force 或 --allow-no-contract。"
            )
            return False
        logger.warning(
            "[CONTRACT-GUARD] 契约快照缺失但已显式放行：模型列数以实际训练为准（%d 列），"
            "该模型不应直接进入生产。",
            len(feature_cols),
        )
    if expect and len(feature_cols) != expect:
        if not force:
            logger.error(
                "[CONTRACT-GUARD] 特征列数 %d != 契约 %d，拒绝写入 models/。"
                "确需覆盖请加 --force（会先备份 *.pkl 到 models/_backup_<ts>/）",
                len(feature_cols),
                expect,
            )
            return False
        import shutil

        from src.core.config import MODELS_DIR

        backup = MODELS_DIR / f"_backup_{datetime.now():%Y%m%d_%H%M%S}"
        backup.mkdir(parents=True, exist_ok=True)
        for pkl in MODELS_DIR.glob("*.pkl"):
            shutil.copy2(pkl, backup / pkl.name)
        logger.warning(f"[CONTRACT-GUARD] --force 覆盖生产模型，原模型已备份至 {backup}")

    predictor.save_models()
    return True


def cmd_train(args):
    """执行训练流程"""
    logger.info("=" * 60)
    logger.info("PL5 V10.4 训练流程")
    logger.info("=" * 60)

    from src.core.data.collector import PL5DataCollector
    from src.core.features.engineer import FeatureEngineer
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    collector = PL5DataCollector()
    df = collector.update_data()
    if df is None or len(df) == 0:
        logger.error("无法加载数据")
        return False
    logger.info(f"数据加载完成: {len(df)} 条记录, 最新期号: {df['period'].iloc[-1]}")

    # 【P0-1 统一真源】特征提取/契约净化由 src/core/features/training_frame.build_training_frame
    # 统一实现，与主链 task_train 同口径（select_top 取自 best_feature_config，非 None）。
    from src.core.features.training_frame import build_training_frame

    from src.core.features.training_frame import ContractMissingError

    try:
        df_features, feature_cols, feat_meta = build_training_frame(
            df,
            engineer=FeatureEngineer(),
            allow_no_contract=getattr(args, "allow_no_contract", None),
        )
    except ContractMissingError as exc:
        logger.error("[P0-2] %s", exc)
        return False
    logger.info(
        f"特征工程完成: {len(feature_cols)} 个特征（契约对齐={feat_meta.contract_used}，"
        f"select_top={feat_meta.select_top}）"
    )

    predictor = EnhancedPL5Predictor()
    start = datetime.now()
    predictor.fit(df_features, feature_cols, parallel=not args.sequential)
    elapsed = (datetime.now() - start).total_seconds()
    logger.info(f"训练完成, 耗时: {elapsed:.1f}s")

    if not _save_models_guarded(
        predictor,
        feature_cols,
        force=getattr(args, "force", False),
        allow_no_contract=getattr(args, "allow_no_contract", None),
    ):
        return False
    logger.info("模型已保存")

    import json

    training_info = {
        "model_version": "V10.4",
        "training_time": elapsed,
        "feature_count": len(feature_cols),
        "data_count": len(df),
        "latest_period": str(df["period"].iloc[-1]),
        "training_status": "SUCCESS",
        "models": {
            "stacking": True,
            "hmm": bool(predictor.hmm_models),
            "copula": predictor.copula_model is not None,
            "bsts": bool(predictor.bsts_models),
            "mamba": predictor.mamba_predictor is not None,
            "itransformer": predictor.itransformer_predictor is not None,
            "bayesian_quantifier": predictor.bayesian_quantifier is not None,
        },
    }
    from src.core.config import LOGS_DIR

    training_info_path = LOGS_DIR / "training_info.json"
    with open(training_info_path, "w", encoding="utf-8") as f:
        json.dump(training_info, f, indent=2, ensure_ascii=False)
    logger.info(f"训练信息已保存: {training_info_path}")

    return True


def cmd_predict(args):
    """执行预测流程"""
    logger.info("=" * 60)
    logger.info("PL5 V10.4 预测流程")
    logger.info("=" * 60)

    from src.core.data.collector import PL5DataCollector
    from src.core.features.engineer import FeatureEngineer
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    collector = PL5DataCollector()
    df = collector.update_data()
    if df is None or len(df) == 0:
        logger.error("无法加载数据")
        return False

    engineer = FeatureEngineer()
    # 契约对齐：predict 阶段同样走 build_training_frame（P0-1 单一真源），
    # 不再用「全部非标签列」（会混入 date 与 15 个 R8 契约外 ride-along 列）。
    from src.core.features.training_frame import build_training_frame

    from src.core.features.training_frame import ContractMissingError

    try:
        df_features, contract_cols, _feat_meta = build_training_frame(
            df,
            engineer=engineer,
            allow_no_contract=getattr(args, "allow_no_contract", None),
        )
    except ContractMissingError as exc:
        logger.error("[P0-2] %s", exc)
        return False

    predictor = EnhancedPL5Predictor()
    model_loaded = predictor.load_models()

    positions = ["wan", "qian", "bai", "shi", "ge"]
    if not model_loaded:
        logger.warning("未找到已训练模型，执行即时训练...")
        feature_cols = contract_cols
        predictor.fit(df_features, feature_cols, parallel=False)
        if not _save_models_guarded(
            predictor,
            feature_cols,
            force=getattr(args, "force", False),
            allow_no_contract=getattr(args, "allow_no_contract", None),
        ):
            return False
        latest_features = df_features[feature_cols].iloc[-1].values
    else:
        # 【关键修复】使用模型训练时保存的 feature_cols，避免 RFE 漂移
        if predictor.feature_cols and len(predictor.feature_cols) > 0:
            missing = [c for c in predictor.feature_cols if c not in df_features.columns]
            if missing:
                logger.warning(f"模型特征列中有 {len(missing)} 个缺失，改用契约列集")
                feature_cols = contract_cols
            else:
                feature_cols = predictor.feature_cols
                logger.info(
                    f"[cmd_predict] 使用模型训练时的 {len(feature_cols)} 个特征列（特征漂移已修复）"
                )
            latest_features = df_features[feature_cols].iloc[-1].values
        else:
            feature_cols = contract_cols
            latest_features = df_features[feature_cols].iloc[-1].values
    recent_data = {pos: df[pos].values for pos in positions}
    predictions = predictor.predict(latest_features, recent_data, top_k=8)

    position_names = {"wan": "万位", "qian": "千位", "bai": "百位", "shi": "十位", "ge": "个位"}
    logger.info("\n预测结果:")
    for pos in positions:
        pred = predictions[pos]
        weights = pred.get("weights_used", {})
        logger.info(f"  {position_names[pos]}: Top-8={pred['top_k']}, Top-3={pred['top_k'][:3]}")
        if weights:
            w_str = ", ".join([f"{k}={v:.2f}" for k, v in weights.items()])
            logger.info(f"    权重: [{w_str}]")

    import json

    from src.core.config import RESULTS_DIR

    last_period = int(df["period"].iloc[-1])
    next_period = str(last_period + 1)
    result_path = RESULTS_DIR / f"prediction_{next_period}.json"
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "period": next_period,
                "predictions": {pos: predictions[pos] for pos in positions},
                "timestamp": datetime.now().isoformat(),
            },
            f,
            indent=2,
            ensure_ascii=False,
            default=str,
        )
    logger.info(f"预测结果已保存: {result_path}")

    return True


def cmd_analyze(args):
    """执行分析并发送邮件"""
    logger.info("=" * 60)
    logger.info("PL5 V10.4 分析与邮件发送")
    logger.info("=" * 60)

    from src.app.analyze_and_send import analyze_and_send

    result = analyze_and_send()

    if result:
        logger.info("分析完成，邮件已发送")
        return True
    else:
        logger.error("分析失败")
        return False


def cmd_schedule(args):
    """启动自动调度器"""
    logger.info("=" * 60)
    logger.info("PL5 V10.4 自动调度器")
    logger.info("=" * 60)

    from src.app.auto_scheduler_v8 import AutoSchedulerV8

    scheduler = AutoSchedulerV8()
    logger.info("调度器已初始化")

    if args.once:
        logger.info("执行单次完整流程 (run_full_pipeline)...")
        # 【修复BUG-M01】原代码调用了不存在的 task_data_update/task_report 方法；
        # 正确做法是调用 run_full_pipeline()，它会依序执行完整的佐证链
        success = scheduler.run_full_pipeline()
        logger.info(f"单次流程执行{'成功' if success else '失败'}")
        # 【2026-08-24 修复·进程退出保障】单次流程结束后必须强制退出进程。
        # 历史缺陷：run_full_pipeline 内 joblib/loky 进程池会留下非 daemon 管理线程，
        # 且其内部并行提交曾发生嵌套死锁使主线程永不 return，导致 `schedule --once`
        # 进程(pl5_daily.py)永久挂起、持续占用内存、阻碍下一周期 preflight 通过。
        # 此处 os._exit 强制退出(注: os._exit 不执行 atexit 钩子, 故必须显式清理)。
        import os

        # os._exit 会跳过 atexit 钩子, 故在退出前手动释放 run lock 与 loky 资源,
        # 避免 .scheduler_run_lock 残留导致下次启动误判/告警。
        try:
            if hasattr(scheduler, "_release_run_lock"):
                scheduler._release_run_lock()
        except Exception:
            logger.warning('[silent-except] main.py:L263 in cmd_schedule: Exception 异常被静默吞掉，已留痕', exc_info=True)
            pass
        try:
            from joblib.externals.loky import get_reusable_executor

            get_reusable_executor().shutdown(wait=False)
        except Exception:
            logger.warning('[silent-except] main.py:L269 in cmd_schedule: Exception 异常被静默吞掉，已留痕', exc_info=True)
            pass
        os._exit(0 if success else 1)

    logger.info("启动定时调度模式...")
    logger.info("按 Ctrl+C 停止调度器")

    try:
        # 调用AutoSchedulerV8的run()方法启动真正的调度器
        scheduler.run()
    except KeyboardInterrupt:
        logger.info("调度器已停止")

    return True


def cmd_status(args):
    """查看系统状态"""
    logger.info("=" * 60)
    logger.info("PL5 V10.4 系统状态")
    logger.info("=" * 60)

    import json

    data_version_path = Path("models/data_version.json")
    if data_version_path.exists():
        with open(data_version_path, "r", encoding="utf-8") as f:
            dv = json.load(f)
        logger.info(f"数据版本: {dv.get('version', 'N/A')}")
        logger.info(f"  最新期号: {dv.get('latest_period', 'N/A')}")
        logger.info(f"  记录数量: {dv.get('record_count', 'N/A')}")
        logger.info(f"  更新时间: {dv.get('last_update', 'N/A')}")
    else:
        logger.warning("数据版本信息未找到")

    training_info_path = Path("logs/training_info.json")
    if training_info_path.exists():
        with open(training_info_path, "r", encoding="utf-8") as f:
            ti = json.load(f)
        logger.info("\n训练信息:")
        logger.info(f"  模型版本: {ti.get('model_version', 'N/A')}")
        logger.info(f"  训练状态: {ti.get('training_status', 'N/A')}")
        logger.info(f"  训练时间: {ti.get('training_time', 0):.1f}s")
        logger.info(f"  特征数量: {ti.get('feature_count', 'N/A')}")
        logger.info(f"  数据数量: {ti.get('data_count', 'N/A')}")
        logger.info(f"  最新期号: {ti.get('latest_period', 'N/A')}")
        models = ti.get("models", {})
        if models:
            logger.info("  模型状态:")
            for name, active in models.items():
                logger.info(f"    {name}: {'已启用' if active else '未启用'}")
    else:
        logger.warning("训练信息未找到")

    model_files = list(Path("models").glob("*.pkl"))
    logger.info(f"\n模型文件: {len(model_files)} 个")
    for mf in sorted(model_files)[-5:]:
        size_mb = mf.stat().st_size / 1024 / 1024
        logger.info(f"  {mf.name} ({size_mb:.1f}MB)")

    return True


def main():
    """主函数"""
    parser = argparse.ArgumentParser(
        description="PL5 V10.4 排列五智能预测系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py train              # 执行训练
  python main.py train --sequential # 顺序训练(不并行)
  python main.py predict            # 执行预测
  python main.py analyze            # 分析并发送邮件
  python main.py schedule           # 启动调度器
  python main.py schedule --once    # 执行单次完整流程
  python main.py status             # 查看系统状态
        """,
    )

    subparsers = parser.add_subparsers(dest="command", help="可用命令")

    train_parser = subparsers.add_parser("train", help="执行训练流程")
    train_parser.add_argument("--sequential", action="store_true", help="顺序训练(不使用并行)")
    train_parser.add_argument(
        "--allow-no-contract",
        action="store_true",
        help="契约快照缺失时仍允许训练（默认 fail-loud；不应用于生产）",
    )
    train_parser.add_argument(
        "--force", action="store_true", help="允许覆盖生产模型（会先备份 *.pkl 到 models/_backup_<ts>/）"
    )

    predict_parser = subparsers.add_parser("predict", help="执行预测流程")
    predict_parser.add_argument(
        "--force", action="store_true", help="即时训练时允许覆盖生产模型（会先备份 *.pkl）"
    )
    predict_parser.add_argument(
        "--allow-no-contract",
        action="store_true",
        help="契约快照缺失时仍允许即时训练（默认 fail-loud）",
    )
    subparsers.add_parser("analyze", help="分析并发送邮件")

    schedule_parser = subparsers.add_parser("schedule", help="启动自动调度器")
    schedule_parser.add_argument("--once", action="store_true", help="执行单次完整流程后退出")

    subparsers.add_parser("status", help="查看系统状态")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 1

    # 【M-25 闭环】消费 check_environment 的真实返回值：环境缺失时终止，
    # 避免流程跑到与环境无关的深处才报错。
    if not check_environment():
        logger.error("环境检查未通过：请先修复 data/models/logs/config 目录后重试")
        return 1

    commands = {
        "train": cmd_train,
        "predict": cmd_predict,
        "analyze": cmd_analyze,
        "schedule": cmd_schedule,
        "status": cmd_status,
    }

    try:
        result = commands[args.command](args)
        return 0 if result else 1
    except KeyboardInterrupt:
        logger.info("用户中断程序")
        return 0
    except Exception as e:
        logger.error(f"程序执行异常: {e}")
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
