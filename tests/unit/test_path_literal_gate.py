"""盘符字面量棘轮门（P2-3）的单元测试：只挡新增，不要求减少。"""

from __future__ import annotations

from pathlib import Path

from scripts.lint import path_literal_gate as plg


def test_path_literal_gate_ratchet(tmp_path: Path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    f = src / "a.py"
    f.write_text('P = "F:/PL5/data"\n', encoding="utf-8")
    monkeypatch.setattr(plg, "ROOT", tmp_path)
    monkeypatch.setattr(plg, "SCAN_DIRS", ("src",))
    monkeypatch.setattr(plg, "BASELINE", tmp_path / "baseline.json")

    assert plg.snapshot() == 0
    assert plg.check() == 0

    f.write_text('P = "F:/PL5/data"\nQ = "F:/PL5/models"\n', encoding="utf-8")
    assert plg.check() == 1  # 数量增长必须拦住

    f.write_text('P = "data/raw"\n', encoding="utf-8")
    assert plg.check() == 0  # 减少不需要改基线
