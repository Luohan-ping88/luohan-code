"""回归测试：锁定「全面审计修复优化」中修复的 4 个阻断性 Bug。

对应修复（2026-07 全面修复优化）：
  #1 auto_scheduler_v8 顶层 try/except 引用了尚未定义的 logger -> 改用 logging.getLogger
  #2 enhanced_predictor.fit_position_models 心跳日志引用了未赋值的 _pos_start -> 循环前提前赋值
  #3 performance.AsyncTaskQueue._execute_task 使用 asyncio.iscoroutinefunction 但缺模块级 import asyncio
  #4 application_tools.ComparisonTool._significance_test 以 self._approx_normal_cdf 调用静态方法 -> 改用类名

任何一处被改回旧写法，对应测试将直接抛 NameError/AttributeError 而失败。
"""

import asyncio
import importlib
import sys

import numpy as np
import pandas as pd


def test_significance_test_no_self_reference():
    """#4: _significance_test 是静态方法，必须以类名调用 _approx_normal_cdf。"""
    from src.tools.application_tools import ComparisonTool

    acc_a = [0.82, 0.79, 0.85, 0.81, 0.83]
    acc_b = [0.70, 0.72, 0.69, 0.71, 0.73]
    res = ComparisonTool._significance_test(acc_a, acc_b)

    assert res["test"] == "paired_t_approximation"
    assert isinstance(res["p_value"], float)
    assert 0.0 <= res["p_value"] <= 1.0


def test_auto_scheduler_compat_failure_safe():
    """#1: 强制 sklearn_compat 导入失败，重跑顶层 try/except 必须不抛 NameError。"""

    class _FailFinder(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path, target=None):
            if fullname == "src.core.utils.sklearn_compat":
                raise ImportError("forced failure for regression test")

    saved = sys.modules.pop("src.core.utils.sklearn_compat", None)
    sys.meta_path.insert(0, _FailFinder())
    try:
        import src.app.auto_scheduler_v8 as mod

        importlib.reload(mod)  # 重新执行顶层 try/except（已强制失败）
    finally:
        sys.meta_path.pop(0)
        if saved is not None:
            sys.modules["src.core.utils.sklearn_compat"] = saved
    assert mod is not None


def test_performance_asyncio_module_level():
    """#3: _execute_task 第 983 行依赖模块级 asyncio；缺失则 NameError。"""
    import src.ai.performance as perf

    assert hasattr(perf, "asyncio"), "模块级 'import asyncio' 缺失，_execute_task 会 NameError"

    q = perf.AsyncTaskQueue()
    asyncio.run(q.init())  # init() 内部有本地 import asyncio，正常

    async def _coro():
        return 1

    asyncio.run(q._execute_task(_coro))  # 触发 asyncio.iscoroutinefunction(task)（第 983 行）


def test_enhanced_predictor_fit_position_models_pos_start(monkeypatch):
    """#2: fit_position_models 心跳日志依赖循环前赋值的 _pos_start。"""
    from sklearn.ensemble import RandomForestClassifier

    from src.core.models.enhanced_predictor import StackingEnsemble

    # 用单一轻量基模型，使回归测试快速且确定性；同时关闭增强元特征，避免无关的 3D 形状路径
    def _fake_get_model_configs(cls, config):
        return {
            "rf": {
                "class": RandomForestClassifier,
                "params": {"n_estimators": 10, "max_depth": 3, "random_state": 0},
            }
        }

    monkeypatch.setattr(
        StackingEnsemble, "_get_model_configs", classmethod(_fake_get_model_configs)
    )

    rng = np.random.default_rng(0)
    n = 100
    cols = [f"f{i}" for i in range(8)]
    data = pd.DataFrame(rng.integers(0, 10, size=(n, 8)), columns=cols).astype(float)
    for p in ["wan", "qian", "bai", "shi", "ge"]:
        data[p] = rng.integers(0, 10, size=n)

    pred = StackingEnsemble(meta_config={"enable_meta_features": False})
    result = pred.fit_position_models(data, cols)

    assert result is not None
    assert len(pred.position_models) == 5
