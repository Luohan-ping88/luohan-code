"""报告与交付任务（自 src/app/auto_scheduler_v8.py 拆分）。

拆分目的：执行器由「编排 + 26 个任务实现」收敛为只保留编排；
任务实现按域迁到 src/app/tasks/，方法名保留薄壳以兼容 task_map 的 getattr 解析。
"""

from __future__ import annotations

from pathlib import Path

from src.app.scheduler.helpers import _json_safe
from src.core.adaptive.period_calendar import compute_next_period
from src.core.config import LOGS_DIR
from src.core.utils.errors import (
    DataError,
    NetworkError,
    StructuredLogger,
    structured_logger,
)
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)


def build_closed_loop_summary(models_dir: Path) -> str:
    """闭环监督回路摘要（只读真源，用于邮件正文展示；任何失败返回空串，非致命）。

    聚合 models/auto_action_state.json + models/auto_action_verify_state.json，
    输出一行：mode/决策次数/最近决策/验证计数/熔断状态。方案D：让闭环统计进入
    邮件可见范围，避免人工翻台账。不参与任何判定。
    """
    import json

    def _read(p: Path):
        try:
            if p.is_file():
                return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return {}

    aas = _read(models_dir / "auto_action_state.json")
    vs = _read(models_dir / "auto_action_verify_state.json")
    aas_ok = isinstance(aas, dict) and bool(aas)
    vs_ok = isinstance(vs, dict) and bool(vs)
    if not aas_ok and not vs_ok:
        return ""
    parts: list[str] = []
    if aas_ok:
        parts.append(
            f"闭环监督 mode={aas.get('mode')} 决策{aas.get('decision_count')}次"
        )
        ld = aas.get("last_decision") if isinstance(aas.get("last_decision"), dict) else {}
        if ld:
            parts.append(
                f"最近:{ld.get('super_action')}→{ld.get('final_action')}({ld.get('decision')})"
            )
    if vs_ok:
        tracking = vs.get("tracking") if isinstance(vs.get("tracking"), dict) else {}
        tv = tf = ti = 0
        for entry in tracking.values():
            if isinstance(entry, dict):
                tv += int(entry.get("verified") or 0)
                tf += int(entry.get("failed") or 0)
                ti += int(entry.get("ineffective") or 0)
        parts.append(f"验证 verified={tv}/failed={tf}/ineffective={ti}")
        breaker = vs.get("breaker") if isinstance(vs.get("breaker"), dict) else {}
        open_actions = [
            a for a, b in breaker.items() if isinstance(b, dict) and b.get("open")
        ]
        parts.append("熔断:" + (f"OPEN {','.join(open_actions)}" if open_actions else "closed"))
    return "【" + " | ".join(parts) + "】" if parts else ""


def build_coverage_advice(budgets: tuple[int, ...] = (32768, 50000, 100000)) -> str:
    """覆盖决策摘要：给定预算（注数），枚举出覆盖最优的给号分配。

    放在邮件里是为了让"不可预测"这件事变成可运营的决策：模型不提供方向，
    但预算-覆盖前沿是纯组合数学，可直接执行。不参与任何判定，失败返回空串。
    """
    try:
        from src.core.evaluation.coverage_optimizer import describe, optimize

        parts: list[str] = []
        for b in budgets:
            best = (optimize(int(b)).get("optimal") or {})
            if not best:
                continue
            d = describe(best["k"])
            k = "/".join(str(x) for x in best["k"])
            parts.append(
                f"{int(b)} 注→{k}（全中 {d['p_all5']:.1%}，≥4 位 {d['p_ge4']:.1%}）"
            )
        if not parts:
            return ""
        return (
            "【覆盖决策】" + "；".join(parts)
            + "。给号分配由 6^5 组合枚举精确求解，不依赖预测方向。"
        )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[覆盖决策] 生成失败(非致命): {exc}")
        return ""


def normalize_version_fields(training_info: dict | None) -> dict:
    """把邮件展示版本统一为**当前运行代码**的版本（实现见 core.utils.version_display）。"""
    from src.core.utils.version_display import normalize_version_fields as _norm

    out = _norm(training_info)
    rec = out.get("model_version_recorded")
    if rec and rec != out.get("model_version"):
        logger.info(f"[版本] training_info 记录 {rec} → 邮件展示统一为 {out.get('model_version')}")
    return out


def _evaluate_drift_and_notify(next_period: str) -> tuple[bool, dict]:
    """发信前校准漂移评估：返回 (是否发送主预测邮件, drift_state)。

    - 归档存在则 evaluate() 刷新 state（写 logs/calibration_drift_state.json）。
    - is_halt_active() 为真时阻断主邮件（send_email=False），并另发一封降级通知
      邮件（不附预测号码）；降级通知 fail-safe，异常吞掉不影响主循环。
    - 任何评估查询异常都 fail-open：按正常发送（避免守卫自身故障阻断正常发信）。
    提取自 run_send_report 以便单测 halt→降级通知的接线（P2-9 第十二轮 2026-12-03）。
    """
    send_email = True
    drift_state: dict = {}
    try:
        from pathlib import Path as _Path

        from src.core.monitor.calibration_drift_guard import (
            evaluate,
            is_halt_active,
        )

        _arch_json = LOGS_DIR.parent / "data" / "archive" / "prediction_archive.json"
        if _arch_json.exists():
            drift_state = evaluate(_Path(_arch_json))
            logger.info(
                f"  [熔断] 校准评估完成: n={drift_state.get('n_records')} "
                f"覆盖={drift_state.get('empirical_coverage')} "
                f"ECE={drift_state.get('ece')} halt={drift_state.get('halt')} "
                f"warning={drift_state.get('warning')}"
            )
        else:
            logger.warning("  [熔断] 归档文件不存在，跳过校准评估(按正常发送)")

        if is_halt_active():
            send_email = False
            logger.warning(
                "  [熔断] 校准漂移熔断已触发，本周期预测邮件发送被阻断"
                "(不基于退化模型做动作)。详见 logs/calibration_drift_state.json"
            )
            # 发降级通知（fail-safe：失败不影响主循环，预测已归档）
            try:
                from src.app.email_sender import send_degraded_drift_notice

                _notice_ok = send_degraded_drift_notice(
                    drift_state, next_period, LOGS_DIR
                )
                logger.info(f"  [熔断] 降级通知邮件发送结果: {_notice_ok}")
            except Exception as _ne:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [熔断] 降级通知发送异常(已吞掉, 不影响主循环): {_ne}")
    except Exception as _he:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"  [熔断] 查询熔断状态失败(按正常发送): {_he}")
    return send_email, drift_state


def run_send_report(self):
    """发送训练报告到邮箱（包含预测期号、性能指标、训练状态和模型版本号）- 增强版"""
    logger.info("=" * 80)
    logger.info("【任务5】发送训练报告")
    logger.info("=" * 80)
    self.log_status("发送报告", "开始执行", 0)

    structured_logger.log_operation_start(
        StructuredLogger.OPERATION_EMAIL_SEND, {"action": "send_report"}
    )
    start_time = now_utc8()
    task_name = "send_report"

    if self.workflow_enabled and self.orchestrator:
        self.orchestrator.start_task(task_name)

    try:
        import json

        from src.app.analyze_and_send import analyze_and_send
        from src.core.data.collector import PL5DataCollector

        training_info = {
            "model_version": "V10.4",
            "training_time": 0,
            "feature_count": 0,
            "data_count": 0,
            "latest_period": "",
            "training_status": "UNKNOWN",
        }

        training_info_path = LOGS_DIR / "training_info.json"
        if training_info_path.exists():
            try:
                with open(training_info_path, "r", encoding="utf-8") as f:
                    training_info = json.load(f)
            except (OSError, json.JSONDecodeError) as e:
                logger.warning(f"加载训练信息失败（非致命）: {e}")
                structured_logger.log_operation_warning(
                    StructuredLogger.OPERATION_EMAIL_SEND,
                    "Training info load failed",
                    {"error": str(e)},
                )
        # 版本口径统一：该文件是"上次训练时"写的，升级代码后不重训仍是旧版本，
        # 直接回显会让邮件显示 V10.3。展示一律用当前运行代码的版本，旧值另存备查。
        training_info = normalize_version_fields(training_info)

        collector = PL5DataCollector()
        df = collector.load_processed_data()
        if df is not None and len(df) > 0:
            latest_period = df["period"].iloc[-1]
            next_period = compute_next_period(int(latest_period), str(df["date"].iloc[-1]))
            logger.info(f"  最新期号: {latest_period}")
            logger.info(f"  预测期号: {next_period}")
        else:
            next_period = "未知"
            logger.warning("  无法获取最新期号")

        logger.info("  调用分析发送模块...")
        # 【修复BUG-05 + V2扩展】不再同步调用预测任务。
        # 此处读取所有已生成的验证结果文件（含首次/二次/三次佐证），
        # 供 analyze_and_send() 生成综合报告。
        all_verification_results = {}
        verification_files = [
            ("first_verification", "first_prediction_verification.json"),
            ("second_verification", "second_prediction_verification.json"),
            ("third_verification", "third_prediction_verification.json"),
            ("final_verification", "prediction_verification.json"),
            ("deep_strategy", "deep_strategy_optimization.json"),
        ]
        for result_key, result_file in verification_files:
            result_path = LOGS_DIR / result_file
            if result_path.exists():
                try:
                    with open(result_path, "r", encoding="utf-8") as rf:
                        _res = json.load(rf)
                        all_verification_results[result_key] = _res
                    logger.info(f"  已读取 {result_file}: OK")
                except Exception as read_err:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"  读取 {result_file} 失败（非致命）: {read_err}")
            else:
                logger.warning(f"  {result_file} 不存在，对应任务可能尚未执行")

        # 【V10.3优化】读取日循环最终预测结果，传给 analyze_and_send 跳过重复推理
        # 【2026-10-06 事故修复】复用前强制校验目标期号新鲜度：预测链失败时
        # pre_sale/final_prediction.json 遗留上周期产物(10-05 夜 04:47 实证误用
        # 目标期 2026264 已开奖的陈旧预测)，无新鲜文件则让 analyze_and_send
        # 走即时推理(它会对数据末行+1 现算期号)，确保不轮空也不冒充。
        precomputed_predictions = None
        from src.app.analyze_and_send import load_fresh_precomputed_prediction

        precomputed_predictions, _pred_src = load_fresh_precomputed_prediction(LOGS_DIR)
        if precomputed_predictions is not None:
            logger.info(
                f"  已读取 {_pred_src}，目标期号新鲜度校验通过，将使用该预测结果（跳过重复推理）"
            )
        if precomputed_predictions is None:
            logger.info("  [说明] 未找到新鲜的日循环预计算预测结果，analyze_and_send 将执行即时推理")

        # 【E 校准漂移熔断】发信前评估校准健康度；halt 时阻断主邮件并发降级通知。
        # 逻辑提取到模块函数 _evaluate_drift_and_notify() 以便单测 halt→降级通知接线
        # （P2-9 第十二轮 2026-12-03）。原内联逻辑与 fail-open 语义保持不变。
        _send_email, _drift_state = _evaluate_drift_and_notify(next_period)

        # 【R4 熵值漂移监控】分布熵 vs 均匀基线(log2(10)≈3.32bits)——塌缩=过度自信
        # （万位 stacking 对 0 给 71% 事故形态）。观测+告警，不熔断不阻断；
        # 消费面 = 本日志 + logs/entropy_drift_state.json（晨检 grep / 报告渲染）。
        try:
            from pathlib import Path as _r4path

            from src.core.monitor.entropy_drift_monitor import evaluate as _eval_entropy

            _ent_arch = _r4path(LOGS_DIR.parent) / "data" / "archive" / "prediction_archive.json"
            if _ent_arch.exists():
                _ent_state = _eval_entropy(_ent_arch)
                if _ent_state.get("collapse"):
                    logger.warning(
                        "  [R4] 熵值漂移告警: %s —— 详见 logs/entropy_drift_state.json",
                        _ent_state.get("reasons"),
                    )
                elif _ent_state.get("n_periods"):
                    logger.info(
                        "  [R4] 熵值监控: 平均归一化熵=%s (均匀基线=1.0, n=%s)",
                        _ent_state.get("mean_normalized_entropy"),
                        _ent_state.get("n_periods"),
                    )
        except Exception as _ee:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"  [R4] 熵值监控评估失败(非阻断): {_ee}")

        # 发送报告（传入佐证结果 + 预计算预测）
        # 【科研平台·完整接骨】附科研台账摘要(非致命, 失败不影响出报)
        _research_summary = ""
        try:
            from src.research.research_ledger import (
                summary as _research_ledger_summary,
            )

            _sm = _research_ledger_summary()
            _research_summary = f"累计假设 {_sm['total']} 个, 通过四重门(OOS+二项+FDR-BH+置换零分布) {_sm['edges_detected']} 个。"
            if _sm["edges_detected"]:
                _edges = "; ".join(
                    f"{e['logic']}/{e['combo']}(k={e['k']})" for e in _sm["edges"][:5]
                )
                _research_summary += f" 通过项: {_edges}"

            # 【展示层·2026-11-24】补一行模型最新策略状态（只读真源，不参与任何判定）。
            # 让摘要反映当前生效的组合权重/方向裁决/学习状态，而非只有"0 个通过"的静态计数。
            # 读失败静默跳过，不影响出报；措辞避开 SG-07/I-001 禁用词。
            try:
                _models_dir = LOGS_DIR.parent / "models"
                _scw_path = _models_dir / "strategy_combo_weights.json"
                if _scw_path.exists():
                    _scw = json.loads(_scw_path.read_text(encoding="utf-8"))
                    _w = _scw.get("weights") or {}
                    if _w:
                        _top = sorted(_w.items(), key=lambda kv: -float(kv[1]))[:3]
                        _top_s = " / ".join(f"{k} {float(v):.3f}" for k, v in _top)
                        _research_summary += f" 最新策略组合(Top3): {_top_s}。"
                _da_path = _models_dir / "direction_arbiter_state.json"
                if _da_path.exists():
                    _da = json.loads(_da_path.read_text(encoding="utf-8"))
                    _re = (_da.get("reevaluation") or {}).get("n_reevaluations")
                    _nf = _da.get("n_fdr_pass")
                    _nt = _da.get("n_tests")
                    if _re is not None and _nf is not None and _nt is not None:
                        _research_summary += f" 方向裁决: 第 {_re} 次重估, FDR 过门 {_nf}/{_nt}（未达准入门, 不提权）。"
            except Exception as _se:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[科研摘要] 策略状态补充读取失败(非致命): {_se}")
        except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[科研摘要] 生成失败(非致命): {_re}")

        # 【展示层·2026-11-24 方案D】闭环监督回路摘要（只读真源，不参与判定）。
        # 让邮件可见动作决策/验证计数/熔断状态；读失败静默跳过。
        try:
            _cl_line = build_closed_loop_summary(LOGS_DIR.parent / "models")
            if _cl_line:
                _research_summary = (
                    (_research_summary + " ") if _research_summary else ""
                ) + _cl_line
        except Exception as _cle:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[闭环监督] 邮件摘要读取失败(非致命): {_cle}")

        # 【展示层·2026-12-24】覆盖决策：预算→最优给号分配（纯计算，不参与判定）。
        try:
            _cov_line = build_coverage_advice()
            if _cov_line:
                _research_summary = (
                    (_research_summary + " ") if _research_summary else ""
                ) + _cov_line
        except Exception as _cve:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[覆盖决策] 邮件摘要拼接失败(非致命): {_cve}")

        result = analyze_and_send(
            verification_results=all_verification_results,
            precomputed_predictions=precomputed_predictions,
            send_email=_send_email,
            research_summary=_research_summary,
        )

        # 【D 修复·假成功】捕获邮件发送结果，供下方诚实判定周期发送成功/失败。
        # email_attempted=False 表示合规不发送(熔断/无凭据/锁窗口)，不算失败；
        # 仅 email_attempted=True 且 email_sent=False 才是真实发送失败。
        _email_attempted = bool(getattr(result, "get", None) and result.get("email_attempted", False))
        # O-74-E（2026-10-13）：缺省 True = 只要返回结构缺该键就"认为已发"，
        # 属 fail-open 静默判成功。`analyze_and_send()` 恒返回含 email_sent /
        # email_attempted 的 dict（analyze_and_send.py 返回体末两键），故正常路径
        # 逐位不变；改缺省 False 只在返回结构异常时由"静默成功"翻为"诚实报失败"。
        _email_sent = bool(getattr(result, "get", None) and result.get("email_sent", False))

        report_info = {
            "report_time": now_utc8().isoformat(),
            "prediction_period": next_period,
            "model_version": training_info.get("model_version", "V10.4"),
            "training_status": training_info.get("training_status", "SUCCESS"),
            "training_time": training_info.get("training_time", 0),
            "latest_data_period": training_info.get("latest_period", ""),
            "feature_count": training_info.get("feature_count", 0),
            "data_count": training_info.get("data_count", 0),
            "send_result": _json_safe(result),
        }

        report_info_path = LOGS_DIR / "report_info.json"
        with open(report_info_path, "w", encoding="utf-8") as f:
            json.dump(report_info, f, indent=2, ensure_ascii=False, default=_json_safe)

        # 【D 修复·假成功】邮件已尝试但发送失败 → 诚实标记本周期发送 FAILED。
        # 此分支必须在 log_operation_success / add_task_record(SUCCESS) 之前，
        # 避免"已写 report_info 却静默判成功"的假成功。预测已本地归档(records/archive)，
        # 不基于退化模型做动作；熔断/无凭据(send_email=False)属合规不发送，不进此分支。
        if _email_attempted and not _email_sent:
            error_msg = (
                "邮件发送失败（SMTP 重试耗尽/认证失败），本周期发送任务标记 FAILED；"
                "预测已本地归档，不基于退化模型动作"
            )
            logger.error(error_msg)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)
            self._record_send_failure(start_time, error_msg, "email_send_failed")
            return False

        duration_ms = (now_utc8() - start_time).total_seconds() * 1000
        structured_logger.log_operation_success(
            StructuredLogger.OPERATION_EMAIL_SEND,
            duration_ms,
            {
                "prediction_period": next_period,
                "model_version": training_info.get("model_version"),
                "send_result": result,
            },
        )

        self.log_status("发送报告", "完成", 100)
        logger.info("✓ 报告发送完成")

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.complete_task(task_name, report_info)

        self.history_manager.add_task_record(
            "send_report", "SUCCESS", start_time, now_utc8()
        )
        # [知识图谱] 防御式同步：报告发送完成后重建图库，使图谱随日循环自动更新。
        # 独立 try/except，任何异常仅告警，绝不影响报告发送结果。
        try:
            import json as _json
            import time as _time

            from src.core.knowledge_graph import KnowledgeGraph

            _kg = KnowledgeGraph()
            _kg.ingest(verbose=False)
            # [能力③] FDR 门控元选择器：基于能力②真实命中矩阵，仅对通过 FDR+置换 的边缘建议重加权。
            # 独立 try，任何异常仅告警，绝不影响报告发送与图谱同步。
            try:
                _meta = _kg.capability3_recommend()
                _ml_path = "logs/meta_selection_ledger.jsonl"
                with open(_ml_path, "a", encoding="utf-8") as _mlf:
                    _mlf.write(
                        _json.dumps(
                            {"ts": _time.strftime("%Y-%m-%dT%H:%M:%S"), **_meta},
                            ensure_ascii=False,
                            default=str,
                        )
                        + "\n"
                    )
                logger.info(
                    f"[元选择器] verdict={_meta.get('verdict')} "
                    f"edges={len(_meta.get('recommendations', []))} "
                    f"perm_passed={_meta.get('perm', {}).get('perm_passed')}"
                )
                # auto_apply: 仅当配置开启，才把有界重加权建议落盘（默认关闭=仅建议，不写回生产）
                _ms_cfg = (
                    (self.config.get("meta_selection", {}) or {})
                    if hasattr(self, "config")
                    else {}
                )
                if bool(_ms_cfg.get("auto_apply", False)):
                    # 【2026-08-22 死写盘清理】models/model_position_adaptive_weights.json
                    # 全仓库无任何消费方（grep 仅此一处写入），写了也无人读。
                    # 改为跳过写盘并告警说明，避免产出孤儿文件；未来接入真实消费方后再恢复。
                    logger.warning(
                        "[元选择器] auto_apply=True 但 model_position_adaptive_weights.json "
                        "无消费方, 已跳过写盘(建议仅保留于 meta_selection_ledger.jsonl)"
                    )
            except Exception as _me:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[元选择器] 评估跳过(非致命): {_me}")

            # [平台总线·知识图谱致用] 把 capability2 归因矩阵 / capability4 决策审计
            # 反推进复盘知识库（作为证据源），下一轮 continuous_review 消费（1 日滞后）。
            # 默认关闭（kg_loop_enabled=false）：capability2/4 计算较重，先接线、按需开启。
            _kg_cfg = self.config.get("platform_bus", {}) or {}
            if bool(_kg_cfg.get("kg_loop_enabled", False)):
                try:
                    _attr = _kg.capability2_attribution()
                    _exp = _kg.capability4_explain()
                    _kg_out = {
                        "attribution": _attr,
                        "explain": _exp,
                        "generated_at": _time.strftime("%Y-%m-%dT%H:%M:%S"),
                    }
                    _kg_dir = Path("logs") / "review_kb"
                    _kg_dir.mkdir(parents=True, exist_ok=True)
                    with open(_kg_dir / "kg_attribution.json", "w", encoding="utf-8") as _kf:
                        _kf.write(
                            _json.dumps(_kg_out, ensure_ascii=False, default=str, indent=2)
                        )
                    logger.info("[知识图谱致用] capability2/4 已反推复盘知识库")
                except Exception as _ke2:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[知识图谱致用] 反推跳过(非致命): {_ke2}")
            _kg.close()
            logger.info("[知识图谱] 摄取同步完成")
        except Exception as _kge:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识图谱] 同步跳过(非致命): {_kge}")
        return True
    except DataError as e:
        error_msg = f"数据错误导致发送失败: {e.to_dict()}"
        logger.error(error_msg)
        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)
        self._record_send_failure(start_time, error_msg, str(e))
        return False
    except NetworkError as e:
        error_msg = f"网络错误导致发送失败: {e.to_dict()}"
        logger.error(error_msg)
        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)
        self._record_send_failure(start_time, error_msg, str(e))
        return False
    except Exception as e:
        error_msg = f"发送失败: {e!s}"
        logger.exception(error_msg)
        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.fail_task(task_name, error_msg)
        self._record_send_failure(start_time, error_msg, str(e))
        return False
