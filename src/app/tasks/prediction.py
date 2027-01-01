"""预测相关任务（自 src/app/auto_scheduler_v8.py 拆分）。"""

from __future__ import annotations

import json

from src.core.adaptive.period_calendar import HOLD, compute_next_period
from src.core.config import LOGS_DIR
from src.core.features.contract import (
    DEFAULT_MISSING_RATIO_LIMIT,
    FeatureContract,
    prepare_inference_frame,
)
from src.core.utils.errors import ModelError
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)


def attach_uncertainty_detail(enh_cfg, prediction):
    """【P2-12 第十八轮 2026-12-04】为每位置预测字典附加 uncertainty_detail。

    纯元数据附加：**只**写 ``uncertainty_detail`` 新键，绝不改动
    ``top_k / probabilities / uncertainty / weights_used`` 等任何预测数值
    （summary_from_record 为纯函数，只读 fused_probs + model_top_k）。

    fail-safe：配置未开启（``uncertainty_decomposition.enabled=false``）、
    输入形状不全或任何异常 → 不写该键（向后兼容：final_prediction.json
    schema 不变）。调用方必须在写 final_prediction.json 与前置归档**之前**
    调用本函数，否则留痕只进经验回放快照、归档 0 条（本修复要根治的断点）。
    """
    try:
        from src.core.models.uncertainty_decomposition import summary_from_record

        for _pos, _pred in (prediction or {}).items():
            if not isinstance(_pred, dict):
                continue
            _ud = summary_from_record(enh_cfg, _pred)
            if _ud is not None:
                _pred["uncertainty_detail"] = _ud
    except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
        logger.debug("[uncertainty] 三分量附加失败(不写字段): %s", _e)


def run_final_prediction(self):
    """生成最终预测结果 - 【V10.4修复】整合佐证结果"""
    logger.info("=" * 80)
    logger.info("【任务11】生成最终预测结果")
    logger.info("=" * 80)
    self.log_status("最终预测", "开始执行", 0)

    start_time = now_utc8()
    task_name = "final_prediction"

    if self.workflow_enabled and self.orchestrator:
        self.orchestrator.start_task(task_name)

    try:
        from src.core.data.collector import PL5DataCollector
        from src.core.features.engineer import FeatureEngineer

        # 【V10.4新增】读取所有佐证结果
        verification_results = self._load_all_verification_results()

        # 【V10.4新增】计算佐证一致性
        consistency_scores = self._calculate_verification_consistency(verification_results)
        logger.info(f"【佐证一致性】整体一致性: {consistency_scores['overall']:.2%}")
        for pos, score in consistency_scores.get("positions", {}).items():
            logger.info(f"  {pos}位一致性: {score:.2%}")

        # 加载数据
        collector = PL5DataCollector()
        data = collector.load_processed_data()
        # 【BUG-1.1修复】检查数据加载是否成功
        if data is None or len(data) == 0:
            raise ValueError("无法加载处理后的数据（final_prediction）")

        # 【B+H 修复·2026-09-03】新鲜度闸门：本地数据落后(多为断网回退 load_local_data)
        # 时跳过预测，避免产出"回溯预测已开奖期号"。按 FRESH 处理绝不阻断日循环。
        if self._assess_freshness(data) == HOLD:
            logger.warning(
                "[freshness] 数据陈旧，跳过最终预测(避免回溯预测已开奖期号)"
            )
            self.log_status("最终预测", "跳过(数据陈旧)", 0)
            return True

        # 【V10.6重构】使用预测特征配置（特征契约模式）
        feat_setup = self._get_prediction_feature_setup()
        logger.info(f"[final_prediction] 使用特征配置: {feat_setup}")

        # 【策略驱动·特征选择】用选中策略的 feature_selection 覆盖抽取方法（防御式；
        # 受特征版本契约约束：模型最终只看版本固定特征列，本覆盖主要驱动抽取阶段行为并记录）
        try:
            _sc = self._resolve_selected_strategy_config()
            if _sc and _sc.get("feature_selection") in ("all", "rfe"):
                feat_setup["feature_selection_method"] = _sc["feature_selection"]
                logger.info(
                    f"[策略驱动] 特征抽取方法覆盖为选中策略: {_sc['feature_selection']}"
                )
        except Exception as _fe:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[策略驱动] 特征选择覆盖失败(沿用默认): {_fe}")

        # 生成特征（使用预测特征配置）
        engineer = FeatureEngineer(enable_parallel=False)
        prepared = prepare_inference_frame(
            data,
            engineer,
            contract=FeatureContract.from_setup_dict(feat_setup),
            missing_ratio_limit=DEFAULT_MISSING_RATIO_LIMIT,
            error_wrapper=ModelError,
            log_prefix="[final_prediction] ",
        )
        features = prepared.frame
        feature_cols = prepared.feature_cols

        # 【V10.4修复】确保模型就绪（旧模型被特征管道版本检查拒绝时自动重训练）
        predictor, aligned_cols = self._ensure_model_ready(
            features, feature_cols, task_label="最终预测"
        )
        feature_cols = aligned_cols

        # 【策略驱动】深度策略优化选中的 best_strategy 真正驱动最终预测
        self._apply_selected_strategy_to_predictor(predictor)

        # 使用最新的特征进行预测
        test_row = features.iloc[-1]
        test_features = test_row[feature_cols].values.astype(float)

        # 【V3修复】从原始 data 而非 features 提取 recent_original_data
        recent_original_data = {}
        positions = ["wan", "qian", "bai", "shi", "ge"]
        for pos in positions:
            recent_original_data[pos] = data[pos].values[-10:]

        # 【2026-08-24·客户诉求】多窗口最优融合（每个任务周期）：
        # 各窗口当期最优策略在当期推理 → 两套综合(vote_topk/prob_avg) → 智能自学习决策消费。
        # 纯影子：不覆盖生产 prediction，仅落盘 logs/window_winners_fusion.json + 报告并排。
        # 注意：必须在 test_features / recent_original_data 定义之后调用
        # （修复 UnboundLocalError: cannot access local variable 'test_features'）
        self._run_window_winners_fusion_shadow(
            predictor, test_features, recent_original_data
        )

        # 生成预测（传入 next_period 以便无损落盘逐模型原始分数供图谱重融合回测）
        # 【T14·P1】推理侧有界软偏置：经 predict() 显式传参（model_weights /
        # ensemble_method_override）。默认 soft_bias_enabled=false → 返回 (None, None)，
        # predict 沿用既有 applied_strategy_weights（零行为改动）；严禁复用 _strategy_weights。
        try:
            from src.core.self_learn_guidance.guidance_bridge import soft_bias_for_inference

            _bias_mw, _bias_em = soft_bias_for_inference()
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[guidance] 软偏置取参失败(忽略, 走基线): {_e}")
            _bias_mw, _bias_em = None, None
        prediction = predictor.predict(
            test_features,
            recent_original_data,
            top_k=8,
            period=int(compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1]))),
            feature_names=feature_cols,
            model_weights=_bias_mw,
            ensemble_method_override=_bias_em,
        )

        # 【2026-08-27 P0·GAP-4 整改】契约失败(特征失配→均匀回退)必须显性失败，
        # 绝不记为成功预测（修复"预测变废"却 last_run_success=true 的事故根因）。
        if getattr(predictor, "contract_failure", False):
            # 预测阶段 refuse/无效输入已被预测器标记为契约失败并回退均匀分布，
            # 此预测结果无效，必须令本任务失败（外层 except 捕获 -> 标记 FAIL），
            # 且后续经验回放快照记录(record_prediction)不会执行，避免污染回放库。
            try:
                from src.core.models.enhanced_predictor import (
                    FeatureContractError as _FCE,
                )
            except Exception as _ice:  # 边界统一捕获全部异常（兜底）
                # [B-02 静默except加固] 控制流零变更：仍退化为 RuntimeError 上抛，仅补留痕。
                # 该 import 失败意味着连契约异常类都不可用（导入链损坏），
                # 发生在「契约失败必须显性失败」的关键路径上，此前无任何痕迹。
                logger.warning(
                    "[task_final_prediction] FeatureContractError 导入失败"
                    "(降级为 RuntimeError 上抛): %r", _ice,
                )
                _FCE = RuntimeError
            # 【F2-4 契约失败显式留痕】写入 kind="prediction_skipped"，使 F2-2 覆盖率在
            # 真实世界中可达成；写入失败不阻断 raise（P2）。任务仍须 FAIL（不误判成功）。
            try:
                from src.core.learning.experience_replay import (
                    record_prediction_skipped,
                )
                _skp_period = int(
                    compute_next_period(
                        int(data["period"].iloc[-1]), str(data["date"].iloc[-1])
                    )
                )
                record_prediction_skipped(
                    run_id=f"pred-{_skp_period}-skipped",
                    cycle=now_utc8().strftime("%Y-%m-%d"),
                    target_period=_skp_period,
                    skip_reason="contract_failure",
                    extra={
                        "expected_cols": len(feature_cols) if feature_cols else None,
                        "actual_cols": None,
                        "feature_cols_expected": list(feature_cols or []),
                    },
                    run_logger=logger,
                )
            except Exception as _skpe:  # 边界统一捕获（P2：写入失败不阻断 raise）
                logger.warning(
                    f"[replay] F2-4 契约失败留痕失败(不影响主链): {_skpe}"
                )
            raise _FCE(
                "特征契约失败：预测已回退均匀分布，禁止记为成功预测"
            )

        # 【V10.4修复】基于佐证一致性调整预测权重
        overall_consistency = consistency_scores["overall"]
        if overall_consistency > 0.6:
            # 一致性高：增加模型预测置信度（锐化概率分布）
            logger.info(
                f"【佐证一致性良好】一致性较高 ({overall_consistency:.2%})，锐化预测置信度"
            )
            boost_factor = 1.0 + (overall_consistency - 0.6) * 2.5  # 0.6→1.0, 1.0→2.0
            for pos in positions:
                if pos in prediction and "probabilities" in prediction[pos]:
                    probs = [float(p) for p in prediction[pos]["probabilities"]]
                    total_p = sum(probs)
                    if total_p > 0:
                        sharpened = [p**boost_factor for p in probs]
                        s_total = sum(sharpened)
                        if s_total > 0:
                            prediction[pos]["probabilities"] = [p / s_total for p in sharpened]
                        prediction[pos]["confidence_adjusted"] = "boosted"
                        prediction[pos]["consistency_score"] = overall_consistency
        elif overall_consistency < 0.3:
            # 一致性低：降低置信度并扩大预测范围（向均匀分布混合）
            logger.warning(
                f"【佐证一致性警告】一致性较低 ({overall_consistency:.2%})，降低置信度并扩大预测范围"
            )
            mix_ratio = 0.3 + overall_consistency  # 一致性越低，混合越多均匀分布
            for pos in positions:
                if pos in prediction and "probabilities" in prediction[pos]:
                    probs = [float(p) for p in prediction[pos]["probabilities"]]
                    n_probs = len(probs)
                    if n_probs > 0 and sum(probs) > 0:
                        uniform = 1.0 / n_probs
                        prediction[pos]["probabilities"] = [
                            (1 - mix_ratio) * p + mix_ratio * uniform for p in probs
                        ]
                        prediction[pos]["uncertainty"] = min(
                            1.0,
                            float(prediction[pos].get("uncertainty", 0.5)) + mix_ratio * 0.5,
                        )
                        prediction[pos]["confidence_adjusted"] = "reduced"
                        prediction[pos]["consistency_score"] = overall_consistency
        else:
            logger.info(
                f"【佐证一致性中等】一致性 ({overall_consistency:.2%}) 在合理范围，保持原始预测"
            )

        # 【2026-10-01·Δ-head apply 真接线】锐化层之后、落盘之前: enabled=true
        # 且 apply_weight>0 才对最终预测字典做取向校正(三件套+审计键);
        # enabled=false 或 apply_weight<=0(熔断=纯影子)时零开销、主链逐位不变
        # (fail-open: 任何异常只 warning, 绝不阻断主链)。
        try:
            from src.core.adaptive.orientation_head import is_enabled

            if is_enabled():
                from src.core.adaptive.orientation_head import (
                    apply_correction,
                    get_apply_weight,
                )

                if get_apply_weight() > 0:
                    _oh_period = str(
                        compute_next_period(
                            int(data["period"].iloc[-1]),
                            str(data["date"].iloc[-1]),
                        )
                    )
                    _oh_apply = apply_correction(
                        prediction, period=_oh_period
                    )
                    if isinstance(_oh_apply, dict):
                        for _oh_pos in _oh_apply.get("changed_positions", []):
                            logger.info(
                                f"[orientation_head] apply 取向校正生效: "
                                f"period={_oh_period} pos={_oh_pos} "
                                f"top_k_changed=true"
                            )
        except Exception as _oh_aexc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[orientation_head] apply 校正跳过(fail-open): {_oh_aexc}")

        # 【2026-12-28 P1 校准层】无技能回退：把 fused_probs 向均匀收缩并做逐位置
        # 温度校准，再派生 top_k/probabilities（单一事实源仍是 fused_probs）。
        # 无 active 参数/关闭/异常时原样返回（fail-open，不改变既有链路）。
        _calib_meta = {"applied": False, "reason": "not_called"}
        try:
            from src.core.models.calibration_layer import apply_to_prediction

            _calib_period = str(
                compute_next_period(
                    int(data["period"].iloc[-1]), str(data["date"].iloc[-1])
                )
            )
            prediction, _calib_meta = apply_to_prediction(
                prediction, period=_calib_period
            )
        except Exception as _calib_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[校准层] 应用失败(fail-open，保持原预测): {_calib_e}")

        # 【2027-01-01 客户策略·和尾约束逐位候选】校准层之后、写盘之前：按训练好的
        # 和尾分布（和尾=(万+千+百+十+个)%10）对逐位候选做精确贝叶斯边缘化重加权。
        # 门控：模型 OOS NLL 须优于均匀基线（或 config force_apply=true）才改变数值；
        # 无模型/无技能/关闭/异常一律 fail-open 原样返回，且始终写 sum_tail_constraint 留痕。
        _sum_tail_meta: dict = {"applied": False, "reason": "not_called"}
        try:
            from src.core.adaptive.sum_tail_constraint import apply_to_prediction as _st_apply
            from src.core.adaptive.sum_tail_constraint import last_tail_from_df as _st_last_tail

            prediction, _sum_tail_meta = _st_apply(
                prediction,
                period=compute_next_period(
                    int(data["period"].iloc[-1]), str(data["date"].iloc[-1])
                ),
                last_tail=_st_last_tail(data),
            )
        except (ImportError, ValueError, TypeError, KeyError, OSError, AttributeError, IndexError) as _st_e:
            logger.warning(f"[和尾约束] 应用失败(fail-open，保持原预测): {_st_e}")

        # 【P2-12 第十八轮 2026-12-04】不确定性三分量留痕修复：必须在写
        # final_prediction.json（见下 prediction_info → json.dump）与前置归档
        # 之前附加。原实现把附加放在经验回放块内（写盘之后），导致
        # uncertainty_detail 只进快照、归档 1225 个位置槽 0 条留痕，队列项 14
        # （P2-12）永远凑不满 2500 样本门槛。纯元数据附加，不改任何预测数值。
        _unc_cfg = getattr(self, "_enhancement_cfg", None)
        if not isinstance(_unc_cfg, dict):
            _unc_cfg = (getattr(self, "config", None) or {}).get(
                "prediction_enhancements", {}
            )
        attach_uncertainty_detail(_unc_cfg, prediction)

        # 保存预测结果
        prediction_info = {
            "prediction_time": now_utc8().isoformat(),
            "latest_period": int(data["period"].iloc[-1]),
            "next_period": compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1])),
            "predictions": prediction,
            "feature_config": feat_setup,
            "calibration": _calib_meta,
            # 【2027-01-01 客户策略·和尾约束】和尾分布 / top1 / top3 / top5 / applied
            "sum_tail_constraint": _sum_tail_meta,
            # 【策略驱动】深度优化选中的策略（驱动本预测的融合权重/集成模式/特征选择）
            "selected_strategy": getattr(self, "_selected_strategy_name", None),
            "selected_strategy_config": getattr(self, "_selected_strategy_config", None),
            # 【V10.4新增】佐证一致性信息
            "verification_consistency": consistency_scores,
            "verification_results_summary": {
                k: {
                    "timestamp": v.get("timestamp", ""),
                    "predictions": {
                        pos: v.get("predictions", {}).get(pos, {}).get("top_k", [])[:3]
                        for pos in positions
                    },
                }
                for k, v in verification_results.items()
                if v
            },
        }

        prediction_path = LOGS_DIR / "final_prediction.json"
        with open(prediction_path, "w", encoding="utf-8") as f:
            json.dump(prediction_info, f, indent=2, ensure_ascii=False)

        # 【O-25 P1 2026-09-28】归档前置：final_prediction 产出后立即落台账（幂等）。
        # 根因（O-25 核查）：唯一归档点原在 send_report 内，周期在 final_prediction
        # 之后、send_report 之前中断时预测永不入库 → 目标期号被下一周期按
        # 「最新已开奖期+1」推进而永久跳过 → 台账断号（实测 2026224/2026233 等）。
        # 此处提前归档 source=final_prediction；send_report 正常时仍会用完整邮件
        # 信息覆盖同一条记录（原语义不变，email_html/analysis_data 补全），仅当
        # send_report 未跑完时由本记录兜底，断号不再产生。
        try:
            from scripts.prediction_archive import archive_prediction_if_absent

            _o25_period = int(prediction_info["next_period"])
            _o25_strategy = getattr(self, "_selected_strategy_name", None)
            _o25_training_info = {}
            try:
                _o25_ti_path = LOGS_DIR / "training_info.json"
                if _o25_ti_path.exists():
                    _o25_training_info = json.loads(
                        _o25_ti_path.read_text(encoding="utf-8")
                    )
            except Exception as _ti_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[归档前置] 读取 training_info.json 失败(用空值): {_ti_err}")

            _o25_arch = archive_prediction_if_absent(
                period=_o25_period,
                predictions=prediction,
                model_info={
                    "model_version": "V10.4",
                    "feature_selection_method": feat_setup.get(
                        "feature_selection_method"
                    ),
                    "select_top": feat_setup.get("select_top"),
                    "strategy_driven": bool(_o25_strategy),
                },
                training_info=_o25_training_info,
                source="final_prediction",
                strategy=_o25_strategy,
            )
            if _o25_arch.get("action") == "archived":
                logger.info(
                    f"  [归档前置] 已提前归档第{_o25_period}期预测到 data/archive/"
                    f"(source=final_prediction, 幂等)"
                )
            elif _o25_arch.get("action") == "skipped":
                logger.debug(f"  [归档前置] 第{_o25_period}期已在台账，跳过重复归档")
            else:
                logger.warning(
                    f"  [归档前置] 第{_o25_period}期归档未完成: {_o25_arch}"
                )
        except Exception as _arch_pre_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(
                f"  [归档前置] 提前归档失败(不影响最终预测任务): {_arch_pre_err}"
            )

        # 【2026-12-28 观测审计 P0】预测落盘后立即做归档连续性体检：
        # 原对账（23:14）早于预测（03:20），新一期归档后的尾部断号无人发现。
        # 只读 + 写 logs/archive_continuity.json；失败仅告警，不阻断预测任务。
        try:
            from scripts.prediction_archive import audit_archive_continuity

            _cont = audit_archive_continuity(
                processed_csv=None,
                latest_prediction_period=int(prediction_info["next_period"]),
                out_path=LOGS_DIR / "archive_continuity.json",
            )
            if not _cont.get("ok"):
                logger.error(
                    "[归档连续性] 预测后体检未通过: %s (missing=%s)",
                    _cont.get("reason"),
                    (_cont.get("missing") or [])[:20],
                )
            else:
                logger.info(
                    "[归档连续性] 预测后体检通过: archive_max=%s latest=%s",
                    _cont.get("archive_max_period"),
                    _cont.get("latest_prediction_period"),
                )
        except Exception as _cont_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[归档连续性] 预测后体检异常(非阻断): {_cont_e}")

        logger.info("✓ 最终预测完成")
        logger.info(f"预测期号: {prediction_info['next_period']}")
        for pos, data in prediction.items():
            logger.info(f"  {pos}: {data['top_k']}")

        self.log_status("最终预测", "完成", 100)

        # 【经验回放】记录预测快照（仅预测，真实开奖/命中待 reconcile 阶段回填）
        try:
            from src.core.learning.experience_replay import (
                record_prediction_with_retry,
            )
            _target = int(prediction_info["next_period"])
            _per_strat = {
                pos: (pred.get("top_k", []) if isinstance(pred, dict) else [])
                for pos, pred in prediction.items()
            }
            # 【2026-08-27·范式二】逐模型 Top-8 数字(供经验回放按模型甄别真实战绩)
            _per_model = {
                pos: (pred.get("model_top_k", {}) if isinstance(pred, dict) else {})
                for pos, pred in prediction.items()
            }
            _fgs = []
            if feat_setup.get("feature_selection_method"):
                _fgs.append(str(feat_setup["feature_selection_method"]))
            if feat_setup.get("select_top") is not None:
                _fgs.append(f"top{feat_setup['select_top']}")
            _sel = getattr(self, "_selected_strategy_name", None)
            if _sel:
                _fgs.append(str(_sel))
            # 【2027-01-01 客户策略·和尾约束】生效期次打组标签，纳入经验回放
            # by_feature_group 归因（未生效不贴标签，避免无影响的期沾光/背锅）。
            if isinstance(_sum_tail_meta, dict) and _sum_tail_meta.get("applied"):
                _fgs.append("strategy:sum_tail_constraint")

            # 【2026-08-30 V-basic 直启用·自学习可观测】把实际启用的特征组标签
            # 纳入经验回放，使 merit_ledger 的 by_feature_group 维度能记录到
            # pl5_basic_patterns 等组的样本外战绩，供智能自学习分析其应用价值。
            # 原实现只记录选择方法/topN/策略名，自学习完全"看不见"特征组。
            try:
                _eng_cfg = getattr(engineer, "config", None)
                if _eng_cfg is not None:
                    _enabled = _eng_cfg.get_enabled_features() or []
                    _fgs.extend(f"fg:{g}" for g in _enabled if g)
            except Exception as _fge:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[replay] 读取启用特征组失败(不影响主链): {_fge}")

            # 【B1 期级置信度】预测时已知的期级分数落台账（决策大脑方案 §4.3-B1）。
            # 全部防御式：概率缺失/结构异常 → None（快照不写字段，旧行为兼容）。
            # 【口径修复 2026-09-20】优先用 fused_probs（10 维未归一全分布）计算：
            # prediction["probabilities"] 是 top-8 重归一化概率（和恒≈1，实测
            # 152/159 期 prod8≥0.999），作置信度分数退化为常数无区分度
            # （decision_router τ 门 09-19 回测"AUC≈0.5 平坦"的根因）；
            # fused_probs 的 top-8 真实概率和（≈0.85，变异 0.83~0.87）才是有效分数。
            # 分数口径与回测一致（selectivity_yield_v2 / A1 校准评估）。
            _period_confidence = None
            try:
                _sums8 = {}
                for pos, pred in prediction.items():
                    if not isinstance(pred, dict):
                        continue
                    _fp = pred.get("fused_probs") or []
                    if len(_fp) >= 10:
                        _sums8[pos] = float(sum(sorted(_fp, reverse=True)[:8]))
                    elif pred.get("probabilities"):
                        # 回退：旧口径（renormalized，近似恒 1，仅保字段存在性）
                        _sums8[pos] = float(sum(pred["probabilities"]))
                if len(_sums8) == 5:
                    _vals = list(_sums8.values())
                    _period_confidence = {
                        "mean8": round(sum(_vals) / 5, 6),
                        "min8": round(min(_vals), 6),
                        "prod8": round(
                            _vals[0] * _vals[1] * _vals[2] * _vals[3] * _vals[4], 6
                        ),
                    }
            except Exception as _pce:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[replay] 期置信度计算失败(快照不带该字段): {_pce}")
            # 【A1 校准矩阵·2026-09-20】若校准映射已拟合落盘（models/calibration_matrix.json），
            # 附加校准期级置信度（cal_top8_all5 等，样本外实证：期级跟踪偏差 2.0pp→0.02pp）。
            # 零行为改动：仅附加字段；候选排序仍用原始概率；映射缺失时静默跳过。
            try:
                from src.core.models.calibration_matrix import load_default

                _cm = load_default()
                if _cm is not None and _cm.is_ready():
                    _fp_map = {
                        pos: (pred.get("fused_probs") or [])
                        for pos, pred in prediction.items()
                        if isinstance(pred, dict)
                    }
                    if all(len(_fp_map.get(_p) or []) >= 10 for _p in
                           ("wan", "qian", "bai", "shi", "ge")):
                        _cal_conf = _cm.period_confidence(_fp_map)
                        if _cal_conf:
                            _period_confidence = (
                                {**_period_confidence, **_cal_conf}
                                if isinstance(_period_confidence, dict)
                                else _cal_conf
                            )
            except Exception as _cale:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[replay] 校准置信度附加失败(不写字段): {_cale}")
            # 【P2-12 第十八轮 2026-12-04】uncertainty_detail 已在写
            # final_prediction.json 之前统一附加（attach_uncertainty_detail），
            # 此处不再重复计算，避免"写盘后才附加 → 归档 0 留痕"的断链。
            # 【A2-2/A2-3 不确定性矩阵·影子】默认 OFF；开启后经 forward_fn 采样计算期级 EPU，
            # 仅记账不动作（P3）；失败/未配置 forward_fn → 不写字段，绝不阻断主链（P2）。
            try:
                _mc_cfg = {}
                try:
                    _mc_cfg = (getattr(self, "config", None) or {}).get(
                        "mc_uncertainty", {}
                    ) or {}
                except Exception as _mce:
                    # [B-02 静默except加固] 控制流零变更：仍按 {} 处理（mc_uncertainty 视为未配置），仅补留痕。
                    # 与相邻 L5586「校准置信度附加失败」同款：默认 OFF 的影子功能，
                    # 失败不影响主链数值，用 debug 避免每期刷屏。
                    logger.debug(
                        "[replay] mc_uncertainty 配置读取失败(按未配置处理): %r", _mce
                    )
                    _mc_cfg = {}
                if _mc_cfg.get("enabled"):
                    _ffn = getattr(predictor, "mc_forward_fn", None)
                    if callable(_ffn):
                        from src.core.models.epistemic_threshold import (
                            classify_epistemic,
                            load_threshold,
                        )
                        from src.core.models.mc_uncertainty import (
                            mc_epistemic as _mc_fn,
                        )
                        _n = int(_mc_cfg.get("n_samples", 200))
                        _n_fb = int(_mc_cfg.get("n_samples_fallback", 100))
                        _budget = float(_mc_cfg.get("perf_budget_s", 1.0))
                        _mc = _mc_fn(_ffn, n_samples=_n, perf_budget_s=_budget)
                        _samples_used = _n
                        # 【R2 性能门】单位置全样本超预算 → 自动降采样一次并标记
                        # （不自动改主行为：只影响影子度量成本，见 config note）
                        if _mc is not None and _mc.get("perf_exceeded") and _n_fb < _n:
                            logger.warning(
                                f"[A2] MC 前向超预算 {_budget}s（n={_n}），"
                                f"降采样至 n={_n_fb}"
                            )
                            _mc2 = _mc_fn(_ffn, n_samples=_n_fb, perf_budget_s=_budget)
                            if _mc2 is not None:
                                _mc = _mc2
                                _samples_used = _n_fb
                        if _mc is not None:
                            _period_confidence = _period_confidence or {}
                            _period_confidence.update(
                                {
                                    "mc_mean8": round(_mc["mc_mean8"], 6),
                                    "mc_epistemic": round(_mc["mc_epistemic"], 6),
                                    "mc_dispersion": round(_mc["mc_dispersion"], 6),
                                    "mc_samples": int(
                                        _mc.get("samples", _samples_used)
                                    ),
                                    "mc_perf_exceeded": bool(
                                        _mc.get("perf_exceeded", False)
                                    ),
                                }
                            )
                            _thr = load_threshold() or {}
                            _state = classify_epistemic(
                                _mc["mc_epistemic"],
                                tau75=_thr.get("tau75"),
                                tau95=_thr.get("tau95"),
                            )
                            _period_confidence["epistemic_state"] = _state
                            _umc = {
                                "mc_mean8": _mc["mc_mean8"],
                                "mc_epistemic": _mc["mc_epistemic"],
                                "mc_dispersion": _mc["mc_dispersion"],
                            }
                            for _pos in prediction:
                                if isinstance(prediction[_pos], dict):
                                    prediction[_pos]["uncertainty_mc"] = _umc
                            # 【A2-4 第一阶段·期级 EPU 台账】只记账（默认随 enabled 开关，
                            # 当前 enabled=false 故不产生写入）；append-only，失败不阻断。
                            try:
                                _led = LOGS_DIR / "uncertainty_ledger.jsonl"
                                with open(_led, "a", encoding="utf-8") as _lf:
                                    _lf.write(
                                        json.dumps(
                                            {
                                                "ts": now_utc8().isoformat(
                                                    timespec="seconds"
                                                ),
                                                "target_period": _target,
                                                "cycle": now_utc8().strftime("%Y-%m-%d"),
                                                "mc_mean8": _mc["mc_mean8"],
                                                "mc_epistemic": _mc["mc_epistemic"],
                                                "mc_dispersion": _mc["mc_dispersion"],
                                                "epistemic_state": _state,
                                                "tau75": _thr.get("tau75"),
                                                "tau95": _thr.get("tau95"),
                                                "n_samples": int(
                                                    _mc.get("samples", _samples_used)
                                                ),
                                                "perf_exceeded": bool(
                                                    _mc.get("perf_exceeded", False)
                                                ),
                                                "shadow": True,
                                            },
                                            ensure_ascii=False,
                                        )
                                        + "\n"
                                    )
                            except Exception as _le:  # A2-4：台账写失败不影响主链
                                logger.debug(f"[A2] EPU 台账写入失败: {_le!r}")
                            logger.info(
                                f"[A2] 期级 EPU 完成 state={_state} mc={_mc}"
                            )
            except Exception as _mce:  # P2：影子计算失败不影响主链
                logger.warning(f"[A2] 不确定性矩阵计算失败(影子,不影响主链): {_mce}")
            # 【F4-3/F4-4 概率出口统一·2026-09-21】把逐位置 fused_probs（10 维未归一全分布，
            # 唯一真源）显式落进快照 extra，并对每位置对齐 sum_top8 标记；同时逐位置断言
            # 「fused_probs top-8 数字集 == 候选 top_k 数字集」不变量（F4-4）。
            # 严格防御式（P2）：任何异常只告警，绝不阻断预测主链；**不覆盖 probabilities**
            # （P1 收口径不改行为，锐化/混合改写该字段的行为原样保留）。
            _fused_by_pos: dict[str, list[float]] = {}
            try:
                from src.core.models.probability_export import (
                    assert_dual_write_consistency,
                    sync_dual_write,
                )

                for _pos, _pred in prediction.items():
                    if not isinstance(_pred, dict):
                        continue
                    _fp = _pred.get("fused_probs")
                    if isinstance(_fp, (list, tuple)) and len(_fp) >= 10:
                        _fused_by_pos[_pos] = [float(x) for x in _fp[:10]]
                        sync_dual_write(_pred, _fused_by_pos[_pos])
                _f4_ok, _f4_errs = assert_dual_write_consistency(prediction)
                if not _f4_ok:
                    logger.warning(
                        f"[F4-4] 双写一致性断言失败 不一致位置={_f4_errs}；"
                        f"快照将标记 _dual_write_ok=false 供消费侧跳过"
                    )
            except Exception as _f4e:  # P2：概率出口对齐失败不影响主链
                logger.warning(f"[F4-3] 概率出口对齐失败(不影响主链): {_f4e}")
            # 【F2-1 写达性】尽力写到：失败延迟 0.5s 重试 1 次；仍失败升级为 warning。
            ok, _meta = record_prediction_with_retry(
                run_id=f"pred-{_target}",
                cycle=now_utc8().strftime("%Y-%m-%d"),
                target_period=_target,
                used_features=feat_setup,
                per_strategy_topk={"ensemble": _per_strat},
                per_model_topk=_per_model,
                feature_groups=_fgs,
                contract_used={
                    "feature_cols": feature_cols,
                    "use_version": feat_setup.get("use_version"),
                },
                period_confidence=_period_confidence,
                extra={
                    "_fused_by_pos": _fused_by_pos,
                    "_probability_export": "probability_export.v1",
                },
                run_logger=logger,
            )
            if ok:
                logger.info(
                    f"[replay] record_prediction 成功 period={_target} meta={_meta}"
                )
            else:
                logger.warning(
                    f"[replay] record_prediction 重试后仍失败：经验回放快照未记录，"
                    f"将导致 merit 账本为空、模型调权不生效: {_meta}"
                )
        except Exception as _re:
            # 【2026-08-30 修复】原为 logger.debug 静默吞异常：经验回放快照
            # (prediction_records.jsonl 中 kind="prediction") 长期 0 条却无人察觉，
            # 直接导致 merit 账本为空、模型调权 decisions 恒空(整条学习通道静默失效)。
            # 升级为 warning + 堆栈保证可观测；不阻断主链(快照缺失不应令预测任务失败)。
            logger.warning(
                f"[replay] record_prediction 失败：经验回放快照未记录，"
                f"将导致 merit 账本为空、模型调权不生效: {_re}",
                exc_info=True,
            )

        # 【2027-01-01 客户策略·和尾约束回封】把和尾预测（分布/top1/top3/top5/applied）
        # 写入自学习台账 counterfactual_ledger（同期幂等），供智能自学习归因；不改生产权重。
        try:
            from src.core.adaptive.sum_tail_constraint import record_prediction_to_ledger

            record_prediction_to_ledger(
                target_period=int(prediction_info["next_period"]), meta=_sum_tail_meta
            )
        except (ImportError, ValueError, TypeError, KeyError, OSError, AttributeError) as _stl_e:
            logger.debug(f"[和尾约束] 写入自学习台账失败(非阻断): {_stl_e}")

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.complete_task(task_name, prediction_info)

        self.history_manager.add_task_record(
            "final_prediction", "SUCCESS", start_time, now_utc8()
        )
        return True
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        error_msg = f"最终预测失败: {e!s}"
        logger.error(error_msg)
        self.log_status("最终预测", f"失败: {e!s}", 0)

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)

        self.history_manager.add_task_record(
            "final_prediction", "FAILED", start_time, now_utc8(), error_msg
        )
        return False
