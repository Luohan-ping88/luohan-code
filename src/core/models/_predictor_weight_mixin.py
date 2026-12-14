"""增强预测器「RL 状态 / 融合权重 / 奖励反馈」Mixin。

自 ``enhanced_predictor.py`` 机械迁出（大文件门禁拆分，仅搬运不改逻辑）。
运行时通过 ``EnhancedPL5Predictor(WeightOptimizationMixin)`` 继承。
"""
import inspect
import json
import os
import time
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def is_rl_experimental_enabled() -> bool:
    """RL 模块实验性门控：设置 PL5_RL_EXPERIMENTAL=true 启用（默认关闭）。"""
    return os.environ.get("PL5_RL_EXPERIMENTAL", "false").lower() == "true"


class WeightOptimizationMixin:
    """从 src/core/models/enhanced_predictor.py 机械迁出，仅搬运不改逻辑。"""

    def _build_rl_state(
        self, features: np.ndarray, p_stacking: np.ndarray, p_hmm: np.ndarray, p_copula: np.ndarray
    ) -> np.ndarray:
        """构建增强RL状态向量 V3 - 高信息密度状态表示（128维）

        状态向量组成:
        [0:30)    特征空间 (压缩到前30维主特征)
        [30:40)   Stacking模型概率分布 (10维)
        [40:50)   HMM模型概率分布 (10维)
        [50:60)   Copula模型概率分布 (10维)
        [60:64)   各模型置信度指标 (4维): max_proba each model
        [64:68)   各模型预测熵 (4维)
        [68:76)   模型间一致性/分歧度 (8维):
                  - 两两预测相关系数(6维) + 预测标签一致性(1维) + 概率方差(1维)
        [76:88)   增强近期表现特征 (12维):
                  - 近10次平均奖励、近10次奖励趋势、近10次命中率
                  - 近期最优模型索引(4维one-hot)
                  - 近5次/近20次滚动命中率对比
                  - 奖励加速度（二阶导数）
        [88:96)   权重分布统计 (8维):
                  - 权重熵、均值、标准差、偏度、最大值、最小值、权重动量方向、权重变化率
        [96:106)  位置级表现特征 (10维):
                  - 5个位置的近期命中one-hot编码 + 5个位置的模型偏好差异
        [106:116) 时间衰减表现 (10维):
                  - 指数加权移动平均(EWMA)奖励(不同半衰期4维)
                  - 近期连续命中/失误streak(2维)
                  - 全局表现分位数(2维)
                  - 表现波动性指标(2维)
        [116:124) 模型置信度方差 (8维):
                  - 各模型在所有位置的置信度标准差(4维)
                  - 各模型置信度的位置间极差(4维)
        [124:128) 跨模型分歧深度 (4维):
                  - 预测标签的投票熵、最大概率差异、次优概率比、预测集中度
        """
        feature_part = (
            features[:30] if len(features) >= 30 else np.pad(features, (0, 30 - len(features)))
        )

        model_probas = np.concatenate([p_stacking[:10], p_hmm[:10], p_copula[:10]])

        confidence_features = np.array(
            [
                np.max(p_stacking),
                np.max(p_hmm),
                np.max(p_copula),
                np.max((p_stacking + p_hmm + p_copula) / 3),
            ]
        )

        entropy_features = np.array(
            [
                -np.sum(p_stacking * np.log(p_stacking + 1e-12)),
                -np.sum(p_hmm * np.log(p_hmm + 1e-12)),
                -np.sum(p_copula * np.log(p_copula + 1e-12)),
                -np.sum(
                    ((p_stacking + p_hmm + p_copula) / 3)
                    * np.log((p_stacking + p_hmm + p_copula) / 3 + 1e-12)
                ),
            ]
        ) / np.log(10)

        all_preds = [np.argmax(p_stacking), np.argmax(p_hmm), np.argmax(p_copula)]
        agreement_features = np.zeros(8)
        proba_matrix = np.stack([p_stacking[:10], p_hmm[:10], p_copula[:10]])
        idx = 0
        for i in range(3):
            for j in range(i + 1, 3):
                corr = np.corrcoef(proba_matrix[i], proba_matrix[j])[0, 1]
                if not np.isnan(corr):
                    agreement_features[idx] = corr
                idx += 1
        mode_pred = max(set(all_preds), key=all_preds.count)
        agreement_features[6] = sum(1 for p in all_preds if p == mode_pred) / 3
        agreement_features[7] = np.var(proba_matrix.mean(axis=0))

        # 【M-17】原为 12 维，而 model_idx_map 只登记了 4 个模型（缺 mamba / itransformer）：
        # 当近期最优模型是这两者时，下方 `if best_model in model_idx_map` 不成立，
        # 指示器被静默丢弃——RL 状态里"哪个模型表现最好"这一信息直接缺失。
        # 扩展为 13 维：0~2 表现统计 / 3~8 六模型 one-hot / 9~10 命中率 / 11~12 一阶二阶导数。
        # 为保持 state 总维数仍为 128（超出会被 `state[:128]` 截断），
        # 下方 model_confidence_variance 由 8 收缩为 6（原 3、7 号下标从未被写入）。
        recent_perf = np.zeros(13)
        if self._rewards_history:
            recent_rewards = self._rewards_history[-10:]
            recent_perf[0] = np.mean(recent_rewards)
            if len(recent_rewards) >= 2:
                recent_perf[1] = (recent_rewards[-1] - recent_rewards[0]) / len(recent_rewards)
            hits = [r for r in recent_rewards if r > 0.5]
            recent_perf[2] = len(hits) / max(len(recent_rewards), 1)

            if self._model_performance_history:
                avg_perfs = {
                    m: (np.mean(h) if h else 0.0)
                    for m, h in self._model_performance_history.items()
                }
                best_model = max(avg_perfs, key=avg_perfs.get)
                model_idx_map = {
                    "stacking": 0,
                    "hmm": 1,
                    "copula": 2,
                    "bsts": 3,
                    "mamba": 4,
                    "itransformer": 5,
                }
                if best_model in model_idx_map:
                    recent_perf[3 + model_idx_map[best_model]] = 1.0

            if len(self._rewards_history) >= 5:
                recent_perf[9] = len([r for r in self._rewards_history[-5:] if r > 0.5]) / 5.0
            if len(self._rewards_history) >= 20:
                recent_perf[10] = len([r for r in self._rewards_history[-20:] if r > 0.5]) / 20.0

            if len(recent_rewards) >= 3:
                first_deriv = (recent_rewards[-1] - recent_rewards[-3]) / 2
                if len(recent_rewards) >= 5:
                    second_deriv = (first_deriv - (recent_rewards[-3] - recent_rewards[-5]) / 2) / 2
                    recent_perf[11] = np.clip(second_deriv, -1.0, 1.0)
                    recent_perf[12] = np.clip(first_deriv, -1.0, 1.0)

        # 【2026-08-21 修复】current_weights 原为 list, `+ 1e-12` 会抛 TypeError(list+float);
        # 且权重熵按 log(4) 归一化(旧 4 模型假设)。改 np.array + log(len) 自适应 6 模型。
        current_weights = np.array(list(self.weights.values()), dtype=float)
        weight_entropy = -np.sum(current_weights * np.log(current_weights + 1e-12))
        weight_mean = np.mean(current_weights)
        weight_std = np.std(current_weights)
        weight_skewness = 0.0
        if weight_std > 1e-8:
            weight_skewness = np.mean(((current_weights - weight_mean) / weight_std) ** 3)

        prev_weights = getattr(self, "_prev_weights", current_weights)
        weight_momentum = current_weights - np.asarray(prev_weights, dtype=float)
        weight_change_rate = np.linalg.norm(weight_momentum) / (
            np.linalg.norm(np.asarray(prev_weights, dtype=float)) + 1e-8
        )
        self._prev_weights = current_weights.copy()

        weight_dist_features = np.array(
            [
                weight_entropy / np.log(len(current_weights)),
                weight_mean,
                weight_std,
                weight_skewness,
                np.max(current_weights),
                np.min(current_weights),
                float(np.sign(weight_momentum[np.argmax(np.abs(weight_momentum))])),
                float(weight_change_rate),
            ]
        )

        position_perf = np.zeros(10)
        if self._prediction_results_cache:
            recent_cache = self._prediction_results_cache[-20:]
            for pi, pos in enumerate(POSITIONS):
                pos_hits = sum(
                    1
                    for entry in recent_cache
                    if pos in entry.get("actual", {})
                    and pos in entry.get("prediction", {})
                    and entry["actual"][pos] in entry["prediction"][pos][:3]
                )
                position_perf[pi] = pos_hits / max(len(recent_cache), 1)

            for pi, pos in enumerate(POSITIONS):
                stacking_prefers = sum(
                    1
                    for entry in recent_cache[-10:]
                    if pos in entry.get("prediction", {})
                    and len(entry["prediction"][pos]) > 0
                    and entry["prediction"][pos][0] == entry.get("actual", {}).get(pos, -1)
                ) / max(min(len(recent_cache), 10), 1)
                position_perf[5 + pi] = stacking_prefers

        time_decay_perf = np.zeros(10)
        if self._rewards_history:
            rewards_arr = np.array(self._rewards_history)
            n = len(rewards_arr)

            half_lives = [5, 15, 30, 60]
            for hi, hl in enumerate(half_lives):
                decay_factors = np.exp(-np.arange(n) * np.log(2) / hl)[::-1]
                ewma = np.sum(rewards_arr * decay_factors) / (decay_factors.sum() + 1e-12)
                time_decay_perf[hi] = ewma

            max_streak = cur_streak = 0
            for r in reversed(rewards_arr):
                if r > 0.5:
                    cur_streak += 1
                    max_streak = max(max_streak, cur_streak)
                else:
                    cur_streak = 0
            time_decay_perf[4] = min(max_streak, 10) / 10.0

            miss_streak = 0
            for r in reversed(rewards_arr):
                if r <= 0.5:
                    miss_streak += 1
                else:
                    break
            time_decay_perf[5] = min(miss_streak, 10) / 10.0

            if n >= 10:
                time_decay_perf[6] = (
                    float(np.percentile(rewards_arr[-50:], 75))
                    if n >= 50
                    else float(np.percentile(rewards_arr, 75))
                )
                time_decay_perf[7] = (
                    float(np.percentile(rewards_arr[-50:], 25))
                    if n >= 50
                    else float(np.percentile(rewards_arr, 25))
                )

            if n >= 5:
                rolling_std_5 = np.std(rewards_arr[-5:])
                rolling_std_20 = np.std(rewards_arr[-min(20, n) :])
                time_decay_perf[8] = rolling_std_5
                time_decay_perf[9] = rolling_std_20

        # 【M-17】原为 8 维，但只有 mi∈{0,1,2} 与 4+mi∈{4,5,6} 被写入，
        # 下标 3 与 7 恒为 0（纯占位）。收缩为 6 维，腾出的 2 维留给 recent_perf 扩 6 模型，
        # 保证 state 拼接后总维数仍为 128，不会触发末尾截断。
        model_confidence_variance = np.zeros(6)
        all_model_probas = {"stacking": p_stacking, "hmm": p_hmm, "copula": p_copula}
        for mi, (mname, proba) in enumerate(all_model_probas.items()):
            confidences_per_pos = []
            for _pos in POSITIONS:
                pos_hist = self._model_performance_history.get(mname, [])
                if pos_hist:
                    confidences_per_pos.append(
                        np.mean(pos_hist[-5:]) if len(pos_hist) >= 5 else np.mean(pos_hist)
                    )
                else:
                    confidences_per_pos.append(float(np.max(proba)))
            if len(confidences_per_pos) >= 2:
                model_confidence_variance[mi] = np.std(confidences_per_pos)
                model_confidence_variance[3 + mi] = np.max(confidences_per_pos) - np.min(
                    confidences_per_pos
                )

        cross_disagreement = np.zeros(4)
        vote_counts = {}
        for pred in all_preds:
            vote_counts[pred] = vote_counts.get(pred, 0) + 1
        total_votes = len(all_preds)
        vote_entropy = -sum(
            (c / total_votes) * np.log(c / total_votes + 1e-12) for c in vote_counts.values()
        )
        cross_disagreement[0] = vote_entropy / np.log(min(total_votes, 10) + 1e-12)

        max_probas = [np.max(p) for p in [p_stacking, p_hmm, p_copula]]
        cross_disagreement[1] = (max(max_probas) - min(max_probas)) / (max(max_probas) + 1e-8)

        sorted_probas = sorted(max_probas, reverse=True)
        if len(sorted_probas) >= 2:
            cross_disagreement[2] = sorted_probas[1] / (sorted_probas[0] + 1e-12)

        pred_proba_values = [
            p_stacking[np.argmax(p_stacking)],
            p_hmm[np.argmax(p_hmm)],
            p_copula[np.argmax(p_copula)],
        ]
        cross_disagreement[3] = np.sum(pred_proba_values) / (
            len(pred_proba_values) * max(pred_proba_values) + 1e-12
        )

        state = np.concatenate(
            [
                feature_part,
                model_probas,
                confidence_features,
                entropy_features,
                agreement_features,
                recent_perf,
                weight_dist_features,
                position_perf,
                time_decay_perf,
                model_confidence_variance,
                cross_disagreement,
            ]
        )

        target_dim = 128
        if len(state) < target_dim:
            state = np.pad(state, (0, target_dim - len(state)))
        return state[:target_dim]

    def apply_strategy_weights(
        self, model_weights=None, *, ensemble_method=None, feature_selection=None
    ) -> None:
        """应用深度策略优化选中的策略配置，使『策略对比驱动最终预测』真正生效。

        覆盖项：
          - model_weights: 6 模型融合权重（define_strategies 现已含 mamba/itransformer）。
            完全信任学习/策略产出的权重，不再对任何单一模型做 INFO_CAP 单向封顶
            （封顶逻辑已于 2026-08-24 移除，避免静默砍掉自学习上调 hmm/copula 的结论）。
          - ensemble_method: 'weighted_average'(默认) | 'voting'
          - feature_selection: 'all' | 'rfe'（仅记录，供调度任务在特征抽取阶段覆盖 feat_setup）

        预测器融合默认用 _get_dynamic_weights（置信度+历史+经验惩罚）或 RL 权重，
        策略权重经本方法覆盖，使『学习/策略决策』最终落到预测动作上。
        """
        # —— 权重 ——
        if model_weights:
            # 说明(2026-08-24 改造): 移除旧 INFO_CAP 硬封顶。
            # 原逻辑以"hmm/copula 为零/反信息模型"为由，强制把其权重砍到 <=0.12 并转投其他模型，
            # 这是一处"能力封顶"——任何自学习/策略想把这两模型调高的结论都被静默砍掉，
            # 直接违背"预测动作由学习/经验驱动"的诉求。
            # 现改为: 完全信任传入的 model_weights（它本就来自策略对比/学习的产出），
            # 仅做归一化与零和校验；不再对任何单一模型做单向封顶。
            mw = {k: float(v) for k, v in model_weights.items() if v is not None}
            order = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
            resolved = [mw.get(m, 0.0) for m in order]
            s = float(np.sum(resolved))
            if s <= 0:
                logger.warning("[apply_strategy_weights] 权重全为0，回退默认动态权重")
                self._strategy_weights = None
            else:
                _prev_sw = getattr(self, "_strategy_weights", None)
                self._strategy_weights = np.array(resolved, dtype=float) / s
                # 【O-35·S-SWITCH】策略切换披露（纯观测，零行为改动）：与 regret 层的
                # W-UPDATE 对齐，把每次策略切换的 L∞/L1 与前后权重显式留痕——
                # 实测候选池切换 L∞ 可达 0.156（远超 regret 层 decision_floor 1e-4），
                # 若无此行，策略层的权重跳变在日志中不可见（O-42 即此类静默态）。
                if _prev_sw is not None:
                    _d = np.abs(self._strategy_weights - np.asarray(_prev_sw, dtype=float))
                    logger.info(
                        "[O-35][S-SWITCH] 策略权重切换: dw_linf=%.3e dw_l1=%.3e | "
                        "prev=%s | new=%s",
                        float(_d.max()),
                        float(_d.sum()),
                        np.round(_prev_sw, 3).tolist(),
                        np.round(self._strategy_weights, 3).tolist(),
                    )
                else:
                    logger.info(
                        "[O-35][S-SWITCH] 首次设置策略权重: %s",
                        np.round(self._strategy_weights, 3).tolist(),
                    )
                logger.info(
                    f"[apply_strategy_weights] 已应用策略权重(归一化): "
                    f"{dict(zip(order, np.round(self._strategy_weights, 3).tolist()))}"
                )
        else:
            # 【O-35·S-SWITCH】清空策略权重 = 回落动态权重。O-42（影子融合还原传 None）
            # 正是经此路径静默清空且当时无任何留痕——此行即该类态的实时指纹。
            _prev_clear = getattr(self, "_strategy_weights", None)
            if _prev_clear is not None:
                # 【2026-12-15】原告警只说"调用方应排查"却不给调用方，12-14 生产出现 1 次
                # 无法定位来源。此处用调用栈补 caller=函数@文件:行，仍不改判定与行为。
                _caller = "unknown"
                try:
                    _fb = inspect.currentframe().f_back
                    if _fb is not None:
                        _caller = (
                            f"{_fb.f_code.co_name}@"
                            f"{os.path.basename(_fb.f_code.co_filename)}:{_fb.f_lineno}"
                        )
                except Exception:
                    pass  # 仅取调用栈用于留痕，失败不影响清空语义
                logger.warning(
                    "[O-35][S-SWITCH] 策略权重被清空 → 回落动态权重 | prev=%s | "
                    "caller=%s",
                    np.round(_prev_clear, 3).tolist(),
                    _caller,
                )
            self._strategy_weights = None

        # —— 集成模式 ——
        if ensemble_method in ("weighted_average", "voting"):
            self.ensemble_method = ensemble_method
            logger.info(f"[apply_strategy_weights] ensemble_method={ensemble_method}")
        elif ensemble_method is not None:
            logger.warning(
                f"[apply_strategy_weights] 未知 ensemble_method={ensemble_method!r}，忽略"
            )

        # —— 特征选择（仅记录；不改变已抽取特征，由调度任务抽取阶段落实）——
        if feature_selection in ("all", "rfe"):
            self.feature_selection_method = feature_selection
            logger.info(f"[apply_strategy_weights] feature_selection={feature_selection}")
        elif feature_selection is not None:
            logger.warning(
                f"[apply_strategy_weights] 未知 feature_selection={feature_selection!r}，忽略"
            )

    # ================================================================ 融合权重解析（P0-1 · T02）
    def _legacy_resolve_fusion_weights(
        self,
        model_weights,
        features: np.ndarray,
        p_stacking: np.ndarray,
        p_hmm: np.ndarray,
        p_copula: np.ndarray,
        p_bsts: np.ndarray,
        p_mamba: np.ndarray,
        p_itransformer: np.ndarray,
        use_rl: bool,
    ) -> np.ndarray:
        """原 ``:3006-3034`` 四选一 ``if/elif`` **逐字保留**（A9 档1 代码级回滚锚点）。

        ⛔ 三处归一化**差异是原始语义**，不得"顺手统一"（会破坏 A3 逐位等价）：
          * explicit 分支 ``/ (sum + 1e-12)``；
          * strategy / RL 分支 **完全不做归一化**（沿用调用方已归一的向量）；
          * dynamic 分支 ``/ sum``（**无 eps**）。

        ⛔ ``_get_dynamic_weights`` 只在 final else 分支被调用 —— 该函数会写
        ``self._prev_weights``（:4170），属有副作用调用，不可提前求值。
        """
        if model_weights is not None:
            # 【2026-09-02 改进】显式融合权重（三次佐证各轮独立配置），最高优先级
            weights = np.asarray(model_weights, dtype=float)
            weights = weights / (weights.sum() + 1e-12)
        elif self._strategy_weights is not None:
            # 【策略驱动】深度策略优化选中的策略权重优先（原设计：策略对比驱动最终预测）
            weights = self._strategy_weights
            logger.debug(
                f"[策略驱动] fusion 使用深度优化选中策略权重: "
                f"stacking={weights[0]:.3f} hmm={weights[1]:.3f} "
                f"copula={weights[2]:.3f} bsts={weights[3]:.3f} "
                f"mamba={weights[4]:.3f} itransformer={weights[5]:.3f}"
            )
        elif (
            is_rl_experimental_enabled()
            and use_rl
            and self.rl_optimizer is not None
            and hasattr(self.rl_optimizer, "is_trained")
            and self.rl_optimizer.is_trained
        ):
            state = self._build_rl_state(features, p_stacking, p_hmm, p_copula)
            weights = self.rl_optimizer.get_optimal_weights(state)
        else:
            # 改进的权重分配策略
            # 基于模型性能动态调整权重
            weights = self._get_dynamic_weights(
                p_stacking, p_hmm, p_copula, p_bsts, p_mamba, p_itransformer
            )
            weights = weights / weights.sum()
        return weights

    def _fusion_arb_config(self):
        """取融合仲裁配置（进程内缓存；``PL5_FUSION_ARB=0`` 强制关闭）。

        缓存挂在实例上而非模块级：进程生命周期 == 周期生命周期（22:00 新进程加载
        new bytecode），故"改配置下一周期生效"语义天然成立，且不产生跨测试污染。
        加载失败 ⇒ 返回 ``ArbitrationConfig.default()``（``enabled=False``，fail-closed）。

        两个运维/测试用环境变量（优先级最高）：
          * ``PL5_FUSION_ARB=0``           ⇒ 强制 fail-closed（等价 A9 档1 回滚）；
          * ``PL5_FUSION_LEDGER_DIR=<dir>`` ⇒ 台账目录重定向（可用绝对路径）。
            **必须有**：pytest 里大量用例真实调用 ``predict()``，若不重定向，
            台账会新增 ``logs/fusion_weight_arbitration_<date>.jsonl`` ⇒ O-8
            「生产零写入」哨兵判硬失败 ⇒ 22:45 审计门 GATE_BLOCK（爆炸半径 ≈23h）。
            ``tests/conftest.py`` 已在会话级默认指向临时目录。
        """
        cached = getattr(self, "_fusion_cfg_cache", None)
        if cached is not None:
            return cached
        cfg = None
        _ld = ""
        try:
            import os as _os

            _ld = str(_os.environ.get("PL5_FUSION_LEDGER_DIR", "")).strip()
            if str(_os.environ.get("PL5_FUSION_ARB", "")).strip().lower() in ("0", "false", "off", "no"):
                from src.core.fusion.weight_arbiter import ArbitrationConfig as _AC

                cfg = _AC.default()
            else:
                from src.core.fusion.weight_arbiter import load_config as _load_cfg

                cfg = _load_cfg()
        except Exception as exc:  # 配置层异常 ⇒ fail-closed（R3）
            logger.warning(f"[FUSION-ARB] 配置加载失败，fail-closed 走 legacy: {exc!r}")
            try:
                from src.core.fusion.weight_arbiter import ArbitrationConfig as _AC2

                cfg = _AC2.default()
            except Exception:
                cfg = None
        if cfg is not None and _ld:
            try:
                cfg.ledger_dir = _ld
            except Exception as _e:
                logger.debug("[silent-except] fusion cfg ledger_dir 注入失败(忽略): %r", _e)
        self._fusion_cfg_cache = cfg
        return cfg

    def _resolve_fusion_weights(
        self,
        model_weights,
        features: np.ndarray,
        p_stacking: np.ndarray,
        p_hmm: np.ndarray,
        p_copula: np.ndarray,
        p_bsts: np.ndarray,
        p_mamba: np.ndarray,
        p_itransformer: np.ndarray,
        use_rl: bool,
        pos: str = "",
        period: int | None = None,
    ) -> np.ndarray:
        """融合权重**单点收敛口**（Thin Adapter，替代原 ``:3006`` 隐式优先级抢占）。

        三层行为契约（任一不成立即视为实现缺陷）：
          1. ``config/fusion_arbitration.json`` ``enabled=false`` / ``PL5_FUSION_ARB=0``
             ⇒ **直接**返回 ``_legacy_resolve_fusion_weights``，不采集候选、不写台账
             （A9 档1 代码级回滚，零额外开销）。
          2. ``enabled=true`` ∧ ``mode=strategy_override`` ⇒ 与原基线**浮点逐位一致**（A3），
             因为该模式是 R-N1 identity passthrough，不做任何再归一化。
          3. 任何异常 ⇒ fail-closed 回退 legacy，**绝不上抛到 predict()**（R3，保护 26/26
             与三层自愈 L1/L2/L3）。

        ⛔ 本方法**禁止**调用 ``_get_dynamic_weights`` —— 它由 Core 通过
        ``dynamic_getter`` 惰性持有，仅在 ``collect_dynamic_shadow=true`` 时触发；
        默认配置下 ``_prev_weights`` 不被触碰。
        """
        def _legacy() -> np.ndarray:
            return self._legacy_resolve_fusion_weights(
                model_weights,
                features,
                p_stacking,
                p_hmm,
                p_copula,
                p_bsts,
                p_mamba,
                p_itransformer,
                use_rl,
            )

        cfg = self._fusion_arb_config()
        if cfg is None or not getattr(cfg, "enabled", False):
            return _legacy()

        try:
            import numpy as _np

            from src.core.fusion.ledger import get_ledger as _get_ledger
            from src.core.fusion.weight_arbiter import FusionContext as _Ctx
            from src.core.fusion.weight_arbiter import (
                resolve_fusion_weights as _core_resolve,
            )

            _rl_ok = bool(
                is_rl_experimental_enabled()
                and use_rl
                and self.rl_optimizer is not None
                and hasattr(self.rl_optimizer, "is_trained")
                and self.rl_optimizer.is_trained
            )

            def _rl_getter():
                _state = self._build_rl_state(features, p_stacking, p_hmm, p_copula)
                return self.rl_optimizer.get_optimal_weights(_state)

            _cycle = ""
            try:
                from src.core.utils.time_utils import now_utc8 as _now

                _cycle = _now().date().isoformat()
            except Exception:
                _cycle = ""

            # 【P0-4 · T05】weight_set 影子候选：读 models/weight_set_recommendation.json。
            # 只采集、不应用 —— 是否落地由 gate_weight_set() 的 apply_switch 单独把关
            # （fusion_arbitration.json: weight_set.apply=false ⇒ 恒 SHADOW）。
            # 读取失败 / 文件缺失 ⇒ 候选占位 unavailable，绝不影响最终权重（R3）。
            # 【实例级缓存】predict() 单周期被调用上百次，文件 4KB 且在同一周期内不变
            # （refresh_each_cycle 的刷新发生在 scheduler 侧，实例生命周期 == 周期）。
            if not hasattr(self, "_ws_rec_cache"):
                self._ws_rec_cache = None
                try:
                    from pathlib import Path as _WS_P

                    _ws_path = (
                        _WS_P(__file__).resolve().parent.parent.parent.parent
                        / "models"
                        / "weight_set_recommendation.json"
                    )
                    if _ws_path.exists():
                        self._ws_rec_cache = json.loads(_ws_path.read_text(encoding="utf-8"))
                except Exception as _wse:
                    logger.debug(f"[FUSION-ARB] weight_set_recommendation 读取失败(忽略): {_wse!r}")
            _ws_rec = self._ws_rec_cache

            # 【A1 候选全收 · T02 补全】D8 要求 evaluation_feedback 与 strategy_weights
            # **单列**，且 A/B treatment 与门控状态都要如实入册。
            # 不注入 ⇒ 台账把它们记成 avail=False（"候选源不存在"），而真相是"存在但落败"，
            # 这会让「静默丢弃」的判读反向失真（把"没采集"误读成"没有"）。
            # 全部只读 + 实例级缓存（同周期内文件不变），零数值影响（strategy_override 一律拒绝）。
            if not hasattr(self, "_fusion_ext_cache"):
                _ext: dict = {"applied_strategy_weights": None, "evaluation_feedback_weights": None,
                              "ab_active": False}
                try:
                    from pathlib import Path as _EP

                    _r = _EP(__file__).resolve().parent.parent.parent.parent
                    _asw = _r / "logs" / "applied_strategy_weights.json"
                    # 【第十轮 P2-2】候选入册前先做时效校验：超龄产物不再记为"可用候选"
                    # （避免台账把死层产物读成"存在但落败"）。回滚开关 =
                    # artifact_freshness.enabled=false → 旧 TTL 30 天。
                    _asw_ttl = 30.0
                    _asw_ok = True
                    try:
                        from src.core.evidence_guard import (
                            is_artifact_fresh,
                            resolve_max_age_days,
                        )

                        _asw_ttl = resolve_max_age_days(
                            "applied_strategy_weights_max_age_days", 30.0
                        )
                        _asw_ok = is_artifact_fresh(_asw, _asw_ttl)
                    except Exception as _fse:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[FUSION-ARB] 产物时效校验失败(按可用处理): {_fse!r}")
                    if _asw_ok:
                        _pay = json.loads(_asw.read_text(encoding="utf-8"))
                        _w6 = _pay.get("weights")
                        if isinstance(_w6, dict) and len(_w6) == 6:
                            _ext["applied_strategy_weights"] = _w6
                    elif _asw.exists():
                        logger.info(
                            "[FUSION-ARB] applied_strategy_weights 超龄(>%.1f 天)，候选记不可用",
                            _asw_ttl,
                        )
                    _ab = _r / "logs" / "phase2_ab_experiment.json"
                    if _ab.exists():
                        _ext["ab_active"] = (
                            str(json.loads(_ab.read_text(encoding="utf-8")).get("status", "")).strip().lower()
                            == "running"
                        )
                    _ef = _r / "models" / "evaluation_feedback.json"
                    if _ef.exists():
                        _m6 = json.loads(_ef.read_text(encoding="utf-8")).get("model_weights")
                        if isinstance(_m6, dict) and len(_m6) == 6:
                            _ext["evaluation_feedback_weights"] = _m6
                except Exception as _ee:
                    logger.debug(f"[FUSION-ARB] 扩展候选读取失败(忽略): {_ee!r}")
                self._fusion_ext_cache = _ext
            _ext = self._fusion_ext_cache

            ctx = _Ctx(
                position=str(pos or ""),
                explicit_weights=model_weights,
                strategy_weights=self._strategy_weights,
                rl_available=_rl_ok,
                rl_getter=_rl_getter if _rl_ok else None,
                # D2：**不传** dynamic_weights，也不在 shadow 关闭时传 getter
                dynamic_weights=None,
                dynamic_getter=(
                    (lambda: self._get_dynamic_weights(
                        p_stacking, p_hmm, p_copula, p_bsts, p_mamba, p_itransformer
                    ))
                    if getattr(cfg, "collect_dynamic_shadow", False)
                    else None
                ),
                probes={},
                predictor=self,
                weight_set_recommendation=_ws_rec,
                applied_strategy_weights=_ext["applied_strategy_weights"],
                ab_active=_ext["ab_active"],
                evaluation_feedback_weights=_ext["evaluation_feedback_weights"],
                cycle=_cycle,
                target_period=(int(period) if period is not None else None),
            )

            dec = _core_resolve(ctx, cfg)
            w = dec.final_weights
            if w is None:
                logger.info("[FUSION-ARB] 无可用锚 ⇒ fail-closed 走 legacy")
                return _legacy()

            out = _np.asarray(w, dtype=float).ravel()
            if out.size != 6:
                # 维度异常必须**在写台账之前**拦下：否则会把一份最终被丢弃的决策
                # 记成"已采纳"，台账反而成为假证据。
                logger.warning(f"[FUSION-ARB] 仲裁输出维度异常({out.size}≠6) ⇒ fail-closed 走 legacy")
                return _legacy()

            # 台账：每位置一行（5 位置 × 1 次 = 5 行/周期）
            # 【去重】predict() 单周期实测被调用上百次（评估/预览/正式各若干轮），
            # 同一 (cycle, period, position, 决策结果) 重复写会把台账刷成噪声，且每次
            # append 都带 fsync（实测 p50≈16.7ms，全量重复约 +12s/周期）。
            # 仅当决策指纹**变化**时落一行 ⇒ 台账严格反映"每位置最终采用什么"。
            try:
                _fp = (
                    _cycle,
                    int(period) if period is not None else None,
                    str(pos or ""),
                    str(getattr(dec, "mode", "")),
                    str(getattr(dec, "anchor_source", "")),
                    tuple(round(float(x), 12) for x in out),
                )
                _seen = getattr(self, "_fusion_ledger_seen", None)
                if _seen is None:
                    _seen = set()
                    self._fusion_ledger_seen = _seen
                if _fp not in _seen:
                    _seen.add(_fp)
                    led = _get_ledger(
                        cycle=_cycle,
                        enabled=bool(getattr(cfg, "ledger_enabled", True)),
                        ledger_dir=str(getattr(cfg, "ledger_dir", "logs") or "logs"),
                        filename_template=str(
                            getattr(
                                cfg,
                                "ledger_filename_template",
                                "fusion_weight_arbitration_{cycle}.jsonl",
                            )
                        ),
                        fsync=bool(getattr(cfg, "ledger_fsync", True)),
                    )
                    led.append(
                        dec.to_ledger_record(
                            cycle=_cycle,
                            period=(int(period) if period is not None else None),
                            pos=str(pos or ""),
                            mutations=led.snapshot_mutations(),
                            discarded=[
                                r.to_ledger() for r in dec.rejected if led.should_log_discarded(r.source)
                            ],
                        )
                    )
            except Exception as _le:  # 台账失败绝不阻断预测（A1 凭证 vs R3 可用性，取 R3）
                logger.warning(f"[FUSION-ARB] 台账写入异常(非阻断): {_le!r}")

            return out
        except Exception as exc:  # fail-closed（R3）
            logger.warning(f"[FUSION-ARB] 仲裁异常 ⇒ fail-closed 走 legacy: {exc!r}")
            return _legacy()

    # ============================================================ A2 mutation 采集（P0-1 · T02）
    def _note_weight_mutation(self, source: str, before=None, after=None) -> None:
        """登记 ``self.weights`` 的一次**真实改写**（A2 勾稽，零数值影响）。

        采集点（``fusion/ledger.py`` 按 ``MUTATION_APPLIED_LOG`` 的日志原文**现场解析**
        定位；此处刻意不写死行号 —— 那组数字曾漂移四次：2405→2504→2505→2518）：
        ``regret`` / ``regime`` / ``applied_strategy_weights`` / ``experience_replay``
        各自的「``[dynamic_weights] 应用 …``」日志行**前一行**。

        意义：``self.weights`` 每周期被改写 2000+ 次，但其在融合数值上的唯一读点
        是 ``_get_dynamic_weights``（:4146）。当 ``strategy_override`` 抢占时该读点
        不执行 ⇒ 全部改写"算了却没用"。本钩子把改写事实写入融合台账
        ``weight_mutations``，使"静默丢弃"可在台账中判定（A2 / 判据 P-1）。
        """
        try:
            cfg = self._fusion_arb_config()
            if cfg is None or not getattr(cfg, "enabled", False):
                return
            from src.core.fusion.ledger import get_ledger as _get_ledger

            _get_ledger(
                enabled=bool(getattr(cfg, "ledger_enabled", True)),
                ledger_dir=str(getattr(cfg, "ledger_dir", "logs") or "logs"),
                filename_template=str(
                    getattr(cfg, "ledger_filename_template", "fusion_weight_arbitration_{cycle}.jsonl")
                ),
                fsync=bool(getattr(cfg, "ledger_fsync", True)),
            ).note_weight_mutation(source, before, after)
        except Exception as exc:  # 采集失败绝不阻断（R3）
            logger.debug(f"[FUSION-ARB] mutation 采集失败(非阻断): {exc!r}")

    def _get_dynamic_weights(
        self,
        p_stacking: np.ndarray,
        p_hmm: np.ndarray,
        p_copula: np.ndarray,
        p_bsts: np.ndarray,
        p_mamba: np.ndarray,
        p_itransformer: np.ndarray,
    ) -> np.ndarray:
        """基于模型性能动态调整权重 - 强化版

        改进点:
        1. 引入历史表现追踪 - 基于近期预测准确率调整权重
        2. 置信度加权 - 概率分布越集中，权重越高
        3. 稳定性约束 - 权重变化不能过于剧烈
        4. 微弱信号保留 - 即使历史表现不佳，也保留一定权重

        Args:
            p_stacking: Stacking模型的预测概率
            p_hmm: HMM模型的预测概率
            p_copula: Copula模型的预测概率
            p_bsts: BSTS模型的预测概率
            p_mamba: Mamba模型的预测概率
            p_itransformer: iTransformer模型的预测概率

        Returns:
            np.ndarray: 动态调整后的权重
        """
        model_names = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
        all_probs = [p_stacking, p_hmm, p_copula, p_bsts, p_mamba, p_itransformer]

        def calculate_model_confidence(probs):
            """计算模型预测置信度
            综合考虑: 概率集中度(峰度) + 概率分布熵 + Top2概率差异
            """
            peakiness = np.max(probs)
            entropy = -np.sum(probs * np.log(probs + 1e-12)) / np.log(10)

            sorted_probs = np.sort(probs)[::-1]
            top2_diff = sorted_probs[0] - sorted_probs[1] if len(sorted_probs) >= 2 else 0

            confidence = peakiness * (1 - entropy) + top2_diff * 0.5
            return confidence

        def get_historical_performance(model_name):
            """获取模型历史表现分数"""
            history = self._model_performance_history.get(model_name, [])
            if len(history) >= 5:
                recent = history[-5:]
                return np.mean(recent)
            elif len(history) >= 1:
                return np.mean(history)
            return 0.5

        confidences = np.array([calculate_model_confidence(probs) for probs in all_probs])
        historical_scores = np.array(
            [
                get_historical_performance(name) * self._model_penalties.get(name, 1.0)
                for name in model_names
            ]
        )

        # 动态基线权重: 默认 self.weights 即 6 模型默认权重(与生产原硬编码一致)，
        # 若 enhancement 配置开启 regret/regime 且状态可用，predict() 开头已覆盖 self.weights。
        base_weights = np.array(
            [self.weights.get(m, 0.25) for m in model_names], dtype=float
        )

        confidences_normalized = confidences / (np.sum(confidences) + 1e-12)
        historical_normalized = historical_scores / (np.sum(historical_scores) + 1e-12)

        confidence_weight = 0.6
        historical_weight = 0.4

        adjusted_weights = base_weights * (
            confidence_weight * confidences_normalized + historical_weight * historical_normalized
        )

        if hasattr(self, "_prev_weights"):
            prev_weights = self._prev_weights
            adjustment_factor = 0.3
            adjusted_weights = (
                1 - adjustment_factor
            ) * adjusted_weights + adjustment_factor * prev_weights

        adjusted_weights = np.maximum(adjusted_weights, 0.02)

        adjusted_weights = adjusted_weights / (np.sum(adjusted_weights) + 1e-12)

        self._prev_weights = adjusted_weights.copy()

        return adjusted_weights

    def apply_weakness_diagnosis(self, diagnosis: dict[str, Any]) -> dict[str, Any]:
        """将有充分证据的模型弱点转为有限、可回溯的融合惩罚。"""
        applied = {}
        for item in diagnosis.get("weak_models", []):
            model_name = item.get("model")
            sample_count = int(item.get("samples", 0))
            rate = float(item.get("mean_top3_rate", 0.0))
            if not model_name or sample_count < 5:
                continue
            penalty = float(np.clip(rate / 0.30, 0.5, 1.0))
            self._model_penalties[model_name] = penalty
            applied[model_name] = {
                "penalty": round(penalty, 4),
                "observed_rate": round(rate, 4),
                "samples": sample_count,
            }
        if applied:
            logger.info("[EnhancedPredictor] 已应用弱点诊断权重惩罚: %s", applied)
        return applied

    def _compute_temperature(self, probs: np.ndarray) -> float:
        """计算温度缩放系数（方向已校正：熵越高越平滑，杜绝放大零假设参照下的无方向波动）。

        校正背景（2026-08-19 实测钉死）：
        - 排列五融合分布 p_fused 熵 ≈ 0.995（高度接近均匀）。旧公式在熵≈1 时输出
          temperature=0.5（最大锐化），把模型输出的微小噪声放大成假尖峰。
        - 实测后果：全体 top1 概率 0.262 vs 真实命中率 0.089（虚高 2.9 倍）、ECE=0.173；
          且回放证明锐化对 Top8/5/3 命中率零影响 —— 锐化纯属制造虚假自信。
        - 正确方向（标准 softmax temperature 语义）：熵高(无信息)→高温(平滑,不放大噪声)；
          熵低(确有集中判断)→低温(适度锐化,信任真实信号)。
        """
        entropy = -np.sum(probs * np.log(probs + 1e-12)) / np.log(10)

        # 温度随熵单调递增：entropy=0(强信号)→0.5(锐化)，entropy=1(纯随机)→2.0(平滑)
        temperature = 0.5 + 1.5 * entropy
        temperature = np.clip(temperature, 0.5, 2.0)

        return float(temperature)

    def _top_k_voting(
        self, all_probs: list[np.ndarray], weights: np.ndarray, top_k: int = 5
    ) -> np.ndarray:
        """Top-k集成投票 - 增强版

        改进点:
        1. 分层投票机制 - Top1、Top2-Top3、Top4-Top5分别加权
        2. 置信度增强投票 - 概率越高的预测获得更高权重
        3. 一致性投票 - 多个模型共同预测的号码获得额外加成
        4. 稳定性约束 - 避免极端投票结果

        Args:
            all_probs: 各模型的概率分布列表
            weights: 各模型的权重
            top_k: 每个模型考虑的Top数量

        Returns:
            投票后的概率分布
        """
        votes = np.zeros(10)
        vote_counts = np.zeros(10)

        for probs, weight in zip(all_probs, weights):
            # 【C1 确定性】稳定降序（_top_k_voting 投票口径固定化）
            sorted_indices = np.argsort(-probs, kind="stable")
            sorted_probs = probs[sorted_indices]

            for idx, pos in enumerate(sorted_indices[:top_k]):
                prob_value = sorted_probs[idx]

                if idx == 0:
                    rank_weight = 0.5
                elif idx <= 2:
                    rank_weight = 0.3
                else:
                    rank_weight = 0.2

                confidence_boost = 1 + prob_value * 2

                votes[pos] += weight * rank_weight * confidence_boost
                vote_counts[pos] += 1

        for i in range(10):
            if vote_counts[i] >= 2:
                consistency_bonus = 1 + (vote_counts[i] - 1) * 0.15
                votes[i] *= consistency_bonus
            elif vote_counts[i] == 0:
                votes[i] = 0.001

        votes = votes / (votes.sum() + 1e-12)

        sorted_votes = np.sort(votes)[::-1]
        if len(sorted_votes) >= 2:
            max_diff = sorted_votes[0] - sorted_votes[1]
            if max_diff > 0.3:
                damp_factor = 0.7
                max_idx = np.argmax(votes)
                excess = votes[max_idx] * (1 - damp_factor)
                votes[max_idx] *= damp_factor
                other_sum = votes.sum() - votes[max_idx]
                if other_sum > 0:
                    votes = votes + excess * votes / other_sum

        votes = votes / (votes.sum() + 1e-12)
        return votes

    def _compute_enhanced_reward(
        self, prediction: dict, actual: dict
    ) -> tuple[float, dict[str, float]]:
        """计算增强奖励 V3 - 多维度位置加权奖励函数

        位置重要性权重 (PL5排列5特点: 万位和个位信息量更大):
            wan=1.4, qian=1.0, bai=0.9, shi=1.0, ge=1.4

        奖励组成:
        1. 基础联合命中奖励 (0~1.2): 多位置同时命中的比例，考虑位置重要性
        2. Top-k覆盖率奖励 (0~0.35): 实际值落在top-k预测中的位置越靠前奖励越高，位置加权
        3. 概率校准奖励 (-0.1~0.15): 预测概率与实际命中率的一致性
        4. 熵正则化项 (0~0.15): 鼓励适度的权重多样性
        5. 连续命中链奖励 (0~0.25): 鼓励多位置连续命中模式
        6. 关键位置命中加成 (0~0.3): 万位/个位命中额外奖励

        Returns:
            (total_reward, per_model_scores): 总奖励和各模型得分
        """
        top_k = 3
        POSITION_IMPORTANCE = {"wan": 1.4, "qian": 1.0, "bai": 0.9, "shi": 1.0, "ge": 1.4}
        positions_hit = []
        weighted_hits = []
        # 【2026-08-21 修复·P2 设计债】逐模型归因从旧 4 模型扩展到生产 6 模型集成。
        # mamba/itransformer(2026-08-19 实测信息量 0.78/0.84)此前完全不参与奖励归因、
        # Thompson 参数与表现历史更新。逻辑名沿用内部结构命名(bsts=BSTS 模型,
        # 从 weights_used 的 "bsts" 键读权重), 与 DEFAULT_WEIGHTS/_model_performance_history 一致。
        per_model_hits = {
            "stacking": 0,
            "hmm": 0,
            "copula": 0,
            "bsts": 0,
            "mamba": 0,
            "itransformer": 0,
        }
        top_k_coverage = []
        key_position_bonus = 0.0

        for pos in POSITIONS:
            if pos not in prediction or pos not in actual:
                continue

            pred_info = prediction[pos]
            top_k_preds = pred_info.get("top_k", [])[:top_k]
            probabilities = pred_info.get("probabilities", [])
            actual_val = actual[pos]

            pos_importance = POSITION_IMPORTANCE.get(pos, 1.0)
            pos_hit = int(actual_val in top_k_preds)
            positions_hit.append(pos_hit)

            if actual_val in top_k_preds:
                rank = top_k_preds.index(actual_val)
                coverage_score = (top_k - rank) / top_k
                rank_weight = (top_k - rank) / top_k
                top_k_coverage.append(coverage_score * pos_importance)

                if rank < len(probabilities):
                    predicted_proba = probabilities[rank]
                    calibration_error = abs(predicted_proba - 1.0 / (rank + 1))
                else:
                    calibration_error = 0.5

                weighted_hits.append(pos_importance * (1.0 + rank_weight * 0.5))

                if pos in ("wan", "ge"):
                    key_position_bonus += 0.06 * pos_importance * (1.0 - rank * 0.15)
            else:
                top_k_coverage.append(0.0)
                calibration_error = 0.5

            weights_used = pred_info.get("weights_used", {})
            # 【2026-08-21】6 模型归因: bayesian 逻辑名映射 weights_used 的 "bsts" 键;
            # mamba/itransformer 直接同名读取。缺 weights_used 时回退 DEFAULT_WEIGHTS。
            for mname in ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]:
                wkey = "bsts" if mname == "bsts" else mname
                w = weights_used.get(wkey, self.DEFAULT_WEIGHTS.get(mname, 0.25))
                if pos_hit and w > 0:
                    hit_contribution = w * (1.0 - calibration_error * 0.3) * pos_importance
                    per_model_hits[mname] += hit_contribution

        n_positions = len([p for p in POSITIONS if p in prediction and p in actual])
        raw_hit_rate = sum(positions_hit) / max(n_positions, 1)
        total_importance = sum(
            POSITION_IMPORTANCE.get(p, 1.0) for p in POSITIONS if p in prediction and p in actual
        )
        weighted_hit_rate = sum(weighted_hits) / max(total_importance, 1.0)
        joint_hit_rate = 0.7 * raw_hit_rate + 0.3 * min(weighted_hit_rate, 1.0)

        multi_position_bonus = 0.0
        if len(positions_hit) >= 3:
            consecutive_hits = 0
            max_consecutive = 0
            total_weighted_streak = 0.0
            current_streak_importance = 0.0
            for hi, h in enumerate(positions_hit):
                pos_name = POSITIONS[hi] if hi < len(POSITIONS) else ""
                pos_imp = POSITION_IMPORTANCE.get(pos_name, 1.0)
                if h == 1:
                    consecutive_hits += 1
                    max_consecutive = max(max_consecutive, consecutive_hits)
                    current_streak_importance += pos_imp
                else:
                    if consecutive_hits >= 2:
                        total_weighted_streak += current_streak_importance * consecutive_hits * 0.05
                    consecutive_hits = 0
                    current_streak_importance = 0.0
            if consecutive_hits >= 2:
                total_weighted_streak += current_streak_importance * consecutive_hits * 0.05

            if max_consecutive >= 4:
                multi_position_bonus = (
                    0.20 * (max_consecutive / n_positions) * (total_weighted_streak + 1)
                )
            elif max_consecutive >= 3:
                multi_position_bonus = 0.12 * (max_consecutive / n_positions)
            elif max_consecutive >= 2:
                multi_position_bonus = 0.05

        avg_topk_coverage = np.mean(top_k_coverage) if top_k_coverage else 0.0
        normalized_coverage = avg_topk_coverage / max(total_importance / n_positions, 0.9)
        topk_bonus = normalized_coverage * 0.35

        avg_calibration = (
            1.0
            - np.mean(
                [
                    abs(p.get("probabilities", [0.1])[0] - 0.1)
                    for p in prediction.values()
                    if isinstance(p, dict) and p.get("probabilities")
                ]
            )
            if prediction
            and all(isinstance(p, dict) and p.get("probabilities") for p in prediction.values())
            else 0.0
        )
        calibration_reward = (avg_calibration - 0.5) * 0.2

        weights_entropy = 0.0
        # 【2026-08-21 修复】原 `next(v['weights_used'].values())` 在 Python3 下必然抛
        # TypeError('dict_values' object is not an iterator)。2026222 期起归档预测携带
        # weights_used(08-19 增强落盘)，该分支首次被触发即导致整个 update_with_feedback
        # 中止——模型表现历史/Thompson 参数/RL 缓存全部不更新(被 scheduler 捕获为非阻断告警)。
        # 正确语义: 每个位置取权重向量(逐模型标量), 跨位置平均后计算归一化 Shannon 熵。
        sample_weights = [
            [float(_w) for _w in v["weights_used"].values()]
            for v in prediction.values()
            if isinstance(v, dict) and isinstance(v.get("weights_used"), dict) and v["weights_used"]
        ]
        if sample_weights:
            # 防御: 过滤宽度不一致的行(历史归档可能是 4 模型旧结构), 并要求 >1 个模型
            _width = len(sample_weights[0])
            sample_weights = [r for r in sample_weights if len(r) == _width and _width > 1]
        if sample_weights:
            warr = np.array(sample_weights, dtype=float).mean(axis=0)
            weights_entropy = -np.sum(warr * np.log(warr + 1e-12)) / np.log(len(warr))

        entropy_regularization = min(weights_entropy, 1.0) * 0.15

        chain_bonus = min(key_position_bonus, 0.30)

        total_reward = (
            joint_hit_rate * 1.0
            + multi_position_bonus
            + topk_bonus
            + max(calibration_reward, 0)
            + entropy_regularization
            + chain_bonus
        )
        total_reward = float(np.clip(total_reward, 0.0, 2.5))

        return total_reward, per_model_hits

    def update_with_feedback(self, prediction: dict, actual: dict):
        """根据实际结果更新RL优化器 + 跟踪模型表现 + 更新贝叶斯参数"""
        if not self.is_trained:
            return

        total_reward, per_model_scores = self._compute_enhanced_reward(prediction, actual)

        window = self._performance_window
        for model_name, score in per_model_scores.items():
            # 【2026-08-21】setdefault 防御: 兼容旧 pkl 恢复的状态缺新模型键/未来扩名
            hist = self._model_performance_history.setdefault(model_name, [])
            hist.append(score)
            if len(hist) > window:
                hist.pop(0)

        self._prediction_results_cache.append(
            {
                "prediction": {
                    p: prediction[p].get("top_k", [])[:5] for p in POSITIONS if p in prediction
                },
                "actual": {p: actual[p] for p in POSITIONS if p in actual},
                "reward": total_reward,
                "per_model_scores": per_model_scores.copy(),
                "timestamp": time.time(),
            }
        )
        if len(self._prediction_results_cache) > 200:
            self._prediction_results_cache.pop(0)

        for model_name, hit_score in per_model_scores.items():
            params = self._thompson_weight_params.setdefault(
                model_name, {"alpha": 2.0, "beta": 3.0}
            )
            if hit_score > 0.3:
                params["alpha"] += hit_score * 0.8
                params["beta"] += (1.0 - hit_score) * 0.2
            else:
                params["alpha"] += 0.1
                params["beta"] += 0.6
            params["alpha"] = max(params["alpha"], 0.5)
            params["beta"] = max(params["beta"], 0.5)

        if self.thompson_sampler is not None:
            for arm, position in enumerate(POSITIONS[: self.thompson_sampler.n_arms]):
                position_prediction = prediction.get(position, {})
                top_k = position_prediction.get("top_k", [])[:3]
                self.thompson_sampler.update(arm, actual.get(position) in top_k)

        # 【C-14 修复 2026-09-07】旧逻辑从不向 RL 历史追加，导致 fit_rl_online 永远
        # 看到空历史而早退(RL 训练路径死代码)，且 _compute_rl_features 的奖励历史特征恒为空。
        # 此处追加真实回合数据：奖励标量 + 轻量状态向量(各模型得分 + 各位置命中 0/1)。
        self._rewards_history.append(float(total_reward))
        _rh_cap = self._performance_window * 4
        if len(self._rewards_history) > _rh_cap:
            self._rewards_history.pop(0)
        try:
            state_vec = np.array(
                [float(per_model_scores.get(m, 0.0)) for m in self._model_performance_history]
                + [
                    1.0 if actual.get(p) in prediction.get(p, {}).get("top_k", []) else 0.0
                    for p in POSITIONS
                ],
                dtype=float,
            )
            self._states_history.append(state_vec)
            if len(self._states_history) > _rh_cap:
                self._states_history.pop(0)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[EnhancedPredictor] RL 状态向量构造失败(忽略): {e}")

    def fit_rl_online(self, n_episodes: int = 50):
        """在线训练RL优化器"""
        if not self._states_history or not self._rewards_history:
            logger.warning("[EnhancedPredictor] 无历史数据用于RL训练")
            return

        if self.rl_optimizer is not None:
            logger.info(f"[EnhancedPredictor] 开始RL在线训练, {len(self._states_history)} 条历史")
            self.rl_optimizer.fit(
                self._states_history, self._rewards_history, n_episodes=n_episodes
            )
            logger.info("[EnhancedPredictor] RL在线训练完成")
        else:
            logger.warning("[EnhancedPredictor] RL优化器不可用，跳过在线训练")

    def _get_history_based_weights(self) -> np.ndarray:
        """基于历史表现的动态权重调整策略

        当RL未训练或不可用时，使用此策略：
        1. 计算各模型近期滚动平均表现
        2. 使用softmax将表现分数转换为权重
        3. 对表现极差的模型施加最小权重约束
        4. 考虑表现趋势（上升/下降）进行微调

        Returns:
            weights: 归一化的权重向量 (stacking, hmm, copula, bayesian, mamba, itransformer)
        """
        # 【2026-08-21】4→6 模型: 与 DEFAULT_WEIGHTS/融合结构对齐; 新模型历史不足时
        # 走 len(hist)==0 分支得保守 0.1 分, 不影响既有模型权重。
        model_names = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
        raw_scores = []
        temperature = 2.0

        for mname in model_names:
            hist = self._model_performance_history.get(mname, [])
            if len(hist) >= 5:
                recent = hist[-min(len(hist), self._performance_window) :]
                avg_score = np.mean(recent)

                if len(recent) >= 10:
                    first_half = np.mean(recent[: len(recent) // 2])
                    second_half = np.mean(recent[len(recent) // 2 :])
                    trend = (second_half - first_half) / (abs(first_half) + 1e-8)
                    trend_bonus = max(0, min(trend * 0.5, 0.3))
                else:
                    trend_bonus = 0.0

                score_variance = np.std(recent) if len(recent) > 1 else 0.0
                stability_bonus = max(0, 0.1 - score_variance * 0.5)

                final_score = avg_score + trend_bonus + stability_bonus
                raw_scores.append(max(final_score, 0.01))
            elif len(hist) > 0:
                raw_scores.append(np.mean(hist) + 0.1)
            else:
                raw_scores.append(0.1)

        scores_array = np.array(raw_scores)
        exp_scores = np.exp(scores_array / temperature)
        weights = exp_scores / (exp_scores.sum() + 1e-12)

        min_weight = 0.05
        weights = np.clip(weights, min_weight, None)
        weights = weights / (weights.sum() + 1e-12)

        logger.debug(
            f"[DynamicWeights] 原始得分: {dict(zip(model_names, [f'{s:.3f}' for s in raw_scores]))}, "
            f"权重: {dict(zip(model_names, [f'{w:.3f}' for w in weights]))}"
        )
        return weights

    def adjust_weights_by_history(
        self,
        history: list[dict[str, Any]],
        ema_alpha: float = 0.3,
        min_weight: float = 0.05,
        max_weight: float | None = None,
    ) -> dict[str, Any]:
        """基于历史表现的指数移动平均(EMA)动态权重调整

        核心算法:
        1. 从历史记录中提取各模型的逐次命中得分
        2. 使用EMA平滑各模型的近期表现，降低噪声
        3. 将EMA表现分数通过softmax转换为权重
        4. 应用最小权重约束(地板, 防 NaN/震荡) 与最大权重约束(可配置, 默认0.50)
        5. 输出权重不确定性估计（基于得分离散度）

        max_weight 说明(2026-08-24 改造): 不再写死。默认 0.50 仅作工程护栏(防单一模型
        权重极端化导致融合脆化)，但可被学习策略/配置上调——即『上限』不再是固定天花板，
        而是可由经验积累的置信度动态放宽。min_weight=0.05 地板保留(纯数值稳定性必须)。
        """
        """基于历史表现的指数移动平均(EMA)动态权重调整

        核心算法:
        1. 从历史记录中提取各模型的逐次命中得分
        2. 使用EMA平滑各模型的近期表现，降低噪声
        3. 将EMA表现分数通过softmax转换为权重
        4. 应用最小/最大权重约束防止极端化
        5. 输出权重不确定性估计（基于得分离散度）

        Args:
            history: 历史预测结果列表，每项包含 per_model_scores 字典
            ema_alpha: EMA平滑系数 (0~1)，越大越重视近期数据，默认0.3
            min_weight: 单模型最小权重约束，默认0.05
            max_weight: 单模型最大权重约束，默认0.50

        Returns:
            调整结果字典:
            - weights: Dict[str, float] 调整后的权重
            - ema_scores: Dict[str, float] 各模型的EMA平滑得分
            - raw_hit_rates: Dict[str, float] 各模型的原始命中率
            - uncertainty: Dict 权重不确定性估计
            - adjustment_magnitude: float 权重调整幅度
        """
        # 【2026-08-21】4→6 模型: 与 _get_history_based_weights/_compute_enhanced_reward 对齐,
        # 补齐 mamba/itransformer 的 EMA 表现评分。返回 dict 键由本列表决定, 消费方
        # (core_tools) 仅做 .get/嵌入展示, 6 键安全; self.weights 已 6 键。
        model_names = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]

        if not history:
            logger.warning("[AdjustWeightsByHistory] 无历史数据，返回默认权重")
            default_w = self.DEFAULT_WEIGHTS.copy()
            return {
                "weights": default_w,
                "ema_scores": {m: 0.25 for m in model_names},
                "raw_hit_rates": {m: 0.0 for m in model_names},
                "uncertainty": {"std": 0.0, "confidence": "none"},
                "adjustment_magnitude": 0.0,
            }

        model_raw_scores: dict[str, list[float]] = {m: [] for m in model_names}
        for entry in history:
            pms = entry.get("per_model_scores", {})
            for mname in model_names:
                score = pms.get(mname, 0.0)
                model_raw_scores[mname].append(score)

        raw_hit_rates = {}
        for mname in model_names:
            scores = model_raw_scores[mname]
            if scores:
                hits = sum(1 for s in scores if s > 0.3)
                raw_hit_rates[mname] = hits / len(scores)
            else:
                raw_hit_rates[mname] = 0.0

        ema_scores: dict[str, float] = {}
        for mname in model_names:
            scores = model_raw_scores[mname]
            if not scores:
                ema_scores[mname] = 0.1
                continue

            ema_val = scores[0]
            for s in scores[1:]:
                ema_val = ema_alpha * s + (1 - ema_alpha) * ema_val
            ema_scores[mname] = max(ema_val, 0.01)

        trend_adjusted_scores = {}
        for mname in model_names:
            scores = model_raw_scores[mname]
            base_score = ema_scores[mname]

            if len(scores) >= 10:
                first_half_ema = scores[0]
                for s in scores[: len(scores) // 2]:
                    first_half_ema = ema_alpha * s + (1 - ema_alpha) * first_half_ema

                second_half_ema = scores[len(scores) // 2]
                for s in scores[len(scores) // 2 :]:
                    second_half_ema = ema_alpha * s + (1 - ema_alpha) * second_half_ema

                trend = (second_half_ema - first_half_ema) / (abs(first_half_ema) + 1e-8)
                trend_bonus = np.clip(trend * 0.3, -0.15, 0.20)
            else:
                trend_bonus = 0.0

            score_variance = np.std(scores) if len(scores) > 1 else 0.0
            stability_penalty = min(0.10, score_variance * 0.3)

            final_score = base_score + trend_bonus - stability_penalty
            trend_adjusted_scores[mname] = max(final_score, 0.01)

        temperature = 2.0
        scores_array = np.array([trend_adjusted_scores[m] for m in model_names])
        exp_scores = np.exp(scores_array / temperature)
        raw_weights = exp_scores / (exp_scores.sum() + 1e-12)

        # max_weight=None 时回落到实例可配置上界(默认0.50, 可由学习/配置放宽)
        _max_w = max_weight if max_weight is not None else getattr(
            self, "_max_weight_cap", 0.50
        )
        clipped_weights = np.clip(raw_weights, min_weight, _max_w)
        normalized_weights = clipped_weights / (clipped_weights.sum() + 1e-12)

        weight_dict = {m: float(normalized_weights[i]) for i, m in enumerate(model_names)}

        prev_weights_arr = np.array([self.weights.get(m, 0.25) for m in model_names])
        adj_magnitude = float(np.linalg.norm(normalized_weights - prev_weights_arr))

        score_values = list(trend_adjusted_scores.values())
        uncertainty_std = float(np.std(score_values)) if len(score_values) > 1 else 0.0
        uncertainty_mean = float(np.mean(score_values))
        cv = uncertainty_std / (abs(uncertainty_mean) + 1e-8)

        if cv < 0.2:
            confidence_level = "high"
        elif cv < 0.5:
            confidence_level = "medium"
        else:
            confidence_level = "low"

        self.weights = weight_dict.copy()

        logger.info(
            f"[AdjustWeightsByHistory] EMA调整完成 | "
            f"alpha={ema_alpha} | "
            f"权重={dict(zip(model_names, [f'{w:.3f}' for w in normalized_weights]))} | "
            f"EMA得分={dict(zip(model_names, [f'{s:.3f}' for s in ema_scores.values()]))} | "
            f"命中率={dict(zip(model_names, [f'{r:.1%}' for r in raw_hit_rates.values()]))} | "
            f"调整幅度={adj_magnitude:.4f} | 置信度={confidence_level}"
        )

        return {
            "weights": weight_dict,
            "ema_scores": ema_scores,
            "raw_hit_rates": raw_hit_rates,
            "uncertainty": {
                "std": uncertainty_std,
                "cv": cv,
                "score_range": [float(min(score_values)), float(max(score_values))],
                "confidence": confidence_level,
                "n_samples": len(history),
            },
            "adjustment_magnitude": adj_magnitude,
        }

    def _get_bayesian_weights_with_uncertainty(
        self, n_samples: int = 1000
    ) -> tuple[np.ndarray, dict[str, dict[str, float]]]:
        """基于Thompson Sampling的贝叶斯权重不确定量化 V2

        使用Beta分布作为各模型权重的先验/后验分布：
        - 每个模型的权重从 Beta(alpha, beta) 中采样
        - 多次采样得到权重的后验分布
        - 输出点估计（均值）+ 多级置信区间 + 不确定性综合评估

        增强输出:
        - 95% / 80% / 50% 多级置信区间
        - 权重间相关性矩阵
        - 全局不确定性指标（总熵、有效维度数）
        - 模型排名概率分布
        - 不确定性可视化数据

        Args:
            n_samples: Thompson采样次数，用于估计置信区间

        Returns:
            (mean_weights, uncertainty_info):
                mean_weights: 权重点估计 (6维, 与 DEFAULT_WEIGHTS 对齐)
                uncertainty_info: 包含每个模型的多级CI、全局不确定性等信息
        """
        # 【2026-08-21】4→6 模型: 与 DEFAULT_WEIGHTS(6键)对齐。原 4 维输出与
        # get_optimal_weights 回退分支的 6 维 DEFAULT_WEIGHTS 混合会抛广播 ValueError。
        model_names = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
        samples = np.zeros((n_samples, len(model_names)))

        for i, mname in enumerate(model_names):
            # 【M-16】原为直接下标取值：一旦 pkl 恢复的状态缺少某个模型键（新增模型、
            # 旧版本存档、手工编辑），这里会 KeyError 并让整个不确定性估计失败。
            # 改为带回退默认值的读取，缺键时使用 Beta(2,3) 先验。
            params = self._thompson_weight_params.get(mname) or {"alpha": 2.0, "beta": 3.0}
            alpha = params.get("alpha", 2.0)
            beta_val = params.get("beta", 3.0)
            samples[:, i] = np.random.beta(alpha, beta_val, size=n_samples)

        row_sums = samples.sum(axis=1, keepdims=True)
        normalized_samples = samples / (row_sums + 1e-12)

        mean_weights = normalized_samples.mean(axis=0)
        std_weights = normalized_samples.std(axis=0)
        ci_lower_95 = np.percentile(normalized_samples, 2.5, axis=0)
        ci_upper_95 = np.percentile(normalized_samples, 97.5, axis=0)
        ci_lower_80 = np.percentile(normalized_samples, 10, axis=0)
        ci_upper_80 = np.percentile(normalized_samples, 90, axis=0)
        ci_lower_50 = np.percentile(normalized_samples, 25, axis=0)
        ci_upper_50 = np.percentile(normalized_samples, 75, axis=0)

        median_weights = np.median(normalized_samples, axis=0)
        mode_estimates = np.zeros(len(model_names))
        for i in range(len(model_names)):
            hist, bin_edges = np.histogram(normalized_samples[:, i], bins=20)
            mode_idx = np.argmax(hist)
            mode_estimates[i] = (bin_edges[mode_idx] + bin_edges[mode_idx + 1]) / 2

        weight_correlation = (
            np.corrcoef(normalized_samples.T) if n_samples > 10 else np.eye(len(model_names))
        )

        rank_counts = {mname: {j: 0 for j in range(len(model_names))} for mname in model_names}
        for sample_idx in range(n_samples):
            ranks = np.argsort(-normalized_samples[sample_idx])
            for rank_pos, model_idx in enumerate(ranks):
                rank_counts[model_names[model_idx]][rank_pos] += 1
        rank_probabilities = {
            mname: {f"rank_{r+1}": count / n_samples for r, count in ranks.items()}
            for mname, ranks in rank_counts.items()
        }

        global_entropy = -np.sum(mean_weights * np.log(mean_weights + 1e-12))
        effective_dim = np.exp(global_entropy)

        sample_entropies = [-np.sum(s * np.log(s + 1e-12)) for s in normalized_samples]
        avg_sample_entropy = float(np.mean(sample_entropies))
        entropy_std = float(np.std(sample_entropies))

        total_weight_variance = float(np.trace(np.cov(normalized_samples.T)))
        uncertainty_ratio = float(total_weight_variance / (np.mean(mean_weights**2) + 1e-8))

        most_certain_model_idx = int(np.argmin(std_weights))
        least_certain_model_idx = int(np.argmax(std_weights))

        uncertainty_info: dict[str, Any] = {}
        for i, mname in enumerate(model_names):
            uncertainty_info[mname] = {
                "mean": float(mean_weights[i]),
                "median": float(median_weights[i]),
                "mode": float(mode_estimates[i]),
                "std": float(std_weights[i]),
                "ci_95": {"lower": float(ci_lower_95[i]), "upper": float(ci_upper_95[i])},
                "ci_80": {"lower": float(ci_lower_80[i]), "upper": float(ci_upper_80[i])},
                "ci_50": {"lower": float(ci_lower_50[i]), "upper": float(ci_upper_50[i])},
                "ci_95_width": float(ci_upper_95[i] - ci_lower_95[i]),
                "cv": float(std_weights[i] / (abs(mean_weights[i]) + 1e-8)),
                "alpha_beta": (
                    # 【M-16】同上，缺键时回退 Beta(2,3) 先验而非抛 KeyError
                    float(
                        (self._thompson_weight_params.get(mname) or {}).get("alpha", 2.0)
                    ),
                    float((self._thompson_weight_params.get(mname) or {}).get("beta", 3.0)),
                ),
                "skewness": float(
                    ((mean_weights[i] - median_weights[i]) / (std_weights[i] + 1e-8))
                    if std_weights[i] > 1e-8
                    else 0.0
                ),
                "rank_probability": rank_probabilities.get(mname, {}),
            }

        uncertainty_info["_global"] = {
            "total_entropy": float(global_entropy),
            "effective_dimensions": float(effective_dim),
            "avg_sample_entropy": avg_sample_entropy,
            "entropy_stability": float(entropy_std),
            "total_weight_variance": total_weight_variance,
            "uncertainty_ratio": uncertainty_ratio,
            "most_certain_model": model_names[most_certain_model_idx],
            "least_certain_model": model_names[least_certain_model_idx],
            "n_samples": n_samples,
        }

        uncertainty_info["_correlation_matrix"] = {
            f"{model_names[i]}_{model_names[j]}": float(weight_correlation[i, j])
            for i in range(len(model_names))
            for j in range(len(model_names))
        }

        overall_confidence = "high"
        if uncertainty_ratio > 1.5 or effective_dim < 1.5:
            overall_confidence = "low"
        elif uncertainty_ratio > 0.8 or effective_dim < 2.5:
            overall_confidence = "medium"
        uncertainty_info["_global"]["overall_confidence"] = overall_confidence

        logger.debug(
            f"[BayesianWeights V2] 点估计: {dict(zip(model_names, [f'{w:.3f}' for w in mean_weights]))}, "
            f"95% CI宽度: {[f'{ci_upper_95[j]-ci_lower_95[j]:.3f}' for j in range(len(model_names))]}, "
            f"有效维度={effective_dim:.2f}, 置信度={overall_confidence}"
        )

        return mean_weights, uncertainty_info

    def get_adaptive_weights(
        self, use_rl: bool = True, include_uncertainty: bool = True
    ) -> tuple[np.ndarray, dict | None]:
        """获取自适应融合权重 - 统一入口

        权重选择优先级:
        1. RL优化器已训练 → 使用RL输出
        2. 有足够历史表现数据 → 使用动态历史策略
        3. 无任何信息 → 回退到贝叶斯Thompson采样 + 默认值混合

        Args:
            use_rl: 是否尝试使用RL优化器
            include_uncertainty: 是否返回不确定性信息

        Returns:
            (weights, uncertainty_info): 归一化权重向量和可选的不确定性字典
        """
        has_enough_history = any(len(h) >= 5 for h in self._model_performance_history.values())

        if (
            is_rl_experimental_enabled()
            and use_rl
            and self.rl_optimizer is not None
            and self.rl_optimizer.is_trained
        ):
            dummy_state = np.zeros(128)
            weights = self.rl_optimizer.get_optimal_weights(dummy_state)
            weights = weights / (weights.sum() + 1e-12)

            uncertainty = None
            if include_uncertainty:
                _, uncertainty = self._get_bayesian_weights_with_uncertainty()
                uncertainty["source"] = "rl_optimized"

            return weights, uncertainty

        elif has_enough_history:
            weights = self._get_history_based_weights()

            uncertainty = None
            if include_uncertainty:
                _, uncertainty = self._get_bayesian_weights_with_uncertainty()
                uncertainty["source"] = "history_based"
                uncertainty["history_samples"] = {
                    m: len(h) for m, h in self._model_performance_history.items()
                }

            return weights, uncertainty

        else:
            thompson_weights, uncertainty = self._get_bayesian_weights_with_uncertainty()

            default_w = np.array(list(self.DEFAULT_WEIGHTS.values()))
            blend_factor = 0.6
            weights = blend_factor * default_w + (1 - blend_factor) * thompson_weights
            weights = weights / (weights.sum() + 1e-12)

            if include_uncertainty:
                uncertainty["source"] = "default_thompson_blend"
                uncertainty["blend_factor"] = blend_factor

            return weights, uncertainty
