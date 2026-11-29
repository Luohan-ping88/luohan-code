"""M0-B 回归锁：daily_check 验证拆分 + DEGRADED 语义（tests/unit/test_daily_check_split.py）。

复用 O-49 的 importlib 整体加载范式（test_daily_check_str_findings.py::_load_module）：
    - monkeypatch REPORTS_DIR/输出路径与 run_cmd 注入 canned 输出，绝不跑真 pytest；
    - run_all_checks(split_enabled=...) 为可注入入口（不读真实 config）。

锁定行为（Tessa A-1~A-8）：
    A-1 split_enabled=False → 只含一个 pytest 行（现状回归）
    A-2 split_enabled=True  → 两行，关键子集在前
    A-3 两行摘要均命中「收集: N, 通过: N, 失败: N」合同
    A-4 全量 rc=-1 → degraded（字面量锁）且 summary 不匹配收集正则（负向锁）
    A-5 关键子集 rc=-1 → degraded 且绝不 pass
    A-6 compute_health_score 封顶分支（纯单元断言，不依赖 findings）
    A-7 归因行：split+degraded 报告含归因行且独立于统计表计数
    A-8 O-49 兼容：统计表字面量回归 + skip 行不影响 _pytest_ok

运行: venv/Scripts/python.exe -m pytest tests/unit/test_daily_check_split.py -q
"""
import importlib.util
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "daily_check.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("daily_check_split_under_test", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# canned pytest 输出（成功路径：解析后摘要行必含「收集: N, ...」）
_CRIT_GREEN = "380 passed, 2 skipped in 20.00s"
_FULL_GREEN = "650 passed, 3 skipped in 900.00s"

# 非 pytest 检查项统一打桩（wiring 测试只关心 pytest 行的接入方式）
_STUB_CHECKS = [
    "check_git_health", "check_ruff", "check_black", "check_bandit",
    "check_credentials", "check_bug_patterns", "check_imports",
    "check_dependencies", "check_probability_export",
    "check_self_learn_health", "check_process_monitor",
]


def _stub_non_pytest(monkeypatch, mod):
    for name in _STUB_CHECKS:
        monkeypatch.setattr(
            mod, name,
            lambda _n=name: mod.CheckResult(_n, "pass", "stub", []),
            raising=True)


def _green_run_cmd(cmd, timeout=120, cwd=None):
    """成功路径 canned：全量命令含 'tests/' 元素，关键子集命令是逐文件路径。"""
    if "tests/" in cmd:
        return 0, _FULL_GREEN, ""
    return 0, _CRIT_GREEN, ""


def _timeout_run_cmd(cmd, timeout=120, cwd=None):
    return -1, "", f"命令超时 ({timeout}s): {' '.join(cmd)}"


def _pytest_rows(results):
    return [r for r in results if r.name in ("Pytest 测试", "Pytest 关键子集")]


# ---------------------------------------------------------------------------
# A-1 / A-2：拆分布线
# ---------------------------------------------------------------------------

def test_a1_split_disabled_keeps_single_pytest_row(monkeypatch):
    """split_enabled=False → results 只含一个 pytest 行（现状回归）。"""
    mod = _load_module()
    _stub_non_pytest(monkeypatch, mod)
    monkeypatch.setattr(mod, "run_cmd", _green_run_cmd, raising=True)
    results = mod.run_all_checks(split_enabled=False)
    rows = _pytest_rows(results)
    assert len(rows) == 1
    assert rows[0].name == "Pytest 测试"


def test_a1b_config_loader_reads_real_config(monkeypatch):
    """_load_verification_config 读真实 config（2026-11-19 起 true）且坏路径回退 False。"""
    mod = _load_module()
    # 【2026-11-19 启用拆分门】真实 config 当前 pytest_split_enabled=true。
    # ⛔ 这是**有意耦合**：开关值变更必须同步本行，否则 nightly 全量 pytest 会红；
    #    反过来也保证「悄悄改了开关却无人知晓」不可能发生（字面量即台账）。
    assert mod._load_verification_config() is True
    # 缺失文件 → 回退 False（fail-safe）
    monkeypatch.setattr(
        mod, "PROJECT_ROOT", Path(__file__).resolve().parent, raising=True)
    assert mod._load_verification_config() is False


def test_a2_split_enabled_runs_critical_first(monkeypatch):
    """split_enabled=True → 两行，关键子集在前，全量行 name 保持 'Pytest 测试'。"""
    mod = _load_module()
    _stub_non_pytest(monkeypatch, mod)
    monkeypatch.setattr(mod, "run_cmd", _green_run_cmd, raising=True)
    results = mod.run_all_checks(split_enabled=True)
    rows = _pytest_rows(results)
    assert len(rows) == 2
    assert "关键子集" in rows[0].name
    assert rows[0].name == "Pytest 关键子集"
    assert rows[1].name == "Pytest 测试"          # 分类器正则兼容：name 不许改


# ---------------------------------------------------------------------------
# A-3：摘要合同
# ---------------------------------------------------------------------------

def test_a3_both_rows_match_summary_contract(monkeypatch):
    """两行摘要均命中「收集: N, 通过: N, 失败: N」（分类器消费合同）。"""
    mod = _load_module()
    _stub_non_pytest(monkeypatch, mod)
    monkeypatch.setattr(mod, "run_cmd", _green_run_cmd, raising=True)
    results = mod.run_all_checks(split_enabled=True)
    rows = _pytest_rows(results)
    assert len(rows) == 2
    for r in rows:
        m = re.search(r"收集:\s*\d+,\s*通过:\s*\d+,\s*失败:\s*\d+", r.summary)
        assert m, f"摘要缺收集合同: {r.name!r} -> {r.summary!r}"
        assert r.status == "pass"


# ---------------------------------------------------------------------------
# A-4 / A-5：超时 → degraded（负向锁）
# ---------------------------------------------------------------------------

def test_a4_full_timeout_is_degraded_and_never_faked_summary(monkeypatch):
    """全量 rc=-1 → status=='degraded'（字面量锁）且 summary 不匹配收集正则。"""
    mod = _load_module()
    _stub_non_pytest(monkeypatch, mod)
    monkeypatch.setattr(mod, "run_cmd", _timeout_run_cmd, raising=True)
    results = mod.run_all_checks(split_enabled=True)
    full = next(r for r in results if r.name == "Pytest 测试")
    assert full.status == "degraded"
    assert not re.search(r"收集:\s*(\d+),\s*通过:\s*(\d+),\s*失败:\s*(\d+)",
                         full.summary)  # 负向锁：超时不伪装成失败计数
    assert "DEGRADED" in full.summary
    # P1 留痕（不是 P0：超时≠代码缺陷）
    assert all(f.severity == mod.SEVERITY_P1 for f in full.findings)


def test_a5_critical_timeout_is_degraded_never_pass(monkeypatch):
    """关键子集 rc=-1 → status=='degraded' 且绝不 'pass'。"""
    mod = _load_module()
    _stub_non_pytest(monkeypatch, mod)
    monkeypatch.setattr(mod, "run_cmd", _timeout_run_cmd, raising=True)
    results = mod.run_all_checks(split_enabled=True)
    crit = next(r for r in results if r.name == "Pytest 关键子集")
    assert crit.status == "degraded"
    assert crit.status != "pass"
    assert not re.search(r"收集:\s*\d+", crit.summary)


# ---------------------------------------------------------------------------
# A-6：compute_health_score 封顶分支（纯单元）
# ---------------------------------------------------------------------------

class TestA6HealthScoreCaps:

    def setup_method(self):
        self.mod = _load_module()

    def _base(self):
        # 100 - 1*10 - 2*3 - 3*1 - 4*0.5 = 79
        return self.mod.compute_health_score(1, 2, 3, 4, pytest_ok=True)

    def test_baseline_no_cap(self):
        assert self._base() == 79

    def test_degraded_caps_at_60(self):
        assert self.mod.compute_health_score(
            1, 2, 3, 4, pytest_ok=True, pytest_degraded=True) == min(79, 60)

    def test_fail_caps_at_50(self):
        assert self.mod.compute_health_score(
            1, 2, 3, 4, pytest_ok=False, pytest_degraded=False) == min(79, 50)

    def test_degraded_priority_over_fail_cap(self):
        # 分支顺序锁：degraded 优先（封 60 而非 50）
        assert self.mod.compute_health_score(
            1, 2, 3, 4, pytest_ok=False, pytest_degraded=True) == 60

    def test_all_green_no_cap(self):
        assert self.mod.compute_health_score(
            0, 0, 0, 0, pytest_ok=True, pytest_degraded=False) == 100


# ---------------------------------------------------------------------------
# A-7：归因行
# ---------------------------------------------------------------------------

def test_a7_attribution_line_present_and_independent_of_stats(monkeypatch, tmp_path):
    """split+degraded 报告含归因行，且其计数独立于 P0~P3 统计表（不混入 findings 表）。"""
    mod = _load_module()
    monkeypatch.setattr(mod, "REPORTS_DIR", tmp_path, raising=True)
    results = [
        mod.CheckResult("Pytest 关键子集", "pass",
                        "收集: 380, 通过: 380, 失败: 0, 错误: 0, 跳过: 0"),
        mod.CheckResult("Pytest 测试", "degraded",
                        "DEGRADED：全量超时未完成（>1500s，非代码缺陷）",
                        [mod.Finding(mod.SEVERITY_P1, "测试", "", 0,
                                     "pytest 全量执行超时", "拆分测试范围")]),
    ]
    # 凑 base<60：5 个 P0（base = 100-50-3 = 47 < 60）
    for i in range(5):
        results.append(mod.CheckResult(
            f"注入{i}", "fail", "s",
            [mod.Finding(mod.SEVERITY_P0, "测试", "", 0, f"p0-{i}")]))
    report_path = mod.generate_report(results, "SELFTEST")
    text = Path(report_path).read_text(encoding="utf-8")
    # 归因行存在且数值与 findings 统计一致（P0=5, P1=1, P2=0, P3=0）
    m = re.search(r"\*\*评分归因\*\*: .*P0=(\d+)\(×10\) P1=(\d+)\(×3\) "
                  r"P2=(\d+)\(×1\) P3=(\d+)\(×0\.5\)", text)
    assert m, "归因行缺失或格式不符"
    assert (m.group(1), m.group(2), m.group(3), m.group(4)) == ("5", "1", "0", "0")
    # 归因行在评分行之后、且不属于统计表（统计表行序 O-49 锁不受影响）
    assert "| P0 阻断性 | 5 |" in text
    assert "| P1 高优先 | 1 |" in text
    score_line = next(l for l in text.splitlines() if "项目健康评分" in l)
    attribution_line = next(l for l in text.splitlines() if "评分归因" in l)
    assert text.index(score_line) < text.index(attribution_line)
    # degraded 后缀 + 评分 47（<60）
    assert "DEGRADED：全量超时未完成——非失败" in score_line
    assert "关键子集 pass" in score_line
    assert " 47/100" in score_line


# ---------------------------------------------------------------------------
# A-9：仅快门 degraded 的语义（2026-11-19 启用 split 后新增的降级源）
# ---------------------------------------------------------------------------

def test_a9_critical_only_degraded_caps_at_60_not_50(monkeypatch, tmp_path):
    """快门超时（全量 pass）→ 封顶 60 且标 DEGRADED，绝不写「pytest 未通过」。

    咬合：原实现 `_pytest_degraded` 只看全量行，快门 degraded 会因「非 pass」落到
    「pytest 未通过，封顶 50」分支 ⇒ 与 ADR-C「超时≠测试失败」语义相反，且把
    「验证未完成」误报成「测试失败」。本用例锁死该分支。
    """
    mod = _load_module()
    monkeypatch.setattr(mod, "REPORTS_DIR", tmp_path, raising=True)
    results = [
        mod.CheckResult(
            "Pytest 关键子集", "degraded",
            f"DEGRADED：关键子集执行超时（>{mod.PYTEST_CRITICAL_TIMEOUT_S}s，"
            "硬门未在预算内完成）",
            [mod.Finding(mod.SEVERITY_P1, "测试", "", 0,
                         "关键子集执行超时", "单独复跑确认")]),
        mod.CheckResult("Pytest 测试", "pass",
                        "收集: 3337, 通过: 3332, 失败: 0, 错误: 0, 跳过: 5"),
    ]
    text = Path(mod.generate_report(results, "SELFTEST")).read_text(encoding="utf-8")
    score_line = next(l for l in text.splitlines() if "项目健康评分" in l)
    assert "DEGRADED：关键子集超时未完成——非失败" in score_line
    assert "全量 pass" in score_line
    assert "pytest 未通过" not in score_line      # 负向锁：不得误报成失败
    assert " 60/100" in score_line                # 100-3=97 → degraded 封顶 60


# ---------------------------------------------------------------------------
# A-8：O-49 兼容 + skip 行不参与封顶判定
# ---------------------------------------------------------------------------

def test_a8_stats_table_literals_and_skip_row_ignored(monkeypatch, tmp_path):
    """统计表字面量回归（O-49）+ 关键子集 skip 行不影响 _pytest_ok（不封顶）。"""
    mod = _load_module()
    monkeypatch.setattr(mod, "REPORTS_DIR", tmp_path, raising=True)
    results = [
        # 关键子集 skip（如 pytest 未安装）→ 不代表验证失败，不参与 all() 封顶
        mod.CheckResult("Pytest 关键子集", "skip", "pytest 未安装"),
        mod.CheckResult("Pytest 测试", "pass",
                        "收集: 650, 通过: 650, 失败: 0, 错误: 0, 跳过: 3"),
        mod.CheckResult("注入", "warn", "s",
                        [mod.Finding(mod.SEVERITY_P1, "Lint", "", 0, "x")]),
    ]
    report_path = mod.generate_report(results, "SELFTEST")
    text = Path(report_path).read_text(encoding="utf-8")
    # O-49 字面量回归：统计表行序与格式一字不动
    assert "| P0 阻断性 | 0 |" in text
    assert "| P1 高优先 | 1 |" in text
    assert "| P2 中优先 | 0 |" in text
    assert "| P3 低/建议 | 0 |" in text
    assert "| **合计** | **1** |" in text
    # skip 行未触发封顶（_pytest_ok=True，97/100 无后缀）
    score_line = next(l for l in text.splitlines() if "项目健康评分" in l)
    assert "97/100" in score_line
    assert "封顶" not in score_line
    assert "DEGRADED" not in score_line
    assert "评分归因" not in text  # score>=60 不出归因行


def test_a8c_critical_files_all_exist():
    """硬门 23 文件当前全部存在（存在性断言的双保险）。

    【2026-10-25 审计退役同步】原为 19 项。self_learn_loop 的 idempotency /
    metric_consumer / consumer_matrix 三模块按 config/module_archive_overrides.yaml
    成对退役（归档 _archive/auto_20261025/），其专用测试同批下线，硬门清单同步
    移除 3 项 -> 16。
    【2026-10-26 O-108/O-109 新增回归锁】修复同日审计证据覆盖（O-108）与自进化
    任务未接编排器（O-109）后，两个回归锁纳入硬门 -> 18。
    【2026-11-04 O-131 新增回归锁】F821 由 P1 提升为 P0（send_report 因未定义
    datetime 崩溃、客户整轮无邮件），回归锁 test_ruff_f821_gate.py 纳入硬门 -> 19。
    【2026-11-14 复检提级】三项各自漏掉过一次真实回归，而它们都不在原 19 项内
    （台账采集点锚点漂移 / O-76 监控包导入禁令 / 特征工程启用集合）⇒ 提级 -> 22。
    【2026-11-19 形态层+启用拆分】短期切片形态层回归锁纳入 -> 23；同日启用
    pytest_split_enabled，预算 300s→420s：实测**两种缓存状态差 5.7×**（稳态
    41~56s，冷态 263s/328s），预算按冷态定（1.28~1.60×）。⛔ 旧「30.5s」量级本身
    正确、只是没标缓存状态，曾被我误判为假值，已更正。
    此处**精确等于 23**（不写成 >=），保持「成员只增不减需显式改此断言」的约束力。
    """
    mod = _load_module()
    for f in mod.PYTEST_CRITICAL_FILES:
        assert (_ROOT / f).exists(), f"关键子集成员缺失: {f}"
    assert len(mod.PYTEST_CRITICAL_FILES) == 23
    assert mod.PYTEST_CRITICAL_TIMEOUT_S == 420
    # 【2026-10-30】随契约值 PYTEST_FULL_TIMEOUT_S 1500→1900 同步：
    # 覆盖已知运行时波动带（10-22/10-29 观测 ≥1528s）+ 余量（见 daily_check 常量处注释）。
    assert mod.PYTEST_FULL_TIMEOUT_S == 1900
