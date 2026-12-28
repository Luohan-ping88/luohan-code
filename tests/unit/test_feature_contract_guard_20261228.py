"""特征契约守卫回归锁（2026-12-28 观测审计 P0）。

事故：训练前动态特征验证（候选 select_top=50/100）把探索结果写回
``models/best_feature_config.json``，生产契约 171 被覆盖，连带 pkl 契约与
两条单测失败；OC 自动晋升清单也允许双门通过后无人工覆盖该文件。

本锁固定：
1. 契约配置只能由白名单来源写入，且必须与契约列数一致；
2. 探索候选只写 ``models/feature_exploration.json``；
3. 被污染的运行态可一键修复（``.ocbak`` 备份 + 原值留档）；
4. OC 双门 EDGE 对 ``best_feature_config`` 只排队、不落盘。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import src.core.features.contract_guard as cg


@pytest.fixture()
def dirs(tmp_path, monkeypatch):
    models = tmp_path / "models"
    logs = tmp_path / "logs"
    models.mkdir()
    logs.mkdir()
    monkeypatch.setattr(cg, "MODELS_DIR", models)
    monkeypatch.setattr(cg, "LOGS_DIR", logs)
    return models, logs


def _write_best(models: Path, select_top: int) -> Path:
    p = models / "best_feature_config.json"
    p.write_text(
        json.dumps(
            {
                "best_config": {
                    "select_top": select_top,
                    "feature_selection_method": "rfe",
                },
                "last_updated": "2026-12-28T04:11:00+08:00",
            }
        ),
        encoding="utf-8",
    )
    return p


class TestContractResolve:
    def test_default_contract_is_171(self, dirs):
        assert cg.expected_contract_count() == 171
        cfg = cg.resolve_contract_config()
        assert cfg["select_top"] == 171
        assert cfg["contract_feature_count"] == 171
        assert cfg["feature_selection_method"] == "rfe"

    def test_feature_version_wins_over_default(self, dirs):
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "latest.json").write_text(
            json.dumps({"version_id": "v1", "feature_cols": [f"f{i}" for i in range(171)]}),
            encoding="utf-8",
        )
        assert cg.expected_contract_count() == 171
        assert cg.resolve_contract_config()["source"] == "feature_version"

    def test_polluted_50_version_is_ignored(self, dirs):
        """F: 事故：latest.json/v*.json 的 feature_count/cols 全是 50（历史污染）。

        特征版本只有在列数等于契约目标（171）时才是权威；50 必须被忽略，
        契约解析回退 171，且污染清单可审计。
        """
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "latest.json").write_text(
            json.dumps({"version_id": "bad", "feature_count": 50,
                        "feature_cols": [f"f{i}" for i in range(50)]}),
            encoding="utf-8",
        )
        (vdir / "v20261228.json").write_text(
            json.dumps({"version_id": "bad2", "feature_count": 50,
                        "feature_cols": [f"f{i}" for i in range(50)]}),
            encoding="utf-8",
        )
        assert cg.load_contract_feature_count() is None
        cfg = cg.resolve_contract_config()
        assert cfg["select_top"] == 171
        assert cfg["source"] == "default_contract"
        assert cfg["version_ignored"] is True
        report = cg.version_pollution_report()
        assert len(report) == 2
        assert all("< 契约 171" in r["reason"] for r in report)

    def test_version_with_declared_count_mismatch_is_polluted(self, dirs):
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "latest.json").write_text(
            json.dumps({"feature_count": 50,
                        "feature_cols": [f"f{i}" for i in range(171)]}),
            encoding="utf-8",
        )
        assert cg.load_contract_feature_count() is None
        report = cg.version_pollution_report()
        assert report and "不一致" in report[0]["reason"]

    def test_lock_and_history_are_not_versions(self, dirs):
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "CONTRACT_LOCK.json").write_text(
            json.dumps({"feature_config": {"select_top": 171}}), encoding="utf-8"
        )
        (vdir / "history.json").write_text("[]", encoding="utf-8")
        assert cg.version_pollution_report() == []
        assert cg.quarantine_polluted_versions() == []
        assert (vdir / "CONTRACT_LOCK.json").exists()

    def test_polluted_best_config_never_defines_contract(self, dirs):
        """契约由特征版本/默认 171 决定，绝不采信 best_feature_config 的 50。"""
        models, _ = dirs
        _write_best(models, 50)
        assert cg.resolve_contract_config()["select_top"] == 171


class TestContractValidation:
    def test_171_is_aligned(self):
        assert cg.is_contract_aligned(
            {"select_top": 171, "feature_selection_method": "rfe"}
        )

    def test_50_is_rejected(self):
        errs = cg.validate_contract_config(
            {"select_top": 50, "feature_selection_method": "rfe"}
        )
        assert errs and "50" in errs[0] and "171" in errs[0]

    def test_none_and_bad_method_rejected(self):
        errs = cg.validate_contract_config(
            {"select_top": None, "feature_selection_method": "all"}
        )
        assert len(errs) == 2

    def test_declared_count_mismatch_rejected(self):
        errs = cg.validate_contract_config(
            {
                "select_top": 171,
                "feature_selection_method": "rfe",
                "contract_feature_count": 50,
            }
        )
        assert errs and "contract_feature_count" in errs[0]


class TestGuardedWrite:
    def test_exploration_candidate_is_not_written_to_contract(self, dirs):
        models, logs = dirs
        _write_best(models, 171)
        out = cg.save_contract_config(
            {"select_top": 50, "feature_selection_method": "rfe"},
            source="feature_version_promotion",
        )
        assert out["saved"] is False
        assert out["exploration_path"]
        assert (models / cg.EXPLORATION_FILENAME).exists()
        # 契约文件仍是 171
        assert cg.read_best_config(models)["select_top"] == 171
        assert not (logs / "best_feature_config.json").exists()

    def test_non_whitelisted_source_rejected(self, dirs):
        out = cg.save_contract_config(
            {"select_top": 171, "feature_selection_method": "rfe"},
            source="dynamic_validation",
        )
        assert out["saved"] is False
        assert not (dirs[0] / "best_feature_config.json").exists()

    def test_contract_write_has_provenance_and_backup(self, dirs):
        models, logs = dirs
        _write_best(models, 171)
        out = cg.save_contract_config(
            {"select_top": 171, "feature_selection_method": "rfe"},
            source="feature_version_promotion",
            promoted_by="test",
        )
        assert out["saved"] is True
        best = cg.read_best_config(models)
        assert best["contract_feature_count"] == 171
        assert best["source"] == "feature_version_promotion"
        assert best["promoted_by"] == "test"
        assert (models / "best_feature_config.json.ocbak").exists()
        assert (logs / "best_feature_config.json").exists()


class TestRepair:
    def test_repair_polluted_state_restores_171(self, dirs):
        models, logs = dirs
        _write_best(models, 50)
        res = cg.repair_contract_state(reason="unit_test")
        assert res["repaired"] is True
        assert res["before"]["select_top"] == 50
        assert res["after"]["select_top"] == 171
        assert res["backup"], "修复前必须留 .ocbak 备份"
        exp = json.loads((models / cg.EXPLORATION_FILENAME).read_text(encoding="utf-8"))
        assert exp["candidate"]["select_top"] == 50, "被替换的探索值必须留档"
        assert cg.read_best_config(models)["select_top"] == 171

    def test_repair_is_idempotent(self, dirs):
        models, _ = dirs
        _write_best(models, 171)
        res = cg.repair_contract_state()
        assert res["repaired"] is False
        assert res["before"]["select_top"] == 171

    def test_repair_quarantines_polluted_versions_even_if_best_is_171(self, dirs):
        """F: 的核心假阴性：best=171 但版本全是 50，旧 repair 返回 false。"""
        models, _ = dirs
        _write_best(models, 171)
        vdir = models / "feature_versions"
        vdir.mkdir()
        for name in ("latest.json", "v20261227.json", "v20261228.json"):
            (vdir / name).write_text(
                json.dumps({"version_id": name, "feature_count": 50,
                            "feature_cols": [f"f{i}" for i in range(50)]}),
                encoding="utf-8",
            )
        res = cg.repair_contract_state(reason="unit_polluted_versions")
        assert res["repaired"] is True
        assert len(res["quarantined"]) == 3
        assert not (vdir / "latest.json").exists()
        assert list((vdir / "quarantine").glob("latest.*.json"))
        reg = json.loads((vdir / "pollution_registry.json").read_text(encoding="utf-8"))
        assert len(reg["entries"]) == 3
        assert reg["entries"][0]["contract_target"] == 171
        assert cg.resolve_contract_config()["select_top"] == 171

    def test_quarantine_does_not_move_compliant_versions(self, dirs):
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "latest.json").write_text(
            json.dumps({"feature_cols": [f"f{i}" for i in range(171)]}),
            encoding="utf-8",
        )
        assert cg.quarantine_polluted_versions() == []
        assert (vdir / "latest.json").exists()


class TestDynamicValidatorExplorationMode:
    def test_exploration_only_does_not_touch_contract_file(self, dirs, monkeypatch):
        models, logs = dirs
        import src.core.features.dynamic_validator as dv

        monkeypatch.setattr(dv, "MODELS_DIR", models)
        monkeypatch.setattr(dv, "LOGS_DIR", logs)
        monkeypatch.setattr(dv, "load_contract_lock", lambda: None)

        validator = dv.DynamicFeatureValidator.__new__(dv.DynamicFeatureValidator)
        validator.validation_history = []
        validator.collector = type("C", (), {"update_data": lambda self: object()})()
        monkeypatch.setattr(
            validator,
            "find_best_feature_combination",
            lambda df=None: {"select_top": 50, "feature_selection_method": "rfe"},
        )

        out = validator.validate_and_update_features(exploration_only=True)
        assert out["success"] is True and out["exploration"] is True
        assert out["best_config"]["select_top"] == 50
        assert not (models / "best_feature_config.json").exists(), (
            "探索模式不得写契约文件"
        )
        assert not (logs / "best_feature_config.json").exists()


class TestOcPromotionGate:
    def test_best_feature_config_requires_human_confirmation(self, tmp_path, monkeypatch):
        from src.core.observability import oc_control

        monkeypatch.setattr(
            oc_control,
            "_run_double_gate",
            lambda actuator, effect_data, **kw: {
                "passed": True,
                "verdict": "EDGE_DETECTED",
                "signal_gate": {"verdict": "EDGE"},
                "admission_gate": {"verdict": "EDGE"},
                "classification": {"overall": "EDGE"},
            },
            raising=True,
        )
        monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
        res = oc_control.apply_promotion(
            actuator="best_feature_config",
            effect_data={"pairs": [(1, 0.5, {"wan": 1})], "paired_diffs": [0.1]},
            repo_root=tmp_path,
            promotion_payload={"proposed": {"select_top": 50}},
        )
        assert res["production_applied"] is False
        assert not (tmp_path / "models" / "best_feature_config.json").exists()
        pending = list((tmp_path / "models" / "pending_promotions").glob("*.json"))
        assert pending, "双门通过后应排队等待人工确认"
        ledger = tmp_path / "logs" / "oc_promotion_ledger.jsonl"
        row = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
        assert row["requires_human_confirmation"] is True

    def test_best_hyperparams_still_auto_applies(self, tmp_path, monkeypatch):
        from src.core.observability import oc_control

        monkeypatch.setattr(
            oc_control,
            "_run_double_gate",
            lambda actuator, effect_data, **kw: {
                "passed": True,
                "verdict": "EDGE_DETECTED",
                "classification": {"overall": "EDGE"},
            },
            raising=True,
        )
        monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
        res = oc_control.apply_promotion(
            actuator="best_hyperparams",
            effect_data={"pairs": [(1, 0.5, {"wan": 1})], "paired_diffs": [0.1]},
            repo_root=tmp_path,
            promotion_payload={"proposed": {"lr": 0.01}},
        )
        assert res["production_applied"] is True
        assert (tmp_path / "models" / "best_hyperparams.json").exists()


# ─────────────────────────────────────────── 2026-12-28 补全：解析/校验容错
class TestContractParsingRobustness:
    """4c43e90 新增解析路径的容错锁：配置/版本/声明文件损坏时必须退默认 171，
    既不能崩，也不能把坏数据当契约（否则 50 列污染会再次静默通过）。"""

    def test_contract_target_falls_back_when_ssl_bridge_corrupt(
        self, tmp_path, monkeypatch, caplog
    ):
        (tmp_path / "config").mkdir()
        (tmp_path / "config" / "ssl_bridge.json").write_text("{bad", encoding="utf-8")
        monkeypatch.setattr(cg, "_repo_root", lambda: tmp_path)

        with caplog.at_level("WARNING"):
            assert cg.contract_target_count() == 171
        assert "171" in caplog.text

    def test_contract_target_is_monotonic(self, tmp_path, monkeypatch):
        """显式契约可抬高目标，但任何配置都不能把目标下调到 171 以下。"""
        cfg = tmp_path / "config" / "ssl_bridge.json"
        cfg.parent.mkdir()
        monkeypatch.setattr(cg, "_repo_root", lambda: tmp_path)

        cfg.write_text(json.dumps({"require_contract_cols": 200}), encoding="utf-8")
        assert cg.contract_target_count() == 200
        cfg.write_text(json.dumps({"require_contract_cols": 50}), encoding="utf-8")
        assert cg.contract_target_count() == 171

    @pytest.mark.parametrize(
        ("data", "exp_count", "exp_reason"),
        [
            ({"feature_count": "abc", "feature_cols": ["a", "b"]}, 2, "非整数"),
            ({}, None, "缺少"),
            ({"feature_count": None}, None, "缺少"),
            ({"feature_count": "abc"}, None, "非整数"),
        ],
    )
    def test_version_feature_count_shapes(self, data, exp_count, exp_reason):
        count, reason = cg._version_feature_count(data)
        assert count == exp_count
        assert reason and exp_reason in reason

    def test_pollution_report_surfaces_unreadable_and_non_object(self, dirs):
        """坏 JSON / 顶层非对象必须进清单（可审计），不得静默跳过。"""
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "broken.json").write_text("{bad", encoding="utf-8")
        (vdir / "list.json").write_text("[]", encoding="utf-8")

        reasons = {
            Path(r["file"]).name: r["reason"] for r in cg.version_pollution_report()
        }
        assert "解析失败" in reasons["broken.json"]
        assert "顶层不是对象" in reasons["list.json"]

    def test_pollution_report_flags_over_target(self, dirs):
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "latest.json").write_text(
            json.dumps({"feature_cols": [f"f{i}" for i in range(200)]}),
            encoding="utf-8",
        )
        report = cg.version_pollution_report()
        assert report and "≠ 契约 171" in report[0]["reason"]

    @pytest.mark.parametrize("content", ["{bad", "[1, 2]"])
    def test_corrupt_latest_falls_back_to_171(self, dirs, content):
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "latest.json").write_text(content, encoding="utf-8")

        assert cg.load_contract_feature_count() is None
        cfg = cg.resolve_contract_config()
        assert cfg["select_top"] == 171
        assert cfg["version_ignored"] is True

    def test_quarantine_tolerates_corrupt_registry(self, dirs):
        """修复路径本身必须可重入：旧登记表损坏不能阻断隔离动作。"""
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        (vdir / "latest.json").write_text(
            json.dumps({"feature_cols": [f"f{i}" for i in range(50)]}),
            encoding="utf-8",
        )
        (vdir / "pollution_registry.json").write_text("{bad", encoding="utf-8")

        moved = cg.quarantine_polluted_versions()

        assert len(moved) == 1
        reg = json.loads((vdir / "pollution_registry.json").read_text(encoding="utf-8"))
        assert reg["schema"] == "pl5.feature_version_pollution/1.0"
        assert len(reg["entries"]) == 1

    def test_quarantine_keeps_file_when_move_fails(self, dirs, monkeypatch):
        """移动失败只能放弃该条并保留原文件，绝不能让修复整体抛错。"""
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        polluted = vdir / "latest.json"
        polluted.write_text(
            json.dumps({"feature_cols": [f"f{i}" for i in range(50)]}),
            encoding="utf-8",
        )

        def _boom(*_a, **_k):
            raise OSError("file in use")

        monkeypatch.setattr(cg.shutil, "move", _boom)

        assert cg.quarantine_polluted_versions() == []
        assert polluted.exists()

    def test_validate_rejects_non_mapping_and_non_int_fields(self):
        assert cg.validate_contract_config(None) == ["配置不是映射(dict)"]

        errs = cg.validate_contract_config({"select_top": "abc"}, expected=171)
        assert any("select_top 非整数" in e for e in errs)

        errs = cg.validate_contract_config(
            {"select_top": 171, "contract_feature_count": "abc"}, expected=171
        )
        assert any("contract_feature_count 非整数" in e for e in errs)

    @pytest.mark.parametrize("content", ["{bad", "[]", '{"best_config": 5}'])
    def test_read_best_config_tolerates_bad_shapes(self, dirs, content):
        """契约声明文件损坏时 repair 只能当作“无声明”，不得抛错阻断修复。"""
        models, _ = dirs
        (models / "best_feature_config.json").write_text(content, encoding="utf-8")
        assert cg.read_best_config() is None

    def test_read_best_config_missing_returns_none(self, dirs):
        models, _ = dirs
        assert cg.read_best_config(models / "not_created") is None

    def test_quarantine_second_run_appends_to_registry(self, dirs):
        """隔离可多次执行：新一轮污染必须追加，不得覆盖上一轮留档。"""
        models, _ = dirs
        vdir = models / "feature_versions"
        vdir.mkdir()
        bad = {"feature_cols": [f"f{i}" for i in range(50)]}

        (vdir / "latest.json").write_text(json.dumps(bad), encoding="utf-8")
        assert len(cg.quarantine_polluted_versions()) == 1
        (vdir / "v2.json").write_text(json.dumps(bad), encoding="utf-8")
        assert len(cg.quarantine_polluted_versions()) == 1

        reg = json.loads((vdir / "pollution_registry.json").read_text(encoding="utf-8"))
        assert len(reg["entries"]) == 2
        assert reg["schema"] == "pl5.feature_version_pollution/1.0"
