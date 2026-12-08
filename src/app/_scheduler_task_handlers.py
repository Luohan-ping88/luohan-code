"""自动调度器任务处理器 Mixin。

自 ``auto_scheduler_v8.py`` 机械迁出（大文件门禁拆分，仅搬运不改逻辑）。
运行时通过 ``AutoSchedulerV8(TaskHandlersMixin)`` 继承，方法集合与迁移前逐字节一致。
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from src.core.config import LOGS_DIR, MODELS_DIR
from src.core.utils.errors import PL5BaseError, StructuredLogger, structured_logger
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)


class TaskHandlersMixin:
    """从 src/app/auto_scheduler_v8.py 机械迁出，仅搬运不改逻辑。"""

    def task_learning_artifact_sweep(self):
        """【学习产物观测·2026-10-20 客户拍板】把学习产物演进接入可观测中心。

        采集三类（Q1 全做）：A 类学习产物（展开关键字段）/ B 类会话状态（只记 sha+size+mtime）
        / 模型层（pkl 体积+mtime、model_version_log）。
        产出（Q2 A+B）：logs/oc_learning_artifacts.json（审计追溯 + 变化→效果配对，仅供归因）
        + logs/oc_learning_artifacts_history.jsonl（逐期快照，漂移与配对基线）。
        收敛指标（Q3）：单期位移上限 / 漂移速率上限 / Brier 滚动 sd / Σp² 不得单调上升。

        硬边界：
        - 只读产物、只写 logs/；**不碰** models/*.json、pkl、strategy_config。
        - 只判「稳定 / 漂移 / 结构性变化」，**绝不判「变好/变坏」**（命中率恒等 0.80，
          校准方向 <100 期不可判）。
        - 写回通道由 `oc_learning_writeback` 控制（2026-11-07 客户令启用：提案每期入台账，
          写回须双门证据 + 四重门；生产产物变更仍须显式确认步骤）。
        - 非阻断：任何异常仅告警，不影响本周期已完成的交付。
        """
        logger.info("=" * 80)
        logger.info("【任务22】学习产物观测·OC (learning_artifact_sweep)")
        logger.info("=" * 80)
        self.log_status("学习产物观测", "开始执行", 0)
        task_name = "learning_artifact_sweep"

        try:
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _script = _root / "scripts" / "learning_artifact_observatory.py"

            # 【P0-2 · T04】学习产物消费台账：逐产物列出读取点并在 src/ 内实搜复验。
            # 存在意义：本仓已多次出现「算出来 + 写盘 + 日志说已应用，但从未进入数值」的
            # 静默丢弃（regret/regime/ERP 被 strategy_override 遮蔽；feature_policy 零读者）。
            # 位置刻意放在脚本存在性判定**之前** —— 观测脚本缺失时台账仍应产出。
            # 只读 src/ 与 logs/，只写 logs/learning_artifact_registry.json，非阻断。
            try:
                from src.core.fusion.artifact_registry import build_registry as _build_reg

                _reg = _build_reg(_root)
                _sum = _reg.get("summary") or {}
                logger.info(
                    f"[learning_artifact_sweep] 产物台账: n={_sum.get('n')} "
                    f"consumed={_sum.get('consumed')} blocked={_sum.get('blocked')} "
                    f"shadow={_sum.get('shadow')} orphan_or_absent={_sum.get('orphan_or_absent')}"
                )
                if _sum.get("declared_mismatch"):
                    logger.warning(
                        f"[learning_artifact_sweep] 台账声明与实测读取点不一致: "
                        f"{_sum['declared_mismatch']}"
                    )
                from src.core.utils.atomic_io import atomic_write_json as _awj

                _out = _root / "logs" / "learning_artifact_registry.json"
                _awj(_out, _reg)
                logger.info(f"[learning_artifact_sweep] 产物台账已落盘: {_out}")
            except Exception as _re:  # 非阻断：台账失败不影响主链交付
                logger.warning(f"[learning_artifact_sweep] 产物台账失败(非阻断): {_re!r}")

            if not _script.exists():
                logger.warning(f"[learning_artifact_sweep] 脚本缺失, 跳过: {_script}")
                self.log_status("学习产物观测", "完成(脚本缺失跳过)", 100)
                return True

            # 子进程编码：Windows 默认 cp936，父进程若按 utf-8 解码会得到乱码
            # （2026-10-20 首跑实测：[LAO] ɼ A=5 ...）。强制子进程 stdout 走 utf-8。
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            proc = subprocess.run(
                [sys.executable, str(_script)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                cwd=str(_root),
                env=_env,
                check=False,
            )
            _rc = proc.returncode
            _tail = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()][-6:]
            if _rc == 0:
                for _ln in _tail:
                    logger.info(f"[learning_artifact_sweep] {_ln}")
            else:
                # 非阻断：观测失败不得影响交付，但必须可感知（不静默）
                logger.warning(
                    f"[learning_artifact_sweep] exit={_rc} (非阻断) "
                    f"stderr={(proc.stderr or '')[-300:]}"
                )

            # 【2026-11-08 客户令「全部做完善」A2】SSL 离线表征训练接线。
            # 目的：迁移层 v1 已建（artifact_export/migration/影子脚本），但
            # ssl_representation.json 从不生成（路通无车）⇒ 影子对照通道恒空转，
            # M1-M6 门也无新报告输入。本步每期跑一次默认路径 A（离线、只产
            # 表征+评估报告，产物落 .tmp/ 白名单，绝不碰生产 pkl/预测）。
            # 纪律：NOT_ADMITTED 也是 rc=0（不许用退出码伪装有提升）；失败/超时
            # 非阻断仅告警；耗时打点；不改 objective.py 评估逻辑与终态判定。
            _ssl_rc = None
            try:
                import time as _t_ssl

                _ssl_t0 = _t_ssl.monotonic()
                _ssl_script = _root / "scripts" / "run_ssl_pretrain_offline.py"
                if _ssl_script.exists():
                    _ssl_proc = subprocess.run(
                        [sys.executable, str(_ssl_script)],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=600,
                        cwd=str(_root),
                        env=_env,
                        check=False,
                    )
                    _ssl_rc = _ssl_proc.returncode
                    _ssl_note = (
                        (_ssl_proc.stdout or "").strip().splitlines()[-1]
                        if (_ssl_proc.stdout or "").strip()
                        else ""
                    )
                    if _ssl_rc == 0:
                        logger.info(
                            "[learning_artifact_sweep] SSL 离线表征训练完成 (%.1fs) %s",
                            _t_ssl.monotonic() - _ssl_t0,
                            _ssl_note[-160:],
                        )
                    else:
                        logger.warning(
                            "[learning_artifact_sweep] SSL 离线表征训练 exit=%s (非阻断, "
                            "%.1fs) stderr=%s",
                            _ssl_rc,
                            _t_ssl.monotonic() - _ssl_t0,
                            (_ssl_proc.stderr or "")[-300:],
                        )
                else:
                    logger.warning(
                        f"[learning_artifact_sweep] SSL 脚本缺失, 跳过: {_ssl_script}"
                    )
            except subprocess.TimeoutExpired:
                _ssl_rc = "timeout"
                logger.warning("[learning_artifact_sweep] SSL 离线表征训练超时(非阻断, >600s)")
            except Exception as _ssl_e:  # 非阻断：SSL 影子供给失败不影响主链
                logger.warning(f"[learning_artifact_sweep] SSL 离线表征训练失败(非阻断): {_ssl_e!r}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name, {"exit_code": _rc, "tail": _tail, "ssl_exit_code": _ssl_rc}
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("学习产物观测", "完成", 100)
            return True

        except Exception as _e:  # 非阻断：观测异常绝不影响主链交付
            logger.warning(f"[learning_artifact_sweep] 异常(非阻断): {_e}")
            self.log_status("学习产物观测", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(_e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_learning_contract(self):
        """【审计 H3/H6】统一学习契约唯一评估点。

        位置：主链末尾（send_report / learning_artifact_sweep 之后）。
        证据：signal_gate（同周期）、horizon_drift（同周期）、structural_break、
        evaluation_feedback、self_evolution_log、OC decisions。
        规则：
          - 每周期只写一条 super_learning 记录（SuperLearningCoordinator 幂等）；
          - EvidenceGuard 校验 period/age，任一必需证据陈旧 → context_fresh=False，
            action 强制 collect_more_data；
          - 训练侧（task_train）只消费上一周期契约，不再重复评估。
        """
        logger.info("=" * 80)
        logger.info("【任务23】统一学习契约 (learning_contract)")
        logger.info("=" * 80)
        self.log_status("学习契约", "开始执行", 0)
        task_name = "learning_contract"

        try:
            from src.core.adaptive.super_learning import SuperLearningCoordinator
            from src.core.config import get_model_config
            from src.core.evidence_guard import EvidenceGuard

            # 当前数据末期为“本周期证据周期”；预测目标期为 +1。
            latest_period = None
            try:
                _dv = json.loads((MODELS_DIR / "data_version.json").read_text(encoding="utf-8"))
                latest_period = str(_dv.get("latest_period") or "") or None
            except Exception as _dv_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[学习契约] data_version 读取失败(证据周期未知): {_dv_e}")

            guard = EvidenceGuard(expected_period=latest_period)
            checks = guard.check_many(
                [
                    {
                        "source": "signal_gate_state",
                        "path": MODELS_DIR / "signal_gate_state.json",
                        "max_lag_hours": 26,
                        "expected_period": latest_period,
                    },
                    {
                        "source": "horizon_drift_state",
                        "path": LOGS_DIR / "horizon_drift_state.json",
                        "max_lag_hours": 26,
                    },
                    {
                        "source": "structural_break",
                        "path": LOGS_DIR / "structural_break_report.json",
                        "max_lag_hours": 26,
                    },
                    {
                        "source": "evaluation_feedback",
                        "path": LOGS_DIR / "evaluation_feedback.json",
                        "max_lag_hours": 26,
                    },
                    {
                        "source": "self_evolution_log",
                        "path": LOGS_DIR / "self_evolution_log.json",
                        "max_lag_hours": 26,
                    },
                ]
            )
            _mc = get_model_config() or {}
            _dec = (_mc.get("super_learning_decision") or {})
            evidence = {
                "expected_period": latest_period,
                "context_fresh": all(v["fresh"] for v in checks.values()),
                "evidence_checks": checks,
                "verification_min_periods": int(_dec.get("verification_min_periods", 20)),
                "cooldown_cycles": int(_dec.get("cooldown_cycles", 1)),
                "innovation_quota": int(_dec.get("innovation_quota", 1)),
            }
            coordinator = SuperLearningCoordinator()
            result = coordinator.evaluate_and_record(evidence)
            self._last_learning_contract = result
            self.log_status(
                "学习契约",
                f"完成 action={result.get('action')} fresh={evidence['context_fresh']}",
                100,
                result,
            )
            logger.info(
                "[学习契约] action=%s score=%.4f fresh=%s 记录=%s",
                result.get("action"),
                float(result.get("weighted_score") or 0.0),
                evidence["context_fresh"],
                result.get("record_path"),
            )
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
            return True
        except Exception as e:
            logger.error(f"[学习契约] 失败(非阻断): {e}")
            self.log_status("学习契约", f"失败(非阻断): {e}", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return False

    def task_self_evolution(self):
        """自进化闭环任务：每日 report 后运行分析；每 7 天生成一次提案。

        位置：主链末尾（send_report 之后，learning_artifact_sweep 之前/之后皆可）。
        原则：只读 artifacts + 写 .tmp 提案/ledger，绝不改生产配置；失败非阻断。
        频率：analyze 每周期跑（滚动窗口报告）；propose 仅每 evolution_propose_every_days
        天或显式 force_propose 时跑；apply/rollback 走 scripts/apply_evolution_proposal.py
        人工门禁，不在日循环自动触发。
        """
        logger.info("=" * 80)
        logger.info("【任务24】自进化闭环 (self_evolution)")
        logger.info("=" * 80)
        self.log_status("自进化", "开始执行", 0)
        task_name = "self_evolution"
        try:
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _script = _root / "scripts" / "run_self_evolution.py"
            if not _script.exists():
                logger.warning(f"[self_evolution] 脚本缺失, 跳过: {_script}")
                self.log_status("自进化", "完成(脚本缺失跳过)", 100)
                return True

            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"
            proc = subprocess.run(
                [sys.executable, str(_script)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
                cwd=str(_root),
                env=_env,
                check=False,
            )
            _rc = proc.returncode
            _tail = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()][-8:]
            for _ln in _tail:
                logger.info(f"[self_evolution] {_ln}")
            if _rc != 0:
                logger.warning(
                    f"[self_evolution] exit={_rc} (非阻断) "
                    f"stderr={(proc.stderr or '')[-400:]}"
                )
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name, {"exit_code": _rc, "tail": _tail}
                    )
                except Exception as _ct_e:
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("自进化", f"完成 exit={_rc}", 100)
            return True
        except Exception as _e:
            logger.warning(f"[self_evolution] 异常(非阻断): {_e}")
            self.log_status("自进化", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(_e)})
                except Exception as _ct_e:
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_send_report(self):
        """任务11: 发送报告"""
        # 【P1 2026-10-25】默认 fail-closed：生成或发送失败 => exit=1。
        # 兼容历史 fail-open：config.reporting.fail_open=true 才返回成功。
        _fail_open = bool(getattr(self, "reporting_fail_open", False))
        logger.info("=" * 80)
        logger.info("【任务11】发送报告")
        logger.info("=" * 80)
        self.log_status("发送报告", "开始执行", 0)

        # ── 入口防呆：仅在【正常日循环】下做前置检查；---force 明确跳过 ──
        # 背景（2026-10-19 事故复盘）：客户手动触发 send_report 时命中了
        #   `final_prediction.json` 缺失 → 走了 `precomputed_fallback`，
        #   复用了**前一日**的 `pre_sale_prediction.json`，把昨日预测当作今日发送。
        # 设计：
        #   * 正常日循环：因为任务 9/10 已在前面完成，`logs/final_prediction.json`
        #     必须存在且为目标期生成；任一条件不满足直接 fail-fast（_halt 置位），
        #     让日循环在 send_report 处中止，且**不发送**过期预测。
        #   * `--force`（手动单跑调试）：跳过检查，允许复用 `pre_sale_prediction.json`
        #     兜底，但会打 WARNING 提示风险；仅限运维明确知晓后果的场景。
        _force = bool(getattr(self, "_force_run", False))
        if not _force:
            _pre_fail = None
            try:
                from datetime import datetime as _dt

                _fp_path = LOGS_DIR / "final_prediction.json"
                _pp_path = LOGS_DIR / "pre_sale_prediction.json"

                # 1. final_prediction.json 必须存在且为今日目标期
                if not _fp_path.exists():
                    _pre_fail = (
                        f"final_prediction.json 不存在（{_fp_path}）—— "
                        f"预测任务未运行或失败，禁止 send_report 复用昨日 pre_sale"
                    )
                else:
                    try:
                        _fp = json.loads(_fp_path.read_text(encoding="utf-8"))
                    except Exception as _je:
                        _pre_fail = f"final_prediction.json 解析失败: {_je}"
                        _fp = None
                    if _fp is not None:
                        _fp_period = str((_fp or {}).get("period") or "").strip()
                        # 目标期从 data_version.json 取（权威、由 data_fetch 写入）
                        _target_period = ""
                        try:
                            _dv = json.loads(
                                (MODELS_DIR / "data_version.json").read_text(encoding="utf-8")
                            )
                            _lp = str((_dv or {}).get("latest_period") or "").strip()
                            if _lp:
                                _target_period = str(int(_lp) + 1)
                        except Exception as _dve:
                            logger.warning(f"[send_report] 读取 data_version 失败: {_dve}")
                        if _target_period and _fp_period and _fp_period != _target_period:
                            _pre_fail = (
                                f"final_prediction.json 期号陈旧：period={_fp_period}，"
                                f"目标={_target_period}——禁止 send_report 复用昨日预测"
                            )
                        # 2. final 文件 mtime 必须落在今天（防止陈旧产物被误判为今日）
                        if not _pre_fail:
                            try:
                                _fp_date = _dt.fromtimestamp(_fp_path.stat().st_mtime).date()
                                if _fp_date != _dt.now().date():
                                    _pre_fail = (
                                        f"final_prediction.json 的 mtime={_fp_date} 非今日，"
                                        f"疑似陈旧产物——禁止 send_report"
                                    )
                            except Exception as _me:
                                logger.warning(f"[send_report] final mtime 检查失败: {_me}")

                # 3. pre_sale_prediction.json 若存在，期号同样必须等于目标期
                #    （pre_sale 是 precomputed_fallback 的兜底源，错期即昨日残留）
                if not _pre_fail and _pp_path.exists():
                    try:
                        _pp = json.loads(_pp_path.read_text(encoding="utf-8"))
                        _pp_period = str((_pp or {}).get("period") or "").strip()
                        if _target_period and _pp_period and _pp_period != _target_period:
                            _pre_fail = (
                                f"pre_sale_prediction.json 期号={_pp_period} ≠ 目标={_target_period}"
                                f"——昨日残留，禁止 send_report"
                            )
                    except Exception as _ppe:
                        logger.warning(f"[send_report] pre_sale 检查失败: {_ppe}")
            except Exception as _outer:
                # 前置检查本身异常不阻塞主流程（避免把「检查脚本 bug」放大成停产）
                logger.warning(f"[send_report] 前置检查异常(不阻塞): {_outer}")

            if _pre_fail:
                logger.error("=" * 80)
                logger.error(f"[send_report] 前置检查失败：{_pre_fail}")
                logger.error(
                    "[send_report] 若确实需要手动重发历史预测，请加 --force "
                    "（将允许 precomputed_fallback 并打 WARNING，风险自负）"
                )
                logger.error("=" * 80)
                self.log_status("发送报告", f"失败(前置检查): {_pre_fail[:80]}", 100)
                # 置位 _halt 让日循环在 send_report 后停止；返回 False 记失败。
                # 不直接 sys.exit，避免破坏调用方（GUI / 单测 / 手动入口）。
                self._halt = True
                # 【P1 2026-10-25】前置失败未生成产物 → 写 exit_code=1 receipt
                # （fail-open 配置下同样写 1，保证上层调度器看到真实结果）。
                try:
                    from src.core.receipt import write_task_receipt
                    write_task_receipt(
                        LOGS_DIR / "task_receipts" / "send_report.json",
                        status="failed",
                        exit_code=1,
                        failure_stage="precheck",
                        failure_reason=_pre_fail[:200],
                        email_sent=False,
                    )
                except Exception as _rc_e:
                    logger.debug(f"[SWALLOW] send_report 前置失败 receipt 写入失败: {_rc_e}")
                # 【P1 2026-10-25】fail-closed：非 fail_open 时前置失败即返回 False
                if not _fail_open:
                    return False
                logger.warning(
                    "[send_report] reporting.fail_open=true：前置失败仍尝试旧路径 "
                    "（receipt 已写 exit_code=1；此兼容模式不推荐生产使用）"
                )

        try:
            from src.app.tasks.prediction import PredictionTasks
            from src.app.tasks.report import ReportTasks
            from src.data.history import HistoryFetcher
            from src.core.utils.time_utils import now_utc8

            # 数据源
            fetcher = HistoryFetcher()
            self.data_manager.fetcher = fetcher

            # 初始化预测任务（用于复用 latest_result）
            if self.predictor is None:
                from src.core.models.enhanced_predictor import EnhancedLotteryPredictor
                self.predictor = EnhancedLotteryPredictor()
            prediction_tasks = PredictionTasks(self.predictor, self.data_manager, self)

            # 获取预测结果
            # 【2026-11-06 客户令】期货切换后禁止复用本周期旧预测。
            # task_data_fetch 在切期时已调用 prediction_tasks.invalidate_prediction_cache()
            # 清掉 latest_result/_cache；此处若仍拿到带 period 的旧缓存则显式丢弃。
            # 幂等：final/pre_sale 仍先读产物文件（period 校验在 prediction 任务内），
            # 真实预测仅在产物缺失或 period 不匹配时才重跑，不会白白重复预测。
            prediction_result = getattr(prediction_tasks, 'latest_result', None) or self._prediction_cache
            if isinstance(prediction_result, dict) and prediction_result.get('period'):
                try:
                    from src.data.result_store import current_target_period as _ctp
                    _expected_period = _ctp()
                    if _expected_period and str(prediction_result.get('period')) != str(_expected_period):
                        logger.warning(
                            f"[send_report] 丢弃跨期 prediction_result: "
                            f"period={prediction_result.get('period')} target={_expected_period} "
                            f"（期货已切换，禁止复用旧期预测）"
                        )
                        prediction_result = None
                        try:
                            prediction_tasks.invalidate_prediction_cache()
                        except Exception:
                            pass
                except Exception as _pe:
                    logger.debug(f"[send_report] 期货期号校验失败(不阻断): {_pe}")
            if prediction_result is None:
                # final_prediction 优先；不存在/不合法时回退 pre_sale_prediction（同目标期产物，内容等价）。
                # 仅在两者都不可用时才触发 predict_and_save（手动补跑或异常恢复路径）。
                # 这一兜底避免日循环在 task 9 已产出 pre_sale 但 final 缺失时无意义地再跑一次完整预测。
                from pathlib import Path as _Path
                import json as _json
                final_path = LOGS_DIR / 'final_prediction.json'
                presale_path = LOGS_DIR / 'pre_sale_prediction.json'

                def _load_prediction_artifact(path: _Path):
                    if not path.exists():
                        return None
                    try:
                        return _json.loads(path.read_text(encoding='utf-8'))
                    except Exception as exc:
                        logger.warning(f"[send_report] 读取预测产物失败({path.name}): {exc}")
                        return None

                prediction_result = _load_prediction_artifact(final_path)
                if prediction_result:
                    logger.info('[send_report] 使用 final_prediction.json 发送邮件')
                    prediction_result.setdefault('_archive_source', 'final_prediction')
                else:
                    logger.warning('[send_report] final_prediction.json 缺失，尝试 pre_sale_prediction.json 兜底')
                    prediction_result = _load_prediction_artifact(presale_path)
                    if prediction_result:
                        logger.info('[send_report] 使用 pre_sale_prediction.json 发送邮件')
                        prediction_result.setdefault('_archive_source', 'pre_sale_prediction')
                if prediction_result is None:
                    logger.warning('[send_report] final 与 pre_sale 产物均不可用，触发实时预测兜底')
                    prediction_result = prediction_tasks.predict_and_save()
                if prediction_result:
                    self._prediction_cache = prediction_result
            else:
                logger.info('[send_report] 复用 task 9 预测结果，避免重复预测')
                # 复用缓存时无磁盘归档来源；按调用链标记为 send_report
                if isinstance(prediction_result, dict):
                    prediction_result.setdefault('_archive_source', 'send_report')

            # 校验预测结果
            if not prediction_result:
                logger.error('[send_report] 预测结果为空，终止发送')
                self.log_status("发送报告", "失败(预测结果为空)", 100)
                return False if not _fail_open else True
            if not isinstance(prediction_result, dict):
                logger.error(f'[send_report] 预测结果类型异常: {type(prediction_result)}')
                self.log_status("发送报告", "失败(结果类型异常)", 100)
                return False if not _fail_open else True
            if 'predictions' not in prediction_result:
                logger.error(f'[send_report] 预测结果缺少 predictions 字段, keys={list(prediction_result.keys())}')
                self.log_status("发送报告", "失败(缺少predictions字段)", 100)
                return False if not _fail_open else True

            # ── 防过期邮件兜底闸（2026-10-18）──
            # 业务铁律：邮件 period 必须 == data_version.json.latest_period + 1。
            # 历史事故：final_prediction.json 是昨日残留（period=N），而 data_fetch 已推进
            # 数据至 latest_period=N（即目标=N+1），旧逻辑直接把 period=N 的预测当成
            # N+1 的邮件标题 → 期号错位。此处发送前强制校验，不一致即拒发。
            try:
                from src.data.result_store import current_target_period as _ctp2
                _expected_period = _ctp2()
                _pred_period = str(prediction_result.get("period") or "").strip()
                if _expected_period and _pred_period and _pred_period != str(_expected_period):
                    logger.error(
                        f"[send_report] 预测期号不匹配：pred={_pred_period} vs "
                        f"data_version.target={_expected_period}——拒绝发送过期邮件"
                    )
                    self.log_status(
                        "发送报告",
                        f"失败(期号不匹配 {_pred_period}≠{_expected_period})",
                        100,
                    )
                    return False if not _fail_open else True
                if not _pred_period:
                    # 缓存路径（task 9 latest_result）必须带 period；缺 period 视为异常
                    logger.error("[send_report] 预测结果缺少 period 字段——拒绝发送")
                    self.log_status("发送报告", "失败(预测缺period)", 100)
                    return False if not _fail_open else True
            except Exception as _guard_exc:
                # 防呆闸本身异常不阻塞（避免误伤手动单跑场景），但必须 WARNING
                logger.warning(f"[send_report] 期号校验异常(不阻塞): {_guard_exc}")

            # 生成预测文本
            prediction_text = prediction_tasks.get_prediction_text(prediction_result)
            if not prediction_text:
                logger.warning('[send_report] 预测文本为空，使用兜底文本')
                prediction_text = '预测数据生成异常，请检查日志'

            # 初始化报告任务
            report_tasks = ReportTasks(self.data_manager, self)
            # 【根因修复 2026-10-18】继承真实邮件发送器（含 report.aggregate/send）
            # 背景：auto_scheduler 的 _email_sender 是 NoOpEmailSender 占位实现，
            # 之前没传给 report_tasks 导致所有邮件静默丢弃（每封都报「发送成功」但实际 0 投递）。
            if getattr(self, '_email_sender', None) is not None:
                report_tasks._email_sender = self._email_sender

            # 【修复 2026-10-19】使用 final 报告数据源（reports/task_xxx）替代 data/raw
            # 问题根因：data/raw 只有 45 期，reports/task_xxx 有 300+ 期
            # 影响：关联规则、模式分析等模块只显示最近 45 期，用户看到「冷启动」提示
            # 解决：优先从 reports/task_xxx 加载完整历史，失败时回退到 data/raw
            full_history_df = None
            try:
                from src.data.final_report_loader import load_final_history
                full_history_df = load_final_history()
                if full_history_df is not None and not full_history_df.empty:
                    logger.info(f'[send_report] 使用 final 报告数据源: {len(full_history_df)} 期 (reports/task_xxx)')
                else:
                    logger.warning('[send_report] final 报告数据源为空，回退到 data/raw')
                    full_history_df = fetcher.fetch_history(periods=200)
            except Exception as e:
                logger.warning(f'[send_report] final 报告数据源加载失败: {e}，回退到 data/raw')
                full_history_df = fetcher.fetch_history(periods=200)

            # 历史数据 HTML
            history_html = report_tasks.get_history_html(full_history_df, limit=15)

            # 图表（图表模块内部仍用 data_manager，已在上方切换数据源）
            charts = report_tasks.get_charts()

            # 分析数据
            analysis_data = report_tasks.get_analysis_data(
                full_history_df, prediction_result, charts
            )
            analysis_data['history_html'] = history_html

            # ── 12 维度报告聚合（可选，fail-open）──
            # 背景：12 维度报告已完整实现于 src/core/report/aggregate.py，
            # 但从未在邮件发送链路被调用。此处按 feature flag 聚合各任务产物
            # （drift/regret/ssl/drift_reports/learning_artifacts/uncertainty），
            # 聚合成功则在邮件顶部展示 12 维度摘要；失败不影响主流程。
            # 【P1 2026-10-25】report_aggregate_failed 用于标记 12 维聚合失败，
            # fail-closed 模式下视为发送失败（exit_code=1）；fail-open 兼容旧行为。
            report_aggregate_failed = False
            try:
                from src.core.config import get_model_config as _get_mc
                _mc = _get_mc() or {}
                _rep_cfg = (_mc.get('reporting') or {}) if isinstance(_mc.get('reporting'), dict) else {}
                if _rep_cfg.get('aggregate_12dim', True):
                    from src.core.report import aggregate as _aggregate_12dim
                    _root = _Path(__file__).resolve().parent.parent.parent
                    _rep = _aggregate_12dim(root=_root, out_dir=_root / 'logs')
                    analysis_data['report_12dim'] = _rep
                    logger.info(f"[send_report] 12 维度报告聚合完成: overall_status={_rep.get('overall_status')}")
            except Exception as _agg_exc:
                logger.warning(f"[send_report] 12 维度报告聚合失败(不影响主流程): {_agg_exc}")
                report_aggregate_failed = True

            # 【Kimi 指令 2026-10-21】特征预警摘要（提前 10 分钟，fail-open）
            # 在邮件顶部插入「特征预警与一键修复」表格，主异常 + 最多 5 类异常，附修复按钮。
            try:
                from src.core.report.feature_alert_summary import append_feature_alert_summary
                analysis_data = append_feature_alert_summary(analysis_data)
            except Exception as _fa_exc:
                logger.warning(f"[send_report] 特征预警摘要失败(不影响主流程): {_fa_exc}")

            # 【P1-4 2026-10-29】预测链路审计段（PDF 链路输入）
            # 主邮件正文 render_email_html 不支持 prediction_audit 键，
            # 但 send_pdf_email 的 HTML 分支在渲染时会显式检查并渲染此键。
            # 采集维度：各位置融合权重 top-k + 分模型预测概率摘要（p_top / entropy）
            # + 漂移熔断状态 + regret 影子分数。fail-open：审计段失败不影响主流程。
            try:
                from src.core.report import prediction_audit as _pred_audit
                _audit_sec = _pred_audit.build_prediction_audit_section(
                    prediction_result,
                    drift_state=getattr(self, '_drift_state', None),
                )
                analysis_data['prediction_audit'] = _audit_sec
                logger.info(
                    f"[send_report] 预测链路审计段已生成: "
                    f"positions={len(_audit_sec.get('positions') or {})}"
                )
            except Exception as _pa_exc:
                logger.warning(f"[send_report] 预测链路审计段生成失败(不影响主流程): {_pa_exc}")

            # 先归档预测（在邮件发送前持久化，邮件失败也不丢归档）
            try:
                from scripts.prediction_archive import save_prediction
                # 【H-2 2026-11-04】预测时刻与归档/发送时刻解耦：
                #  透传本批预测的生成时刻（prediction_result['predicted_at']），
                #  供 save_prediction 在 final_prediction 来源下采纳；缺失时归档函数
                #  内部按 REWIND 容忍带 + 原值保护策略兜底。邮件发送时刻绝不写入。
                _predicted_at = prediction_result.get('predicted_at') or prediction_result.get('generated_at')
                save_prediction(
                    period=prediction_result.get('period'),
                    predictions=prediction_result.get('predictions') or {},
                    model_info=prediction_result.get('model_info') or {},
                    analysis_data={k: v for k, v in analysis_data.items() if k != 'history_html'},
                    email_html=None,  # 邮件 HTML 在 send 后另行备份
                    source=prediction_result.get('_archive_source', 'send_report'),
                    predicted_at=_predicted_at,
                )
            except Exception as arc_e:
                logger.warning(f"[send_report] 预测归档失败(不影响邮件): {arc_e}")

            # 发送邮件
            subject = f"排列五智能分析报告 {now_utc8().strftime('%Y-%m-%d %H:%M')}"
            if prediction_result.get('period'):
                subject += f" | 预测 {prediction_result['period']} 期"

            # 【修复 2026-10-23】邮件发送增加重试机制（最多3次，指数退避）
            import time as _time
            _max_retries = 3
            success = False
            for _attempt in range(1, _max_retries + 1):
                try:
                    logger.info(f'[send_report] 邮件发送尝试 {_attempt}/{_max_retries}')
                    # 【B3 2026-10-24】记录 attempt_started_at 供 receipt 观测
                    _attempt_started_at = now_utc8().strftime('%Y-%m-%dT%H:%M:%S+08:00')
                    success = report_tasks.send(
                        prediction_text=prediction_text,
                        analysis_data=analysis_data,
                        subject=subject
                    )
                    if success:
                        if _attempt > 1:
                            logger.info(f'[send_report] 邮件发送成功（第 {_attempt} 次尝试）')
                        break
                    else:
                        logger.warning(f'[send_report] 邮件发送返回 False (尝试 {_attempt}/{_max_retries})')
                except Exception as _send_exc:
                    logger.warning(f'[send_report] 邮件发送异常 (尝试 {_attempt}/{_max_retries}): {_send_exc}')

                # 非最后一次尝试时等待（指数退避：2s, 4s）
                if _attempt < _max_retries:
                    _wait_s = 2 ** _attempt
                    logger.info(f'[send_report] {_wait_s}s 后重试...')
                    _time.sleep(_wait_s)

            if success:
                logger.info('✓ 报告发送成功')
                self.log_status("发送报告", "发送成功", 100)

                # 【客户指令 2026-10-24】本期交付产品：PDF + Excel 各一份，错发/漏发/迟发属事故
                # 上一期预测值 + 分析命中 与 下一期预测值 + 历史命中数据，纯 HTML + PDF + Excel 全量归档。
                try:
                    from src.app.tasks.delivery_bundle import deliver_bundle
                    _bundle_result = deliver_bundle(
                        prediction_result=prediction_result,
                        analysis_data=analysis_data,
                        email_sender=self._email_sender,
                    )
                    if not _bundle_result.get('ok'):
                        logger.warning(f'[delivery_bundle] 交付包发送异常(非阻断): {_bundle_result}')
                except Exception as _bundle_exc:
                    logger.warning(f'[delivery_bundle] 交付包失败(不影响主邮件): {_bundle_exc}')

                # 【B3 2026-10-24】task receipt：邮件级最终回执（exit_code=0）
                try:
                    from src.core.receipt import write_task_receipt
                    write_task_receipt(
                        LOGS_DIR / 'task_receipts' / 'send_report.json',
                        status='success',
                        exit_code=0,
                        attempt_started_at=_attempt_started_at,
                        attempt_count=_attempt,
                        email_sent=True,
                        subject=subject,
                        recipients=list(getattr(self._email_sender, 'recipients', []) or []),
                        smtp_code=250,
                    )
                except Exception as _receipt_exc:
                    logger.debug(f'[SWALLOW] task_receipt 写入失败(非阻断): {_receipt_exc}')

                # 邮件 HTML 归档
                try:
                    from src.app.tasks.email_renderer import render_email_html
                    from scripts.prediction_archive import REPORTS_DIR
                    _html = render_email_html(prediction_text, analysis_data)
                    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
                    _period = prediction_result.get('period') or 'unknown'
                    with open(REPORTS_DIR / f'email_{_period}.html', 'w', encoding='utf-8') as _f:
                        _f.write(_html)
                except Exception as _e2:
                    logger.warning(f'[send_report] 邮件HTML归档失败: {_e2}')
            else:
                logger.error(f'✗ 报告发送失败（已重试 {_max_retries} 次）')
                self.log_status("发送报告", f"发送失败(已重试{_max_retries}次)", 100)
                # 【B3 2026-10-24】失败回执：exit_code=1
                try:
                    from src.core.receipt import write_task_receipt
                    write_task_receipt(
                        LOGS_DIR / 'task_receipts' / 'send_report.json',
                        status='failed',
                        exit_code=1,
                        attempt_count=_max_retries,
                        email_sent=False,
                        subject=subject,
                        recipients=list(getattr(self._email_sender, 'recipients', []) or []),
                        error=f'retry_exhausted({_max_retries})',
                    )
                except Exception as _receipt_exc:
                    logger.debug(f'[SWALLOW] task_receipt 写入失败(非阻断): {_receipt_exc}')

            # 更新工作流（若启用）
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task("send_report", {"success": success})
                except Exception as _ct_e:
                    logger.debug(f"[SWALLOW] complete_task(send_report) 失败: {_ct_e}")

            # 【P1 2026-10-25】12 维聚合失败时 fail-closed：即使邮件 250 也置 exit_code=1
            if success and report_aggregate_failed and not _fail_open:
                logger.error(
                    "[send_report] 邮件已发送但 12 维聚合失败，fail-closed 判负 "
                    "（如需旧行为请设 reporting.fail_open=true）"
                )
                try:
                    from src.core.receipt import write_task_receipt
                    write_task_receipt(
                        LOGS_DIR / 'task_receipts' / 'send_report.json',
                        status='failed',
                        exit_code=1,
                        attempt_started_at=_attempt_started_at,
                        attempt_count=_attempt,
                        email_sent=True,
                        subject=subject,
                        recipients=list(getattr(self._email_sender, 'recipients', []) or []),
                        smtp_code=250,
                        failure_stage='report_aggregate',
                        failure_reason='aggregate_12dim raised (详见 WARNING)',
                    )
                except Exception as _rc_e:
                    logger.debug(f"[SWALLOW] aggregate_failed receipt 写入失败: {_rc_e}")
                self.log_status("发送报告", "失败(12维聚合失败)", 100)
                return False

            # 【P1 2026-10-25】返回 False（除非 fail_open=True）
            return True if success or _fail_open else False

        except Exception as e:
            import traceback
            logger.error(f"[send_report] 异常: {e}")
            logger.error(f"[send_report] Traceback: {traceback.format_exc()}")
            self.log_status("发送报告", f"失败: {e}", 100)
            # 【B3 2026-10-24】异常回执
            try:
                from src.core.receipt import write_task_receipt
                write_task_receipt(
                    LOGS_DIR / 'task_receipts' / 'send_report.json',
                    status='failed',
                    exit_code=1,
                    email_sent=False,
                    error=repr(e)[:200],
                    error_traceback=traceback.format_exc()[-500:],
                )
            except Exception as _receipt_exc:
                logger.debug(f'[SWALLOW] task_receipt 异常回执写入失败: {_receipt_exc}')
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task("send_report", {"error": str(e)})
                except Exception as _ct_e:
                    logger.debug(f"[SWALLOW] complete_task(send_report) 失败: {_ct_e}")
            return True if _fail_open else False
