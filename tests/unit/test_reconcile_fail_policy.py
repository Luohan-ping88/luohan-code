"""2026-12-10：对账失败判定——尾部断号或**新增**内部断号必须 FAIL。

背景：``check_archive_gap`` 的已知历史空洞基线（``_KNOWN_ARCHIVE_HOLES``）经核实
全部为真实永久丢失（存在于原始历史），不应阻断；但**新增**内部空洞必须显式失败，
不得只 WARNING 静默（客户令：有缺口必须 FAIL）。
"""

import scripts.prediction_archive as pa


def test_clean_summary_does_not_fail():
    s = {"gap_ok": True, "gaps": [], "internal_gaps": [], "new_internal_gaps": []}
    assert pa.should_fail_reconcile(s) is False


def test_tail_gap_fails():
    s = {"gap_ok": False, "gaps": [2026330], "new_internal_gaps": []}
    assert pa.should_fail_reconcile(s) is True


def test_new_internal_gap_fails():
    s = {"gap_ok": True, "gaps": [], "new_internal_gaps": [2026330]}
    assert pa.should_fail_reconcile(s) is True


def test_known_internal_holes_do_not_fail():
    """已知基线空洞（internal_gaps 非空但 new_internal_gaps 空）不得失败。"""
    s = {
        "gap_ok": True,
        "gaps": [],
        "internal_gaps": [2026320, 2026321, 2026322, 2026323, 2026324],
        "new_internal_gaps": [],
    }
    assert pa.should_fail_reconcile(s) is False


def test_non_dict_summary_is_safe():
    assert pa.should_fail_reconcile(None) is False
    assert pa.should_fail_reconcile({}) is False
