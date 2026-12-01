"""技能校准收缩层单测（2026-12-01，AI 自主轨）。

被测对象：src.core.models.predictor_runtime（从 enhanced_predictor 抽离）。
不变式：
1) α∈(0,1) 严格单调 ⇒ Top-k 排名逐位不变（命中率不变）；
2) 过自信分布的 NLL 向均匀基线收敛；
3) enabled=false / alpha=1 / 非法值 / 异常 ⇒ 原样返回（fail-open）。
"""

import json
import os

import numpy as np
import pytest

from src.core.models import predictor_runtime as pr


def _stub(monkeypatch, cfg):
    monkeypatch.setattr(pr, "load_shrinkage_cfg", lambda: cfg)


def _overconfident():
    p = np.full(10, 0.1 / 9)
    p[3] = 0.9
    return p / p.sum()


@pytest.mark.unit
def test_shrinkage_preserves_ranking_and_normalization(monkeypatch):
    _stub(monkeypatch, {"enabled": True, "alpha": 0.1})
    src = _overconfident()
    out = pr.apply_configured_shrinkage(src)
    assert np.isclose(out.sum(), 1.0)
    assert (np.argsort(-out, kind="stable") == np.argsort(-src, kind="stable")).all()
    # 向均匀收敛：最大值下降、最小值上升
    assert out.max() < src.max()
    assert out.min() > src.min()


@pytest.mark.unit
def test_shrinkage_improves_nll_when_wrong_and_overconfident(monkeypatch):
    _stub(monkeypatch, {"enabled": True, "alpha": 0.1})
    src = _overconfident()
    out = pr.apply_configured_shrinkage(src)
    actual = 7  # 非 top-1：过自信时 NLL 很高
    assert -np.log(out[actual]) < -np.log(src[actual])


@pytest.mark.unit
def test_shrinkage_disabled_is_identity(monkeypatch):
    _stub(monkeypatch, {"enabled": False})
    src = _overconfident()
    assert np.array_equal(pr.apply_configured_shrinkage(src), src)


@pytest.mark.unit
def test_shrinkage_alpha_one_is_identity(monkeypatch):
    _stub(monkeypatch, {"enabled": True, "alpha": 1.0})
    src = _overconfident()
    assert np.array_equal(pr.apply_configured_shrinkage(src), src)


@pytest.mark.unit
@pytest.mark.parametrize("alpha", [-0.5, 0.0, 1.5, "bad"])
def test_shrinkage_invalid_alpha_fail_open(monkeypatch, alpha):
    _stub(monkeypatch, {"enabled": True, "alpha": alpha})
    src = _overconfident()
    assert np.array_equal(pr.apply_configured_shrinkage(src), src)


@pytest.mark.unit
def test_shrinkage_config_exception_fail_open(monkeypatch):
    def _boom():
        raise RuntimeError("config read failure")

    monkeypatch.setattr(pr, "load_shrinkage_cfg", _boom)
    src = _overconfident()
    assert np.array_equal(pr.apply_configured_shrinkage(src), src)


@pytest.mark.unit
def test_default_alpha_when_config_missing(monkeypatch):
    """干净克隆/缺配置节：默认启用 α=0.1（证据见 skill_benchmark）。"""
    _stub(monkeypatch, {})
    src = _overconfident()
    out = pr.apply_configured_shrinkage(src)
    expected = 0.1 * src + 0.9 / 10
    assert np.allclose(out, expected / expected.sum())


@pytest.mark.unit
def test_cfg_cache_invalidates_on_mtime_change(tmp_path, monkeypatch):
    """按 (路径, mtime_ns) 缓存：配置未变不重读，一变即失效（每位置读配置的热路径保护）。"""
    monkeypatch.setattr(pr, "REPO_ROOT", tmp_path)
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    path = cfg_dir / "scheduler_config_v8.json"

    def _write(alpha: float, ns: int) -> None:
        path.write_text(
            json.dumps(
                {"prediction_enhancements": {"probability_shrinkage": {"enabled": True, "alpha": alpha}}}
            ),
            encoding="utf-8",
        )
        os.utime(path, ns=(ns, ns))

    _write(0.05, 1_000_000_000)
    assert pr.load_shrinkage_cfg()["alpha"] == 0.05

    # 未改文件：命中缓存（读取次数不增加也无法直接观测，这里用返回值对象同一性佐证）
    assert pr.load_shrinkage_cfg() is pr.load_shrinkage_cfg()

    _write(0.2, 2_000_000_000)
    assert pr.load_shrinkage_cfg()["alpha"] == 0.2
