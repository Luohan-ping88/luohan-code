# -*- coding: utf-8 -*-
"""SSL 迁移层 v1 回归锁（2026-11-07，影子对照）。

覆盖：build/save/load 往返、新鲜度过期 fail-closed、schema/指纹损坏 fail-closed、
priors_for_position 归一化校验、compare_with_fused 已知输入手算断言、
stage 产物白名单含新文件名、影子脚本对缺失产物 exit 0。

⛔ 全部在 tmp_path 沙箱内运行（脚本经 --repo-root 指向沙箱）；
   不写 logs/ models/ data/ health/ config/ 等生产哨兵根。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import numpy as np
import pytest

from src.core.ssl_pretrain import artifact_export, migration, stage
from src.core.ssl_pretrain.config import SSLConfig
from src.core.ssl_pretrain.objective import SSLObjectiveResult

_SCRIPT = stage.PROJECT_ROOT / "scripts" / "ssl_prior_shadow.py"

# 手工构造的 5x10 边际（每行和恰为 1.0）。
_MARGINALS = [[0.1] * 10 for _ in range(5)]


def _stub_on_result():
    """最小 SSLObjectiveResult 替身（只含 artifact_export 消费的字段）。"""
    return SSLObjectiveResult(
        objective_id="f1_masked_denoise",
        representation={},
        consistency={},
        aux_stats={"marginals": _MARGINALS},
        init_state={
            "mode": "f1_masked_denoise_svd_truncated",
            "k": 8,
            "projector_shape": [50, 8],
            "projector_sha256": "b" * 64,
            "projector": [[0.0] * 8 for _ in range(50)],
            "mean": [0.1] * 50,
            "scale": [0.3] * 50,
            "svd_singular_values": [1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3],
            "note": "stub",
        },
        regularizer=0.0,
        levels=[],
    )


def _build_artifact() -> dict:
    return artifact_export.build_representation_artifact(
        on_result=_stub_on_result(),
        config=SSLConfig(),
        snapshot_sha256="a" * 64,
    )


# ---------- 1. build / save / load 往返 ----------


def test_build_save_load_roundtrip(tmp_path):
    artifact = _build_artifact()
    assert artifact["schema"] == artifact_export.SCHEMA == "ssl.representation/1.0"
    assert len(artifact["fingerprint"]) == 64
    generated = datetime.fromisoformat(artifact["generated_at"])
    assert generated.utcoffset() == timedelta(hours=8)  # ISO+08:00 口径
    # position_priors：5 位置 × 10 维、归一化、来源标注。
    assert sorted(artifact["position_priors"].keys()) == sorted(
        ["wan", "qian", "bai", "shi", "ge"]
    )
    for vec in artifact["position_priors"].values():
        assert len(vec) == 10
        assert abs(sum(vec) - 1.0) < 1e-9
    assert artifact["priors_source"] == "data_window_marginal"
    assert artifact["meta"]["objective_id"] == "f1_masked_denoise"
    assert artifact["meta"]["n_components"] == 8
    assert artifact["projector_init_state"]["projector_sha256"] == "b" * 64

    path = tmp_path / "ssl_representation.json"
    saved = artifact_export.save_artifact(artifact, path)
    assert saved == path and path.is_file()
    loaded = artifact_export.load_artifact(path, max_age_hours=48)
    assert loaded is not None
    assert loaded == artifact  # JSON 往返逐字段一致


# ---------- 2. 新鲜度过期 fail-closed ----------


def test_load_artifact_stale_returns_none(tmp_path):
    artifact = _build_artifact()
    stale = dict(artifact)
    stale["generated_at"] = (
        datetime.now(artifact_export.TZ8) - timedelta(hours=72)
    ).isoformat(timespec="seconds")
    path = tmp_path / "stale.json"
    artifact_export.save_artifact(stale, path)
    assert artifact_export.load_artifact(path, max_age_hours=48) is None
    # 窗口放宽到 100h 则可读（证明拒绝来自新鲜度而非结构）。
    assert artifact_export.load_artifact(path, max_age_hours=100) is not None


def test_load_artifact_fail_closed_on_corruption(tmp_path):
    artifact = _build_artifact()
    path = tmp_path / "ssl_representation.json"
    artifact_export.save_artifact(artifact, path)

    assert artifact_export.load_artifact(tmp_path / "missing.json") is None  # 缺文件

    bad_schema = dict(artifact, schema="ssl.representation/2.0")
    artifact_export.save_artifact(bad_schema, path)
    assert artifact_export.load_artifact(path) is None  # schema 不符

    no_fp = {k: v for k, v in artifact.items() if k != "fingerprint"}
    artifact_export.save_artifact(no_fp, path)
    assert artifact_export.load_artifact(path) is None  # 指纹缺失

    short_fp = dict(artifact, fingerprint="abcd")
    artifact_export.save_artifact(short_fp, path)
    assert artifact_export.load_artifact(path) is None  # 指纹非 64 位 hex

    path.write_text("{not json", encoding="utf-8")
    assert artifact_export.load_artifact(path) is None  # JSON 损坏

    future = dict(artifact, generated_at="2099-01-01T00:00:00+08:00")
    artifact_export.save_artifact(future, path)
    assert artifact_export.load_artifact(path) is None  # 时间戳异常回拨


# ---------- 3. priors_for_position 归一化校验 ----------


def test_priors_for_position_normalization_validation():
    priors = _build_artifact()["position_priors"]
    arr = migration.priors_for_position(priors, "wan")
    assert isinstance(arr, np.ndarray) and arr.shape == (10,)
    assert abs(float(arr.sum()) - 1.0) < 1e-9

    assert migration.priors_for_position(priors, "zhong") is None  # 未知位置
    assert migration.priors_for_position({"wan": [0.05] * 10}, "wan") is None  # 和=0.5
    assert migration.priors_for_position({"wan": [0.1] * 9}, "wan") is None  # 9 维
    assert migration.priors_for_position({"wan": [-0.2] + [0.12] * 8 + [0.04]}, "wan") is None
    assert migration.priors_for_position({"wan": "bad"}, "wan") is None
    assert migration.priors_for_position(None, "wan") is None


# ---------- 4. compare_with_fused 数值正确性（已知输入手算） ----------


def test_compare_with_fused_known_values():
    prior_vec = [0.3, 0.2, 0.15, 0.1, 0.08, 0.06, 0.05, 0.03, 0.02, 0.01]
    assert abs(sum(prior_vec) - 1.0) < 1e-12
    priors = {"wan": prior_vec}

    # 完全一致：L1=0，top8 重合=8（top8 = 数字 0–7）。
    same = migration.compare_with_fused(priors, {"wan": list(prior_vec)})
    assert same["n_positions_compared"] == 1 and not same["skipped"]
    assert same["per_position"]["wan"]["l1_distance"] == pytest.approx(0.0)
    assert same["per_position"]["wan"]["top8_overlap"] == 8

    # 手算用例：逆序融合分布。
    # L1 = 2*(0.29+0.18+0.12+0.05+0.02) = 1.32；
    # 先验 top8={0..7}，融合 top8={2..9}，重合 = {2..7} = 6。
    fused_rev = list(reversed(prior_vec))
    out = migration.compare_with_fused(priors, {"wan": fused_rev})
    assert out["per_position"]["wan"]["l1_distance"] == pytest.approx(1.32)
    assert out["per_position"]["wan"]["top8_overlap"] == 6
    assert out["per_position"]["wan"]["top8_prior"] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert out["per_position"]["wan"]["top8_fused"] == [2, 3, 4, 5, 6, 7, 8, 9]

    # 融合分布未严格归一（和=2.0）→ 防御性归一化后 L1 减半。
    scaled = migration.compare_with_fused(priors, {"wan": [v * 2 for v in fused_rev]})
    assert scaled["per_position"]["wan"]["l1_distance"] == pytest.approx(1.32)

    # 非法输入只进 skipped，不抛、不造假数据（先验侧合法，熔断在融合侧校验）。
    dirty = migration.compare_with_fused(
        {"wan": prior_vec, "qian": prior_vec, "bai": prior_vec, "shi": prior_vec},
        {
            "wan": [0.1] * 10,
            "qian": [0.2] * 9,  # 9 维
            "bai": [-0.5] + [0.15] * 9,  # 含负值
            "shi": "bad",
        },
    )
    assert set(dirty["per_position"]) == {"wan"}
    assert dirty["skipped"] == {
        "qian": "fused_shape_or_finite_invalid",
        "bai": "fused_negative",
        "shi": "fused_not_numeric",
    }
    # 先验非法 → skipped（不抛）。
    assert migration.compare_with_fused({}, {"wan": [0.1] * 10})["skipped"] == {
        "wan": "prior_invalid_or_missing"
    }


# ---------- 5. stage 产物白名单登记 ----------


def test_stage_whitelist_contains_new_filename():
    assert "ssl_representation.json" in stage.REPORT_FILE_WHITELIST
    assert stage.ARTIFACT_FILENAME == "ssl_representation.json"
    # 既有产物名不丢失（白名单是扩充而非替换）。
    assert {"control_report.json", "control_report.txt", "equivalence_proof.json"} <= set(
        stage.REPORT_FILE_WHITELIST
    )


# ---------- 6. 影子脚本：缺失产物 exit 0 ----------


def test_shadow_script_exit0_when_artifact_absent(tmp_path, monkeypatch):
    monkeypatch.delenv("PL5_SSL_REPORT_DIR", raising=False)
    # 【2026-11-07 GATE_BLOCK 修复】管道编码契约显式化：父子两侧都钉死为 UTF-8。
    # 真因：父端 `text=True` 且未给 encoding 时，CPython 3.12 用
    # subprocess._text_encoding() 按**运行环境 locale** 解码 —— 会话 env 有
    # PYTHONUTF8=1 ⇒ 'utf-8'；run_audit_clean.build_clean_env() 剥掉 PYTHONUTF8
    # ⇒ 'cp936'（实测 session='utf-8' / clean='cp936'）。而子端因
    # PYTHONIOENCODING=utf-8 输出的 JSON note 含中文，是 UTF-8 字节；cp936 的
    # _readerthread 在 fh.read() 抛 UnicodeDecodeError 后静默死亡，_stdout_buff
    # 为空，_communicate 遂返回 stdout=None（rc 仍 0、stderr 空）⇒ .splitlines() 炸。
    # 故父端 encoding="utf-8"，子端 PYTHONIOENCODING 也显式钉为 utf-8，
    # 两种 env 行为一致，不再依赖任何 ambient locale / UTF8-mode 变量。
    # ⛔ 不用 `proc.stdout or ""` 之类兜底掩盖：契约破损必须当场可见。
    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT), "--repo-root", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        timeout=120,
        env=child_env,
    )
    assert proc.returncode == 0, proc.stderr
    assert isinstance(proc.stdout, str), (
        f"子进程序列化输出必须按 utf-8 解码为 str；"
        f"管道编码契约破损时 _readerthread 静默死亡会返回 None。"
        f"实际 {type(proc.stdout).__name__}，stderr={proc.stderr!r}"
    )
    payload = json.loads(proc.stdout.splitlines()[0])
    assert payload["status"] == "ssl_artifact_absent"
    # 缺席报告也落 results/（沙箱内），便于审计留痕。
    out_dir = tmp_path / "results" / "ssl_prior_shadow"
    files = list(out_dir.glob("ssl_prior_shadow_*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8"))["status"] == "ssl_artifact_absent"


# ---------- 7. load_ssl_priors / artifact_path 路径口径 ----------


def test_load_ssl_priors_missing_and_env_override(tmp_path, monkeypatch):
    monkeypatch.delenv("PL5_SSL_REPORT_DIR", raising=False)
    assert migration.load_ssl_priors(tmp_path) is None  # 沙箱内无产物 → fail-closed

    artifact = _build_artifact()
    report_dir = tmp_path / ".tmp" / "ssl_custom"
    report_dir.mkdir(parents=True)
    monkeypatch.setenv("PL5_SSL_REPORT_DIR", ".tmp/ssl_custom")
    assert migration.artifact_path(tmp_path).name == "ssl_representation.json"
    artifact_export.save_artifact(artifact, migration.artifact_path(tmp_path))
    loaded = migration.load_ssl_priors(tmp_path)
    assert loaded is not None and loaded["fingerprint"] == artifact["fingerprint"]


# ---------- 8. admission_status：SSL 门自动裁决唯一读取口（2026-11-08 客户令）----------


def test_admission_status_pass_means_auto_admitted(tmp_path, monkeypatch):
    """PASS ⇒ ADMITTED：门过即自动准入，无需人工批准。"""
    monkeypatch.delenv("PL5_SSL_REPORT_DIR", raising=False)
    report_dir = migration.artifact_path(tmp_path).parent
    report_dir.mkdir(parents=True)
    (report_dir / "control_report.json").write_text(
        json.dumps({"final_verdict": "PASS"}), encoding="utf-8")
    assert migration.admission_status(tmp_path) == migration.ADMISSION_PASS


def test_admission_status_not_admitted_and_unknown(tmp_path, monkeypatch):
    monkeypatch.delenv("PL5_SSL_REPORT_DIR", raising=False)
    report_dir = migration.artifact_path(tmp_path).parent
    report_dir.mkdir(parents=True)
    (report_dir / "control_report.json").write_text(
        json.dumps({"final_verdict": "NOT_ADMITTED"}), encoding="utf-8")
    assert migration.admission_status(tmp_path) == migration.ADMISSION_NOT_PASS
    # 缺失 ⇒ UNKNOWN（fail-closed 按未准入处理）
    (report_dir / "control_report.json").unlink()
    assert migration.admission_status(tmp_path) == migration.ADMISSION_UNKNOWN
    # 损坏 ⇒ UNKNOWN
    (report_dir / "control_report.json").write_text("{broken", encoding="utf-8")
    assert migration.admission_status(tmp_path) == migration.ADMISSION_UNKNOWN


def test_admission_status_matches_real_production_report(tmp_path, monkeypatch):
    """门终态只由 ``control_report.json.final_verdict`` 派生（自动裁决两态 + fail-closed）。

    【2026-11-30】改在 tmp_path 构造报告真源，干净克隆不再依赖生产产物。
    """
    monkeypatch.setenv("PL5_SSL_REPORT_DIR", "reports")
    reports = tmp_path / "reports"
    reports.mkdir()
    report = reports / "control_report.json"

    report.write_text(json.dumps({"final_verdict": "PASS"}), encoding="utf-8")
    assert migration.admission_status(tmp_path) == migration.ADMISSION_PASS

    report.write_text(json.dumps({"final_verdict": "NOT_ADMITTED"}), encoding="utf-8")
    assert migration.admission_status(tmp_path) == migration.ADMISSION_NOT_PASS

    report.unlink()
    assert migration.admission_status(tmp_path) == migration.ADMISSION_UNKNOWN
