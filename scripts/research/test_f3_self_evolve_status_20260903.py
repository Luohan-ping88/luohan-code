"""
F-3 回归测试（隔离，零写盘）：验证 run_self_evolution 在数据/特征不可用时
不再伪装 SUCCESS_WITH_WARNING，而是如实返回 FAILED。

用法：
  python scripts/research/test_f3_self_evolve_status_20260903.py
"""
import sys
from pathlib import Path

# 把项目根加入 sys.path
ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import importlib  # noqa: E402

integration = importlib.import_module("src.core.adaptive.integration")


def test_feature_unavailable_reports_failed(monkeypatch):
    # 模拟数据/特征不可用：load_model_and_data 返回 feature_cols=[]
    def fake_load(*a, **k):
        return (None, None, [], None)

    monkeypatch.setattr(integration, "load_model_and_data", fake_load)
    result = integration.run_self_evolution()
    assert result["status"] == "FAILED", f"期望 FAILED, 实际 {result['status']!r}"
    assert "SUCCESS_WITH_WARNING" not in result["status"]
    print(f"[PASS] 数据/特征不可用 -> status={result['status']!r} warning={result.get('warning')!r}")


def test_no_silent_warning_on_failure(monkeypatch):
    """确保不再出现'伪装成功'的 SUCCESS_WITH_WARNING（核心回归点）。"""
    def fake_load(*a, **k):
        return (None, None, [], None)

    monkeypatch.setattr(integration, "load_model_and_data", fake_load)
    result = integration.run_self_evolution()
    assert result.get("status") != "SUCCESS_WITH_WARNING"
    print("[PASS] 不再返回 SUCCESS_WITH_WARNING（杜绝静默空转伪装成功）")


if __name__ == "__main__":
    # 用一个最小 monkeypatch 替身（不依赖 pytest）
    class Mp:
        def setattr(self, obj, name, val):
            self._orig = (obj, name, getattr(obj, name))
            setattr(obj, name, val)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            obj, name, val = self._orig
            setattr(obj, name, val)

    print("== F-3 回归测试 ==")
    with Mp() as mp:
        test_feature_unavailable_reports_failed(mp)
    with Mp() as mp:
        test_no_silent_warning_on_failure(mp)
    print("ALL PASSED")
