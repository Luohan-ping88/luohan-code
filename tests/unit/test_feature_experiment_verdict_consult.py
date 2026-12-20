"""特征实验裁定咨询单测：文件挑选、坏文件降级、缺失字段格式化与 auto_apply 门控。

``_consult_feature_experiment_verdict`` 曾在生产中长期静默失效（局部缺 ``import json``
导致恒抛 NameError，被上层 except 吞成 WARNING，裁定咨询从未真正生效）。
当时只补了手工脚本 ``scripts/_verify_feature_verdict_fix.py``，它不在 pytest 采集范围内，
CI/回归套件不会执行 ⇒ 同类缺陷可再次无声复发。

本文件直接调用 Mixin 方法，用临时 ``results/`` 目录提供裁定文件，锁定四个契约：
  1. 无裁定文件 → 跳过且不改动 config；
  2. 多个裁定文件 → 取 mtime 最新；
  3. 坏 JSON / per_variant=null / 指标为 null → 只降级留痕，绝不抛出；
  4. auto_apply 仅为咨询，不改生产开关；通过时只发 WARNING 提示。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src.app import _scheduler_task_handlers as handlers

VERDICTS = ("cyclic", "decorrelate", "both")


class _FakeLogger:
    """替代模块级 logger，按 %-style 记录，避免依赖 PL5 日志命名空间。"""

    def __init__(self):
        self.records: list[tuple[str, str]] = []

    def _add(self, level: str, msg: str, args: tuple) -> None:
        if args:
            try:
                msg = msg % args
            except Exception:  # 记录器自身不得影响被测逻辑
                msg = f"{msg} {args!r}"
        self.records.append((level, msg))

    def info(self, msg, *args):
        self._add("INFO", msg, args)

    def warning(self, msg, *args):
        self._add("WARNING", msg, args)

    def debug(self, msg, *args):
        self._add("DEBUG", msg, args)

    def text(self) -> str:
        return "\n".join(m for _, m in self.records)


class _Stub:
    """只提供被测方法用到的两个属性，避免实例化整个调度器。"""

    consult = handlers.TaskHandlersMixin._consult_feature_experiment_verdict

    def __init__(self, base_dir: Path, fe_cfg: dict | None = None):
        self.base_dir = Path(base_dir)
        self.config = {"feature_experiments": dict(fe_cfg or {})}


@pytest.fixture
def log(monkeypatch):
    fake = _FakeLogger()
    monkeypatch.setattr(handlers, "logger", fake)
    return fake


def _write(root: Path, name: str, doc, mtime: float | None = None) -> Path:
    results = root / "results"
    results.mkdir(parents=True, exist_ok=True)
    path = results / name
    if isinstance(doc, str):
        path.write_text(doc, encoding="utf-8")
    else:
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _good_doc(passed: bool = False) -> dict:
    return {
        "verdict": {v: passed for v in VERDICTS},
        "per_variant": {
            v: {"stable_gain": -0.000625, "min_bh_q": 1.0, "n_sig_positions": 0}
            for v in VERDICTS
        },
    }


def test_no_verdict_file_skips_and_keeps_config(tmp_path, log):
    stub = _Stub(tmp_path)
    before = json.dumps(stub.config, sort_keys=True)

    stub.consult()

    assert "未找到裁定文件" in log.text()
    assert json.dumps(stub.config, sort_keys=True) == before


def test_latest_verdict_file_wins(tmp_path, log):
    _write(tmp_path, "feature_experiment_verdict_old.json", _good_doc(), mtime=1_700_000_000)
    _write(tmp_path, "feature_experiment_verdict_new.json", _good_doc(), mtime=1_800_000_000)

    _Stub(tmp_path).consult()

    text = log.text()
    assert "feature_experiment_verdict_new.json" in text
    assert "feature_experiment_verdict_old.json" not in text


def test_reports_prod_flag_and_gate_type_per_variant(tmp_path, log):
    _write(tmp_path, "feature_experiment_verdict_20261201.json", _good_doc())

    _Stub(tmp_path, {"cyclic_enabled": True}).consult()

    text = log.text()
    assert "裁定[accuracy]" in text  # cyclic/both 走增益门
    assert "裁定[stability]" in text  # decorrelate 走稳定性门
    assert text.count("候选(未启用)") == 2 and text.count("✅生产中") == 1
    assert "stable_gain=-0.0006" in text
    assert "auto_apply=False" in text


def test_null_metrics_degrade_to_na_without_raising(tmp_path, log):
    doc = _good_doc()
    doc["per_variant"]["cyclic"] = {
        "stable_gain": None,
        "min_bh_q": None,
        "n_sig_positions": None,
    }
    _write(tmp_path, "feature_experiment_verdict_20261201.json", doc)

    _Stub(tmp_path).consult()  # 契约：绝不向外抛

    text = log.text()
    assert "stable_gain=n/a" in text
    assert "minBHq=n/a" in text


def test_per_variant_null_is_tolerated(tmp_path, log):
    _write(tmp_path, "feature_experiment_verdict_20261201.json", {"verdict": {}, "per_variant": None})

    _Stub(tmp_path).consult()

    assert log.text().count("候选(未启用)") == 3


def test_non_numeric_metric_falls_back_to_str(tmp_path, log):
    """裁定文件被手改成非数值时，格式化必须回退字符串并留 debug，不得逃逸。"""
    doc = _good_doc()
    doc["per_variant"]["cyclic"] = {
        "stable_gain": "abc",
        "min_bh_q": 1.0,
        "n_sig_positions": 0,
    }
    _write(tmp_path, "feature_experiment_verdict_20261201.json", doc)

    _Stub(tmp_path).consult()

    text = log.text()
    assert "stable_gain=abc" in text
    assert "格式化失败(回退 str)" in text


def test_corrupt_verdict_warns_and_returns(tmp_path, log):
    _write(tmp_path, "feature_experiment_verdict_20261201.json", "{not-json")

    _Stub(tmp_path).consult()  # 契约：坏文件只降级

    text = log.text()
    assert "裁定文件读取失败" in text
    assert "NameError" not in text


def test_auto_apply_passed_only_warns_and_keeps_switches_off(tmp_path, log):
    _write(tmp_path, "feature_experiment_verdict_20261201.json", _good_doc(passed=True))
    stub = _Stub(tmp_path, {"auto_apply": True})
    before = json.dumps(stub.config, sort_keys=True)

    stub.consult()

    text = log.text()
    assert "auto_apply=True 且裁定通过" in text
    assert "['cyclic', 'decorrelate', 'both']" in text
    # 咨询路径不得改生产开关
    assert json.dumps(stub.config, sort_keys=True) == before


def test_auto_apply_with_no_pass_stays_closed(tmp_path, log):
    _write(tmp_path, "feature_experiment_verdict_20261201.json", _good_doc(passed=False))

    _Stub(tmp_path, {"auto_apply": True}).consult()

    assert "无变体通过门控" in log.text()
