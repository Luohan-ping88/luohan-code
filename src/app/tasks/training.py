"""训练相关任务（自 src/app/auto_scheduler_v8.py 拆分）。"""

from __future__ import annotations

import json
import os

from src.app.scheduler.helpers import _out_of_sample_top1
from src.core.config import LOGS_DIR
from src.core.features.feature_version_manager import get_feature_version_manager
from src.core.utils.errors import (
    ConfigError,
    ConfigValueError,
    DataError,
    ModelError,
)
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)


def run_train(self):
    """对下一期进行深度训练（22:00-02:00）"""
    logger.info("=" * 80)
    logger.info("【任务4】深度学习训练")
    logger.info("=" * 80)
    self.log_status("深度学习", "开始执行", 0)

    start_time = now_utc8()
    task_name = "training"

    if self.workflow_enabled and self.orchestrator:
        self.orchestrator.start_task(task_name)

    try:
        from src.core.data.collector import PL5DataCollector
        from src.core.features.engineer import FeatureEngineer
        from src.core.models.enhanced_predictor import EnhancedPL5Predictor
        from src.core.self_learning import SelfLearningSystem

        self.log_status("深度学习", "加载数据", 5)
        collector = PL5DataCollector()
        # 下游任务：先判本周期 data_fetch 是否成功联网；命中则读盘，否则回退重拉。
        df = collector.get_data_for_cycle()
        if df is None or len(df) == 0:
            raise ValueError("无法加载训练数据")
        logger.info(f"  数据加载完成: {len(df)} 条记录")
        logger.info(f"  最新期号: {df['period'].iloc[-1]}")

        self.log_status("深度学习", "动态特征验证", 15)
        # 【V10.4修复】深度训练时强制执行动态特征验证
        # 这是客户期望的核心功能：训练中智能动态应用多个特征组来检验训练最优效果
        best_config = self._get_best_feature_config(force_validate=True)
        # 【V10.1修复】保存配置供后续预测任务使用
        self._save_feature_config(best_config)

        # 【评估反馈闭环】读取上一周期评估反馈：若最佳策略为 RFE，则本周期强制用 RFE 特征选择
        # （单向安全：只在评估确认 RFE 更优时启用，绝不退化成 'all' 加剧过拟合）
        try:
            from src.core.config import MODELS_DIR

            fb_path = MODELS_DIR / "evaluation_feedback.json"
            if fb_path.exists():
                with open(fb_path, "r", encoding="utf-8") as f:
                    fb = json.load(f)
                if fb.get("feature_selection") == "rfe":
                    best_config["feature_selection_method"] = "rfe"
                    logger.info(
                        f"  [评估反馈] 上一周期最佳策略={fb.get('best_strategy_name')} 使用 RFE，"
                        f"本周期沿用 RFE 特征选择 (Top-3={fb.get('top3_accuracy')})"
                    )
                else:
                    logger.info(
                        f"  [评估反馈] 上一周期最佳策略={fb.get('best_strategy_name')} 非 RFE，"
                        f"保持特征优化既定方法={best_config.get('feature_selection_method')}"
                    )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"  读取评估反馈失败(不影响训练): {e}")

        # 【数学理论阶段 2026-12-15】消费上一步产出的可复核结论（白名单 + 有界 + 同周期）。
        # 无可用 directive / 降级 / 过期 / 异常 ⇒ 空 dict，训练行为与未接入前逐位一致。
        try:
            from src.core.research.math_theory_bridge import training_overrides

            _mt = training_overrides()
            _mt_method = _mt.get("feature_selection_method")
            if _mt_method and _mt_method != best_config.get("feature_selection_method"):
                logger.info(
                    "[数学理论] 采用已验证结论调整特征选择: %s -> %s（证据见 "
                    "models/math_theory_directive.json）",
                    best_config.get("feature_selection_method"),
                    _mt_method,
                )
                best_config["feature_selection_method"] = _mt_method
            elif _mt_method:
                logger.info("[数学理论] 与既有特征选择一致(%s)，不重复改动", _mt_method)
            else:
                logger.info("[数学理论] 本周期无可用训练输入（降级/证据不足）⇒ 保持既有配置")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"  读取数学理论输入失败(不影响训练): {e}")

        self.log_status("深度学习", "特征工程", 20)
        engineer = FeatureEngineer()
        df_features = engineer.extract_all_features(
            df,
            select_top=best_config["select_top"],
            feature_selection_method=best_config["feature_selection_method"],
            honor_contract=True,
        )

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
        # 【2026-10-06 事故修复·训练侧净化(断根)】df 含 15 个 R8 契约外遗漏池
        # ride-along 列(观察用, 未经 RFE/FDR 门控)。上述推导按「全部非标签列」
        # 取列会把它们混进训练矩阵(v20261006_002113 实证: trained_feature_dim=186,
        # metadata.feature_count=186)，违反「新特征须过 FDR/样本外门控才启用」铁律。
        # 单一真源剔除后, 训练矩阵/超参/版本登记全链统一回契约 171。
        from src.core.features.engineer import purge_ridealong_from_contract

        feature_cols, _train_ridealong = purge_ridealong_from_contract(feature_cols)
        if _train_ridealong:
            logger.info(
                "  [训练侧] 剔除 %d 个 R8 契约外遗漏池列(未经门控, 不进训练矩阵): 契约 %d 列",
                len(_train_ridealong),
                len(feature_cols),
            )
        logger.info(f"  特征工程完成: {len(feature_cols)} 个特征")

        # 【V10.7 HPO】加载/运行超参数优化并注入生产训练配置
        self.log_status("深度学习", "超参数优化", 25)
        mc = self._load_or_run_hyperparams(df_features, feature_cols)
        # 【T15·P1】训练侧 K5 通道（默认 OFF）：读取上一周期已裁决 K5 卡改 mc；
        # 默认 k5_training_enabled=false → mc 逐样本不变（零行为改动）。
        # 同时标定成本预算守卫基线（SG-16，非阻断）。
        try:
            from src.core.self_learn_guidance.guidance_bridge import (
                BudgetGuard,
                apply_training_guidance,
            )

            BudgetGuard.enter_cycle()
            mc = apply_training_guidance(mc)
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[guidance] K5 训练指导失败(忽略, 走基线): {_e}")
        # 【P-6】每周期一次 phase2 A/B 实验自动评估（best-effort, 非阻断）：
        # 含 TTL 超龄自动暂停与晋级建议输出；整体吞错，绝不影响主训练流程。
        try:
            self._phase2_ab_autoeval()
        except Exception as _ab_hook_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[phase2_ab] 自动评估钩子异常(非阻断, 已忽略): %s", _ab_hook_err)
        sls = SelfLearningSystem(model_config=mc)
        latest_period = int(df["period"].iloc[-1])
        learning_decision = sls.decide_learning_action()
        # 【T18·P1】成本预算守卫打点（self_evolve 步；非阻断，失败忽略）
        try:
            from src.core.self_learn_guidance.guidance_bridge import BudgetGuard

            BudgetGuard.sample_point("self_evolve")
        except Exception:
            logger.warning(
                "[guidance] BudgetGuard.sample_point('self_evolve') 失败(非阻断，已留痕)",
                exc_info=True,
            )
        # 【审计 H3 2026-10-25】训练只消费“上一周期契约”。
        # 本周期契约由主链末尾 task_learning_contract 在 signal/horizon/
        # self_evolve/evaluation 全部产出后统一生成一次；此处不再重复 evaluate，
        # 避免同一 cycle 两条矛盾记录 + cooldown 误伤。
        super_learning = {
            "action": "observe",
            "gates": {"signal": False},
            "confidence": 0.0,
            "source": "no_previous_contract",
        }
        try:
            from src.core.adaptive.super_learning import (
                load_previous_super_learning_decision,
            )

            _prev_contract = load_previous_super_learning_decision(
                latest_period, max_age_cycles=2
            )
            if _prev_contract:
                super_learning = _prev_contract
                logger.info(
                    f"  [学习契约] 训练消费上一周期契约: cycle={_prev_contract.get('cycle')} "
                    f"action={_prev_contract.get('action')} "
                    f"confidence={_prev_contract.get('confidence')}"
                )
            else:
                logger.info(
                    "  [学习契约] 无上一周期契约或已过期 → 训练保持 self_learning 决策"
                )
        except Exception as _prev_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"  [学习契约] 读取上一周期契约失败(按无契约处理): {_prev_exc}")
        logger.info(
            f"  [学习决策] action={learning_decision['action']} "
            f"confidence={learning_decision['confidence']} "
            f"reason={learning_decision['rationale']}"
        )

        self.log_status("深度学习", "全量训练", 30)

        predictor = EnhancedPL5Predictor(model_config=mc)

        # 加载旧模型（仅用于日志对比，不用于增量）
        loaded = predictor.load_models()
        if loaded and predictor.trained_period is not None:
            logger.info(
                f"  旧模型历史数据截止期号: {predictor.trained_period}, 当前最新期号: {latest_period}"
            )
        else:
            logger.info("  无可用旧模型或无训练期号记录，首次全量训练")

        predictor.apply_weakness_diagnosis(sls.diagnose_weaknesses())

        training_action = learning_decision.get("action", "full_retrain")
        coordinated_action = super_learning.get("action")
        # 【2026-08-30 修复 F6】统一契约的增量/全量重训建议须经 auto_apply_allowed 闸门：
        # auto_apply=False 时永不落地(与「重训类建议永不落地」保持一致)，仅记录可审计；
        # 此前 context 门因调用点未传 drift/strategy/lr 上下文而恒 False，使增量重训建议不可达。
        if coordinated_action in {"incremental_retrain", "full_retrain"} and super_learning.get(
            "auto_apply_allowed", False
        ):
            training_action = coordinated_action
        elif coordinated_action in {
            "collect_more_data",
            "validate_signal",
            "monitor_and_validate",
        }:
            # 统一契约只阻止正常适应；低性能触发的恢复性重训仍然保留。
            if training_action != "full_retrain":
                training_action = "monitor_and_validate"
        model_is_current = (
            loaded
            and predictor.trained_period is not None
            and latest_period <= predictor.trained_period
        )
        if training_action == "monitor_and_validate" and model_is_current:
            logger.info("  [学习决策] 模型已覆盖最新数据，跳过重复训练，进入样本外验证")
        else:
            incremental = training_action == "incremental_retrain" and loaded
            mode_label = "增量适应" if incremental else "全量训练"
            logger.info(
                f"  [学习决策] 执行{mode_label} "
                f"(action={training_action}, 最新历史数据截止期号: {latest_period})"
            )
            self.log_status("深度学习", mode_label, 40)
            try:
                predictor.fit(df_features, feature_cols, parallel=True, incremental=incremental)
            except Exception as incremental_error:
                if not incremental:
                    raise
                logger.warning(f"  [学习决策] 增量适应失败，回退全量训练: {incremental_error}")
                predictor.fit(df_features, feature_cols, parallel=True, incremental=False)
            candidate_check = predictor.validate_candidate_model()
            if not candidate_check["passed"]:
                raise ModelError(f"候选模型校验失败: {candidate_check['checks']}")
            predictor.save_models()
            logger.info(
                f"  {mode_label}完成 (截止期号: {predictor.trained_period}，"
                f"预测目标期: {predictor.trained_period + 1})"
            )

        # 【修复BUG-03】将无限while循环改为有界强化训练：
        # 最多执行 MAX_EXTRA_ROUNDS 轮，基于验证集精度决定是否追加训练，
        # 防止永久阻塞调度线程。
        elapsed = (now_utc8() - start_time).total_seconds() / 3600
        logger.info(f"  实际训练时长: {elapsed:.1f} 小时")

        MAX_EXTRA_ROUNDS = 1  # 最多额外强化轮次
        max_training_hours = 10.0  # 绝对上限（小时）
        extra_round = 0

        # 基于验证集精度决定是否追加训练
        # 使用最近 N 期作为验证集做回测
        positions = ["wan", "qian", "bai", "shi", "ge"]
        verification_window = min(20, len(df_features) - 1)
        accuracy_threshold = 0.10  # Top-1 精度阈值（5个位置平均，随机基线≈10%）

        # 【B6修复】样本外验证：之前 predictor 在全量数据训练后又回测末尾窗口，
        # 属训练集内验证（数据泄漏），准确率虚高。现改为在「不含验证窗口」的数据上
        # 训练独立的验证模型 val_predictor，再对验证窗口做前向预测，保证评估真实。
        holdout = verification_window
        if holdout >= 2:
            val_train_df = df_features.iloc[:-holdout].copy()
            try:
                val_predictor = EnhancedPL5Predictor(model_config=mc)
                val_predictor.fit(val_train_df, feature_cols, parallel=True)
                logger.info(
                    f"  [验证集] 独立前向验证模型已训练（留出 {holdout} 期作样本外验证）"
                )
            except Exception as val_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [验证集] 独立验证模型训练失败，回退为 None: {val_err}")
                val_predictor = None
        else:
            val_predictor = None

        def _evaluate_validation_accuracy():
            """在验证窗口上做前向预测，返回 Top-1 平均精度（样本外，无泄漏）"""
            return _out_of_sample_top1(
                val_predictor, df_features, feature_cols, positions, verification_window, logger
            )

        best_accuracy = _evaluate_validation_accuracy()
        logger.info(f"  [验证集] 初始 Top-1 样本外精度: {best_accuracy:.4f}")

        while extra_round < MAX_EXTRA_ROUNDS and elapsed < max_training_hours:
            # 仅当验证集精度未达阈值时才追加训练
            if best_accuracy >= accuracy_threshold:
                logger.info(
                    f"  [强化训练] 验证集精度 {best_accuracy:.4f} 已达阈值 {accuracy_threshold}，跳过强化训练"
                )
                break

            extra_round += 1
            logger.info(
                f"  [强化训练] 第{extra_round}轮，验证集精度 {best_accuracy:.4f} 未达阈值，追加训练"
            )
            self.log_status("深度学习", f"强化训练{extra_round}/{MAX_EXTRA_ROUNDS}", 90)

            try:
                # 重新全量训练（不使用 warm_start，因为 fit() 会重置模型，warm_start 无效）
                predictor.fit(df_features, feature_cols, parallel=True)
                predictor.save_models()
                logger.info(f"  [强化训练] 第{extra_round}轮完成")

                # 重新评估精度
                new_accuracy = _evaluate_validation_accuracy()
                logger.info(f"  [验证集] 强化后 Top-1 精度: {new_accuracy:.4f}")
                if new_accuracy > best_accuracy:
                    best_accuracy = new_accuracy
                    logger.info("  [验证集] 精度提升，继续保留强化结果")
                else:
                    logger.info("  [验证集] 精度未提升，停止强化训练")
                    break
            except Exception as reinforce_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [强化训练] 第{extra_round}轮失败，跳过: {reinforce_err}")

            elapsed = (now_utc8() - start_time).total_seconds() / 3600
            if elapsed >= max_training_hours:
                logger.info(f"  已达最大训练时长 {max_training_hours}h，停止")
                break

        # 【2026-09-01 修复·契约标签真实化】生产深度训练经 honor_contract=True：
        # 直接加载 latest.json 契约列(171列) 并跳过 RFE，实际列数由契约决定，
        # 与 best_config.select_top 无关(该值仅探索路径生效)。落盘 feature_config
        # 须如实记录「契约对齐」而非幻影 select_top，杜绝 171 列被标 select_top=150/171 的误导。
        self.log_status("深度学习", "保存特征版本", 95)
        feature_manager = get_feature_version_manager()
        # 【2026-10-06 事故修复·版本登记净化】feature_cols 变量在此处已含 R8
        # 契约外遗漏池 ride-along 列(171+15=186)。版本登记若不剔除，下游增量
        # 训练契约锁将因锁定期内不存在这些列而永远 fallback RFE → 特征漂移 →
        # 增量训练/预测链全灭(v20261006_002113 实证)。遗漏池列不属契约，
        # 登记只记契约列(单一真源 purge_ridealong_from_contract)。
        from src.core.features.engineer import purge_ridealong_from_contract

        _contract_cols, _n_ridealong_list = purge_ridealong_from_contract(feature_cols)
        if _n_ridealong_list:
            logger.info(
                "  [特征版本] 登记前剔除 %d 个 R8 契约外遗漏池列(不属契约): 契约 %d 列",
                len(_n_ridealong_list),
                len(_contract_cols),
            )
        version_id = feature_manager.save_feature_version(
            feature_cols=_contract_cols,
            feature_config={
                "honor_contract": True,
                "feature_selection_method": "contract_aligned",
                "select_top": None,
                "contract_feature_count": len(feature_cols),
                "source": "contract_lock_alignment_20260901",
            },
            metadata={
                "training_period": str(df["period"].iloc[-1]),
                "data_count": len(df),
                "training_type": "deep_training",
            },
        )
        logger.info(f"  特征版本已保存: {version_id}")

        # 【2026-08-30 Stage 0】特征组消融影子度量（归因底座，纯影子不改生产）
        # 目的：21 个特征组始终共现 ⇒ by_feature_group 无法单独归因；本度量提供
        # 单组增益的独立估计，为后续「组配额执行端(Stage 1)」提供依据。
        # 设计见 results/feature_group_actuator_design_20260830.md。
        # 安全：纯影子、异常自吞、时间/内存有闸、PL5_FG_ABLATION=0 可关。
        try:
            from src.core.features.group_ablation import (
                run_and_persist as _run_ablation,
            )

            _abl = _run_ablation(
                predictor=predictor,
                engineer=engineer,
                df_features=df_features,
                feature_cols=feature_cols,
                df_history=df,
                cycle=now_utc8().strftime("%Y-%m-%d"),
            )
            if _abl.get("groups"):
                self.log_status("深度学习", "组消融影子度量", 96)
        except Exception as _abe:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[组消融] 钩子执行失败(不阻断训练): {_abe}")

        # 【R3 逐特征消融】对照验证报告 2026-10-05 整改项 R3：预算内轮转测量
        # 单列贡献，累积进 logs/feature_ablation_state.json（正式门报告源）。
        # 纯影子：不写模型/不改契约；invalid_feature_mask 自动置位机制默认关
        # （拍板 2026-10-05：PL5_FEATURE_ABLATION_AUTO_MASK + 证据阈值双门控）。
        try:
            from src.core.features.group_ablation import (
                run_and_persist_feature_level as _run_feat_ablation,
            )

            _fabl = _run_feat_ablation(
                predictor=predictor,
                engineer=engineer,
                df_features=df_features,
                feature_cols=feature_cols,
                df_history=df,
                cycle=now_utc8().strftime("%Y-%m-%d"),
            )
            if _fabl.get("features"):
                self.log_status("深度学习", "逐特征消融影子度量", 97)
        except Exception as _fabe:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[逐特征消融] 钩子执行失败(不阻断训练): {_fabe}")

        # 【R2 特征组统计守门·观测态】对照验证报告 2026-10-05 整改项 R2 落地接线：
        # 周期性组级卡方+组内Bonferroni+BH-FDR；BELOW_GATE=铁证保守方向只留痕
        # （不自动禁用任何组——禁用须走 is_group_enabled(enforce) 独立拍板）。
        # kill switch: PL5_FEATURE_GROUP_GATE（默认开，纯观测零阻断）。
        if str(os.environ.get("PL5_FEATURE_GROUP_GATE", "1")).strip().lower() not in ("0", "false", "off", "no"):
            try:
                from src.core.features.feature_group_gate import (
                    run_gate as _run_group_gate,
                )
                from src.core.features.feature_group_gate import (
                    save_state as _save_gate_state,
                )

                _gate_state = _run_group_gate(df_features, list(feature_cols))
                _save_gate_state(_gate_state)
                _gs = _gate_state.get("group_summary", {})
                _g_passed = [g for g, s in _gs.items() if s.get("group_verdict") == "PASSED_GATE"]
                _g_below = [g for g, s in _gs.items() if s.get("group_verdict") == "BELOW_GATE"]
                logger.info(
                    "  [R2] 特征组守门: %d 组 %d 检验, PASSED=%s, BELOW_GATE=%d 组 %s",
                    _gate_state.get("n_groups", 0),
                    _gate_state.get("n_tests", 0),
                    _g_passed or "无",
                    len(_g_below),
                    _g_below[:5],
                )
            except Exception as _gge:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[R2 特征组守门] 执行失败(不阻断训练): {_gge}")

        # 训练完成
        final_elapsed = (now_utc8() - start_time).total_seconds() / 3600
        logger.info(f"  最终训练时长: {final_elapsed:.1f} 小时")

        self.log_status("深度学习", "完成", 100)
        logger.info("  深度学习训练完成")

        # 保存训练信息（【修复BUG-04】latest_period 强制转 str，防止 numpy.int64 序列化失败）
        training_info = {
            "model_version": "V10.3",
            "training_time": (now_utc8() - start_time).total_seconds(),
            "feature_count": len(feature_cols),
            "data_count": len(df),
            "latest_period": str(df["period"].iloc[-1]),
            "training_status": "SUCCESS",
        }

        training_info_path = LOGS_DIR / "training_info.json"
        with open(training_info_path, "w", encoding="utf-8") as f:
            json.dump(training_info, f, indent=2, ensure_ascii=False)

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.complete_task(task_name, training_info)

        self.history_manager.add_task_record("training", "SUCCESS", start_time, now_utc8())

        # 【经验回放】记录训练产物（append-only，异常安全，不阻断周期）
        try:
            from src.core.learning.experience_replay import record_training
            _bc = self._get_best_feature_config()
            # 【2026-08-30 V-basic 直启用·自学习可观测】把实际启用的特征组写入训练记录，
            # 使回放库可追溯每次训练所用的特征组集合（含 pl5_basic_patterns）。
            _bc = dict(_bc) if isinstance(_bc, dict) else {}
            try:
                _bc.setdefault("enabled_feature_groups", self._current_enabled_feature_groups())
            except Exception as _fge:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[replay] 读取启用特征组失败(不影响主链): {_fge}")
            record_training(
                run_id=f"train-{training_info.get('latest_period')}",
                cycle=now_utc8().strftime("%Y-%m-%d"),
                period_start=int(df["period"].iloc[0]),
                period_end=int(df["period"].iloc[-1]),
                feature_config=_bc if isinstance(_bc, dict) else {},
                model_versions={"model_version": training_info.get("model_version")},
                metrics_in_sample={
                    "feature_count": training_info.get("feature_count"),
                    "data_count": training_info.get("data_count"),
                },
            )
        except Exception as _re:
            # 【2026-08-30 修复】原为 logger.debug 静默吞异常，与 record_prediction
            # 同型：训练产物缺失会使回放库归因断链却无人察觉。升级为 warning+堆栈，
            # 不阻断主链（回放记录不应令训练任务失败）。
            logger.warning(
                f"[replay] record_training 失败：训练产物未记录，"
                f"将影响经验回放的组归因分析: {_re}",
                exc_info=True,
            )

        return True
    except (ModelError, DataError) as e:
        # 【V10.4修复】模型/数据错误 - 严重但可恢复，记录详细日志
        error_msg = f"训练失败(模型/数据错误): {e!s}"
        logger.exception(error_msg)
        self.log_status("深度学习", f"失败: {e!s}", 0)

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)

        self.history_manager.add_task_record(
            "training", "FAILED", start_time, now_utc8(), error_msg
        )
        return False
    except (ConfigError, ConfigValueError) as e:
        # 【V10.4修复】配置错误 - 需要人工介入
        error_msg = f"训练失败(配置错误): {e!s}"
        logger.critical(error_msg, exc_info=True)
        self.log_status("深度学习", f"配置错误: {e!s}", 0)

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)

        self.history_manager.add_task_record(
            "training", "FAILED", start_time, now_utc8(), error_msg
        )
        return False
    except MemoryError:
        # 【V10.4修复】内存不足 - 系统级错误
        error_msg = "训练失败: 内存不足"
        logger.critical(error_msg, exc_info=True)
        self.log_status("深度学习", "内存不足", 0)

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)

        self.history_manager.add_task_record(
            "training", "FAILED", start_time, now_utc8(), error_msg
        )
        return False
    except Exception as e:
        # 【V10.4修复】未知异常 - 兜底处理
        error_msg = f"训练失败(未知错误): {e!s}"
        logger.exception(error_msg)
        self.log_status("深度学习", f"失败: {e!s}", 0)

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)

        self.history_manager.add_task_record(
            "training", "FAILED", start_time, now_utc8(), error_msg
        )
        return False
