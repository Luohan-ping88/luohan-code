# -*- coding: utf-8 -*-
"""R-4 回归锁：config 进度一致性检查（tests/unit/test_config_progress_consistency.py）。

事故背景（2026-11-04）：``config/scheduler_config_v8.json`` 的
``last_completed_period`` 是**运行时进度**（每轮 data_fetch 后由
``auto_scheduler_v8.py`` 写入），但该文件同时含静态配置项且被 git 跟踪
⇒ ``git checkout config/`` 或 ``git stash`` 会把进度整体回退（2026293 → 2026292），
后续逻辑可能误判"本期未完成"而重跑已完成周期。此前无任何检测能发现回退。

锁定行为（check_config_progress_consistency）：
  1. config == data 末行 → pass
  2. config <  data 末行 → warn + P2（疑似 git 回退）
  3. config >  data 末行 → warn + P1（进度被异常写入）
  4. config 缺字段/不可解析、CSV 缺失 → skip（绝不 fail）
  5. 全程只读：调用前后样本文件字节不变

隔离：两个真源路径用 monkeypatch 指向 tmp_path 下的样本文件，不碰生产 config/data。

运行: venv/Scripts/python.exe -m pytest tests/unit/test_config_progress_consistency.py -q
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "daily_check.py"


def _load_module():
    """按路径加载 daily_check.py（与 test_daily_check_split 同范式，不执行 main）。"""
    spec = importlib.util.spec_from_file_location("daily_check_r4_under_test", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def check_env(tmp_path, monkeypatch):
    """把 config 与 processed CSV 指向 tmp 样本，返回 (mod, 写样本的 helper)。"""
    mod = _load_module()
    cfg_path = tmp_path / "config" / "scheduler_config_v8.json"
    csv_path = tmp_path / "data" / "processed" / "pl5_processed.csv"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mod, "SCHEDULER_CONFIG_PATH", cfg_path, raising=True)
    monkeypatch.setattr(mod, "PROCESSED_CSV_PATH", csv_path, raising=True)

    def _write(config_period, data_period):
        payload = {"send_report_time": "21:16"}
        if config_period is not None:
            payload["last_completed_period"] = str(config_period)
        cfg_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if data_period is not None:
            rows = [
                "period,date,wan,qian,bai,shi,ge,parse_line",
                f"{int(data_period) - 1},2026-11-02,4,4,6,1,0,7767",
                f"{int(data_period)},2026-11-03,8,1,1,4,6,7768",
            ]
            csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return cfg_path, csv_path

    return mod, _write


def _severities(result):
    return [f.severity for f in result.findings]


# ---------------------------------------------------------------------------
# 1. 一致 → pass
# ---------------------------------------------------------------------------
def test_consistent_is_pass(check_env):
    mod, write = check_env
    write(2026293, 2026293)
    result = mod.check_config_progress_consistency()
    assert result.status == "pass"
    assert "进度一致: 2026293" in result.summary
    assert result.findings == []


# ---------------------------------------------------------------------------
# 2. config 落后 → warn + P2
# ---------------------------------------------------------------------------
def test_config_behind_is_warn_p2(check_env):
    mod, write = check_env
    write(2026292, 2026293)  # git checkout config/ 回退一期
    result = mod.check_config_progress_consistency()
    assert result.status == "warn"
    assert _severities(result) == [mod.SEVERITY_P2]
    finding = result.findings[0]
    assert finding.severity == mod.SEVERITY_P2
    assert "落后" in finding.description
    assert "1" in finding.description          # delta
    assert "git" in finding.suggestion.lower()
    assert "2026292" in result.summary and "2026293" in result.summary


# ---------------------------------------------------------------------------
# 3. config 超前 → warn + P1
# ---------------------------------------------------------------------------
def test_config_ahead_is_warn_p1(check_env):
    mod, write = check_env
    write(2026295, 2026293)  # 进度被异常写入（多推进 2 期）
    result = mod.check_config_progress_consistency()
    assert result.status == "warn"
    assert _severities(result) == [mod.SEVERITY_P1]
    finding = result.findings[0]
    assert finding.severity == mod.SEVERITY_P1
    assert "超前" in finding.description
    assert "2" in finding.description          # delta
    assert "2026295" in result.summary and "2026293" in result.summary


# ---------------------------------------------------------------------------
# 4. 数据缺失/不可解析 → skip（绝不 fail）
# ---------------------------------------------------------------------------
def test_missing_last_completed_period_is_skip(check_env):
    mod, write = check_env
    write(None, 2026293)  # config 缺 last_completed_period
    result = mod.check_config_progress_consistency()
    assert result.status == "skip"
    assert "last_completed_period" in result.summary
    assert result.findings == []


def test_non_numeric_period_is_skip(check_env):
    mod, write = check_env
    cfg_path, _ = write(2026293, 2026293)
    cfg_path.write_text(
        json.dumps({"last_completed_period": "N/A"}, ensure_ascii=False), encoding="utf-8"
    )
    result = mod.check_config_progress_consistency()
    assert result.status == "skip"
    assert result.findings == []


def test_missing_csv_is_skip(check_env, tmp_path):
    mod, write = check_env
    write(2026293, None)  # 不写 CSV → 文件不存在
    result = mod.check_config_progress_consistency()
    assert result.status == "skip"
    assert "数据末行期号" in result.summary
    assert result.findings == []


def test_missing_config_file_is_skip(check_env, tmp_path, monkeypatch):
    mod, _write = check_env
    missing = tmp_path / "no_such_config.json"
    monkeypatch.setattr(mod, "SCHEDULER_CONFIG_PATH", missing, raising=True)
    result = mod.check_config_progress_consistency()
    assert result.status == "skip"
    assert result.findings == []


# ---------------------------------------------------------------------------
# 5. 只读性：调用前后样本文件字节不变
# ---------------------------------------------------------------------------
def test_check_is_read_only(check_env):
    mod, write = check_env
    cfg_path, csv_path = write(2026292, 2026293)
    before_cfg = cfg_path.read_bytes()
    before_csv = csv_path.read_bytes()
    mod.check_config_progress_consistency()
    assert cfg_path.read_bytes() == before_cfg
    assert csv_path.read_bytes() == before_csv


# ---------------------------------------------------------------------------
# 6. 接线：run_all_checks 已注册本检查项（紧邻 Git 检查）
# ---------------------------------------------------------------------------
def test_registered_in_run_all_checks(check_env, monkeypatch):
    mod, write = check_env
    write(2026293, 2026293)
    for name in (
        "check_git_health", "check_ruff", "check_black", "check_bandit",
        "check_credentials", "check_bug_patterns", "check_imports",
        "check_dependencies", "check_probability_export",
        "check_self_learn_health", "check_process_monitor",
        "check_observability_center_freshness",
        "check_pytest",  # 绝不在本用例内跑真 pytest
    ):
        monkeypatch.setattr(
            mod, name,
            lambda _n=name: mod.CheckResult(_n, "pass", "stub", []),
            raising=True,
        )
    results = mod.run_all_checks(split_enabled=False)
    names = [r.name for r in results]
    assert "Config 进度一致性" in names
    idx = names.index("Config 进度一致性")
    # 紧邻 Git 检查（stub 的 name 即函数名 check_git_health）
    assert results[idx - 1].name == "check_git_health"
    row = results[idx]
    assert row.status == "pass"
