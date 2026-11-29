# -*- coding: utf-8 -*-
"""坏模型回滚链验收（M3-T7，V-R3-4；SDD Spec v2.1 §5.2）。

全 tmp_path 隔离，不触生产 models/。覆盖：损坏注入 → 完整性校验失败 →
rollback_to_backup 恢复 → 校验转绿 → 变更日志留痕（影响分析链路）；
另覆盖回滚前自动备份、路径穿越拒绝、缺失备份拒绝、checksum 篡改检测。
"""

from __future__ import annotations

import pickle

import pytest

from src.core.models.model_version_manager import MODEL_FILENAME, ModelVersionManager


def _v10_state(feature_cols: list[str], trained_period: str) -> dict:
    return {
        "stacking": {"wan": {"mock": True}},
        "hmm_models": {"wan": {"mock": True}},
        "copula_model": {"mock": True},
        "bsts_models": {"wan": {"mock": True}},
        "feature_cols": list(feature_cols),
        "is_trained": True,
        "weights": {"stacking": 0.2},
        "trained_period": trained_period,
    }


@pytest.fixture()
def vm(tmp_path) -> ModelVersionManager:
    return ModelVersionManager(tmp_path)


@pytest.fixture()
def good_model_file(tmp_path, vm) -> dict:
    """写入合法 V10.0 模型文件并返回其 state。"""
    state = vm.wrap_v10_format(_v10_state(["a", "b"], "2026251"))
    (tmp_path / MODEL_FILENAME).write_bytes(pickle.dumps(state))
    return state


def test_backup_then_corrupt_then_rollback(tmp_path, vm, good_model_file):
    backup_name = vm.create_backup()
    assert backup_name, "备份创建应成功"

    # 注入损坏：非法字节（不可加载）
    (tmp_path / MODEL_FILENAME).write_bytes(b"corrupted-not-a-pickle")
    bad = vm.validate_model_integrity()
    assert bad["valid"] is False

    # 回滚 → 恢复 + 校验转绿
    assert vm.rollback_to_backup(backup_name) is True
    ok = vm.validate_model_integrity()
    assert ok["valid"] is True, f"回滚后应恢复: {ok['errors']}"
    assert ok["checksum_match"] is True
    with open(tmp_path / MODEL_FILENAME, "rb") as f:
        restored = pickle.load(f)
    assert restored["feature_cols"] == good_model_file["feature_cols"]
    assert restored["trained_period"] == good_model_file["trained_period"]


def test_rollback_records_change_log(tmp_path, vm, good_model_file):
    backup_name = vm.create_backup()
    (tmp_path / MODEL_FILENAME).write_bytes(pickle.dumps({"broken": True}))
    vm.rollback_to_backup(backup_name)
    history = vm.get_version_history()
    rollback_entries = [h for h in history if h.get("operation") == "rollback"]
    assert rollback_entries, "回滚必须留变更日志（影响分析链路）"
    assert backup_name in rollback_entries[-1]["description"]


def test_rollback_auto_backups_corrupt_current(tmp_path, vm, good_model_file):
    backup_name = vm.create_backup()
    (tmp_path / MODEL_FILENAME).write_bytes(b"corrupted-not-a-pickle")
    before = {b["filename"] for b in vm.list_backups()}
    assert vm.rollback_to_backup(backup_name) is True
    after = {b["filename"] for b in vm.list_backups()}
    new_backups = after - before
    assert new_backups, "回滚前应自动备份当前(坏)版本留痕"


def test_checksum_tamper_detected(tmp_path, vm, good_model_file):
    """可加载但被篡改的模型：checksum 失配必须被捕获（静默成功零容忍）。"""
    tampered = dict(good_model_file)
    tampered["feature_cols"] = ["a", "b", "rogue"]
    (tmp_path / MODEL_FILENAME).write_bytes(pickle.dumps(tampered))
    result = vm.validate_model_integrity()
    assert result["checksum_match"] is False
    assert result["valid"] is False


def test_reject_path_traversal(tmp_path, vm, good_model_file):
    assert vm.create_backup()  # 确保有备份存在
    assert vm.rollback_to_backup("../../evil.pkl") is False


def test_reject_missing_backup(tmp_path, vm, good_model_file):
    assert vm.rollback_to_backup("backup_99999999_999999.pkl") is False


def test_backup_count_capped(tmp_path, vm, good_model_file):
    for _ in range(7):  # MAX_BACKUP_COUNT=5
        vm.create_backup()
    assert len(vm.list_backups()) <= 5
