"""模型进化纪律守门测试（2026-11-03 客户要求「避免又重走老路」）。

三层保护：
  1. 全仓零违规：现存代码/文档不得含「把无信息基线当上限/目标」的表述
  2. 检测器有效：构造违规句必须被检出（防止规则被静默清空而假绿）
  3. 结构完整：融合可回退、参数库有对照、信号池不判噪声 —— 机制不得退化
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.check_evolution_discipline import (  # noqa: E402
    FORBIDDEN,
    STRUCTURE_RULES,
    check_structure,
    check_wording,
    line_violates,
)


def test_no_wording_violation_in_repo():
    """全仓不得含「以基线为由否定改进空间」的表述。"""
    bad = check_wording()
    assert bad == [], "发现 {} 处违纪表述：\n{}".format(
        len(bad),
        "\n".join(
            "  {}:{}  「{}」→ 应改为 {}  原文: {}".format(
                b["file"], b["line"], b["phrase"], b["fix"], b["text"]
            )
            for b in bad[:10]
        ),
    )


def test_structure_rules_intact():
    """关键机制不得退化（融合可回退 / 参数库有对照 / 信号不判噪声）。"""
    bad = check_structure()
    assert bad == [], "机制缺失：\n" + "\n".join(
        "  {} 缺少「{}」（{}）".format(b["file"], b["phrase"], b["why"]) for b in bad
    )


def test_detector_catches_plain_violation():
    """正向断言：裸违禁句必须被检出，否则规则形同虚设。"""
    assert line_violates("因为是 iid，所以不可能更好，无需优化")
    assert line_violates("整体瓶颈在 i.i.d. 天花板")


def test_detector_respects_discipline_context():
    """负向断言：说明纪律本身或否定用法的句子不得误报。"""
    assert not line_violates("不得以「不可能更好」为由放弃优化")
    assert not line_violates("0.80 是零假设参照，不是数学上限")
    assert not line_violates("旧表述「i.i.d. 上限」已废弃")


def test_rule_set_not_empty():
    """防止有人把规则表清空导致假绿。"""
    assert len(FORBIDDEN) >= 8
    assert len(STRUCTURE_RULES) >= 5
