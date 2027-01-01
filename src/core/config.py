"""
核心配置 - 统一配置入口（V10.0 + ModelConfig）
兼容 from core.config import BASE_DIR, setup_logging, LOGS_DIR, DATA_DIR ...
新增: ModelConfig 类 - 从YAML加载、嵌套键访问、环境变量覆盖
"""

import logging
import math
import os
import re
from pathlib import Path
from typing import Any

# 【2026-09-24 O-9 批次A】模块级日志器：except 块禁止 print（客户硬约束）
_LOGGER = logging.getLogger("PL5.src.core.config")

try:
    import yaml

    _HAS_YAML = True
except ImportError:
    _HAS_YAML = False

# ── 目录定义 ──────────────────────────────────────────────────
ROOT_DIR = Path(__file__).parent.parent.parent

BASE_DIR = ROOT_DIR

DATA_DIR = ROOT_DIR / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PROCESSED_DATA_DIR = DATA_DIR / "processed"

RESULTS_DIR = ROOT_DIR / "results"

MODELS_DIR = ROOT_DIR / "models"

LOGS_DIR = ROOT_DIR / "logs"

CONFIG_DIR = ROOT_DIR / "config"

# 【C-22 修复 2026-09-07】原在模块加载时无条件 mkdir 全部目录 = 导入副作用：
# 在只读文件系统/权限不足时会抛异常，且破坏测试可隔离性。改为显式 init_dirs()，
# 由应用入口(main.py)在启动时调用；创建失败仅告警不抛异常。
_DIRS = [
    DATA_DIR,
    RAW_DATA_DIR,
    PROCESSED_DATA_DIR,
    RESULTS_DIR,
    MODELS_DIR,
    LOGS_DIR,
    CONFIG_DIR,
]


def init_dirs() -> None:
    """显式创建核心目录（仅应用启动时调用，非模块导入副作用）。"""
    for _d in _DIRS:
        try:
            _d.mkdir(parents=True, exist_ok=True)
        except OSError as _e:
            logging.getLogger("PL5.src.core.config").warning(f"[config] 目录创建失败(忽略): {_d} -> {_e}")

# ── 数据源配置 ────────────────────────────────────────────────
# 【C-23 修复 2026-09-07】数据源由明文 HTTP 改为 HTTPS，降低 MITM 篡改风险。
# 注：若 17500.cn 实际不支持 HTTPS，采集层应回退 HTTP 并对内容做校验(MD5/格式)，见 collector 实现。
DATA_SOURCES: dict[str, str] = {
    "lecai": "https://data.17500.cn/pl5_asc.txt",
    "local": str(RAW_DATA_DIR / "pl5_history.txt"),
}

# ── PL5 业务配置 ──────────────────────────────────────────────
PL5_CONFIG: dict[str, Any] = {
    "positions": ["wan", "qian", "bai", "shi", "ge"],
    "history_length": 1000,
    "feature_window": 30,
    "prediction_window": 5,
}

# ── 模型配置（旧版兼容） ─────────────────────────────────────
MODEL_CONFIG: dict[str, Any] = {
    "hmm": {"n_states": 4, "n_iter": 100},
    "copula": {"family": "gaussian"},
    "bsts": {"n_iter": 1000, "burn": 100},
    "evm": {"threshold": 9.0},
}

# ── 训练配置 ──────────────────────────────────────────────────
TRAINING_CONFIG: dict[str, Any] = {
    "test_size": 0.2,
    "random_state": 42,
    "n_splits": 5,
}


# ── 日志工具 ──────────────────────────────────────────────────
def setup_logging(name: str | None = None, level: int = logging.INFO) -> logging.Logger:  # 需人工确认（隐式 Optional）
    """
    [已废弃] 请使用 src.core.utils.logger.get_logger()。
    此处保留仅为兼容旧代码，将重定向到统一日志器。
    """
    from src.core.utils.logger import get_logger as _new_get_logger

    return _new_get_logger(name or "main")


# ================================================================
# ModelConfig - 统一配置管理类 V1.0
# ================================================================

_DEFAULT_CONFIG_PATH = CONFIG_DIR / "model_config.yaml"


class ConfigValidationError(Exception):
    pass


class ModelConfig:
    """统一模型配置管理器

    功能:
    - 从YAML文件加载配置
    - 支持嵌套键访问 (config.get("stacking.base_config.n_estimators"))
    - 类型安全的配置访问接口
    - 默认值处理和配置验证
    - 环境变量覆盖支持 (PL5_STACKING__BASE_CONFIG__N_ESTIMATORS=200)
    - 配置变更监听和回调
    """

    def __init__(self, config_path: str | Path | None = None):
        self._config_path = Path(config_path) if config_path else _DEFAULT_CONFIG_PATH
        self._data: dict[str, Any] = {}
        self._env_prefix = "PL5_"
        self._callbacks: list[callable] = []
        self._loaded = False

        if self._config_path.exists():
            self.load()
        else:
            logger = logging.getLogger("PL5.src.core.config")
            logger.warning(f"[ModelConfig] 配置文件不存在: {self._config_path}, 使用内置默认值")
            self._data = self._get_builtin_defaults()
            self._loaded = True

    @staticmethod
    def _get_builtin_defaults() -> dict[str, Any]:
        return {
            "stacking": {
                "base_config": {
                    "n_estimators": 100,
                    "max_depth": 12,
                    "random_state": 42,
                    "n_jobs": -1,
                    "learning_rate": 0.1,
                },
                "meta_config": {
                    "type": "logistic",
                    "C": 1.0,
                    "max_iter": 500,
                    "l1_ratio": 0.5,
                    "alpha": 0.0001,
                    "cv_folds": 5,
                    # 2026-11-24 对齐生产 model_config.yaml：i.i.d. 保守取向，默认关闭。
                    "auto_select": False,
                    "enable_meta_features": False,
                },
                "model_weights": {
                    "stacking": 0.40,
                    "hmm": 0.15,
                    "copula": 0.25,
                    "bsts": 0.20,
                    "mamba": 0.0,
                    "itransformer": 0.0,
                },
            },
            "hmm": {
                "n_states": 4,
                "n_mixtures": 2,
                "auto_select": False,
                "criterion": "bic",
                "max_states": 8,
                "min_states": 2,
                "max_iterations": 50,
                "convergence_tol": 1e-6,
            },
            "copula": {"type": "gaussian", "regularization": 1e-6, "auto_select": False},
            "bsts": {
                "trend_window": 20,
                "seasonality_period": None,
                "outlier_threshold": 2.5,
                "n_posterior_samples": 1000,
                "confidence_level": 0.95,
                "candidate_windows": [10, 15, 20, 30, 50],
                "retrain_threshold": 0.3,
                "max_history_length": 500,
                "learning_rate": 0.3,
            },
            "feature_engineering": {
                "feature_groups": {},
                "cache": {"max_size": 10},
                "scaler": {"method": "standard", "robust_quantile_range": [25.0, 75.0]},
                "drift_detection": {"psi_threshold": 0.2, "ks_threshold": 0.05},
                "selection": {"select_top": 100, "method": "rfe"},
                "parallel": {"enable": True},
            },
            "self_learning": {
                "window": 10,
                "retrain_threshold": 0.02,
                "min_history": 3,
                "volatility_factor": 3.0,
                "warning_accuracy": 0.77,
                "urgent_accuracy": 0.74,
                "max_history_records": 200,
                "max_suggestion_records": 500,
                "comprehensive_score_weights": {
                    "accuracy": 0.40,
                    "hit_rate": 0.20,
                    "confidence": 0.20,
                    "stability": 0.20,
                },
            },
            "rl_optimizer": {
                "state_dim": 128,
                "action_dim": 6,
                "actor_lr": 0.001,
                "critic_lr": 0.005,
                "gamma": 0.95,
                "epsilon": 1.0,
                "epsilon_decay": 0.995,
                "epsilon_min": 0.01,
                "batch_size": 32,
                "memory_capacity": 10000,
                "n_models": 6,
                "performance_window": 30,
                "thompson_sampling": {"initial_alpha": 2.0, "initial_beta": 3.0, "n_arms": 5},
            },
            "prediction": {
                "top_k": 8,
                "use_rl": True,
                "use_uncertainty": True,
                "parallel_training": True,
                "prediction_cache_size": 200,
            },
            "training": {
                "test_size": 0.2,
                "random_state": 42,
                "n_splits": 5,
                "incremental_window": 120,
            },
            "adaptive_learning": {
                "enabled": True,
                "per_round_enabled": True,
                "auto_apply": False,
                "base_lr": 0.1,
                "schedule_type": "warmup_cosine",
                "min_lr": 0.0001,
                "warmup_ratio": 0.15,
                "restart_count": 1,
                "exploration_rate": 0.2,
            },
            "super_learning": {
                "enabled": True,
                "auto_apply": False,
                "min_samples": 10,
                "cooldown_cycles": 2,
                "max_parameter_change": 0.2,
                "max_strategy_concentration": 0.8,
            },
            "drift_detection": {
                "psi_threshold_mild": 0.1,
                "psi_threshold_severe": 0.25,
                "ks_threshold": 0.05,
                "n_bins": 10,
            },
            "strategy_adaptation": {
                "enabled": True,
                "epsilon": 0.15,
                "temperature": 0.05,
                "known_strategies": ["rfe", "auto", "ensemble", "thompson", "conservative"],
                # 【2027-01-01】和尾策略：默认关闭，客户策略启用后接入训练/推理并闭环回封。
                "sum_tail": {"enabled": False, "min_periods": 60, "windows": [30, 150, 500]},
            },
            "interpreter": {
                "enabled": True,
                "sample_size": 400,
                "n_repeats": 4,
                "top_k": 8,
                "enable_permutation": True,
            },
        }

    def load(self, config_path: str | Path | None = None) -> "ModelConfig":
        path = Path(config_path) if config_path else self._config_path
        if not path.exists():
            raise FileNotFoundError(f"配置文件不存在: {path}")

        if _HAS_YAML:
            with open(path, "r", encoding="utf-8") as f:
                raw_data = yaml.safe_load(f) or {}
        else:
            import json

            with open(path, "r", encoding="utf-8") as f:
                raw_data = json.load(f) if path.suffix == ".json" else {}

        if not isinstance(raw_data, dict):
            logging.getLogger("PL5.src.core.config").warning(
                "[ModelConfig] 配置根节点必须是对象，已回退内置默认值: %s",
                type(raw_data).__name__,
            )
            raw_data = self._get_builtin_defaults()

        self._data = raw_data
        self._apply_env_overrides()
        self._validate()
        self._loaded = True
        logger = logging.getLogger("PL5.src.core.config")
        logger.info(f"[ModelConfig] 配置已加载: {path}")
        return self

    def reload(self) -> "ModelConfig":
        return self.load()

    def save(self, path: str | Path | None = None) -> "ModelConfig":
        target = Path(path) if path else self._config_path
        target.parent.mkdir(parents=True, exist_ok=True)

        if _HAS_YAML:
            with open(target, "w", encoding="utf-8") as f:
                yaml.dump(
                    self._data, f, default_flow_style=False, allow_unicode=True, sort_keys=False
                )
        else:
            import json

            with open(target, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, ensure_ascii=False)

        logger = logging.getLogger("PL5.src.core.config")
        logger.info(f"[ModelConfig] 配置已保存: {target}")
        return self

    def get(self, key: str, default: Any = None) -> Any:
        keys = key.split(".")
        value = self._data
        for k in keys:
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                return default
        return value

    def get_int(self, key: str, default: int = 0) -> int:
        val = self.get(key, default)
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        val = self.get(key, default)
        try:
            return float(val)
        except (TypeError, ValueError):
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        val = self.get(key, default)
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.lower() in ("true", "1", "yes", "on")
        return bool(val)

    def get_list(self, key: str, default: list | None = None) -> list:
        val = self.get(key)
        if val is None:
            return default or []
        if isinstance(val, list):
            return val
        return [val]

    def get_dict(self, key: str, default: dict | None = None) -> dict:
        val = self.get(key)
        if val is None:
            return default or {}
        if isinstance(val, dict):
            return val
        return {}

    def set(self, key: str, value: Any) -> "ModelConfig":
        keys = key.split(".")
        target = self._data
        for k in keys[:-1]:
            if k not in target or not isinstance(target[k], dict):
                target[k] = {}
            target = target[k]
        target[keys[-1]] = value
        self._notify_change(key, value)
        return self

    def __getitem__(self, key: str) -> Any:
        val = self.get(key)
        if val is None:
            raise KeyError(f"配置键不存在: '{key}'")
        return val

    def __contains__(self, key: str) -> bool:
        return self.get(key) is not None

    def keys(self, prefix: str = "") -> list[str]:
        if not prefix:
            return list(self._data.keys())
        node = self._data
        for part in prefix.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return []
        return list(node.keys()) if isinstance(node, dict) else []

    def section(self, name: str) -> dict[str, Any]:
        return self.get_dict(name)

    def _apply_env_overrides(self):
        for key in os.environ:
            if not key.startswith(self._env_prefix):
                continue
            env_key = key[len(self._env_prefix) :].lower()
            config_parts = env_key.split("__")
            value = os.environ[key]

            target = self._data
            valid = True
            for part in config_parts[:-1]:
                if isinstance(target, dict):
                    target = target.setdefault(part, {})
                else:
                    valid = False
                    break

            if valid and isinstance(target, dict):
                last_part = config_parts[-1]
                parsed_value = self._parse_env_value(value)
                target[last_part] = parsed_value
                logger = logging.getLogger("PL5.src.core.config")
                logger.debug(
                    f"[ModelConfig] 环境变量覆盖: {key} => {'.'.join(config_parts)} = {parsed_value}"
                )

    @staticmethod
    def _parse_env_value(value: str) -> Any:
        if value.lower() in ("true", "yes", "on"):
            return True
        if value.lower() in ("false", "no", "off"):
            return False
        # 【S-06 副作用修复】.env 含授权码/邮箱等非数值键，若直接走 int()/float()
        # 异常路径会每次启动刷 6+ 条留痕噪音；先正则预判，仅数值形态才转换
        #（返回值语义与原实现完全一致；异常分支保留作防御性兜底）。
        if re.fullmatch(r"[+-]?\d+", value):
            try:
                return int(value)
            except ValueError as e:
                # 被上方 re.fullmatch 预判遮蔽（实际不可达），保留作防御性兜底；
                # 【2026-09-24 O-9 批次A】仅把 print 换成模块级 _LOGGER（控制流零变更）。
                _LOGGER.warning("[config] int 转换兜底分支触发 (value=%r): %r", value, e)
        if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?", value):
            try:
                return float(value)
            except ValueError as e:
                # 同上：被 re.fullmatch 预判遮蔽的防御性兜底分支。
                _LOGGER.warning("[config] float 转换兜底分支触发 (value=%r): %r", value, e)
        return value

    def _validate(self):
        defaults = self._get_builtin_defaults()
        validations = {
            "stacking.base_config.n_estimators": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 10000,
            "stacking.base_config.max_depth": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 100,
            "stacking.base_config.learning_rate": lambda v: self._valid_float(v, 0.0, 1.0),
            "stacking.meta_config.cv_folds": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 2 <= v <= 20,
            "stacking.meta_config.max_iter": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 100000,
            "hmm.n_states": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 100,
            "hmm.n_mixtures": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 50,
            "hmm.max_iterations": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 100000,
            "hmm.convergence_tol": lambda v: self._valid_float(v, 0.0, 1.0),
            "bsts.trend_window": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 100000,
            "bsts.n_posterior_samples": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 100000,
            "bsts.confidence_level": lambda v: self._valid_float(v, 0.0, 1.0, inclusive_min=False),
            "rl_optimizer.state_dim": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 100000,
            "rl_optimizer.batch_size": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 10000,
            "rl_optimizer.memory_capacity": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 1000000,
            "rl_optimizer.actor_lr": lambda v: self._valid_float(v, 0.0, 1.0),
            "rl_optimizer.critic_lr": lambda v: self._valid_float(v, 0.0, 1.0),
            "prediction.top_k": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 1 <= v <= 1000,
            "prediction.prediction_cache_size": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 0 <= v <= 1000000,
            "training.test_size": lambda v: self._valid_float(
                v, 0.0, 1.0, inclusive_min=False, inclusive_max=False
            ),
            "training.n_splits": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 2 <= v <= 20,
            "training.incremental_window": lambda v: isinstance(v, int)
            and not isinstance(v, bool)
            and 20 <= v <= 10000,
        }

        errors = []
        for key, check_fn in validations.items():
            val = self.get(key)
            if val is None:
                continue
            try:
                valid = check_fn(val)
            except (TypeError, ValueError):
                valid = False
            if not valid:
                fallback = self._nested_value(defaults, key)
                if fallback is not None:
                    self.set(key, fallback)
                errors.append(f"{key}={val} 验证失败，已回退默认值")

        if errors:
            logging.getLogger("PL5.src.core.config").warning(f"[ModelConfig] 配置验证警告: {errors}")

    @staticmethod
    def _valid_float(
        value: Any,
        minimum: float,
        maximum: float,
        inclusive_min: bool = True,
        inclusive_max: bool = True,
    ) -> bool:
        if isinstance(value, bool):
            return False
        try:
            number = float(value)
        except (TypeError, ValueError):
            return False
        return (
            math.isfinite(number)
            and (number >= minimum if inclusive_min else number > minimum)
            and (number <= maximum if inclusive_max else number < maximum)
        )

    @staticmethod
    def _nested_value(data: dict[str, Any], key: str) -> Any:
        value: Any = data
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    def on_change(self, callback: callable) -> "ModelConfig":
        self._callbacks.append(callback)
        return self

    def _notify_change(self, key: str, value: Any):
        for cb in self._callbacks:
            try:
                cb(key, value)
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                # 【2026-09-24 O-9 批次A】控制流零变更：继续通知下一个回调（fail-open）。
                # 留痕原因：回调执行失败 = 对应配置可能未生效，且此前完全无痕。
                _LOGGER.error(
                    "[config] 配置变更回调执行失败 (key=%s): %r —— "
                    "该回调对应的配置可能未生效",
                    key, e, exc_info=True,
                )

    @property
    def config_path(self) -> Path:
        return self._config_path

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def raw(self) -> dict[str, Any]:
        return self._data.copy()

    def stacking_base_config(self) -> dict[str, Any]:
        return self.get_dict(
            "stacking.base_config",
            {
                "n_estimators": 100,
                "max_depth": 12,
                "random_state": 42,
                "n_jobs": -1,
                "learning_rate": 0.1,
            },
        )

    def stacking_meta_config(self) -> dict[str, Any]:
        return self.get_dict(
            "stacking.meta_config",
            {
                "type": "logistic",
                "C": 1.0,
                "max_iter": 500,
                "l1_ratio": 0.5,
                "alpha": 0.0001,
                "cv_folds": 5,
                # 2026-11-24 对齐生产 model_config.yaml：i.i.d. 保守取向，默认关闭。
                "auto_select": False,
                "enable_meta_features": False,
            },
        )

    def model_weights(self) -> dict[str, float]:
        return self.get_dict(
            "stacking.model_weights",
            {"stacking": 0.40, "hmm": 0.15, "copula": 0.25, "bsts": 0.20},
        )

    def hmm_config(self) -> dict[str, Any]:
        return self.get_dict(
            "hmm", {"n_states": 4, "n_mixtures": 2, "auto_select": False, "criterion": "bic"}
        )

    def copula_config(self) -> dict[str, Any]:
        return self.get_dict(
            "copula", {"type": "gaussian", "regularization": 1e-6, "auto_select": False}
        )

    def bsts_config(self) -> dict[str, Any]:
        return self.get_dict(
            "bsts",
            {
                "trend_window": 20,
                "seasonality_period": None,
                "outlier_threshold": 2.5,
                "n_posterior_samples": 1000,
                "confidence_level": 0.95,
            },
        )

    def feature_config(self) -> dict[str, Any]:
        return self.get_dict("feature_engineering", {})

    def self_learning_config(self) -> dict[str, Any]:
        return self.get_dict(
            "self_learning",
            {
                "window": 10,
                "retrain_threshold": 0.02,
                "min_history": 3,
                "volatility_factor": 3.0,
                "warning_accuracy": 0.77,
                "urgent_accuracy": 0.74,
            },
        )

    def rl_config(self) -> dict[str, Any]:
        return self.get_dict(
            "rl_optimizer",
            {
                "state_dim": 128,
                "actor_lr": 0.001,
                "critic_lr": 0.005,
                "gamma": 0.95,
                "batch_size": 32,
                "memory_capacity": 10000,
                "n_models": 6,
            },
        )

    def prediction_config(self) -> dict[str, Any]:
        return self.get_dict(
            "prediction",
            {"top_k": 8, "use_rl": True, "use_uncertainty": True, "parallel_training": True},
        )

    def summary(self) -> dict[str, Any]:
        return {
            "config_path": str(self._config_path),
            "is_loaded": self._loaded,
            "top_level_keys": list(self._data.keys()),
            "stacking_n_estimators": self.get_int("stacking.base_config.n_estimators"),
            "stacking_max_depth": self.get_int("stacking.base_config.max_depth"),
            "hmm_n_states": self.get_int("hmm.n_states"),
            "hmm_criterion": self.get("hmm.criterion"),
            "copula_type": self.get("copula.type"),
            "bsts_trend_window": self.get_int("bsts.trend_window"),
            "rl_state_dim": self.get_int("rl_optimizer.state_dim"),
            "rl_actor_lr": self.get_float("rl_optimizer.actor_lr"),
            "self_learning_window": self.get_int("self_learning.window"),
            "prediction_top_k": self.get_int("prediction.top_k"),
        }

    def __repr__(self) -> str:
        status = "已加载" if self._loaded else "未加载"
        return (
            f"<ModelConfig path={self._config_path} status={status} keys={list(self._data.keys())}>"
        )


_global_model_config: ModelConfig | None = None


def get_model_config(config_path: str | Path | None = None) -> ModelConfig:
    global _global_model_config
    if _global_model_config is None:
        _global_model_config = ModelConfig(config_path)
    return _global_model_config


def reset_model_config():
    global _global_model_config
    _global_model_config = None
