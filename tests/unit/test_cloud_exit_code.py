"""阶段退出码合成单测。

锁定变更前的真实缺陷：``run_cycle.sh`` 对 git pull 失败、产物回写失败只打 WARN，
最终仍 exit 0 —— systemd 显示成功，而 GitHub Actions 因心跳/产物没进仓库
每天判定断档。修复后任一阶段失败都必须是非 0，且严重度顺序固定。
"""

from __future__ import annotations

import pytest

from scripts.cloud import exit_code


def test_all_ok():
    assert exit_code.combine(0, 0, 0, 0) == 0


def test_cycle_failure_is_most_severe():
    assert exit_code.combine(1, 1, 1, 1) == 1


def test_heartbeat_failure_ranked_above_publish():
    assert exit_code.combine(0, 1, 1, 1) == 2
    assert exit_code.combine(0, 0, 1, 1) == 3


def test_pull_failure_still_nonzero():
    assert exit_code.combine(0, 0, 0, 1) == 4


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({"cycle_rc": 5}, 1),
        ({"heartbeat_rc": 1}, 2),
        ({"publish_rc": 2}, 3),
        ({"pull_rc": 128}, 4),
        ({}, 0),
    ],
)
def test_nonzero_any_stage(kwargs, expected):
    assert exit_code.combine(**kwargs) == expected


def test_describe_covers_known_codes():
    for code in (0, 1, 2, 3, 4):
        assert exit_code.describe(code)
    assert "未知" in exit_code.describe(99)


def test_cli_prints_code_and_text(capsys):
    assert exit_code.main(["--publish", "1", "--text"]) == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith("3 ")
    assert "产物回写失败" in out


def test_cli_plain_mode(capsys):
    assert exit_code.main(["--cycle", "1"]) == 0
    assert capsys.readouterr().out.strip() == "1"
