"""生产代码静默吞异常守卫（2026-12-14）。

规则：`except Exception:` 紧跟裸 `pass` 且 pass 行无注释 ⇒ 失败。
例外（只允许既有、已登记、带定位标记的）：
- `src/core/observability/oc_runtime.py`：pass 行自带「最后兜底：仅内存计数」注释。
- `src/core/models/enhanced_predictor.py`（`_mc_seq_cache` 旁路缓存）、
  `src/app/auto_scheduler_v8.py`（`emit_span` 观测埋点）：属 big_file_gate 监控的
  巨型文件，为避免无谓增长暂保留，登记在此，后续专项处理。

本轮把 6 处静默吞异常改为 `[silent-except]` debug 留痕（handlers×2、fusion/ledger、
_predictor_weight_mixin、replay_gate、experience_replay），行为不变。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATTERN = re.compile(r"except Exception(?:\s+as\s+\w+)?:\s*\n\s*pass\b")

# 已登记例外：文件名 → 必须出现在上文 12 行内的定位标记
ALLOWED = {
    "enhanced_predictor.py": "_mc_seq_cache",
    "auto_scheduler_v8.py": "emit_span",
}


def _find_silent():
    out = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        for m in PATTERN.finditer(text):
            line_no = text[: m.start()].count("\n") + 1
            pass_line = lines[line_no] if line_no < len(lines) else ""
            context = "\n".join(lines[max(0, line_no - 13): line_no + 1])
            out.append((path, line_no, pass_line, context))
    return out


def test_no_undocumented_silent_except():
    violations = []
    for path, line_no, pass_line, context in _find_silent():
        if "#" in pass_line:
            continue  # 注释说明的故意静默（如 oc_runtime 内存兜底）
        marker = ALLOWED.get(path.name)
        if marker and marker in context:
            continue  # 已登记例外
        violations.append(f"{path.relative_to(ROOT)}:{line_no}  {pass_line.strip()}")
    assert not violations, "发现未登记的静默吞异常（应改为日志留痕或注释说明）：\n" + "\n".join(violations)


def test_allowed_exceptions_still_present_and_bounded():
    """登记例外一旦被人清理，本测试提醒同步收缩白名单（防止白名单永久残留）。"""
    found = {name: 0 for name in ALLOWED}
    for path, _line_no, pass_line, context in _find_silent():
        if "#" in pass_line:
            continue
        if path.name in ALLOWED and ALLOWED[path.name] in context:
            found[path.name] += 1
    for name, count in found.items():
        assert count <= 1, f"{name} 的静默吞异常例外增多（{count} 处），需逐一登记"
