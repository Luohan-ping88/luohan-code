"""I-001/I-004 措辞纪律的生产源码静态锁（2026-11-10 客户授权收尾）。

根因（本轮查明）：`scripts/ai_instruction_ledger.py` 的 `gate` 只对
`--deliverable` 指定的交付文档跑 `scan_forbidden`，**从不扫生产源码**；
于是 3 处 `已验证完美 i.i.d.` 与 `daily_check.py` 的「i.i.d. 系统上应恒
normal」长期残留在源码里，无人拦截。历史记忆把它登记为「均匀性扫描
watch/anomaly i.i.d. 残留误报」。

本测试把门禁覆盖面补到源码，且：
  1. 正向：断言禁语在生产源码中为 0（防复发）；
  2. 反向：断言 `scan_forbidden` 对注入的违规句**必报**（证明锁不是空表、
     没有把判据削成永远 PASS）；
  3. 反向：断言合规句「与 i.i.d. 不可区分（未拒绝）」**不报**（证明没有
     一刀切把合法表述也禁掉）；
  4. 判据未削：断言 `check_process_monitor` 仍按 `ps != "normal"` 告警，
     本轮只改文案、不动判定。

⛔ 引用豁免：审计/台账自身文件（`_iid_equivalence_audit.py`、
`ai_instruction_ledger.py`）在**引用并批判**该禁语，按台账 QUOTE_MARKERS
语义属合法引用，不纳入源码违规集合（另有独立断言确认其豁免理由成立）。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "scripts" / "ai_instruction_ledger.py"

# 需要纳入 I-001 措辞门禁的生产/工具源码前缀（与台账 PROD_PREFIXES 对齐）
SCAN_PREFIXES = ("src/", "monitor/", "scripts/", "pl5_")
# 明确在「引用/批判禁语」的文件：其命中按 QUOTE_MARKERS 语义豁免
QUOTE_CONTEXT_FILES = {
    "scripts/_iid_equivalence_audit.py",
    "scripts/ai_instruction_ledger.py",
    "scripts/_validate_sentinel_oc.py",   # 「完全随机」用于负对照设计态描述
}

# I-001 核心禁语（与台账 FORBIDDEN_PHRASES 的归一化口径一致）
BANNED = ("完美iid", "完全随机")


def _ledger():
    spec = importlib.util.spec_from_file_location("ai_instruction_ledger", LEDGER)
    m = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(m)
    return m


def _source_files() -> list[Path]:
    out: list[Path] = []
    for prefix in SCAN_PREFIXES:
        base = ROOT / prefix
        if base.is_dir():
            out += [p for p in base.rglob("*.py") if "__pycache__" not in p.parts]
        elif base.is_file():
            out.append(base)
    # 根目录入口
    for p in ROOT.glob("main.py"):
        out.append(p)
    for p in ROOT.glob("pl5_*.py"):
        out.append(p)
    return sorted({p.resolve() for p in out})


def test_no_forbidden_iid_assertion_in_source():
    """正向：生产/工具源码里不得再出现 I-001 断言式禁语。"""
    m = _ledger()
    hits: list[str] = []
    for p in _source_files():
        rel = p.relative_to(ROOT).as_posix()
        if rel in QUOTE_CONTEXT_FILES:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, phrase, _msg in m.scan_forbidden(text)[0]:
            if phrase in BANNED:
                hits.append(f"{rel}:{lineno} [{phrase}]")
    assert not hits, "I-001 措辞违规残留（应改为『未拒绝 / 不可区分』）:\n" + "\n".join(hits)


def test_scanner_still_reports_real_violation():
    """反向：注入违规句必须被拦 —— 证明门禁未被削成永远 PASS。"""
    m = _ledger()
    bad = "排列五已验证完美 i.i.d.，Top-8 命中 ≡ 0.80 是数学恒等。"
    violations, _ = m.scan_forbidden(bad)
    assert any(phrase == "完美iid" for _, phrase, _ in violations), \
        "禁语扫描器对真实违规必须报出（若恒空则该锁无效）"


def test_compliant_wording_is_not_banned():
    """反向：合规表述不得被误杀 —— 证明没有一刀切削掉合法口径。"""
    m = _ledger()
    good = ("开奖序列与 i.i.d. 不可区分（未拒绝）；n=7762 下 CI 半宽 ±0.70pp、"
            "MDE≈0.95pp。Top-8 覆盖 0.80 为该工作假设下的推论。")
    violations, _ = m.scan_forbidden(good)
    assert not [v for v in violations if v[1] in BANNED], \
        "『未拒绝 / 不可区分』是客户指定的正确口径，不得被禁"


def test_watch_anomaly_wording_no_longer_asserts_iid_fact():
    """定向：daily_check 的 watch/anomaly **输出文案**不得再把工作假设写成已证事实。

    只检查 `findings.append(...)` 的实际输出字符串，不扫注释——注释允许引用
    旧文案做根因说明（与台账 QUOTE_MARKERS 的引用豁免语义一致）；这样既锁住
    真实产物，又不会把「说明为何改」的注释判成违规。
    """
    import ast

    tree = ast.parse((ROOT / "scripts" / "daily_check.py").read_text(encoding="utf-8"))
    appended: list[str] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"):
            for a in node.args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    appended.append(a.value)
    runtime_text = "\n".join(appended)
    assert "i.i.d. 系统上应恒 normal" not in runtime_text, \
        "旧文案把 i.i.d.（工作假设）当已证事实，是 watch/anomaly 残留误报根因"
    assert any("i.i.d. 仅为工作假设" in s for s in appended), \
        "新文案须显式声明工作假设"
    # 判据未削：仍按 ps != normal 告警
    assert 'if ps != "normal":' in (ROOT / "scripts" / "daily_check.py").read_text(encoding="utf-8"), \
        "告警触发判据不得被改动"


def test_quote_context_files_are_genuinely_citing():
    """豁免不是白送：被豁免文件必须真的在引用/批判语境中提及禁语。"""
    for rel in ("scripts/_iid_equivalence_audit.py", "scripts/ai_instruction_ledger.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "完美 i.i.d." in text or "完美iid" in text
    # 台账自身的 QUOTE_MARKERS 必须非空且含否定标记（防「空表恒豁免」回归）
    m = _ledger()
    assert m.QUOTE_MARKERS and any("禁" in x or "⛔" in x for x in m.QUOTE_MARKERS)


def test_feature_config_comment_no_longer_claims_dynamic_refresh():
    """② 冻结锚点口径：审计注释不得再误称『动态优组后应随之刷新』。"""
    text = (ROOT / "scripts" / "pre_cycle_deep_audit.py").read_text(encoding="utf-8")
    assert "动态优组后应随之刷新" not in text, \
        "与同文件『禁止自动重建』矛盾，会把 64 天未刷误导向缺陷"
    assert "冻结锚点" in text and "不刷新属设计态" in text
    # 判据未削：冻结保护仍在
    assert "禁止自动重建/重命名" in text
