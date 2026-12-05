"""工作目录边界护栏的单元测试。"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "workdir_boundary", ROOT / "scripts" / "guard" / "workdir_boundary.py"
)
boundary = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(boundary)


def test_cloud_root_passes():
    assert boundary.check(ROOT, []) == []


def test_wrong_root_rejected(tmp_path):
    errors = boundary.check(tmp_path, [])
    assert any(e.startswith("wrong_root") for e in errors)


def test_path_escaping_root_rejected():
    errors = boundary.check(ROOT, ["../PL5/main.py"])
    assert any(e.startswith("outside_root") for e in errors)


def test_local_workspace_path_rejected():
    errors = boundary.check(ROOT, ["F:\\PL5\\main.py"])
    assert any(e.startswith("local_workspace") for e in errors)
