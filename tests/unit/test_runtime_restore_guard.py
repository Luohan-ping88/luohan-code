"""P0-6 运行态回滚护栏单测（2026-12-05）。

锁定 ``classify_restore_risk`` 的分类语义：只把**被 git 跟踪的运行态文件**的
改动视为风险（restore 会回滚它们），未跟踪文件（``??``）与源码/文档改动不算。
"""

from scripts.lint.runtime_restore_guard import classify_restore_risk

RUNTIME_LINE_MODIFIED = " M data/archive/prediction_archive.json"
RUNTIME_LINE_STAGED = "M  models/strategy_combo_weights.json"
RUNTIME_LINE_HISTORY = " M data/raw/pl5_history.txt"


def test_modified_runtime_file_is_risky():
    risky = classify_restore_risk([RUNTIME_LINE_MODIFIED])
    assert risky == [(" M", "data/archive/prediction_archive.json")]


def test_staged_runtime_file_is_risky():
    risky = classify_restore_risk([RUNTIME_LINE_STAGED])
    assert len(risky) == 1
    assert risky[0][1] == "models/strategy_combo_weights.json"


def test_untracked_is_not_risky():
    """?? 未跟踪文件 restore 不会触碰，不应报警。"""
    assert classify_restore_risk(["?? models/new_state.json"]) == []


def test_source_and_docs_are_not_risky():
    lines = [
        " M src/app/tasks/prediction.py",
        " M docs/analysis/PL5_CLOUD_REVIEW_20261130.md",
        "A  tests/unit/test_x.py",
    ]
    assert classify_restore_risk(lines) == []


def test_history_file_is_risky():
    risky = classify_restore_risk([RUNTIME_LINE_HISTORY])
    assert risky and risky[0][1] == "data/raw/pl5_history.txt"


def test_rename_takes_new_path():
    risky = classify_restore_risk(["R  data/old.json -> data/new.json"])
    assert risky == [("R ", "data/new.json")]


def test_empty_and_short_lines():
    assert classify_restore_risk([]) == []
    assert classify_restore_risk(["", "M", " \n"]) == []


def test_mixed_lines_only_runtime_reported():
    lines = [
        " M scripts/lint/runtime_restore_guard.py",
        " M data/archive/prediction_archive.json",
        "?? deliverables/supervisory/x.md",
        " M data/raw/pl5_history.txt",
    ]
    paths = [p for _, p in classify_restore_risk(lines)]
    assert paths == ["data/archive/prediction_archive.json", "data/raw/pl5_history.txt"]
