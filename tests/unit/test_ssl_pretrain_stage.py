# -*- coding: utf-8 -*-
"""回归锁：离线阶段 off 臂零成本 / 产物白名单 / 显式异常 / 结果字段。

覆盖：关闭臂 ``active=False`` 且 ``online_delta_s==0.0``、干净解释器里
不 import 重模块、产物只落 ``.tmp/``、统计设施缺失与未预期失败显式抛
``SSLStageError``、``StageResult`` 字段与 ``to_dict()`` 完整性。

⛔ O-8：所有断言只读；子进程只做 import 边界探测；
不写 logs/ models/ data/ config/。
"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import fields, replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.ssl_pretrain.config import (  # noqa: E402
    PROJECT_ROOT,
    SSLContractViolation,
    SSLStageError,
    resolve_config,
)
from src.core.ssl_pretrain.stage import (  # noqa: E402
    SSLPretrainStage,
    StageResult,
    _assert_tmp_root,
    run_ssl_pretrain_stage,
)
import src.core.ssl_pretrain.stage as stage_mod  # noqa: E402


class TestOffArmZeroCost:
    """总开关关闭 ⇒ 立即返回、零在线增量、不读数据。"""

    def test_off_arm_returns_inactive_with_zero_online_delta(self):
        cfg = resolve_config(env={})
        assert cfg.is_active() is False
        result = run_ssl_pretrain_stage(cfg, "__definitely_missing__.csv")
        assert isinstance(result, StageResult)
        assert result.active is False
        assert result.online_delta_s == 0.0
        assert result.elapsed_offline_s == 0.0
        assert result.control_report is None
        assert result.report_path == ""
        assert result.verdict == "NOT_ADMITTED"
        assert result.exit_code == 0
        assert "未读数据" in result.message

    def test_off_arm_does_not_import_heavy_modules(self):
        """在干净子进程里验证 import 边界（pytest 进程本身已加载 numpy）。"""
        script = (
            "import json, sys;"
            "from src.core.ssl_pretrain.config import resolve_config;"
            "from src.core.ssl_pretrain.stage import run_ssl_pretrain_stage;"
            "r = run_ssl_pretrain_stage(resolve_config(env={}), '__missing__.csv');"
            "heavy = [m for m in "
            "('numpy','pandas','sklearn','statsmodels','scipy',"
            "'torch','tensorflow','imblearn') if m in sys.modules];"
            "print(json.dumps({'heavy': heavy, 'active': r.active, "
            "'online_delta_s': r.online_delta_s}))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        assert payload["heavy"] == []
        assert payload["active"] is False
        assert payload["online_delta_s"] == 0.0

    def test_package_top_level_is_lazy_and_lightweight(self):
        """顶层包入口同样不得拖入重模块（PEP 562 惰性导出）。"""
        script = (
            "import json, sys;"
            "import src.core.ssl_pretrain as pkg;"
            "heavy = [m for m in "
            "('numpy','pandas','sklearn','statsmodels','scipy',"
            "'torch','tensorflow','imblearn') if m in sys.modules];"
            "print(json.dumps({'heavy': heavy, 'version': pkg.__version__}))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        assert payload["heavy"] == []
        assert payload["version"] == "1.0.0"


class TestArtifactsUnderTmp:
    """产物根只在 ``.tmp/``；4 个生产根一律拒绝。"""

    def test_report_root_is_under_tmp_and_passes_assertion(self):
        cfg = resolve_config(env={"PL5_SSL_REPORT_DIR": ".tmp/ssl_qa_stage_probe/"})
        root = cfg.report_root()
        assert root.is_relative_to((PROJECT_ROOT / ".tmp").resolve())
        _assert_tmp_root(root)

    @pytest.mark.parametrize("bad", ["logs", "models", "data", "config"])
    def test_assert_tmp_root_rejects_production_roots(self, bad):
        with pytest.raises(SSLContractViolation):
            _assert_tmp_root(PROJECT_ROOT / bad)

    @pytest.mark.parametrize("bad", ["logs", "models", "data", "config"])
    def test_equivalence_proof_rejects_production_roots(self, bad):
        from scripts.verify_ssl_equivalence import build_equivalence_proof

        with pytest.raises(RuntimeError, match="越出 .tmp 白名单"):
            build_equivalence_proof(bad)


class TestExplicitErrors:
    """任何失败都必须显式抛错并保留 cause，禁止静默降级。"""

    def test_missing_statistical_facility_raises_ssl_stage_error(
        self, tmp_path, monkeypatch
    ):
        from src.core.ssl_pretrain.stats import StatAdapter

        monkeypatch.setattr(sys, "path", list(sys.path))
        with pytest.raises(SSLStageError, match="禁止静默降级"):
            StatAdapter(root=tmp_path)

    def test_unexpected_failure_is_wrapped_with_cause(self, monkeypatch):
        cfg = replace(resolve_config(env={}), pretrain_enabled=True)

        def boom(*args, **kwargs):
            raise ValueError("synthetic failure")

        monkeypatch.setattr(stage_mod, "_run_active", boom)
        with pytest.raises(SSLStageError, match="离线阶段执行失败") as info:
            run_ssl_pretrain_stage(cfg, "x.csv")
        assert isinstance(info.value.__cause__, ValueError)

    def test_contract_violation_propagates_unchanged(self, monkeypatch):
        cfg = replace(resolve_config(env={}), pretrain_enabled=True)

        def violation(*args, **kwargs):
            raise SSLContractViolation("synthetic contract break")

        monkeypatch.setattr(stage_mod, "_run_active", violation)
        with pytest.raises(SSLContractViolation):
            run_ssl_pretrain_stage(cfg, "x.csv")


class TestStageResultContract:
    """``StageResult`` 字段与 JSON 摘要必须完整。"""

    def test_dataclass_fields_are_complete(self):
        expected = {
            "active", "elapsed_offline_s", "online_delta_s", "report_path",
            "verdict", "exit_code", "arm", "message", "control_report",
        }
        assert {f.name for f in fields(StageResult)} == expected

        result = run_ssl_pretrain_stage(resolve_config(env={}), "x.csv")
        payload = result.to_dict()
        assert payload["has_control_report"] is False
        assert payload["online_delta_s"] == 0.0
        assert set(payload) == {
            "active", "elapsed_offline_s", "online_delta_s", "report_path",
            "verdict", "exit_code", "arm", "message", "has_control_report",
        }

    def test_stage_object_delegates_to_module_entry(self):
        result = SSLPretrainStage(
            resolve_config(env={}), csv_path="x.csv"
        ).run()
        assert result.active is False
        assert result.online_delta_s == 0.0
