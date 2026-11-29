"""O-49 回归锁：daily_check.generate_report 不得因字符串型 finding 崩溃。

背景（2026-10-08 复检发现）：
    部分后加的检查项（Self-Learn Health / 过程监控 / 决策台账）把多行文本块
    直接 append 进 CheckResult.findings；generate_report 与 main 汇总统一按
    Finding 取 .severity/.description →
    ``AttributeError: 'str' object has no attribute 'severity'``
    → P3 深度代码体检报告整份生成失败（审计 P3 阶段只留 traceback 无报告）。

修复：在 CheckResult.__init__ 用 _coerce_findings() 归一（Finding 透传，
非 Finding 按 P3/Info 包装）。本锁固定该行为：
    - 混合 finding 不抛异常；
    - 字符串内容进入报告（不丢信息）；
    - Finding 严重级别统计不受影响（P1 仍计入 P1）。
"""

import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "daily_check.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("daily_check_under_test", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_checkresult_coerces_string_findings():
    mod = _load_module()
    r = mod.CheckResult("Self-Learn Health", "warn", "summary",
                        ["多行\n文本块", "过程监控报告: process_status=normal"])
    assert all(isinstance(f, mod.Finding) for f in r.findings)
    assert r.findings[0].severity == mod.SEVERITY_P3
    assert r.findings[0].category == "Info"
    assert r.findings[0].description == "多行 文本块"


def test_findings_pass_through_unchanged():
    mod = _load_module()
    f = mod.Finding(mod.SEVERITY_P1, "Lint", str(_SCRIPT), 12, "真实问题", "修一下")
    r = mod.CheckResult("Lint", "fail", "s", [f])
    assert r.findings == [f]  # 原样透传，未被包装


def test_generate_report_tolerates_mixed_findings(tmp_path, monkeypatch):
    mod = _load_module()
    monkeypatch.setattr(mod, "REPORTS_DIR", tmp_path, raising=True)
    mixed = [
        "逐位置 PSI(基线vs近期): wan=0.003(ok)",
        mod.Finding(mod.SEVERITY_P1, "Lint", str(_SCRIPT), 7, "真实缺陷", "修"),
    ]
    results = [mod.CheckResult("Self-Learn Health", "warn", "混合 findings", mixed)]
    report_path = mod.generate_report(results, "SELFTEST")  # 修复前此处抛 AttributeError
    text = Path(report_path).read_text(encoding="utf-8")
    assert "逐位置 PSI(基线vs近期): wan=0.003(ok)" in text  # 字符串不丢
    assert "| P1 高优先 | 1 |" in text  # 级别统计正确
    assert "| P3 低/建议 | 1 |" in text
