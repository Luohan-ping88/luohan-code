"""
自进化引擎门面 (SelfEvolutionEngine)  V11.0

把四个能力串成一条闭环：
  漂移检测 → 自主学习模式 → 反馈驱动学习率闭环 → 策略动态切换/组合 → 模型解释。
每轮运行结果（telemetry）追加到 models/self_evolution_log.json，供跨周期持续进化。

所有子步骤均独立 try/except：任一模块故障只记录状态，不影响整体与日循环。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from pathlib import Path
from typing import Any

from src.core.config import ModelConfig, get_model_config
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

from .adaptive_lr import AdaptiveLRController
from .drift_detector import DriftDetector
from .interpreter import ModelInterpreter, render_interpret_html
from .strategy_adaptor import StrategyAdaptor, StrategyContext
from .super_learning import SuperLearningCoordinator

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

_LOG_PATH = Path(__file__).parent.parent.parent.parent / "models" / "self_evolution_log.json"
_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


class SelfEvolutionEngine:
    """自进化引擎。"""

    def __init__(
        self,
        model_config: ModelConfig | None = None,
        interpret_sample_size: int = 400,
        interpret_n_repeats: int = 4,
        enable_interpreter: bool = True,
    ):
        self._mc = model_config or get_model_config()
        self.enable_interpreter = bool(
            self._mc.get_dict("interpreter", {}).get("enabled", enable_interpreter)
        )
        self.lr = AdaptiveLRController(self._mc)
        self.drift = DriftDetector(self._mc)
        self.strategy = StrategyAdaptor(self._mc)
        self.super_learning = SuperLearningCoordinator(self._mc)
        self.interpreter = ModelInterpreter(
            sample_size=interpret_sample_size,
            n_repeats=interpret_n_repeats,
            enable_permutation=self.enable_interpreter,
        )
        self.telemetry: list[dict] = []
        self._load_telemetry()

    def _load_telemetry(self) -> None:
        try:
            if _LOG_PATH.exists():
                with open(_LOG_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    self.telemetry = raw if isinstance(raw, list) else []
                    if not isinstance(raw, list):
                        logger.warning("[SelfEvolution] telemetry 根类型异常，已重置为空列表")
        except Exception:  # 边界统一捕获全部异常（兜底）
            self.telemetry = []

    def _save_telemetry(self) -> None:
        try:
            from src.core.utils.atomic_io import atomic_write_json

            _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            # 【审计 H10/M4】统一原子写：self_evolution_log 会被训练/自进化/OC 并发读取，
            # 直写可能在读者侧留下半截 JSON。
            atomic_write_json(_LOG_PATH, self.telemetry[-200:], indent=2)
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfEvolution] telemetry 保存失败(忽略): {exc}")

    # ------------------------------------------------------------------
    def run(
        self,
        predictor: Any,
        df: Any,
        feature_cols: list[str],
        positions: list[str] | None = None,
        cycle: str | None = None,
        html_path: Path | None = None,
    ) -> dict[str, Any]:
        """执行一轮自进化分析。

        参数：
          predictor:      已训练 EnhancedPL5Predictor（或 None，仅跑轻量模块）
          df:             处理后的 DataFrame
          feature_cols:   特征列名
          cycle:          周期标识（如最新期号）
        返回：结构化报告 dict
        """
        positions = positions or _POSITIONS
        cycle = cycle or (
            str(int(df["period"].iloc[-1])) if "period" in getattr(df, "columns", []) else "unknown"
        )
        report: dict[str, Any] = {
            "cycle": cycle,
            "timestamp": now_utc8().isoformat(),
            "modules": {},
            "positions": {},
            "status": "ok",
        }

        # ---------- 1) 漂移检测 ----------
        try:
            X = df[feature_cols].fillna(0).values.astype(float)
            y_label = df[positions[-1]].values.astype(int) if positions[-1] in df.columns else None
            n = len(X)
            ref_end = max(1, int(n * 0.8))
            cur_start = ref_end
            if self.drift.reference is None:
                self.drift.fit_reference(
                    X[:ref_end], feature_cols, y_label[:ref_end] if y_label is not None else None
                )
            drift_report = self.drift.detect(
                X[cur_start:],
                feature_cols,
                y_label[cur_start:] if y_label is not None else None,
                cycle=cycle,
            )
            mode_rec = self.drift.recommend_learning_mode(drift_report)
            report["drift"] = drift_report
            report["learning_mode"] = mode_rec
            report["modules"]["drift"] = "ok"
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfEvolution] 漂移检测失败: {exc}")
            report["drift"] = {"level": "stable", "error": str(exc)}
            report["learning_mode"] = {"mode": "normal", "adjustments": {}}
            report["modules"]["drift"] = f"error: {exc}"

        # ---------- 2) 反馈驱动学习率闭环 ----------
        try:
            if predictor is not None and getattr(predictor, "stacking", None):
                for pos in positions:
                    stacking = predictor.stacking.get(pos)
                    if stacking is None:
                        continue
                    oof = float(stacking.meta_scores.get(pos, 0.0))
                    # 真实训练-验证 gap 代理：SelfEvolution 此阶段无 meta_X/y 可取训练分，
                    # 改用漂移检测器等级映射(与 overfit 同源)，替代原硬编码 0.0
                    _dl = report.get("drift", {}).get("level", "stable")
                    _gap_proxy = {"severe": 0.15, "moderate": 0.08}.get(_dl, 0.01)
                    self.lr.record_training_feedback(
                        cycle=cycle,
                        oof_val_score=oof,
                        train_val_gap=_gap_proxy,
                        overfit=(_dl == "severe"),
                        n_estimators=self._mc.get_int("stacking.base_config.n_estimators"),
                        base_lr=self.lr.default_base_lr,
                        schedule_type=self.lr.default_schedule.value,
                    )
            lr_rec = self.lr.recommend_next()
            report["adaptive_lr"] = {
                "recommendation": lr_rec,
                "applied": {"applied": False, "reason": "等待统一学习契约"},
            }
            report["modules"]["adaptive_lr"] = "ok"
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfEvolution] 学习率闭环失败: {exc}")
            report["adaptive_lr"] = {"error": str(exc)}
            report["modules"]["adaptive_lr"] = f"error: {exc}"

        # ---------- 3) 策略动态切换 / 组合优化 ----------
        try:
            self._seed_strategy_performance()
            ctx = StrategyContext(
                drift_level=report["drift"].get("level", "stable"),
                position="all",
                recency=1.0,
            )
            sel = self.strategy.select(ctx)
            report["strategy"] = sel
            report["modules"]["strategy"] = "ok"
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfEvolution] 策略自适应失败: {exc}")
            report["strategy"] = {"strategy": None, "weights": {}}
            report["modules"]["strategy"] = f"error: {exc}"

        # ---------- 4) 统一学习契约（只读上一周期结果） ----------
        # 【审计 H3 2026-10-25】原实现在此再次 evaluate，与 task_train 形成
        # “同周期两条记录、后写覆盖”。现改为：本任务只读取上一周期契约，
        # 本周期契约由主链末尾 task_learning_contract 单点生成。
        try:
            _prev_contract = self.super_learning.load_previous_decision(
                cycle, max_age_cycles=2
            )
            report["super_learning"] = _prev_contract or {
                "action": "observe",
                "source": "no_previous_contract",
            }
            report["adaptive_lr"]["applied"] = {
                "applied": False,
                "reason": "统一学习契约已改为主链末尾单点评估；LR 当前为 observation_only",
            }
            report["modules"]["super_learning"] = "ok" if _prev_contract else "skipped"
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfEvolution] 读取上一周期契约失败: {exc}")
            report["super_learning"] = {"action": "observe", "error": str(exc)}
            report["modules"]["super_learning"] = f"error: {exc}"

        # ---------- 5) 模型解释器 ----------
        if (
            self.enable_interpreter
            and predictor is not None
            and getattr(predictor, "stacking", None)
        ):
            try:
                for pos in positions:
                    # 排列重要性需 X[i]→y[i+1] 与训练对齐（避免同期的目标泄漏）
                    ycol = df[pos].shift(-1).values.astype(float) if pos in df.columns else None
                    Xpos = df[feature_cols].fillna(0).values.astype(float)
                    report["positions"][pos] = self.interpreter.explain_position(
                        predictor, pos, Xpos, feature_cols, ycol
                    )
                if html_path:
                    render_interpret_html(report, Path(html_path))
                    report["interpret_html"] = str(html_path)
                report["modules"]["interpreter"] = "ok"
            except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[SelfEvolution] 解释器失败: {exc}")
                report["modules"]["interpreter"] = f"error: {exc}"
        else:
            report["modules"]["interpreter"] = "skipped"

        # ---------- telemetry ----------
        try:
            self.telemetry.append(
                {
                    "cycle": cycle,
                    "timestamp": report["timestamp"],
                    "drift_level": report["drift"].get("level"),
                    "learning_mode": report.get("learning_mode", {}).get("mode"),
                    "strategy": report.get("strategy", {}).get("strategy"),
                    "lr_recommendation": report.get("adaptive_lr", {}).get("recommendation", {}),
                    "super_learning": report.get("super_learning", {}),
                    "module_status": report["modules"],
                }
            )
            self._save_telemetry()
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfEvolution] telemetry 记录失败(忽略): {exc}")

        if any(str(v).startswith("error") for v in report["modules"].values()):
            report["status"] = "degraded"
        return report

    @staticmethod
    def _load_learning_records() -> list[dict]:
        """读取真实对账记录；文件损坏时返回空集合，保持自进化可降级。"""
        path = Path(__file__).parent.parent.parent.parent / "models" / "learning_history.json"
        try:
            if path.exists():
                raw = json.loads(path.read_text(encoding="utf-8"))
                records = raw.get("evaluations", []) if isinstance(raw, dict) else raw
                return records if isinstance(records, list) else []
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[engine.py:L273] 静默异常已留痕: {e!r}")
        return []

    # ------------------------------------------------------------------
    def _seed_strategy_performance(self) -> None:
        """从既有反馈文件播种策略表现（用于 bandit 初始化）。"""
        try:
            fb_path = (
                Path(__file__).parent.parent.parent.parent / "models" / "evaluation_feedback.json"
            )
            if fb_path.exists():
                with open(fb_path, "r", encoding="utf-8") as f:
                    fb = json.load(f)
                name = fb.get("best_strategy_name")
                if name:
                    self.strategy.register_strategy(name)
                    for k, acc_key in [
                        ("top1", "top1_accuracy"),
                        ("top3", "top3_accuracy"),
                        ("top5", "top5_accuracy"),
                        ("top8", "top8_accuracy"),
                    ]:
                        if acc_key in fb:
                            self.strategy.update_performance(name, float(fb[acc_key]))
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[SelfEvolution] 策略表现播种失败(忽略): {exc}")
