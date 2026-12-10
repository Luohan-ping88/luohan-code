"""2026-12-11：M2 影子"裁决无效"日志分级——仅退化时降为 WARNING。

背景：退化（影子臂≡基线）是结构性无差异，不是运行故障。实测 2026-12-09、2026-12-10
每日各产生 1 条 ``[M2影子] ... 裁决无效(degenerate_shadow...)`` ERROR，属固定噪声。
fallback 命中与 contract_failure 才是真实异常，必须保持 ERROR。

仅验证分级判定的纯函数；不改裁决结果、不改台账字段。
"""

from src.app._scheduler_task_handlers import _shadow_invalid_is_degenerate_only


def test_degenerate_only_is_warning():
    assert _shadow_invalid_is_degenerate_only(0, False, True) is True


def test_fallback_hits_stay_error():
    assert _shadow_invalid_is_degenerate_only(3, False, True) is False


def test_contract_failure_stays_error():
    assert _shadow_invalid_is_degenerate_only(0, True, True) is False


def test_mixed_reasons_stay_error():
    assert _shadow_invalid_is_degenerate_only(2, True, True) is False


def test_non_degenerate_stays_error():
    assert _shadow_invalid_is_degenerate_only(0, False, False) is False
