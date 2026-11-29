"""受限制 pickle 反序列化（防 RCE）。

从 src/core/models/enhanced_predictor.py 抽离为独立无依赖模块，供全项目复用：
所有 pickle.load 必须经 RestrictedUnpickler / safe_pickle_load 加载，禁止裸 pickle.load。

白名单策略：仅放行安全模块前缀（numpy/scipy/sklearn/lightgbm/xgboost/hmmlearn/
pandas/src.core.models/src.core.rl）与少量 Python 内建基础类型；其余一律拒绝。
"""
from __future__ import annotations

import pickle  # nosec B403 -- 内部受控 pkl 持久化(不可信源走 safe_pickle 受限反序列化)

# 授权模块前缀（其下的类允许反序列化）
_ALLOWED_UNPICKLE_PREFIXES = (
    "numpy",          # ndarray / dtype / 标量等
    "scipy",          # sparse / stats 等
    "sklearn",        # 全部 sklearn 模型与工具类
    "collections",    # defaultdict / OrderedDict / Counter 等安全容器
    "lightgbm",       # LGBMClassifier
    "xgboost",        # XGBClassifier
    "hmmlearn",       # HMM/Copula 依赖
    "pandas",         # 极少数场景下序列化的 pandas 对象
    "src.core.models",  # 本项目自有模型类
    "src.core.rl",      # RL 模块
)


class RestrictedUnpickler(pickle.Unpickler):
    """受限制的 Unpickler：仅放行白名单模块前缀下的类，阻断任意代码执行。"""

    def find_class(self, module: str, name: str):
        if any(module == p or module.startswith(p + ".") for p in _ALLOWED_UNPICKLE_PREFIXES):
            return super().find_class(module, name)
        # Python 内建基础类型（pickle 协议底层依赖），拒绝可经 __reduce__ 执行命令的危险项
        if module == "builtins" and name in (
            "object", "list", "dict", "tuple", "set", "frozenset",
            "int", "float", "complex", "str", "bytes", "bytearray",
            "bool", "NoneType", "type", "Exception", "ValueError",
            "KeyError", "AttributeError", "RuntimeError", "TypeError",
        ):
            return super().find_class(module, name)
        raise pickle.UnpicklingError(
            f"[SECURITY] 拒绝反序列化未授权类 {module}.{name}：疑似被篡改的文件"
        )


def safe_pickle_load(path):
    """替代 pickle.load：受限 Unpickler 加载，防止任意代码执行。"""
    with open(path, "rb") as f:
        return RestrictedUnpickler(f).load()
