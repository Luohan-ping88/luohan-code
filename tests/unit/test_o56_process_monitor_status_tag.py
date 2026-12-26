"""O-56 回归锁：过程监控 KL 汇总不得被 `status_tag` 字符串键打崩。

背景（首见 2026-10-09 复检，过程监控自 2026-09-27 引入起连续 4 轮从未出数）：
    src/core/monitoring/process_monitor.py:763 给 KL 段注入 `status_tag`
    （str 型说明文字）。scripts/daily_check.py 的逐位置 KL 汇总用
    `{k: v.get("verdict") for k, v in kl.items() if k not in (...)}` 遍历，
    旧排除元组只含 thresholds/kl_max_null/_flags → 对 status_tag 调
    .get("verdict") 抛 AttributeError("'str' object has no attribute 'get'")
    → check_process_monitor 整节降级为「采集异常(非阻塞)」，**静默 skip**，
    客户方案头条的逐位置漂移 / PSI 判定因此从未真正出数。

修复：排除元组补 "status_tag"，并追加 `isinstance(v, dict)` 白名单，
      使未来新增任何非 dict 说明性键都不会再次静默打崩该节。

本文件用 exec 直接跑生产源码中的解析表达式（非复刻），避免测试与生产漂移。
"""

from __future__ import annotations

import re
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DAILY_CHECK = ROOT / "scripts" / "daily_check.py"
PROC_MON = ROOT / "src" / "core" / "monitoring" / "process_monitor.py"

# 真实结构：五位置 verdict + 三个元数据 dict 键 + 一个 str 型 status_tag
KL_SAMPLE = {
    "wan": {"verdict": "ok", "kl": 0.001},
    "qian": {"verdict": "ok", "kl": 0.002},
    "bai": {"verdict": "ok", "kl": 0.001},
    "shi": {"verdict": "watch", "kl": 0.004},
    "ge": {"verdict": "ok", "kl": 0.002},
    "thresholds": {"p95": 0.003, "p99": 0.005},
    "kl_max_null": {"p95": 0.006},
    "_flags": {},
    "status_tag": "已验证（数据审计硬事实短路）",
}


def _extract_pos_flags_expr() -> str:
    """从生产源码抓取 pos_flags 解析表达式（跨行），确保测的是生产逻辑。"""
    src = DAILY_CHECK.read_text(encoding="utf-8")
    m = re.search(r"^\s*pos_flags = \{.*?\}\s*$", src, re.S | re.M)
    assert m, "生产源码中未找到 pos_flags 解析表达式（结构漂移）"
    return textwrap.dedent(m.group(0))


def test_pos_flags_excludes_status_tag():
    """核心修复：含 status_tag 时不得抛异常，且五位置 verdict 正确。"""
    ns = {"kl": dict(KL_SAMPLE)}
    exec(_extract_pos_flags_expr(), ns)
    pos_flags = ns["pos_flags"]
    assert pos_flags == {
        "wan": "ok", "qian": "ok", "bai": "ok", "shi": "watch", "ge": "ok",
    }, "KL 汇总结果不符预期"


def test_meta_keys_still_excluded():
    """不回归：thresholds / kl_max_null / _flags 仍须被排除（非位置）。"""
    ns = {"kl": dict(KL_SAMPLE)}
    exec(_extract_pos_flags_expr(), ns)
    for k in ("thresholds", "kl_max_null", "_flags", "status_tag"):
        assert k not in ns["pos_flags"], f"元数据键 {k} 未被排除"


def test_new_non_dict_key_does_not_crash():
    """更优方案保障：未来新增任意 str/非 dict 键也不会打崩（isinstance 白名单）。"""
    kl = dict(KL_SAMPLE)
    kl["some_future_note"] = "任意新增说明文字"
    kl["another_int"] = 42
    ns = {"kl": kl}
    exec(_extract_pos_flags_expr(), ns)
    assert len(ns["pos_flags"]) == 5


def test_old_tuple_would_raise():
    """A/B 修复性证明：旧排除元组（无 status_tag、无 isinstance）必然崩溃。"""
    old_expr = (
        "pos_flags = {k: v.get('verdict') for k, v in kl.items() "
        "if k not in ('thresholds', 'kl_max_null', '_flags')}"
    )
    with pytest.raises(AttributeError, match="has no attribute 'get'"):
        exec(old_expr, {"kl": dict(KL_SAMPLE)})


def test_process_monitor_injects_status_tag():
    """防腐烂守卫：上游确实会注入 str 型 status_tag（否则本锁失去意义）。"""
    src = PROC_MON.read_text(encoding="utf-8")
    assert 'kl_section["status_tag"]' in src, "上游不再注入 status_tag（前提变化）"
