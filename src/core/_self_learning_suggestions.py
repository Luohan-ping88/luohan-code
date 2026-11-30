"""自学习系统「观察/方向卡/知识简报」建议生成 Mixin。

自 ``self_learning.py`` 机械迁出（大文件门禁拆分，仅搬运不改逻辑）。
运行时通过 ``SelfLearningSystem(SuggestionGeneratorMixin)`` 继承。
"""
import json
from pathlib import Path
from typing import Any

import numpy as np

from src.core._self_learning_types import (
    _DIRECTION_CARD_OBSERVE_CATEGORIES,
    _TOP8_BASELINE,
    OptimizationSuggestion,
    SuggestionPriority,
)
from src.core.constants import FUSION_DEFAULT_WEIGHTS
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)


class SuggestionGeneratorMixin:
    """从 src/core/self_learning.py 机械迁出，仅搬运不改逻辑。"""

    def _guidance_data_prefix(self) -> tuple[Any, int | None]:
        """尝试取当期数据前缀 ``df.iloc[:t]`` 用于 StateSignature 指纹（只读）。

        取不到时返回 ``(None, None)``（fingerprint 退化为占位，不影响产卡；
        只读，不触碰任何生产 pkl）。
        """
        try:
            import pandas as pd

            from src.core.config import PROCESSED_DATA_DIR

            p = PROCESSED_DATA_DIR / "pl5_processed.csv"
            if p.exists():
                df = pd.read_csv(p)
                return df, len(df)
        except Exception as _e:  # pragma: no cover - 防御性  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 读当期数据前缀失败(方向卡 fingerprint 退化为占位): {_e}")
        return None, None

    def produce_direction_cards(self, suggestions: list[OptimizationSuggestion]) -> None:
        """【P0·SG-05】把 5+1 类悬挂感知建议转成 L0 观察方向卡并落盘台账。

        仅观察：产卡 / 落盘 / 进报告，绝不触碰模型权重 / 特征 / 预测数值。
          - 第 7/9/10/11/12 类 -> 各产一张 L0 观察卡（knob 引用白名单 K1~K5）
          - 第 13 类 local_state_kinetics -> L0 强制钉死（代码拒绝升档，铁律 Q3）
          - ``observe_enabled=false`` 时整体跳过（不产卡、不落盘，SG-04）
          - ``soft_bias_enabled`` 仅作记录，P0 不据其升档（L0 恒定）

        异常安全：单卡失败不影响其他卡；本方法整体失败由调用方 try/except 兜底。
        """
        from src.core.self_learn_guidance import load_guidance_config
        from src.core.self_learn_guidance.card_ledger import write_card
        from src.core.self_learn_guidance.direction_card import build_card_from_suggestion
        from src.core.self_learn_guidance.state_signature import build_signature

        cfg = load_guidance_config()
        if not cfg.observe_enabled:
            # 铁律：observe_enabled=false 时 SG-01~03 完全不执行
            return

        # 【2026-10-02·消除硬编码副本】原为就地硬编码的 6 项集合（与 OBSERVATION_CATEGORIES
        # 分叉的第二份真源），改为引用模块级常量；集合内容与改前逐项一致，行为零变更。
        observe_cats = _DIRECTION_CARD_OBSERVE_CATEGORIES
        sel = [s for s in (suggestions or []) if getattr(s, "category", None) in observe_cats]
        if not sel:
            return

        # 状态签名（只读汇聚 8 源；df 不可得时退化为占位 fingerprint）
        df, t = self._guidance_data_prefix()
        sig = build_signature(df, t)

        for sug in sel:
            try:
                card = build_card_from_suggestion(sug, sig, cfg)
                ok, errs = card.validate()
                if ok:
                    write_card(card, rejected=False)
                else:
                    # 被拒卡同样留痕（rejected 行），不得静默丢弃
                    write_card(card, rejected=True, reject_reason="; ".join(errs))
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[自学习] 单卡产出失败(非致命): {_e}")

    def _load_group_ablation(self) -> dict[str, Any]:
        """读取特征组消融影子实验结果（Stage 0 归因底座，只读）。

        merit_ledger 的 by_feature_group 中，各组始终同时启用 ⇒ 100% 共现 ⇒
        无法把战绩归因到单个组。消融实验提供单组的独立增益估计，用于交叉验证。
        返回 {"groups": {组名: {"delta":.., "ci_low":.., "ci_high":.., "n_samples":..}},
              "baseline_top8":.., "cycle":..}；文件缺失/损坏时返回 {}。
        """
        try:
            from src.core.features.group_ablation import OUTPUT_PATH as _ABL_PATH
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._load_group_ablation] 导入消融模块失败(降级返回空): {_e}")
            return {}
        try:
            if not _ABL_PATH.exists():
                return {}
            import json as _json

            d = _json.loads(_ABL_PATH.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._load_group_ablation] 消融结果解析失败(降级返回空): {_e}")
            return {}

    @staticmethod
    def _ablation_conflict(abl_stat: dict[str, Any], action: str) -> bool:
        """消融证据与经验裁决是否冲突（置信区间整体与裁决方向相反）。"""
        try:
            lo = float(abl_stat.get("ci_low", 0.0))
            hi = float(abl_stat.get("ci_high", 0.0))
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._ablation_conflict] 置信区间解析失败(降级返回 False): {_e}")
            return False
        if action == "boost":
            return hi < 0  # 声称该组有益，但消融显示其贡献显著为负
        if action == "degrade":
            return lo > 0  # 声称该组无益，但消融显示其贡献显著为正
        return False

    def _generate_experience_replay_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-08-27·客户诉求】经验回放建议 (第 8 类)。

        不先验定义噪声/上限。读取经验回放库的 merit_ledger，对任一策略/特征组：
        若其跨多次部署的真实样本外命中率的 Wilson 置信下界稳定高于长期基线(0.80)，
        即便它曾被 FDR/置换门「判为噪声/不通过」，也应由经验裁决为可信任信号，
        建议提升其融合权重或重新纳入可信信号集。反之，若经验战绩长期低于基线，
        亦由经验判定为弱信号，无需先验宣布。
        """
        out: list[OptimizationSuggestion] = []
        try:
            from src.core.learning.experience_replay import merit_ledger

            ledger = merit_ledger(min_deployments=3)
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning._generate_experience_replay_suggestions] 经验回放库读取失败(降级返回空列表): {_e}")
            return out

        baseline = 0.80
        # 特征组消融影子实验证据（Stage 0；缺失时不影响原逻辑）
        _ablation = self._load_group_ablation()
        if _ablation.get("groups"):
            logger.info(
                f"[组消融] 已载入 {len(_ablation['groups'])} 组的消融证据 "
                f"(cycle={_ablation.get('cycle')}, 基线={_ablation.get('baseline_top8')})；"
                f"注意：消融为分布外输入的影子度量，仅作交叉验证，不作因果结论"
            )
        # 【2026-09-26·R3 断污染】merit 账本判别力体检（纯读数，只加日志，绝不入 apply）。
        # 病灶：by_feature_group 25/25 组 proxy=true（弱证据代理）、oos_hit_rate 仅
        # 5 个不同取值（20 组并列 0.9356）→ 零判别力却仍 credible=true，是本通道
        # 批量产出「fg:xxx 不写融合权重」拒绝的上游噪音源。
        _merit_quality = None
        try:
            from src.core.self_learn_health.merit_quality import assess as _assess_merit_quality

            _merit_quality = _assess_merit_quality(ledger, dim="feature_group")
            logger.info(
                "[self-learn-health] merit 判别力体检: dim=feature_group "
                "n_groups=%s distinct_rate_values=%s proxy_ratio=%s credible_count=%s "
                "discriminative=%s status=%s",
                _merit_quality.n_groups,
                _merit_quality.distinct_rate_values,
                _merit_quality.proxy_ratio,
                _merit_quality.credible_count,
                _merit_quality.discriminative,
                _merit_quality.status,
            )
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self-learn-health] merit 判别力体检失败(降级为按 credible 原判据): {_e!r}")

        # 同时审视「策略」「特征组」「模型」三个维度的经验战绩。
        # by_model 为最细粒度：直接甄别 stacking/copula/hmm/mamba/itransformer/bayesian 谁真可信。
        _fg_blocked_by_discriminative = 0
        for dim, table in (
            ("strategy", ledger.get("by_strategy", {})),
            ("feature_group", ledger.get("by_feature_group", {})),
            ("model", ledger.get("by_model", {})),
        ):
            for name, stat in table.items():
                if not stat.get("credible"):
                    continue
                # 【2026-09-26·R3 fail-closed 守卫】feature_group 维度额外要求「判别力」。
                # 仅 credible 不足以消费：多组 oos_hit_rate 并列同值（零判别力）时，
                # 由此生成的调权建议是纯噪音。判别力标志由 experience_replay 逐条标注；
                # 缺失/非 True 一律跳过（fail-closed，缺数不补 False 之外的任何推断）。
                if dim == "feature_group" and stat.get("discriminative") is not True:
                    _fg_blocked_by_discriminative += 1
                    continue
                # 防御：避免位置键(wan/qian/...)被误当作策略/特征组进入闭环
                if name in ("wan", "qian", "bai", "shi", "ge"):
                    continue
                # ensemble 非 6 模型融合权重键(消费端 _known_union 不含)，落 decisions 必被忽略，跳过避免噪声
                if name == "ensemble":
                    continue

                # 【2026-08-30 Stage 0】特征组维度用消融影子实验交叉验证。
                # 原因：by_feature_group 中各组 100% 共现，无法单独归因；消融提供独立估计。
                # 冲突时抑制该条调权建议（避免"盲调"），并如实记录冲突证据。
                _abl_stat = None
                if dim == "feature_group":
                    _key = name[3:] if str(name).startswith("fg:") else str(name)
                    _abl_stat = (_ablation.get("groups") or {}).get(_key)

                rate = stat.get("oos_hit_rate", 0.0)
                lo = stat.get("wilson_lower", 0.0)
                n = stat.get("deployments", 0)
                # 经验裁决：下界稳定高于基线 → 可信任（即便曾被先验判为噪声）
                if lo > baseline:
                    if _abl_stat is not None and self._ablation_conflict(_abl_stat, "boost"):
                        logger.warning(
                            f"[经验回放×消融冲突] feature_group[{name}] 经验战绩超基线，"
                            f"但消融显示其贡献显著为负(Δ={_abl_stat.get('delta')}, "
                            f"CI=[{_abl_stat.get('ci_low')},{_abl_stat.get('ci_high')}])；"
                            f"抑制提权建议，留待更多证据"
                        )
                        continue
                    # 经验权重调整量：与「超出基线的幅度」正相关，但有界（≤+0.08），
                    # 预测器消费时会再次 clamp([0.03,0.60]) 并归一化，绝不破坏 6 模型融合契约。
                    _adj = round(min(0.08, max(0.02, (lo - baseline) * 0.5)), 3)
                    _sm = {
                        "dim": dim,
                        "name": name,
                        "action": "boost",
                        "weight_adjust": _adj,
                        "oos_hit_rate": rate,
                        "wilson_lower": lo,
                        "deployments": n,
                    }
                    out.append(
                        OptimizationSuggestion(
                            category="experience_replay",
                            priority=SuggestionPriority.IMPORTANT,
                            title=f"经验回放: {dim}[{name}] 实战战绩稳定超基线",
                            description=(
                                f"{dim} [{name}] 跨 {n} 次部署的样本外 Top-8 命中率 "
                                f"{rate:.1%} (Wilson 下界 {lo:.1%} > 基线 {baseline:.0%})。"
                                f"即便曾被 FDR/置换门判为噪声，经验证据显示其为可信任信号，"
                                f"建议提升融合权重(Δw=+{_adj:.2f})或重新纳入可信信号集。"
                            ),
                            confidence_level=round(min(0.95, 0.6 + (lo - baseline) * 2.0), 2),
                            reasoning=(
                                f"经验回放 merit_ledger: n={n}, hits={stat.get('hits')}, "
                                f"wilson_lower={lo:.4f} > baseline; 先验否决被经验证据覆盖。"
                            ),
                            source_metrics=_sm,
                        )
                    )
                # 经验裁决：上界稳定低于基线 → 由经验判为弱信号（非先验宣布）
                elif stat.get("wilson_upper", 1.0) < baseline:
                    if _abl_stat is not None and self._ablation_conflict(_abl_stat, "degrade"):
                        logger.warning(
                            f"[经验回放×消融冲突] feature_group[{name}] 经验战绩低于基线，"
                            f"但消融显示其贡献显著为正(Δ={_abl_stat.get('delta')}, "
                            f"CI=[{_abl_stat.get('ci_low')},{_abl_stat.get('ci_high')}])；"
                            f"抑制降权建议，留待更多证据"
                        )
                        continue
                    # 经验降权量：与「低于基线的幅度」正相关，有界（≥−0.08）
                    _adj = -round(
                        min(0.08, max(0.02, (baseline - stat.get("wilson_upper", 0)) * 0.5)), 3
                    )
                    _sm = {
                        "dim": dim,
                        "name": name,
                        "action": "degrade",
                        "weight_adjust": _adj,
                        "oos_hit_rate": rate,
                        "wilson_upper": stat.get("wilson_upper", 0),
                        "deployments": n,
                    }
                    out.append(
                        OptimizationSuggestion(
                            category="experience_replay",
                            priority=SuggestionPriority.REGULAR,
                            title=f"经验回放: {dim}[{name}] 实战战绩弱于基线",
                            description=(
                                f"{dim} [{name}] 跨 {n} 次部署样本外命中率 {rate:.1%} "
                                f"(Wilson 上界 {stat.get('wilson_upper', 0):.1%} < 基线 {baseline:.0%})。"
                                f"由经验判为弱信号，建议降低权重(Δw={_adj:.2f})或暂停使用"
                                f"（依据真实战绩，非先验假设）。"
                            ),
                            confidence_level=0.55,
                            reasoning=(
                                f"经验回放 merit_ledger: n={n}, wilson_upper={stat.get('wilson_upper')} "
                                f"< baseline; 经验证据支持降权。"
                            ),
                            source_metrics=_sm,
                        )
                    )
        if _fg_blocked_by_discriminative:
            logger.info(
                "[self-learn-health] 经验回放建议: feature_group 维度因判别力不足跳过 %s 条"
                "（R3 断污染守卫，属预期——该维度当前零判别力）",
                _fg_blocked_by_discriminative,
            )
        # 【自纠正·2026-08-27 复检】每周期用当前 merit 重算并覆写经验回放策略文件，
        # 使 6 模型融合权重始终反映最新真实样本外战绩（中立模型决策自动剔除，杜绝陈旧残留）。
        try:
            from src.core.learning.experience_replay import (
                sync_experience_replay_policy as _sync,
            )

            _sync()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[self_learning.py:L2008] 静默异常已留痕: {e!r}")
        return out

    def _generate_edge_suggestions(self) -> list[OptimizationSuggestion]:
        """【V10.8 摘帽改造】由 walk-forward 边缘判定驱动的闭环建议(知识图谱)。

        有稳定边缘 -> 建议放大(启用 cross_period_state 类特征组并过 FDR 门);
        边缘不稳定 -> 持续观察; 无边缘 -> 诚实报告维持随机基线。
        """
        edge = self.detect_edge()
        sugs: list[OptimizationSuggestion] = []
        if not edge.get("edge_detected"):
            sugs.append(
                OptimizationSuggestion(
                    category="edge_report",
                    priority=SuggestionPriority.REGULAR,
                    title="无稳定可预判边缘: 维持随机基线",
                    description=(
                        f"walk-forward 样本外评估未检出 FDR 显著的可预判边缘 "
                        f"(top8 均值 {edge.get('mean_top8', 0.0)}，基线 {_TOP8_BASELINE})。"
                        f"系统保持诚实: 不强行拟合伪信号。"
                    ),
                    confidence_level=0.80,
                    reasoning=edge.get("reason", "no edge"),
                )
            )
            return sugs
        if edge.get("stable"):
            sugs.append(
                OptimizationSuggestion(
                    category="knowledge_graph",
                    priority=SuggestionPriority.IMPORTANT,
                    title="检测到稳定边缘: 放大知识图谱增益",
                    description=(
                        f"近期 {edge.get('recent_detections')}/{edge.get('recent_n')} 次边缘检测为正且稳定 "
                        f"(top8 均值 {edge.get('mean_top8')})。建议: 启用 cross_period_state 类特征组并过 FDR 门, "
                        f"将边缘特征注入知识图谱, 逐步放大可预判增益。"
                    ),
                    confidence_level=0.70,
                    reasoning=edge.get("reason", "stable edge"),
                )
            )
        else:
            sugs.append(
                OptimizationSuggestion(
                    category="edge_monitor",
                    priority=SuggestionPriority.REGULAR,
                    title="边缘不稳定: 持续观察, 暂不放大",
                    description=(
                        f"检出边缘但不稳定 ({edge.get('recent_detections')}/{edge.get('recent_n')})。"
                        f"维持监控, 待稳定后再注入知识图谱。"
                    ),
                    confidence_level=0.60,
                    reasoning=edge.get("reason", "unstable edge"),
                )
            )
        return sugs

    def _generate_strategy_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-08-24·阶段2】由经验诊断驱动的『预测策略』建议。

        与参数调优不同，本类建议直接产出下一期融合权重(ensemble_weights)，
        经 auto_apply -> apply_suggestion -> predictor.apply_strategy_weights 落地到预测动作。

        经验来源(均为已落地的真实反馈闭环):
          - diagnose_weaknesses(): 哪些模型近期 Top3 命中率显著低于 0.30(样本>=5)
          - 默认 6 模型基准权重(唯一真源 src/core/constants.py::FUSION_DEFAULT_WEIGHTS)

        设计边界(诚实且安全):
          - 即使在 NO_EDGE(无可预判边缘)下也允许产出——因为它是对『已观测表现』的稳健再平衡,
            不是宣称预测边缘/拟合伪信号; 且落地后受 predictor 的 min_weight 地板与可配置 max_weight 护栏约束。
          - 仅当确有弱模型证据(sample>=5 且 rate<0.30)才下调其权重, 其余模型按"被下调量再分配"自然升高,
            不 artificially 抬高任何模型到虚假置信。
          - 若无弱模型证据 -> 返回空列表(维持基准权重, 不制造动作)。
        """
        sugs: list[OptimizationSuggestion] = []
        weakness = self.diagnose_weaknesses(min_samples=5)
        weak = weakness.get("weak_models", [])
        if not weak:
            return sugs  # 无经验证据 -> 不动作

        # 默认 6 模型基准 = 融合唯一真源（src/core/constants.py::FUSION_DEFAULT_WEIGHTS）。
        # 【2026-11-14】此处原为第 4 份手抄字面量（与 enhanced/online/regime 三处同值）。
        # 本方法产出的 ensemble_weights 会经 apply_suggestion -> predictor.apply_strategy_weights
        # 直接进预测动作，若基准与 predictor 兜底值漂移，会以「策略建议」的名义静默改权重。
        # 取副本：下方 adjusted = dict(base) 之外的任何原地改都不能反噬真源。
        base = dict(FUSION_DEFAULT_WEIGHTS)
        # 依据弱模型观测命中率(rate<0.30)计算惩罚比例: penalty = clip(rate/0.30, 0.5, 1.0)
        penalties = {}
        for item in weak:
            m = item.get("model")
            rate = float(item.get("mean_top3_rate", 0.30))
            samples = int(item.get("samples", 0))
            if not m or samples < 5 or m not in base:
                continue
            pen = float(np.clip(rate / 0.30, 0.5, 1.0))
            penalties[m] = pen

        if not penalties:
            return sugs

        # 计算再平衡权重: 弱模型按 penalty 下调, 释放量按非弱模型基准比例再分配
        adjusted = dict(base)
        released = 0.0
        for m, pen in penalties.items():
            new_w = base[m] * pen
            released += base[m] - new_w
            adjusted[m] = new_w
        strong = [m for m in base if m not in penalties]
        if strong and released > 0:
            s0 = sum(base[m] for m in strong)
            for m in strong:
                adjusted[m] = base[m] + released * (base[m] / s0)
        # 归一化(防御)
        s = float(sum(adjusted.values()))
        if s <= 0:
            return sugs
        adjusted = {m: round(v / s, 4) for m, v in adjusted.items()}

        # 仅当与基准有实质差异才建议
        max_delta = max(abs(adjusted[m] - base[m]) for m in base)
        if max_delta < 0.01:
            return sugs

        sugs.append(
            OptimizationSuggestion(
                category="ensemble_weights",
                priority=SuggestionPriority.IMPORTANT,
                title="经验再平衡: 下调近期弱模型权重",
                description=(
                    f"基于 {weak} 的近期 Top3 命中率诊断, 对弱模型按观测表现下调融合权重, "
                    f"释放量再分配给稳健模型。再平衡权重={adjusted}。该动作由学习/经验驱动, "
                    f"经 apply_strategy_weights 落地到下一期预测融合。"
                ),
                parameter_name="ensemble_weights",
                recommended_value=1.0,  # 标记位(真实权重见 source_metrics)
                confidence_level=0.70,
                reasoning=f"弱模型证据: {penalties}",
                source_metrics={"weights": adjusted, "base": base, "weak": weak},
            )
        )
        return sugs

    def _generate_short_window_break_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-08-24·范式二】短窗结构突变建议 (第 7 类 short_window_break)。

        客户长期诉求的精确落地: 长期均匀≠短期均匀。本方法消费 StructuralBreakMonitor
        (最短期 10 期窗口单样本卡方 + FDR-BH) 的落盘结论, 把"某位置短窗 digit 频率
        对均匀显著偏离"转成自学习'思考'动作。

        建议内容:
          - 标注哪些位置当前处于短窗偏离状态 (over/under 方向 + 偏离 digit 集合)
          - 推荐该位置在预测时'缩小覆盖/加权偏离 digit'的方向性指令 (供 predictor 可选锐化)

        安全约束 (与项目铁律一致):
          - 仅读取 StructuralBreakMonitor 已落盘的 state, 不重新计算、不泄漏开奖后信息
          - 默认 auto_apply 不落地 (REGULAR + phase2 A/B 门未开); 仅进入 suggestion_history 供观察
          - 无突变时返回空列表 (诚实: 不制造伪动作)
          - 任何写生产权重都走既有 auto_apply 门控 (conf>=0.55, priority<=2, A/B 待命)
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            # 【2026-08-29 清理】原此处还导入 StructuralBreakMonitor，但本函数只消费其
            # 已落盘的 state(_STATE_PATH)，从不实例化该类 —— 属未使用导入，移除。
            import os as _os

            from src.core.analysis.structural_break_monitor import _STATE_PATH

            if not _os.path.exists(_STATE_PATH):
                return sugs  # 监测未运行过 -> 不动作
            with open(_STATE_PATH, "r", encoding="utf-8") as fh:
                state = json.load(fh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 短窗突变 state 读取失败(非致命): {e}")
            return sugs

        breakout = state.get("breakout_positions", {}) or {}
        if not breakout:
            # 无短窗突变 -> 产出一条 REGULAR 观察建议 (维持监控意识, 不动作)
            sugs.append(
                OptimizationSuggestion(
                    category="short_window_break",
                    priority=SuggestionPriority.REGULAR,
                    title="短窗监测: 当前无显著突变, 维持均匀覆盖",
                    description=(
                        "StructuralBreakMonitor (10期窗口单样本卡方+FDR-BH) 未检出任何位置短窗显著偏离。"
                        "按范式二纪律: 无突变时保持均匀覆盖, 不浪费注数, 不拟合噪声。"
                    ),
                    confidence_level=0.70,
                    reasoning="breakout_positions 为空, 短窗均匀",
                )
            )
            return sugs

        # 有突变 -> 逐位置生成方向性建议 (收窄覆盖/加权偏离 digit)
        for pos, info in breakout.items():
            over = info.get("over_digits", [])
            under = info.get("under_digits", [])
            direction = info.get("direction", "mixed")
            strength = float(info.get("deviation_strength", 0.0))
            # 置信度由偏离强度定 (z 越大越可信), 但封顶 0.75 (短窗样本小, 不夸大)
            conf = min(0.75, 0.50 + abs(strength) * 0.05)
            sugs.append(
                OptimizationSuggestion(
                    category="short_window_break",
                    priority=SuggestionPriority.REGULAR,
                    title=f"短窗突变 [{pos}]: {direction} 偏离, 加权 {over or under}",
                    description=(
                        f"位置 {pos} 最近 10 期 digit 频率对均匀显著偏离 (FDR校正 adj_p="
                        f"{info.get('adj_p_value'):.4f}, 偏离强度 z={strength:.2f}, 方向={direction})。"
                        f"超频 digit={over}, 欠频 digit={under}。建议该位置预测时收窄覆盖或加权偏离 "
                        f"digit 集合 (direction={direction})。落地需经 auto_apply 门控 + phase2 A/B 待命。"
                    ),
                    parameter_name=f"swb_{pos}_bias",
                    recommended_value={"over_digits": over, "under_digits": under, "direction": direction},
                    confidence_level=conf,
                    reasoning=f"10期窗口卡方突变, z={strength:.2f}, adj_p={info.get('adj_p_value'):.4f}",
                    source_metrics={
                        "action": "set_short_window_bias",
                        "position": pos,
                        "over_digits": over,
                        "under_digits": under,
                        "direction": direction,
                        "deviation_strength": strength,
                    },
                )
            )
        return sugs

    def _generate_changepoint_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-01·客户诉求】号码变化点事件洞察建议 (第 9 类 changepoint_insight)。

        消费 changepoint_ledger 的事件级台账（检出→持续→关闭→后验甄别）：
          - 有 open 事件  -> 提示当前处于变化观测期（哪些位置/哪些数字、持续多久）
          - 有 verdict=continue 的历史事件 -> 提示"突破口候选"（描述性证据，
            长期积累，最终裁定必须经验回放 Wilson 门——不因单事件改生产）
          - 台账为空/无事件 -> 不制造伪动作，返回空列表（诚实纪律）

        安全约束: 只读 changepoint_events.json；REGULAR 优先级 + 不写生产。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.changepoint_ledger import (
                _POST_VERIFY_K as _CP_K,
            )
            from src.core.analysis.changepoint_ledger import (
                get_changepoint_insight,
            )

            insight = get_changepoint_insight()
            if not insight.get("available"):
                return sugs
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 变化点洞察读取失败(非致命): {e}")
            return sugs

        for ev in insight.get("open_events", []):
            pos = ev.get("position")
            over = ev.get("over_digits") or []
            nw = int(ev.get("n_windows_observed") or 1)
            strength = float(ev.get("last_deviation_strength") or 0.0)
            sugs.append(
                OptimizationSuggestion(
                    category="changepoint_insight",
                    priority=SuggestionPriority.REGULAR,
                    title=f"变化点观测中 [{pos}]: 超频 {over} (已持续 {nw} 个监测窗)",
                    description=(
                        f"位置 {pos} 检出号码变化点事件: 超频 digit={over}, 偏离强度 z={strength:.2f}, "
                        f"已持续 {nw} 个监测窗。系统将自动跟踪该事件至关闭, 关闭后取其后 {_CP_K} 期"
                        f"真实开奖做后验甄别(continue/neutral/revert)。当前为观测期, 不动作、不收窄覆盖。"
                    ),
                    confidence_level=0.60,
                    reasoning=f"事件级台账跟踪中: {ev.get('event_id')}",
                    source_metrics={
                        "action": "observe_changepoint",
                        "position": pos,
                        "event_id": ev.get("event_id"),
                        "over_digits": over,
                    },
                )
            )

        for cand in insight.get("breakthrough_candidates", [])[:3]:
            pos = cand.get("position")
            over = cand.get("over_digits") or []
            mf = cand.get("post_mean_over_freq")
            sugs.append(
                OptimizationSuggestion(
                    category="changepoint_insight",
                    priority=SuggestionPriority.REGULAR,
                    title=f"突破口候选 [{pos}]: 关闭后仍超频 (均值频率 {mf})",
                    description=(
                        f"历史变化点事件 {cand.get('event_id')} 关闭后, 其超频 digit={over} 在后续"
                        f"回溯窗口均值频率={mf} (>0.12, 未回归均匀)。按后验甄别口径记为 continue, "
                        f"列为突破口候选。诚实边界: 此为描述性证据积累, 非显著性断言; "
                        f"是否真正可利用必须经验回放跨部署 Wilson 下界门裁定, 不因单事件改生产。"
                    ),
                    confidence_level=0.55,
                    reasoning="post_verify verdict=continue (描述性)",
                    source_metrics={
                        "action": "breakthrough_candidate",
                        "position": pos,
                        "event_id": cand.get("event_id"),
                        "over_digits": over,
                        "post_mean_over_freq": mf,
                    },
                )
            )
        return sugs

    def _generate_delta_pattern_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-10-06·客户拍板】短期变化形态读数建议 (第 14 类 delta_pattern_short)。

        客户明确方向：自学习学的是**近期数据的变化形态/模式、变化值的位数范围特征**，
        应用面向近期（长期频率均匀性已证明准 i.i.d.，不在那里消耗学习容量）。
        消费 src/core/analysis/delta_pattern 的读数：变化幅度/微变率/跳变率/
        同数字复读/位域粘滞，逐位置 × 30 期窗口，挑 |z| 最大 3 项展示。

        诚实纪律（不可妥协）:
          · 全部读数与 i.i.d. 解析零假设同报（冻结基准见 delta_pattern._IID_*）；
          · 短窗 z 仅描述性排序，|z| 大不构成"学到模式"的断言；
          · 唯一合法判据 = 同窗对称对照 + 跨部署样本外（走 R2 守门 + 拍板后入契约）；
          · 纯描述、REGULAR 优先级、不进 apply 队列（观察族硬隔离）、不改生产数值。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.delta_pattern import _top_reads, get_delta_pattern_insight

            insight = get_delta_pattern_insight()
            if not insight.get("available"):
                return sugs
            top = _top_reads(insight, max_items=3)
            if not top:
                return sugs
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 变化形态读数失败(非致命): {e}")
            return sugs

        for rd in top:
            bl = insight.get("iid_baseline", {})
            sugs.append(
                OptimizationSuggestion(
                    category="delta_pattern_short",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"变化形态读数 [{rd['position']}·{rd['window']}期] {rd['label']}: "
                        f"{rd['obs']} (i.i.d.期望见描述)"
                    ),
                    description=(
                        f"位置 {rd['position']} 最近 {rd['window']} 期相邻变化形态: "
                        f"{rd['label']} = {rd['obs']}。该量在 i.i.d. 均匀零假设下的解析期望"
                        f"已随读数内置（如位域粘滞率 0.50、同数字复读率 0.10、跳变率 0.42）。"
                        f"短窗 z={rd['z']} 仅为描述性排序，不构成学到模式的断言；"
                        f"唯一合法判据是同窗对称对照 + 跨部署样本外，入契约须走 R2 守门 + 拍板。"
                        f"诚实边界: 本读数只记录近期变化形态供观察, 不动作、不改生产。"
                    ),
                    confidence_level=0.50,
                    reasoning=f"零假设基准已内置: {json.dumps(bl, ensure_ascii=False)[:120]}",
                    source_metrics={
                        "action": "observe_delta_pattern",
                        "position": rd["position"],
                        "window": rd["window"],
                        "metric": rd["metric"],
                        "obs": rd["obs"],
                        "z": rd["z"],
                    },
                )
            )
        return sugs

    def _generate_window_drift_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-10-06·客户拍板】窗口频率漂移读数建议 (第 15 类 window_drift_30)。

        客户定调：i.i.d. 与特征组合匹配不冲突——"上个 30 期某几数字开出频繁、
        下个 30 期开出少些（或相当）"本身就是 i.i.d. 抽样变异的显式表现；
        要做的是把这种数据模式/形态特征变化的**趋势·点·值**如实量化并加以利用。
        消费 src/core/analysis/window_drift 的读数：末 30 vs 前 30 逐(位置×数字)
        计数差 z（点）、最近 3 个不重叠 30 期窗方向同号（趋势）、按 |z| 排序的
        top 值；挑 |z| 最大 3 项展示。

        诚实纪律（不可妥协）:
          · 零假设基准 = Bin(30,0.1) 精确枚举值（30 万次端到端 MC 复核，偏差
            均 <0.001），全部随读数同报（window_drift._NULL_*）；
          · 50 组多重比较下纯随机 |z|>2 期望出现 2.59 组——单对 |z|>2 绝不构成
            "学到模式"的断言；
          · 唯一合法判据 = 同窗对称对照（hot vs cold）+ 跨部署样本外（R2 守门
            + 拍板后才可入契约）；
          · 纯描述、REGULAR 优先级、不进 apply 队列（观察族硬隔离）、不改生产数值。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.window_drift import (
                _top_reactive_reads,
                _top_reads,
                get_stacked_drift_insight,
                get_window_drift_insight,
            )

            insight = get_window_drift_insight()
            top = _top_reads(insight, max_items=3) if insight.get("available") else []
            # 【2026-10-06·客户指令】叠套检验反应点读数（最低 5 期及以上叠套）：
            # 滑动差分 + 连续确认，零假设精确枚举（p_confirm=p_single^r，独立性定理）。
            # 默认判据 (s=5,t=4,r=2) 全历史零假设期望反应点 0.023 个——零误报哨兵，
            # 只在极端结构突变（如数字饥饿/垄断级）时触发。
            reactive = []
            try:
                stacked = get_stacked_drift_insight()
                if stacked.get("available"):
                    reactive = _top_reactive_reads(stacked, max_items=2)
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[自学习] 叠套反应点读数失败(非致命): {e}")
            # 【2026-10-06·待拍板项落地】W=15 点态快读（辅助观察列，仅点、不趋势）：
            # 响应 7.5 期（vs W=30 的 15 期）；tie 率 25% 下趋势读数失真，故 max_windows=2
            # 只出点态；零假设走逐 W 精确枚举 + top-1 MC 分位（与 W=30 同一纪律）。
            insight15 = get_window_drift_insight(window=15, max_windows=2)
            fast15 = (
                _top_reads(insight15, max_items=1) if insight15.get("available") else []
            )
            if not top and not reactive and not fast15:
                return sugs
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 窗口漂移读数失败(非致命): {e}")
            return sugs

        agg = insight.get("aggregate") or {}
        for rd in top:
            bl = insight.get("iid_baseline", {})
            trend_label = {"up": "连续上升", "down": "连续下降", "mixed": "方向不连续"}.get(
                rd["trend"], "趋势样本不足(3 窗才判)"
            )
            sugs.append(
                OptimizationSuggestion(
                    category="window_drift_30",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"窗口频率漂移 [{rd['position']}·数字{rd['digit']}] "
                        f"末30期 {rd['counts_last']} 次 vs 前30期 {rd['counts_prev']} 次 "
                        f"(z={rd['drift_z']}, {trend_label}, "
                        f"零假设top-1 P50={bl.get('top1_abs_z_p50')}/P95={bl.get('top1_abs_z_p95')})"
                    ),
                    description=(
                        f"位置 {rd['position']} 数字 {rd['digit']} 最近 3 个不重叠 30 期窗"
                        f"计数（旧→新）={rd['counts']}。末窗 vs 前窗计数差 z={rd['drift_z']}"
                        f"（零假设 sd={bl.get('sd_diff')} 解析），趋势读数={trend_label}。诚实边界: "
                        f"窗口间频率起伏本身是 i.i.d. 抽样变异的显式表现；50 组多重比较下"
                        f"纯随机 |z|>2 期望出现 {bl.get('expected_exceed2_of_50')} 组，"
                        f"本读数只做描述性排序，不构成学到模式的断言。"
                        f"★关键: 本读数 top-1 是 50 组里挑的最大值，其零假设分位数 P50="
                        f"{bl.get('top1_abs_z_p50')}、P95={bl.get('top1_abs_z_p95')}（极值解析），"
                        f"纯随机下 top-1 几乎必然 |z|>2、约 5% 概率 >{bl.get('top1_abs_z_p95')}——"
                        f"单组 |z|≈2.5~3.4 不构成『学到模式』的断言；唯一合法判据是同窗对称对照"
                        f"+ 跨部署样本外，入契约须走 R2 守门 + 拍板。本读数只记录近期漂移形态供观察, "
                        f"不动作、不改生产。"
                    ),
                    confidence_level=0.50,
                    reasoning=(
                        f"零假设基准: 单组P(|z|>2)={bl.get('p_exceed2_single')}, "
                        f"50组期望={bl.get('expected_exceed2_of_50')}, "
                        f"top-1 P50/P95={bl.get('top1_abs_z_p50')}/{bl.get('top1_abs_z_p95')}, "
                        f"trend_null={bl.get('trend_consistent_rate')}"
                    ),
                    source_metrics={
                        "action": "observe_window_drift",
                        "position": rd["position"],
                        "digit": rd["digit"],
                        "counts": rd["counts"],
                        "drift_z": rd["drift_z"],
                        "trend": rd["trend"],
                        "n_exceed2": agg.get("n_exceed2"),
                        "trend_consistent_rate": agg.get("trend_consistent_rate"),
                    },
                )
            )
        for rd in reactive:
            sugs.append(
                OptimizationSuggestion(
                    category="window_drift_30",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"叠套反应点 [{rd['position']}·数字{rd['digit']}] "
                        f"{rd['direction'] == 'up' and '升温' or '降温'} 峰值|d|={rd['peak_abs_d']} "
                        f"持续{rd['run_len']}步 (定位期 {rd['reactive_period']})"
                    ),
                    description=(
                        f"叠套检验（步长 5 期，最低 5 期及以上叠套）检出反应点：位置 "
                        f"{rd['position']} 数字 {rd['digit']} 在期 {rd['reactive_period']} 前后出现"
                        f"{'升温' if rd['direction'] == 'up' else '降温'}突变，滑动差分 |d|≥4 连续 "
                        f"{rd['run_len']} 步确认，峰值 |d|={rd['peak_abs_d']}。诚实边界: 该判据零假设"
                        f"经 Bin(5,0.1) 精确枚举（连续 2 步确认 p_confirm=p_single^2，独立性定理 "
                        f"W≥3s），全历史零假设期望反应点 0.023 个——触发即代表极端结构突变"
                        f"（如数字饥饿/垄断级异常），但只作观察定位登记，不构成模式断言、"
                        f"不动作、不改生产；任何利用须经同窗对称对照 + 跨部署样本外 R2 守门。"
                    ),
                    confidence_level=0.55,
                    reasoning=(
                        "零假设精确枚举: p_single(5,4)=5.498e-4, p_confirm=3.023e-7 "
                        "(scripts/stacked_reactive_param_design.py)"
                    ),
                    source_metrics={
                        "action": "observe_window_drift_reactive",
                        "position": rd["position"],
                        "digit": rd["digit"],
                        "reactive_period": rd["reactive_period"],
                        "direction": rd["direction"],
                        "peak_abs_d": rd["peak_abs_d"],
                        "run_len": rd["run_len"],
                    },
                )
            )
        bl15 = (insight15.get("iid_baseline") or {}) if insight15.get("available") else {}
        for rd in fast15:
            sugs.append(
                OptimizationSuggestion(
                    category="window_drift_30",
                    priority=SuggestionPriority.REGULAR,
                    title=(
                        f"窗口漂移快读(W=15) [{rd['position']}·数字{rd['digit']}] "
                        f"末15期 {rd['counts_last']} 次 vs 前15期 {rd['counts_prev']} 次 "
                        f"(z={rd['drift_z']}, 零假设top-1 P50={bl15.get('top1_abs_z_p50')}"
                        f"/P95={bl15.get('top1_abs_z_p95')})"
                    ),
                    description=(
                        f"【辅助观察列·仅点态】位置 {rd['position']} 数字 {rd['digit']} "
                        f"末 15 期 vs 前 15 期计数差 z={rd['drift_z']}（零假设 sd="
                        f"{bl15.get('sd_diff')} 精确枚举）。快读定位: 响应 7.5 期（W=30 "
                        f"为 15 期）；仅点、不趋势——W=15 tie 率 25.0%，趋势读数失真"
                        f"（window-size-selection-analysis §3）。诚实边界: 50 组多重比较下"
                        f"纯随机 |z|>2 期望出现 {bl15.get('expected_exceed2_of_50')} 组；"
                        f"top-1 是 50 组挑的最大值，零假设 P50={bl15.get('top1_abs_z_p50')}、"
                        f"P95={bl15.get('top1_abs_z_p95')}（MC 模拟带相关零分布）——单组读数"
                        f"不构成学到模式的断言；唯一合法判据是同窗对称对照 + 跨部署样本外。"
                        f"本读数只记录近期快变供观察, 不动作、不改生产。"
                    ),
                    confidence_level=0.50,
                    reasoning=(
                        f"W=15 零假设精确枚举: sd={bl15.get('sd_diff')}, "
                        f"50组期望|z|>2={bl15.get('expected_exceed2_of_50')}, "
                        f"top-1 P50/P95={bl15.get('top1_abs_z_p50')}/{bl15.get('top1_abs_z_p95')}"
                    ),
                    source_metrics={
                        "action": "observe_window_drift_fast15",
                        "position": rd["position"],
                        "digit": rd["digit"],
                        "counts": rd["counts"],
                        "drift_z": rd["drift_z"],
                        "window": 15,
                    },
                )
            )
        return sugs

    def _generate_polarization_state_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-02·客户诉求】偏振状态观测建议 (第 10 类 polarization_state)。

        消费 polarization_state.run_polarization_state() 落盘的 models/polarization_state.json
        （Layer D 只读读数：D3 偏振记忆 + D4 回复力总闸）。本类建议是"变化感知器"标注，
        非参数/模型调优，因此【不参与】generate_structured_suggestions 内的 NO_EDGE 降级
        （is_no_edge 仅作用于 param_sugs+model_sugs），系统不被基线预设结论限制。

        诚实纪律:
          · 只标注"短期偏振可观测 / 无记忆 / 无回复力"，不宣称边缘、不注入伪信号；
          · 仅当 Hurst 显著<0.5（回复力真实出现）才升级提示"可激活 D2 revert 分支"；
          · 任何生产裁定必须经经验回放 Wilson 门 + A/B 待命，本类只建议不动作。
        安全约束: 只读 models/polarization_state.json；缺失时惰性调用 run_polarization_state()
        自举（纯历史读 + 新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。

        【2026-09-09·C2】与 D2 同一缺陷修复：原文判据 ``if not os.path.exists(_STATE_PATH)``
        只判存在、不判新鲜度，09-02 08:24 落盘的 7709 期读数被一路消费到 7716 期。
        现改为「缺失 或 老化超阈值」才重算；阈值 env: PL5_POLARIZATION_MAX_AGE_DAYS（默认 1 天，
        实测单次重算 41.2 秒，日循环内可接受）。
        """
        sugs: list[OptimizationSuggestion] = []
        state = None
        try:
            import json as _json
            import os as _os

            from src.core.analysis import d2_reeval_policy as _pol_policy
            from src.core.analysis.polarization_state import (
                _STATE_PATH,
                run_polarization_state,
            )

            # 【2026-09-09·C2】与 D2 同一缺陷：原判据只判文件存在、从不判新鲜度，
            # 09-02 08:24 落盘的 7709 期偏振读数被一路消费到 7716 期。改为
            # 「缺失 或 老化超阈值」才重算；阈值 env: PL5_POLARIZATION_MAX_AGE_DAYS（默认 1 天）。
            # 实测单次重算 41.2 秒，日循环内可接受。
            _pol_stale, _pol_age, _pol_max = _pol_policy.is_stale(
                _STATE_PATH,
                _pol_policy.ENV_POLARIZATION_MAX_AGE_DAYS,
                _pol_policy.DEFAULT_POLARIZATION_MAX_AGE_DAYS,
            )
            if _pol_stale:
                logger.info(
                    f"[自学习] 偏振状态重算触发: 老化={_pol_age} 天 > 阈值 {_pol_max} 天"
                    if _pol_age is not None else "[自学习] 偏振状态重算触发: state 缺失"
                )
                run_polarization_state()
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 偏振状态读取/自举失败(非致命): {e}")
            return sugs
        if not state or not state.get("ok"):
            return sugs

        summ = state.get("summary", {}) or {}
        verdict = summ.get("restoring_force_verdict", "")
        vr = summ.get("vr_q10_mean")
        hurst = summ.get("hurst_mean")
        has_mem = bool(summ.get("polarization_has_memory", False))

        # 主标注：零假设参照下常态 = 无回复力（高置信如实报告，非伪增益）
        title = "偏振状态: 短期可观测 / 无记忆 / 无回复力（零假设参照常态）"
        desc = (
            f"Layer D 读数: 回复力总闸 verdict={verdict}; VR(q=10)均值={vr}, Hurst(R/S)均值={hurst}; "
            f"偏振记忆={'有可利用时间窗' if has_mem else '无(可利用窗宽=0)'}。"
            f"结论: 短期出号偏振可被观测(见 structural_break_state)，但长期拉回仅是稀释(√n 增长)而非回复力，"
            f"故 revert 方向无可预判边缘——作为变化感知器如实标注，不宣称边缘、不注入伪信号。"
        )
        conf = 0.85
        if has_mem:
            # 记忆本身≠可获利边缘，须经 D2 方向裁决 + OOS + FDR 双门
            title = "偏振状态: 检出偏振记忆（可利用时间窗>0，待 D2 裁决）"
            desc = (
                f"块级 ACF 显示偏振可持续(horizon>0)，但回复力总闸仍 verdict={verdict}。"
                f"记忆本身≠可获利边缘，须经 D2 方向裁决(revert/momentum/regime) + OOS + FDR 双门裁定。"
            )
            conf = 0.55
        if isinstance(hurst, (int, float)) and hurst < 0.45:
            # 回复力真实出现的罕见情形：升级提示，但仍只建议不动作
            title = f"偏振状态: Hurst={hurst}<0.5 回复力疑似出现（可激活 D2 revert 分支）"
            desc = (
                f"R/S Hurst={hurst} 显著<0.5，累积偏离呈反持续(真实回复力)。此为 Layer D 设计的"
                f"激活条件：建议经 D2 方向裁决确认 revert 分支，再走经验回放 Wilson 门 + A/B 待命落地。"
                f"当前仅标注，不动作。"
            )
            conf = 0.70
        sugs.append(
            OptimizationSuggestion(
                category="polarization_state",
                priority=SuggestionPriority.REGULAR,
                title=title,
                description=desc,
                confidence_level=conf,
                reasoning=f"Layer D 读数: verdict={verdict}, vr={vr}, hurst={hurst}, mem={has_mem}",
                source_metrics={
                    "restoring_force_verdict": verdict,
                    "vr_q10_mean": vr,
                    "hurst_mean": hurst,
                    "polarization_has_memory": has_mem,
                },
            )
        )
        return sugs

    def _generate_direction_arbiter_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-02·客户诉求】方向裁决建议 (第 11 类 direction_arbiter)。

        消费 direction_arbiter.run_direction_arbiter() 落盘的 models/direction_arbiter_state.json
        （Layer D · D2 方向判别器：revert/momentum/drift 三方向 walk-forward OOS + 置换 + FDR-BH）。
        本类与 polarization_state 同类——是"变化感知器"标注，非 param/model 调优，
        【不入】 generate_structured_suggestions 的 is_no_edge 降级循环，系统不被基线预设结论限制。

        诚实纪律:
          · 三方向任一 FDR 通过 -> 标注"检出可预判方向(N)"并提示交 D5 + 经验回放 Wilson 门；
          · 全部未达准入门(FDR 0/45) -> 高置信标注"无方向边缘·未达准入门即不提权"，不宣称边缘、不注入伪信号；
          · 关键证据 hot|fire≈0.10(=均匀) 证明 drift 检出的"热 digit"不持续 -> 无体制漂移可获利。
        安全约束: 只读 models/direction_arbiter_state.json；缺失时惰性调用 run_direction_arbiter()
        自举（纯只读+新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。

        【2026-09-09·C2+C3 重算触发改造】原惰性自举条件是
        ``if not os.path.exists(_STATE_PATH): run_direction_arbiter()`` ——
        **只判文件存在、从不判新鲜度**。实测后果：2026-09-02 08:37:46 落盘的 7709 期裁决，
        在数据已到 7716 期时仍被消费，连续 7 天零重算。现改为三条触发路径：
          · bootstrap       —— state 缺失（保持原行为）；
          · stale           —— 裁决老化超过阈值（默认 1 天，实测单次重算仅 40.5 秒）；
                               阈值可用 env PL5_DIRECTION_ARBITER_MAX_AGE_DAYS 覆盖；
          · structural_break—— 结构断点监视器检出新断点（签名变化）时**强制**重算，不等老化。
        """
        sugs: list[OptimizationSuggestion] = []
        state = None
        _reeval_meta: dict = {}
        _recomputed_now = False
        _trigger = ""
        try:
            import json as _json
            import os as _os

            from src.core.analysis import d2_reeval_policy as _policy
            from src.core.analysis.direction_arbiter import (
                _STATE_PATH,
                run_direction_arbiter,
            )

            # 【C2+C3】决策与执行分离：判据集中在 d2_reeval_policy，本处只负责"跑不跑"。
            _decision = _policy.decide_recompute(_STATE_PATH)
            _trigger = str(_decision.get("trigger") or "")
            if _decision.get("need_recompute"):
                _recomputed_now = True
                logger.info(f"[自学习] D2 重算触发: {_decision.get('reason')}")
                run_direction_arbiter(trigger=_trigger)
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
            # 【C4】累计重估元数据（跨时间多重比较的**暴露**，非校正）。
            # 旧版 state 没有 reevaluation 段 -> 空 dict -> 一律按 0/None 兜底，不得报错。
            if state:
                _reeval_meta = state.get("reevaluation") if isinstance(state.get("reevaluation"), dict) else {}
                _n_reev = _policy.safe_int(_reeval_meta.get("n_reevaluations"), 0)
                _n_pass_cum = _policy.safe_int(_reeval_meta.get("n_drift_fdr_pass_cumulative"), 0)
                _n_tests_now = _policy.safe_int(state.get("n_tests"), 45)
                _first_at = _reeval_meta.get("first_generated_at") or "未知"
                _last_at = _reeval_meta.get("last_reevaluated_at") or "未知"
                _reeval_txt = (
                    f"【跨时间重估历史·C4】本结论为第 {_n_reev} 次重估(首裁 {_first_at}, "
                    f"最近重估 {_last_at}, 本次触发={_trigger or '复用现有裁决'})，"
                    f"历次重估中 drift 方向 FDR 累计通过 {_n_pass_cum} 次；"
                    f"累计检验机会 ≈ {_n_tests_now}×{_n_reev} = {_n_tests_now * _n_reev} 次。"
                    f"D2 内部 FDR-BH+置换仅控制单次重算内的 FPR，不控制跨时间反复重测的累计 FPR——"
                    f"该计数仅如实暴露供判断，未用作任何阈值/alpha 校正参数。"
                )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 方向裁决读取/自举失败(非致命): {e}")
            return sugs
        if not state or not state.get("ok"):
            return sugs

        any_edge = bool(state.get("any_edge"))
        n_pass = int(state.get("n_fdr_pass", 0))
        n_tests = int(state.get("n_tests", 0))
        drift_pass = bool(state.get("drift_direction_passed"))
        verdict = state.get("verdict", "")

        if any_edge:
            title = f"方向裁决: 检出可预判方向 (FDR 通过 {n_pass}/{n_tests})"
            desc = (
                f"D2 方向判别器在 {n_tests} 项检验中 FDR 通过 {n_pass} 项 -> 存在可预判方向。"
                f"其中 drift 方向={'通过' if drift_pass else '未通过'}。按设计交 D5(regime_exploiter)"
                f"+ 经验回放 Wilson 门 + A/B 待命裁决，当前仅标注，不动作。{_reeval_txt}"
            )
            conf = 0.70
        else:
            title = "方向裁决: revert/momentum/drift 三方向均未达准入门（无方向边缘·未达准入门即不提权）"
            desc = (
                f"D2 在 {n_tests} 项检验 FDR 通过 {n_pass} 项：三方向 OOS Top-8 命中全在 0.79~0.81(紧贴 0.80 基线)，"
                f"最小原始 p 经 BH 校正后仍不显著。关键证据 drift 分支 hot|fire≈0.10(=均匀) 证明检出的"
                f"『热 digit』不持续 -> 无体制漂移可获利。结论: 短期偏振方向无任何可预判边缘，"
                f"作为变化感知器如实标注，不宣称边缘、不注入伪信号（未达准入门即不提权；"
                f"非判定该方向为噪声）。{_reeval_txt}"
            )
            conf = 0.90
        sugs.append(
            OptimizationSuggestion(
                category="direction_arbiter",
                priority=SuggestionPriority.REGULAR,
                title=title,
                description=desc,
                confidence_level=conf,
                reasoning=(
                    f"D2 verdict={verdict}, FDR通过={n_pass}/{n_tests}, drift通过={drift_pass}, "
                    f"第 {_n_reev} 次重估(触发={_trigger or '复用现有裁决'}), drift累计通过={_n_pass_cum} 次"
                ),
                source_metrics={
                    "any_edge": any_edge,
                    "n_fdr_pass": n_pass,
                    "n_tests": n_tests,
                    "drift_direction_passed": drift_pass,
                    "n_reevaluations": _n_reev,
                    "n_drift_fdr_pass_cumulative": _n_pass_cum,
                    "last_trigger": _trigger,
                    "recomputed_this_round": _recomputed_now,
                },
            )
        )
        return sugs

    def _generate_local_state_kinetics_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-10·客户范式修订】局部状态条件动能读数建议 (第 13 类 local_state_kinetics)。

        ⛔ 与第 1~12 类的根本差别：本类**不做任何显著性裁决、不产出 NO_EDGE、
        不把出现的信号判定为噪声/伪信号**，也不做回溯性验证来否决信号。
        它只把「当前局部模式」在历史**同状态签名**类比集上的**条件分布与波动范围**
        如实标注出来，回答：**当下这个模式的动能是否还具备延续条件**。

        客户原话要点（2026-09-10）：
          · 信号只对**当前**开奖数据的变化趋势有效；
          · 不得用回溯性验证否决信号；
          · 若要回溯对照，只能针对「某模式的极值变化逻辑」检测它的**波动范围**。

        安全约束:
          · 只读：调 `local_state_kinetics.compute_lsk()`（纯历史读，仅写 logs/）；
          · 不碰 latest.json / *.pkl / 任何生产状态文件，不接生产主链；
          · **永不 auto_apply**（本类无动作可施，纯读数标注），仅入台账供报告/人工查阅；
          · 失败返回空列表（非致命）。
        """
        sugs: list[OptimizationSuggestion] = []
        try:
            from src.core.analysis.local_state_kinetics import compute_lsk

            res = compute_lsk()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] LSK 读数生成失败(非致命): {e}")
            return sugs
        if not isinstance(res, dict) or res.get("status") != "OK":
            return sugs

        pw = "W%d" % int(res["config"]["primary_window"])
        for r in res.get("results", []):
            for s in r.get("signatures", []):
                n = int(s.get("analogue_n", 0) or 0)
                if n <= 0:
                    continue
                kin = ((s.get("kinetics") or {}).get(pw)) or {}
                dist = kin.get("cond_dist") or {}
                fd = s.get("forward_dist") or {}
                cont = s.get("continuation") or {}

                pos, feat = r.get("position"), r.get("feature")
                state, run = s.get("state"), s.get("current_run")
                kin_now = kin.get("kinetic_now")
                pct = kin.get("percentile_now")
                band = kin.get("band")
                sat = cont.get("satisfied")
                sat_txt = (
                    "满足(动能仍在同类状态高位)"
                    if sat is True
                    else ("不满足(动能已回落至同类状态中低位)" if sat is False else "样本不足, 仅描述")
                )
                pct_txt = ("%.0f%%" % (pct * 100)) if isinstance(pct, (int, float)) else "NA"

                desc = (
                    f"状态签名 {pos}/{feat} 状态={state} 连长={run}(类比 n={n})。"
                    f"动能({pw})当前={kin_now}, 在同类状态条件分布中处 {pct_txt} 分位 [{band}]。"
                    f"条件分布 P10={dist.get('p10')} P50={dist.get('p50')} P90={dist.get('p90')}"
                    f"(min={dist.get('min')} max={dist.get('max')}, 带宽={dist.get('band_width')})。"
                    f"后续 {s.get('forward_k')} 期波动范围 P10={fd.get('p10')} P50={fd.get('p50')} "
                    f"P90={fd.get('p90')}(std={fd.get('std')})。"
                    f"延续条件(动能≥P75={cont.get('threshold')}): {sat_txt}。"
                    f"【本条为描述性读数: 非真伪判定、不含否决型裁定、不作否决依据】"
                )
                sugs.append(
                    OptimizationSuggestion(
                        category="local_state_kinetics",
                        priority=SuggestionPriority.REGULAR,
                        title=(
                            f"LSK 读数: {pos}/{feat} 状态={state} 连长={run} → "
                            f"动能分位 {pct_txt} [{band}], 延续条件{sat_txt}"
                        ),
                        description=desc,
                        confidence_level=0.50,
                        reasoning=(
                            f"条件类比(同签名 n={n}): kin={kin_now} pct={pct_txt} band={band}; "
                            f"延续={sat}; 波动带宽={dist.get('band_width')}; "
                            f"fwd_k={s.get('forward_k')} std={fd.get('std')}"
                        ),
                        source_metrics={
                            "position": pos,
                            "feature": feat,
                            "state": state,
                            "min_run": s.get("min_run"),
                            "current_run": run,
                            "analogue_n": n,
                            "kinetic_window": pw,
                            "kinetic_now": kin_now,
                            "percentile_now": pct,
                            "band": band,
                            "cond_dist": dist,
                            "forward_k": s.get("forward_k"),
                            "forward_dist": fd,
                            "continuation_satisfied": sat,
                            "verdict_style": "descriptive",
                        },
                    )
                )
        return sugs

    def _generate_regime_exploiter_suggestions(self) -> list[OptimizationSuggestion]:
        """【2026-09-02·客户诉求】体制切换利用建议 (第 12 类 regime_exploiter)。

        消费 regime_exploiter.run_regime_exploiter() 落盘的 models/regime_exploiter_state.json
        （Layer D · D5 体制切换利用，门控休眠）。本类与 changepoint_insight 同类——仅建议不动作。

        门控纪律:
          · 仅当 D2 drift 方向 FDR 通过(regime_exploiter.active=True)才产出"候选 Top-8 覆盖"建议，
            且该建议须经经验回放 Wilson 门 + A/B 待命才落地，本类不写任何生产权重/top_k；
          · 当前 D2 drift 未通过 -> 模块休眠、candidates=[] -> 本方法**返回空列表**(不制造噪声)。
        安全约束: 只读 models/regime_exploiter_state.json；缺失时惰性调用 run_regime_exploiter()
        自举（纯只读+新文件写，不碰 latest.json/pkl），失败则空列表(非致命)。

        【2026-09-09·C1-b】原文同为"存在即不重算"。此处除老化阈值外再加一条**上游联动**：
        D5 是 D2 裁决的纯函数，D2 一旦重算，D5 即便未老化也必须同步刷新，否则每日报告的
        reason 仍是旧值（C1 动态文案就白改了）。休眠态刷新开销极小（只读 D2 state，不跑置换）。
        阈值 env: PL5_REGIME_EXPLOITER_MAX_AGE_DAYS（默认 1 天）。
        """
        sugs: list[OptimizationSuggestion] = []
        state = None
        try:
            import json as _json
            import os as _os

            from src.core.analysis import d2_reeval_policy as _reg_policy
            from src.core.analysis.direction_arbiter import (
                _STATE_PATH as _ARB_STATE_PATH,
            )
            from src.core.analysis.regime_exploiter import (
                _STATE_PATH,
                run_regime_exploiter,
            )

            # 【2026-09-09·C1-b】原文同 D2 的"存在即不重算"缺陷。此处额外加一条：
            # D5 是 D2 裁决的**纯函数**，D2 一旦重算，即便 D5 自身未老化也必须跟着刷新，
            # 否则每日报告里看到的仍是 09-02 的旧 reason —— C1 的动态文案就白改了。
            # D5 休眠态开销极小（只读 D2 state，不跑置换），刷新成本可忽略。
            # 阈值 env: PL5_REGIME_EXPLOITER_MAX_AGE_DAYS（默认 1 天）。
            _reg_stale, _reg_age, _reg_max = _reg_policy.is_stale(
                _STATE_PATH,
                _reg_policy.ENV_REGIME_EXPLOITER_MAX_AGE_DAYS,
                _reg_policy.DEFAULT_REGIME_EXPLOITER_MAX_AGE_DAYS,
            )
            if not _reg_stale and _reg_policy.upstream_newer(_STATE_PATH, _ARB_STATE_PATH):
                _reg_stale = True
                logger.info("[自学习] 体制利用重算触发: 上游 D2 裁决已更新 -> D5 同步刷新")
            if _reg_stale:
                run_regime_exploiter()
            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _fh:
                    state = _json.load(_fh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[自学习] 体制利用读取/自举失败(非致命): {e}")
            return sugs
        if not state or not state.get("ok"):
            return sugs
        if not state.get("active"):
            # 休眠态：不制造噪声（诚实纪律，与 changepoint_insight 无事件时空列表一致）
            return sugs
        for c in state.get("candidates", []):
            pos = c.get("position")
            W = c.get("window")
            hot = c.get("hot_digit")
            top8 = c.get("candidate_top8")
            sugs.append(
                OptimizationSuggestion(
                    category="regime_exploiter",
                    priority=SuggestionPriority.REGULAR,
                    title=f"体制覆盖候选 [{pos}@W{W}]: 热 digit={hot} -> 候选 Top-8={top8}",
                    description=(
                        f"D2 drift 方向 FDR 通过 -> D5 活跃态产出候选：位置 {pos} 窗口 {W} 检出 trailing-R "
                        f"热 digit={hot}，候选 Top-8 覆盖={top8}。诚实边界: 此为候选建议，绝不写生产权重；"
                        f"是否真正落地须经经验回放跨部署 Wilson 下界门 + A/B 待命裁决。"
                    ),
                    confidence_level=0.60,
                    reasoning=f"D5 active, gate=D2.drift_fdr_pass, hot={hot}, freq={c.get('trailing_freq')}",
                    source_metrics={
                        "action": "regime_top8_candidate",
                        "position": pos,
                        "window": W,
                        "hot_digit": hot,
                        "candidate_top8": top8,
                    },
                )
            )
        return sugs

    def generate_knowledge_brief(self) -> dict[str, Any]:
        """【2026-09-01·客户诉求】智能体知识简报 — "我都知道什么、我得出什么结论"。

        汇聚 9 个知识源为一份跨周期积累的统一简报(只读聚合 + 原子落盘):
          1. 绩效现状   : learning_history 的 Top-8 序列 + 近期评估 + 趋势/告警
          2. 建议库     : 结构化建议历史统计(产出/采纳/未达准入门) + 当前未决建议
          3. 参数基线   : 参数护栏基线与当前值的偏离
          4. 经验回放   : merit_ledger 各维度可信结论(by_model/by_strategy)
          5. 变化点台账 : open 事件 / 突破口候选(changepoint_ledger)
          6. 元选择器   : 知识图谱 capability3 最新 verdict(meta_selection_ledger 尾行)
          7. 偏振状态   : Layer D 只读读数(polarization_state.json: D3 记忆 + D4 回复力总闸)
          8. 方向裁决   : Layer D 只读读数(direction_arbiter.json: revert/momentum/drift 三方向 FDR)
          9. 体制利用   : Layer D 只读读数(regime_exploiter.json: D5 门控态/候选覆盖)

        产出: logs/agent_knowledge_brief.json (原子写) + 返回 dict(供报告/日志消费)。
        设计纪律: 纯只读聚合, 不改任何生产状态; 任何子源缺失都降级为 null 而非失败。
        """
        brief: dict[str, Any] = {
            "schema_version": "1.0",
            "generated_at": now_utc8().isoformat(timespec="seconds"),
            "performance": None,
            "suggestions": None,
            "param_baseline": None,
            "experience_replay": None,
            "changepoint": None,
            "meta_selection": None,
            "polarization": None,
            "direction": None,
            "regime": None,
            "conclusions": [],
        }

        # 1) 绩效现状
        try:
            perf = self.evaluate_recent_performance(window=10)
            mk = self._mk_trend_recent()
            alert = self.check_performance_alert()
            brief["performance"] = {
                "recent_window": perf,
                # 【C-20 修复 2026-09-07】MK 检验返回键为 "trend"（非 "direction"），
                # 旧取值恒为 None，导致知识简报趋势方向永久丢失。
                "trend": {
                    "direction": mk.get("trend"),
                    "p_value": mk.get("p_value"),
                    "tau": mk.get("tau"),
                    "significance": mk.get("significance"),
                },
                "alert_level": (alert or {}).get("level"),
                "alert_message": (alert or {}).get("message"),
            }
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 绩效聚合失败(降级): {e}")

        # 2) 建议库
        try:
            stats = self.get_suggestion_statistics()
            brief["suggestions"] = {"statistics": stats}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 建议库聚合失败(降级): {e}")

        # 3) 参数基线偏离
        try:
            baseline = self._load_param_baseline()
            if baseline:
                brief["param_baseline"] = {
                    k: v for k, v in baseline.items() if k != "updated_at"
                }
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 参数基线聚合失败(降级): {e}")

        # 4) 经验回放 merit
        try:
            _mr = Path(__file__).resolve().parent.parent.parent / "logs" / "experience_replay" / "merit_ledger.json"
            if _mr.exists():
                brief["experience_replay"] = json.loads(_mr.read_text(encoding="utf-8"))
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 经验回放聚合失败(降级): {e}")

        # 5) 变化点台账
        try:
            from src.core.analysis.changepoint_ledger import get_changepoint_insight

            brief["changepoint"] = get_changepoint_insight()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 变化点聚合失败(降级): {e}")

        # 6) 元选择器最新裁定
        try:
            _ml = Path(__file__).resolve().parent.parent.parent / "logs" / "meta_selection_ledger.jsonl"
            if _ml.exists():
                _lines = [ln for ln in _ml.read_text(encoding="utf-8").splitlines() if ln.strip()]
                if _lines:
                    brief["meta_selection"] = json.loads(_lines[-1])
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 元选择器聚合失败(降级): {e}")

        # 7) 偏振状态 (Layer D 只读读数)
        try:
            import json as _json
            import os as _os

            from src.core.analysis.polarization_state import _STATE_PATH

            if _os.path.exists(_STATE_PATH):
                with open(_STATE_PATH, "r", encoding="utf-8") as _pfh:
                    brief["polarization"] = _json.load(_pfh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 偏振状态聚合失败(降级): {e}")

        # 8) 方向裁决 (Layer D · D2)
        try:
            import json as _json
            import os as _os

            from src.core.analysis.direction_arbiter import _STATE_PATH as _ARB_PATH

            if _os.path.exists(_ARB_PATH):
                with open(_ARB_PATH, "r", encoding="utf-8") as _afh:
                    brief["direction"] = _json.load(_afh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 方向裁决聚合失败(降级): {e}")

        # 9) 体制利用 (Layer D · D5)
        try:
            import json as _json
            import os as _os

            from src.core.analysis.regime_exploiter import _STATE_PATH as _REG_PATH

            if _os.path.exists(_REG_PATH):
                with open(_REG_PATH, "r", encoding="utf-8") as _rfh:
                    brief["regime"] = _json.load(_rfh)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 体制利用聚合失败(降级): {e}")

        # 结论提炼（人可读的"我认为"）
        try:
            _c = brief["conclusions"]
            _p = brief.get("performance") or {}
            _rw = (_p.get("recent_window") or {})
            if _rw.get("count"):
                _acc = _rw.get("accuracy")
                # 【O-104 2026-10-23】命中率必须带「有效样本量 + 95%CI + z + 判定」，
                # 否则 0.768 与 0.80 的 3.2pp 差会被误读为真实退化（实际 |z|<1.2，纯噪声）。
                _z = _rw.get("z")
                _ne = _rw.get("n_eff")
                _lo, _hi = _rw.get("ci_low"), _rw.get("ci_high")
                _vd = _rw.get("verdict") or "UNKNOWN"
                _tp = _rw.get("trend_p")
                _tr = _rw.get("trend") or "unknown"
                if _rw.get("trend_significant") is False and _tr in ("improving", "declining"):
                    _tr = (f"{_tr}(未显著 p={_tp:.3f})" if isinstance(_tp, float) and _tp == _tp
                           else f"{_tr}(未显著)")
                _nums = all(isinstance(x, float) and x == x for x in (_z, _lo, _hi))
                if _nums:
                    _seg = (f"近 {_rw.get('count')} 期 Top-8 命中率均值 {_acc:.4f}"
                            f"（基线 0.80，有效 n={_ne}，95%CI {_lo:.3f}~{_hi:.3f}"
                            f"，z={_z:+.2f} ⇒ {_vd}）")
                else:
                    _seg = f"近 {_rw.get('count')} 期 Top-8 命中率均值 {_acc:.4f}（基线 0.80）"
                _mn, _mx = _rw.get("min"), _rw.get("max")
                _rng = (f"窗口极差 {_mn:.4f}~{_mx:.4f}"
                        if isinstance(_mn, (int, float)) and isinstance(_mx, (int, float))
                        else "窗口极差 n/a")
                _c.append(f"{_seg}；趋势 {_tr}（{_rng}）")
            _mr = (brief.get("experience_replay") or {}).get("by_model") or {}
            _credible = [m for m, v in _mr.items() if v.get("credible")]
            if _credible:
                _c.append(f"经验回放判定可信模型: {', '.join(sorted(_credible))}")
            _cp = (brief.get("changepoint") or {})
            if _cp.get("open_events"):
                _c.append(
                    f"变化点观测中: {len(_cp['open_events'])} 个事件未关闭"
                    + (f"；突破口候选 {len(_cp.get('breakthrough_candidates', []))} 个" if _cp.get("breakthrough_candidates") else "")
                )
            _ps = (brief.get("polarization") or {})
            _ps_sum = _ps.get("summary") or {}
            if _ps_sum:
                _c.append(
                    f"偏振状态(Layer D): {_ps_sum.get('restoring_force_verdict')}"
                    f"（VR(q=10)={_ps_sum.get('vr_q10_mean')}, Hurst={_ps_sum.get('hurst_mean')}, "
                    f"记忆={'有' if _ps_sum.get('polarization_has_memory') else '无'}）"
                )
            _arb = (brief.get("direction") or {})
            if _arb.get("verdict"):
                _c.append(
                    f"方向裁决(D2): {_arb.get('verdict')}"
                    f"（FDR通过={_arb.get('n_fdr_pass')}/{_arb.get('n_tests')}, "
                    f"drift方向={'通过' if _arb.get('drift_direction_passed') else '未通过'}）"
                )
            _reg = (brief.get("regime") or {})
            if _reg:
                _c.append(
                    f"体制利用(D5): {'活跃' if _reg.get('active') else '休眠'}"
                    f"（gate={_reg.get('gate')}；{_reg.get('reason')}）"
                )
            _ms = (brief.get("meta_selection") or {})
            if _ms.get("verdict"):
                _c.append(f"知识图谱元选择器最新裁定: {_ms.get('verdict')}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 结论提炼失败(降级): {e}")

        try:
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(
                str(Path(__file__).resolve().parent.parent.parent / "logs" / "agent_knowledge_brief.json"),
                brief,
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[知识简报] 落盘失败(非阻断): {e}")
        return brief
