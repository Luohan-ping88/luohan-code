"""日循环接入守卫（SPEC §7 步骤0 门禁 + 客户硬约束「不改主预测/不改 29 项主链」）。

锁定四层：
- 层0 配置：默认 ``enabled=false`` / ``params_frozen=false``，未知键必须报错；
- 层1 任务图：``hewei_chain`` 已登记、依赖 send_report、默认不挂链（主链仍是 29 步）；
- 层2 处理器：fail-open（异常仅告警并 return True）；
- 层3 产物：只写 ``results/hewei_chain/``，邮件段落可读且有「辅助信号/不改预测」声明。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.app import _task_graph as tg
from src.app.auto_scheduler_v8 import AutoSchedulerV8
from src.core.hewei import params as hewei_params
from src.core.hewei.datasource import Period
from src.core.hewei.engine import run_daily, run_engine
from src.core.hewei.params import HeWeiConfigError, hewei_enabled, load_params
from src.core.hewei.report import build_email_section, read_latest, write_artifacts
from tests.hewei_support import BASE_CONFIG, planted_periods

ROOT = Path(__file__).resolve().parents[2]


def _bare_scheduler(config: dict | None = None) -> AutoSchedulerV8:
    sched = AutoSchedulerV8.__new__(AutoSchedulerV8)
    sched.config = config or {}
    sched.orchestrator = None
    sched.task_map = {}
    sched.custom_tasks = []
    sched._custom_tasks = []
    sched.workflow_enabled = False
    sched.log_status = lambda *a, **kw: None
    return sched


class TestConfigLayer:
    def test_shipped_config_is_frozen_but_not_enabled(self):
        # 2027-01-02 客户逐条确认默认参数 → params_frozen=true（允许跑验证段）；
        # 但裁决为「未检出显著规律」→ enabled 必须保持 false（不挂主链、不改主预测）。
        params = load_params()
        assert params.params_frozen is True
        assert params.enabled is False
        assert hewei_enabled() is False
        assert params.threshold_label() in {"C ≥ E", "C ≥ E − 1", "C ≥ 0.8 · E"}

    def test_shipped_config_lists_pending_customer_confirmations(self):
        raw = hewei_params.load_params().raw
        pending = raw.get("pending_customer_confirmation") or []
        assert len(pending) >= 8, "待客户确认清单必须逐项列出，不能只写一句话"

    def test_unknown_key_is_rejected(self):
        with pytest.raises(HeWeiConfigError, match="未知配置键"):
            hewei_params.params_from_mapping({**BASE_CONFIG, "gap_typo": 2})

    def test_missing_required_key_is_rejected(self):
        cfg = dict(BASE_CONFIG)
        cfg.pop("windows")
        with pytest.raises(HeWeiConfigError, match="windows"):
            hewei_params.params_from_mapping(cfg)

    def test_death_criteria_cannot_both_be_off(self):
        with pytest.raises(HeWeiConfigError, match="中断判据"):
            hewei_params.params_from_mapping(
                {**BASE_CONFIG, "death_value_mismatch": False, "death_gap_mismatch": False}
            )


class TestTaskGraphLayer:
    def test_task_is_registered_and_declared(self):
        assert "hewei_chain" in tg.REGISTRY_BY_KEY
        assert tg.REGISTRY_BY_KEY["hewei_chain"].handler == "task_hewei_chain"
        assert tg.TASK_DEPS["hewei_chain"] == ("send_report",)
        tg.validate_task_graph([*tg.MAIN_CHAIN_KEYS, "hewei_chain"])

    def test_default_chain_keeps_29_steps(self):
        sched = _bare_scheduler(json.loads(
            (ROOT / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8")
        ))
        sched._build_task_map()
        assert "hewei_chain" not in sched.custom_tasks
        assert len(sched.custom_tasks) == 29

    def test_enabled_appends_after_send_report(self, monkeypatch):
        monkeypatch.setattr(hewei_params, "hewei_enabled", lambda *a, **kw: True)
        sched = _bare_scheduler()
        sched._build_task_map()
        assert "hewei_chain" in sched.custom_tasks
        assert sched.custom_tasks.index("hewei_chain") > sched.custom_tasks.index("send_report")
        assert sched.task_dependencies["hewei_chain"] == ["send_report"]
        _disp, handler = sched.task_map["hewei_chain"]
        assert callable(handler)
        # 幂等：重复构建不重复挂链
        sched._build_task_map()
        assert sched.custom_tasks.count("hewei_chain") == 1


class TestHandlerLayer:
    def test_handler_is_fail_open_on_exception(self, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError("模拟引擎崩溃")

        monkeypatch.setattr("src.core.hewei.engine.run_daily", _boom)
        sched = _bare_scheduler()
        assert sched.task_hewei_chain() is True

    def test_handler_returns_true_when_disabled(self):
        # 真实配置默认关闭：不得读数据、不得写产物，返回值必须为 True（不阻断主链）
        sched = _bare_scheduler()
        assert sched.task_hewei_chain() is True


class TestArtifactLayer:
    def test_only_results_subdir_is_written(self, tmp_path):
        report = run_engine(planted_periods(360), hewei_params.params_from_mapping(BASE_CONFIG))
        out_root = tmp_path / "out"
        paths = write_artifacts(report, root=out_root)
        created = sorted(p.name for p in (out_root / "hewei_chain").iterdir())
        assert "latest.json" in created
        assert any(name.endswith("_chains.jsonl") for name in created)
        assert any(name.endswith("_report.json") for name in created)
        # 只写 results/hewei_chain/，不得产生 models/ 等任何旁路目录
        assert sorted(p.name for p in out_root.iterdir()) == ["hewei_chain"]
        assert paths["latest"].endswith("latest.json")

    def test_latest_roundtrip_and_email_section(self, tmp_path):
        report = run_engine(planted_periods(360), hewei_params.params_from_mapping(BASE_CONFIG))
        write_artifacts(report, root=tmp_path)
        latest = read_latest(tmp_path)
        assert latest and latest["conclusion"] == "有效规律"
        section = build_email_section(latest)
        assert "裁决" in section
        assert "不构成投注建议" in section
        assert "排除力度" in section

    def test_read_latest_tolerates_missing_file(self, tmp_path):
        assert read_latest(tmp_path) is None
        section = build_email_section({})
        assert section == ""


class TestRunDailyEndToEnd:
    def _write_inputs(self, tmp_path: Path) -> tuple[Path, Path]:
        import yaml

        cfg_path = tmp_path / "hewei_chain.yaml"
        cfg_path.write_text(
            yaml.safe_dump(
                {**BASE_CONFIG, "enabled": True, "params_frozen": True},
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        csv_path = tmp_path / "synthetic.csv"
        lines = ["period,wan,qian,bai,shi,ge"]
        for period in planted_periods(360):
            lines.append(
                ",".join([str(period.issue), *[str(d) for d in period.digits]])
            )
        csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return cfg_path, csv_path

    def test_enabled_run_writes_results_and_returns_ok(self, tmp_path):
        cfg_path, csv_path = self._write_inputs(tmp_path)
        out_root = tmp_path / "out"
        result = run_daily(config_path=cfg_path, data_path=csv_path, root=out_root)
        assert result["status"] == "OK"
        assert Path(result["paths"]["latest"]).exists()
        assert Path(result["paths"]["chains"]).exists()

    def test_disabled_run_is_a_noop(self, tmp_path):
        import yaml

        cfg_path = tmp_path / "hewei_chain.yaml"
        cfg_path.write_text(
            yaml.safe_dump({**BASE_CONFIG, "enabled": False, "params_frozen": False}),
            encoding="utf-8",
        )
        result = run_daily(config_path=cfg_path, data_path=tmp_path / "absent.csv", root=tmp_path)
        assert result["status"] == "DISABLED"
        assert result["paths"] == {}
        assert not (tmp_path / "hewei_chain").exists()

    def test_config_error_is_fail_open(self, tmp_path):
        cfg_path = tmp_path / "hewei_chain.yaml"
        cfg_path.write_text("enabled: true\n", encoding="utf-8")  # 缺必填项
        result = run_daily(config_path=cfg_path, data_path=tmp_path / "absent.csv", root=tmp_path)
        assert result["status"] == "CONFIG_ERROR"
        assert result["paths"] == {}


class TestDataValidation:
    def test_anomalies_are_recorded_not_filled(self):
        from src.core.hewei.datasource import periods_from_rows

        rows = [
            {"period": "100", "wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
            {"period": "101", "wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": None},
            {"period": "100", "wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
            {"period": "99", "wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
            {"period": "102", "wan": 11, "qian": 2, "bai": 3, "shi": 4, "ge": 5},
        ]
        periods, anomalies = periods_from_rows(rows)
        assert [p.issue for p in periods] == [100]
        reasons = {a["reason"] for a in anomalies}
        assert "号码缺失或越界" in reasons
        assert "期号重复" in reasons
        assert "期号非递增" in reasons

    def test_period_dataclass_is_frozen(self):
        period = Period(issue=1, digits=(1, 2, 3, 4, 5))
        with pytest.raises(Exception):
            period.issue = 2  # type: ignore[misc]
