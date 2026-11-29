"""回归锁：A 类学习产物自动入库（客户 2026-10-20 唯一授权的 auto-commit）。

冻结五件事：
  c1  无变化 ⇒ exit 0（不产生任何 git 写操作）
  c2  有变化但未 --apply ⇒ exit 2（dry-run 只报告）
  c3  JSON 空/损坏 ⇒ exit 3，**且绝不 git add**（防止把坏文件写进历史）
  c4  commit message 必须含期号 + 每文件 +/− 与字段级「旧→新」
  c5  监控范围冻结为 5 个 A 类文件；B 类会话状态（*_state/_history 等）不得进入
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _load():
    path = os.path.join(ROOT, "scripts", "commit_learning_artifacts.py")
    spec = importlib.util.spec_from_file_location("la_lock", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LA = _load()

FAKE = {
    "models/strategy_combo_weights.json": {"weights": {"default": 0.5, "other": 0.5}, "updated_at": "x"},
    "models/best_hyperparams.json": {"best_cv_score": 0.1, "method": "m"},
    "models/best_feature_config.json": {"config": {"select_top": 171, "feature_selection_method": "rfe"}},
    "models/weight_set_recommendation.json": {"generated_at": "x", "n_records": 335, "periods": 63},
    "models/data_version.json": {
        "record_count": 7753,
        "latest_period": "2026278",
        "data_hash": "fe0c80",
    },
}


def _fake_root(tmp_path):
    for rel, obj in FAKE.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj), encoding="utf-8")
    return tmp_path


def test_c1_no_change_exits_0(tmp_path, monkeypatch):
    monkeypatch.setattr(LA, "ROOT", str(_fake_root(tmp_path)))
    monkeypatch.setattr(LA, "changed_files", lambda: [])
    calls = []
    monkeypatch.setattr(LA, "_git", lambda *a: (calls.append(a) or (0, "")))
    rc = LA.main(["--json-out", str(tmp_path / "o.json"), "--quiet"])
    assert rc == 0
    assert not any(a and a[0] in ("add", "commit") for a in calls), "无变化时不得有任何写操作"


def test_c2_dry_run_exits_2(tmp_path, monkeypatch):
    monkeypatch.setattr(LA, "ROOT", str(_fake_root(tmp_path)))
    target = "models/data_version.json"
    monkeypatch.setattr(LA, "changed_files", lambda: [target])
    monkeypatch.setattr(LA, "numstat", lambda p: {target: (5, 5)})

    def fake_git(*a):
        # rev-parse 必须成功（否则 main 在入口就 exit 3）；其余（show HEAD:…）取不到 ⇒ old={}
        if a and a[0] == "rev-parse":
            return 0, "fix/dtz-stage1-nonhotpath"
        return 1, ""

    monkeypatch.setattr(LA, "_git", fake_git)
    out = tmp_path / "o.json"
    rc = LA.main(["--json-out", str(out), "--quiet"])
    assert rc == 2
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["action"] == "PENDING" and data["applied"] is False
    assert data["changed"] == [target]


def test_c3_invalid_json_blocks_and_never_adds(tmp_path, monkeypatch):
    root = _fake_root(tmp_path)
    (root / "models/data_version.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(LA, "ROOT", str(root))
    monkeypatch.setattr(LA, "changed_files", lambda: ["models/data_version.json"])
    monkeypatch.setattr(LA, "numstat", lambda p: {"models/data_version.json": (1, 1)})
    calls = []
    monkeypatch.setattr(LA, "_git", lambda *a: (calls.append(a) or (0, "")))
    out = tmp_path / "o.json"
    rc = LA.main(["--json-out", str(out), "--apply", "--quiet"])
    assert rc == 3, "JSON 损坏必须阻止提交"
    assert not any(a and a[0] == "add" for a in calls), "损坏时绝不能 git add"
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["action"] == "BLOCKED_INVALID_JSON" and data["bad"]


def test_c3b_empty_file_blocks(tmp_path, monkeypatch):
    root = _fake_root(tmp_path)
    (root / "models/best_hyperparams.json").write_text("", encoding="utf-8")
    monkeypatch.setattr(LA, "ROOT", str(root))
    bad, _ = LA.validate(["models/best_hyperparams.json"])
    assert bad and "空文件" in bad[0]


def test_c4_message_has_period_and_field_diffs(tmp_path, monkeypatch):
    monkeypatch.setattr(LA, "ROOT", str(_fake_root(tmp_path)))
    msg = LA.build_message(
        ["models/data_version.json"],
        {"models/data_version.json": "record_count 7738→7753; latest_period 2026263→2026278"},
        {"models/data_version.json": (5, 5)},
    )
    assert "2026278" in msg, "message 必须含期号（便于 bisect）"
    assert "+5/-5" in msg
    assert "7738→7753" in msg
    assert "未 push" in msg or "禁 push" in msg


def test_c5_watch_scope_is_exactly_five():
    assert len(LA.A_CLASS) == 5
    assert set(LA.A_CLASS) == {
        "models/strategy_combo_weights.json",
        "models/best_hyperparams.json",
        "models/best_feature_config.json",
        "models/weight_set_recommendation.json",
        "models/data_version.json",
    }
    # B 类不得混入
    for b in (
        "models/adaptive_lr_state.json",
        "models/drift_history.json",
        "models/prediction_history.json",
        "models/model_version_log.json",
    ):
        assert b not in LA.A_CLASS


def test_c6_changed_files_filters_out_of_scope(monkeypatch):
    """git 输出里混入 B 类文件时，必须被过滤掉（只认 A_CLASS）。"""
    monkeypatch.setattr(
        LA, "_git",
        lambda *a: (0, "models/data_version.json\nmodels/adaptive_lr_state.json\nsrc/app/api.py\n"),
    )
    assert LA.changed_files() == ["models/data_version.json"]
