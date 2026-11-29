"""
增强型预测器 V10.0 - 集成RL优化、贝叶斯推断、高级时序模型
增强: 统一错误分类、结构化日志、错误恢复机制
"""
import copy
import json

# 【P0-4】原 TYPE_CHECKING 分支在此引入 src.tools.core_tools.PredictorTool，
# 构成 core → tools 的静态依赖；as_tool 已迁至 PredictorTool.from_predictor()，
# 本模块不再依赖 tools 层。
import logging
import math
import os
import pickle  # nosec B403 -- 内部受控 pkl 持久化(不可信源走 safe_pickle 受限反序列化)
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import (
    GradientBoostingClassifier,
    RandomForestClassifier,
)
from sklearn.linear_model import LogisticRegression, SGDClassifier
from sklearn.model_selection import TimeSeriesSplit, cross_val_score

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8, parse_iso_aware

try:
    from lightgbm import LGBMClassifier

    _HAS_LIGHTGBM = True
except ImportError as _sil_exc:
    # 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
    # 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
    # 渲染标签与本迁移前逐字符相同。
    get_logger(__name__).debug("[静默异常留痕] M-19 L36: %s", _sil_exc)
    _HAS_LIGHTGBM = False

try:
    from xgboost import XGBClassifier

    _HAS_XGBOOST = True
except ImportError as _sil_exc:
    get_logger(__name__).debug("[静默异常留痕] M-19 L43: %s", _sil_exc)
    _HAS_XGBOOST = False

from src.core.config import ModelConfig, get_model_config
from src.core.constants import FUSION_DEFAULT_WEIGHTS, STACKING_MIN_PROB, STACKING_MIN_RATIO
from src.core.models import model_inference_calibration as _model_calib
from src.core.models import model_probs_ledger as _mpl
from src.core.models.advanced_sequence import (
    BayesianStructuralTimeSeries,
    HiddenMarkovModel,
    MultivariateCopula,
)

# 【2026-10-24 逐模型推理策略】按各模型自身的校准强项重标定后再融合。
# 依据 scripts/model_inference_strength_audit.py（360 条/68 期，walk-forward 34/34，
# BH-FDR q=0.05）：itransformer 过度自信是唯一 BH 显著的可修缺陷，其余 as_is。
# 开关 config/model_inference_strategy.json:enabled（或 env PL5_MODEL_CALIB=0 强制关）。
# 任何异常一律 fail-open 回 as_is，绝不影响融合主链。
_HAS_RL = False
ModelWeightRLOptimizer = None
ThompsonSamplingOptimizer = None
BayesianEnsemble = None

# 短窗结构突变状态(models/structural_break_state.json)的最大可用时长(小时)。
# 监测器每个日循环(22:00 起)跑一次；超过一个完整循环+缓冲(36h)说明监测器停跑或
# 任务未跑到，此时状态为陈旧快照，禁止继续混入预测分布。
_SWB_STATE_MAX_AGE_HOURS = float(os.environ.get("PL5_SWB_STATE_MAX_AGE_HOURS", "36"))


class FeatureContractError(Exception):
    """特征契约严重断裂异常。

    当预测输入特征维度与已训练模型期望维度不一致超过阈值（缺失 > 20%）时抛出，
    表示预测已无统计意义。必须作为**硬失败**上抛，禁止静默回退到均匀分布后被
    调度器误记为“成功预测”（历史事故：785 模型 vs 75 输入 回退均匀分布致
    last_run_success=true）。
    """



# ===== [N-01] 加固 pickle 反序列化：限制可实例化的类，阻断 __reduce__ 代码注入 =====
# 仅允许科学计算库与本项目自有模块的已知安全类；其余（os/subprocess/builtins/
# system 等可执行入口）一律拒绝，从根本上消除“篡改模型文件即 RCE”的风险。
# 说明：采用“模块前缀白名单”而非精确类名，以兼容 numpy/scipy 等随版本变化的
# 【C-01/重构 2026-09-07】受限 Unpickler 抽离到 src/core/utils/safe_pickle.py（无依赖，
# 避免循环导入）。此处改为复用并 re-export，保持既有内部引用不变。
from src.core.utils.safe_pickle import (  # noqa: E402
    RestrictedUnpickler,
)


def _load_rl_modules():
    """惰性加载 RL 权重优化模块；失败置 _HAS_RL=False 走备用方案，不影响预测主链。"""

    global _HAS_RL, ModelWeightRLOptimizer, ThompsonSamplingOptimizer, BayesianEnsemble
    if _HAS_RL:
        return
    try:
        from src.core.rl import ModelWeightRLOptimizer, ThompsonSamplingOptimizer
        from src.core.rl.bayesian_inference import BayesianEnsemble

        _HAS_RL = True
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        import logging  # noqa: F401  # O-32 迁移后此绑定变死（原为 get_logger(__name__)），按约定保留不删

        logger = get_logger(__name__)
        logger.warning(f"RL模块加载失败，将使用备用方案: {e}")
        _HAS_RL = False


from src.core.models.model_version_manager import (  # noqa: E402
    CURRENT_VERSION,
    MODEL_FILENAME,
    ModelVersionManager,
    VersionChangeLog,
)
from src.core.utils.errors import (  # noqa: E402
    ErrorSeverity,
    ModelLoadError,
    ModelPredictionError,
    ModelSaveError,
    ModelTrainingError,
    StructuredLogger,
    prediction_cache,
    structured_logger,
)

logger = get_logger(__name__)

# 【O-32 实例③ 2026-09-30 复检】本模块 logger 用 __name__ 命名（L127），命名空间
# `src.core.models.enhanced_predictor` **不在 PL5 下**；src/core/utils/logger.py:137-152
# 给 Python root 挂的 `root_fh` 级别是 WARNING ⇒ 本模块的 logger.info/debug 全部
# 被静默丢弃、永不落盘（实证：system.log 中本模块 217 条记录 100% 为 WARNING+，
# INFO 为 0）。O-15/O-23 打点恰好是 WARNING 级所以可见；**O-30 的两条是 INFO/DEBUG
# 级，启用后将成为"静默注入"**——注入是否发生、注入了哪些 digit 无任何留痕。
# 这里为 O-30 单独取 PL5 命名空间 logger（INFO 可落盘）。零数值影响：只换输出通道。
try:
    from src.core.utils.logger import get_logger as _get_pl5_logger

    _O30_LOG = _get_pl5_logger("enhanced_predictor.o30")
except Exception:  # 边界统一捕获：日志通道初始化失败绝不阻断预测主流程
    # 兜底仍走 PL5 命名空间（退回 __name__ logger 会被 root handler 再次丢弃）
    _O30_LOG = logging.getLogger("PL5.enhanced_predictor.o30")
    _O30_LOG.setLevel(logging.INFO)

# [O-18 二次降噪 2026-09-28] Top-K 边界打点的**进程级**去重状态。
# 背景：去重集合原先挂在实例属性上，而每个预测步骤都会重新 load 一个新 predictor
# 实例，导致进程内去重失效 —— 实测 2026-09-27 周期 system.log 仍产生 93 条
# TOPK-MARGIN（目标 ≤10）。改为模块级后，键 (pos, k) 保证单进程每位置最多 1 条告警，
# 单周期上限 5 条。纯观测状态，不参与任何数值判定。
# [O-23 E 方案 2026-09-28] copula τ 显著性门控开关。
# 语义：开启且训练期 N-09 检验「FDR-BH(q=0.05) 无显著跨位置依赖对」时，
#       预测期 p_copula 回退为均匀分布（该子模型本轮弃权），消除单调斜坡
#       经 15.5% 权重与 consistency 通道注入的方向偏置。
# 默认 False（不切生产）。开启流程（A/B 门）：
#   ① 【事实更正 2026-09-29 复检】copula_tau_sig 是**纯进程内**属性，
#      pickle 落盘的 model_state 里**没有**该键（加载端也没有回填路径），
#      即「随训练写入持久化」在当前代码下不成立。跨进程重新 load 时
#      getattr(self, "copula_tau_sig", None) 恒为 None → 门恒 fail-open
#      （静默不生效：日志上看起来开了、实际一次都不会降级）。
#      故开启前必须先补持久化（save_model 写 state / load_model 回填），
#      或在**同一进程内**训练后直接预测的路径上验证；否则本开关是空转。
#      为免再次出现「看起来开了实际没开」，门控启用但 sig 缺失时会打 WARNING
#      （见 _o23_apply_tau_gate 调用点）。
#   ② 空窗期将本常量改为 True 并本地 commit，当晚 22:00 生效；
#   ③ 对比开启前后各一晚的 8 码（churn 量化）与 merit ledger/RL 基线，
#      无劣化 → 保持开启；有劣化 → 改回 False 即回滚。
# fail-open：sig 缺失/异常/存在显著依赖对时，一律保持原 p_copula 不降级。
_O23_E_GATE_ENABLED = False


def _o23_apply_tau_gate(p_copula, tau_sig, pos, enabled):
    """O-23 E 方案门控（纯函数，可独立测试）。

    规则（fail-open）：
      enabled 且 tau_sig 有效且 n_significant_pairs == 0
        -> 返回 (均匀分布, True)（该子模型弃权：未检出跨位置依赖，
           逐数字联合密度在 ρ≈0 下是数学必然的单调斜坡，只携带方向偏置）；
      其余一切情况（sig 缺失/None/异常/存在显著依赖对/开关关闭）
        -> 返回 (原 p_copula, False)。
    """
    if not enabled:
        return p_copula, False
    try:
        if not tau_sig or int(tau_sig.get("n_significant_pairs", -1)) != 0:
            return p_copula, False
        return np.ones(10) / 10.0, True
    except Exception:
        return p_copula, False


# ── O-30 形态信号注入（2026-09-29 立项，门控驱动，默认关闭）───────────────────
# 需求：把 pattern_exhaustion 的形态/模式信号作为新信号注入融合。
#
# 立项结论（按 iid-gain-test-trap 决策树）：该"增益"主张与当前零假设检验的证据状态（v1–v5 未显出方向性）
# **不相容**，因此不得立为增益特性，合法定位是 **零假设守护监控** ——
# 预期稳态 = 门永远锁住（BELOW_GATE）。实测印证见 scripts/pattern_signal_gate.py：
#   全样本 n=238, p_perm=0.808 -> BELOW_GATE；
#   表观 +0.0169 / 样本外 -0.0167（**符号翻转**），落差 +3.35pp ≈ Type M 估计。
#
# 本开关与门控裁决构成双闸门，二者缺一即不注入（fail-safe）：
#   ① O30_PATTERN_INJECT_ENABLED = False（默认）
#   ② _O30_GATE_VERDICT 必须为 EDGE_DETECTED（默认 None = 未裁决）
# 即便门真被打开，也须先走 A/B：注入前后各一晚 8 码 churn + 命中率对照。
O30_PATTERN_INJECT_ENABLED = False
_O30_GATE_VERDICT = None  # None=未裁决；由 set_o30_gate_verdict() 写入
O30_INJECT_STRENGTH = 0.10  # 注入强度：目标 digit 概率下调比例


def set_o30_gate_verdict(verdict):
    """写入形态信号门控裁决（供审计/自学习调用）。传 None 表示撤回到未裁决。"""
    global _O30_GATE_VERDICT
    _O30_GATE_VERDICT = verdict


def _o30_apply_pattern_injection(p_final, exhausted_digits, strength=None):
    """O-30 形态信号加法注入（纯函数，可独立测试）。

    与已生效的「减法」通道（pattern_exhausted -> 跳过 over-digit 提权）不同，
    本函数是**主动**把 exhausted_digits 的概率质量转移到其余 digit。

    fail-safe：开关关闭 / 裁决非 EDGE_DETECTED / 输入非法 / 异常
        -> 一律返回 (原 p_final, False)，绝不改数值、绝不抛异常。
    """
    if not O30_PATTERN_INJECT_ENABLED:
        return p_final, False
    if _O30_GATE_VERDICT != "EDGE_DETECTED":
        return p_final, False
    try:
        s = float(O30_INJECT_STRENGTH if strength is None else strength)
        if not (0.0 < s < 1.0):
            return p_final, False
        digits = [int(d) for d in (exhausted_digits or []) if 0 <= int(d) < 10]
        if not digits:
            return p_final, False
        out = np.asarray(p_final, dtype=float)
        if out.shape != (10,):
            return p_final, False
        out = np.clip(out, 0.0, None)
        total = float(out.sum())
        if total <= 0:
            return p_final, False
        out = out / total
        moved = 0.0
        for d in digits:
            delta = out[d] * s
            if delta <= 0:
                continue
            out[d] -= delta
            moved += delta
        if moved <= 0:
            return p_final, False
        rest = float(out.sum())
        if rest <= 1e-12:  # 极端：全部质量都在目标 digit 上，放弃注入
            return p_final, False
        out = out / rest  # 剩余质量按原比例重分配并归一化
        # 无效注入守卫：若归一化后分布与原分布实质相同（典型=目标 digit 独占
        # 全部质量，降权后重分配又回到原点），必须报 False —— 否则下游会误以为
        # 已注入而重排 top_k，实际数值未变（误导性 applied=True）。
        base = np.clip(np.asarray(p_final, dtype=float), 0.0, None)
        bt = float(base.sum())
        if bt > 0 and float(np.max(np.abs(out - base / bt))) < 1e-12:
            return p_final, False
        return out, True
    except Exception:
        return p_final, False


_O15_MARGIN_SEEN = set()
_O15_MARGIN_SUPPRESSED = [0]  # 用 list 承载计数，避免在局部作用域引入 global 声明

# [O-23 影子观测 2026-09-28] copula 子模型退化（top8 单调斜坡）的进程级去重与计数。
# 与 O-15 的区别：斜坡是 ~100% 的**稳态**（非异常），故 WARNING 仅用于观测期取样，
# 观测期满后应降级 INFO（日志里带 expected_steady_state=1 提示）。
# _O23_RAMP_CNT = [hits, total]：承载真实命中率（含被去重抑制的），供逐轮复测。
_O23_RAMP_SEEN = set()
_O23_RAMP_CNT = [0, 0]

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 特征管道版本: 1 = 旧泄漏版本(包含当期值), 2 = shift后特征(有对齐问题), 3 = 正确时序对齐(X[i]→y[i+1])
# 当此版本号大于保存模型中的版本时, 将强制重新训练
# [F-01] 已递增至 4：LSTM 特征修复训练集泄漏后数值变化，强制触发模型重训以保持一致
FEATURE_PIPELINE_VERSION = 4

# 【P0修复 2026-09-01】深度模型(mamba/itransformer)的"代码行为指纹"。
# 背景：mamba 的输出投影是每次 forward 现场随机的局部变量、两个模型的 dropout 在
# 推理期未关闭、iTransformer 输入嵌入每次重新随机投影 —— 三者合计影响融合权重
# 57.7%(mamba 0.086 + itransformer 0.491)，使同一输入每次推理结果都不同。
# 这些缺陷已修复，但 pkl 中既有模型是"用有缺陷代码训练出来的"，且增量训练
# (incremental=True) 会保留旧模型永不重建，导致修复永远不生效。
# 故引入指纹：与 pkl 中记录值不符时，标记深度模型为 stale，
# 下次训练（无论增量/全量）强制重建这两个模型，其余模型(stacking 等)不受影响。
DEEP_MODEL_CODE_VERSION = "2026-09-01-p0-determinism"


# [F-04] RL 权重优化器为实验性死代码（fit_rl_online 无调用方，is_trained 恒 False）。
# 用环境变量门控（运行时读取，默认关闭），避免"未来启用即正确"的无效分支参与推理路径。
def is_rl_experimental_enabled() -> bool:
    """RL 模块实验性门控：设置 PL5_RL_EXPERIMENTAL=true 启用（默认关闭）。"""
    return os.environ.get("PL5_RL_EXPERIMENTAL", "false").lower() == "true"


class StackingEnsemble:
    """Stacking集成模型 - 增强版 V2

    改进点:
    - 可配置元学习器 (LogisticRegression / SGDClassifier-ElasticNet)
    - 交叉验证折数从3增加到5
    - 增强元特征工程: 预测概率标准差 + 基学习器一致性指标
    - 元学习器自动选择机制 (基于CV分数)
    """

    DEFAULT_BASE_CONFIG = {  # 类级可变默认按既有语义保留，待专项重构审查
        "n_estimators": 300,
        "max_depth": 12,
        "random_state": 42,
        "n_jobs": -1,
        "learning_rate": 0.1,
        "reg_alpha": 0.05,
        "reg_lambda": 0.5,
        "min_child_weight": 3,
        "subsample": 0.9,
        "colsample_bytree": 0.9,
        "num_leaves": 63,
        "min_split_gain": 0.01,
        "boosting_type": "gbdt",
        "objective": "multiclass",
        "num_class": 10,
    }

    RECOMMENDED_BASE_CONFIG = {  # 类级可变默认按既有语义保留，待专项重构审查
        "n_estimators": 500,
        "max_depth": 12,
        "random_state": 42,
        "n_jobs": -1,
        "learning_rate": 0.08,
        "reg_alpha": 0.05,
        "reg_lambda": 0.5,
        "min_child_weight": 3,
        "subsample": 0.9,
        "colsample_bytree": 0.9,
        "num_leaves": 63,
        "min_split_gain": 0.01,
        "boosting_type": "gbdt",
        "objective": "multiclass",
        "num_class": 10,
    }

    DEFAULT_META_CONFIG = {  # 类级可变默认按既有语义保留，待专项重构审查
        # 2026-11-24 默认值对齐生产 config/model_config.yaml（i.i.d. 保守取向：
        # 不在无信息的均匀数据上叠加增强元特征/做 CV 元学习器优选，避免过拟合）。
        "type": "logistic",
        "C": 1.0,
        "max_iter": 500,
        "l1_ratio": 0.5,
        "alpha": 0.0001,
        "cv_folds": 5,
        "auto_select": False,
        "enable_meta_features": False,
    }

    @classmethod
    def _get_model_configs(cls, config: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """根据配置获取基学习器配置字典（不包含lambda，可序列化）"""
        n_est = config.get("n_estimators", cls.DEFAULT_BASE_CONFIG["n_estimators"])
        max_d = config.get("max_depth", cls.DEFAULT_BASE_CONFIG["max_depth"])
        rs = config.get("random_state", cls.DEFAULT_BASE_CONFIG["random_state"])
        n_jobs = config.get("n_jobs", cls.DEFAULT_BASE_CONFIG["n_jobs"])
        lr = config.get("learning_rate", cls.DEFAULT_BASE_CONFIG["learning_rate"])

        # 简化基础模型数量，减少计算复杂度
        model_configs = {
            "rf": {
                "class": RandomForestClassifier,
                "params": {
                    "n_estimators": n_est // 2,
                    "max_depth": max_d // 2,
                    "random_state": rs,
                    "n_jobs": n_jobs,
                },
            },
        }

        # 只添加一个额外模型以保持多样性
        if _HAS_LIGHTGBM:
            model_configs["lgbm"] = {
                "class": LGBMClassifier,
                "params": {
                    "n_estimators": n_est // 2,
                    "max_depth": max_d // 2,
                    "random_state": rs,
                    "n_jobs": n_jobs,
                    "learning_rate": lr,
                    "verbose": -1,
                    # [OPT] 正则化增强 - 应对波动过高
                    "reg_alpha": config.get("reg_alpha", 0.1),
                    "reg_lambda": config.get("reg_lambda", 1.0),
                    "min_child_weight": config.get("min_child_weight", 5),
                    "subsample": config.get("subsample", 0.8),
                    "colsample_bytree": config.get("colsample_bytree", 0.8),
                    # [HPO V10.7+] num_leaves 由超参调优注入；与 max_depth 一致性约束
                    # （LightGBM 在 num_leaves 与 max_depth 同时设定时取两者先达上限者，
                    #  故上限设为 2**max_d，保证树深约束不被 num_leaves 架空）
                    "num_leaves": (
                        min(int(config.get("num_leaves", 31)), 2**max_d) if max_d > 0 else 31
                    ),
                },
            }
        elif _HAS_XGBOOST:
            model_configs["xgb"] = {
                "class": XGBClassifier,
                "params": {
                    "n_estimators": n_est // 2,
                    "max_depth": max_d // 2,
                    "random_state": rs,
                    "n_jobs": n_jobs,
                    "learning_rate": lr,
                    "use_label_encoder": False,
                    "eval_metric": "mlogloss",
                    "verbosity": 0,
                    # [OPT] 正则化增强 - 应对波动过高
                    "reg_alpha": config.get("reg_alpha", 0.1),
                    "reg_lambda": config.get("reg_lambda", 1.0),
                    "min_child_weight": config.get("min_child_weight", 5),
                    "subsample": config.get("subsample", 0.8),
                    "colsample_bytree": config.get("colsample_bytree", 0.8),
                },
            }
        else:
            model_configs["gbm"] = {
                "class": GradientBoostingClassifier,
                "params": {
                    "n_estimators": n_est // 2,
                    "max_depth": max_d // 2,
                    "random_state": rs,
                    "learning_rate": lr,
                },
            }

        return model_configs

    @classmethod
    def _build_base_models(cls, config: dict[str, Any]) -> dict[str, Any]:
        """根据配置构建基学习器字典（用于训练时）

        使用默认参数 c=cfg 在定义时捕获循环变量当前值（而非延迟绑定），
        确保每个基学习器获得正确的独立配置。
        """
        model_configs = cls._get_model_configs(config)
        models = {}
        for name, cfg in model_configs.items():
            models[name] = lambda c=cfg: c["class"](**c["params"])
        return models

    @classmethod
    def _build_meta_learner(cls, meta_config: dict[str, Any]):
        """根据配置构建元学习器"""
        meta_type = meta_config.get("type", "logistic")
        rs = 42

        if meta_type == "elasticnet" or meta_type == "sgd":
            return SGDClassifier(
                loss="modified_huber",
                penalty="elasticnet",
                alpha=meta_config.get("alpha", 0.0001),
                l1_ratio=meta_config.get("l1_ratio", 0.5),
                max_iter=meta_config.get("max_iter", 1000),
                random_state=rs,
                warm_start=True,
            )
        else:
            return LogisticRegression(
                C=meta_config.get("C", 1.0),
                max_iter=meta_config.get("max_iter", 500),
                solver="lbfgs",
                random_state=rs,
            )

    @classmethod
    def _compute_enhanced_meta_features(
        cls, oof_probas: np.ndarray, n_base: int, n_classes: int = 10
    ) -> np.ndarray:
        """计算增强元特征: 原始概率 + 标准差 + 一致性指标

        Args:
            oof_probas: shape (n_samples, n_base * n_classes) 基学习器OOF预测概率
            n_base: 基学习器数量
            n_classes: 分类数

        Returns:
            enhanced_meta_X: 增强后的元特征矩阵
        """
        n_samples = oof_probas.shape[0]
        base_proba = oof_probas.reshape(n_samples, n_base, n_classes)

        extra_features = []

        proba_std = np.std(base_proba, axis=1)
        extra_features.append(proba_std)

        proba_mean = np.mean(base_proba, axis=1)
        entropy_per_learner = -np.sum(base_proba * np.log(base_proba + 1e-12), axis=2)
        avg_entropy = np.mean(entropy_per_learner, axis=1)
        extra_features.append(avg_entropy.reshape(-1, 1))

        pred_labels = np.argmax(base_proba, axis=2)
        mode_pred = np.apply_along_axis(
            lambda x: np.bincount(x, minlength=n_classes).argmax(), 1, pred_labels
        )
        agreement = np.mean(pred_labels == mode_pred[:, None], axis=1)
        extra_features.append(agreement.reshape(-1, 1))

        pairwise_corr = []
        for i in range(n_base):
            for j in range(i + 1, n_base):
                corr = np.corrcoef(base_proba[:, i, :].ravel(), base_proba[:, j, :].ravel())[0, 1]
                pairwise_corr.append(corr)
        if pairwise_corr:
            mean_corr = np.mean(pairwise_corr)
            extra_features.append(np.full((n_samples, 1), mean_corr))

        variance_of_probs = np.var(proba_mean, axis=1)
        extra_features.append(variance_of_probs.reshape(-1, 1))

        enhanced = np.hstack([oof_probas] + extra_features)
        return enhanced

    def __init__(
        self,
        base_config: dict[str, Any] | None = None,
        meta_config: dict[str, Any] | None = None,
        model_config: ModelConfig | None = None,
    ):
        _mc = model_config or get_model_config()
        resolved_base = base_config or _mc.stacking_base_config()
        resolved_meta = meta_config or _mc.stacking_meta_config()

        if base_config is not None:
            self.base_config = {**self.DEFAULT_BASE_CONFIG, **base_config}
        else:
            self.base_config = {**self.DEFAULT_BASE_CONFIG, **resolved_base}

        if meta_config is not None:
            self.meta_config = {**self.DEFAULT_META_CONFIG, **meta_config}
        else:
            self.meta_config = {**self.DEFAULT_META_CONFIG, **resolved_meta}

        self.BASE_MODELS = self._build_base_models(self.base_config)
        self.position_models: dict[str, dict[str, Any]] = {}
        self.meta_models: dict[str, Any] = {}
        self.meta_scores: dict[str, float] = {}
        self._fitted = False

        logger.info(
            f"[Stacking V2] 初始化完成, 基学习器: {list(self.BASE_MODELS.keys())}, "
            f"元学习器类型: {self.meta_config['type']}, "
            f"CV折数: {self.meta_config['cv_folds']}, "
            f"增强元特征: {'开启' if self.meta_config['enable_meta_features'] else '关闭'}, "
            f"自动选择: {'开启' if self.meta_config['auto_select'] else '关闭'}"
        )

    def fit_position_models(
        self, data: pd.DataFrame, feature_cols: list[str]
    ) -> "StackingEnsemble":
        """逐位置训练 Stacking：基模型 TimeSeriesSplit 折外概率(OOF)拼装元特征，
                自动选择元学习器后拟合；完成后置 _fitted=True。返回 self。"""

        X = data[feature_cols].fillna(0).values
        cv_folds = self.meta_config.get("cv_folds", 5)
        tscv = TimeSeriesSplit(n_splits=cv_folds)

        for pos in POSITIONS:
            _pos_start = time.time()  # 每位置计时起点（供下方基模型心跳日志使用）
            y = data[pos].values.astype(int)
            logger.info(f"[Stacking V2] Training position {pos} (cv={cv_folds})...")

            n_base = len(self.BASE_MODELS)
            raw_meta_X = np.zeros((len(X), n_base * 10))

            base_fitted: dict[str, Any] = {}
            for b_idx, (name, base_fn) in enumerate(self.BASE_MODELS.items()):
                clf = base_fn()
                oof_proba = np.zeros((len(X), 10))

                for fold_tr, fold_val in tscv.split(X):
                    clf_fold = clone(clf)
                    clf_fold.fit(X[fold_tr], y[fold_tr])
                    raw = clf_fold.predict_proba(X[fold_val])
                    classes = clf_fold.classes_
                    for i, val_idx in enumerate(fold_val):
                        p = np.zeros(10)
                        for ci, c in enumerate(classes):
                            if 0 <= c <= 9:
                                p[c] = raw[i, ci]
                        oof_proba[val_idx] = self._safe_proba(p)

            raw_meta_X[:, b_idx * 10 : (b_idx + 1) * 10] = oof_proba
            logger.info(
                f"[心跳] 位置 {pos} 基模型 {name} 训练完成 "
                f"({b_idx+1}/{n_base}, 已用 {time.time()-_pos_start:.1f}s)"
            )

            clf.fit(X, y)
            base_fitted[name] = clf

            self.position_models[pos] = base_fitted

            enable_extra = self.meta_config.get("enable_meta_features", True)
            if enable_extra:
                meta_X = self._compute_enhanced_meta_features(raw_meta_X, n_base, n_classes=10)
                logger.info(
                    f"[Stacking V2] 位置{pos} 增强元特征维度: {raw_meta_X.shape[1]} -> {meta_X.shape[1]}"
                )
            else:
                meta_X = raw_meta_X

            auto_select = self.meta_config.get("auto_select", True)
            if auto_select:
                best_clf, best_score, selected_type = self._select_best_meta_learner(meta_X, y, pos)
                logger.info(
                    f"[Stacking V2] 位置{pos} 自动选择元学习器: {selected_type} (CV score={best_score:.4f})"
                )
            else:
                best_clf = self._build_meta_learner(self.meta_config)
                best_score = float(np.mean(cross_val_score(best_clf, meta_X, y, cv=tscv)))
                selected_type = self.meta_config.get("type", "logistic")

            best_clf.fit(meta_X, y)
            self.meta_models[pos] = best_clf
            self.meta_scores[pos] = best_score

        self._fitted = True
        return self

    def _select_best_meta_learner(
        self, meta_X: np.ndarray, y: np.ndarray, pos: str
    ) -> tuple[Any, float, str]:
        """自动选择最优元学习器

        候选:
        1. LogisticRegression (L2正则化)
        2. SGDClassifier with ElasticNet (L1+L2正则化)
        3. LogisticRegression with stronger regularization

        返回: (最佳模型实例, 最佳CV分数, 选择的类型名称)
        """
        candidates = {}

        lr_standard = LogisticRegression(
            C=self.meta_config.get("C", 1.0),
            max_iter=self.meta_config.get("max_iter", 500),
            solver="lbfgs",
            random_state=42,
        )
        scores_lr = cross_val_score(
            lr_standard, meta_X, y, cv=TimeSeriesSplit(n_splits=self.meta_config.get("cv_folds", 5))
        )
        candidates["logistic"] = (lr_standard, float(np.mean(scores_lr)))

        sgd_elastic = SGDClassifier(
            loss="modified_huber",
            penalty="elasticnet",
            alpha=self.meta_config.get("alpha", 0.0001),
            l1_ratio=self.meta_config.get("l1_ratio", 0.5),
            max_iter=self.meta_config.get("max_iter", 1000),
            random_state=42,
            warm_start=True,
        )
        scores_sgd = cross_val_score(
            sgd_elastic, meta_X, y, cv=TimeSeriesSplit(n_splits=self.meta_config.get("cv_folds", 5))
        )
        candidates["elasticnet"] = (sgd_elastic, float(np.mean(scores_sgd)))

        lr_strong = LogisticRegression(
            C=self.meta_config.get("C", 1.0) * 0.1,
            max_iter=self.meta_config.get("max_iter", 500) * 2,
            solver="lbfgs",
            random_state=42,
        )
        scores_strong = cross_val_score(
            lr_strong, meta_X, y, cv=TimeSeriesSplit(n_splits=self.meta_config.get("cv_folds", 5))
        )
        candidates["logistic_strong_reg"] = (lr_strong, float(np.mean(scores_strong)))

        best_type = max(candidates.keys(), key=lambda k: candidates[k][1])
        best_model, best_score = candidates[best_type]

        logger.debug(
            f"[Stacking V2 MetaSelect] 位置{pos} 候选分数: "
            f"{ {k: f'{v[1]:.4f}' for k, v in candidates.items()} }"
        )

        return clone(best_model), best_score, best_type

    @staticmethod
    def _safe_proba(proba: np.ndarray, n_classes: int = 10) -> np.ndarray:
        """概率向量 pad/截断到 n_classes 并归一化（1e-12 防零除）。"""

        out = np.zeros(n_classes)
        valid = min(len(proba), n_classes)
        out[:valid] = proba[:valid]
        return out / (out.sum() + 1e-12)

    def predict_proba_position(self, pos: str, x: np.ndarray) -> np.ndarray:
        """单位置预测：未训练/无模型回退均匀分布；基模型 OOF 元特征 -> 元学习器概率，
                含 monotonic_cst 兼容重试。"""

        if pos not in self.position_models or not self._fitted:
            return np.ones(10) / 10

        x2d = x.reshape(1, -1)
        n_base = len(self.position_models[pos])
        raw_meta_x = np.zeros((1, n_base * 10))

        for b_idx, (name, clf) in enumerate(self.position_models[pos].items()):
            try:
                raw = clf.predict_proba(x2d)[0]
            except AttributeError as e:
                if "monotonic_cst" in str(e):
                    for est in getattr(clf, "estimators_", []):
                        if hasattr(est, "tree_") and not hasattr(est, "monotonic_cst"):
                            est.monotonic_cst = None
                    raw = clf.predict_proba(x2d)[0]
                else:
                    raise
            classes = clf.classes_
            p = np.zeros(10)
            for ci, c in enumerate(classes):
                if 0 <= c <= 9:
                    p[c] = raw[ci]
            raw_meta_x[0, b_idx * 10 : (b_idx + 1) * 10] = self._safe_proba(p)

        enable_extra = self.meta_config.get("enable_meta_features", True)
        if enable_extra:
            meta_x = self._compute_enhanced_meta_features(raw_meta_x, n_base, n_classes=10)
        else:
            meta_x = raw_meta_x

        meta_clf = self.meta_models[pos]
        try:
            raw_meta = meta_clf.predict_proba(meta_x)[0]
        except AttributeError as e:
            if "monotonic_cst" in str(e):
                for est in getattr(meta_clf, "estimators_", []):
                    if hasattr(est, "tree_") and not hasattr(est, "monotonic_cst"):
                        est.monotonic_cst = None
                raw_meta = meta_clf.predict_proba(meta_x)[0]
            else:
                raise
        classes = meta_clf.classes_
        p = np.zeros(10)
        for ci, c in enumerate(classes):
            if 0 <= c <= 9:
                p[c] = raw_meta[ci]
        return self._safe_proba(p)

    def __getstate__(self):
        """自定义序列化方法，避免保存lambda函数"""
        state = self.__dict__.copy()
        # 删除不可序列化的BASE_MODELS（训练时使用，预测时不需要）
        if "BASE_MODELS" in state:
            del state["BASE_MODELS"]
        return state

    def __setstate__(self, state):
        """自定义反序列化方法，重新构建BASE_MODELS"""
        self.__dict__.update(state)
        # 重新构建BASE_MODELS（如果需要的话）
        if "base_config" in state and "BASE_MODELS" not in state:
            self.BASE_MODELS = self._build_base_models(self.base_config)


# === 原始逐模型分数无损落盘（审计 / 图谱重融合回测专用） ===
# 写入 data/archive/raw_model_scores.jsonl，每行一条 {period,position,6向量,weights_used}。
# 失败静默，绝不波及主预测链路。仅在 predict(period=...) 显式传入期号时落盘，
# 回测循环（未传 period）自动跳过，避免重复/脏数据。
_RAW_SCORE_PATH = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "data"
    / "archive"
    / "raw_model_scores.jsonl"
)
_RAW_SCORE_FIELDS = ("p_stacking", "p_hmm", "p_copula", "p_bsts", "p_mamba", "p_itransformer")

# === 融合管道中间量落盘（2026-10-20·可审计性补洞） ===
# 背景（2026-10-20 实测）：用 raw_model_scores.jsonl + weights_used 复现归档 fused_probs，
# 270 条中仅 60 条（22.2%）偏差 <2e-5，最大偏差 1.32e-01 ⇒ 融合链上存在未落盘的后处理。
# 根因定位：反饥饿校正之后还有三层改写——① top3_gap 二次温度 ② 短窗结构后验混合(SWB)
# ③ 人工校正回拉。此前均无快照，导致任何事后「训练推理逻辑拆解」只能反推、无法对账。
# 本函数把逐层快照 append 到 data/archive/fusion_trace.jsonl：
#   **纯只读落盘，绝不改任何概率/排序/top_k**；失败静默（WARNING 留痕）不影响预测。
_FUSION_TRACE_PATH = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "data"
    / "archive"
    / "fusion_trace.jsonl"
)
_FUSION_TRACE_STAGES = (
    "p_fused",
    "p_scaled",
    "p_voted",
    "consistency",
    "p_after_mix",
    "p_after_mix_norm",
    "p_after_floor",
    "p_after_gap",
    "p_after_swb",
    "p_after_human",
    "p_final",
)


def _persist_fusion_trace(period, position, trace):
    """把融合管道逐层快照 append 到 jsonl（审计/归因用）；失败静默不影响预测。"""

    if period is None:
        return
    try:
        _FUSION_TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "period": int(period),
            "position": position,
            "ts": now_utc8().isoformat(timespec="seconds"),
        }
        for key in (
            "temperature",
            "mix_weights",
            "spread_cond",
            "floor_applied",
            "weights_used",
            "strategy_weights",
            "calib",
        ):
            if key in trace:
                rec[key] = trace[key]
        for key in _FUSION_TRACE_STAGES:
            vec = trace.get(key)
            if vec is None:
                continue
            # 逐字段容错：单个向量脏/维度错只跳过该字段，不得连坐整条记录
            # （否则一条脏数据会让整期该位置的 trace 全丢，反而制造审计盲区）。
            try:
                arr = np.asarray(vec, dtype=float).ravel()
            except (TypeError, ValueError):
                continue
            if arr.size != 10:
                continue
            rec[key] = [round(float(x), 6) for x in arr.tolist()]
        with open(_FUSION_TRACE_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        # 落盘失败必须静默：绝不影响预测结果与 nightly 周期
        logger.warning(f"[enhanced_predictor.py:_persist_fusion_trace] 静默异常已留痕: {e!r}")


def _persist_raw_model_scores(period, position, vectors, weights_used, calib=None):
    """把各模型**校准前**的原始概率向量与当次权重 append 到 jsonl（供事后审计/RL 训练）。

    ⛔ 必须传校准前向量：本文件的契约是「raw」。校准后的向量会让下游
    （signal_gate / conformal / weight_set_evaluator）把它当"真实 6 模型分布"误用，
    并让按 calib 再校一次的消费方发生**双重收缩**（O-105，2026-10-24）。
    ``calib`` 记录当次实际生效的逐模型策略签名，保证
    「raw 向量 + calib + weights_used ⇒ p_fused」可完整复现。
    """

    if period is None:
        return
    try:
        _RAW_SCORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "period": int(period),
            "position": position,
            "ts": now_utc8().isoformat(timespec="seconds"),
            "weights_used": {k: round(float(v), 5) for k, v in (weights_used or {}).items()},
        }
        if calib:
            rec["calib"] = dict(calib)
        for name in _RAW_SCORE_FIELDS:
            # 【O-113 2026-10-27】兼容两种键空间：调用方传的是 `_raw_vec_precalib`
            # （键为裸模型名 stacking/hmm/…，见 :2970-2977），而 `_RAW_SCORE_FIELDS`
            # 是落盘字段名（p_stacking/…）。原实现只按 p_* 查 ⇒ 键名改名后
            # `vectors.get("p_stacking")` 恒 None ⇒ 自期号 2026284 起每行只剩
            # period/position/ts/weights_used/calib，6 个逐模型概率向量**静默全丢**
            # （实测 390 行中最后含 p_* 的是 2026283，之后 15 行全空），
            # 而文件仍在每轮正常追加 ⇒ 外观健康、内容空壳，属静默降级。
            # 两种键都试，任一命中即写；两者皆无才算真的缺失。
            vec = vectors.get(name)
            if vec is None and isinstance(name, str) and name.startswith("p_"):
                vec = vectors.get(name[2:])
            if vec is None:
                continue
            arr = np.asarray(vec, dtype=float).ravel()
            rec[name] = [round(float(x), 5) for x in arr.tolist()]
        with open(_RAW_SCORE_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        # 落盘失败必须静默：绝不影响预测结果与 nightly 周期
        logger.warning(f"[enhanced_predictor.py:L688] 静默异常已留痕: {e!r}")


def _norm_cdf(z: float) -> float:
    """标准正态 CDF（纯 stdlib，避免引入 scipy 依赖）。"""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _kendall_tau_significance(
    tau_matrix: "np.ndarray", n_obs: int, q: float = 0.05
) -> dict[str, Any]:
    """对 Kendall τ 矩阵做「显著性检验」而非「幅度阈值」二值判决。

    关键修正（2026-08-27）：平均 |τ| 很小（接近 0）**不等于** τ=0。
    正确结论须基于假设检验——每个位置对的 τ 在样本量下是否与 0
    有统计显著差异。用解析 z 检验 + 多位置对 FDR-BH 校正。

    - 标准误（无结近似，大样本稳健）: SE(τ) = sqrt(2*(2n+5) / (9n(n-1)))
    - z = |τ| / SE；双侧 p = 2*(1 - Φ(|z|))
    - 对全部位置对 p 值做 FDR-BH(q) 校正，统计「显著对」数量

    Returns:
        dict(mean_abs_tau, max_abs_tau, max_tau_p, n_pairs, n_significant_pairs)
    """
    mask = ~np.eye(tau_matrix.shape[0], dtype=bool)
    off = tau_matrix[mask]
    abs_off = np.abs(off)
    out = {
        "mean_abs_tau": float(np.mean(abs_off)) if abs_off.size else 0.0,
        "max_abs_tau": float(np.max(abs_off)) if abs_off.size else 0.0,
        "max_tau_p": float("nan"),
        "n_pairs": int(abs_off.size),
        "n_significant_pairs": 0,
    }
    if n_obs <= 3 or not abs_off.size:
        return out

    # 解析法标准误（无结近似）；彩票 digit 多结，大样本下仍稳健
    se = math.sqrt(2.0 * (2 * n_obs + 5) / (9.0 * n_obs * (n_obs - 1)))
    if not (se > 0) or math.isnan(se):
        return out

    pvals = []
    for t in off:
        z = abs(float(t)) / se
        pvals.append(2.0 * (1.0 - _norm_cdf(z)))
    pvals_arr = np.array(pvals, dtype=float)

    argmax_off = int(np.argmax(abs_off))
    out["max_tau_p"] = float(pvals_arr[argmax_off])

    # FDR-BH 校正：找到满足 p_(i) <= (i/m)*q 的最大 i
    m = pvals_arr.size
    order = np.argsort(pvals_arr, kind="stable")  # 【C1 确定性】稳定排序（值序不受影响，仅消除平秩抖动）
    passed = np.where(pvals_arr[order] <= (np.arange(1, m + 1) / m) * q)[0]
    out["n_significant_pairs"] = int(passed.max() + 1) if passed.size else 0
    return out


def _apply_replay_weight_decisions(weights: dict, decisions: list) -> dict | None:
    """【R3/O-4·全降保护】应用经验回放 decisions 到权重快照（纯函数：无 IO、无副作用）。

    规则：
      - 仅处理已知 6 融合模型键，未知键/空调整跳过（与既有消费端语义一致）；
      - 加法调整 + 有界 [0.03, 0.60] + L1 归一化（保留原行为）；
      - 【全降保护】当"实际生效的调整全部为 degrade（纯降权）"时返回 None 跳过本次：
        加法降权后再归一化会把降权量被动分配给未被调整的模型
        （实例：0.25→0.2614 反向抬升），与"降权弱模型"语义相悖；
        零假设参照语境下所有 credible 模型均劣于基线意味着没有可提权对象，
        此时不动权重是最诚实的行为（证伪即收手）。

    Returns:
        调整并归一化后的新权重 dict；None 表示本次跳过（调用方保持原权重）。
    """
    _known_union = {"stacking", "hmm", "copula", "bsts", "mamba", "itransformer"}
    w_full = {k: float(v) for k, v in (weights or {}).items()}
    effective = []
    for _d in decisions or []:
        _m = (_d or {}).get("name")
        if _m not in w_full or _m not in _known_union:
            continue
        _adj = float((_d or {}).get("weight_adjust", 0.0) or 0.0)
        if _adj == 0.0:
            continue
        effective.append((_m, _adj))
    if not effective:
        return None
    _n_boost = sum(1 for _m, _adj in effective if _adj > 0)
    _n_degrade = sum(1 for _m, _adj in effective if _adj < 0)
    if _n_boost == 0 and _n_degrade >= 2:
        # 【全降保护】多模型同时降权且无任何提权对象：加法降权后的归一化会把
        # 降权量整体转移给未被调整（不 credible）的模型（0.25→0.2614 反向抬升），
        # "降权弱模型"语义反转；且典型战绩 lo≈0.79<0.80 基线属噪声级常态差异，
        # 不应驱动权重调整（证伪即收手）。单模型降权不在保护内（该模型占比
        # 确实下降、意图达成，且保留 P-3 修复的 degrade 通道可达性）。
        return None
    adjusted = False
    for _m, _adj in effective:
        _new = max(0.03, min(0.60, w_full[_m] + _adj))
        if _new != w_full[_m]:
            adjusted = True
        w_full[_m] = _new
    if not adjusted:
        return None
    _known = [k for k in w_full if k in _known_union]
    _s = sum(w_full[k] for k in _known)
    if _s <= 0:
        return None
    return {k: (w_full[k] / _s if k in _known else w_full[k]) for k in w_full}


def _human_correction_path() -> "Path":
    """人批准校正产物路径（logs/applied_corrections.json）；测试可 monkeypatch。"""

    return (
        Path(__file__).resolve().parent.parent.parent.parent
        / "logs"
        / "applied_corrections.json"
    )


# ---------------------------------------------------------------------------
# 【P1 · 校准收缩（影子）· 2026-10-28】
# ---------------------------------------------------------------------------
# 依据（62 期去重实证，3100 个概率单元 / nats 每观测）：
#   锐化偏置 B = mean_all(-log p) - ln10 = +0.019243  ← Jensen 保证 B>=0，纯害
#   实测超额 O = mean_true(-log p_y) - ln10 = +0.016338
#   条件增益 G = B - O = +0.002904                    ← 只占 B 的 15.1%
# 幂律收缩 p ∝ p^alpha 的最优指数 alpha* = 0.08（解析 G/(2B)=0.076 与之吻合），
# bootstrap(1000) 95% CI = [0.00, 0.66] ⇒「现有倾斜幅度过大」在 95% 置信下成立。
# 样本外固定常数评估（常数不参与拟合，无泄漏；逐期配对 t）：
#   alpha=0.50 → -0.013014 nats/观测 (t=-2.36, p=0.021)
#   alpha=0.75 → -0.007728 nats/观测 (t=-2.80, p=0.007)
#   LOO 逐期选 alpha：100% 落在 alpha<1
# 决定性性质：p^alpha 是严格单调变换 ⇒ 任意 alpha>0 逐位保持 top-k 排序
# （310 个 (期,位置) 单元实测 0 处不一致）⇒ 客户拿到的 8 个号码一个都不变。
# 本轮只做影子：新增 fused_probs_shrunk 供离线选型；fused_probs / top_k /
# probabilities 全部逐位不变。是否启用等一期影子数据后再定。
SHRINK_ALPHA_DEFAULT = 0.5


def _shrink_alpha() -> float:
    """影子收缩指数（PL5_SHRINK_ALPHA 可覆盖；缺失/非法/越界一律回落默认值）。"""
    raw = os.environ.get("PL5_SHRINK_ALPHA")
    if raw is None or str(raw).strip() == "":
        return SHRINK_ALPHA_DEFAULT
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return SHRINK_ALPHA_DEFAULT
    if not np.isfinite(v) or v < 0.0 or v > 5.0:
        return SHRINK_ALPHA_DEFAULT
    return v


def _shadow_shrink(p, alpha):
    """返回 p^alpha 重归一化后的 10 维数组；任何异常/不可用情形返回 None。

    ⛔ 不修改入参；不写文件；不向上抛异常（影子通道绝不允许阻断主链）。
    alpha==1.0 视为「无收缩」返回 None（不落冗余键）。
    """
    try:
        arr = np.asarray(p, dtype=float).ravel()
        if arr.size != 10 or alpha == 1.0:
            return None
        if not np.all(np.isfinite(arr)) or float(arr.min()) < 0.0:
            return None
        if alpha <= 0.0:
            return np.full(10, 0.1, dtype=float)
        with np.errstate(invalid="ignore", divide="ignore"):
            w = np.power(np.clip(arr, 1e-12, None), alpha)
            s = float(w.sum())
            if not np.isfinite(s) or s <= 0.0:
                return None
            return w / s
    except Exception:
        return None


class EnhancedPL5Predictor:
    """
    增强型PL5预测器 V10.0

    新增功能:
    1. RL自适应权重优化 (Actor-Critic)
    2. 贝叶斯不确定性量化 (MC Dropout)
    3. 真正的HMM时序建模
    4. 多元Copula联合分布
    5. Thompson Sampling探索策略
    6. 并行化训练
    """

    # ── 融合默认权重（唯一真源：src/core/constants.py::FUSION_DEFAULT_WEIGHTS）──
    # 【2026-11-14 单一真源】此前同一组权重有 4 份手抄字面量：本类、
    # online_regret_weights.DEFAULT_WEIGHTS、regime_router._IID_WEIGHTS、
    # self_learning 策略建议里的 base（后者由「同值字面量」AST 守卫实测发现）。
    # 各份归一化和都恰为 1.0 ⇒ 单看任何一份都自洽，只有互相比对才暴露漂移
    # （hmm 0.10 vs 0.15、mamba 0.20 vs 0.15，各 5pp）。
    # 现四处统一 dict(FUSION_DEFAULT_WEIGHTS)，数值逐位不变（测试锁字面量 + 锁同源）。
    # 为何是这组值（三条依据，均为实测）：
    #   ① 有实证来历：2026-09-29 影子回放（真实 archive 187 期）选其为阻尼收缩锚点，
    #      命中率 0.7351 vs 均匀锚点 0.7297；本文件这份原无回放记录（来自 4→6 模型扩展）。
    #   ② 它是**实际生效值**：prediction_enhancements.regret_apply=true ⇒ predict 每轮经
    #      _get_dynamic_weights 的 `self.weights = rw` 覆盖为 regret_weights.json 的值，
    #      而该 state 长期 ≈ 这组值（L∞=7.17e-04，全期 deadzone 几乎没动过）；
    #      本文件这份原与之 L∞=5.07e-02，只在 regret 不可用/不新鲜时兜底。
    #   ③ 兜底值必须与实际值一致：否则 regret 一旦失效，权重会静默跳 5pp（无任何学习事件）。
    # ⛔ 反向（改回 hmm=0.10/mamba=0.20）实测 dw_linf 由 7.710e-05 跳到 1.499e-02（194 倍）
    #   越过 decision_floor=1e-4 ⇒ skipped=False 真的写盘并覆盖生产权重
    #   （hmm→0.13518、mamba→0.164246），等于「统一常量」顺手激活整条学习链，故不采用。
    # 取副本而非直接引用真源对象：类级可变默认按既有语义保留（见 O-121 待专项），
    # 若有人原地改 self.DEFAULT_WEIGHTS / 类属性，不能污染其他消费者。
    DEFAULT_WEIGHTS = dict(FUSION_DEFAULT_WEIGHTS)

    # 6 模型融合契约键（与 model_names / DEFAULT_WEIGHTS 一致，使用 bsts 而非历史别名 bayesian）
    _CONTRACT_6 = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
    # 历史别名 -> 契约键（model_config.yaml 曾误用 bayesian 指代 bsts，
    # 见 2026-09-20 T-2 修复；其权重应并入 bsts，避免融合中静默丢弃）
    _WEIGHT_ALIASES = {"bayesian": "bsts"}

    @staticmethod
    def _coerce_contract_weights(raw) -> dict:
        """将任意权重 dict 归一到 6 模型融合契约（防御性，幂等，可单测）。

        - 历史别名 bayesian -> bsts（models/enhanced_predictor 仅契约键 bsts；
          bayesian 为 config 拼写错误遗留，权重并入 bsts 而非丢弃）。
        - 缺失键用 DEFAULT_WEIGHTS 补齐；非契约键剔除。
        - 归一化到和为 1.0（数值稳定性护栏）。
        返回新 dict，不改动入参。入参为空/非 dict 时回退 DEFAULT_WEIGHTS。
        """
        if not isinstance(raw, dict) or not raw:
            return EnhancedPL5Predictor.DEFAULT_WEIGHTS.copy()
        merged: dict = {}
        for k, v in raw.items():
            if not isinstance(k, str) or not isinstance(v, (int, float)):
                continue
            ck = EnhancedPL5Predictor._WEIGHT_ALIASES.get(k, k)
            merged[ck] = merged.get(ck, 0.0) + float(v)
        out: dict = {}
        for m in EnhancedPL5Predictor._CONTRACT_6:
            out[m] = merged[m] if (m in merged and merged[m] > 0) else EnhancedPL5Predictor.DEFAULT_WEIGHTS.get(m, 0.0)
        _ws = sum(out.values())
        if _ws > 0:
            out = {m: w / _ws for m, w in out.items()}
        return out

    def __init__(self, model_config: ModelConfig | None = None):
        self._mc = model_config or get_model_config()
        self.stacking: dict[str, StackingEnsemble] = {}
        self.hmm_models: dict[str, HiddenMarkovModel] = {}
        self.copula_model: MultivariateCopula | None = None
        self.bsts_models: dict[str, BayesianStructuralTimeSeries] = {}

        self.mamba_predictor: Any | None = None
        self.itransformer_predictor: Any | None = None
        # 【P0修复 2026-09-01】深度模型代码指纹；None 表示"未知/未从 pkl 载入" => 视为 stale
        self._deep_model_code_version: str | None = None
        self.bayesian_quantifier: Any | None = None

        self.rl_optimizer: ModelWeightRLOptimizer | None = None
        self.thompson_sampler: ThompsonSamplingOptimizer | None = None

        self.feature_cols: list[str] = []
        self.trained_feature_dim: int = 0
        self.is_trained = False
        # 【2026-08-27 P0修复】契约断裂标志：predict 因特征严重失配回退均匀分布时置 True，
        # 供调度器/巡检识别"预测变废"而非静默成功。
        self.contract_failure: bool = False
        self.trained_period: int | None = None  # 训练时使用的最新数据期号
        # 确保权重符合 6 模型融合契约（bsts 键；兼容历史 bayesian 别名；归一化）
        self.weights = self._coerce_contract_weights(self._mc.model_weights())

        # 注入 prediction_enhancements 配置(默认开关全 false -> 零行为改动)
        self._enhancement_cfg = self._load_enhancement_config()

        # 【策略驱动】深度策略优化选中的策略权重覆盖（None=使用动态/RL权重）。
        # 见 apply_strategy_weights() 与 predict_position 融合分支。
        self._strategy_weights = None
        # 【策略驱动·集成模式】'weighted_average'(默认) | 'voting'（由选中策略覆盖）
        self.ensemble_method = "weighted_average"
        # 【2026-11-03 F1·客户拍板】融合口径：
        #   consensus = 出现次数优先（共识优先）：top8 先按「被几个模型选中」排，
        #               同次数再按平均名次排 —— 破解「多模型都给出、加权平均却丢掉」
        #   weighted  = 原口径 0.65*概率加权 + 0.25*投票（保留回退）
        # 实测（345 位次 / 69 期，6 模型齐全）：
        #   weighted 0.7594 ｜ 纯 _top_k_voting 0.7594 ｜ consensus 0.8029
        #   McNemar p=0.1006 未达显著 ⇒ 方向性证据；已按客户要求上线并保留开关。
        # 回退方式：设置环境变量 PL5_FUSION_MODE=weighted
        self.fusion_mode = str(os.environ.get("PL5_FUSION_MODE", "consensus")).strip().lower()
        if self.fusion_mode not in ("consensus", "weighted"):
            logger.warning(
                "[Fusion] 未知 fusion_mode=%r，回退 weighted", self.fusion_mode
            )
            self.fusion_mode = "weighted"
        # 【策略驱动·特征选择】'all' | 'rfe'（由选中策略覆盖；供调度任务抽取阶段使用）
        self.feature_selection_method = None

        # 【阶段3·可配置上限·2026-08-24】
        # 单模型权重最大约束。不再是写死天花板，而是可由配置/学习策略放宽的上界护栏。
        # 默认 0.50 仅防融合脆化；学习若积累出某模型持续高置信证据，可上调此值让经验主导。
        _cap = (self._enhancement_cfg or {}).get("max_model_weight_cap", 0.50)
        try:
            self._max_weight_cap = float(_cap) if _cap else 0.50
        except (TypeError, ValueError) as _sil_exc:
            logger.debug("[静默异常留痕] M-19 L794: %s", _sil_exc)
            self._max_weight_cap = 0.50

        self.models_dir = Path(__file__).parent.parent.parent.parent / "models"
        self.models_dir.mkdir(parents=True, exist_ok=True)

        self.version_manager = ModelVersionManager(self.models_dir)

        self._states_history: list[np.ndarray] = []
        self._rewards_history: list[float] = []

        self._model_performance_history: dict[str, list[float]] = {
            "stacking": [],
            "hmm": [],
            "copula": [],
            "bsts": [],
            "mamba": [],
            "itransformer": [],
        }
        self._model_penalties: dict[str, float] = {}
        self._performance_window = self._mc.get_int("rl_optimizer.performance_window", 30)
        self._prediction_results_cache: list[dict] = []
        self._incremental_start_period: int | None = None

        rl_ts_cfg = self._mc.get_dict("rl_optimizer.thompson_sampling", {})
        # 【2026-08-21】Thompson 环同步扩展到 6 模型(mamba/itransformer 补齐)——
        # 此前 update_with_feedback 对二者会 KeyError(被上层捕获为告警)。
        self._thompson_weight_params: dict[str, dict[str, float]] = {
            "stacking": {
                "alpha": rl_ts_cfg.get("initial_alpha", 2.0),
                "beta": rl_ts_cfg.get("initial_beta", 3.0),
            },
            "hmm": {"alpha": 1.5, "beta": 4.0},
            "copula": {
                "alpha": rl_ts_cfg.get("initial_alpha", 2.0),
                "beta": rl_ts_cfg.get("initial_beta", 3.0),
            },
            "bsts": {"alpha": 1.5, "beta": 4.0},
            "mamba": {
                "alpha": rl_ts_cfg.get("initial_alpha", 2.0),
                "beta": rl_ts_cfg.get("initial_beta", 3.0),
            },
            "itransformer": {
                "alpha": rl_ts_cfg.get("initial_alpha", 2.0),
                "beta": rl_ts_cfg.get("initial_beta", 3.0),
            },
        }

        # 【V11.0】自适应学习率控制器（反馈驱动 LR 闭环）。懒加载+故障隔离，
        # 若不可用则 _merge_lr 自动回退到标量 learning_rate，绝不影响训练。
        try:
            from src.core.adaptive import AdaptiveLRController

            self._adaptive_lr = AdaptiveLRController(self._mc)
        except Exception as _exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[EnhancedPredictor] AdaptiveLRController 不可用(回退标量LR): {_exc}")
            self._adaptive_lr = None

    def _merge_lr(self, fit_kwargs: dict[str, Any], clf: Any) -> dict[str, Any]:
        """将自适应 per-round 学习率注入 fit 参数；失败则原样返回(标量LR回退)。"""
        if self._adaptive_lr is None:
            return fit_kwargs
        try:
            lr_kwargs = self._adaptive_lr.attach_to_clf(clf, getattr(clf, "n_estimators", None))
            for k, v in lr_kwargs.items():
                if k == "callbacks":
                    fit_kwargs.setdefault("callbacks", [])
                    if isinstance(v, (list, tuple)):
                        fit_kwargs["callbacks"].extend(v)
                    else:
                        fit_kwargs["callbacks"].append(v)
                else:
                    fit_kwargs[k] = v
            if lr_kwargs:
                logger.info(f"[AdaptiveLR] 已注入 per-round 学习率到 {type(clf).__name__}")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[AdaptiveLR] 注入失败，回退标量LR: {exc}")
        return fit_kwargs

    @property
    def deep_models_stale(self) -> bool:
        """深度模型(mamba/itransformer)是否由旧版缺陷代码训练、需强制重建。

        【P0修复 2026-09-01】mamba 输出投影每次随机、两模型推理期未关 dropout、
        iTransformer 输入嵌入每次重新随机投影 —— 三者使同一输入每次推理结果不同。
        缺陷已修，但增量训练会保留旧模型，故用代码指纹判定存量模型是否需重建。
        """
        return self._deep_model_code_version != DEEP_MODEL_CODE_VERSION

    def fit(
        self,
        df: pd.DataFrame,
        feature_cols: list[str],
        parallel: bool = True,
        incremental: bool = False,
    ) -> "EnhancedPL5Predictor":
        """训练增强模型

        Args:
            df: 训练数据
            feature_cols: 特征列
            parallel: 是否并行训练
            incremental: 是否增量训练
        """
        # 【SSL 产物桥接 2026-11-07】训练侧接入口：与 predict() 共用同一
        # build_ssl_context / 同一配置 / 同一产物（口径一致性由 fingerprint 钉死）。
        # 默认关闭（PL5_SSL_BRIDGE 未设/关值）=> 立即返回 None，零文件 I/O、
        # 零重模块 import、零行为改动。启用态下参数**只用于契约一致性守护与审计
        # 留痕**，不参与任何训练数值计算：产物终态 NOT_ADMITTED 未准入、171 列
        # 契约锁定、D6 未验证不进生产。⛔ 任何缺失/损坏/口径冲突显式抛错，不静默降级。
        from src.core.ssl_pretrain.bridge import (
            SSLBridgeError,
            build_ssl_context,
            describe,
        )

        _ssl_ctx = build_ssl_context("train")
        if _ssl_ctx is None:
            self._ssl_context = None
        else:
            if len(feature_cols) != _ssl_ctx.contract_cols:
                raise SSLBridgeError(
                    "train", _ssl_ctx.artifact_path,
                    f"训练特征列数 {len(feature_cols)} != 锁定契约 {_ssl_ctx.contract_cols}；"
                    f"禁止加载 SSL 产物（契约禁弱化/禁叠加）",
                )
            self._ssl_context = _ssl_ctx
            logger.info(
                "[ssl_bridge] train context bound: %s | parameters=%s | feature_policy=%s",
                describe(_ssl_ctx), _ssl_ctx.parameters(), _ssl_ctx.feature_policy(),
            )
        # 导入资源管理模块
        from src.core.utils.resource_manager import (
            check_system_resources,
            get_optimal_workers,
            get_resource_summary,
            suggest_batch_size,
        )

        # 检查系统资源
        if not check_system_resources():
            logger.warning(f"系统资源使用较高: {get_resource_summary()}")
            logger.warning("将调整并行度以避免资源过度使用")
            parallel = False
        from concurrent.futures import ThreadPoolExecutor, as_completed

        previous_trained_period = self.trained_period
        self.feature_cols = feature_cols
        self._incremental_start_period = previous_trained_period if incremental else None
        # 记录训练时使用的最新数据期号，用于判断新周期是否需要重新训练
        if "period" in df.columns and len(df) > 0:
            self.trained_period = int(df["period"].iloc[-1])  # 记录数据最新期号
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_FEATURE_ENGINEERING,
            {
                "data_rows": len(df),
                "feature_count": len(feature_cols),
                "parallel": parallel,
                "incremental": incremental,
            },
        )
        start_time = time.time()

        try:
            logger.debug(f"[训练步骤] 开始训练 - {now_utc8().strftime('%H:%M:%S')}")

            # 检查是否为增量学习
            if incremental:
                logger.debug(f"[训练步骤] 执行增量学习 - {now_utc8().strftime('%H:%M:%S')}")
                logger.info("[EnhancedPredictor] 执行增量学习")

                # 尝试加载现有模型
                if hasattr(self, "is_trained") and self.is_trained:
                    logger.info("[EnhancedPredictor] 加载现有模型进行增量学习")
                else:
                    # 如果模型未训练，则执行完整训练
                    logger.debug("[训练步骤] 模型未训练，执行完整训练")
                    incremental = False

            X = df[feature_cols].fillna(0).values
            actual_dim = X.shape[1]

            if actual_dim == 0:
                raise ValueError(
                    f"[EnhancedPredictor] 特征维度为0, 请检查feature_cols: {feature_cols}"
                )

            self.trained_feature_dim = actual_dim
            logger.debug(f"[训练步骤] 特征维度: {actual_dim}, 特征列数: {len(feature_cols)}")
            logger.info(
                f"[EnhancedPredictor V10] 训练特征维度: {actual_dim}, 特征列数: {len(feature_cols)}"
            )

            missing_cols = [c for c in feature_cols if c not in df.columns]
            if missing_cols:
                logger.warning(
                    f"[EnhancedPredictor] 以下特征列不存在于数据中(将用0填充): {missing_cols}"
                )

            logger.debug(f"[训练步骤] 开始训练位置模型 - {now_utc8().strftime('%H:%M:%S')}")
            if parallel:
                # 使用资源管理器获取最优的工作线程数
                optimal_workers = get_optimal_workers()
                max_workers = min(optimal_workers, len(POSITIONS))
                logger.info(f"使用最优工作线程数: {max_workers}")

                # 根据资源使用情况调整训练强度
                base_batch_size = 32
                adjusted_batch_size = suggest_batch_size(base_batch_size)
                if adjusted_batch_size != base_batch_size:
                    logger.info(
                        f"根据资源使用情况调整批处理大小: {base_batch_size} -> {adjusted_batch_size}"
                    )

                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    futures = {}

                    # 获取资源使用情况
                    from src.core.utils.resource_manager import get_resource_manager

                    resource_usage = get_resource_manager().get_resource_usage()

                    for pos in POSITIONS:
                        if incremental and pos in self.stacking:
                            # 增量学习：只更新现有模型
                            logger.debug(f"[训练步骤] 提交位置 {pos} 增量学习任务")
                            future = executor.submit(
                                self._incremental_update_position_models,
                                df,
                                feature_cols,
                                pos,
                                resource_usage,
                            )
                        else:
                            # 完整训练
                            future = executor.submit(
                                self._fit_position_models, df, feature_cols, pos, resource_usage
                            )
                            logger.debug(f"[训练步骤] 提交位置 {pos} 训练任务")
                        futures[future] = pos

                    for future in as_completed(futures):
                        pos = futures[future]
                        try:
                            result = future.result()
                            self.stacking[pos] = result["stacking"]
                            self.hmm_models[pos] = result["hmm"]
                            self.bsts_models[pos] = result["bsts"]
                            logger.debug(
                                f"[训练步骤] 位置 {pos} 训练完成 - {now_utc8().strftime('%H:%M:%S')}"
                            )
                            logger.info(f"[EnhancedPredictor] 位置 {pos} 训练完成")
                        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.exception(
                                f"[EnhancedPredictor] 位置 {pos} 训练失败: {e}", exc_info=True
                            )
                            raise ModelTrainingError(
                                f"Position {pos} training failed: {e}",
                                model_name=f"position_{pos}",
                                operation="fit",
                                original_error=e,
                                severity=ErrorSeverity.ERROR_SEVERITY_HIGH,
                            )
            else:
                # 获取资源使用情况
                from src.core.utils.resource_manager import get_resource_manager

                resource_usage = get_resource_manager().get_resource_usage()

                for pos in POSITIONS:
                    try:
                        logger.debug(
                            f"[训练步骤] 开始训练位置 {pos} - {now_utc8().strftime('%H:%M:%S')}"
                        )
                        if incremental and pos in self.stacking:
                            # 增量学习：只更新现有模型
                            logger.debug(f"[训练步骤] 执行位置 {pos} 增量学习")
                            result = self._incremental_update_position_models(
                                df, feature_cols, pos, resource_usage
                            )
                        else:
                            # 完整训练
                            result = self._fit_position_models(
                                df, feature_cols, pos, resource_usage
                            )
                        self.stacking[pos] = result["stacking"]
                        self.hmm_models[pos] = result["hmm"]
                        self.bsts_models[pos] = result["bsts"]
                        logger.debug(
                            f"[训练步骤] 位置 {pos} 训练完成 - {now_utc8().strftime('%H:%M:%S')}"
                        )
                        logger.info(
                            f"[心跳] 位置 {pos} 训练完成 (serial, {POSITIONS.index(pos)+1}/{len(POSITIONS)})"
                        )
                    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                        raise ModelTrainingError(
                            f"Position {pos} training failed: {e}",
                            model_name=f"position_{pos}",
                            operation="fit",
                            original_error=e,
                            severity=ErrorSeverity.ERROR_SEVERITY_HIGH,
                        )

            if incremental and self.copula_model is not None:
                logger.info("[EnhancedPredictor] 增量模式保留现有 Copula 模型")
            else:
                logger.debug(
                    f"[训练步骤] 开始训练Copula模型 - {now_utc8().strftime('%H:%M:%S')}"
                )
                position_matrix = df[POSITIONS].values.astype(float)
                copula_cfg = self._mc.copula_config()
                self.copula_model = MultivariateCopula(
                    copula_type=copula_cfg.get("type", "gaussian"),
                    regularization=copula_cfg.get("regularization", 1e-6),
                    auto_select=copula_cfg.get("auto_select", False),
                )
                self.copula_model.fit(position_matrix)
                logger.debug(
                    f"[训练步骤] Copula模型训练完成 - {now_utc8().strftime('%H:%M:%S')}"
                )
                logger.info("[EnhancedPredictor] Copula模型训练完成")
                # N-09 观测: 排列五五位置设计独立, 零假设参照下 Kendall's tau 应趋近 0。
                # 优化(2026-08-27): 用「显著性检验」替代「幅度阈值」二值判决。
                #   幅度接近0 ≠ 等于0; 正确结论须基于假设检验(每个位置对 τ 是否与0有
                #   统计显著差异), 经解析 z 检验 + 多位置对 FDR-BH 校正后, 才能下"无依赖"论断。
                #   仅记录不阻断训练。
                try:
                    tau = self.copula_model._compute_kendall_tau(position_matrix)
                    n_obs = int(position_matrix.shape[0])
                    sig = _kendall_tau_significance(tau, n_obs, q=0.05)
                    # 【O-23 E 方案 2026-09-28】持久化 τ 显著性结果供预测期门控
                    # （_o23_apply_tau_gate）；训练期只写实例属性，不改 pkl 契约。
                    self.copula_tau_sig = dict(sig)
                    if sig["n_significant_pairs"] == 0:
                        # 关键修正: 幅度接近0 ≠ 等于0。只下「统计显著」结论,
                        # 不下「i.i.d.退化/噪声」铁论(噪声须由预测增益评估, 非仅凭幅度)。
                        logger.info(
                            f"[N-09] Copula 跨位置 Kendall τ 观测 (n={n_obs}): "
                            f"平均|τ|={sig['mean_abs_tau']:.4f}, "
                            f"最大|τ|={sig['max_abs_tau']:.4f}(p={sig['max_tau_p']:.3f}), "
                            f"FDR-BH(q=0.05)显著位置对=0/{sig['n_pairs']}。"
                            f"在样本量下各位置对 τ 与0无统计显著差异——"
                            f"'接近0≠等于0', 仅表明未检出可检出的跨位置依赖; "
                            f"copula 联合特征是否噪声须结合预测增益评估, 不下退化论断。"
                        )
                    else:
                        logger.warning(
                            f"[N-09] Copula 跨位置 Kendall τ 观测 (n={n_obs}): "
                            f"平均|τ|={sig['mean_abs_tau']:.4f}, "
                            f"最大|τ|={sig['max_abs_tau']:.4f}(p={sig['max_tau_p']:.3f}), "
                            f"FDR-BH(q=0.05)显著位置对={sig['n_significant_pairs']}/{sig['n_pairs']}。"
                            f"存在统计显著的跨位置依赖, copula 联合特征可能携带真实信号。"
                        )
                except Exception as _tau_e:  # 观测性, 绝不阻断训练  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[N-09] Kendall tau 观测跳过: {_tau_e}")
                    self.copula_tau_sig = None  # 显式置空：fail-open 口径（见 _o23_apply_tau_gate）

            # 尝试训练Mamba模型（使用优化参数）
            logger.debug(f"[训练步骤] 开始训练Mamba模型 - {now_utc8().strftime('%H:%M:%S')}")
            try:
                if incremental and self.mamba_predictor is not None and not self.deep_models_stale:
                    logger.info("[EnhancedPredictor] 增量模式保留现有 Mamba 模型")
                    raise StopIteration
                if incremental and self.mamba_predictor is not None and self.deep_models_stale:
                    # 【P0修复 2026-09-01】存量 Mamba 由缺陷代码训练(输出投影每次随机)，
                    # 增量模式也必须重建，否则修复永不生效。
                    logger.warning(
                        "[EnhancedPredictor] Mamba 为缺陷代码训练的存量模型，"
                        "增量模式强制重建"
                    )
                from src.core.models.mamba_predictor import MultiPositionMambaPredictor

                self.mamba_predictor = MultiPositionMambaPredictor(
                    n_layers=2,  # 减少层数
                    d_model=32,  # 减少维度
                    d_state=8,  # 减少状态维度
                    seq_length=20,  # 减少序列长度
                )
                # 准备Mamba训练数据
                mamba_data = {pos: df[pos].values for pos in POSITIONS}
                self.mamba_predictor.fit(mamba_data, epochs=20, verbose=False)
                logger.debug(
                    f"[训练步骤] Mamba模型训练完成 - {now_utc8().strftime('%H:%M:%S')}"
                )
                logger.info("[EnhancedPredictor] Mamba模型训练完成")
            except StopIteration as e:
                logger.warning(f"[enhanced_predictor.py:L1182] 静默异常已留痕: {e!r}")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[训练步骤] Mamba模型训练失败(非致命): {e}")
                logger.warning(f"[EnhancedPredictor] Mamba模型训练失败(非致命): {e}")
                self.mamba_predictor = None

            # 尝试训练iTransformer模型（使用优化参数）
            logger.debug(
                f"[训练步骤] 开始训练iTransformer模型 - {now_utc8().strftime('%H:%M:%S')}"
            )
            try:
                if (
                    incremental
                    and self.itransformer_predictor is not None
                    and not self.deep_models_stale
                ):
                    logger.info("[EnhancedPredictor] 增量模式保留现有 iTransformer 模型")
                    raise StopIteration
                if (
                    incremental
                    and self.itransformer_predictor is not None
                    and self.deep_models_stale
                ):
                    # 【P0修复 2026-09-01】存量 iTransformer 的输入嵌入每次重新随机投影，
                    # 训练与推理用的是两套投影，heads_W 学的是"每次都在变的输入"。
                    # 增量模式也必须重建，否则修复永不生效。
                    logger.warning(
                        "[EnhancedPredictor] iTransformer 为缺陷代码训练的存量模型，"
                        "增量模式强制重建"
                    )
                from src.core.models.itransformer_predictor import iTransformerPredictor

                self.itransformer_predictor = iTransformerPredictor(
                    n_layers=2,  # 减少层数
                    d_model=32,  # 减少维度
                    n_heads=2,  # 减少头数
                    d_ff=64,  # 减少前馈网络维度
                    seq_length=20,  # 减少序列长度
                )
                # 准备iTransformer训练数据
                itrans_data = {pos: df[pos].values for pos in POSITIONS}
                self.itransformer_predictor.fit(itrans_data, epochs=20, verbose=False)
                logger.debug(
                    f"[训练步骤] iTransformer模型训练完成 - {now_utc8().strftime('%H:%M:%S')}"
                )
                logger.info("[EnhancedPredictor] iTransformer模型训练完成")
            except StopIteration as e:
                logger.warning(f"[enhanced_predictor.py:L1229] 静默异常已留痕: {e!r}")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[训练步骤] iTransformer模型训练失败(非致命): {e}")
                logger.warning(f"[EnhancedPredictor] iTransformer模型训练失败(非致命): {e}")
                self.itransformer_predictor = None

            logger.debug(f"[训练步骤] 初始化贝叶斯量化器 - {now_utc8().strftime('%H:%M:%S')}")
            try:
                if incremental and self.bayesian_quantifier is not None:
                    logger.info("[EnhancedPredictor] 增量模式保留现有贝叶斯量化器")
                    raise StopIteration
                from src.core.models.bayesian_uncertainty import (
                    EnhancedBayesianQuantifier,
                )

                self.bayesian_quantifier = EnhancedBayesianQuantifier(calibration_alpha=0.1)
                logger.debug(
                    f"[训练步骤] 贝叶斯量化器初始化完成 - {now_utc8().strftime('%H:%M:%S')}"
                )
                logger.info("[EnhancedPredictor] 贝叶斯不确定性量化器初始化完成")
            except StopIteration as e:
                logger.warning(f"[enhanced_predictor.py:L1248] 静默异常已留痕: {e!r}")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[训练步骤] 贝叶斯量化器初始化失败(非致命): {e}")
                logger.warning(f"[EnhancedPredictor] 贝叶斯量化器初始化失败(非致命): {e}")
                self.bayesian_quantifier = None

            # 检查V10模块训练状态
            v10_modules_fitted = (
                self.mamba_predictor is not None
                and self.itransformer_predictor is not None
                and self.bayesian_quantifier is not None
            )
            if not v10_modules_fitted:
                logger.warning(
                    f"[EnhancedPredictor V10] V10模块训练不完整: "
                    f"Mamba={self.mamba_predictor is not None}, "
                    f"iTransformer={self.itransformer_predictor is not None}, "
                    f"Bayesian={self.bayesian_quantifier is not None}"
                )

            logger.debug(f"[训练步骤] 加载RL模块 - {now_utc8().strftime('%H:%M:%S')}")
            _load_rl_modules()
            if _HAS_RL and ThompsonSamplingOptimizer is not None:
                rl_ts_cfg = self._mc.get_dict("rl_optimizer.thompson_sampling", {})
                self.thompson_sampler = ThompsonSamplingOptimizer(
                    n_arms=rl_ts_cfg.get("n_arms", len(POSITIONS))
                )
            else:
                self.thompson_sampler = None

            if is_rl_experimental_enabled() and _HAS_RL and ModelWeightRLOptimizer is not None:
                rl_cfg = self._mc.rl_config()
                # 【2026-08-21】n_models 4->6(动作空间对齐 6 模型集成); state_dim 默认统一 128
                # (与 _build_rl_state 128 维一致, 原 64 默认是失效注释残留)。RL 现为回退路径
                # (fit_rl_online 无调用方, is_trained 恒 False), 但动作空间须与生产一致, 未来启用即正确。
                self.rl_optimizer = ModelWeightRLOptimizer(
                    n_models=rl_cfg.get("n_models", 6), state_dim=rl_cfg.get("state_dim", 128)
                )
                logger.info("[RL] 实验性 RL 模块已启用（PL5_RL_EXPERIMENTAL=true）")
            else:
                self.rl_optimizer = None
                if not is_rl_experimental_enabled():
                    logger.debug("[RL] RL 模块未启用（设置 PL5_RL_EXPERIMENTAL=true 可启用）")

            # 当基础模块训练成功时，就标记为已训练（V10模块为可选）
            basic_modules_fitted = (
                bool(self.stacking)
                and bool(self.hmm_models)
                and self.copula_model is not None
                and bool(self.bsts_models)
            )
            self.is_trained = basic_modules_fitted

            if not self.is_trained:
                logger.warning("[EnhancedPredictor V10] 模型训练不完整，部分模块缺失")
                logger.warning(f"  基础模块: {'完整' if basic_modules_fitted else '缺失'}")
                logger.warning(f"  V10模块: {'完整' if v10_modules_fitted else '缺失'}")
            else:
                logger.info("[EnhancedPredictor V10] 基础模型训练完成")
                if v10_modules_fitted:
                    logger.info("[EnhancedPredictor V10] V10模块训练完成")
                else:
                    logger.info("[EnhancedPredictor V10] V10模块训练跳过")

            duration_ms = (time.time() - start_time) * 1000
            logger.debug(
                f"[训练步骤] 训练完成，耗时: {duration_ms/1000:.2f} 秒 - {now_utc8().strftime('%H:%M:%S')}"
            )
            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_FEATURE_ENGINEERING,
                duration_ms,
                {
                    "positions_trained": len(POSITIONS),
                    "models": ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"],
                    "incremental": incremental,
                },
            )
            return self

        except ModelTrainingError:
            raise
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            duration_ms = (time.time() - start_time) * 1000
            logger.debug(f"[训练步骤] 训练失败: {e} - {now_utc8().strftime('%H:%M:%S')}")
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_FEATURE_ENGINEERING,
                ModelTrainingError(str(e), operation="fit", original_error=e),
                duration_ms,
            )
            raise ModelTrainingError(
                f"Model training failed: {e}", operation="fit", original_error=e
            )

    def _fit_accepts_sample_weight(self, estimator) -> bool:
        """检查 estimator.fit 是否接受 sample_weight（防御性，避免对不支持的模型硬传）。"""
        try:
            import inspect
            sig = inspect.signature(estimator.fit)
            return "sample_weight" in sig.parameters
        except (TypeError, ValueError) as _sil_exc:
            logger.debug("[静默异常留痕] M-19 L1316: %s", _sil_exc)
            return False

    def _fit_position_models(
        self,
        df: pd.DataFrame,
        feature_cols: list[str],
        pos: str,
        resource_usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """训练单个位置的所有模型 - 增强版

        时序对齐: X[i] → y[i+1]
        用第i期的特征（包含第i期的 wan/qian 等值）预测第i+1期的号码
        这样预测时直接用最后一行特征即可，训练/预测完全一致
        """
        X_all = df[feature_cols].fillna(0).values
        y_all = df[pos].values.astype(int)

        # 关键: 时序对齐 X[i] → y[i+1]
        # 丢弃最后一行 X（没有对应的 y）和第一行 y（没有对应的 X）
        X = X_all[:-1]  # 第0期 ~ 第N-2期的特征
        y = y_all[1:]  # 第1期 ~ 第N-1期的号码（即下一期）
        seq = y_all.reshape(-1, 1)

        # 【训练层改造·路线A】温和时间权重：让模型略微在意近期，同时保留长基线先验。
        # 线性斜坡 alpha(默认0.2)：最新样本权重=1+alpha、最早=1.0，归一化到均值1。
        # 严格指数半衰期(100-150期)在 N≈7700 下会丢弃前~6900期、破坏长基线，故用温和斜坡；
        # alpha 可经 model_config.time_weight_alpha 调大以增强近期敏感。
        # 【2026-09-16·Q-26 近期权重治理】treatment 走 A/B 门：实验 'time_weight_recency'
        # RUNNING 时 alpha=0.6（增强近期敏感），否则 control=配置值（默认 0.2，行为不变）。
        try:
            _tw_get = getattr(self._mc, "get", lambda k, d: d)
            _tw_enabled = bool(_tw_get("time_weight_enabled", True))
            _tw_alpha = float(_tw_get("time_weight_alpha", 0.2))
            # 【2026-09-16·Q-26】滚动训练窗口选项（默认关=0 全量历史，行为不变）：
            # >0 时仅用最近 N 期训练（X/y/seq 同步尾部截取），供"历史仅参考、
            # 近期主导"的受控实验路径；须与 time_weight 一样经 A/B 验证后再启用。
            _rtw = int(_tw_get("rolling_train_window", 0) or 0)
        except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[静默异常留痕] M-19 L1349: %s", _sil_exc)
            _tw_alpha, _tw_enabled, _rtw = 0.2, True, 0
        if _tw_enabled and self._recency_ab_active():
            _tw_alpha = 0.6  # treatment：A/B 实验期间增强近期敏感
            logger.info(
                "[时间权重] 近期权重 A/B 实验(time_weight_recency) RUNNING: "
                f"alpha 提升至 treatment={_tw_alpha:.2f} (control=配置值)"
            )
        if _rtw > 0 and len(X) > _rtw:
            logger.info(
                f"[时间权重] 滚动训练窗口生效: 仅用最近 {_rtw} 期训练 (原 {len(X)} 期)"
            )
            X = X[-_rtw:]
            y = y[-_rtw:]
            seq = seq[-_rtw:]
        time_sw = None
        if _tw_enabled and len(X) > 1:
            _idx = np.arange(len(X), dtype=float)
            _raw = 1.0 + _tw_alpha * (_idx / max(1, len(X) - 1))
            time_sw = _raw / _raw.mean()
            logger.info(
                f"[时间权重] 位置{pos} 启用温和时间权重 alpha={_tw_alpha:.2f} "
                f"(最新/最早≈{1 + _tw_alpha:.2f}x, 保留长基线)"
            )

        # 【2026-07-16 心跳】重阶段静默会被看门狗(45min)误判 hung。此处起各子步骤
        # 均打心跳，确保 legit 长训练期间日志持续推进。
        _pos_start = time.time()
        logger.info(f"[心跳] 位置 {pos} 模型训练开始 (特征维={X.shape[1]}, 样本={len(X)})")

        # 导入资源管理模块
        from src.core.utils.resource_manager import get_resource_summary

        # 根据资源使用情况调整模型复杂度
        high_resource_usage = False
        if resource_usage:
            high_resource_usage = (
                resource_usage["cpu"]["over_threshold"]
                or resource_usage["memory"]["over_threshold"]
            )

        if high_resource_usage:
            logger.info(f"资源使用较高 {get_resource_summary()}，将降低模型复杂度")

        # 创建StackingEnsemble并只训练当前位置
        stacking = StackingEnsemble(model_config=self._mc)

        # 手动训练单个位置，避免训练所有位置
        cv_folds = stacking.meta_config.get("cv_folds", 5)
        # 根据资源使用情况调整交叉验证折数
        if high_resource_usage:
            cv_folds = max(3, cv_folds - 2)
            logger.info(f"调整交叉验证折数: {cv_folds}")

        tscv = TimeSeriesSplit(n_splits=cv_folds)

        n_base = len(stacking.BASE_MODELS)
        # 根据资源使用情况调整基础模型数量
        if high_resource_usage and n_base > 3:
            # 只使用前3个基础模型
            base_models = list(stacking.BASE_MODELS.items())[:3]
            n_base = 3
            logger.info(f"调整基础模型数量: {n_base}")
        else:
            base_models = list(stacking.BASE_MODELS.items())

        raw_meta_X = np.zeros((len(X), n_base * 10))

        base_fitted: dict[str, Any] = {}

        # 计算类别权重 - 处理号码分布不平衡
        from sklearn.utils.class_weight import compute_class_weight

        class_weights = compute_class_weight(class_weight="balanced", classes=np.unique(y), y=y)
        class_weight_dict = {cls: weight for cls, weight in zip(np.unique(y), class_weights)}

        for b_idx, (name, base_fn) in enumerate(base_models):
            clf = base_fn()
            oof_proba = np.zeros((len(X), 10))

            # 添加类别权重和早停机制
            if hasattr(clf, "set_params"):
                params = {}

                if "class_weight" in clf.get_params():
                    params["class_weight"] = class_weight_dict

                if "n_estimators" in clf.get_params():
                    n_est = int(clf.get_params().get("n_estimators", 200))
                    params["n_estimators"] = n_est
                    params["verbose"] = 0

                    if "early_stopping_rounds" in clf.get_params():
                        params["early_stopping_rounds"] = 15
                        # XGBoost 3.x 已无 'multi_error' 指标名，正确为 'mlogloss'
                        params["eval_metric"] = "mlogloss"

                if params:
                    clf.set_params(**params)

            for fold_tr, fold_val in tscv.split(X):
                clf_fold = clone(clf)

                fit_kwargs = {}
                if (
                    hasattr(clf_fold, "early_stopping_rounds")
                    and "xgboost" not in type(clf_fold).__module__
                ):
                    fit_kwargs["eval_set"] = [(X[fold_val], y[fold_val])]
                    fit_kwargs["early_stopping_rounds"] = 10

                _fold_kw = self._merge_lr(fit_kwargs, clf_fold)
                if time_sw is not None and self._fit_accepts_sample_weight(clf_fold):
                    _fold_kw["sample_weight"] = time_sw[fold_tr]
                clf_fold.fit(X[fold_tr], y[fold_tr], **_fold_kw)
                raw = clf_fold.predict_proba(X[fold_val])
                classes = clf_fold.classes_
                for i, val_idx in enumerate(fold_val):
                    p = np.zeros(10)
                    for ci, c in enumerate(classes):
                        if 0 <= c <= 9:
                            p[c] = raw[i, ci]
                    oof_proba[val_idx] = stacking._safe_proba(p)

            raw_meta_X[:, b_idx * 10 : (b_idx + 1) * 10] = oof_proba

            final_fit_kwargs = {}
            if hasattr(clf, "early_stopping_rounds") and "xgboost" not in type(clf).__module__:
                final_fit_kwargs["eval_set"] = [(X, y)]
                final_fit_kwargs["early_stopping_rounds"] = 15

            _final_kw = self._merge_lr(final_fit_kwargs, clf)
            if time_sw is not None and self._fit_accepts_sample_weight(clf):
                _final_kw["sample_weight"] = time_sw
            clf.fit(X, y, **_final_kw)
            base_fitted[name] = clf

        stacking.position_models[pos] = base_fitted

        enable_extra = stacking.meta_config.get("enable_meta_features", True)
        # 根据资源使用情况调整是否启用额外特征
        if high_resource_usage:
            enable_extra = False
            logger.info("禁用额外特征以降低计算复杂度")

        if enable_extra:
            meta_X = stacking._compute_enhanced_meta_features(raw_meta_X, n_base, n_classes=10)
        else:
            meta_X = raw_meta_X

        auto_select = stacking.meta_config.get("auto_select", True)
        # 根据资源使用情况调整是否自动选择元学习器
        if high_resource_usage:
            auto_select = False
            logger.info("禁用自动选择元学习器以降低计算复杂度")

        if auto_select:
            best_clf, best_score, selected_type = stacking._select_best_meta_learner(meta_X, y, pos)
        else:
            best_clf = stacking._build_meta_learner(stacking.meta_config)
            best_score = float(np.mean(cross_val_score(best_clf, meta_X, y, cv=tscv)))
            stacking.meta_config.get('type', 'logistic')

        _meta_kw = {}
        if time_sw is not None and self._fit_accepts_sample_weight(best_clf):
            _meta_kw["sample_weight"] = time_sw
        best_clf.fit(meta_X, y, **_meta_kw)
        stacking.meta_models[pos] = best_clf
        stacking.meta_scores[pos] = best_score
        stacking._fitted = True
        # 【V11.0】记录训练反馈到自适应LR闭环（meta CV 分作为 oof 验证分代理）
        if self._adaptive_lr is not None:
            try:
                _cycle = str(self.trained_period) if self.trained_period else "unknown"
                # 真实训练-验证 gap：全量训练分 − 时序CV验证分（乐观性估计），替代原硬编码 0.0/False
                _train_score = (
                    float(best_clf.score(meta_X, y)) if best_clf is not None else float(best_score)
                )
                _gap = max(0.0, _train_score - float(best_score))
                _overfit = _gap > 0.05
                self._adaptive_lr.record_training_feedback(
                    cycle=_cycle,
                    oof_val_score=float(best_score),
                    train_val_gap=_gap,
                    overfit=_overfit,
                    n_estimators=self._mc.get_int("stacking.base_config.n_estimators"),
                    base_lr=self._adaptive_lr.default_base_lr,
                    schedule_type=self._adaptive_lr.default_schedule.value,
                )
            except Exception as _exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[AdaptiveLR] 反馈记录失败(忽略): {_exc}")
        logger.info(
            f"[心跳] 位置 {pos} Stacking 元学习器完成 (score={best_score:.4f}, "
            f"已用 {time.time()-_pos_start:.1f}s)"
        )

        # 增强的HMM训练
        hmm_cfg = self._mc.hmm_config()
        # 根据资源使用情况调整HMM参数
        if high_resource_usage:
            hmm_n_states = max(2, hmm_cfg.get("n_states", 4) - 2)
            hmm_n_mixtures = max(1, hmm_cfg.get("n_mixtures", 2) - 1)
            logger.info(f"调整HMM参数: 状态数={hmm_n_states}, 混合数={hmm_n_mixtures}")
        else:
            hmm_n_states = hmm_cfg.get("n_states", 4)
            hmm_n_mixtures = hmm_cfg.get("n_mixtures", 2)

        # 自动选择最佳HMM参数
        best_hmm = None
        best_hmm_score = -float("inf")

        # 尝试不同的HMM参数组合
        if not high_resource_usage:
            state_options = [hmm_n_states - 1, hmm_n_states, hmm_n_states + 1]
            state_options = [s for s in state_options if s >= 2 and s <= 8]
            mixture_options = [hmm_n_mixtures, hmm_n_mixtures + 1]
            mixture_options = [m for m in mixture_options if m >= 1 and m <= 3]

            for n_states in state_options:
                for n_mixtures in mixture_options:
                    try:
                        hmm_candidate = HiddenMarkovModel(
                            n_states=n_states,
                            n_mixtures=n_mixtures,
                            auto_select=False,
                            criterion="bic",
                        )
                        hmm_candidate.fit(seq)
                        score = -hmm_candidate.score(seq)
                        if score > best_hmm_score:
                            best_hmm_score = score
                            best_hmm = hmm_candidate
                    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"HMM参数组合 ({n_states}, {n_mixtures}) 训练失败: {e}")

        if best_hmm is None:
            # 如果自动选择失败，使用默认参数
            best_hmm = HiddenMarkovModel(
                n_states=hmm_n_states,
                n_mixtures=hmm_n_mixtures,
                auto_select=hmm_cfg.get("auto_select", False),
                criterion=hmm_cfg.get("criterion", "bic"),
            )
            best_hmm.fit(seq)
        logger.info(f"[心跳] 位置 {pos} HMM 训练完成 (已用 {time.time()-_pos_start:.1f}s)")

        # 增强的BSTS训练
        bsts_cfg = self._mc.bsts_config()
        # 根据资源使用情况调整BSTS参数
        if high_resource_usage:
            n_posterior_samples = max(500, bsts_cfg.get("n_posterior_samples", 1000) // 2)
            trend_window = max(10, bsts_cfg.get("trend_window", 20) // 2)
            logger.info(f"调整BSTS参数: 后验样本数={n_posterior_samples}, 趋势窗口={trend_window}")
        else:
            n_posterior_samples = bsts_cfg.get("n_posterior_samples", 1000)
            trend_window = bsts_cfg.get("trend_window", 20)

        bsts = BayesianStructuralTimeSeries(
            trend_window=trend_window,
            seasonality_period=bsts_cfg.get("seasonality_period"),
            outlier_threshold=bsts_cfg.get("outlier_threshold", 2.5),
            n_posterior_samples=n_posterior_samples,
            confidence_level=bsts_cfg.get("confidence_level", 0.95),
        )
        bsts.fit(seq)
        logger.info(f"[心跳] 位置 {pos} BSTS 训练完成 (已用 {time.time()-_pos_start:.1f}s)")

        logger.info(f"[心跳] 位置 {pos} 全部模型训练完成 (总耗时 {time.time()-_pos_start:.1f}s)")
        return {"stacking": stacking, "hmm": best_hmm, "bsts": bsts}

    def _incremental_update_position_models(
        self,
        df: pd.DataFrame,
        feature_cols: list[str],
        pos: str,
        resource_usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """增量更新单个位置的所有模型 - 增强版

        时序对齐: X[i] → y[i+1]（与 _fit_position_models 一致）
        """
        update_df = df
        start_period = self._incremental_start_period
        incremental_window = self._mc.get_int("training.incremental_window", 120)
        if start_period is not None and "period" in df.columns:
            periods = pd.to_numeric(df["period"], errors="coerce")
            new_rows = np.flatnonzero(periods.to_numpy() > start_period)
            if len(new_rows) > 0:
                first_new = int(new_rows[0])
                context = min(first_new, max(10, incremental_window // 4))
                begin = max(0, first_new - context)
                update_df = df.iloc[begin:]
            else:
                update_df = df.tail(incremental_window)
        else:
            update_df = df.tail(incremental_window)

        X_all = update_df[feature_cols].fillna(0).values
        y_all = update_df[pos].values.astype(int)

        # 关键: 时序对齐 X[i] → y[i+1]
        X = X_all[:-1]
        y = y_all[1:]
        seq = y_all.reshape(-1, 1)

        if len(X) == 0 or len(y) == 0:
            raise ValueError(f"位置 {pos} 没有可用增量样本")

        logger.info(f"[EnhancedPredictor] 执行位置 {pos} 的增量学习")

        # 获取现有模型
        stacking = self.stacking[pos]
        hmm = self.hmm_models[pos]
        bsts = self.bsts_models[pos]

        # 增量更新Stacking模型
        logger.info("[EnhancedPredictor] 增量更新Stacking模型")

        # 对每个基础模型进行增量更新
        for name, model in stacking.position_models[pos].items():
            if hasattr(model, "warm_start"):
                model.warm_start = True
                if hasattr(model, "n_estimators"):
                    # 增加树的数量
                    model.n_estimators += 10
                    # 添加自适应学习率
                    if hasattr(model, "learning_rate"):
                        # 随着训练轮数增加，逐渐降低学习率
                        current_lr = model.learning_rate
                        new_lr = max(0.001, current_lr * 0.95)
                        model.learning_rate = new_lr
                        logger.info(
                            f"[EnhancedPredictor] 调整 {name} 模型学习率: {current_lr} -> {new_lr}"
                        )
                    logger.info(
                        f"[EnhancedPredictor] 增量更新 {name} 模型，增加至 {model.n_estimators} 棵树"
                    )
                    model.fit(X, y)
            elif hasattr(model, "partial_fit"):
                # 对于支持partial_fit的模型
                model.partial_fit(X, y)
                logger.info(f"[EnhancedPredictor] 增量更新 {name} 模型")

        # 增量更新元学习器
        if pos in stacking.meta_models:
            meta_model = stacking.meta_models[pos]
            # 重新计算元特征
            n_base = len(stacking.position_models[pos])
            raw_meta_X = np.zeros((len(X), n_base * 10))

            for b_idx, (name, model) in enumerate(stacking.position_models[pos].items()):
                raw = model.predict_proba(X)
                classes = model.classes_
                for i in range(len(X)):
                    p = np.zeros(10)
                    for ci, c in enumerate(classes):
                        if 0 <= c <= 9:
                            p[c] = raw[i, ci]
                    raw_meta_X[i, b_idx * 10 : (b_idx + 1) * 10] = p

            # 计算增强元特征
            enable_extra = stacking.meta_config.get("enable_meta_features", True)
            if enable_extra:
                meta_X = stacking._compute_enhanced_meta_features(raw_meta_X, n_base, n_classes=10)
            else:
                meta_X = raw_meta_X

            # 增量更新元学习器
            if hasattr(meta_model, "partial_fit"):
                meta_model.partial_fit(meta_X, y)
            else:
                meta_model.fit(meta_X, y)
            logger.info("[EnhancedPredictor] 增量更新元学习器")

        # 增量更新HMM模型
        logger.info("[EnhancedPredictor] 增量更新HMM模型")
        if hasattr(hmm, "partial_fit"):
            hmm.partial_fit(seq)
        else:
            # 对于不支持partial_fit的HMM模型，使用自动参数选择重新训练
            logger.info("[EnhancedPredictor] HMM模型不支持增量学习，使用自动参数选择重新训练")
            best_hmm = None
            best_score = -float("inf")

            for n_states in [hmm.n_states - 1, hmm.n_states, hmm.n_states + 1]:
                if n_states < 2 or n_states > 8:
                    continue
                for n_mixtures in [hmm.n_mixtures, hmm.n_mixtures + 1]:
                    if n_mixtures < 1 or n_mixtures > 3:
                        continue
                    try:
                        new_hmm = HiddenMarkovModel(
                            n_states=n_states,
                            n_mixtures=n_mixtures,
                            auto_select=False,
                            criterion="bic",
                        )
                        new_hmm.fit(seq)
                        score = -new_hmm.score(seq)
                        if score > best_score:
                            best_score = score
                            best_hmm = new_hmm
                    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"HMM参数组合 ({n_states}, {n_mixtures}) 训练失败: {e}")

            if best_hmm is not None:
                hmm = best_hmm
                logger.info(
                    f"[EnhancedPredictor] 选择最佳HMM参数: 状态数={hmm.n_states}, 混合数={hmm.n_mixtures}"
                )
            else:
                # 如果自动选择失败，使用默认参数重新训练
                hmm.fit(seq)

        # 增量更新BSTS模型
        logger.info("[EnhancedPredictor] 增量更新BSTS模型")
        if hasattr(bsts, "partial_fit"):
            bsts.partial_fit(seq)
        else:
            # 对于不支持partial_fit的BSTS模型，使用新数据重新训练
            bsts.fit(seq)

        return {"stacking": stacking, "hmm": hmm, "bsts": bsts}

    def _align_features_to_model(
        self, features: np.ndarray, feature_names: list[str] | None, top_k: int
    ):
        """【特征集失配双保险】将输入特征对齐到模型所训特征顺序/集合。

        返回 (features_or_None, status)：
        - ('ok')            维度本就一致，原样返回
        - ('aligned_by_name') 集合一致但顺序不同，按列名重排到模型所训顺序
        - ('honest_missing_zero') 集合不一致，仅对"模型需要但输入缺失"的列补 0（绝不截断/虚构）
        - ('legacy_truncate' / 'legacy_pad') 旧调用路径未传列名，位置式兼容处理
        - (None, 'invalid') 输入为空/0维，应回退均匀分布
        - (None, 'refused') 缺失特征超过 20%，拒绝预测回退均匀分布（避免大面积喂 0）

        设计意图：即使 _ensure_model_ready 已重训自愈，此处仍防御性地将输入重排到模型所训顺序，
        并对真正缺失的列诚实补 0，杜绝"位置式零填充错位喂入关键特征"的静默降级。
        """
        dim = self.trained_feature_dim
        input_dim = len(features) if features is not None else 0
        if input_dim == dim:
            # 维度一致：若提供了列名且顺序与模型所训不同，仍按列名防御性重排（双保险）
            if (
                feature_names is not None
                and self.feature_cols
                and feature_names != self.feature_cols
                and set(feature_names) == set(self.feature_cols)
            ):
                order = [feature_names.index(c) for c in self.feature_cols]
                logger.info(
                    f"[EnhancedPredictor] 已按列名对齐特征: {len(order)} 列顺序对齐到模型所训特征"
                )
                return features[order], "aligned_by_name"
            return features, "ok"
        logger.warning(f"[EnhancedPredictor] 特征维度不匹配: 输入={input_dim}, 训练时={dim}")
        if features is None or input_dim == 0:
            return None, "invalid"

        # 优先按列名对齐（调用方传入 feature_names 且模型已保存 feature_cols）
        if feature_names is not None and self.feature_cols:
            if set(feature_names) == set(self.feature_cols):
                order = [feature_names.index(c) for c in self.feature_cols]
                logger.info(
                    f"[EnhancedPredictor] 已按列名对齐特征: {len(order)} 列顺序对齐到模型所训特征"
                )
                return features[order], "aligned_by_name"
            # 集合不一致：仅对模型需要但输入缺失的列诚实补 0
            aligned = np.zeros(dim, dtype=float)
            name2idx = {n: i for i, n in enumerate(feature_names)}
            missing = [c for c in self.feature_cols if c not in name2idx]
            for j, col in enumerate(self.feature_cols):
                if col in name2idx:
                    aligned[j] = features[name2idx[col]]
            n_missing = len(missing)
            logger.warning(
                f"[EnhancedPredictor] 特征集不一致，仅对缺失列补0: "
                f"缺失{n_missing}列={missing[:5]}{'...' if n_missing > 5 else ''}; "
                f"模型{dim}列中{n_missing}列无输入"
            )
            if n_missing > 0.2 * dim:
                logger.error(
                    f"[EnhancedPredictor] 缺失特征过多(>{0.2 * dim:.0f}列), "
                    f"拒绝预测并回退到均匀分布，避免大面积喂0"
                )
                return None, "refused"
            return aligned, "honest_missing_zero"

        # 旧调用路径（未传 feature_names）：保持位置式兼容处理
        if input_dim > dim:
            logger.info(f"  → [兼容分支] 截断特征: {input_dim} -> {dim}")
            return features[:dim], "legacy_truncate"
        logger.info(f"  → [兼容分支] 零填充特征: {input_dim} -> {dim} (填充{dim - input_dim}维)")
        return np.pad(features, (0, dim - input_dim), constant_values=0), "legacy_pad"

    def set_enhancement_config(self, cfg: dict[str, Any] | None) -> None:
        """注入 prediction_enhancements 配置块(由 scheduler 在构建 predictor 后调用)。

        仅缓存配置，不在注入时改变权重；实际动态权重在 predict() 开头按开关决定。
        """
        self._enhancement_cfg = cfg or {}

    @staticmethod
    def _load_enhancement_config() -> dict[str, Any]:
        """读取有效配置中的 prediction_enhancements（单一真源解析层）。"""
        try:
            from src.core.config_effective import get_effective_config

            resolved = get_effective_config().get("resolved", {})
            if isinstance(resolved, dict):
                block = resolved.get("prediction_enhancements")
                if isinstance(block, dict):
                    return dict(block)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[enhanced_predictor] effective_config 读取失败，回退 scheduler: {e!r}")
        try:
            import json
            from pathlib import Path

            cfg_path = Path(__file__).resolve().parent.parent.parent.parent / "config" / "scheduler_config_v8.json"
            if cfg_path.exists():
                d = json.loads(cfg_path.read_text(encoding="utf-8"))
                return d.get("prediction_enhancements", {}) or {}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[enhanced_predictor.py:L1881] 静默异常已留痕: {e!r}")
        return {}

    def _phase2_ab_active(self) -> bool:
        """A/B 护栏: 阶段2 自学习经验权重(treatment)是否允许进入生产 predict。

        返回 True 仅当 'phase2_self_learning_weights' 实验处于 RUNNING(以磁盘状态为准,
        跨进程一致: 日循环/predictor 各自独立进程, 内存单例不可共享)。
        默认(未注册/未启动/暂停)返回 False => 维持 control(默认融合), 阶段2 安全待命。
        零风险: 纯查询式护栏, 不依赖任何预测行为。
        """
        try:
            from pathlib import Path as _P

            _state_file = _P(__file__).resolve().parent.parent.parent.parent / "logs" / "phase2_ab_experiment.json"
            if not _state_file.exists():
                return False
            _st = json.loads(_state_file.read_text(encoding="utf-8")).get("status")
            return _st == "running"
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[phase2_ab] 实验状态查询失败, 维持 control: {e}")
            return False

    def _recency_ab_active(self) -> bool:
        """【2026-09-16·Q-26】A/B 护栏: 近期权重(treatment alpha)是否允许进入生产训练。

        与 _phase2_ab_active 同构（磁盘状态为准，跨进程一致）：
        返回 True 仅当 'time_weight_recency' 实验处于 RUNNING —— 此时训练层
        time_weight_alpha 使用 treatment 值 0.6（增强近期敏感）；否则维持
        control（model_config.time_weight_alpha，默认 0.2）。
        默认(未注册/未启动/暂停)返回 False => 训练行为与改造前逐位一致
        （bit-level 安全待命），treatment 绝不静默进入生产。
        """
        try:
            from pathlib import Path as _P

            _state_file = _P(__file__).resolve().parent.parent.parent.parent / "logs" / "ab_time_weight_experiment.json"
            if not _state_file.exists():
                return False
            _st = json.loads(_state_file.read_text(encoding="utf-8")).get("status")
            return _st == "running"
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[recency_ab] 实验状态查询失败, 维持 control(alpha=配置值): {e}")
            return False

    def _apply_human_corrections_if_enabled(
        self, pos: str, p_final: "np.ndarray"
    ) -> "np.ndarray":
        """方案A（2026-09-27）：人批准校正产物的预测期落地点。

        读取 logs/applied_corrections.json（fail-open），对匹配 (pos,digit) 的单位置 10 维
        融合概率做**有界回拉**向 10% 公平基线（修模型自身系统性偏置，非赌彩票）。
        铁律：
          - 空文件 / 禁用(human_correction_enabled) / 异常 = 零影响（与改造前逐位等价）；
          - 幅度封顶 magnitude_cap（默认 0.05），整体 renormalize 保持和为 1；
          - 到期期号 expires_period < 当前最新期号 则本次 predict 跳过；
          - 受 calibration_drift_guard 熔断监视（覆盖/ECE 退化即停发信）；
          - 删条目即一键撤销。
        """
        try:
            from src.core.utils.data_period import read_latest_period

            _cfg_root = Path(__file__).resolve().parent.parent.parent.parent
            try:
                _cfg = json.loads(
                    (_cfg_root / "config" / "scheduler_config_v8.json").read_text(
                        encoding="utf-8"
                    )
                )
            except Exception:
                _cfg = {}
            # 旋钮真源在 self_learn_health 嵌套节（兼容顶层回退，与 self_learning._health_cfg_get 同语义）
            _hc_sec = _cfg.get("self_learn_health")
            _hc_enabled = (
                _hc_sec.get("human_correction_enabled", _cfg.get("human_correction_enabled", True))
                if isinstance(_hc_sec, dict)
                else _cfg.get("human_correction_enabled", True)
            )
            if not _hc_enabled:
                return p_final
            _cp = _human_correction_path()
            if not _cp.exists():
                return p_final
            _data = json.loads(_cp.read_text(encoding="utf-8"))
            _corrs = _data.get("corrections") or []
            if not _corrs:
                return p_final
            _cur = read_latest_period(_cfg_root / "data" / "raw" / "pl5_history.txt")
            _p = p_final.copy()
            _changed = False
            for _c in _corrs:
                if _c.get("position") != pos:
                    continue
                if _cur is not None and isinstance(_c.get("expires_period"), int):
                    if _c["expires_period"] < _cur:
                        continue  # 过期：本次 predict 跳过（保留条目，不自动删）
                _d = int(_c.get("digit", -1))
                if not (0 <= _d < 10):
                    continue
                _base = float(_c.get("baseline_target", 0.10))
                _cap = float(_c.get("magnitude_cap", 0.05))
                _dir = _c.get("direction")
                _cur_p = float(_p[_d])
                if _dir == "up":  # 模型给低了 → 往 10% 基线抬（修饿死）
                    _delta = min(_cap, max(0.0, _base - _cur_p))
                    if _delta <= 0:
                        continue
                    _p[_d] = _cur_p + _delta
                    _others = np.arange(10) != _d
                    _osum = float(_p[_others].sum())
                    if _osum > 0:
                        _p[_others] = _p[_others] * (1.0 - _delta / _osum)
                    _changed = True
                elif _dir == "down":  # 模型给高了 → 往 10% 基线拉（修过度自信）
                    _delta = min(_cap, max(0.0, _cur_p - _base))
                    if _delta <= 0:
                        continue
                    _p[_d] = _cur_p - _delta
                    _others = np.arange(10) != _d
                    _osum = float(_p[_others].sum())
                    if _osum > 0:
                        _p[_others] = _p[_others] * (1.0 + _delta / _osum)
                    _changed = True
            if _changed:
                _p = _p / (_p.sum() + 1e-12)
                logger.info(
                    "[human_correction] 位置 %s 应用人批准校正（源条目 %d 条匹配）",
                    pos,
                    sum(1 for _c in _corrs if _c.get("position") == pos),
                )
            return _p
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug("[human_correction] 静默异常留痕，维持原 p_final: %s", _e)
            return p_final

    @staticmethod
    def _is_evidence_fresh(rel_path: str, max_age_hours: float = 48.0) -> bool:
        """【审计 H6/M3】生产输入状态过期即拒绝消费（fail-visible）。

        统一走 EvidenceGuard：缺失/超龄/周期不匹配都返回 False，并留 WARNING。
        """
        try:
            from src.core.evidence_guard import check_state

            chk = check_state(rel_path, rel_path, max_lag_hours=max_age_hours)
            if not chk.fresh:
                logger.warning(
                    "[freshness] 拒绝消费陈旧状态 %s: %s (age=%s h, period=%s)",
                    rel_path,
                    chk.reason,
                    chk.age_hours,
                    chk.period,
                )
            return chk.fresh
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[freshness] 状态新鲜度检查失败(按不可用处理) {rel_path}: {exc!r}")
            return False

    def _apply_dynamic_weights_if_enabled(self) -> None:
        """按 enhancement 配置，在预测前可选叠加 regret/regime 动态权重。

        【2026-10-19 D6 修正】原 docstring 声称"稳态下纯观测零行为改动"失实——
        实测(2026-10-19 深审 §3.5) regret_weights.json 已偏离默认：
        hmm 0.08→0.1502(+87.7%) / copula +88.3% / stacking −11.6%，
        且本方法 :2268 `self.weights = rw` 会真实改写生产预测权重。
        如实语义如下：

        真实行为语义:
        - regret_apply / regime_apply 由 config(predict_enhancements) 控制，生产均 true：
          regret_apply=true 时，只要 regret_weights.json 键完整匹配 6 模型，
          **必改写 self.weights**（无论权重是否偏离默认）——这是真实生产行为，非纯观测；
        - 权重偏离幅度是否可接受由 OC 的 regret 通道观测数据回答
          （collect_channel_evidence 持续跟踪 weights/dw_linf，见 oc_decision.py）；
        - 仅当状态文件键完整匹配 6 模型时才覆盖；否则维持默认；
        - regime 仅在 regime_state.apply_custom_weights=true(偏离态)时才生效，IID/WEAK 维持；
        - 自学习经验策略权重(treatment)受 A/B 护栏约束：仅当 ab_test 实验
          'phase2_self_learning_weights' 处于 RUNNING 时才应用；否则维持 control(默认融合)。
          默认未注册/未启动实验 => 阶段2 安全待命, 不进入生产 predict。
        """
        cfg = getattr(self, "_enhancement_cfg", {}) or {}
        # 1) regret 在线权重(若开启)
        if cfg.get("regret_apply") and self._is_evidence_fresh("logs/regret_weights.json", 48):
            try:
                from src.core.models.online_regret_weights import (
                    load_weights as load_regret,
                )
                rw = load_regret(apply=True)
                if rw and len(rw) == 6:
                    _w_before_regret = dict(self.weights)
                    self.weights = rw
                    self._note_weight_mutation("regret", _w_before_regret, rw)
                    logger.info(f"[dynamic_weights] 应用 regret 权重: {rw}")
                else:
                    logger.debug("[dynamic_weights] regret 权重不可用，维持默认")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[dynamic_weights] regret 加载失败，维持默认: {e}")
        # 2) regime 路由权重(若开启且处于偏离态)
        if cfg.get("regime_apply") and self._is_evidence_fresh("logs/regime_state.json", 48):
            try:
                from src.core.adaptive.regime_router import (
                    get_regime_weights,
                    load_regime,
                )
                rs = load_regime()
                if rs.get("apply_custom_weights") and rs.get("regime") in ("WEAK_SIGNAL", "BREAKOUT"):
                    gw = get_regime_weights(rs["regime"])
                    if gw and len(gw) == 6:
                        _w_before_regime = dict(self.weights)
                        self.weights = gw
                        self._note_weight_mutation("regime", _w_before_regime, gw)
                        logger.info(f"[dynamic_weights] 应用 regime({rs['regime']}) 权重: {gw}")
                    else:
                        logger.debug("[dynamic_weights] regime 权重不可用，维持默认")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[dynamic_weights] regime 加载失败，维持默认: {e}")
        # 3) 自学习经验策略权重(若文件存在且 A/B 实验已激活)
        #    由 self_learning.apply_suggestion(ensemble_weights 分支) 持久化;
        #    这是"学习/经验驱动预测决策"的直接落地点——不依赖 regret/regime 开关。
        #    【A/B 护栏·2026-08-24】阶段2 改变预测行为, 必须先 30 天样本外对照再全量:
        #    仅当 ab_test 实验 'phase2_self_learning_weights' 处于 RUNNING 才应用 treatment 权重,
        #    否则维持 control(默认融合)。默认未注册/未启动实验 => 安全待命, 不进生产 predict。
        try:
            from pathlib import Path as _P

            _swp = _P(__file__).resolve().parent.parent.parent.parent / "logs" / "applied_strategy_weights.json"
            # 【O-110·2026-10-27】先判 A/B 护栏，再判证据新鲜度。
            # 原顺序（先 freshness 后 A/B）会在实验长期未激活时，对一份「本来就不会被
            # 应用」的 state 每轮刷 2317 条 [freshness] 拒绝消费 WARNING（占全轮 WARNING
            # 99%，淹没真信号）。A/B 未激活 ⇒ 无论新鲜与否都不应用 ⇒ 先判 A/B 无行为差，
            # 只消除误导性告警。
            if _swp.exists() and not self._phase2_ab_active():
                logger.debug(
                    "[dynamic_weights] 阶段2 自学习权重存在, 但 A/B 实验未激活(RUNNING), "
                    "维持 control(默认融合), 不应用 treatment"
                )
            elif _swp.exists() and self._is_evidence_fresh("logs/applied_strategy_weights.json", 24 * 30):
                _payload = json.loads(_swp.read_text(encoding="utf-8"))
                _w = _payload.get("weights")
                if isinstance(_w, dict) and len(_w) == 6:
                    _w_before_asw = dict(self.weights)
                    self.apply_strategy_weights(model_weights=_w)
                    self._note_weight_mutation("applied_strategy_weights", _w_before_asw, self.weights)
                    logger.info(f"[dynamic_weights] 应用自学习经验策略权重(treatment): {_w}")
                else:
                    logger.debug("[dynamic_weights] 自学习策略权重维度异常，忽略")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[dynamic_weights] 自学习策略权重读取失败，维持默认: {e}")

        # 4) 经验回放策略权重（第8类·范式二重构核心落地点）
        #    由 self_learning.apply_suggestion(experience_replay 分支) 持久化到
        #    logs/experience_replay_policy.json。这是「经验而非先验裁决」的直接生产落地点：
        #    经真实样本外战绩(Wilson 下界)甄别的模型，其融合权重在此被提权/降权。
        #    不受 phase2 A/B 门控（用户明确诉求：经验结论必须真实作用于生产）；
        #    但有界调整 + 归一化，绝不破坏 6 模型融合契约（数值稳定性护栏）。
        try:
            from pathlib import Path as _P

            _erp = (
                _P(__file__).resolve().parent.parent.parent.parent
                / "logs"
                / "experience_replay_policy.json"
            )
            if _erp.exists() and self._is_evidence_fresh("logs/experience_replay_policy.json", 48):
                _pol = json.loads(_erp.read_text(encoding="utf-8"))
                _decs = _pol.get("decisions") or []
                # 【R3/O-4 全降保护】调整/归一化/纯降权跳过逻辑收敛到模块级纯函数
                # _apply_replay_weight_decisions（可单测；行为契约见其 docstring）。
                _w_full = {k: float(v) for k, v in self.weights.items()}
                _new_weights = _apply_replay_weight_decisions(_w_full, _decs)
                if _new_weights is not None:
                    self.weights = _new_weights
                    self._note_weight_mutation("experience_replay", _w_full, _new_weights)
                    logger.info(f"[dynamic_weights] 应用经验回放权重调整: {self.weights}")
                else:
                    logger.info(
                        "[dynamic_weights] 经验回放决策无可执行调整(或全降保护触发), 维持原权重"
                    )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[dynamic_weights] 经验回放策略读取失败，维持默认: {e}")

    # === [变化感知·生产要素] 短窗结构突变 → 后验混合 (修复"短期被长期淹没" M4/M6) ===
    def _apply_short_window_break_blend(
        self, p_final: np.ndarray, pos: str, state, alpha_max: float = 0.20
    ):
        """将 StructuralBreakMonitor 算出的逐位短窗结构真正融入预测分布。

        设计原则(贴合用户铁律: 0.80 是长期基线非短期硬顶; 系统=变化感知器; 不伪报信号):
          - 平静期(structure_level=low 或无 breakout): α=0, 预测保持长基线(诚实, 不伪报)。
          - 变化期(high/mid + breakout_detected): 用监测器 over/under_digits 构造短窗条件分布,
            以有界权重 α 混入 p_final。α 由"观测偏离 S"归一化决定, 与显著性无关
            (变化感知≠确认信号; 监测器 gain_p/adj_p 多为非显著, 元数据如实标注)。
          - 仅朝 over_digits 偏移, 反映"近期过热 digit 的条件密度上升"; under_digits 自然相对压低。
          - α 保守封顶(默认 0.20), 即便观测到偏离也只做温和修正, 绝不放大噪声为伪信号。

        返回: (blended_p, info_dict|None) — info_dict 供预测元数据诚实标注。
        """
        _empty = (p_final, None)
        if state is None or not isinstance(state, dict):
            return _empty
        if not state.get("breakout_detected"):
            return _empty
        bp = state.get("breakout_positions", {}).get(pos)
        if not isinstance(bp, dict):
            return _empty
        level = bp.get("structure_level", "low")
        if level not in ("high", "mid"):
            return _empty
        over = [int(d) for d in (bp.get("over_digits") or []) if 0 <= int(d) < 10]
        under = [int(d) for d in (bp.get("under_digits") or []) if 0 <= int(d) < 10]
        if not over and not under:
            return _empty
        # 【盲点修复 2026-09-2x】形态耗散门: 若本位置 over_digits 源于"已走完的极端形态"
        # (对称回文/长连号, exhaustion_kind∈{palindrome,run}), 系统已证此类偏差下一期
        # 无可预测增益(SWB Layer C gain_p≈1.0, 命中≈均匀基线; 无动量/无回复力)。
        # 据此把概率推向这些 digit 是"盲猜"(客户点明的"对称形态顺完了, 预测前三还是936")。
        # 此处跳过 over-digit 提权, 回退到诚实的集成融合分布(不改 p_final); 反向押注
        # 同样无依据(gambler's fallacy), 故仅"不提权"而非"反向提权"。
        # 容错: 旧 state 文件无该键 → 默认 False → 退回历史行为(向后兼容)。
        if bp.get("pattern_exhausted"):
            info = {
                "applied": False,
                "suppressed_by": "pattern_exhaustion",
                "exhaustion_kind": bp.get("exhaustion_kind"),
                "exhausted_digits": bp.get("exhausted_digits"),
                "note": "completed extreme pattern (palindrome/run) carries no exploitable "
                        "next-period signal per SWB Layer C/D4; over-digit boost suppressed "
                        "(honest ensemble fusion retained)",
            }
            return (p_final, info)
        S = float(bp.get("current_S", 0.0) or 0.0)
        quants = bp.get("quantiles") or state.get("quantiles") or [0.47, 0.59]
        if len(quants) >= 2:
            q_low, q_high = float(quants[0]), float(quants[1])
        else:
            q_low, q_high = 0.47, 0.59
        denom = max(q_high - q_low, 1e-6)
        s_norm = max(0.0, min(1.0, (S - q_low) / denom))
        if s_norm <= 0:
            return _empty
        alpha = min(alpha_max, alpha_max * s_norm)
        # 构造短窗条件分布: 均匀基础上 over 位加成、under 位压低(下界保护防饿死)
        p_short = np.ones(10, dtype=float) / 10.0
        for d in over:
            p_short[d] += 0.25
        for d in under:
            p_short[d] -= 0.20
        p_short = np.clip(p_short, 0.03, None)
        p_short = p_short / p_short.sum()
        blended = (1.0 - alpha) * p_final + alpha * p_short
        blended = blended / (blended.sum() + 1e-12)
        info = {
            "applied": True,
            "alpha": round(float(alpha), 4),
            "structure_level": level,
            "current_S": round(S, 4),
            "over_digits": over,
            "under_digits": under,
            "gain_p_high_vs_low": bp.get("gain_p_high_vs_low"),
            "adj_p_value": bp.get("adj_p_value"),
            "note": "change-aware: nudged toward observed over_digits; not FDR/perm significant => not a confirmed signal",
        }
        return blended, info

    # ── A2-2 期级认知不确定性（影子）MC-Dropout 单次前向钩子 ────────────────
    def mc_forward_fn(self, pos: str):
        """A2-2：单次 MC-Dropout 前向（dropout 显式开启），返回 10 维概率向量。

        仅供 `mc_uncertainty.mc_epistemic` 逐次采样调用（上层负责循环 n 次并聚合
        Σ Var）。设计约束：
        - P3 影子化：**不参与** predict() 任何输出，不改变候选数字/top_k（P7）。
        - P4 确定性：dropout 训练标志在单次调用内开→关恢复（否则 200 次采样恒等，
          EPU 恒为 0 静默失效——同 2026-09-01 mamba P0 事故）。
        - P2 防御式：任一前置条件不满足 / 异常 → 返回 None（上层判 None 即放弃）。
        """
        try:
            mp = getattr(self, "mamba_predictor", None)
            if mp is None:
                return None
            predictors = getattr(mp, "predictors", None) or {}
            model = predictors.get(pos)
            if model is None:
                return None
            seq_map = getattr(self, "_mc_last_seq", None) or {}
            seq = seq_map.get(pos)
            if seq is None:
                return None
            seq = np.asarray(seq, dtype=float).ravel()
            if seq.size < 2:
                return None
            blocks = list(getattr(model, "blocks", []) or [])
            prev = [getattr(b, "_training", True) for b in blocks]
            try:
                for b in blocks:
                    b._training = True  # 显式开 dropout，否则多次采样完全相同
                return model._forward_probs(seq[-20:] if seq.size >= 20 else seq)
            finally:
                for b, _p in zip(blocks, prev):
                    b._training = _p
        except Exception:
            return None

    def predict(
        self,
        features: np.ndarray,
        recent_original_data: dict[str, np.ndarray] | None = None,
        top_k: int = 8,
        use_rl: bool = True,
        use_uncertainty: bool = True,
        period: int | None = None,
        feature_names: list[str] | None = None,
        model_weights: list[float] | None = None,
        ensemble_method_override: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        """增强预测 - 带不确定性量化和RL自适应权重，含错误恢复"""
        # 【SSL 产物桥接 2026-11-07】预测侧接入口：与 fit() 完全同口径。
        # 共用 build_ssl_context + 同一 config/ssl_bridge.json + 同一稳定快照；
        # assert_consistent 逐字段比对除 phase 外的 fingerprint，训练/预测使用
        # 不同份产物或单边启用一律显式抛 SSLBridgeError（异常可定位，禁静默降级）。
        # 默认关闭时两侧皆 None，本段零文件 I/O、预测结果逐字节不变（D5 可回退）。
        from src.core.ssl_pretrain.bridge import (
            SSLBridgeError,
            assert_consistent,
            build_ssl_context,
            describe,
        )

        _ssl_ctx = build_ssl_context("predict")
        _train_ctx = getattr(self, "_ssl_context", None)
        assert_consistent(_train_ctx, _ssl_ctx)
        if _ssl_ctx is not None:
            if feature_names is not None and len(feature_names) != _ssl_ctx.contract_cols:
                raise SSLBridgeError(
                    "predict", _ssl_ctx.artifact_path,
                    f"预测特征列数 {len(feature_names)} != 锁定契约 {_ssl_ctx.contract_cols}；"
                    f"训练/预测特征口径不一致，禁止推理",
                )
            logger.info(
                "[ssl_bridge] predict context verified: %s | parameters=%s | feature_policy=%s",
                describe(_ssl_ctx), _ssl_ctx.parameters(), _ssl_ctx.feature_policy(),
            )
        # 预测前按配置可选叠加动态权重(默认不开启，零行为改动)
        # 【2026-09-02 改进】调用方显式传入 model_weights 时跳过动态权重叠加，
        # 避免其覆盖本轮显式指定的融合权重（三次佐证各轮需独立权重配置）。
        if model_weights is None:
            self._apply_dynamic_weights_if_enabled()
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_PREDICTION,
            {"feature_dim": len(features) if features is not None else 0, "top_k": top_k},
        )
        start_time = time.time()
        # 【2026-08-27 HIGH-4 配套】每次预测前重置契约失败标志，防止上一次调用
        # （如 prediction_preview）的失败残留误判后续调用（如 final_prediction）。
        self.contract_failure = False
        logger.info(f"开始推理: {time.strftime('%H:%M:%S')}")

        # 【F3 确定性·可选】PL5_FIX_SEED_FOR_PREDICTION=1 时按 (period, 特征维度) 固定
        # 随机种子，保证同输入同输出（与 ce53576 dropout 确定性修复同向）。
        # 默认关：不改变现有任何行为（RL/bandit 探索等依赖全局随机的路径不受影响）。
        import os as _os_f3
        if _os_f3.environ.get("PL5_FIX_SEED_FOR_PREDICTION", "0") == "1":
            np.random.seed(
                (int(period or 0) * 1000003
                 + int(len(features) if features is not None else 0)) % (2 ** 31)
            )

        try:
            if not self.is_trained:
                structured_logger.log_fallback_used(
                    StructuredLogger.OPERATION_PREDICTION,
                    "model_not_trained",
                    "Model not trained, returning uniform distribution",
                )
                logger.warning("[EnhancedPredictor] 模型未训练，返回均匀分布预测")
                # 【2026-08-27 HIGH-4】退化均匀分布必须标记为契约失败，
                # 否则调度器仅查 contract_failure 标志会误记为成功预测。
                self.contract_failure = True
                return {
                    pos: {
                        "top_k": list(range(10))[:top_k],
                        "probabilities": [0.1] * top_k,
                        "uncertainty": 0.5,
                        "fallback": True,
                    }
                    for pos in POSITIONS
                }

            # 检查V10模块完整性
            v10_modules_present = (
                self.mamba_predictor is not None
                and self.itransformer_predictor is not None
                and self.bayesian_quantifier is not None
            )
            if not v10_modules_present:
                logger.warning(
                    f"[EnhancedPredictor] V10模块不完整: "
                    f"Mamba={self.mamba_predictor is not None}, "
                    f"iTransformer={self.itransformer_predictor is not None}, "
                    f"Bayesian={self.bayesian_quantifier is not None}"
                )
                logger.info("[EnhancedPredictor] 将使用基础模块进行预测")
                # 继续使用基础模块进行预测，不返回均匀分布

            result: dict[str, dict[str, Any]] = {}

            if self.trained_feature_dim > 0:
                aligned, status = self._align_features_to_model(features, feature_names, top_k)
                if aligned is None:
                    reason = "invalid_features" if status == "invalid" else "feature_set_mismatch"
                    structured_logger.log_fallback_used(
                        StructuredLogger.OPERATION_PREDICTION,
                        reason,
                        f"Feature alignment refused: status={status}, "
                        f"input={len(features) if features is not None else 0}, "
                        f"expected={self.trained_feature_dim}",
                    )
                    if status == "refused":
                        # 【2026-08-27 P0修复】契约严重断裂：缺失特征 > 20%，预测已无意义。
                        # 必须作为硬失败抛出，绝不允许静默回退均匀分布、被记为"成功预测"。
                        # （历史事故：04:16 因 785 模型 vs 75 输入 回退均匀分布，调度却记 last_run_success=true）
                        self.contract_failure = True
                        logger.critical(
                            f"[EnhancedPredictor] 特征契约严重断裂(refused): 输入维度="
                            f"{len(features) if features is not None else 0}, 模型期望="
                            f"{self.trained_feature_dim}，拒绝预测（硬失败）"
                        )
                        raise FeatureContractError(
                            f"特征契约断裂: 模型期望 {self.trained_feature_dim} 列，"
                            f"输入缺失超过20%，预测回退均匀分布被禁止"
                        )
                    # invalid（输入为空/0维）：标记契约失败并回退均匀分布
                    self.contract_failure = True
                    logger.error(
                        f"[EnhancedPredictor] 预测输入无效(invalid)，回退均匀分布: "
                        f"input={len(features) if features is not None else 0}"
                    )
                    return {
                        pos: {
                            "top_k": list(range(10))[:top_k],
                            "probabilities": [0.1] * top_k,
                            "uncertainty": 0.5,
                            "fallback": True,
                        }
                        for pos in POSITIONS
                    }
                features = aligned

            # 推理执行：默认串行（max_workers=1）以削减后期重载阶段内存峰值。
            # 5 个位置并行会同时持有 5 份模型推理工作集，是 prediction_preview /
            # deep_strategy_optimization 顶到 ~82% 内存而假死的主因之一。
            # 预测热路径已改为串行（见下方执行块），不再需要本地线程池。
            # PL5_PREDICT_WORKERS 仅作兼容保留，不再影响执行方式。
            import os

            _pw = int(os.environ.get("PL5_PREDICT_WORKERS", "1"))
            _pw = max(1, min(_pw, len(POSITIONS)))

            # [变化感知·生产要素] 提前加载短窗结构突变状态(仅读取, 供 predict_position 末端 regime 混合)
            # 修复 M4: 此前监测器算出的 over/under_digits 只被塞进元数据, 从不参与 p_final, 短期结构被长期淹没。
            _swb_state = None
            try:
                from src.core.analysis.structural_break_monitor import (
                    _STATE_PATH as _SWB_STATE_PATH,
                )

                if os.path.exists(_SWB_STATE_PATH):
                    with open(_SWB_STATE_PATH, "r", encoding="utf-8") as _fh:
                        _swb_state = json.load(_fh)

                    # 【2026-08-30 修复·致命一·连锁】校验状态新鲜度。
                    # 监测器若停跑/任务未跑到，state 会永久冻结在旧快照，预测侧将一直
                    # 按陈旧的 10 期窗口结论混入分布。超过一个日循环(36h)即视为失效。
                    _gen = (_swb_state or {}).get("generated_at")
                    if _gen:
                        try:
                            _age_h = (
                                now_utc8() - parse_iso_aware(str(_gen))
                            ).total_seconds() / 3600.0
                            if _age_h > _SWB_STATE_MAX_AGE_HOURS:
                                logger.warning(
                                    f"[短窗突变] state 已陈旧({_age_h:.1f}h > "
                                    f"{_SWB_STATE_MAX_AGE_HOURS}h, generated_at={_gen})，"
                                    f"本轮不参与混合"
                                )
                                _swb_state = None
                        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                            # 时间解析失败不阻断：保持原状态（行为等同修复前）
                            logger.warning(f"[enhanced_predictor.py:L2233] 静默异常已留痕: {e!r}")
                    else:
                        logger.warning(
                            "[短窗突变] state 缺少 generated_at 字段，无法判断新鲜度，本轮不参与混合"
                        )
                        _swb_state = None
            except Exception as _swbe:  # 边界统一捕获异常并记录（含异常对象）
                _swb_state = None
                logger.warning(f"[短窗突变] 预测前读取 state 失败(非致命): {_swbe}")

            # 【A2-2 影子 MC-Dropout】缓存逐位置原始序列，供 mc_forward_fn 采样使用。
            # 纯旁路：只写不读（不参与任何既有计算），predict() 数值输出逐位不变（P3）。
            _mc_seq_cache: dict[str, np.ndarray] = {}

            def predict_position(pos):
                try:
                    p_stacking = (
                        self.stacking.get(pos, StackingEnsemble()).predict_proba_position(
                            pos, features
                        )
                        if pos in self.stacking
                        else np.ones(10) / 10
                    )

                    seq = (recent_original_data or {}).get(pos, np.array([0]))
                    if isinstance(seq, (pd.Series, list)):
                        seq = np.array(seq)
                    if len(seq) == 0:
                        seq = np.array([0])

                    # 【A2-2】旁路缓存该位置序列（只写不读；异常静默，不影响预测）
                    try:
                        _mc_seq_cache[pos] = np.asarray(seq, dtype=float).ravel()
                    except Exception:
                        pass

                    p_hmm = (
                        self.hmm_models.get(pos, HiddenMarkovModel()).predict_proba(
                            seq[-10:] if len(seq) >= 10 else seq
                        )
                        if pos in self.hmm_models
                        else np.ones(10) / 10
                    )

                    bsts_model = self.bsts_models.get(pos, BayesianStructuralTimeSeries())
                    if pos in self.bsts_models:
                        try:
                            p_bsts, _ = bsts_model.predict(1)
                        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[EnhancedPredictor] BSTS预测失败: {e}")
                            p_bsts = np.ones(10) / 10
                    else:
                        p_bsts = np.ones(10) / 10

                    if self.copula_model is not None and recent_original_data:
                        copula_adjustment = np.ones(10)
                        for d in range(10):
                            test_values = np.zeros(len(POSITIONS))
                            for i, p in enumerate(POSITIONS):
                                if p in recent_original_data:
                                    data_series = recent_original_data[p]
                                    # 修复：检查data_series类型，使用不同的方法获取最后一个值
                                    if hasattr(data_series, "iloc"):
                                        test_values[i] = (
                                            data_series.iloc[-1] if len(data_series) > 0 else 0
                                        )
                                    else:
                                        test_values[i] = (
                                            data_series[-1] if len(data_series) > 0 else 0
                                        )
                            test_values[POSITIONS.index(pos)] = d
                            copula_adjustment[d] = self.copula_model.get_joint_probability(
                                test_values
                            )
                        p_copula = copula_adjustment / (copula_adjustment.sum() + 1e-12)
                    else:
                        p_copula = np.ones(10) / 10

                    # === [O-23 影子观测 2026-09-28] copula 退化检测（纯只读，不改数值）===
                    # ⛔ 单周期告警上限算式（改动前先读）：本块键 (pos,) → ≤5 条/周期；
                    # O-15 键 (pos, _o15_k) → 每位置每 k 值 1 条，**当且仅当全部调用点
                    # top_k=8 时** ≤5 条（grep 全部生产调用点均为 8 或默认，2026-09-28 审查核实）。
                    # 两者叠加 ≤10 = O-18 降噪目标。若未来有调用点改用其它 top_k，
                    # O-15 上限变为 5×k 取值数，「≤10」即失效——届时须同步收紧去重键。
                    # 根因（代码审查 + 零假设蒙特卡洛反证）：Gaussian copula 在 rho≈0 时
                    # log c(u) 对目标坐标严格单调（生产 max|rho_offdiag|=0.0251，极值点
                    # |z*|=23.8~63.0 远在 digit 域 z∈[-1.645,1.645] 之外），故 top8 必为
                    # 单调斜坡 [0..7]/[9..2]，方向由 sign(Σ rho_jk·z_k) 决定（随数据翻转）。
                    # 纯随机 rho=0 数据喂同一生产函数的斜坡率实测 89%~95%，生产 150 样本
                    # 98% —— 与「rho_hat 纯估计噪声」不可区分，属**结构性伪信号**而非编码 bug。
                    # 本块只观测：不写回 p_copula / p_final / top_indices / pos_result 任何值。
                    # 去重键 (pos,)：单进程 ≤5 条，与 O-15 的 ≤5 叠加后单周期 ≤10（守 O-18 目标）。
                    try:
                        _o23_order = np.argsort(-p_copula, kind="stable")
                        _o23_top8 = [int(x) for x in _o23_order[:8]]
                        _O23_RAMP_CNT[1] += 1
                        _o23_asc = all(_o23_top8[i + 1] > _o23_top8[i] for i in range(7))
                        _o23_desc = all(_o23_top8[i + 1] < _o23_top8[i] for i in range(7))
                        if _o23_asc or _o23_desc:
                            _O23_RAMP_CNT[0] += 1
                            _o23_dir = "asc" if _o23_asc else "desc"
                            if len(_O23_RAMP_SEEN) > 512:
                                _O23_RAMP_SEEN.clear()
                            _o23_amp = float(p_copula.max() / (p_copula.min() + 1e-12))
                            _o23_l1 = float(np.abs(p_copula - 0.1).sum())
                            if pos not in _O23_RAMP_SEEN:
                                _O23_RAMP_SEEN.add(pos)
                                logger.warning(
                                    "[O-23][COPULA-RAMP] copula top8 退化为单调斜坡: pos=%s "
                                    "dir=%s top8=%s amp=%.4f l1_from_uniform=%.5f "
                                    "hits=%d/%d expected_steady_state=1",
                                    pos,
                                    _o23_dir,
                                    _o23_top8,
                                    _o23_amp,
                                    _o23_l1,
                                    _O23_RAMP_CNT[0],
                                    _O23_RAMP_CNT[1],
                                )
                            else:
                                logger.debug(
                                    "[O-23][COPULA-RAMP] dup suppressed: pos=%s dir=%s "
                                    "amp=%.4f hits=%d/%d",
                                    pos, _o23_dir, _o23_amp,
                                    _O23_RAMP_CNT[0], _O23_RAMP_CNT[1],
                                )
                    except Exception as _o23_exc:
                        # 观测逻辑绝不阻断预测：异常只留痕
                        logger.debug("[O-23][COPULA-RAMP] probe skipped: %s", _o23_exc)

                    # === [O-23 E 方案 2026-09-28] τ 显著性门控（默认关闭，见模块级
                    #     _O23_E_GATE_ENABLED 注释）。置于打点块之后：打点继续观测
                    #     原始 copula 行为，门控只影响下游数值；fail-open。===
                    _o23_gated_p, _o23_gated = _o23_apply_tau_gate(
                        p_copula,
                        getattr(self, "copula_tau_sig", None),
                        pos,
                        _O23_E_GATE_ENABLED,
                    )
                    # 【守卫生效留痕 2026-09-29 复检】copula_tau_sig 未持久化（见模块级
                    # _O23_E_GATE_ENABLED 注释 ①）。若开关打开而 sig 缺失，门会静默
                    # fail-open —— 日志上没有任何痕迹，极易被误读成「已启用且未检出
                    # 显著依赖」。这里显式留痕，使「开了但没生效」立刻可见。
                    # 当前 _O23_E_GATE_ENABLED=False，本分支零触发、零数值影响。
                    if _O23_E_GATE_ENABLED and not _o23_gated:
                        logger.warning(
                            "[O-23][E-GATE] 开关已启用但本位置未降级：copula_tau_sig=%s "
                            "（缺失/含显著依赖对/异常）。门按 fail-open 保持原 p_copula，"
                            "即本轮该门实际未生效 —— 若属预期请忽略，否则需补 sig 持久化。",
                            "None" if getattr(self, "copula_tau_sig", None) is None
                            else "present",
                        )
                    if _o23_gated:
                        p_copula = _o23_gated_p
                        logger.info(
                            "[O-23][E-GATE] τ 门未检出显著跨位置依赖 -> p_copula 回退均匀"
                            "（copula 本轮弃权）: pos=%s mean_abs_tau=%.4f max_tau_p=%.3f",
                            pos,
                            float(self.copula_tau_sig.get("mean_abs_tau", 0.0)),
                            float(self.copula_tau_sig.get("max_tau_p", 1.0)),
                        )

                    p_mamba = np.ones(10) / 10
                    if self.mamba_predictor is not None and pos in self.mamba_predictor.predictors:
                        try:
                            # 【P0修复 2026-09-01】改用确定性推理 predict_proba。
                            # 原调用 predict_with_uncertainty = 30 次 MC-Dropout 采样取均值，
                            # 采样噪声使同一输入每次结果不同（实测 5 次调用
                            # top1=[4,4,0,1,4]，L1 偏离 0.21），直接破坏"最终 8 码"的稳定性。
                            # 其返回的 mamba_uncertainty 在全项目无任何消费方（唯一赋值点即此
                            # 处，grep 全库零引用），故改用确定性推理无信息损失。
                            # MC-Dropout 能力仍在 MambaSequencePredictor 中保留（语义已修正）。
                            p_mamba = self.mamba_predictor.predictors[pos].predict_proba(
                                seq[-20:] if len(seq) >= 20 else seq  # 减少序列长度以提高速度
                            )
                        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[EnhancedPredictor] Mamba预测失败: {e}")
                            p_mamba = np.ones(10) / 10

                    p_itransformer = np.ones(10) / 10
                    if (
                        self.itransformer_predictor is not None
                        and hasattr(self.itransformer_predictor, "fitted")
                        and self.itransformer_predictor.fitted
                    ):
                        try:
                            itrans_probs = self.itransformer_predictor.predict_proba(
                                recent_original_data or {}
                            )
                            if pos in itrans_probs:
                                p_itransformer = itrans_probs[pos]
                        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[EnhancedPredictor] iTransformer预测失败: {e}")
                            p_itransformer = np.ones(10) / 10

                    # 【O-105/F-11 修订 2026-10-24·客户拍板】校准上移到「权重派生之前」。
                    # 原实现把校准放在权重选择**之后**（仅 p_fused 之前），导致权重侧仍按
                    # **未校准**的虚高自信分配：_get_dynamic_weights 以 peakiness/熵算置信度，
                    # itransformer 的 mean_max_p≈0.30 会让它拿到过高权重，而融合时其输出
                    # 又已被压平 ⇒ 设计意图「把过度自信的模型压下去」只落实了一半。
                    # 现顺序 = 快照 raw → 校准 → 权重派生 → 融合，三者看同一套分布。
                    # ⛔ _build_rl_state 只用 p_stacking/p_hmm/p_copula（三者均 as_is）
                    #    ⇒ 上移对 RL 分支**无数值影响**；唯一变化在 _get_dynamic_weights。
                    # ⛔ 关闭校准（PL5_MODEL_CALIB=0 或 config:enabled=false）时，
                    #    calibrate_set 原样返回 ⇒ 本位移对全链路**逐位等价**（可回归验证）。
                    #
                    # 落盘口径：raw_model_scores 必须记「校准前」原始向量。校准会就地覆写
                    # p_*，若不先快照，raw 文件会被写成**校准后**值 ⇒ ① 字段语义失真
                    # （signal_gate / conformal / weight_set_evaluator 都当"真实 6 模型分布"用）；
                    # ② 按 calib 再校一次的消费方会**双重收缩**（shrink 0.95 两次 ≈ 0.9975）。
                    _raw_vec_precalib = {
                        "stacking": p_stacking,
                        "hmm": p_hmm,
                        "copula": p_copula,
                        "bsts": p_bsts,
                        "mamba": p_mamba,
                        "itransformer": p_itransformer,
                    }

                    # 逐模型推理策略校准：按各模型自身的校准强项重标定。
                    # 依据 scripts/model_inference_strength_audit.py（BH-FDR q=0.05）：
                    # itransformer 过度自信是唯一显著可修缺陷，其余模型 as_is。
                    _cal_sig: dict = {}
                    try:
                        if _model_calib.is_enabled():
                            _cal_map, _cal_sig = _model_calib.calibrate_set(_raw_vec_precalib)
                            p_stacking = _cal_map["stacking"]
                            p_hmm = _cal_map["hmm"]
                            p_copula = _cal_map["copula"]
                            p_bsts = _cal_map["bsts"]
                            p_mamba = _cal_map["mamba"]
                            p_itransformer = _cal_map["itransformer"]
                    except Exception as _cal_e:  # 边界统一捕获：校准失败即原样（fail-open）
                        _cal_sig = {}
                        logger.warning(f"[逐模型校准] 失败(非阻断, 回退 as_is): {_cal_e}")

                    # 【P0-1 · T02】原四选一 if/elif 已逐字抽取为
                    # _legacy_resolve_fusion_weights；本处改为单点收敛口 _resolve_fusion_weights：
                    #   * 默认 strategy_override ⇒ R-N1 identity passthrough ⇒ 与原基线浮点逐位一致（A3）；
                    #   * enabled=false / PL5_FUSION_ARB=0 / 任何异常 ⇒ fail-closed 回退 legacy（A9 档1）；
                    #   * 候选全收 + 单点仲裁 + 强制留痕，消除"算了却没用"的静默丢弃（P0-1）。
                    weights = self._resolve_fusion_weights(
                        model_weights,
                        features,
                        p_stacking,
                        p_hmm,
                        p_copula,
                        p_bsts,
                        p_mamba,
                        p_itransformer,
                        use_rl,
                        pos=pos,
                        period=period,
                    )

                    # 【2026-11-03 F2·客户拍板】弃权模型不占权重。
                    # 背景：copula 在预测期按设计弃权（p_copula = 均匀，见模块注释 L162，
                    # 成因是 Gaussian copula 在 rho≈0 时 top8 必为单调斜坡 = 结构性伪信号），
                    # 但它仍以 ~0.104 权重进入加权融合 ⇒ 等于向均匀拉平 10.4%，纯稀释。
                    # 处置：检测「常数分布」(ptp<1e-9) 视为弃权，权重置 0 后重归一化。
                    # 注意：本处置**不改变排序**（每元素同减常数），只让 fused_probs 不再失真；
                    #       weights_used 仍记录原值，另记 weights_effective / abstained_models 供审计。
                    _probs_list = [
                        p_stacking, p_hmm, p_copula, p_bsts, p_mamba, p_itransformer
                    ]
                    _weff = np.asarray(weights, dtype=float).copy()
                    _abstain = [i for i, _pp in enumerate(_probs_list)
                                if float(np.ptp(np.asarray(_pp, dtype=float))) < 1e-9]
                    if _abstain:
                        _weff[_abstain] = 0.0
                        _ws = float(_weff.sum())
                        if _ws > 0:
                            _weff = _weff / _ws
                        else:  # 全部弃权 → 回到原权重，避免除零
                            _weff = np.asarray(weights, dtype=float).copy()
                            _abstain = []
                        if _abstain:
                            logger.debug(
                                "[Fusion] 弃权模型剔除: %s",
                                [
                                    ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"][i]
                                    for i in _abstain
                                ],
                            )

                    p_fused = (
                        _weff[0] * p_stacking
                        + _weff[1] * p_hmm
                        + _weff[2] * p_copula
                        + _weff[3] * p_bsts
                        + _weff[4] * p_mamba
                        + _weff[5] * p_itransformer
                    )
                    p_fused = p_fused / (p_fused.sum() + 1e-12)

                    temperature = self._compute_temperature(p_fused)
                    p_scaled = np.exp(np.log(p_fused + 1e-12) / temperature)
                    p_scaled = p_scaled / (p_scaled.sum() + 1e-12)

                    # === [2026-09-01·客户设想落地] 投票分量改用完整 10 维概率 ===
                    # 客户诉求：每个窗口(模型)都应"排出十个数字的概率"，最终 8 码须从完整分布筛选，
                    # 不可在融合子分量阶段就截断到 top-5（否则 6~10 名数字对投票零贡献，
                    # 易重现"万位固定排除 2/7"式误删）。改为 top_k=10：每个模型的 10 维概率全部参与
                    # 融合，与 p_scaled(本就全 10 维、主导分量) 口径一致。零假设参照下这只会让 8 码更稳、
                    # 更少误删，不会推高期望命中率(0.80 为检验基线)。
                    # ⚠ 2026-10-24 变更：`consistency` 分量已从推理混合中剔除（PV-1+PV-2），
                    #   本函数仍计算并落 fusion_trace，**仅供审计留痕**，不再进入 p_final。
                    all_probs = [p_stacking, p_hmm, p_copula, p_bsts, p_mamba, p_itransformer]
                    p_voted = self._top_k_voting(all_probs, weights, top_k=10)

                    def compute_top_k_consistency(probs_list, top_k=10):
                        consistency_scores = np.zeros(10)
                        for probs in probs_list:
                            # 【C1 确定性】稳定降序（旧 quicksort+[::-1] 平秩时序随内存态抖动）
                            top_indices = np.argsort(-probs, kind="stable")[:top_k]
                            for idx, pos in enumerate(top_indices):
                                consistency_scores[pos] += (top_k - idx) / top_k
                        return consistency_scores / len(probs_list)

                    consistency = compute_top_k_consistency(all_probs, top_k=10)

                    sorted_p_scaled = np.sort(p_scaled)[::-1]
                    sorted_p_voted = np.sort(p_voted)[::-1]

                    p_scaled_spread = (
                        sorted_p_scaled[0] - sorted_p_scaled[-1] if len(sorted_p_scaled) >= 2 else 0
                    )
                    p_voted_spread = (
                        sorted_p_voted[0] - sorted_p_voted[-1] if len(sorted_p_voted) >= 2 else 0
                    )

                    # [可审计性] 混合系数分支的判定量（只读，供 trace 对账）
                    _spread_cond = bool(p_scaled_spread > 0.2 and p_voted_spread > 0.15)

                    eff_em = (
                        ensemble_method_override
                        if ensemble_method_override is not None
                        else self.ensemble_method
                    )
                    if eff_em == "voting":
                        # 【2026-10-24 剔除 spread_cond 高扩散分支（PV-1 死分支）】
                        # 依据：fusion_trace 4 期 20 行实测 spread_cond 恒 False（20/20）；
                        # 其判据 p_scaled_spread>0.2 且 p_voted_spread>0.15，而实测 spread
                        # 量级 ~1e-2（熵≈0.99 的分布上 0.2 的数量级不可达）⇒ 该分支从未执行。
                        # 保留 _spread_cond 计算仅供 trace 对账，不再驱动权重。
                        fused_weight, voted_weight = 0.35, 0.65
                    else:
                        # 【默认·加权融合】置信度加权为主
                        fused_weight, voted_weight = 0.65, 0.25
                    # 【2026-10-24 剔除 consistency 分量（PV-1 + PV-2）】
                    #   ① voting 分支其权重恒 0.0 ⇒ 恒等变换（drop_consistency 实测 ΔNLL=0.0）；
                    #   ② weighted 分支名义 0.10，但该项逐元素 sum ≡ 5.5（秩加权计数，**不是
                    #      概率分布**）⇒ 与两个 sum=1 的分量线性混合后归一，其真实占比 ≈39.3%，
                    #      名义权重与实际权重完全脱节（O-99 长期悬案，本轮以剔除收口）。
                    # consistency 变量仍计算并落 fusion_trace，仅作审计留痕，不再进入 p_final。
                    consistency_weight = 0.0

                    # 【2026-11-03 F1·客户拍板】共识优先融合 vs 原加权融合
                    if self.fusion_mode == "consensus":
                        # 主序 = 被几个模型选进 top8（出现次数）；次序 = 平均名次。
                        # 次数项乘 10 ⇒ 次数差 1 必然压过名次差（名次项域 1~8），
                        # 保证 top8 严格按「共识强度」排序，不被单模型头名压过。
                        _cnt = np.zeros(10)
                        _rank_sum = np.zeros(10)
                        for _probs, _w in zip(all_probs, weights):
                            _idx = np.argsort(-_probs, kind="stable")[:8]
                            for _r, _d in enumerate(_idx, start=1):
                                _cnt[_d] += 1
                                _rank_sum[_d] += _r
                        _avg = np.where(_cnt > 0, _rank_sum / np.maximum(_cnt, 1), 0.0)
                        _score = _cnt * 10.0 + np.where(_cnt > 0, 9.0 - _avg, 0.0)
                        _score = np.where(_cnt == 0, 0.001, _score)
                        p_final = _score / (_score.sum() + 1e-12)
                        p_final_source = "consensus"
                    else:
                        p_final = fused_weight * p_scaled + voted_weight * p_voted
                        p_final = p_final / (p_final.sum() + 1e-12)
                        p_final_source = "weighted"

                    # ── 【O-99 影子·2026-10-20 结构性零落地】consistency 归一化对照 ──
                    # ⚠ 2026-10-24 现状：consistency 分量已整体剔除（PV-1+PV-2 判据），
                    #   consistency_weight 恒为 0 ⇒ 本对照分布**恒等于 p_final**（Δ≡0）。
                    #   保留此块只为：① fusion_trace 字段连续（历史行仍可比）；
                    #   ② 若将来有人误把 consistency 权重改回非 0，Δ≠0 会立刻暴露。
                    #   下轮评估是否整块下线（连同 p_after_mix_norm 字段）。
                    # 历史背景：consistency 是秩加权计数（sum≡5.5，非概率分布）却与两个
                    #   sum=1 的分量线性混合 ⇒ 归一后真实占比 ≈39.3% 而名义仅 10%。
                    # ⛔ 绝不写回 p_final / 不改 top_k / 不影响反饥饿与任何下游。
                    try:
                        _c_sum = float(consistency.sum())
                        _c_hat = (
                            consistency / _c_sum
                            if _c_sum > 0
                            else np.full(10, 0.1, dtype=float)
                        )
                        _p_mix_norm = (
                            fused_weight * p_scaled
                            + voted_weight * p_voted
                            + consistency_weight * _c_hat
                        )
                        _p_mix_norm = _p_mix_norm / (_p_mix_norm.sum() + 1e-12)
                    except Exception as _o99_e:  # 边界统一捕获异常并记录（含异常对象）
                        _p_mix_norm = None
                        logger.warning(f"[O-99影子] 归一化对照计算失败(非阻断): {_o99_e}")

                    # === 方案A+：按位反饥饿校正（仅退化位生效，健康位零影响）===
                    # 背景：itransformer(退化,熵0.81~0.88,权重0.36~0.41)主导所有位置，
                    # 系统性饿死特定数字。wan 数字4=29.7%/2=45.9%；ge 数字0=14.9%(最极端)。
                    # 触发(同方案A)：融合后最低概率<STACKING_MIN_PROB 或 最低/最高比<STACKING_MIN_RATIO
                    #   → 健康位(>=0.04,>=0.30)不触发、零影响。
                    # 校正(方案A+)：仅对饥饿 digit 单独抬到下限，再从健康位按比例扣减使 sum 保持 1；
                    #   不整条升温/全局混合(那会压平平稳期合法信号)。重点修复 ge 的极端饿死(数字0=14.9%)与 wan；健康位零影响。
                    # [2026-10-20·可审计性] 融合逐层快照起点：混合后 / 反饥饿前（只读 copy，零数值影响）
                    _snap_after_mix = p_final.copy()
                    _floor_applied = False
                    _degenerate = p_final.min() < STACKING_MIN_PROB or (
                        p_final.max() > 0 and p_final.min() / p_final.max() < STACKING_MIN_RATIO
                    )
                    if _degenerate:
                        _floor_applied = True
                        # 【2026-08-27 修复】方案A+修订：仅对饥饿 digit 单独抬到下限，
                        # 再从健康位按比例扣减使 sum 保持 1。健康位相对结构零失真，
                        # 不再对整条 p_final 做温度升温/全局混合(旧写法压平平稳期合法信号)。
                        _floor = STACKING_MIN_PROB
                        _hungry = p_final < _floor
                        if _hungry.any():
                            _extra = float((_floor - p_final[_hungry]).sum())
                            _healthy = ~_hungry
                            if _healthy.any() and _extra > 0:
                                p_final[_hungry] = _floor
                                _hsum = float(p_final[_healthy].sum())
                                p_final[_healthy] = p_final[_healthy] * (1.0 - _extra) / max(_hsum, 1e-12)
                            else:
                                # 极端：健康位不足，退化为 clip+归一（极少触发）
                                p_final = np.where(p_final < _floor, _floor, p_final)
                                p_final = p_final / (p_final.sum() + 1e-12)

                    _snap_after_floor = p_final.copy()  # [可审计性] 反饥饿后 / top3_gap 前

                    sorted_final = np.sort(p_final)[::-1]
                    if len(sorted_final) >= 3:
                        top3_gap = sorted_final[0] - sorted_final[2]
                        if top3_gap < 0.05:
                            # 校正：零假设参照下 top3 差距小 = "本无区别"的真实信号，不该强行锐化。
                            # 旧值 0.8 会二次锐化，抵消上面的温度平滑 → 改 1.0(不缩放)。
                            temperature_adjusted = 1.0
                            p_final = np.exp(np.log(p_final + 1e-12) / temperature_adjusted)
                            p_final = p_final / (p_final.sum() + 1e-12)

                    _snap_after_gap = p_final.copy()  # [可审计性] top3_gap 二次温度后 / SWB 前

                    # === [变化感知·生产要素] 短窗结构 → 后验混合 (修复 M4: 短期结构被当元数据丢弃) ===
                    # 监测器已逐位算出 over/under_digits 与偏离强度 S; 这里把它真正融入 p_final。
                    # 平静期 α=0(诚实=长基线); 变化期按观测 S 有界混入(α_max 默认 0.20,
                    # 【2026-09-16·Q-27】经 model_config.swb_alpha_max 参数化, 不放大噪声为伪信号)。
                    # 放在温度/反饥饿之后, 不被立即冲掉——短期结构得以"最后发言"。
                    try:
                        _swb_am = float(
                            getattr(self._mc, "get", lambda k, d: d)(
                                "swb_alpha_max", 0.20
                            )
                        )
                    except Exception as _am_exc:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug("[静默异常留痕] swb_alpha_max 读取失败用默认: %s", _am_exc)
                        _swb_am = 0.20
                    p_final, _swb_blend_info = self._apply_short_window_break_blend(
                        p_final, pos, _swb_state, alpha_max=_swb_am
                    )
                    _snap_after_swb = p_final.copy()  # [可审计性] SWB 后验混合后 / 人工校正前

                    # === [方案A·2026-09-27] 人批准校正产物落地点 ===
                    # 读取 logs/applied_corrections.json（fail-open，空文件=零影响），
                    # 对匹配 (pos,digit) 的概率做有界回拉向 10% 公平基线（修模型自身偏置）。
                    p_final = self._apply_human_corrections_if_enabled(pos, p_final)
                    _snap_after_human = p_final.copy()  # [可审计性] 人工校正后 = 最终融合分布

                    entropy = -np.sum(p_final * np.log(p_final + 1e-12))

                    # 【C1 确定性】稳定降序提取 top_k（平秩按原始下界序，消除排序抖动）
                    top_indices = np.argsort(-p_final, kind="stable")[:top_k]

                    # === [O-15] Top-K 边界只读打点（零数值影响）===
                    # 观测"第 k 名 vs 第 k+1 名"的胜出余量 margin，以及 Top-K 内部最小间隔
                    # min_gap_in：任一过小即说明 Top-8 边界由数值噪声决定，而非模型区分度。
                    # 纯只读：重新做一次全序降序（不复用上面切片），
                    # 绝不修改 top_indices / p_final / pos_result 的任何键或值。
                    try:
                        _o15_order = np.argsort(-p_final, kind="stable")
                        _o15_desc = p_final[_o15_order]
                        _o15_k = int(top_k)
                        if 0 < _o15_k < len(_o15_desc):
                            _o15_margin = float(_o15_desc[_o15_k - 1] - _o15_desc[_o15_k])
                            if _o15_k > 1:
                                _o15_min_gap = float(
                                    np.min(_o15_desc[: _o15_k - 1] - _o15_desc[1 : _o15_k])
                                )
                            else:
                                _o15_min_gap = float("nan")
                            # [O-18 降噪 2026-09-26] 判据收敛（依据 recheck_2026258_20260926）：
                            # ① min_gap_in 是 Top-K **内部**相邻间隔，10 选 8 下天然为 1e-4 量级，
                            #    与 1e-3 比较属阈值错配——实测本周期 8830 条告警中 6785 条(77%)
                            #    是 margin 健康(如 7.6e-3)却仅因 min_gap_in 小而误触发。
                            #    故 min_gap_in 退化为**附带字段**，不再参与触发；
                            #    判据只保留「第 k 名 vs 第 k+1 名」的入选边界余量 margin。
                            # ② 回测/评估路径会成百上千次调用本函数(period 多为 None)，
                            #    对同一 (pos, k) 做**进程级**去重，避免刷屏。
                            # [O-18 二次降噪 2026-09-28，依据 recheck_2026260_20260928]：
                            #    实测 2026-09-27 周期 system.log 仍产生 93 条 TOPK-MARGIN
                            #    （目标 ≤10）。根因：去重集合挂在**实例**属性
                            #    `self._o15_margin_seen` 上，而每个预测步骤都重新
                            #    load 出新的 predictor 实例 -> 集合随实例一起被丢弃，
                            #    进程内去重完全失效；且 period 多为 None 使
                            #    (period,pos,k) 实际退化为 (None,pos,k)。
                            #    改为模块级状态 + 键 (pos, k)：单进程内每位置最多告警 1 条
                            #    -> 单周期上限 5 条，达标；语义不变（仍是"该位置出现过
                            #    thin 边界"的只读提示）。
                            # 纯只读：本块不写回 p_final / top_indices / pos_result 任何键值。
                            _o15_thin = _o15_margin < 1e-3
                            if _o15_thin:
                                _o15_seen = _O15_MARGIN_SEEN
                                if len(_o15_seen) > 512:
                                    # 容量护栏：防止超长驻留进程无界增长(不影响判定语义)
                                    _o15_seen.clear()
                                _o15_key = (pos, _o15_k)
                                if _o15_key not in _o15_seen:
                                    _o15_seen.add(_o15_key)
                                    logger.warning(
                                        "[O-15][TOPK-MARGIN] thin margin: period=%s pos=%s k=%d "
                                        "margin=%.3e in_digit=%d p_in=%.6f out_digit=%d "
                                        "p_out=%.6f min_gap_in=%.3e topk=%s",
                                        period,
                                        pos,
                                        _o15_k,
                                        _o15_margin,
                                        int(_o15_order[_o15_k - 1]),
                                        float(_o15_desc[_o15_k - 1]),
                                        int(_o15_order[_o15_k]),
                                        float(_o15_desc[_o15_k]),
                                        _o15_min_gap,
                                        [int(x) for x in _o15_order[: _o15_k]],
                                    )
                                else:
                                    _O15_MARGIN_SUPPRESSED[0] += 1
                                    logger.debug(
                                        "[O-15][TOPK-MARGIN] dup suppressed: period=%s pos=%s "
                                        "k=%d margin=%.3e suppressed_total=%d",
                                        period,
                                        pos,
                                        _o15_k,
                                        _o15_margin,
                                        _O15_MARGIN_SUPPRESSED[0],
                                    )
                    except Exception as _o15_exc:
                        # 观测逻辑绝不阻断预测：异常只留痕
                        logger.debug("[O-15][TOPK-MARGIN] probe skipped: %s", _o15_exc)

                    # === [O-30 形态信号加法注入 2026-09-29] 门控驱动，默认零影响 ===
                    # 与已生效的「减法」通道（_apply_short_window_break_blend 内
                    # pattern_exhausted -> 跳过 over-digit 提权）不同，这里是主动把
                    # exhausted_digits 的概率质量转移到其余 digit。
                    # 双闸门：O30_PATTERN_INJECT_ENABLED(False) + 裁决==EDGE_DETECTED(None)，
                    # 缺一即原样返回。裁定依据见 scripts/pattern_signal_gate.py（当前 BELOW_GATE）。
                    try:
                        _o30_bp = ((_swb_state or {}).get("breakout_positions") or {}).get(pos) or {}
                        _o30_p, _o30_injected = _o30_apply_pattern_injection(
                            p_final, _o30_bp.get("exhausted_digits")
                        )
                        if _o30_injected:
                            # 数值已变 -> 必须用同一稳定降序规则重排，保证
                            # top_k ≡ argsort(-fused_probs)[:top_k] 的一致性契约
                            # （复检项 2 的校验判据），否则 top_k 与 fused_probs 会脱节。
                            p_final = _o30_p
                            top_indices = np.argsort(-p_final, kind="stable")[:top_k]
                            # 走 PL5 命名空间：这是 O-30 注入行为的**唯一留痕**
                            # （模块 logger 的 INFO 会被 root handler 丢弃，见 L127 上方注释）
                            _O30_LOG.info(
                                "[O-30][PATTERN-INJECT] pos=%s digits=%s -> 已注入并重排 top_k",
                                pos,
                                _o30_bp.get("exhausted_digits"),
                            )
                    except Exception as _o30_exc:
                        _o30_injected = False
                        # 同为不可见通道（原 debug 恒被丢弃）。开关关闭时
                        # _o30_apply_pattern_injection 不抛错 ⇒ 常态 0 条 WARNING；
                        # 若复检中出现，应按「O-30 注入通道故障」处理。
                        _O30_LOG.warning(
                            "[O-30] pattern injection skipped: %s", _o30_exc
                        )

                    # === [M1-06 2026-11-13] 逐模型概率台账（default-off，只写不读）===
                    # 为「去掉 mamba/itransformer」等离线评估保留逐模型分布；不参与任何
                    # 预测计算。开关见 config.prediction_enhancements.model_probs_ledger_enabled
                    # 或 env PL5_MODEL_PROBS_LEDGER=1。异常一律 fail-open。
                    try:
                        _ledger_cfg = bool(
                            (self._enhancement_cfg or {}).get(
                                "model_probs_ledger_enabled", False
                            )
                        )
                        if _mpl.is_enabled(_ledger_cfg):
                            _mpl.record_model_probs(
                                period=period,
                                position=pos,
                                model_probs={
                                    "stacking": p_stacking,
                                    "hmm": p_hmm,
                                    "copula": p_copula,
                                    "bsts": p_bsts,
                                    "mamba": p_mamba,
                                    "itransformer": p_itransformer,
                                },
                                weights=weights,
                                weights_effective=_weff,
                                abstained=[
                                    ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"][i]
                                    for i in _abstain
                                ],
                                fused_probs=p_fused,
                                final_probs=p_final,
                                top_k=top_indices,
                                temperature=temperature,
                                fusion_mode=p_final_source,
                                config_enabled=True,
                            )
                    except Exception as _ledger_exc:
                        logger.debug("[model_probs_ledger] 旁路失败(非阻断): %s", _ledger_exc)

                    # 【P1 影子·2026-10-28】校准收缩候选值：只落盘、不消费。
                    # 失败一律 None（影子通道绝不阻断主链）。
                    _shr_a = _shrink_alpha()
                    _shr = _shadow_shrink(p_final, _shr_a)
                    _shr_list = [float(x) for x in _shr] if _shr is not None else None

                    pos_result = {
                        "top_k": [int(i) for i in top_indices],
                        "probabilities": [float(p_final[i]) for i in top_indices],
                        "uncertainty": float(entropy / np.log(10)),
                        "weights_used": {
                            "stacking": float(weights[0]),
                            "hmm": float(weights[1]),
                            "copula": float(weights[2]),
                            "bsts": float(weights[3]),
                            "mamba": float(weights[4]),
                            "itransformer": float(weights[5]),
                        },
                        "temperature": float(temperature),
                        "ensemble_method": self.ensemble_method,
                        # 【2026-11-03 F1】实际生效的融合口径（consensus / weighted）
                        "fusion_mode": p_final_source,
                        # 【2026-11-03 F2】弃权模型剔除留痕：weights_used 仍记原值，
                        # 本对字段记录「实际参与融合的权重」与「被剔除的模型」，供审计对账。
                        "weights_effective": {
                            ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"][i]:
                            float(_weff[i])
                            for i in range(6)
                        },
                        "abstained_models": [
                            ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"][i]
                            for i in _abstain
                        ],
                        "strategy_driven": (self._strategy_weights is not None)
                        or (self.ensemble_method != "weighted_average")
                        or (self.feature_selection_method is not None),
                        # 【A/C 增强】10维完整融合分布(反饥饿校正+top3_gap后的 p_final)，
                        # 供保形校准 / 在线regret权重 / 漂移熔断增强真正拿到数据(此前恒为空列表)。
                        "fused_probs": [float(p_final[i]) for i in range(10)],
                        # 【P1 影子·2026-10-28】幂律收缩候选 p^alpha 重归一化。
                        # 严格单调 ⇒ argsort 与 fused_probs 逐位相同（top_k 不受影响）。
                        # ⛔ 任何消费者都不得读取本键；它只供 strict_scoring 离线选型。
                        "fused_probs_shrunk": _shr_list,
                        "shrink_alpha": (float(_shr_a) if _shr_list is not None else None),
                        # [变化感知·生产要素] 短窗结构混合诚实标注: 平静期为 None; 变化期记录 α/偏离/显著性,
                        # 元数据如实说明"change-aware, 非FDR/置换显著 => 非确认信号"(不伪报命中率增益)
                        "_swb_blend": _swb_blend_info,
                        # 【落盘补全】逐模型 Top-8 数字(供经验回放按模型甄别 stacking/copula 等真实战绩；
                        # 对齐 merit_ledger 默认 k=8，使"digit ∈ 该模型 top-8"判定口径一致)
                        "model_top_k": {
                            # 【C1 确定性】稳定降序（同上）
                            _mname: [int(x) for x in np.argsort(-_ap, kind="stable")[:8]]
                            for _mname, _ap in zip(
                                ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"],
                                all_probs,
                            )
                        },
                    }

                    # === 逐期信号门控 (A): 无泄漏信号分 + 选择性标注 (C) ===
                    try:
                        from src.core.adaptive.signal_gate import (
                            conviction_from_signal,
                            position_signal,
                        )

                        _md = {
                            "stacking": p_stacking,
                            "hmm": p_hmm,
                            "copula": p_copula,
                            "bsts": p_bsts,
                            "mamba": p_mamba,
                            "itransformer": p_itransformer,
                        }
                        _s = position_signal(_md)
                        pos_result["signal_score"] = round(float(_s), 4)
                        pos_result["conviction"] = conviction_from_signal(_s)
                    except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug("[静默异常留痕] M-19 L2514: %s", _sil_exc)
                        pos_result["signal_score"] = 0.0
                        pos_result["conviction"] = "none"

                    # === 保形覆盖集元数据（对账/出报钩子，不改 top_k/概率） ===
                    # 【2026-08-22 接线】config 08-05 批准"保形接入生产"(conformal_enabled=true)，
                    # 但生产预测路径从未消费 logs/conformal_state.json(对账脚本每日写、预测从不读)。
                    # 现按 legacy predictor_v9 同款模式防御式接入：仅计算保形集并作为元数据落盘，
                    # 不改变 top_k/概率/权重；校准不足(quantile 缺失)时 predict_set 自动回退固定 Top-k。
                    try:
                        if not self._is_evidence_fresh("logs/conformal_state.json", 48):
                            raise RuntimeError("conformal_state stale")
                        from src.core.models.conformal_set_builder import (
                            load_state,
                            predict_set,
                        )

                        _cset, _ccov, _csrc = predict_set(pos, p_final, state=load_state())
                        pos_result["conformal_set"] = [int(x) for x in _cset]
                        pos_result["conformal_coverage"] = round(float(_ccov), 4)
                        pos_result["conformal_source"] = _csrc
                    except Exception as _ce:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug("[静默异常留痕] M-19 L2533: %s", _ce)
                        pos_result["conformal_source"] = "error"

                    # === 原始逐模型分数无损落盘（审计/图谱重融合回测） ===
                    try:
                        _persist_raw_model_scores(
                            period,
                            pos,
                            _raw_vec_precalib,
                            pos_result.get("weights_used"),
                            calib=_cal_sig,
                        )
                    except Exception as _weights_log_err:  # 边界统一捕获异常并记录（含异常对象）
                        # 【2026-08-22】权重写入元数据失败不应静默：记录但不阻断预测
                        logger.warning(
                            f"[EnhancedPredictor] 位置 {pos} 权重元数据记录失败(非阻断): {_weights_log_err}"
                        )

                    # === 融合管道逐层快照落盘（2026-10-20·纯只读，零行为影响）===
                    # 目的：让 fused_probs 可被逐层复现/对账（此前复现率仅 22.2%）。
                    try:
                        _persist_fusion_trace(
                            period,
                            pos,
                            {
                                "p_fused": p_fused,
                                "p_scaled": p_scaled,
                                "p_voted": p_voted,
                                "consistency": consistency,
                                "p_after_mix": _snap_after_mix,
                                "p_after_mix_norm": _p_mix_norm,
                                "p_after_floor": _snap_after_floor,
                                "p_after_gap": _snap_after_gap,
                                "p_after_swb": _snap_after_swb,
                                "p_after_human": _snap_after_human,
                                "p_final": p_final,
                                "temperature": float(temperature),
                                "mix_weights": {
                                    "fused": float(fused_weight),
                                    "voted": float(voted_weight),
                                    "consistency": float(consistency_weight),
                                },
                                "spread_cond": _spread_cond,
                                "floor_applied": bool(_floor_applied),
                                "weights_used": pos_result.get("weights_used"),
                                "calib": _cal_sig,
                                "strategy_weights": self._strategy_weights is not None,
                            },
                        )
                    except Exception as _ft_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"[EnhancedPredictor] 位置 {pos} 融合快照记录失败(非阻断): {_ft_e}")

                    return pos, pos_result
                except Exception as pos_error:  # 边界统一捕获异常并记录（含异常对象）
                    logger.exception(
                        f"[EnhancedPredictor] 位置 {pos} 预测异常: {pos_error}", exc_info=True
                    )
                    # 【2026-08-27 HIGH-4】单位置预测异常回退均匀分布，视为整体契约失败，
                    # 避免残缺预测被记为成功预测。
                    self.contract_failure = True
                    return pos, {
                        "top_k": list(range(10))[:top_k],
                        "probabilities": [0.1] * top_k,
                        "uncertainty": 1.0,
                        "weights_used": {},
                        "error": str(pos_error),
                        "fallback": True,
                    }

            # 【2026-08-24 修复·进程挂死根因】原代码在 predict() 内热路径每期回测都新建
            # ThreadPoolExecutor 并行提交 5 个位置，且 predict_position 内部又调用
            # conformal_set_builder.predict_set / signal_gate.position_signal 等可能再次
            # 向同一/全局线程池或 joblib loky 进程池提交任务的模块 → 形成嵌套线程池，
            # 在外层线程数有限(max_workers=1)时工作线程互相等待自我空出，导致主线程
            # 永久卡死在 ThreadPoolExecutor.submit 的 _adjust_thread_count，run_full_pipeline
            # 永不 return，进程(pl5_daily.py schedule --once)永不退出、持续占用内存。
            # 修复：预测热路径改为串行（回测本就该保序/可复现/省内存），彻底消除嵌套死锁。
            # 保留 PL5_PREDICT_WORKERS 兼容变量，但默认串行；若确需并行也只允许模块级
            # 复用单例池且 predict_position 内禁止再开并行，当前先以串行消除死锁。
            for pos in POSITIONS:
                _pos, _pos_result = predict_position(pos)
                result[_pos] = _pos_result
                logger.debug(f"[预测步骤] 位置 {pos} 预测完成")

            # 【A2-2】发布序列缓存供影子 MC-Dropout 钩子读取（只赋值，不参与既有计算）
            self._mc_last_seq = _mc_seq_cache

            # 应用贝叶斯不确定性量化（如果可用）
            if use_uncertainty and self.bayesian_quantifier is not None:
                try:
                    logger.debug("[预测步骤] 应用贝叶斯不确定性量化")
                    # 转换为贝叶斯量化器期望的格式
                    bayesian_input = {}
                    for pos, data in result.items():
                        # 创建一个概率数组，对应0-9的数字
                        probs = np.zeros(10)
                        for num, prob in zip(data["top_k"], data["probabilities"]):
                            if 0 <= num < 10:
                                probs[num] = prob
                        # 归一化概率
                        probs = probs / (probs.sum() + 1e-12)
                        bayesian_input[pos] = probs

                    # 使用 quantify 方法而不是 calibrate_predictions
                    uncertainty_report = self.bayesian_quantifier.quantify(bayesian_input)

                    # 【2026-08-22 修复】移除"校准概率覆盖 top_k"的地雷：
                    # 原代码在反饥饿校正之后用 calibrated_probabilities 覆盖 top_k/probabilities，
                    # 而 EnhancedBayesianQuantifier.fit() 从未被调用（calibrator.fitted 恒 False），
                    # 覆盖目前是恒等变换（无害）；但一旦启用 fit，温度<1 会把反饥饿校正后的
                    # 分布重新锐化，静默复现"万位/个位排除特定数字"的历史缺陷。
                    # 现改为仅把不确定性报告作为元数据标注，不再改变 top_k/概率。
                    if uncertainty_report.get("calibrated_probabilities"):
                        for pos, data in result.items():
                            if pos in uncertainty_report.get("calibrated_probabilities", {}):
                                data["_bayesian_report"] = {
                                    "calibrated": uncertainty_report["calibrated_probabilities"][
                                        pos
                                    ],
                                    "shift": uncertainty_report.get("distribution_shift", {}).get(
                                        pos
                                    ),
                                }
                    logger.debug("[预测步骤] 贝叶斯不确定性量化完成(仅元数据标注)")
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[EnhancedPredictor] 贝叶斯不确定性量化失败: {e}")

            # === 逐期信号门控 (C): 选择性策略 — 高信号期提升/信任 top-N ===
            try:
                from src.core.adaptive.signal_gate import (
                    load_runtime_conclusions,
                    selective_sharpen,
                )

                _cfg = get_model_config()
                try:
                    from src.core.config_effective import get_effective_config

                    _sg = (
                        get_effective_config()
                        .get("resolved", {})
                        .get("signal_gate", {})
                    ) or {}
                except Exception:  # 边界统一捕获全部异常（兜底）
                    _sg = (_cfg or {}).get("signal_gate", {}) or {}
                if _sg.get("auto_apply") and result:
                    # 【2026-08-22 修复】锐化必须同时满足「已落盘裁定存在真实边缘」：
                    # 原实现只查即时 signal_score>=阈值，一旦 auto_apply 开启而
                    # signal_gate_state 裁定为 NO_EDGE（当前即如此），仍会误锐化、
                    # 人为制造"高置信期"假象。现要求 FDR+置换双门通过才允许锐化。
                    try:
                        _conc = load_runtime_conclusions()
                        _edge = bool(_conc.get("signal_fdr_edge")) and bool(
                            _conc.get("signal_perm_passed")
                        )
                    except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug("[静默异常留痕] M-19 L2648: %s", _sil_exc)
                        _edge = False
                    _global_s = (
                        float(
                            np.mean(
                                [
                                    result[p].get("signal_score", 0.0)
                                    for p in POSITIONS
                                    if p in result
                                ]
                            )
                        )
                        if any(p in result for p in POSITIONS)
                        else 0.0
                    )
                    _hi = float(_sg.get("high_signal_threshold", 0.65))
                    if _edge and _global_s >= _hi:
                        _gamma = float(_sg.get("sharpen_gamma", 1.3))
                        for p in POSITIONS:
                            if p in result and result[p].get("conviction") == "high":
                                result[p] = selective_sharpen(result[p], _gamma)
                        logger.info(
                            f"[信号门控] 边缘裁定通过+全局信号分={_global_s:.3f}>=阈值={_hi} → 高信号期已锐化 top-N"
                        )
                    elif _sg.get("auto_apply"):
                        logger.debug(
                            f"[信号门控] 未锐化: edge={_edge}, 信号分={_global_s:.3f} (需 edge 且 >= {_hi})"
                        )
            except Exception as _sge:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[信号门控] 选择性策略跳过(非致命): {_sge}")

            # === 读取已落盘的思考结论（闭环的"读"这一环）→ 写入预测元数据 ===
            # 仅读回 signal_gate/drift/horizon_drift 已落盘的结论并作为元数据标注，
            # 不改变 top_k/概率/权重，不改任何既有预测逻辑。文件缺失时静默跳过。
            try:
                from src.core.adaptive.signal_gate import load_runtime_conclusions

                _conc = load_runtime_conclusions()
                if _conc:
                    for p in POSITIONS:
                        if p in result:
                            result[p]["_runtime_conclusions"] = _conc
                    logger.debug(f"[思考结论落盘] 预测已读取: {_conc}")
            except Exception as _rce:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[思考结论落盘] 读取失败(非致命): {_rce}")

            # === [范式二·生产要素] 读取短窗结构突变结论, 注入预测元数据 ===
            # 与 signal_gate 同机制: 仅读回 StructuralBreakMonitor 已落盘状态作元数据标注,
            # 不改 top_k/概率/权重, 不写生产。predict 侧自动消费 swb_* 特征 (已注入训练契约)。
            try:
                from src.core.analysis.structural_break_monitor import (
                    _STATE_PATH as _SWB_STATE,
                )

                if os.path.exists(_SWB_STATE):
                    with open(_SWB_STATE, "r", encoding="utf-8") as _fh:
                        _swb = json.load(_fh)
                    for p in POSITIONS:
                        if p in result:
                            result[p]["_short_window_break"] = _swb
                    logger.debug(f"[短窗突变] 预测已读取 state: breakout={_swb.get('breakout_detected')}")
            except Exception as _swbe:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[短窗突变] 预测读取 state 失败(非致命): {_swbe}")

            duration_ms = (time.time() - start_time) * 1000
            duration_sec = duration_ms / 1000
            logger.debug(f"[预测步骤] 预测完成，耗时: {duration_sec:.2f} 秒")
            logger.info(f"推理完成: {time.strftime('%H:%M:%S')}, 耗时: {duration_sec:.2f} 秒")

            # 【F3 输出自检】候选合法性（长度/唯一/0-9 整数）——防止候选集漂移/脏数流入
            # 台账与归档；不阻断，仅留痕（对已有合法输出零行为改动）。
            for _pos_f3, _pr_f3 in result.items():
                if not isinstance(_pr_f3, dict):
                    continue
                _tk_f3 = _pr_f3.get("top_k")
                if not isinstance(_tk_f3, list):
                    logger.warning(f"[predict 自检] {_pos_f3} top_k 缺失或非列表: {_tk_f3!r}")
                    continue
                if len(_tk_f3) != top_k:
                    logger.warning(f"[predict 自检] {_pos_f3} top_k 长度 {len(_tk_f3)} != {top_k}: {_tk_f3}")
                if len(set(_tk_f3)) != len(_tk_f3):
                    logger.warning(f"[predict 自检] {_pos_f3} top_k 含重复候选: {_tk_f3}")
                _bad_f3 = [d for d in _tk_f3 if not isinstance(d, int) or not (0 <= d <= 9)]
                if _bad_f3:
                    logger.warning(f"[predict 自检] {_pos_f3} top_k 含越界/非整数: {_bad_f3} in {_tk_f3}")

            # 检查推理延迟是否符合要求
            if duration_sec <= 5:
                logger.info("✓ 推理延迟符合要求 (≤5秒)")
            else:
                logger.warning(f"⚠ 推理延迟超过要求: {duration_sec:.2f} 秒 > 5秒")

            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_PREDICTION,
                duration_ms,
                {"positions": len(result), "top_k": top_k, "inference_time": duration_sec},
            )

            prediction_cache.store(f"pred_{time.time()}", result)
            return result

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_PREDICTION,
                ModelPredictionError(
                    f"Prediction failed: {e}", operation="predict", original_error=e
                ),
                duration_ms,
            )

            cached = prediction_cache.get_latest()
            if cached:
                cache_key, cached_result = cached
                # 【2026-08-30 修复·致命三】回退到缓存(=上一期)预测必须标记为契约失败。
                # 原实现仅打日志即返回，不置 contract_failure，而调度器
                # (auto_scheduler_v8.py:4458)只查该标志 → 旧预测被当作本期真预测
                # 保存并发送客户。与 :2674 均匀分布回退的处置保持一致。
                self.contract_failure = True
                structured_logger.log_fallback_used(
                    StructuredLogger.OPERATION_PREDICTION,
                    "fallback_to_cache",
                    f"Prediction failed ({e}), using cached result from {cache_key}",
                )
                logger.warning(
                    f"[ModelFallback] 回退到缓存预测(cache_key={cache_key})，"
                    f"已置 contract_failure=True（禁止记为成功预测）: {e}"
                )
                # 逐位置打 fallback 标记（不新增顶层键，避免破坏下游按位置遍历）；
                # 深拷贝后再标记，防止污染缓存中的共享对象。
                try:
                    marked = copy.deepcopy(cached_result)
                    for _p, _v in marked.items():
                        if isinstance(_v, dict):
                            _v["fallback"] = True
                            _v["fallback_source"] = str(cache_key)
                            _v["fallback_reason"] = str(e)[:200]
                except Exception as _sil_exc:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug("[静默异常留痕] M-19 L2768: %s", _sil_exc)
                    marked = cached_result
                return marked

            logger.error(f"[EnhancedPredictor] 预测完全失败，使用均匀分布回退: {e}")
            # 【2026-08-27 HIGH-4】通用回退均匀分布必须标记为契约失败，
            # 否则调度器仅查 contract_failure 标志会误记为成功预测（可发客户）。
            self.contract_failure = True
            return {
                pos: {
                    "top_k": list(range(10))[:top_k],
                    "probabilities": [0.125] * top_k,
                    "uncertainty": 1.0,
                    "fallback": True,
                }
                for pos in POSITIONS
            }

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
                logger.warning(
                    "[O-35][S-SWITCH] 策略权重被清空 → 回落动态权重 | prev=%s | "
                    "调用方应排查为何传 model_weights=None",
                    np.round(_prev_clear, 3).tolist(),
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
            except Exception:
                pass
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
                    if _asw.exists():
                        _pay = json.loads(_asw.read_text(encoding="utf-8"))
                        _w6 = _pay.get("weights")
                        if isinstance(_w6, dict) and len(_w6) == 6:
                            _ext["applied_strategy_weights"] = _w6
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

    def save_models(
        self,
        performance_metrics: dict[str, float] | None = None,
        training_samples: int = 0,
        auto_backup: bool = True,
    ) -> None:
        """保存所有模型 - V10.0 完整格式 (含元数据/校验和/备份)

        Args:
            performance_metrics: 训练后的性能指标字典
            training_samples: 训练样本数量
            auto_backup: 是否在保存前自动创建当前版本备份
        """
        save_path = self.models_dir / MODEL_FILENAME
        temp_path = save_path.with_suffix(save_path.suffix + ".tmp")
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_MODEL_SAVE,
            {
                "path": str(save_path),
                "positions": list(self.stacking.keys()),
                "version": CURRENT_VERSION,
            },
        )
        start_time = time.time()

        try:
            if auto_backup and save_path.exists():
                backup_name = self.version_manager.create_backup(save_path)
                if backup_name:
                    logger.info(f"[EnhancedPredictor V10] 保存前已自动备份: {backup_name}")

            save_data = {
                "stacking": self.stacking,
                "hmm_models": self.hmm_models,
                "copula_model": self.copula_model,
                "bsts_models": self.bsts_models,
                "mamba_predictor": self.mamba_predictor,
                "itransformer_predictor": self.itransformer_predictor,
                "bayesian_quantifier": self.bayesian_quantifier,
                "weights": self.weights,
                "is_trained": self.is_trained,
                "feature_cols": self.feature_cols,
                "trained_feature_dim": self.trained_feature_dim,
                "trained_period": self.trained_period,
                "model_version": CURRENT_VERSION,
                "feature_pipeline_version": FEATURE_PIPELINE_VERSION,
                # 【P0修复 2026-09-01】记录训练本模型时的深度模型代码行为版本，
                # 供 load_models 判定存量模型是否为"缺陷代码训练"而需定向重建。
                "deep_model_code_version": DEEP_MODEL_CODE_VERSION,
                "rl_training_history": (
                    self._rewards_history[-100:] if self._rewards_history else []
                ),
                "_thompson_weight_params": self._thompson_weight_params,
                "_model_performance_history": self._model_performance_history,
                "_model_penalties": self._model_penalties,
                "_position_thompson_state": (
                    {
                        "successes": self.thompson_sampler.successes.tolist(),
                        "failures": self.thompson_sampler.failures.tolist(),
                    }
                    if self.thompson_sampler is not None
                    else None
                ),
            }

            v10_data = self.version_manager.wrap_v10_format(
                save_data,
                performance_metrics=performance_metrics,
                training_samples=training_samples,
            )

            from src.core.utils.atomic_io import atomic_replace
            # 【2026-08-30 加固】启动期多写入方争用 / 旧进程未释放句柄，可致持续数分钟的
            # winerror==5(ERROR_ACCESS_DENIED) 访问被拒。本机 WinDefend 引擎未安装/未运行
            # （MsMpEng 不存在），排除杀软锁假设；atomic_replace 自带短退避重试未必扛得住
            # 长持锁，故对「dump+replace」整体加指数退避重试（最长约 90s），使启动争用自愈，
            # 避免一次瞬态争用把反馈写回变成硬失败。仅对权限/共享类 OSError(winerror∈{5,32,33})
            # 重试；真实错误（如只读属性、ACL 不足）照常上抛，不掩盖。
            try:
                for _i in range(10):
                    try:
                        with open(temp_path, "wb") as f:
                            pickle.dump(v10_data, f)
                            f.flush()
                            os.fsync(f.fileno())
                        atomic_replace(temp_path, save_path)
                        break
                    except PermissionError:
                        if _i == 9:
                            raise
                        time.sleep(min(2.0 * (2 ** _i), 15.0))
                    except OSError as _oe:
                        if getattr(_oe, "winerror", None) not in (5, 32, 33) or _i == 9:
                            raise
                        time.sleep(min(2.0 * (2 ** _i), 15.0))
            finally:
                # 【M-18】重试/失败路径下临时文件会残留：写一半的 .tmp 既占磁盘，
                # 又可能被下次 load 误当成有效半成品。成功时 atomic_replace 已把
                # temp 改名，此判断不会命中；失败时在此统一清理。
                try:
                    if temp_path.exists():
                        temp_path.unlink()
                except OSError as _cleanup_err:
                    logger.warning(f"[EnhancedPredictor V10] 临时文件清理失败: {_cleanup_err}")

            meta = v10_data.get("metadata", {})
            checksum = v10_data.get("_v10_checksum", "")

            self.version_manager._log_change(
                VersionChangeLog(
                    timestamp=__import__("datetime").datetime.now().isoformat(),
                    operation="save",
                    from_version=meta.get("source_version", ""),
                    to_version=CURRENT_VERSION,
                    operator="system",
                    description=f"Save model V10.0 | features={len(self.feature_cols)} | "
                    f"checksum={checksum[:16] if checksum else 'N/A'}",
                    checksum_after=checksum,
                )
            )

            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_MODEL_SAVE,
                duration_ms,
                {
                    "file_size_kb": save_path.stat().st_size / 1024 if save_path.exists() else 0,
                    "feature_count": len(self.feature_cols),
                    "version": CURRENT_VERSION,
                    "checksum": (checksum or "")[:16],
                },
            )
            logger.info(
                f"[EnhancedPredictor V10] 模型已保存: {save_path} | "
                f"version={CURRENT_VERSION} | features={len(self.feature_cols)} | "
                f"checksum={checksum[:16] if checksum else 'N/A'}"
            )

        except PermissionError as e:
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_MODEL_SAVE,
                ModelSaveError(
                    f"Permission denied saving model: {e}", operation="save", original_error=e
                ),
                duration_ms,
            )
            raise ModelSaveError(
                f"Cannot save model (permission denied): {e}", operation="save", original_error=e
            )
        except OSError as e:
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_MODEL_SAVE,
                ModelSaveError(f"IO error saving model: {e}", operation="save", original_error=e),
                duration_ms,
            )
            raise ModelSaveError(
                f"Cannot save model (IO error): {e}", operation="save", original_error=e
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_MODEL_SAVE,
                ModelSaveError(
                    f"Unexpected error saving model: {e}", operation="save", original_error=e
                ),
                duration_ms,
            )
            logger.exception(f"[EnhancedPredictor] 保存模型异常: {e}")
            raise ModelSaveError(f"Failed to save model: {e}", operation="save", original_error=e)
        finally:
            try:
                if temp_path.exists():
                    temp_path.unlink()
            except OSError:
                logger.warning(f"[EnhancedPredictor] 临时模型文件清理失败: {temp_path}")

    def validate_candidate_model(self) -> dict[str, Any]:
        """在候选模型替换生产文件前执行结构与数值安全检查。"""
        checks = {
            "trained": bool(self.is_trained),
            "feature_columns": bool(self.feature_cols),
            "feature_dimension": int(self.trained_feature_dim or len(self.feature_cols)) > 0,
            "stacking": bool(self.stacking),
            "hmm": bool(self.hmm_models),
            "copula": self.copula_model is not None,
            "bsts": bool(self.bsts_models),
        }
        weights = (
            np.asarray(list(self.weights.values()), dtype=float) if self.weights else np.array([])
        )
        checks["weights"] = bool(
            len(weights) == 6
            and np.all(np.isfinite(weights))
            and np.all(weights >= 0)
            and float(weights.sum()) > 0
        )
        passed = all(checks.values())
        return {"passed": passed, "checks": checks}

    def load_models(self, validate_integrity: bool = True, auto_migrate: bool = True) -> bool:
        """加载模型 - V10.0 (含版本检测/自动迁移/完整性校验)

        Args:
            validate_integrity: 是否执行数据完整性校验
            auto_migrate: 是否自动将旧版格式迁移到V10.0

        Returns:
            是否加载成功
        """
        load_path = self.models_dir / MODEL_FILENAME
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_MODEL_LOAD, {"path": str(load_path)}
        )
        start_time = time.time()

        if not load_path.exists():
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_MODEL_LOAD,
                ModelLoadError(f"Model file not found: {load_path}", operation="load"),
                0,
            )
            logger.warning(f"[EnhancedPredictor V10] 模型文件不存在: {load_path}")
            return False

        try:
            with open(load_path, "rb") as f:
                # [N-01] 受限反序列化：阻断 __reduce__ 代码注入
                state = RestrictedUnpickler(f).load()

            detected_version = self.version_manager.detect_version(state)
            logger.info(f"[EnhancedPredictor V10] 检测到模型版本: {detected_version}")

            # 关键: 检查特征管道版本 - 旧模型可能基于泄漏数据训练
            saved_pipeline_version = 0
            # wrap_v10_format 将字段在state顶层, feature_pipeline_version 直接保存在顶层
            inner_state = state
            if isinstance(inner_state, dict):
                saved_pipeline_version = inner_state.get("feature_pipeline_version", 0)
            if saved_pipeline_version < FEATURE_PIPELINE_VERSION:
                logger.warning(
                    f"[EnhancedPredictor V10] 特征管道版本不兼容 "
                    f"(已保存={saved_pipeline_version}, 当前={FEATURE_PIPELINE_VERSION}). "
                    f"旧模型基于泄漏/过时特征训练, 已拒绝加载, 将强制重新训练."
                )
                structured_logger.log_operation_failure(
                    StructuredLogger.OPERATION_MODEL_LOAD,
                    ModelLoadError(
                        f"Incompatible feature pipeline version "
                        f"({saved_pipeline_version} < {FEATURE_PIPELINE_VERSION})",
                        operation="load",
                    ),
                    0,
                )
                return False

            if validate_integrity:
                integrity_result = self.version_manager.validate_model_integrity(load_path)
                if not integrity_result["valid"]:
                    logger.error(
                        f"[EnhancedPredictor V10] 完整性校验失败: {integrity_result['errors']}"
                    )
                    return False
                elif not integrity_result.get("checksum_match", True):
                    logger.error("[EnhancedPredictor V10] 校验和不匹配! 数据可能已损坏或被篡改")
                    return False
                for w in integrity_result.get("warnings", []):
                    logger.warning(f"[EnhancedPredictor V10] 校验警告: {w}")

            if detected_version != CURRENT_VERSION and auto_migrate:
                if detected_version in ("V9.0", "unknown"):
                    logger.info(
                        f"[EnhancedPredictor V10] 自动迁移: {detected_version} → {CURRENT_VERSION}"
                    )
                    state = self.version_manager.migrate_v9_to_v10(state)

                    should_resave = True
                    try:
                        migration_tmp = load_path.with_suffix(load_path.suffix + ".migrate.tmp")
                        with open(migration_tmp, "wb") as f:
                            pickle.dump(state, f)
                            f.flush()
                            os.fsync(f.fileno())
                        # 【2026-08-29 加固】os.replace 改 atomic_replace：自带 WinError 32 退避重试
                        from src.core.utils.atomic_io import atomic_replace

                        atomic_replace(migration_tmp, load_path)
                        logger.info("[EnhancedPredictor V10] 迁移后已保存为新格式")
                    except Exception as save_err:  # 边界统一捕获异常并记录（含异常对象）
                        try:
                            if "migration_tmp" in locals() and migration_tmp.exists():
                                migration_tmp.unlink()
                        except OSError as e:
                            logger.warning(f"[enhanced_predictor.py:L4273] 静默异常已留痕: {e!r}")
                        logger.warning(
                            f"[EnhancedPredictor V10] 迁移后保存失败(非致命): {save_err}"
                        )
                        should_resave = False

                    self.version_manager._log_change(
                        VersionChangeLog(
                            timestamp=__import__("datetime").datetime.now().isoformat(),
                            operation="load_migrate",
                            from_version=detected_version,
                            to_version=CURRENT_VERSION,
                            operator="system",
                            description=f"Auto-migrated on load from {detected_version}",
                            checksum_after=state.get("_v10_checksum", ""),
                        )
                    )

            self.stacking = state.get("stacking", {})
            self.hmm_models = state.get("hmm_models", {})
            self.copula_model = state.get("copula_model")
            self.bsts_models = state.get("bsts_models", {})

            self.mamba_predictor = state.get("mamba_predictor")
            self.itransformer_predictor = state.get("itransformer_predictor")
            self.bayesian_quantifier = state.get("bayesian_quantifier")

            # 【P0修复 2026-09-01】深度模型代码指纹比对：
            # pkl 中缺失或不一致 => 存量模型由缺陷代码训练(推理不确定 / 输入投影随机)，
            # 标记为 stale，下次训练强制重建（增量训练也不例外）。
            self._deep_model_code_version = (
                state.get("deep_model_code_version") if isinstance(state, dict) else None
            )
            if self.deep_models_stale and (
                self.mamba_predictor is not None or self.itransformer_predictor is not None
            ):
                logger.warning(
                    f"[EnhancedPredictor V10] 深度模型由旧版(缺陷)代码训练 "
                    f"(pkl={self._deep_model_code_version!r}, 当前={DEEP_MODEL_CODE_VERSION!r})；"
                    f"已标记 stale，下次训练将强制重建 mamba/itransformer，其余模型保持不变"
                )

            loaded_weights = state.get("weights")
            if loaded_weights and isinstance(loaded_weights, dict):
                # 【2026-09-20 T-2 修复】存量 pkl 可能带历史别名 bayesian / 未归一化，
                # 加载即归一到 6 模型融合契约，使存量 pkl 自愈、下一周期保存即干净。
                self.weights = self._coerce_contract_weights(loaded_weights)
                logger.debug(
                    f"[EnhancedPredictor V10] 已加载并归一至契约权重: {list(self.weights.keys())}"
                )
            else:
                self.weights = self.DEFAULT_WEIGHTS.copy()
                if loaded_weights:
                    logger.warning("[EnhancedPredictor V10] 加载的权重格式异常，使用默认值")

            self.is_trained = state.get("is_trained", False)
            self.feature_cols = state.get("feature_cols", [])
            self.trained_feature_dim = state.get("trained_feature_dim", 0)
            self.trained_period = state.get("trained_period", None)
            model_version = state.get("model_version", detected_version)

            # 【修复6】is_trained 检查移到从 state 加载 is_trained 之后，
            # 否则此处 self.is_trained 仍为 __init__ 默认值（False），警告永远不会触发
            v10_modules_present = (
                self.mamba_predictor is not None
                and self.itransformer_predictor is not None
                and self.bayesian_quantifier is not None
            )
            if self.is_trained and not v10_modules_present:
                logger.warning(
                    f"[EnhancedPredictor V10] 模型文件缺少V10模块 "
                    f"(mamba={self.mamba_predictor is not None}, "
                    f"itransformer={self.itransformer_predictor is not None}, "
                    f"bayesian={self.bayesian_quantifier is not None}), "
                    f"建议重新训练以获得完整V10功能"
                )

            if self.trained_feature_dim == 0 and len(self.feature_cols) > 0:
                logger.info(
                    f"[EnhancedPredictor V10] 加载模型({model_version}), 特征维度未记录, 使用特征列数: {len(self.feature_cols)}"
                )
                self.trained_feature_dim = len(self.feature_cols)

            restored_thompson = state.get("_thompson_weight_params")
            if isinstance(restored_thompson, dict) and restored_thompson:
                # 【C-15 迁移垫片 2026-09-07】旧 pkl 用 "bayesian" 键，更名后 self 用 "bsts"；
                # 旧键数据迁移到新键，避免升级首周期 Thompson 参数清零。
                if "bayesian" in restored_thompson and "bsts" in self._thompson_weight_params:
                    restored_thompson["bsts"] = restored_thompson.pop("bayesian")
                for key in self._thompson_weight_params:
                    if key in restored_thompson and isinstance(restored_thompson[key], dict):
                        self._thompson_weight_params[key].update(restored_thompson[key])

            restored_perf_history = state.get("_model_performance_history")
            if isinstance(restored_perf_history, dict) and restored_perf_history:
                if "bayesian" in restored_perf_history and "bsts" in self._model_performance_history:
                    restored_perf_history["bsts"] = restored_perf_history.pop("bayesian")
                for key in self._model_performance_history:
                    if key in restored_perf_history and isinstance(
                        restored_perf_history[key], list
                    ):
                        self._model_performance_history[key] = restored_perf_history[key][
                            -self._performance_window :
                        ]

            restored_penalties = state.get("_model_penalties")
            if isinstance(restored_penalties, dict):
                self._model_penalties = {
                    str(key): float(value)
                    for key, value in restored_penalties.items()
                    if isinstance(value, (int, float)) and 0.5 <= float(value) <= 1.0
                }

            meta = state.get("metadata", {})
            if meta and isinstance(meta, dict):
                logger.info(
                    f"[EnhancedPredictor V10] 模型元数据 | version={meta.get('version', '?')} | "
                    f"created={meta.get('created_at', '?')} | features={meta.get('feature_count', '?')} | "
                    f"samples={meta.get('training_samples', '?')} | "
                    f"checksum={meta.get('checksum', 'N/A')[:16]}"
                )

            logger.info(
                f"[EnhancedPredictor V10] 模型版本: {model_version}, 训练特征维度: {self.trained_feature_dim}"
            )

            _load_rl_modules()
            if _HAS_RL and ThompsonSamplingOptimizer is not None:
                self.thompson_sampler = ThompsonSamplingOptimizer(n_arms=len(POSITIONS))
                restored_position_ts = state.get("_position_thompson_state")
                if isinstance(restored_position_ts, dict):
                    successes = restored_position_ts.get("successes")
                    failures = restored_position_ts.get("failures")
                    if (
                        isinstance(successes, list)
                        and isinstance(failures, list)
                        and len(successes) == len(POSITIONS)
                        and len(failures) == len(POSITIONS)
                    ):
                        self.thompson_sampler.successes = np.asarray(successes, dtype=float)
                        self.thompson_sampler.failures = np.asarray(failures, dtype=float)
            else:
                self.thompson_sampler = None

            if _HAS_RL and ModelWeightRLOptimizer is not None:
                rl_cfg = self._mc.rl_config()
                # 【2026-08-21】load_models 恢复路径同样对齐 6 模型动作空间。
                self.rl_optimizer = ModelWeightRLOptimizer(
                    n_models=rl_cfg.get("n_models", 6), state_dim=rl_cfg.get("state_dim", 128)
                )
            else:
                self.rl_optimizer = None

            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_MODEL_LOAD,
                duration_ms,
                {
                    "positions_loaded": len(self.stacking),
                    "feature_count": len(self.feature_cols),
                    "is_trained": self.is_trained,
                    "version": model_version,
                    "migrated": detected_version != CURRENT_VERSION,
                },
            )
            logger.info(
                f"[EnhancedPredictor V10] 模型已加载: {load_path} (version={model_version})"
            )
            return True

        except pickle.UnpicklingError as e:
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_MODEL_LOAD,
                ModelLoadError(f"Corrupted model file: {e}", operation="load", original_error=e),
                duration_ms,
            )
            logger.error(f"[EnhancedPredictor] 模型文件损坏: {e}")
            return False
        except EOFError as e:
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_MODEL_LOAD,
                ModelLoadError(
                    f"Incomplete/truncated model file: {e}", operation="load", original_error=e
                ),
                duration_ms,
            )
            logger.error(f"[EnhancedPredictor] 模型文件不完整: {e}")
            return False
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_MODEL_LOAD,
                ModelLoadError(
                    f"Unexpected error loading model: {e}", operation="load", original_error=e
                ),
                duration_ms,
            )
            logger.exception(f"[EnhancedPredictor] 加载失败: {e}")
            return False

    def validate_model_integrity(self) -> dict[str, Any]:
        """校验当前模型文件的完整性和必要字段

        Returns:
            校验结果字典，包含 valid/version/errors/warnings/checksum_match/metadata
        """
        return self.version_manager.validate_model_integrity()

    def rollback_to_version(self, version: str) -> bool:
        """回滚到指定版本的最新备份

        Args:
            version: 目标版本号，如 "V10.0" 或 "V9.0"

        Returns:
            是否回滚成功
        """
        success = self.version_manager.rollback_to_version(version)
        if success:
            self.load_models(validate_integrity=False, auto_migrate=False)
            logger.info(f"[EnhancedPredictor V10] 已回滚到版本 {version} 并重新加载")
        return success

    def rollback_to_backup(self, backup_filename: str) -> bool:
        """回滚到指定的备份文件

        Args:
            backup_filename: 备份文件名，如 "backup_20260101_120000.pkl"

        Returns:
            是否回滚成功
        """
        success = self.version_manager.rollback_to_backup(backup_filename)
        if success:
            self.load_models(validate_integrity=False, auto_migrate=False)
            logger.info(f"[EnhancedPredictor V10] 已回滚到备份 {backup_filename} 并重新加载")
        return success

    def list_backups(self) -> list[dict[str, Any]]:
        """列出所有可用的模型备份

        Returns:
            备份信息列表，每项包含 filename/path/size_kb/created_time
        """
        return self.version_manager.list_backups()

    def get_version_history(self) -> list[dict[str, Any]]:
        """获取模型的版本变更历史记录

        Returns:
            变更日志列表（按时间倒序）
        """
        return self.version_manager.get_version_history()

    def get_model_info(self) -> dict[str, Any]:
        """获取当前加载模型的详细信息摘要

        Returns:
            模型信息字典：version/metadata/feature_dim/integrity/backups等
        """
        integrity = self.version_manager.validate_model_integrity()
        backups = self.version_manager.list_backups()
        history = self.version_manager.get_version_history()[:10]

        meta = integrity.get("metadata", {})
        return {
            "current_version": integrity.get("version", "unknown"),
            "is_trained": self.is_trained,
            "feature_count": len(self.feature_cols),
            "trained_feature_dim": self.trained_feature_dim,
            "positions_loaded": list(self.stacking.keys()),
            "integrity_valid": integrity.get("valid", False),
            "checksum_match": integrity.get("checksum_match", True),
            "metadata": (
                {
                    "created_at": meta.get("created_at"),
                    "feature_count": meta.get("feature_count"),
                    "training_samples": meta.get("training_samples"),
                    "model_params_hash": (meta.get("model_params_hash") or "")[:16],
                    "performance_metrics": meta.get("performance_metrics"),
                    "source_version": meta.get("source_version"),
                    "migration_notes": meta.get("migration_notes"),
                }
                if meta
                else None
            ),
            "backups_available": len(backups),
            "latest_backup": backups[-1] if backups else None,
            "recent_changes": history,
        }

    @classmethod
    def get_capabilities(cls, core_tools: dict | None = None) -> dict[str, Any]:
        """返回模型能力描述字典 (V10.0 格式)

        提供完整的模型能力清单，供文档生成和运行时决策使用。

        Args:
            core_tools: 已注册的核心工具映射（由 tools 侧传入）。
                本方法不再在 core 内 import ``src.tools``，以断开 core → tools 的
                静态依赖；不传时该段为空清单。

        Returns:
            能力描述字典，包含以下维度:
            - version: 模型版本号
            - prediction: 预测能力（位置/Top-K/不确定性/权重）
            - models: 子模型组件列表及状态
            - features: 特征工程相关能力
            - learning: 自学习与优化能力
            - reliability: 可靠性保障机制
            - tools: 已注册的工具接口列表
        """
        core_tools = core_tools or {}

        return {
            "version": "V10.0",
            "class_name": "EnhancedPL5Predictor",
            "prediction": {
                "positions": POSITIONS.copy(),
                "top_k_range": [1, 10],
                "default_top_k": 8,
                "supports_uncertainty": True,
                "uncertainty_method": "entropy_normalization",
                "weight_adaptation": {
                    "rl_optimizer": "Actor-Critic with Thompson Sampling",
                    "history_based": "EMA dynamic weights",
                    "bsts": "Beta posterior with multi-level CI",
                    "confidence_levels": ["95%", "80%", "50%"],
                },
                "output_format": {
                    "per_position": ["top_k", "probabilities", "uncertainty", "weights_used"],
                    "fallback": "uniform_distribution",
                },
            },
            "models": {
                "stacking": {
                    "type": "StackingEnsemble V2",
                    "base_learners": [
                        "RandomForest",
                        "GradientBoosting",
                        "ExtraTrees",
                        "AdaBoost",
                        "LightGBM (optional)",
                        "XGBoost (optional)",
                    ],
                    "meta_learner": "LogisticRegression / SGD ElasticNet (auto-select)",
                    "cv_folds": 5,
                    "enhanced_meta_features": True,
                },
                "hmm": {
                    "type": "HiddenMarkovModel",
                    "states": "auto-select (default=4)",
                    "mixtures": 2,
                },
                "copula": {
                    "type": "MultivariateCopula",
                    "copula_types": ["gaussian"],
                    "purpose": "joint_probability_adjustment",
                },
                "bsts": {
                    "type": "BayesianStructuralTimeSeries",
                    "components": ["trend", "seasonality", "outlier_detection"],
                },
                "rl": {
                    "type": "ModelWeightRLOptimizer (Actor-Critic)",
                    "state_dim": 128,
                    "reward_function": "enhanced_v3_multi_dimensional",
                },
                "thompson_sampling": {
                    "type": "ThompsonSamplingOptimizer",
                    "arms": len(POSITIONS),
                    "posterior": "Beta(alpha, beta)",
                },
            },
            "features": {
                "engineer_version": "FeatureEngineerV10",
                "feature_groups": [
                    "volatility_range",
                    "markov",
                    "fourier",
                    "extreme",
                    "pattern",
                    "momentum",
                    "entropy",
                    "chaos",
                    "cross_correlation",
                    "garch",
                    "granger",
                    "time_series",
                    "statistical",
                    "nonlinear",
                    "pattern_recognition",
                    "deep_learning",
                ],
                "selection_methods": ["random_forest", "mutual_info", "rfe", "chi2"],
                "scaling_methods": ["standard", "minmax", "robust", "none"],
                "drift_detection": {"psi_threshold": 0.2, "ks_threshold": 0.05},
                "cache": "LRU hash-based",
            },
            "learning": {
                "self_learning_version": "V10.0",
                "retrain_trigger": ["mann_kendall_trend", "dynamic_threshold", "urgent_alert"],
                "suggestion_types": [
                    "parameter_adjustment",
                    "model_retraining",
                    "data_quality",
                    "strategy_change",
                ],
                "priority_levels": ["urgent", "important", "regular"],
                "effect_estimation": "confidence_interval_with_historical_feedback",
                "feedback_loop": "record_suggestion_outcome -> update_effect_model",
            },
            "reliability": {
                "model_versioning": "V10.0 format with checksum and metadata",
                "integrity_check": "SHA256 checksum validation",
                "auto_backup": "before_save",
                "auto_migration": "V9.0/V10.0 -> V10.0 on load",
                "error_recovery": "fallback_to_cache / fallback_to_uniform",
                "structured_logging": "StructuredLogger with operation tracking",
            },
            "tools": {
                "core_tools_registered": list(core_tools.keys()),
                "tool_count": len(core_tools),
                "as_tool_available": True,
            },
        }
