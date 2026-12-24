"""备份日志落盘的懒加载与 O-8「导入期零写入」契约回归。

b3bec09 修复了 ``auto_backup`` 在**模块导入期**创建 ``logs/backup.log`` 的问题
（pytest 仅采集 ``tests/test_fault_recovery.py`` 就会写生产目录，O-8 硬失败）。
该修复只改了生产代码，测试侧仅同步了无关的 ``test_api.py``，故本文件锁定：

1. 只导入模块不得产生任何 ``logs/`` 目录或文件；
2. ``_attach_file_handler`` 幂等——重复调用不叠加 FileHandler（否则日志重复、句柄泄漏）；
3. ``logs/`` 不可写（只读挂载/CI）时退化为仅控制台并告警，绝不阻断备份主流程。
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.utility.auto_backup import _attach_file_handler

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKUP_PY = REPO_ROOT / "scripts" / "utility" / "auto_backup.py"


def _backup_handlers() -> list[logging.FileHandler]:
    return [
        h
        for h in logging.getLogger().handlers
        if isinstance(h, logging.FileHandler) and h.baseFilename.endswith("backup.log")
    ]


@pytest.fixture(autouse=True)
def _detach_backup_handlers():
    """root logger 是进程级共享状态，测试前后都必须恢复，保证相互隔离。"""

    def _drop() -> None:
        for h in _backup_handlers():
            logging.getLogger().removeHandler(h)
            h.close()

    _drop()
    yield
    _drop()


def test_import_alone_creates_no_log_file(tmp_path):
    """O-8：仅导入模块（不实例化 BackupManager）不得写生产目录。"""
    code = f"import runpy; runpy.run_path(r'{BACKUP_PY}', run_name='import_probe')"

    subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        timeout=120,
    )

    assert not (tmp_path / "logs").exists()


def test_attach_file_handler_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    _attach_file_handler()
    _attach_file_handler()

    assert len(_backup_handlers()) == 1
    assert (tmp_path / "logs" / "backup.log").exists()


def test_attach_degrades_when_log_dir_unwritable(tmp_path, monkeypatch, caplog):
    """只读文件系统上备份必须继续跑，只降级为控制台输出。"""
    monkeypatch.chdir(tmp_path)

    class _ReadOnlyFileHandler(logging.FileHandler):
        def __init__(self, *args, **kwargs):
            raise OSError("read-only file system")

    monkeypatch.setattr(logging, "FileHandler", _ReadOnlyFileHandler)

    with caplog.at_level(logging.WARNING, logger="PL5.scripts.utility.auto_backup"):
        _attach_file_handler()  # 契约：不向外抛

    assert "备份日志文件不可用" in caplog.text
    assert _backup_handlers() == []
    assert not (tmp_path / "logs" / "backup.log").exists()
