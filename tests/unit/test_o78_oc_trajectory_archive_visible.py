"""O-78 回归锁：OC 轨迹「预测档案解析失败」不得静默。

背景（`src/core/observability/oc_trajectory.py::build_trajectory`）：
    原实现在档案 JSON 解析失败时 `except Exception: pass`，`predicted` 退化为空集，
    而下游 `has_prediction = (p in predicted) if predicted else None` 会把
    **档案损坏**与**未提供档案 / 档案为空**混为一谈，一律输出 None。
    OC 覆盖率指标因此被静默压低，且调用方零提示——典型的「静默成功/静默失败」。

修复后契约（**加法，不改语义**）：
    * `has_prediction` 计算方式一字未动（True / False / None 语义不变）
    * 新增 `archive_source` 三态：`{path, given, readable, error}`
    * 解析失败 ⇒ `readable=False` + `error` 带异常类型与原因；成功 ⇒ `readable=True`
    * 未提供档案 ⇒ `readable=None`（保持"未尝试"与"失败"可区分）

守卫纪律（对已有教训）：
    * 断言**行为**（输出字段与取值），不断言实现文本 —— 避免 helper 化后假失败
    * 含「有牙齿」反例：旧实现在无本锁时必然漏判（见 test_archive_error_must_be_visible）
"""
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.observability.oc_trajectory import build_trajectory  # noqa: E402

_OBS = """{"ts":1,"period":"2026270","category":"x","payload":{"a":1}}
"""


def _mk_obs(tmp_path: Path) -> Path:
    p = tmp_path / "bus.jsonl"
    p.write_text(_OBS, encoding="utf-8")
    return p


def _mk_arch(tmp_path: Path, raw: str) -> Path:
    p = tmp_path / "archive.json"
    p.write_text(raw, encoding="utf-8")
    return p


def test_archive_ok_marks_readable(tmp_path):
    obs = _mk_obs(tmp_path)
    arch = _mk_arch(tmp_path, json.dumps({"2026270": {"period": 2026270}}))
    traj = build_trajectory(obs, arch)
    assert traj["archive_source"]["readable"] is True
    assert traj["archive_source"]["error"] is None
    assert traj["periods"]["2026270"]["has_prediction"] is True


def test_archive_error_must_be_visible(tmp_path):
    """【有牙齿】档案损坏 ⇒ readable=False + error 非空，且不得伪造 True/False。"""
    obs = _mk_obs(tmp_path)
    arch = _mk_arch(tmp_path, "{ this is not json")  # JSONDecodeError
    traj = build_trajectory(obs, arch)
    src = traj["archive_source"]
    assert src["readable"] is False, "档案解析失败必须显式为 False，不得静默"
    assert src["error"], "失败原因必须留痕（异常类型 + 信息）"
    assert "Error" in src["error"] or "error" in src["error"]
    # 语义未变：仍然降级为 None，不伪造覆盖判定
    assert traj["periods"]["2026270"]["has_prediction"] is None


def test_archive_not_given_is_none_not_false(tmp_path):
    """未提供档案 ⇒ readable=None（未尝试），必须与 readable=False（失败）区分。"""
    obs = _mk_obs(tmp_path)
    traj = build_trajectory(obs, None)
    assert traj["archive_source"]["given"] is False
    assert traj["archive_source"]["readable"] is None
    assert traj["archive_source"]["error"] is None


def test_empty_archive_is_readable_not_error(tmp_path):
    """空档案是合法状态（readable=True），不得与损坏混淆。"""
    obs = _mk_obs(tmp_path)
    arch = _mk_arch(tmp_path, "{}")
    traj = build_trajectory(obs, arch)
    assert traj["archive_source"]["readable"] is True
    assert traj["archive_source"]["error"] is None
    assert traj["periods"]["2026270"]["has_prediction"] is None


def test_schema_keys_backward_compatible(tmp_path):
    """加法不改旧契约：原有三个顶层键必须仍在。"""
    obs = _mk_obs(tmp_path)
    traj = build_trajectory(obs, _mk_arch(tmp_path, "{}"))
    for k in ("schema_version", "periods_covered", "periods"):
        assert k in traj, f"旧契约键 {k} 被移除 ⇒ 破坏向后兼容"
