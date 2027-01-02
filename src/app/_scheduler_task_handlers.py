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


def _shadow_invalid_is_degenerate_only(fallback_hits, contract_failure, degenerate):
    """M2 影子裁决无效是否**仅**因影子臂退化（≡基线）。

    退化是"结构性无差异"（card 未带 model_weights），不是运行故障；每日固定出现
    一条 ERROR 属噪声（2026-12-09/12-10 各 1 条，均为 degenerate）。fallback 命中
    与 contract_failure 才是真实异常，仍按 ERROR 记录。
    """
    return bool(degenerate) and not fallback_hits and not contract_failure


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
            # （2026-10-20 首跑实测：[LAO] 采集 A=5 出现乱码）。强制子进程 stdout 走 utf-8。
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
            except (OSError, ValueError) as _dv_e:  # 读失败/JSON 损坏 → 证据周期未知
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
                        "path": MODELS_DIR / "horizon_drift_state.json",
                        "max_lag_hours": 26,
                        "expected_period": latest_period,
                    },
                    {
                        "source": "structural_break_state",
                        "path": MODELS_DIR / "structural_break_state.json",
                        "max_lag_hours": 26,
                    },
                    # 以下 5 源结构上不带 period 字段（self_evolution_log 还是 list）：
                    # 沿用构造器 expected_period 会恒判 period_missing（恒假谓词、零信息量），
                    # 故显式声明 None —— 只做 26h 时效校验（O-114）。
                    {
                        "source": "evaluation_feedback",
                        "path": MODELS_DIR / "evaluation_feedback.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "self_evolution_log",
                        "path": MODELS_DIR / "self_evolution_log.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "oc_decisions",
                        "path": MODELS_DIR / "observability_center_decisions.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "adaptive_lr_state",
                        "path": MODELS_DIR / "adaptive_lr_state.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "strategy_combo_weights",
                        "path": MODELS_DIR / "strategy_combo_weights.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                ]
            )
            by_source = {c.source: c for c in checks}
            # 必需证据 fail-closed；OC / adaptive_lr / strategy_combo 为可选回退输入。
            _required_sources = {
                "signal_gate_state",
                "horizon_drift_state",
                "structural_break_state",
                "evaluation_feedback",
                "self_evolution_log",
            }
            _required_checks = [c for c in checks if c.source in _required_sources]
            context_fresh = all(c.fresh for c in _required_checks)
            if not context_fresh:
                logger.warning(
                    "[学习契约] 必需证据不新鲜/周期不匹配: %s → 本周期 action 降级 collect_more_data",
                    [c.source for c in _required_checks if not c.fresh],
                )
            _optional_stale = [
                c.source for c in checks if c.source not in _required_sources and not c.fresh
            ]
            if _optional_stale:
                logger.warning(
                    "[学习契约] 可选证据不可用(不影响契约): %s", _optional_stale
                )

            def _read(source: str) -> dict:
                """仅当证据新鲜时读取；否则返回空 dict（fail-closed 到无证据）。"""
                check = by_source[source]
                if not check.fresh:
                    return {}
                try:
                    _p = Path(check.path)
                    if not _p.is_absolute():
                        _p = self.base_dir / _p
                    raw = json.loads(_p.read_text(encoding="utf-8"))
                    return raw if isinstance(raw, dict) else {}
                except Exception as _rd_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[学习契约] 读取 {source} 失败(回退空): {_rd_e}")
                    return {}

            signal_state = _read("signal_gate_state")
            _sb = _read("structural_break_state")
            drift_report = {}
            if _sb:
                _n_sig = int(_sb.get("n_primary_significant", 0) or 0)
                _brk = bool(_sb.get("breakout_detected", False))
                drift_report = {
                    "level": (
                        "severe"
                        if (_n_sig >= 3 or (_brk and _sb.get("structure_level_consensus")))
                        else ("moderate" if _brk else "stable")
                    ),
                    "breakout_detected": _brk,
                    "n_primary_significant": _n_sig,
                    "source": "structural_break_state.json",
                }

            _fb = _read("evaluation_feedback")
            strategy_report = {}
            if _fb:
                _weights = _fb.get("model_weights") or {}
                strategy_report = {
                    "strategy": _fb.get("best_strategy_name", ""),
                    "weights": _weights,
                    "top8_accuracy": _fb.get("top8_accuracy"),
                }

            if not strategy_report:
                # 【审计 H4】可选回退：strategy_adaptor 的组合权重至少进入契约的
                # concentration 风险门，不再“只写不读”。
                _sc = _read("strategy_combo_weights")
                _sw = _sc.get("weights") if isinstance(_sc, dict) else None
                if isinstance(_sw, dict) and _sw:
                    strategy_report = {
                        "strategy": "strategy_adaptor",
                        "weights": _sw,
                        "source": "strategy_combo_weights",
                    }
                    logger.info("[学习契约] strategy_report 使用 strategy_combo_weights 回退")

            lr_recommendation = {}
            try:
                _se = json.loads((MODELS_DIR / "self_evolution_log.json").read_text(encoding="utf-8"))
                if isinstance(_se, list) and _se and by_source["self_evolution_log"].fresh:
                    lr_recommendation = _se[-1].get("lr_recommendation") or {}
            except (OSError, ValueError, AttributeError, IndexError, TypeError) as _lr_e:
                logger.warning(f"[学习契约] lr_recommendation 读取失败(回退空): {_lr_e}")

            if not lr_recommendation:
                # 【审计 H4】可选回退：adaptive_lr_state.best，但必须满足周期新鲜
                # （落后 1~2 周期内）；更旧则宁可不用，避免旧学习率污染契约。
                _alr = _read("adaptive_lr_state")
                _best = _alr.get("best") if isinstance(_alr, dict) else None
                if isinstance(_best, dict) and _best.get("cycle") and latest_period:
                    try:
                        _delta = int(str(latest_period)) - int(str(_best.get("cycle")))
                    except (TypeError, ValueError):
                        _delta = None
                    if _delta is not None and 1 <= _delta <= 2:
                        lr_recommendation = {
                            "base_lr": _best.get("base_lr"),
                            "schedule_type": _best.get("schedule_type"),
                            "rationale": "adaptive_lr_state.best fallback",
                        }
                        logger.info(
                            "[学习契约] lr_recommendation 使用 adaptive_lr fallback "
                            "(best_cycle=%s base_lr=%s)",
                            _best.get("cycle"),
                            _best.get("base_lr"),
                        )

            _oc = _read("oc_decisions")
            oc_evidence = {}
            if _oc:
                _decs = _oc.get("decisions") or []
                oc_evidence = {
                    "built_at": _oc.get("built_at"),
                    "n_decisions": len(_decs),
                    "decisions": [
                        {
                            "decision_id": d.get("decision_id"),
                            "knob": d.get("knob"),
                            "suggested_verdict": d.get("suggested_verdict"),
                            "confidence": d.get("confidence"),
                            "self_supervision_hint": d.get("self_supervision_hint"),
                        }
                        for d in _decs[:10]
                    ],
                }

            records: list[dict] = []
            try:
                _lh = json.loads((MODELS_DIR / "learning_history.json").read_text(encoding="utf-8"))
                records = _lh.get("evaluations", []) if isinstance(_lh, dict) else _lh
                if not isinstance(records, list):
                    records = []
            except Exception as _lh_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[学习契约] learning_history 读取失败(按空证据处理): {_lh_e}")

            mc = get_model_config()
            # 【2026-12-20 打破死循环】恰当评分证据：用生产归档的配对 ΔNLL 判定
            # 「当前融合分布是否真的优于均匀分布」。没有这个证据时，'重训/晋升' 只是
            # 在 top8 命中率（零假设期望恒 0.80）的噪声上循环。
            proper_report = {}
            try:
                from src.core.models.no_signal_gate import collect_evidence

                _pe = collect_evidence()
                if _pe:
                    proper_report = {
                        "delta_nll": _pe.get("delta_nll"),
                        "t": _pe.get("t"),
                        "n": _pe.get("n"),
                        "lambda": _pe.get("lambda"),
                        "verdict": _pe.get("verdict"),
                        "source": "no_signal_gate.collect_evidence",
                    }
            except Exception as _pe_e:  # 边界统一捕获：证据缺失沿用 fail-open
                logger.warning(f"[学习契约] 恰当评分证据读取失败(按无证据处理): {_pe_e}")

            result = SuperLearningCoordinator(mc).evaluate(
                records,
                drift_report=drift_report,
                signal_report=signal_state,
                strategy_report=strategy_report,
                lr_recommendation=lr_recommendation,
                current_learning_rate=mc.get_float("stacking.base_config.learning_rate"),
                strict_context=True,
                cycle=str(latest_period or "unknown"),
                oc_evidence=oc_evidence,
                context_refs={c.source: c.to_dict() for c in checks},
                context_fresh=context_fresh,
                proper_report=proper_report,
                force=False,
                idempotent_same_cycle=True,
            )
            logger.info(
                "[学习契约] action=%s confidence=%s gates=%s context_fresh=%s idempotent=%s",
                result.get("action"),
                result.get("confidence"),
                result.get("gates"),
                result.get("context_fresh"),
                result.get("idempotent", False),
            )
            self.log_status("学习契约", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
            return True

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.exception(f"[学习契约] 执行失败: {e!s}")
            self.log_status("学习契约", "异常", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.fail_task(task_name, str(e))
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow fail_task({task_name}) 失败: {_ct_e}")
            return False

    def task_observability_center_sweep(self):
        """【审计 H8】OC 统一快照纳入主链 + 统一健康快照。

        - 调用 scripts/build_observability_center.py --no-rechecks，刷新
          models/observability_center_state.json + logs/oc_bus.jsonl；
        - 再生成 models/system_health.json（pipeline/alerts/OC/data_quality/restart_cap）；
        - 纯观测，失败非阻断（但如实记录 exit code）。
        """
        logger.info("=" * 80)
        logger.info("【任务24】可观测中心统一快照 (observability_center_sweep)")
        logger.info("=" * 80)
        self.log_status("可观测中心", "开始执行", 0)
        task_name = "observability_center_sweep"

        try:
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _script = _root / "scripts" / "build_observability_center.py"
            _rc = None
            _tail: list[str] = []
            if _script.exists():
                _env = dict(os.environ)
                _env["PYTHONIOENCODING"] = "utf-8"
                _env["PYTHONUTF8"] = "1"
                proc = subprocess.run(
                    [sys.executable, str(_script), "--no-rechecks"],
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
                _tail = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()][-8:]
                if _rc == 0:
                    for _ln in _tail:
                        logger.info(f"[observability_center_sweep] {_ln}")
                else:
                    logger.warning(
                        f"[observability_center_sweep] exit={_rc} (非阻断) "
                        f"stderr={(proc.stderr or '')[-300:]}"
                    )
            else:
                logger.warning(f"[observability_center_sweep] 脚本缺失: {_script}")

            # 统一健康快照（即使 OC 脚本失败也基于现有状态生成）
            try:
                from src.core.state_registry import check_registry

                _reg = check_registry()
                logger.info(
                    "[state_registry] total=%s missing=%s stale=%s writer_only=%s",
                    _reg.get("total"),
                    len(_reg.get("missing") or []),
                    len(_reg.get("stale") or []),
                    len(_reg.get("writer_only") or []),
                )
            except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[state_registry] 巡检失败(非阻断): {_re!r}")

            health = {}
            try:
                from src.core.monitoring.health_aggregator import build_health_snapshot

                # 【O-111② 2026-10-28】必须自报身份：本任务此刻在 workflow_state 里
                # 仍是 pending（start/end 在 handler 返回后才落盘，实测差 0.15s），
                # 不排除就会让 pipeline.healthy 结构性恒 False ⇒ overall 恒 degraded
                # ⇒ cycle_sentinel 每 5min 把 system_health 写成告警 ⇒ 告警计数
                # 单条累计 135 次且永不衰减（健康结论回流当自己的输入，硬死锁）。
                # 用方法名派生而不是写字面量：改了方法名也不会悄悄失配。
                _self_task = self.task_observability_center_sweep.__name__
                if _self_task.startswith("task_"):
                    _self_task = _self_task[len("task_"):]
                health = build_health_snapshot(self_task=_self_task)
                logger.info(
                    "[system_health] overall=%s critical=%s degraded=%s",
                    health.get("overall"),
                    health.get("critical_reasons"),
                    health.get("degraded_reasons"),
                )
            except Exception as _he:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[system_health] 健康快照失败(非阻断): {_he!r}")

            # 日循环终态不变量（H1/H2/H3/H7/H8 自动验真）
            invariants = {}
            try:
                from src.core.monitoring.cycle_invariants import check_cycle_invariants

                # 【O-125 2026-11-01】同 O-111②：本检查在自任务 handler 内部运行，
                # 此刻自任务恒 pending 且 workflow_status 恒 running ⇒ 不排自则
                # workflow_terminal 结构性恒 False（实测连续 5 轮 10-27~10-31）。
                # 用方法名派生而不是写字面量：改了方法名也不会悄悄失配。
                _ci_self = self.task_observability_center_sweep.__name__
                if _ci_self.startswith("task_"):
                    _ci_self = _ci_self[len("task_"):]
                invariants = check_cycle_invariants(self_task=_ci_self)
                logger.info(
                    "[cycle_invariants] passed=%s failed=%s",
                    invariants.get("passed"),
                    invariants.get("failed_checks"),
                )
            except Exception as _ie:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[cycle_invariants] 检查失败(非阻断): {_ie!r}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "oc_exit": _rc,
                            "health": health.get("overall"),
                            "invariants_passed": invariants.get("passed"),
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("可观测中心", "完成", 100)
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[observability_center_sweep] 异常(非阻断): {e!s}")
            self.log_status("可观测中心", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_lockbox_sweep(self):
        """【M1-06 2026-11-18】prospective 锁箱逐期同步 + 达标后自动评估。

        - 每周期无条件跑 ``build_prospective_lockbox.py --sync``（幂等，只追平新开奖期）；
        - 仅当「锁箱期号 ∩ 已开奖期号」>= min_periods 才跑 prospective 评估；
          台账独立期数 >= min_periods 才跑 shadow 评估 —— 避免每日往 results/
          落一份 NOT_READY 报告；
        - 纯观测、非阻断：任何异常仅告警，不影响交付；就绪度与退出码进 complete_task payload。
        """
        logger.info("=" * 80)
        logger.info("【任务27】prospective 锁箱同步与评估 (lockbox_sweep)")
        logger.info("=" * 80)
        self.log_status("锁箱同步", "开始执行", 0)
        task_name = "lockbox_sweep"
        _cfg = self.config.get("prospective_lockbox", {}) or {}
        min_periods = int(_cfg.get("min_periods", 30) or 30)
        # 锁箱路径真源在 config.prospective_lockbox.lockbox_path；与
        # build_prospective_lockbox.py 的 DEFAULT_OUT 由接线守卫静态锁死一致。
        _lb_rel = str(_cfg.get("lockbox_path") or "experiments/lockbox/prospective_20261113.json")

        sync_rc = None
        eval_rc = None
        shadow_rc = None
        n_lockbox = 0
        n_actual = 0
        n_ledger = 0
        try:
            import json as _json
            import subprocess

            from src.core.evaluation.archive_dataset import load_history
            from src.core.models.model_probs_ledger import ledger_dir

            _root = Path(__file__).resolve().parent.parent.parent
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            def _run(_script: Path, _args: list[str], _timeout: int, _tag: str) -> int:
                """子进程统一收口：非零退出只告警（非阻断），保留日志尾巴 6 行。"""
                _p = subprocess.run(
                    [sys.executable, str(_script), *_args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=_timeout,
                    cwd=str(_root),
                    env=_env,
                    check=False,
                )
                for _ln in [x for x in (_p.stdout or "").strip().splitlines() if x.strip()][-6:]:
                    logger.info(f"[{_tag}] {_ln}")
                if _p.returncode != 0:
                    logger.warning(
                        f"[{_tag}] exit={_p.returncode} (非阻断) stderr={(_p.stderr or '')[-300:]}"
                    )
                return _p.returncode

            # ① 同步（幂等；--sync 只追加新开奖期，不重算历史）
            _sync = _root / "scripts" / "experiments" / "build_prospective_lockbox.py"
            if _sync.exists():
                sync_rc = _run(_sync, ["--sync"], 180, "lockbox_sync")
            else:
                logger.warning(f"[lockbox_sweep] 同步脚本缺失: {_sync}")

            # ② 就绪度：锁箱期号 vs processed 已开奖期号
            _lb_path = _root / _lb_rel
            _periods: list[int] = []
            if _lb_path.is_file():
                _lb = _json.loads(_lb_path.read_text(encoding="utf-8"))
                _periods = [int(p) for p in (_lb.get("periods") or [])]
            else:
                logger.warning(f"[lockbox_sweep] 锁箱文件缺失: {_lb_path}")
            n_lockbox = len(_periods)
            _hist_periods, _ = load_history(_root / "data" / "processed" / "pl5_processed.csv")
            _actual = {int(p) for p in _hist_periods}
            n_actual = sum(1 for p in _periods if p in _actual)

            # ③ 门控评估：prospective（production vs frequency vs uniform）
            _eval = _root / "scripts" / "experiments" / "run_prospective_lockbox_eval.py"
            if n_actual >= min_periods and _eval.exists():
                eval_rc = _run(
                    _eval,
                    ["--lockbox", str(_lb_path), "--min-periods", str(min_periods)],
                    900,
                    "lockbox_eval",
                )
            else:
                logger.info(
                    f"[lockbox_sweep] prospective 未就绪 {n_actual}/{min_periods} 期，跳过评估"
                )

            # ④ 门控评估：shadow（台账独立期数达标才跑）
            # 台账目录必须与写入端共用 ledger_dir() 解析，否则 env 重定向会读写错位。
            _led = ledger_dir()
            _led_periods: set[int] = set()
            if _led.exists():
                for _f in sorted(_led.glob("model_probs_*.jsonl")):
                    with open(_f, "r", encoding="utf-8") as _fh:
                        for _line in _fh:
                            _line = _line.strip()
                            if not _line:
                                continue
                            try:
                                _p = _json.loads(_line).get("period")
                                if _p is not None:
                                    _led_periods.add(int(_p))
                            except (ValueError, TypeError):
                                continue
            n_ledger = len(_led_periods)
            _shadow = _root / "scripts" / "experiments" / "run_model_probs_shadow.py"
            if n_ledger >= min_periods and _shadow.exists():
                shadow_rc = _run(
                    _shadow,
                    ["--ledger-dir", str(_led), "--min-periods", str(min_periods)],
                    900,
                    "model_probs_shadow",
                )
            else:
                logger.info(
                    f"[lockbox_sweep] shadow 未就绪 {n_ledger}/{min_periods} 期，跳过评估"
                )

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "sync_rc": sync_rc,
                            "lockbox_periods": n_lockbox,
                            "actual_periods": n_actual,
                            "ledger_periods": n_ledger,
                            "eval_rc": eval_rc,
                            "shadow_rc": shadow_rc,
                            "min_periods": min_periods,
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status(
                "锁箱同步", f"完成(锁箱 {n_lockbox} 期/已开奖 {n_actual} 期/台账 {n_ledger} 期)", 100
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[lockbox_sweep] 异常(非阻断): {e!s}")
            self.log_status("锁箱同步", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_supervisor_sweep(self):
        """【监督子系统 2026-11-22】六维只读监督：训练推理/逻辑策略/学习回灌/函数应用/超参激活/闭环态。

        - 每周期跑 ``scripts/supervisor/build_supervisor_report.py``，产出 md 报告 + json 快照；
        - 纯观测、非阻断：任何异常仅告警，不影响交付；overall 与六维 verdict 进 complete_task payload；
        - 必须排在 observability_center_sweep 之前（读上一周期终态文件），否则 OC 快照会看到
          本任务 pending，重演 O-111② pipeline.healthy 结构性恒 False。
        """
        logger.info("=" * 80)
        logger.info("【任务28】六维监督子系统 (supervisor_sweep)")
        logger.info("=" * 80)
        self.log_status("六维监督", "开始执行", 0)
        task_name = "supervisor_sweep"
        _cfg = self.config.get("supervisory_subsystem", {}) or {}
        _report_dir = str(_cfg.get("report_dir") or "deliverables/supervisory")
        _snapshot_rel = str(_cfg.get("snapshot_path") or "logs/supervisor_snapshot.json")
        rc = None
        overall = "UNKNOWN"
        verdicts: dict[str, str] = {}
        next_action = None
        try:
            import json as _json
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            _script = _root / "scripts" / "supervisor" / "build_supervisor_report.py"
            if _script.exists():
                _p = subprocess.run(
                    [
                        sys.executable, str(_script),
                        "--report-dir", str(_root / _report_dir),
                        "--snapshot-path", str(_root / _snapshot_rel),
                    ],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=180, cwd=str(_root), env=_env, check=False,
                )
                for _ln in [x for x in (_p.stdout or "").strip().splitlines() if x.strip()][-6:]:
                    logger.info(f"[supervisor] {_ln}")
                rc = _p.returncode
                if rc != 0:
                    logger.warning(
                        f"[supervisor] exit={rc} (非阻断) stderr={(_p.stderr or '')[-300:]}"
                    )
                # 回读快照，把六维 verdict 摘要写入 payload（供 OC/日志观测）
                _snap = _root / _snapshot_rel
                if _snap.is_file():
                    try:
                        _d = _json.loads(_snap.read_text(encoding="utf-8"))
                        overall = _d.get("overall", "UNKNOWN")
                        next_action = _d.get("next_action")
                        verdicts = {
                            k: (v or {}).get("verdict", "UNKNOWN")
                            for k, v in (_d.get("dimensions") or {}).items()
                        }
                    except Exception as _e:
                        logger.debug(f"[silent-except][supervisor] 快照解析失败(忽略): {_e!r}")
            else:
                logger.warning(f"[supervisor] 采集脚本缺失: {_script}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name, {"rc": rc, "overall": overall, "verdicts": verdicts, "next_action": next_action}
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("六维监督", f"完成(overall={overall})", 100)
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[supervisor] 异常(非阻断): {e!s}")
            self.log_status("六维监督", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_auto_action_sweep(self):
        """【闭环监督 2026-11-22】动作仲裁与执行：六维态势 + super_learning 建议 → 下一训练动作。

        - 每周期跑 ``scripts/supervisor/run_auto_action.py``，仲裁结果写
          models/auto_action_state.json + 追加 logs/auto_action_ledger.jsonl；
        - 生产默认 mode=apply，按白名单真实执行 validate_signal 或写指令（mode=shadow 仅记录），
          不直接触发训练、不改生产权重；
        - 阶段 3：每周期先验证上一周期执行并回灌熔断守卫（verify_state/verify_ledger）；
        - 非阻断：任何异常仅告警 return True；决策、执行、验证与熔断摘要进 complete_task payload；
        - 锚位：supervisor_sweep 之后、observability_center_sweep 之前（依赖本周期六维快照，
          且避免 OC 快照看到本任务 pending → O-111②）。
        """
        logger.info("=" * 80)
        logger.info("【任务29】闭环监督动作仲裁与执行 (auto_action_sweep)")
        logger.info("=" * 80)
        self.log_status("动作仲裁", "开始执行", 0)
        task_name = "auto_action_sweep"
        _cfg = self.config.get("closed_loop_auto_action", {}) or {}
        _mode = str(_cfg.get("mode") or "shadow")
        _state_rel = str(_cfg.get("state_path") or "models/auto_action_state.json")
        _ledger_rel = str(_cfg.get("ledger_path") or "logs/auto_action_ledger.jsonl")
        _verify_state_rel = str(
            _cfg.get("verify_state_path") or "models/auto_action_verify_state.json"
        )
        _verify_ledger_rel = str(
            _cfg.get("verify_ledger_path") or "logs/auto_action_verify_ledger.jsonl"
        )
        rc = None
        decision: dict = {}
        execution: dict = {}
        verify: dict = {}
        guard: dict = {}
        try:
            import json as _json
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            _script = _root / "scripts" / "supervisor" / "run_auto_action.py"
            if _script.exists():
                _p = subprocess.run(
                    [
                        sys.executable, str(_script),
                        "--mode", _mode,
                        "--state-path", str(_root / _state_rel),
                        "--ledger-path", str(_root / _ledger_rel),
                        "--verify-state-path", str(_root / _verify_state_rel),
                        "--verify-ledger-path", str(_root / _verify_ledger_rel),
                    ],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=120, cwd=str(_root), env=_env, check=False,
                )
                for _ln in [x for x in (_p.stdout or "").strip().splitlines() if x.strip()][-4:]:
                    logger.info(f"[auto_action] {_ln}")
                rc = _p.returncode
                if rc != 0:
                    logger.warning(
                        f"[auto_action] exit={rc} (非阻断) stderr={(_p.stderr or '')[-300:]}"
                    )
                # 回读最新决策，写入 payload（供 OC/日志观测）
                _st = _root / _state_rel
                if _st.is_file():
                    try:
                        _d = _json.loads(_st.read_text(encoding="utf-8"))
                        decision = _d.get("last_decision") or {}
                        execution = _d.get("last_execution") or {}
                        verify = _d.get("last_verify") or {}
                        guard = _d.get("guard") or {}
                    except Exception as _e:
                        logger.debug(f"[silent-except][auto_action] 状态回读失败(忽略): {_e!r}")
                if verify:
                    logger.info(
                        f"[auto_action] verify={verify.get('status')} "
                        f"action={verify.get('action')} detail={verify.get('detail')}"
                    )
                if guard.get("open_actions"):
                    logger.warning(
                        f"[auto_action] 熔断打开: {guard.get('open_actions')} | {guard.get('reason')}"
                    )
            else:
                logger.warning(f"[auto_action] 仲裁脚本缺失: {_script}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "rc": rc,
                            "mode": _mode,
                            "final_action": decision.get("final_action"),
                            "decision": decision.get("decision"),
                            "will_execute": decision.get("will_execute"),
                            "executed": execution.get("executed"),
                            "exec_result": execution.get("result"),
                            "verify_status": verify.get("status"),
                            "breaker_open": bool(guard.get("open_actions")),
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("动作仲裁", f"完成({decision.get('final_action', 'observe')})", 100)
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[auto_action] 异常(非阻断): {e!s}")
            self.log_status("动作仲裁", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_oc_decision_sweep(self):
        """【OC 可决策面·2026-10-19 客户授权接线】OC 决策 artifact + 假设池 + genome 回放。

        - config-gated(oc_decision.enabled, 代码默认 False) + 非阻断: 任何异常仅告警,
          不影响后续 send_report。
        - 产出**全部落 OC 自留地**: logs/oc_decisions/<date>.jsonl(决策台账) +
          models/observability_center_decisions.json(latest) + hypotheses.json(假设池,
          含影子赛道终态自动转化) + genomes.json(genome 元层回放评分池) + oc_bus.jsonl(广播)。
        - 硬边界(代码级): 绝不写 direction_cards/guidance 生产台账, 绝不改 gate_verdict /
          DEFAULT_MODEL_WEIGHTS / applied 权重 / pkl, 绝不触碰 OC_APPLY_ENABLED。
        - 锚位: send_report 之前; 若 signal_gate/horizon_drift 已插入则本任务更靠近
          send_report, 吃到本周期最新 sweep state。
        """
        logger.info("=" * 80)
        logger.info("【任务20】OC可决策面扫描·影子 (oc_decision_sweep)")
        logger.info("=" * 80)
        self.log_status("OC可决策面扫描", "开始执行", 0)
        task_name = "oc_decision_sweep"

        try:
            from src.core.observability import oc_decision as od
            from src.core.observability.oc_bus import OcBus
            from src.core.observability.oc_genome_replay import load_span_stream, replay_pool
            from src.core.observability.oc_shadow_to_hypothesis import run_shadow_to_hypothesis

            # ① 通道证据聚合(只读 4 条在跑通道; oc_decision 模块自派生仓库根)
            evidence = od.collect_channel_evidence()
            n_present = sum(
                1 for v in evidence.get("channels", {}).values() if isinstance(v, dict) and v.get("present")
            )

            # ② 方向卡候选(只读台账, 绝不写回)
            cards = od.collect_direction_card_candidates()

            # ②b 【2026-12-28】预测事实源证据（归档 + 校准 active）：OC 决策消费
            # 预测概率/技能判定，用于「是否承认无技能 / 维持校准回退」；不进入
            # channels（元层 genome 评分仍禁预测指标）。
            pred_ev = od.collect_prediction_evidence()
            if pred_ev.get("skill") == "NO_SKILL":
                logger.info(
                    "  [OC 决策] 预测证据: skill=NO_SKILL coverage=%s nll=%s"
                    " → 维持校准后的收缩分布",
                    pred_ev.get("coverage"),
                    pred_ev.get("nll"),
                )

            # ③ admission 离线对照(只读卡对象; L0 卡被 guidance_bridge:729 跳过 = fail-closed 设计,
            #    真实裁决由任务21 direction_admission_shadow 承担)
            judged = od.run_admission_offline(list(cards)) if cards else []
            n_judged = sum(1 for j in judged if j.get("admission") == "completed")

            # ④ OcDecision artifact 构造 + 落盘(OC 自留地) + 总线广播
            decisions = []
            if cards:
                judged_by_id = {
                    str(j.get("card_id")): j for j in judged if j.get("card_id")
                }
                for i, c in enumerate(cards):
                    decisions.append(
                        od.build_oc_decision(
                            decision_id=f"ocd-{od._today_str()}-{i:02d}",
                            knob=c.get("knob"),
                            direction=c.get("direction"),
                            channel_evidence=evidence,
                            card_candidate=c,
                            suggested_strength="L0_OBSERVE",
                            suggested_verdict="BELOW_GATE",
                            admission=judged_by_id.get(str(c.get("card_id"))),
                            rationale="主链 oc_decision_sweep: 卡为 L0/BELOW_GATE(诚实 fail-closed), OC 仅记录",
                            prediction_evidence=pred_ev,
                        )
                    )
            else:
                decisions.append(
                    od.build_oc_decision(
                        decision_id=f"ocd-{od._today_str()}-nodata",
                        knob=None,
                        direction=None,
                        channel_evidence=evidence,
                        rationale="主链 oc_decision_sweep: 当日无方向卡候选, 仅登记通道证据",
                        prediction_evidence=pred_ev,
                    )
                )
            wr = od.write_decision_artifacts(decisions)
            try:
                bus = OcBus(LOGS_DIR / "oc_bus.jsonl", mode="a")
                n_bus = od.emit_decisions_to_bus(bus, decisions)
                bus.flush()
            except Exception as _bus_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[SWALLOW] oc_bus 广播失败(不影响主链): {_bus_e}")
                n_bus = 0

            # ⑤ 缺口②: 影子赛道终态 → 假设池(幂等, fail-closed)
            s2h = run_shadow_to_hypothesis(flush=True)

            # ⑥ 缺口③: genome 元层回放(读现有池, fail-closed; 长期实战 history 接续)
            stream = load_span_stream()
            rp = (
                replay_pool(flush=True)
                if stream.get("present")
                else {"n_replayed": 0, "reason": stream.get("reason", "")}
            )

            # ⑦【M3 拓扑影子路由·2026-10-19 客户授权】genome 拓扑在真实路由器上执行:
            #    用本周期真实门状态(GateInputs: 通道 present + signal verdict + 置信度)
            #    对池中每条 genome 跑 DecisionRouter.route() —— **零生产行为**(路由结果
            #    仅写入该 genome 的 shadow_history[-1]["route"] 供拓扑维真实数据积累),
            #    绝不按路由结果执行任何动作(D12 评审由客户「做」授权通过, 但执行权仍守 L3)。
            n_routed = 0
            try:
                from datetime import datetime as _dtm

                from src.core.self_learn_loop.decision_router import DecisionRouter, GateInputs

                _gp = LOGS_DIR / "oc_decisions" / "genomes.json"
                if _gp.exists():
                    _pool = json.loads(_gp.read_text(encoding="utf-8"))
                    _gs = _pool.get("genomes") or []
                    _sgv = "BELOW_GATE"
                    try:
                        _sgp = MODELS_DIR / "signal_gate_state.json"
                        if _sgp.exists():
                            _sgv = str(json.loads(_sgp.read_text(encoding="utf-8")).get("verdict") or "BELOW_GATE")
                    except (OSError, ValueError, AttributeError) as _sgv_e:
                        logger.debug(f"[SWALLOW] signal verdict 读取失败(按 BELOW_GATE): {_sgv_e}")
                    _deps_ok = bool(n_present >= 3)  # OC 4 通道 ≥3 present 视为依赖健康
                    _conf = float(decisions[0].get("confidence") or 0.0) if decisions else 0.0
                    _gi = GateInputs(
                        dependency_ok=_deps_ok,
                        gate_verdict=_sgv,
                        confidence=_conf,
                        risk_level="low",
                    )
                    _router = DecisionRouter()
                    for _g in _gs:
                        try:
                            _ro = _router.route(_gi)
                            _hist = _g.get("shadow_history") or []
                            if _hist:
                                _hist[-1]["route"] = {
                                    "decision": _ro.decision,
                                    "code": _ro.code,
                                    "reason_codes": list(_ro.reason_codes or []),
                                    "clamped": _ro.clamped,
                                    "ts": _dtm.now().isoformat(),
                                }
                                _g["shadow_history"] = _hist
                                n_routed += 1
                        except Exception as _rg_e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.debug(f"[SWALLOW] genome {_g.get('genome_id')} 路由失败: {_rg_e}")
                    if n_routed:
                        from src.core.observability.oc_exploration import flush_genome_pool

                        flush_genome_pool(_gs)  # 不传 repo_root → oc_exploration 自派生生产根
                        logger.info(f"  [OC] M3 拓扑影子路由: {n_routed}/{len(_gs)} genome 真实路由已记录")
            except Exception as _m3_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [OC] M3 拓扑影子路由失败(非阻断): {_m3_e}")

            logger.info(
                f"✓ OC可决策面扫描完成(影子): channels_present={n_present}/4 "
                f"cards={len(cards)} admission_judged={n_judged} "
                f"artifacts={wr.get('ledger_written')} bus={n_bus} "
                f"s2h(seeds={s2h.get('seeds_present')},added={s2h.get('convert', {}).get('added')}) "
                f"replay={rp.get('n_replayed')}"
            )
            if not s2h.get("seeds_present"):
                logger.info(f"  [OC] 影子种子待生效: {s2h.get('reason', '')}")
            if not stream.get("present"):
                logger.warning(f"  [OC] span 流不可用(genome 回放跳过): {stream.get('reason', '')}")

            result = {
                "channels_present": n_present,
                "n_cards": len(cards),
                "n_admission_judged": n_judged,
                "ledger_written": wr.get("ledger_written"),
                "bus_emitted": n_bus,
                "s2h_added": s2h.get("convert", {}).get("added"),
                "s2h_seeds_present": s2h.get("seeds_present"),
                "n_replayed": rp.get("n_replayed"),
            }
            # ⑥ 学习写回双门自动巡检（2026-11-08 客户令「全部做完善」A1 接线）。
            # - run_oc_apply --provider file：门一真实（轻量只读）/ 门二 fail-closed，秒级；
            # - --apply 只能叠加 env 全局开关（OC_APPLY_ENABLED 默认开，=0 一键熔断 D5）；
            # - i.i.d. 稳态诚实结论=BELOW_GATE ⇒ 零写回；真漂移 EDGE 才入晋升台账
            #   （审计台账，不直接改生产）——提案台账的 DUAL_GATE_PENDING 由此获得
            #   真实双门判定链路，不再依赖人工 CLI 点火。
            # - 失败非阻断：巡检异常仅告警，不影响主链交付（本任务位于 send_report 之后）。
            import time as _t_ap

            _apply_t0 = _t_ap.monotonic()
            _apply_rc = None
            try:
                import scripts.run_oc_apply as _oc_apply_cli

                _apply_rc = _oc_apply_cli.main(["--apply", "--provider", "file"])
                logger.info(
                    "[oc_decision_sweep] 学习写回双门巡检完成 rc=%s（%.1fs；2=零写回违约红线）",
                    _apply_rc,
                    _t_ap.monotonic() - _apply_t0,
                )
            except Exception as _apply_e:  # 边界统一捕获：巡检失败不影响主链
                logger.warning(
                    "[oc_decision_sweep] 学习写回双门巡检失败(非阻断): %r (%.1fs)",
                    _apply_e,
                    _t_ap.monotonic() - _apply_t0,
                )
            result["apply_gate_rc"] = _apply_rc
            self.log_status("OC可决策面扫描", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"OC可决策面扫描异常(非阻断): {e}")
            self.log_status("OC可决策面扫描", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"OC可决策面扫描异常(非阻断): {e}")
            return False

    def task_direction_admission_shadow(self):
        """【M2 影子准入对照·2026-10-19 客户授权】方向卡 L0 影子裁决(空转根因纠正)。

        - config-gated(direction_admission_shadow.enabled, 代码默认 False) + 非阻断。
        - 根因(贯通审计 §2): direction_card 恒产 L0/BELOW_GATE → guidance_bridge:729 只认
          L1 → run_admission_for_cards 生产零调用 → logs/guidance/ 三台账从未创建。
          本任务对当日 **L0 卡**在**内存副本**上跑「假如是 L1」的影子裁决
          (walk-forward 配对回测 + admission_gate.adjudicate 置换/FDR 真门),
          让方向逻辑链路首次获得真实裁决数据。
        - 硬边界(代码级): 结果**只写** logs/oc_decisions/admission_shadow/<date>.jsonl
          (OC 自留地); **绝不**改卡对象/写回 direction_cards 台账/写 guidance 三台账/
          改 gate_verdict / 改权重 / 触碰 pkl。裁决是影子对照, 不是生产准入门。
        - 回测资源: df_raw=data/processed/pl5_processed.csv; feature_cols=
          models/enhanced_predictor_v10.pkl state["feature_cols"](171 列契约真源);
          任一缺失 → 显式跳过(诚实, 不编造裁决)。
        - baseline 口径: 缺省 DEFAULT_MODEL_WEIGHTS(与生产 bridge 同口径);
          config direction_admission_shadow.baseline="applied" 可切 applied 权重
          (models/applied_strategy_weights.json, 深审建议的口径修复预留通道)。
        """
        logger.info("=" * 80)
        logger.info("【任务21】方向卡准入影子对照 (direction_admission_shadow)")
        logger.info("=" * 80)
        self.log_status("方向卡准入影子", "开始执行", 0)
        task_name = "direction_admission_shadow"

        try:
            import json as _json
            import pickle
            import time as _time
            from datetime import datetime as _dt
            from types import SimpleNamespace

            import pandas as _pd

            from src.core.observability.oc_decision import (
                collect_direction_card_candidates,
            )

            cards = collect_direction_card_candidates()
            if not cards:
                logger.info("✓ 影子准入对照完成: 当日无方向卡候选(0 张, 非异常)")
                self.log_status("方向卡准入影子", "完成(无卡)", 100)
                if self.workflow_enabled and self.orchestrator:
                    try:
                        self.orchestrator.complete_task(task_name, {"n_cards": 0, "n_judged": 0})
                    except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
                return True

            cfg = self.config.get("direction_admission_shadow", {}) or {}
            test_window = int(cfg.get("test_window", 20))
            seed = int(cfg.get("seed", 12345))
            test_window = max(5, min(test_window, 60))  # 夹紧防呆
            # 【M2 完整版·晋升通道（2026-10-19 客户授权「做」）】影子裁决出 EDGE 且
            # edge_promote=true（默认 false）时，以 card_ledger.write_card **追加新行**
            # （新 card_id 后缀 -sp，strength=L1_SOFT_BIAS，note 注明影子来源）——
            # 原卡/原台账行零改写；晋升卡进入台账后由既有生产执行体自动消费：
            # apply_training_guidance(:3115 训练侧) / soft_bias_for_inference(:6384/:7154 推理侧)，
            # 二者自带 k5_training_enabled/护栏/白名单门——全链 fail-closed（无 EDGE 即零行为）。
            # 【2026-10-19 解除 i.i.d. 预设】EDGE 是否存在由影子数据 + 双门检验说话，
            # 本通道只保证管道就绪，不预设「EDGE 概率≈0/永不触发」类先验结论。
            edge_promote = cfg.get("edge_promote", False) is True
            # 【2026-10-19 实测成本护栏】backtest_paired_diffs 每卡触发 _fit_heldout_predictor
            # 全量重训练（R2 防泄漏设计, 不可缓存绕过）→ 单卡实测 1658s(~27.6min, n=100,
            # test_window=20, 当日 K1 卡)。5 卡全跑 ≈2.3h 必挤压 send_report 临近开奖窗口
            # ⇒ 预算护栏: max_cards(默认 1/周期, 逐周期累积) + time_budget_s(默认 2100s,
            # 容 1 卡完成 + 拦第 2 卡; 卡内不可中断, 第一卡必跑完)。
            # 影子对照=长期积累机制, 不求一周期全跑; 降级选项 test_window=10 省~50% 但
            # n=50 贴 N_MIN 下限。
            max_cards = max(1, int(cfg.get("max_cards", 1)))
            time_budget_s = max(60, int(cfg.get("time_budget_s", 900)))

            # —— 回测资源装载(任一缺失 → 显式跳过, 不编造) ——
            csv_path = MODELS_DIR.parent / "data" / "processed" / "pl5_processed.csv"
            pkl_path = MODELS_DIR / "enhanced_predictor_v10.pkl"
            if not csv_path.exists() or not pkl_path.exists():
                logger.warning(
                    f"[M2影子] 回测资源缺失(csv={csv_path.exists()}, pkl={pkl_path.exists()}), "
                    "影子对照跳过(诚实, 不编造裁决)"
                )
                self.log_status("方向卡准入影子", "完成(资源缺失跳过)", 100)
                if self.workflow_enabled and self.orchestrator:
                    try:
                        self.orchestrator.complete_task(
                            task_name, {"n_cards": len(cards), "n_judged": 0, "skipped": "resource_missing"}
                        )
                    except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
                return True
            df_raw = _pd.read_csv(csv_path)
            with open(pkl_path, "rb") as fh:
                # nosec B301 — 反序列化的 pkl 由本仓训练流程自产（models/*.pkl，
                # 仅取 feature_cols 做影子对照），**不接受任何外部/不可信输入**；
                # 且本分支为 [M2影子] 只读旁路，不写生产预测。故显式豁免并留痕。
                _state = pickle.load(fh)  # nosec B301
            feature_cols = list((_state.get("feature_cols") if isinstance(_state, dict) else None) or [])
            if not feature_cols:
                logger.warning("[M2影子] pkl 无 feature_cols, 影子对照跳过(诚实)")
                self.log_status("方向卡准入影子", "完成(特征缺失跳过)", 100)
                if self.workflow_enabled and self.orchestrator:
                    try:
                        self.orchestrator.complete_task(
                            task_name, {"n_cards": len(cards), "n_judged": 0, "skipped": "no_feature_cols"}
                        )
                    except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
                return True

            from src.core.self_learn_guidance.admission_gate import adjudicate as _gate_adjudicate
            from src.core.self_learn_guidance.constants import (
                DEFAULT_MODEL_WEIGHTS,
                N_PERM_RUN,
            )
            from src.core.strategy_evaluator import StrategyEvaluator

            baseline = str(cfg.get("baseline", "default"))
            # [2026-10-19 R5 口径诚实化] baseline=config 意图值；baseline_effective=
            # 实际生效口径。applied 文件缺失/解析失败回退 default 时两者分离，
            # 台账双记录——否则影子 EDGE 的 R5 口径判据会失真（治本今日检测器盲点）。
            baseline_effective = baseline
            base_weights = dict(DEFAULT_MODEL_WEIGHTS)
            if baseline == "applied":
                _applied_path = MODELS_DIR / "applied_strategy_weights.json"
                if not _applied_path.exists():
                    logger.warning(
                        "[M2影子] baseline=applied 但权重文件缺失, 回退 default "
                        "(台账 baseline_effective=default)"
                    )
                    baseline_effective = "default"
                else:
                    try:
                        _ap = _json.loads(_applied_path.read_text(encoding="utf-8"))
                        _w = _ap.get("weights") or _ap
                        if isinstance(_w, dict) and _w:
                            base_weights = {k: float(v) for k, v in _w.items() if isinstance(v, (int, float))}
                            logger.info(f"[M2影子] baseline=applied({len(base_weights)} 键, 口径修复通道)")
                        else:
                            logger.warning("[M2影子] applied 权重文件空/无权重键, 回退 default")
                            baseline_effective = "default"
                    except Exception as _aw_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"[M2影子] applied 权重读取失败, 回退 default: {_aw_e}")
                        baseline_effective = "default"

            evaluator = StrategyEvaluator()  # 重构造(预测器+采集器+特征工程), 影子一次性
            ledger_dir = LOGS_DIR / "oc_decisions" / "admission_shadow"
            ledger_dir.mkdir(parents=True, exist_ok=True)
            ledger_path = ledger_dir / f"{_dt.now().strftime('%Y%m%d')}.jsonl"

            n_judged = 0
            n_failed = 0
            n_skipped_budget = 0
            n_promoted = 0  # [F821 修复 2026-10-19] 晋升通道计数器缺失初始化(首跑必 NameError)
            _t_task = _time.monotonic()
            _cards_to_run = cards[:max_cards]
            with ledger_path.open("a", encoding="utf-8") as fh:
                for c in _cards_to_run:
                    # 时间预算护栏：达限即停（影子=长期积累，已完成卡已落台账）
                    if _time.monotonic() - _t_task > time_budget_s:
                        n_skipped_budget = len(_cards_to_run) - n_judged - n_failed
                        logger.warning(
                            f"[M2影子] 时间预算 {time_budget_s}s 已达, 提前停止 "
                            f"(judged={n_judged}, 预算内未跑={n_skipped_budget}; "
                            "影子对照逐周期累积)"
                        )
                        break
                    try:
                        # 内存副本包装(绝不改原卡): collect 返回 dict → SimpleNamespace
                        ns = SimpleNamespace(
                            knob=c.get("knob"),
                            direction=c.get("direction") or {},
                            strength="L1_SOFT_BIAS",  # 影子语义: 假如是 L1(仅内存副本)
                            card_id=c.get("card_id"),
                        )
                        cand = StrategyEvaluator.card_to_strategy(ns)
                        # ── 【F1·2026-10-20 fail-closed 哨兵】回退污染检测 ──
                        # 复位预测器契约失败标记；回测后若被置位或命中 fallback 段，说明
                        # 配对差来自 HIGH-4 均匀分布回退(非真实推理) ⇒ 本条裁决无效。
                        # 无效裁决写 backtest_status="invalid"，**不计入** R1 门控语料，
                        # 也不得晋升——防止"无数据"被读成"无信号"(2026-10-20 首跑实测教训)。
                        try:
                            evaluator.predictor.contract_failure = False
                        except Exception as _cf_e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.debug(f"[SWALLOW] 复位 contract_failure 失败: {_cf_e}")
                        paired = evaluator.backtest_paired_diffs(
                            cand["model_weights"], base_weights, df_raw, feature_cols, test_window
                        )
                        _fb_hits = int(getattr(evaluator, "last_backtest_fallback_hits", 0) or 0)
                        _cf = bool(getattr(evaluator.predictor, "contract_failure", False))
                        # ── 【O-101·2026-10-21 fail-closed 哨兵】影子臂退化(≡基线)检测 ──
                        # card_to_strategy 恒以 DEFAULT_MODEL_WEIGHTS 为基底叠加 direction 偏置。
                        # 若卡 direction 不含 model_weights/weights 键（实测 2026-10-21 当日 5 张
                        # L0 卡全为此形态：direction 只有 category/summary/readings 语义字段），
                        # 则偏置为空 ⇒ 影子臂与基线逐键相同 ⇒ 配对差**结构性恒 0** ⇒ p_perm=1.0
                        # ⇒ 永远 BELOW_GATE。这种"无差异"必须与"无信号"区分：记 invalid
                        # （不计入 R1、不晋升）并留痕，防止伪语料把 R1 攒成"看起来在积累"。
                        _deg_gap = 0.0
                        _degenerate = True
                        try:
                            _cmw = cand.get("model_weights") if isinstance(cand, dict) else None
                            if isinstance(_cmw, dict) and isinstance(base_weights, dict):
                                _keys = set(_cmw) | set(base_weights)
                                _deg_gap = max(
                                    (
                                        abs(float(_cmw.get(k, 0.0)) - float(base_weights.get(k, 0.0)))
                                        for k in _keys
                                    ),
                                    default=0.0,
                                )
                                _degenerate = _deg_gap < 1e-12
                        except Exception as _dg_e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[M2影子] 退化检测异常(按非退化处置): {_dg_e}")
                            _degenerate = False
                        if _degenerate:
                            logger.warning(
                                f"[M2影子] 卡 {c.get('card_id')} 影子臂≡基线 "
                                f"(max|Δw|={_deg_gap:.3e}, knob={c.get('knob')}, "
                                f"direction_keys={sorted((c.get('direction') or {}).keys())}) "
                                "⇒ 配对差恒 0 无信息量 ⇒ 标记 invalid, 不计入 R1"
                            )
                        _invalid = _fb_hits > 0 or _cf or _degenerate
                        backtest = {
                            "paired_diffs": [float(x) for x in (paired or [])],
                            "n_perm": N_PERM_RUN,
                            "seed": seed,
                            "n": len(paired or []),
                        }
                        if _invalid:
                            _why = []
                            if _fb_hits > 0:
                                _why.append(f"fallback_hits={_fb_hits}")
                            if _cf:
                                _why.append("contract_failure=True")
                            if _degenerate:
                                _why.append(f"degenerate_shadow(max|Δw|={_deg_gap:.1e})")
                            _log_invalid = (
                                logger.warning
                                if _shadow_invalid_is_degenerate_only(_fb_hits, _cf, _degenerate)
                                else logger.error
                            )
                            _log_invalid(
                                f"[M2影子] 卡 {c.get('card_id')} 裁决无效({'; '.join(_why) or 'unknown'}): "
                                "⇒ 本条裁决标记 invalid, 不计入门控语料"
                            )
                            verdict, ev = "INVALID_BACKTEST", {}
                        else:
                            verdict, ev = _gate_adjudicate(backtest)
                        fh.write(
                            _json.dumps(
                                {
                                    "schema_version": "oc.m2_admission_shadow/1.0",
                                    "ts": _dt.now().isoformat(),
                                    "card_id": c.get("card_id"),
                                    "knob": c.get("knob"),
                                    "shadow": True,
                                    "shadow_note": "L0 卡内存副本影子裁决; 绝非生产准入门",
                                    "baseline": baseline,
                                    "baseline_effective": baseline_effective,
                                    "n_paired": backtest["n"],
                                    "backtest_status": "invalid" if _invalid else "ok",
                                    "n_fallback": _fb_hits,
                                    "shadow_arm_degenerate": _degenerate,
                                    "gate_verdict_shadow": verdict,
                                    "paired_diff": ev.get("paired_diff") if isinstance(ev, dict) else None,
                                    "p_perm": ev.get("p_perm") if isinstance(ev, dict) else None,
                                    "fdr_q": ev.get("fdr_q") if isinstance(ev, dict) else None,
                                },
                                ensure_ascii=False,
                                default=str,
                            )
                            + "\n"
                        )
                        if _invalid:
                            n_failed += 1
                        else:
                            n_judged += 1
                        # 【M2 完整版·晋升通道】影子 EDGE + edge_promote=true → 追加晋升新行
                        if (
                            verdict in {"EDGE_DETECTED", "EDGE"}
                            and edge_promote
                            and isinstance(ev, dict)
                            and ev.get("fdr_q") is not None
                        ):
                            try:
                                from src.core.self_learn_guidance.card_ledger import write_card

                                _sp = dict(c)
                                _sp["card_id"] = f"{c.get('card_id')}-sp"
                                _sp["strength"] = "L1_SOFT_BIAS"
                                _sp["gate_verdict"] = "EDGE_DETECTED"
                                _sp["note"] = (
                                    f"shadow-promoted from {c.get('card_id')} "
                                    f"(p_perm={ev.get('p_perm')}, fdr_q={ev.get('fdr_q')}, "
                                    "M2 完整版晋升通道, 原卡零改写)"
                                )
                                write_card(_sp)
                                n_promoted += 1
                                logger.warning(
                                    f"[M2影子] 影子 EDGE 晋升: {_sp['card_id']} "
                                    f"(fdr_q={ev.get('fdr_q')}) → direction_cards 台账新行, "
                                    "下周期由 apply_training_guidance/soft_bias 消费"
                                )
                            except Exception as _sp_e:  # 边界统一捕获异常并记录（含异常对象）
                                logger.warning(f"[M2影子] 晋升写卡失败(非阻断): {_sp_e}")
                    except Exception as card_e:  # 边界统一捕获异常并记录（含异常对象）
                        n_failed += 1
                        logger.warning(f"[M2影子] 卡 {c.get('card_id')} 影子裁决失败(继续下一张): {card_e}")
            logger.info(
                f"✓ 影子准入对照完成: cards_total={len(cards)} attempted={len(_cards_to_run)} "
                f"judged={n_judged} failed={n_failed} promoted={n_promoted} "
                f"budget_skipped={n_skipped_budget} "
                f"baseline={baseline} test_window={test_window} → {ledger_path.name}"
            )
            if n_judged == 0 and n_failed == 0 and n_skipped_budget == 0:
                logger.info("  [M2影子] 全部卡回测样本不足(adjudicate 强制 BELOW_GATE), 属诚实结果")

            result = {
                "n_cards": len(cards),
                "n_attempted": len(_cards_to_run),
                "n_judged": n_judged,
                "n_failed": n_failed,
                "n_promoted": n_promoted,
                "n_budget_skipped": n_skipped_budget,
            }
            self.log_status("方向卡准入影子", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"方向卡准入影子对照异常(非阻断): {e}")
            self.log_status("方向卡准入影子", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"方向卡准入影子对照异常(非阻断): {e}")
            return False

    def task_reconcile_archive(self):
        """【新增】预测对账归档：把已保存但未对账的预测按真实开奖回填命中率。
        次日 data_fetch 之后运行(此时新一期开奖已拉入 pl5_processed.csv)。
        对账完成后自动生成复盘结论(build_audit)，保证"每期复盘"真正闭环。
        防御式：任何异常都不影响主链其它任务。"""
        logger.info("=" * 80)
        logger.info("【任务1b】预测对账归档")
        logger.info("=" * 80)
        # 【2026-08-27 修复】补齐 workflow 任务标记：否则每周期/重启都重跑，
        # workflow_state.json 永远 pending(不变量失真，不阻断)。
        if self.workflow_enabled and self.orchestrator:
            try:
                self.orchestrator.start_task("reconcile_archive")
            except Exception as _rt_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[SWALLOW] workflow start_task(reconcile_archive) 失败(不影响主链): {_rt_e}")
        try:
            import sys
            from pathlib import Path

            ROOT = Path(__file__).resolve().parent.parent.parent
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from scripts.prediction_archive import build_audit, reconcile_all, should_fail_reconcile
            from src.core.config import PROCESSED_DATA_DIR

            csv = PROCESSED_DATA_DIR / "pl5_processed.csv"
            # 【2026-12-06 客户令】断号校验的"最新预测期"：取日循环最近产出的
            # final/pre_sale 预测目标期号（next_period）中最大者。取不到则传 None
            # （reconcile_all 会注明"跳过断号校验"，不静默）。
            _latest_pred = None
            for _fn in ("final_prediction.json", "pre_sale_prediction.json"):
                try:
                    _fp = LOGS_DIR / _fn
                    if not _fp.exists():
                        continue
                    _np = json.loads(_fp.read_text(encoding="utf-8")).get("next_period")
                    if _np is not None:
                        _np_i = int(_np)
                        _latest_pred = _np_i if _latest_pred is None else max(_latest_pred, _np_i)
                except Exception as _np_e:
                    logger.warning(f"  [对账归档] 读取 {_fn} 的 next_period 失败: {_np_e}")
            summary = reconcile_all(str(csv), latest_prediction_period=_latest_pred)
            logger.info(
                "  [对账归档] 完成: reconciled=%s pending=%s total=%s gap_ok=%s",
                summary.get("reconciled"), summary.get("pending"),
                summary.get("total"), summary.get("gap_ok"),
            )

            # 【2026-12-28 评估误差→训练直接反馈】对账后立即用归档（唯一预测事实源）
            # 重新拟合校准层 λ/T，落盘 models/calibration/active.json；预测任务读取。
            # 无技能时登记 NO_SKILL 并强制 λ 下限（生产输出校准后的收缩分布）。
            # 失败仅告警，不影响对账主链。
            try:
                import json as _cal_json

                from src.core.models import calibration_layer as _cal

                _cal_arch_path = ROOT / "data" / "archive" / "prediction_archive.json"
                if _cal_arch_path.exists():
                    _cal_arch = _cal_json.loads(
                        _cal_arch_path.read_text(encoding="utf-8")
                    )
                    _cal_payload = _cal.fit_and_save_from_archive(_cal_arch, online=True)
                    logger.info(
                        "  [校准层] skill=%s n=%s λ=%s T=%s (active.json 已更新)",
                        _cal_payload.get("skill"),
                        _cal_payload.get("n_observations"),
                        _cal_payload.get("lambda"),
                        _cal_payload.get("temperature"),
                    )
            except Exception as _cal_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [校准层] 拟合/落盘失败(不影响对账主链): {_cal_e}")
            # 【2027-01-01 客户策略·和尾模型训练】对账后（新开奖已入库）用最新开奖数据
            # 重拟合和尾分布模型并落盘 models/sum_tail/model.json，供预测任务推理时约束
            # 逐位候选。失败仅告警，不影响对账主链。
            try:
                from src.core.adaptive.sum_tail_constraint import fit_and_save_from_csv as _st_fit

                _st_model = _st_fit(csv)
                if isinstance(_st_model, dict):
                    _st_oos = _st_model.get("oos") or {}
                    logger.info(
                        "  [和尾约束模型] skill=%s edge=%s n=%s oos_nll=%s delta=%s (model.json 已更新)",
                        _st_model.get("skill"),
                        _st_model.get("edge_detected"),
                        _st_model.get("n_periods"),
                        _st_oos.get("nll_model"),
                        _st_oos.get("delta_nll"),
                    )
                else:
                    logger.warning("  [和尾约束模型] 数据缺失，未生成模型")
            except (ImportError, ValueError, TypeError, KeyError, OSError) as _st_fit_e:
                logger.warning(f"  [和尾约束模型] 训练/落盘失败(不影响对账主链): {_st_fit_e}")
            _stab_sum = (summary.get("stability") or {}).get("summary") or {}
            if _stab_sum.get("alert_count"):
                logger.warning(
                    "  [稳定性审计] alerts=%s top8_repeat=%s constant_models=%s",
                    _stab_sum.get("alert_count"),
                    _stab_sum.get("top8_repeat_positions"),
                    _stab_sum.get("constant_model_rankings"),
                )

            # 【经验回放】把真实对账结果回填到经验回放库（按 target_period JOIN，去重避免重复计数）
            try:
                import json as _json

                from src.core.learning.experience_replay import (
                    record_prediction,
                    record_prediction_outcome,
                )
                _arch_path = ROOT / "data" / "archive" / "prediction_archive.json"
                if _arch_path.exists():
                    _arch = _json.loads(_arch_path.read_text(encoding="utf-8"))
                    # 【F1 候选-命中同源】预读台账已有预测快照的期号集合，
                    # 供下方"无快照期用 archive 权威候选补快照"判断（避免循环内反复读 jsonl）。
                    _snap_tps: set[int] = set()
                    try:
                        _rp_path = ROOT / "logs" / "experience_replay" / "prediction_records.jsonl"
                        if _rp_path.exists():
                            for _ln in _rp_path.read_text(encoding="utf-8").splitlines():
                                try:
                                    _rj = _json.loads(_ln)
                                except Exception as _je:
                                    # [B-02 静默except加固] 控制流零变更：仍跳过该行，仅补留痕。
                                    # prediction_records.jsonl 是经验回放台账，脏行意味着
                                    # 该期快照永久缺失且无人知晓（直接削弱 F2-2 覆盖率统计），必须可见。
                                    logger.warning(
                                        "[task_reconcile_archive] 回放台账行解析失败(跳过): %r", _je
                                    )
                                    continue
                                if _rj.get("kind") == "prediction" and _rj.get("target_period") is not None:
                                    _snap_tps.add(int(_rj["target_period"]))
                    except Exception as _st:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"[F1] 预读快照期号失败(则将全部补写): {_st}")
                    for _key, _rec in _arch.items():
                        if not (_rec.get("reconciled") and _rec.get("hits") and _rec.get("actual")):
                            continue
                        _per = _rec.get("period")
                        if _per is None:
                            continue
                        _actual = [_rec["actual"].get(p) for p in ("wan", "qian", "bai", "shi", "ge")]
                        _hr = {
                            p: {
                                "top8_hit": bool(_rec["hits"][p]["top8"]),
                                "top5_hit": bool(_rec["hits"][p]["top5"]),
                                "top3_hit": bool(_rec["hits"][p]["top3"]),
                            }
                            for p in ("wan", "qian", "bai", "shi", "ge")
                        }
                        # ── 影子赛道·Outcome 接线（默认 OFF；未启用任何 site 不生效）──
                        # 开奖后把「前四位全中 Top-5」命中回填到各活跃影子赛道，驱动裁决。
                        # 复用经验回放同一份 _hr（已含每位置 top5_hit），无需额外 Top-K 列表。
                        try:
                            from src.core.analysis import shadow_track_adapters as _sta
                            _shadow_hit = all(
                                _hr[p]["top5_hit"] for p in ("wan", "qian", "bai", "shi")
                            )
                            for _sid in ("direction_arbiter_d2", "regime_exploiter_d5",
                                         "signal_gate", "experiment_runner"):
                                if _sta.is_shadow_enabled(_sid):
                                    _sta.shadow_record_outcome_hit(
                                        _sid, _shadow_hit, period=int(_per)
                                    )
                        except Exception as _se:  # 边界统一捕获异常并记录（含异常对象）
                            logger.debug(f"[shadow] outcome 回填跳过(非阻断): {_se}")
                        # 【F1 候选-命中同源】台账无快照的期，用 archive（权威命中源）候选补写
                        # 预测快照，使行内 per_strategy_topk/per_model_topk 与 hit_results 同一来源，
                        # 消除"冻结候选算不出账上命中"的历史错位。仅补无快照期，防 append 双计。
                        try:
                            if int(_per) not in _snap_tps:
                                _apreds = _rec.get("predictions") or {}
                                _ens_f1 = {
                                    p: ((_apreds.get(p) or {}).get("top_k") or [])
                                    for p in ("wan", "qian", "bai", "shi", "ge")
                                }
                                _pmod_f1 = {
                                    p: ((_apreds.get(p) or {}).get("model_top_k") or {})
                                    for p in ("wan", "qian", "bai", "shi", "ge")
                                }
                                _pc_f1 = None
                                try:
                                    # 【口径修复 2026-09-20】优先 fused_probs（未归一
                                    # top-8 真实概率和）；probabilities 为 top-8 重归一化
                                    # （和恒≈1）作分数退化无区分度。
                                    _sums_f1 = []
                                    for p in ("wan", "qian", "bai", "shi", "ge"):
                                        _fp_f1 = (_apreds.get(p) or {}).get("fused_probs") or []
                                        if len(_fp_f1) >= 10:
                                            _sums_f1.append(
                                                sum(sorted(_fp_f1, reverse=True)[:8])
                                            )
                                        elif (_apreds.get(p) or {}).get("probabilities"):
                                            _sums_f1.append(
                                                sum((_apreds.get(p) or {}).get("probabilities"))
                                            )
                                    if len(_sums_f1) == 5:
                                        _pc_f1 = {
                                            "mean8": round(sum(_sums_f1) / 5, 6),
                                            "min8": round(min(_sums_f1), 6),
                                            "prod8": round(
                                                _sums_f1[0] * _sums_f1[1] * _sums_f1[2]
                                                * _sums_f1[3] * _sums_f1[4], 6
                                            ),
                                        }
                                except Exception as _pce:
                                    # [B-02 静默except加固] 控制流零变更：仍置 _pc_f1=None（不写一致性字段），仅补留痕。
                                    # 该字段是 F4 契约的读数之一，计算失败却不留痕会让
                                    #「字段缺失」与「一致性达标」在下游无法区分。
                                    logger.warning(
                                        "[task_reconcile_archive] 期 %s 一致性字段计算失败(不写 _pc_f1): %r",
                                        _per, _pce,
                                    )
                                    _pc_f1 = None
                                record_prediction(
                                    run_id=f"backfill-{_per}",
                                    cycle=(
                                        str(_rec.get("reconciled_at", ""))[:10]
                                        or now_utc8().strftime("%Y-%m-%d")
                                    ),
                                    target_period=int(_per),
                                    used_features={"source": "archive_reconcile"},
                                    per_strategy_topk={"ensemble": _ens_f1},
                                    per_model_topk=_pmod_f1,
                                    period_confidence=_pc_f1,
                                    extra={"candidate_source": "archive_reconcile"},
                                )
                                _snap_tps.add(int(_per))
                        except Exception as _f1e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[F1] 补快照失败(不影响 outcome 回填): {_f1e}")
                        record_prediction_outcome(
                            target_period=int(_per),
                            actual_outcome=_actual,
                            hit_results=_hr,
                            run_id=f"recon-{_per}",
                            cycle=now_utc8().strftime("%Y-%m-%d"),
                        )
                        # 【2027-01-01 客户策略·和尾约束回封】开奖后把本期和尾命中
                        # （top1/top3/top5 + 实际和尾）回填自学习台账，供智能自学习归因。
                        # 按 target_period 去重；无预测记录/失败均不阻断主链。
                        try:
                            from src.core.learning.counterfactual_ledger import (
                                record_sum_tail_outcome,
                            )

                            record_sum_tail_outcome(
                                target_period=int(_per), actual_digits=_actual
                            )
                        except (ImportError, ValueError, TypeError, KeyError, OSError) as _st_out_e:
                            logger.debug(f"[和尾约束] outcome 回填跳过(非阻断): {_st_out_e}")
            except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[replay] 对账回填跳过(不影响主链): {_re}")
            # 【修复 2026-08-19】build_audit 此前从未接入日循环 → 复盘结论停更一个月。
            # 对账有新回填时自动刷新 audit_report，保证客户"每期复盘"产出持续更新。
            if summary.get("reconciled", 0) > 0:
                try:
                    rep = build_audit()
                    logger.info(
                        f"  [复盘结论] 已更新 audit_report: n={rep.get('n_reconciled')} "
                        f"best={rep.get('best_position')} worst={rep.get('worst_position')}"
                    )
                except Exception as _ba:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"  [复盘结论] 生成失败(不影响主链): {_ba}")
            # 【F2-2 覆盖率舱门】对账回填完成后、complete_task 前执行一次（纯读控制面，
            # 不阻断主链；fail-closed 仅关闭学习/调权消费，由 merit_ledger 读取 gate）。
            try:
                from src.core.learning.replay_gate import replay_gate
                _gate = replay_gate(run_logger=logger)
                logger.info(
                    f"  [F2-2 replay_gate] verdict={_gate.get('verdict')} "
                    f"coverage={_gate.get('coverage')} missing={_gate.get('missing')}"
                )
            except Exception as _rg:
                logger.warning(f"  [F2-2 replay_gate] 执行失败(不影响主链): {_rg}")
            # 【2026-12-10 客户令升级】断号闸门：尾部断号 **或新增内部断号** 均 FAIL。
            # 已知历史空洞在 _KNOWN_ARCHIVE_HOLES 基线内（10 个全部存在于原始历史、
            # 属真实永久丢失），不阻断；新增空洞不得只 WARNING 静默。
            if should_fail_reconcile(summary):
                _new_internal = summary.get("new_internal_gaps") or []
                if _new_internal:
                    _gap_msg = f"归档新增内部断号: {_new_internal[:20]}"
                else:
                    _gap_msg = f"归档断号: {summary.get('gap', {}).get('reason', 'unknown')}"
                logger.error(
                    f"  [对账归档] {_gap_msg} (missing={summary.get('gaps', [])[:20]}, "
                    f"new_internal={_new_internal[:20]})"
                )
                raise RuntimeError(_gap_msg)
            # 【P2-2·2026-12-12】对账后自动重拟合校准矩阵。此前仅 CLI 手动入口，
            # 日循环无人调用 ⇒ 矩阵 46.6 天未更新、被 14 天 TTL 拒绝消费。
            # 放在对账完成之后：此时归档已含最新 actual，样本无未来数据；
            # 失败仅告警，不影响对账主链。
            try:
                from src.core.models.calibration_matrix import refit_default

                _cal = refit_default()
                if _cal.get("ok"):
                    logger.info(f"  [对账归档] 校准矩阵已重拟合: {_cal.get('meta')}")
                else:
                    logger.warning(f"  [对账归档] 校准矩阵重拟合未落盘: {_cal.get('reason')}")
            except Exception as _cal_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [对账归档] 校准矩阵重拟合失败(不影响主链): {_cal_e}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task("reconcile_archive")
                except Exception as _rc_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task(reconcile_archive) 失败(不影响主链): {_rc_e}")
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"  [对账归档] 失败(不影响主链): {e}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.fail_task("reconcile_archive", str(e))
                except Exception as _rf_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow fail_task(reconcile_archive) 失败(不影响主链): {_rf_e}")
            return False

    def _record_send_failure(self, start_time: datetime, error_msg: str, detail: str):
        """记录发送失败信息"""
        self.log_status("发送报告", f"失败: {detail}", 0)
        structured_logger.log_operation_failure(
            StructuredLogger.OPERATION_EMAIL_SEND,
            PL5BaseError(error_msg, original_error=Exception(detail)),
            (now_utc8() - start_time).total_seconds() * 1000,
        )
        self.history_manager.add_task_record(
            "send_report", "FAILED", start_time, now_utc8(), error_msg
        )

    def _get_task_handler(self, task_name: str):
        """根据任务名从 task_map 动态获取处理器方法（用于 run_full_pipeline）"""
        if hasattr(self, "task_map") and task_name in self.task_map:
            return self.task_map[task_name][1]
        return None

    # ------------------------------------------------------------------
    #  特征实验 OOS 增益门裁定咨询（频谱候选 + 去相关增强的受控落地）
    # ------------------------------------------------------------------
    def _consult_feature_experiment_verdict(self) -> None:
        """读取最新特征实验裁定，按门控决定是否允许增强进入生产。

        门控逻辑（与 validate_feature_experiments.py 一致，2026-08-22 分层）：
          - cyclic/both（预测假设）→ 增益门: stable_gain >= +0.01 且 至少 1 位置 BH-q < 0.05
          - decorrelate（稳定性）→ 稳定性门: 生产掩码条件数下降 >= 2x 且剪枝有效 且 OOS 增益无损
          - auto_apply 默认 False：本咨询不改生产开关；生产真值以 config 为准
            （decorrelate_enabled / cyclic_enabled），逐变体同时呈现「生产中/候选」与裁定。
          - 仅当 auto_apply=True 且裁定通过，才把对应增强标记进 feature_experiments 配置
        """
        import glob as _glob
        import json as _json  # FIX 2026-08-06: 本函数原缺此导入(唯一的 `import json as _json`

        # 位于 task_feedback_learning 的局部作用域)，导致 2444 行恒抛 NameError -> 被
        # except 吞成 WARNING -> 裁定咨询自实现以来从未真正生效。与 decorrelate 掩码
        # "异常逃逸致功能静默失效" 属同型缺陷。
        fe_cfg = self.config.get("feature_experiments", {}) if isinstance(self.config, dict) else {}
        auto_apply = bool(fe_cfg.get("auto_apply", False))
        candidates = _glob.glob(
            str(self.base_dir / "results" / "feature_experiment_verdict_*.json")
        )
        if not candidates:
            logger.info("[feature_experiment] 未找到裁定文件, 跳过(保持默认关闭)")
            return
        latest = max(candidates, key=lambda p: Path(p).stat().st_mtime)
        try:
            verdict_doc = _json.loads(Path(latest).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:  # 读失败/JSON 损坏 → 放弃本次裁定
            logger.warning(f"[feature_experiment] 裁定文件读取失败 {latest}: {e}")
            return
        verdict = verdict_doc.get("verdict", {}) or {}
        per = verdict_doc.get("per_variant", {}) or {}

        def _fmt(v, spec: str) -> str:
            """None/非数值安全的数字格式化。

            FIX 2026-08-06: 原代码直接 `pv.get('stable_gain'):+.4f`，一旦裁定文件缺字段
            或写入 null，会抛 TypeError 并逃逸出本函数(与 decorrelate `_mask_report`
            的 `:.2e` None 格式化故障同型)。裁定咨询是纯咨询路径，绝不应因排版失败。
            """
            try:
                if v is None:
                    return "n/a"
                return format(float(v), spec)
            except (TypeError, ValueError) as _fe:
                # [B-02 静默except加固] 控制流零变更：仍返回 str(v)（排版失败不逃逸），仅补留痕。
                # 纯咨询/报告路径的输入不可靠属常态（见 L4192 注释），用 debug 避免逐字段刷屏。
                logger.debug(
                    "[auto_scheduler:L4268 _consult_feature_experiment_verdict] 值 %r 按 %r 格式化失败(回退 str): %r", v, spec, _fe
                )
                return str(v)

        logger.info(f"[feature_experiment] 裁定来源: {Path(latest).name}")
        # 生产真值开关以 config 为准（2026-08-22 修复：消除"裁定不通过"与
        # "config 已启用"并存的误导日志——裁定只描述候选实验状态, 生产开关
        # 由 config 决定, 二者必须分开呈现, 不得再输出"保持关闭/特征不变"。）
        prod_enabled = {
            "cyclic": bool(fe_cfg.get("cyclic_enabled", False)),
            "decorrelate": bool(fe_cfg.get("decorrelate_enabled", False)),
            "both": bool(
                fe_cfg.get("cyclic_enabled", False) and fe_cfg.get("decorrelate_enabled", False)
            ),
        }
        for vname in ("cyclic", "decorrelate", "both"):
            passed = bool(verdict.get(vname, False))
            pv = per.get(vname, {}) or {}
            gate = pv.get("gate") or ("stability" if vname == "decorrelate" else "accuracy")
            prod_txt = "✅生产中" if prod_enabled[vname] else "候选(未启用)"
            verdict_txt = "通过" if passed else "不通过"
            logger.info(
                f"[feature_experiment]   {vname:12s} {prod_txt} | "
                f"裁定[{gate}]: {verdict_txt} | "
                f"stable_gain={_fmt(pv.get('stable_gain'), '+.4f')} "
                f"minBHq={_fmt(pv.get('min_bh_q'), '.4f')} "
                f"sig_pos={pv.get('n_sig_positions')}"
            )
        if auto_apply:
            enabled = [v for v in ("cyclic", "decorrelate", "both") if verdict.get(v)]
            if enabled:
                logger.warning(
                    f"[feature_experiment] auto_apply=True 且裁定通过: {enabled} "
                    f"-> 已允许进入生产特征集(由特征选择阶段消费)"
                )
            else:
                logger.info("[feature_experiment] auto_apply=True 但无变体通过门控, 保持默认关闭")
        else:
            logger.info(
                f"[feature_experiment] auto_apply=False(默认): 本咨询不改生产开关; "
                f"生产开关以 config 为准(decorrelate_enabled={prod_enabled['decorrelate']}, "
                f"cyclic_enabled={prod_enabled['cyclic']})"
            )

    # ------------------------------------------------------------------
    #  【任务30 · 2027-01-02 立项】和尾形态学链（专有模型 · 辅助信号）
    # ------------------------------------------------------------------
    def task_hewei_chain(self) -> bool:
        """【任务30】和尾形态学链：形态学统计 + 向前滚动对照回测，只产辅助信号。

        规格来源：``SPEC_v1.0.md``（和尾形态学量化分析引擎，客户规格，逐条实现不放宽）。
        客户硬约束（本任务必须守住）：
        - **独立阶段 · 辅助信号**：只写 ``results/hewei_chain/``，
          **不改主预测概率、不改核心推理逻辑、不改 models/*.json**；
        - **默认关闭**：``config/hewei_chain.yaml`` 的 ``enabled=false``；
          且 ``params_frozen=false`` 时引擎拒绝进入冻结验证段（SPEC §7 步骤0 复述确认）；
        - **fail-open**：任何异常仅告警并 ``return True``，不影响主预测与主链后续任务；
        - **不改任务链语义**：本任务是叶子节点（依赖 send_report），交付之后才执行。
        """
        logger.info("=" * 80)
        logger.info("【任务30】和尾形态学链（辅助信号 · 只读 · fail-open）")
        logger.info("=" * 80)
        self.log_status("和尾形态学链", "开始执行", 0)
        task_name = "hewei_chain"
        # 收窄异常类型（不新增宽泛 except）：本模块只做文件读写、统计与 JSON 落盘。
        fail_open_errors = (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            ImportError,
            ArithmeticError,
            LookupError,
            AttributeError,
        )
        if self.workflow_enabled and self.orchestrator:
            try:
                self.orchestrator.start_task(task_name)
            except (RuntimeError, KeyError, ValueError) as _rt_e:
                logger.debug(
                    f"[SWALLOW] workflow start_task({task_name}) 失败(不影响主链): {_rt_e}"
                )
        try:
            from src.core.hewei.engine import run_daily as _hewei_run

            result = _hewei_run()
            status = result.get("status")
            report = result.get("report") or {}
            decision = report.get("verdict") or {}
            metrics = (report.get("backtest") or {}).get("metrics") or {}
            logger.info(
                f"  [和尾链] status={status} 裁决={decision.get('conclusion')}"
                f" 参数冻结={report.get('params_frozen')}"
            )
            if metrics:
                _power_all = metrics.get("mean_excluded_per_position")
                _power_active = metrics.get("mean_excluded_per_position_active")
                logger.info(
                    f"  [和尾链] 排除力度 全期={_power_all}"
                    f" 触发期={_power_active}"
                    f" 剔错率={metrics.get('wrong_exclusion_rate')}"
                    f" 触发期数={metrics.get('n_active_periods')}/{metrics.get('n_periods')}"
                )
            for _reason in decision.get("reasons") or []:
                logger.info(f"  [和尾链] ▶ {_reason}")
            _paths = result.get("paths") or {}
            if _paths.get("latest"):
                logger.info(f"  [和尾链] 产物: {_paths['latest']}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "status": status,
                            "conclusion": decision.get("conclusion"),
                            "metrics": {
                                "mean_excluded_per_position": metrics.get(
                                    "mean_excluded_per_position"
                                ),
                                "wrong_exclusion_rate": metrics.get("wrong_exclusion_rate"),
                            },
                        },
                    )
                except (RuntimeError, KeyError, ValueError) as _ct_e:
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("和尾形态学链", f"完成(status={status})", 100)
            return True
        except fail_open_errors as e:
            logger.warning(f"[和尾链] 异常(fail-open，不影响主预测与主链): {e!s}")
            self.log_status("和尾形态学链", "异常(fail-open, 已跳过)", 100)
            return True
