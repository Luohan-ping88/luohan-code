"""接线测试：``AutoSchedulerV8._emit_period_review`` 的「月度成绩单」新增段。

背景（QA P2-②）
----------------
``_emit_period_review`` 是全仓零测试的复盘报告生成入口；本轮在其中新增了
「月度成绩单」章节（``src/app/auto_scheduler_v8.py`` 内 ``build_scorecard`` 调用段）。
本文件锁三件事：

1. **正常路径**：成绩单章节真的进了复盘 md，且有 ``[月度成绩单]`` 日志；
2. **降级路径**：``build_scorecard`` 抛异常时**绝不阻断**主复盘——md 照旧写盘、
   既有章节（概率排位 / 学习模型配置说明）仍在，仅补 ``logger.warning``；
3. **零生产写入**：所有落盘重定向到 ``tmp_path``，不碰生产 ``logs/``。

隔离手法与仓库既有 scheduler 测试一致：``monkeypatch`` 重定向模块级
``LOGS_DIR``（``auto_scheduler_v8`` 未登记在 conftest 的全局隔离清单里，必须显式
重定向），``models/`` / ``data/`` 保持缺失以走防御式分支。不引入任何新的全局副作用。
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

import src.app.auto_scheduler_v8 as scheduler_mod
import src.core.evaluation.monthly_scorecard as scorecard_mod

PERIOD = 2026290
ACTUAL = {"wan": 0, "qian": 3, "bai": 9, "shi": 3, "ge": 6}
HITS = {"wan": 1.0, "qian": 0.0, "bai": 1.0, "shi": 0.0, "ge": 1.0}
ROLLING = {pos: 0.8 for pos in ("wan", "qian", "bai", "shi", "ge")}


class _StubLogger:
    """最小 logger 替身：记录 (level, 格式化后消息)，避免依赖日志框架配置。"""

    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def _record(self, level: str, msg, *args, **_kwargs) -> None:
        text = str(msg)
        if args:
            try:
                text = text % args
            except (TypeError, ValueError):
                text = text + " " + " ".join(str(a) for a in args)
        self.records.append((level, text))

    def info(self, msg, *args, **kwargs) -> None:
        self._record("INFO", msg, *args, **kwargs)

    def warning(self, msg, *args, **kwargs) -> None:
        self._record("WARNING", msg, *args, **kwargs)

    def error(self, msg, *args, **kwargs) -> None:
        self._record("ERROR", msg, *args, **kwargs)

    def debug(self, msg, *args, **kwargs) -> None:
        self._record("DEBUG", msg, *args, **kwargs)

    def messages(self, level: str | None = None) -> list[str]:
        return [text for lvl, text in self.records if level is None or lvl == level]


def _fake_scorecard() -> dict:
    """最小可渲染的成绩单结构（只为验证"章节被拼进 md"，不是统计口径测试）。"""
    return {
        "schema": scorecard_mod.SCHEMA,
        "generated_at": datetime(2026, 11, 1, 9, 0, 0).isoformat(),
        "baseline": {"pos_top8": 0.80, "all5": 0.8**5},
        "policies": scorecard_mod._policies_block(),
        "months": [
            {
                "month": "2026-09",
                "n": 1,
                "complete": True,
                "pos_hits": 4,
                "pos_n": 5,
                "pos_rate": 0.8,
                "all5_hits": 0,
                "all5_rate": 0.0,
                "indep_all5": 0.8**5,
                "resid_pp": -32.768,
                "mde_pos_pp": 89.0,
                "mde_all5_pp": 199.0,
                "p_pos": 0.67,
                "p_all5": 0.67,
                "history_periods": 1,
                "archived_periods": 1,
                "coverage_rate": 1.0,
                "truncated_by_archive": False,
            }
        ],
        "current_month": {"month": "2026-11", "n": 0, "complete": False},
        "ytd": {"year": "2026", "n": 1, "pos_hits": 4, "pos_n": 5, "pos_rate": 0.8},
        "all": {"n": 1, "pos_hits": 4, "pos_n": 5, "pos_rate": 0.8},
        "gate": {
            "status": "OK",
            "status_fwer": "OK",
            "p": 0.67,
            "n": 5,
            "hits": 4,
            "rate": 0.8,
            "months": ["2026-09"],
            "mde_pos_pp": 89.0,
            "n_periods": 1,
            "all5_hits": 0,
            "all5_rate": 0.0,
            "mde_all5_pp": 199.0,
            "coverage_warn_months": [],
            "degraded": False,
            "reason": "mock 窗口",
        },
    }


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """把 ``LOGS_DIR`` 重定向到 tmp，返回 (logs_dir, stub_logger)。"""
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    monkeypatch.setattr(scheduler_mod, "LOGS_DIR", logs_dir, raising=True)
    stub = _StubLogger()
    monkeypatch.setattr(scheduler_mod, "logger", stub, raising=True)
    return logs_dir, stub


def _call(period: int = PERIOD) -> None:
    """以无状态 self 调用复盘的纯展示方法（函数体不访问 self）。"""
    scheduler_mod.AutoSchedulerV8._emit_period_review(
        object(), period, ACTUAL, HITS, ROLLING, 30
    )


def _read_review(logs_dir, period: int = PERIOD) -> str:
    path = logs_dir / f"review_{period}.md"
    assert path.exists(), f"复盘文件未生成: {path}"
    return path.read_text(encoding="utf-8")


# ══════════════════════════════════════════════════════════════════════════
# 正常路径
# ══════════════════════════════════════════════════════════════════════════
def test_scorecard_section_appended_and_logged(sandbox, monkeypatch):
    """build_scorecard 正常返回 → md 含成绩单章节，且有一行 [月度成绩单] 日志。"""
    logs_dir, stub = sandbox
    monkeypatch.setattr(scorecard_mod, "build_scorecard", _fake_scorecard)

    _call()

    md = _read_review(logs_dir)
    assert "### 月度成绩单（当月 / YTD / 全归档）" in md
    # 章节落在既有内容之后（追加，不覆盖）
    assert md.index("# 排列五") < md.index("### 概率排位") < md.index("### 月度成绩单")
    assert "**告警门（连续 3 个完整月累计，逐位）**：OK" in md
    assert "> 单月数值仅供观察，不触发告警；本门只看连续 3 个完整月的合并结果。" in md

    scorecard_logs = [m for m in stub.messages("INFO") if "[月度成绩单]" in m]
    assert len(scorecard_logs) == 1, "成绩单日志应为一行"
    assert "status=OK" in scorecard_logs[0]
    # 主复盘成功日志未被破坏
    assert any("[复盘报告]" in m for m in stub.messages("INFO"))


def test_latest_review_json_keeps_md_with_scorecard(sandbox, monkeypatch):
    """latest_review.json 的 md 字段必须含成绩单（邮件复用同一份 md）。"""
    logs_dir, _stub = sandbox
    monkeypatch.setattr(scorecard_mod, "build_scorecard", _fake_scorecard)

    _call()

    payload = json.loads((logs_dir / "latest_review.json").read_text(encoding="utf-8"))
    assert payload["period"] == PERIOD
    assert "### 月度成绩单" in payload["md"]
    assert payload["hit_count"] == 3


def test_scorecard_failure_does_not_block_main_review(sandbox, monkeypatch):
    """build_scorecard 抛异常 → 不抛出、主复盘照旧写盘、仅补 warning。"""
    logs_dir, stub = sandbox

    def _boom(*_args, **_kwargs):
        raise RuntimeError("模拟成绩单崩溃")

    monkeypatch.setattr(scorecard_mod, "build_scorecard", _boom)

    _call()  # 不得抛异常

    md = _read_review(logs_dir)
    assert "# 排列五" in md
    assert "### 概率排位" in md
    assert "### 月度成绩单" not in md
    warnings = [m for m in stub.messages("WARNING") if "月度成绩单" in m]
    assert warnings, "降级必须留痕"
    assert "将缺该章节" in warnings[0]
    # 主复盘仍完成落盘
    assert any("[复盘报告]" in m for m in stub.messages("INFO"))
    assert (logs_dir / "latest_review.json").exists()


def test_scorecard_broken_payload_does_not_block(sandbox, monkeypatch):
    """成绩单返回非预期结构（None）→ 渲染降级、主复盘不受影响。"""
    logs_dir, stub = sandbox
    monkeypatch.setattr(scorecard_mod, "build_scorecard", lambda *a, **k: None)

    _call()

    md = _read_review(logs_dir)
    assert "# 排列五" in md
    # render_scorecard_md(None) 走安全降级分支，章节标题仍在
    assert "### 月度成绩单" in md
    assert any("[复盘报告]" in m for m in stub.messages("INFO"))


def test_no_production_write(sandbox):
    """所有产物只落在重定向后的 LOGS_DIR（生产 logs/ 零写入）。"""
    logs_dir, _stub = sandbox
    _call()
    produced = sorted(p.name for p in logs_dir.iterdir())
    assert produced == ["latest_review.json", f"review_{PERIOD}.md"]
