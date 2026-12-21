"""反馈学习任务（自 src/app/auto_scheduler_v8.py 拆分）。"""

from __future__ import annotations

from src.core.config import LOGS_DIR
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)


def notify_draw_process_alarm(dp: dict, send_alert=None) -> str:
    """把开奖过程监测 verdict 落成告警动作（边沿触发），返回动作标签。

    此前 ``draw_process_monitor`` 的 ALARM 只写台账，没有任何出口 ⇒ 报警形同虚设。
    本函数补上闭环，并对「报警疲劳」做两条约束：

    1. **边沿触发**：只有 verdict 从非报警态跃迁到报警态才通知一次；
       持续报警（prev==cur=="ALARM"）只记日志，不重复发信。
    2. **可恢复**：回到 NO_DEVIATION 时 resolve 该来源的告警，形成
       「报警 → 人工确认 → 恢复」闭环，而不是只增不减的告警池。

    Args:
        dp: ``draw_process_monitor.run_and_persist`` 的返回字典（含 verdict /
            prev_verdict / latest_period / positions / threshold_log_e）。
        send_alert: 可选 ``scheduler.send_alert(task_name, msg, level=...)``；
            缺失时退化为只登记 alert_center（无邮件，云端/离线环境安全）。

    Returns:
        动作标签：``sent`` / ``suppressed`` / ``registered`` / ``resolved`` / ``noop``。
    """
    verdict = str(dp.get("verdict") or "")
    prev = str(dp.get("prev_verdict") or "UNKNOWN")
    latest = dp.get("latest_period")

    if verdict == "ALARM":
        if prev == "ALARM":
            logger.warning("[开奖监测] 报警持续中（已首报，抑制重复通知）: 最新期 %s", latest)
            return "suppressed"
        fired = [p for p, v in (dp.get("positions") or {}).items() if v.get("alarm")]
        msg = (
            f"开奖过程 e-process 报警：最新期 {latest}，触发位置 {fired}，"
            f"阈值 log_e>={dp.get('threshold_log_e')}（Ville，误报率≤α）"
        )
        if callable(send_alert):
            send_alert("draw_process_monitor", msg, level="WARNING")
            return "sent"
        from src.core.monitoring.alert_center import raise_alert

        raise_alert(
            severity="WARNING",
            source="draw_process_monitor",
            message=msg,
            dedup_key="e_process_alarm",
            owner="feedback_learning",
        )
        return "registered"

    if verdict == "CUSUM_ALARM":
        if prev == "CUSUM_ALARM":
            return "noop"
        from src.core.monitoring.alert_center import raise_alert

        raise_alert(
            severity="WARNING",
            source="draw_process_monitor",
            message=(
                f"逐数字 CUSUM 位移提示：最新期 {latest}，"
                f"CUSUM 超阈 {dp.get('cusum_h')}（不阻断，仅登记）"
            ),
            dedup_key="cusum_alarm",
            owner="feedback_learning",
        )
        return "registered"

    if prev in {"ALARM", "CUSUM_ALARM"}:
        from src.core.monitoring.alert_center import resolve_alert

        n = resolve_alert("draw_process_monitor", reason="开奖过程监测恢复 NO_DEVIATION")
        logger.info("[开奖监测] 已恢复，关闭 %s 条告警", n)
        return "resolved"

    return "noop"


# P0-3 拆分后本模块是自由函数（与其余 3 个 tasks 模块同用 run_* 约定）；
# auto_scheduler_v8.py:5580 的薄壳按 run_feedback_learning 导入，勿改回 task_ 前缀。
def run_feedback_learning(self) -> bool:
    """闭环自学习: 用真实预测命中率 + walk-forward 样本外边缘检测驱动知识图谱。

    设计(落实用户"摘掉随机帽子"诉求, 但用"检验而非假设"保持诚实):
    - 在 data_fetch 之后调用(此时上一期实际开奖已入库, 而 final_prediction.json 仍为昨日预测)。
    - 逐位校验昨日 Top-8 命中(实际数字是否在预测 top_k 内), 滚动累计命中率。
    - 跑 walk-forward 样本外边缘检测(对标 0.80 随机基线, FDR 多重比较)。
    - 写入 SelfLearningSystem(替代旧的"5 位全中"错配指标), 触发诚实的告警/知识图谱建议。
    - 全程防御式: 任何异常仅记录日志并返回 False, 绝不中断主日循环。
    """
    logger.info("=" * 80)
    logger.info("【任务14b】闭环自学习 (检验而非假设)")
    logger.info("=" * 80)
    try:
        import json as _json

        import numpy as _np

        from src.core.data.collector import PL5DataCollector
        from src.core.evaluation.walkforward_evaluator import (
            WalkForwardTopKEvaluator,
        )
        from src.core.feedback_learning import FeedbackAnalyzer
        from src.core.self_learning import SelfLearningSystem

        pred_path = LOGS_DIR / "final_prediction.json"
        if not pred_path.exists():
            logger.info("[feedback_learning] 无 final_prediction.json, 跳过本次闭环")
            return True
        pred_info = _json.loads(pred_path.read_text(encoding="utf-8"))
        next_period = str(pred_info.get("next_period", ""))
        predictions = pred_info.get("predictions", {})
        if not next_period or not predictions:
            logger.info("[feedback_learning] 预测内容不完整, 跳过")
            return True

        data = PL5DataCollector().load_processed_data()
        if data is None or len(data) == 0:
            logger.warning("[feedback_learning] 数据为空, 跳过")
            return True
        positions = ["wan", "qian", "bai", "shi", "ge"]
        actual_row = data[data["period"].astype(str) == next_period]
        if actual_row.empty:
            logger.info(
                f"[feedback_learning] 期号 {next_period} 实际开奖尚未入库, 待下一周期对账"
            )
            return True
        actual = {pos: int(actual_row.iloc[0][pos]) for pos in positions}

        # 逐位 Top-8 命中 (1/0)
        # 【2026-08-16 修复】命中计算优先采用归档预测(prediction_archive.json, 权威且与实际发送给用户的预测一致),
        # 仅当归档缺失时退回 final_prediction.json。原因: 实测发现该期 final_prediction.json 的 top_k
        # 与归档邮件预测不一致(如 2026217 万位), 导致 verified_predictions 记录错位、复盘命中数自相矛盾。
        _arch_pred_auth = None
        try:
            _arch_p = LOGS_DIR.parent / "data" / "archive" / "prediction_archive.json"
            if _arch_p.exists():
                _arec = _json.loads(_arch_p.read_text(encoding="utf-8")).get(str(next_period))
                _arch_pred_auth = _arec.get("predictions") if _arec else None
        except Exception as _arch_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[SWALLOW] 读取预测归档失败(已忽略, 退回None): {_arch_e}")
            _arch_pred_auth = None

        # 将真实开奖反馈写回当前模型，更新模型表现历史和 Thompson 参数。
        # 这一步必须使用已归档的实际发送预测，避免 final_prediction 被后续重算覆盖。
        try:
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor

            feedback_predictions = _arch_pred_auth or predictions
            feedback_predictor = EnhancedPL5Predictor()
            if feedback_predictor.load_models(validate_integrity=False):
                feedback_predictor.update_with_feedback(feedback_predictions, actual)
                feedback_predictor.save_models()
                logger.info("[feedback_learning] 真实反馈已写回模型状态")
                # 【2026-09-19 T-3 修复】写回成功即清除历史失败标记：原实现只在失败时
                # 写入 feedback_writeback_failed/error 且成功后从不清除 → 陈旧告警永久
                # 残留(实测 2026-08-29 的标记一直残留到 20260918 周期，干扰晨检判读)。
                try:
                    if hasattr(self, "current_status") and isinstance(
                        self.current_status, dict
                    ) and (
                        "feedback_writeback_failed" in self.current_status
                        or "feedback_writeback_error" in self.current_status
                    ):
                        self.current_status.pop("feedback_writeback_failed", None)
                        self.current_status.pop("feedback_writeback_error", None)
                        self.save_current_status()
                        logger.info(
                            "[feedback_learning] 已清除历史 feedback_writeback_failed 标记"
                        )
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] 清除反馈写回失败标记异常(已忽略): {_e}")
            else:
                logger.warning("[feedback_learning] 当前模型不可加载，跳过模型状态更新")
        except Exception as _model_feedback_error:  # 边界统一捕获异常并记录（含异常对象）
            # 【2026-08-22 修复】反馈写回失败从"静默 warning"升级为 ERROR+告警+降级标志。
            # 原实现仅 warning，反馈丢失无任何可观测信号，日循环照常发报告。
            # 现记录降级标志供 06:30 核验自动化/监控读取，避免"自学习写回失败"静默通过。
            logger.error(f"[feedback_learning] 模型反馈写回失败: {_model_feedback_error}")
            try:
                self.send_alert(
                    "feedback_learning", f"模型反馈写回失败: {_model_feedback_error}"
                )
            except Exception as _fb_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[SWALLOW] 反馈写回告警发送失败(已忽略): {_fb_e}")
            try:
                if hasattr(self, "current_status") and isinstance(self.current_status, dict):
                    self.current_status["feedback_writeback_failed"] = (
                        now_utc8().isoformat()
                    )
                    self.current_status["feedback_writeback_error"] = str(
                        _model_feedback_error
                    )[:200]
                    self.save_current_status()
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                # [Tier-1] "反馈写回失败"这个标记本身写不进去 = 该失败对外完全不可见，必须留痕
                logger.warning(
                    f"[反馈写回] 失败标记写入 current_status 失败(已忽略): {_e}"
                )

        hits = {}
        model_position_hits = {}
        for pos in positions:
            if _arch_pred_auth and pos in _arch_pred_auth:
                topk = _arch_pred_auth[pos].get("top_k", [])
            else:
                topk = predictions.get(pos, {}).get("top_k", [])
            hits[pos] = 1.0 if actual[pos] in topk else 0.0
            model_top_k = (_arch_pred_auth or predictions).get(pos, {}).get("model_top_k", {})
            if isinstance(model_top_k, dict):
                model_position_hits[pos] = {
                    model_name: 1.0 if actual[pos] in (model_top3 or []) else 0.0
                    for model_name, model_top3 in model_top_k.items()
                }

        # 滚动命中率缓冲(最近 60 期, 评估窗口 30)
        verified_path = LOGS_DIR / "verified_predictions.json"
        verified = []
        if verified_path.exists():
            try:
                verified = _json.loads(verified_path.read_text(encoding="utf-8"))
            except Exception as _ve:  # 边界统一捕获全部异常（兜底）
                # [B-02 静默except加固] 控制流零变更：verified 仍按 [] 处理，仅补留痕。
                # 高危：下方会追加当期记录后整体覆盖写回该文件，读失败 ⇒ 历史滚动窗口被清空，
                # 直接影响 30 期评估窗口与去重判据，绝不可静默。
                logger.warning(
                    "[task_feedback_learning] verified_predictions.json 读取失败"
                    "(按空列表处理，注意写回将覆盖历史): %r", _ve, exc_info=True,
                )
                verified = []
        # 【修复·2026-08-02】按 period 去重, 防止重启续跑时同一期被重复对账
        # (旧逻辑曾导致 verified_predictions.json 仅含同一期的重复副本, 样本窗口失真)
        verified = [v for v in verified if str(v.get("period")) != str(next_period)]
        verified.append(
            {
                "period": next_period,
                "hits": hits,
                "top8": {pos: round(hits[pos], 4) for pos in positions},
            }
        )
        if len(verified) > 60:
            verified = verified[-60:]
        verified_path.write_text(
            _json.dumps(verified, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        window = verified[-30:]
        per_position_top8 = {
            pos: float(_np.mean([v["hits"][pos] for v in window])) for pos in positions
        }

        # 【复盘报告·2026-08-16】生成人类可读逐期复盘(独立文件 + 供邮件复用)
        try:
            self._emit_period_review(next_period, actual, hits, per_position_top8, len(window))
        except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feedback_learning] 复盘报告生成失败(非阻断): {_re}")

        # walk-forward 样本外边缘检测(轻量经验法)
        edge = None
        try:
            ev = WalkForwardTopKEvaluator(df=data)
            # 【E1 修复·2026-10-04】开启置换双门(门2)+ MDE 不可检出区声明,
            # 修正重叠窗口下二项检验 i.i.d. 假设膨胀的显著率; 双门同时显著才判边缘。
            edge = ev.run(k=8, window=300, step=5, permute=True, n_perm=200)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feedback_learning] walk-forward 边缘检测失败(非阻断): {e}")

        # 写入自学习系统(真正消费的信号)
        sl = SelfLearningSystem()
        extra = {"model_position_hits": model_position_hits}
        # 【2026-12-20 打破死循环】同时把「恰当评分」ΔNLL 写进学习历史：
        # top8 命中率的零假设期望恒为 0.80（组合恒等式），涨跌都是采样噪声，用它
        # 当学习目标必然「这轮提升、下轮回退」；ΔNLL(模型分布−均匀分布) 在无技能时
        # 对称波动、有技能时才系统性为负，是能被积累与检验的目标。
        try:
            from src.core.models.no_signal_gate import window_evidence

            _ev = window_evidence(window=30, min_periods=5)
            if _ev:
                extra["delta_nll"] = round(float(_ev["delta_nll"]), 6)
                extra["delta_nll_n"] = int(_ev["n"])
                extra["delta_nll_t"] = round(float(_ev["t"]), 4)
                extra["nll_window_periods"] = 30
                logger.info(
                    "[feedback_learning] 恰当评分证据: ΔNLL=%+.5f (n=%d, t=%+.2f; "
                    "0=与均匀分布等技能, 负值=优于均匀)",
                    extra["delta_nll"],
                    extra["delta_nll_n"],
                    extra["delta_nll_t"],
                )
        except Exception as _ps_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feedback_learning] 恰当评分证据计算失败(非阻断): {_ps_e}")
        # 【2026-12-20】每期通道自证：盘点公开可得的信息通道，逐条做样本外条件检验。
        # 外部物理信号（球位/球速/换球记录/机械态）属彩票中心机密、拿不到，所以
        # "还能不能拟合"只能由公开通道的证据回答；全部不通过 → 停止拟合，等新信息源。
        try:
            from src.core.evaluation.information_channel_audit import run_and_persist

            _ch = run_and_persist(df=data)
            logger.info(
                "[feedback_learning] 信息通道自证: verdict=%s accepted=%s tests=%s",
                _ch.get("verdict"),
                _ch.get("accepted_channels"),
                _ch.get("n_tests"),
            )
        except Exception as _ch_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feedback_learning] 信息通道自证失败(非阻断): {_ch_e}")
        # 【2026-12-20】每期假设挖掘：机械枚举非常规假设 → 发现段显著 → 复制段复现，
        # 只有两段都成立才登记 survivor。轮换批次，保证"每期都在挖"且成本可控。
        try:
            from src.core.evaluation.hypothesis_miner import run_cycle

            _hm = run_cycle(df=data)
            logger.info(
                "[feedback_learning] 假设挖掘: batch=%s tests=%s survivors=%s",
                _hm.get("batch"), _hm.get("n_tests"),
                [x.get("channel") for x in _hm.get("survivors", [])],
            )
        except Exception as _hm_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feedback_learning] 假设挖掘失败(非阻断): {_hm_e}")
        # 【2026-12-20 在线监测】把「开奖过程本身有没有变」做成每期序贯检验：
        # e-process（边际下注混合 + KT 转移混合，Ville 任意时有效）+ 逐数字 CUSUM。
        # 与"预测是否更准"无关——它监测的是摇奖机制是否发生漂移，报警即意味着
        # 应当重新评估信息通道，而不是继续在旧口径上训练。
        try:
            from src.core.evaluation.draw_process_monitor import run_and_persist as _dpm_run

            _dp = _dpm_run(df=data)
            logger.info(
                "[feedback_learning] 开奖过程监测: verdict=%s(上轮 %s) 新增%s期 最新=%s",
                _dp.get("verdict"), _dp.get("prev_verdict"),
                _dp.get("advanced_periods"), _dp.get("latest_period"),
            )
            # 【2026-12-21 报警闭环】边沿触发通知 + 恢复 resolve，见 notify_draw_process_alarm。
            _dp_action = notify_draw_process_alarm(_dp, getattr(self, "send_alert", None))
            logger.info("[feedback_learning] 开奖过程报警动作: %s", _dp_action)
        except Exception as _dp_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feedback_learning] 开奖过程监测失败(非阻断): {_dp_e}")
        sl.record_prediction_accuracy(
            per_position_top8,
            edge,
            extra=extra,
        )
        weakness = sl.diagnose_weaknesses()
        logger.info(
            f"[feedback_learning] 薄弱环节诊断: status={weakness['status']} "
            f"positions={len(weakness['weak_positions'])} "
            f"models={len(weakness['weak_models'])}"
        )
        # 诚实标注真实样本量: 窗口上限 30 期, 但初期累积不足时必须显式说明,
        # 否则 n=1 的 0.0/1.0 会被误读为"近30期统计"(2026-08-01 实测发现)。
        _n = len(window)
        _se = (0.8 * 0.2 / _n) ** 0.5 if _n > 0 else float("nan")
        _conf = (
            "样本充足" if _n >= 10 else f"样本不足(n<10, ±1SE≈{_se:.2f}), 仅供参考勿据此决策"
        )
        logger.info(
            f"[feedback_learning] 逐位 Top-8 滚动命中率(实际样本 n={_n}, 窗口上限30期; "
            f"{_conf}): {per_position_top8}"
        )
        if edge:
            logger.info(
                f"[feedback_learning] 边缘判定: {edge.get('verdict')} "
                f"(top8={edge.get('overall_topk_accuracy')}, "
                f"显著位={edge.get('significant_positions')})"
            )

        # 【自适应调参闭环·2026-08-16】消费真实命中率, 生成建议并按门控自动落地。
        # 【客户设想纠正·2026-08-21】不再用「命中率 < 0.77」当硬顶决定是否优化——
        # 0.80 是「检验基线」而非「停止优化的开关」。持续生成建议，触发自动落地的
        # 条件扩展为：真实退化(管线故障) 或 walk-forward FDR+置换双门检出稳定真信号。
        try:
            # 【阶段2 A/B 护栏·2026-08-24】确保 'phase2_self_learning_weights' 实验已注册。
            # 仅当实验 RUNNING 时, predictor._phase2_ab_active() 才放行 treatment(自学习经验权重)。
            # 默认未启动 => 即使 auto_apply 写出权重, 也不进生产 predict(安全待命)。
            try:
                from scripts.phase2_ab_gate import register as _reg_ab

                _reg_ab()
            except Exception as _ab_reg_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[adaptive_tuning] 阶段2 A/B 实验注册跳过(非阻断): {_ab_reg_err}")
            _rolling_acc = float(_np.mean(list(per_position_top8.values())))
            _struct = sl.generate_structured_suggestions()  # 每轮持续生成建议(学习思考)
            _edge_detected = bool(edge and isinstance(edge, dict) and edge.get("edge_detected"))
            if _rolling_acc < sl.warning_accuracy:
                # 【2026-08-29】不再硬编码 conf=0.55：交由反事实真实战绩自适应。
                # 护栏(见 SelfLearningSystem._resolve_confidence_threshold)：
                #   证据不足(样本<30)/异常/PL5_ADAPTIVE_THRESHOLD=0 均自动回退 0.55，
                #   且自适应结果 clip 到 [0.35,0.80]、偏移不超过 ±0.15。
                _apply = sl.auto_apply_suggestions(
                    priority_threshold=2, dry_run=False
                )
                logger.info(
                    f"[adaptive_tuning] 检出真实退化(Top-8 滚动={_rolling_acc:.4f} < "
                    f"警示线 {sl.warning_accuracy}): 已自动调参 "
                    f"applied={_apply.get('applied_count')} skipped={_apply.get('skipped_count')}"
                )
            elif _edge_detected:
                # 【2026-08-29】不再硬编码 conf=0.55：交由反事实真实战绩自适应。
                # 护栏(见 SelfLearningSystem._resolve_confidence_threshold)：
                #   证据不足(样本<30)/异常/PL5_ADAPTIVE_THRESHOLD=0 均自动回退 0.55，
                #   且自适应结果 clip 到 [0.35,0.80]、偏移不超过 ±0.15。
                _apply = sl.auto_apply_suggestions(
                    priority_threshold=2, dry_run=False
                )
                logger.info(
                    f"[adaptive_tuning] 检出稳定边缘(FDR+置换双门通过, Top-8 滚动={_rolling_acc:.4f}): "
                    f"持续优化 applied={_apply.get('applied_count')} skipped={_apply.get('skipped_count')}"
                )
            else:
                logger.info(
                    f"[adaptive_tuning] 持续检验(Top-8 滚动={_rolling_acc:.4f}): "
                    f"本轮无退化/无稳定边缘, 记录 {len(_struct)} 条建议供持续观察(不盲目拟合噪声)"
                )
        except Exception as _te:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[adaptive_tuning] 自适应调参闭环执行失败(非阻断): {_te}")

        # 【2026-10-01·Δ-head 取向影子接线】旁路影子: enabled=false 零开销跳过
        # (只读配置即返回, 不加载历史数据); enabled=true 仅影子运行(applied=false),
        # 输出只写 logs/shadow/orientation_head/ + observations.jsonl, 绝不改
        # fused_probs/生产台账 (fail-open: 任何异常只 warning, 绝不阻断主链)。
        try:
            from src.core.adaptive.orientation_head import is_enabled

            if is_enabled():
                from src.core.adaptive.orientation_head import run_shadow

                _oh_rec = run_shadow(period=str(next_period))
                if _oh_rec:
                    sl._log_observation(_oh_rec)
        except Exception as _oh_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[orientation_head] 影子运行跳过(fail-open): {_oh_exc}")

        # 知识图谱反馈报告(检验而非假设)
        try:
            fa = FeedbackAnalyzer()
            fa.update_prediction_history(
                _arch_pred_auth or predictions,
                next_period,
            )
            rep = fa.run_feedback_analysis()
            if isinstance(rep, dict):
                evd = rep.get("edge_verdict", {})
                logger.info(f"[feedback_learning] 反馈报告边缘: {evd.get('verdict', 'n/a')}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feedback_learning] 反馈报告生成失败(非阻断): {e}")

        # 【对抗式 无方向性零假设监测】(落实"不被 i.i.d. 定律禁锢"诉求的工程实现)
        # 6 透镜持续检验 无方向性零假设（只作准入闸门）；一旦任一透镜 FDR 显著持续偏离即 breakout_alert。
        # 复用本任务已算的 edge, 不重复跑 OOS; 全程防御式, 绝不影响主循环。
        try:
            from src.core.analysis.iid_breakout_monitor import IIDBreakoutMonitor

            _oos = None
            if edge and isinstance(edge, dict):
                _emp = edge.get("empirical", {}) if isinstance(edge, dict) else {}
                _oos = {
                    "available": True,
                    "edge_detected": bool(edge.get("edge_detected", False)),
                    "overall_top8_hit": float(_emp.get("overall_accuracy", 0.0)),
                    "significant_positions": _emp.get("significant_positions", []),
                    "verdict": edge.get("verdict", ""),
                }
            _mon = IIDBreakoutMonitor().monitor(oos_result=_oos)
            _status = "BREAKOUT-ALERT" if _mon.get("breakout_alert") else "iid-null-holds"
            logger.info(
                f"[iid_breakout] {_status} | 检验={_mon.get('n_tests_total')} "
                f"FDR显著={_mon.get('n_significant_fdr')} | {_mon.get('recommendation', '')[:120]}"
            )
            if _mon.get("breakout_alert"):
                logger.warning(
                    "⚠ [iid_breakout] 检测到对 无方向性零假设的持续偏离! "
                    "建议进入探索/利用流程, 将此边缘作为候选特征接入生产。"
                )
            # 【G2 Regime 闭环】把 monitor 输出映射为三态 Regime 并持久化(非阻断、诚实)。
            # 仅作为可观测信号落盘 + 进报告；不改写预测权重/概率。
            try:
                from src.core.adaptive.regime_router import persist_regime

                _regime_state = persist_regime(_mon, next_period=next_period)
                logger.info(
                    f"[regime] 状态={_regime_state['regime']} "
                    f"信号强度={_regime_state['signal_strength']} "
                    f"FDR显著={_regime_state['n_significant_fdr']} "
                    f"路由={_regime_state['route_to']} (apply_custom_weights={_regime_state['apply_custom_weights']})"
                )
            except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[regime] 闭环持久化失败(非阻断): {_re}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[iid_breakout] 监测失败(非阻断): {e}")

        # 【范式二·生产要素】短窗结构突变监测 (最短期 10 期窗口)
        # 客户长期诉求的精确落地: 长期均匀≠短期均匀, 短窗内 digit 频率可能对均匀
        # 局部偏离, 是可被检测/利用的真实结构。本块驱动 StructuralBreakMonitor 运行,
        # 落盘 state 供训练(特征契约)/推理/预测/自学习全链路消费。全程防御式非阻断。
        try:
            from src.core.analysis.structural_break_monitor import (
                StructuralBreakMonitor,
            )

            _swb = StructuralBreakMonitor(short_window=10, position_consensus_min=2).monitor()
            if _swb.get("ok"):
                _bp = _swb.get("breakout_positions", {}) or {}
                logger.info(
                    f"[短窗突变] breakout={_swb.get('breakout_detected')} "
                    f"主窗显著={_swb.get('n_primary_significant')}/{_swb.get('n_primary_tests')} "
                    f"突变位置={list(_bp.keys())}"
                )
                if _bp:
                    logger.info(
                        "[短窗突变] 检出位置级短窗偏离: "
                        + "; ".join(
                            f"{p}({v.get('direction')}, z={v.get('deviation_strength', 0):.2f}, "
                            f"over={v.get('over_digits')})"
                            for p, v in _bp.items()
                        )
                    )
            else:
                logger.warning(f"[短窗突变] 监测返回非ok: {_swb.get('error')}")

            # 【2026-09-01·客户诉求】变化点事件台账同步: 把监测 state 升级为
            # 事件级生命周期(检出→持续→关闭) + 关闭后 K 期后验甄别(突破口候选
            # 甄别/噪声结案), 供 self_learning 第9类建议与知识简报消费。
            # 纯观测落盘, 不改任何预测数值; 防御式非阻断。
            try:
                from src.core.analysis.changepoint_ledger import (
                    update_changepoint_ledger,
                )

                _cpl = update_changepoint_ledger()
                if _cpl.get("ok"):
                    logger.info(
                        f"[变化点台账] 新开={_cpl.get('opened')} 持续={_cpl.get('persisted')} "
                        f"关闭={_cpl.get('closed')} 后验甄别={_cpl.get('verified')} "
                        f"活跃={_cpl.get('open_events', 0)}/{_cpl.get('total_events', 0)}"
                    )
                else:
                    logger.warning(f"[变化点台账] 未同步: {_cpl.get('error')}")
            except Exception as _cple:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[变化点台账] 同步失败(非阻断): {_cple}")
        except Exception as _swbe:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[短窗突变] 监测失败(非阻断): {_swbe}")

        # 【特征实验 OOS 增益门裁定咨询】(落实"频谱候选+去相关"增强的受控落地)
        # 读 results/feature_experiment_verdict_*.json，按 FDR/OOS 稳定增益门裁定。
        # 默认 auto_apply=false → 仅记录建议，绝不静默改动生产特征；
        # 仅当显式 auto_apply=true 且裁定通过时才允许启用对应增强。
        try:
            self._consult_feature_experiment_verdict()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[feature_experiment] 裁定咨询失败(非阻断): {e}")

        self.history_manager.add_task_record(
            "feedback_learning", "SUCCESS", now_utc8(), now_utc8()
        )
        return True
    except Exception as e:
        logger.exception(f"[feedback_learning] 闭环自学习异常(非阻断): {e}")
        return False
