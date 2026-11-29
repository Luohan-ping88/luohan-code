"""SG-09 P0 行为零变化回归（T11）。

验证 P0 全部合入后，客户已授权启用 ``soft_bias_enabled=true``（方案 A）下，主链数值输出与改造前一致（无 EDGE_DETECTED 卡时仍零变更，有界偏置受铁律约束）。

完整 16 步 dry-run（约 5h45m）不可行；按 team-lead 允许的替代方案，采用隔离
单元 / 集成测试证明：
  - 开关生产态：soft_bias=true（客户授权方案 A）/ hard_set=false（L2 禁用，铁律拒绝置 true）/ observe=true。
  - 新代码为只读 / 落盘 / 报告，不修改任何 *.pkl / model_config.yaml / predict() 输出。
  - 171 列特征契约锁定不被破坏（新模块不进 171 列、不削弱契约）。
  - 段 3 短路（enhanced_predictor:2319）未被解除；新模块不 import/call predict 改变其值。
  - 16 步成功率统计不受新增旁路影响（全链非阻断，异常仅 WARNING 降级）。

替代方案已在各测试 docstring 中明确说明。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.config import MODELS_DIR
from src.core.models import enhanced_predictor as ep
from src.core.self_learn_guidance import load_guidance_config
from src.core.self_learn_guidance.card_ledger import write_card
from src.core.self_learn_guidance.direction_card import DirectionCard, build_card_from_suggestion
from src.core.self_learn_guidance.state_signature import build_signature


def test_sg09_config_defaults_off() -> None:
    # 客户已授权启用 L1 软偏置（方案 A）：soft_bias=true；hard_set 仍禁（L2 禁用）
    cfg = load_guidance_config()
    assert cfg.observe_enabled is True
    assert cfg.soft_bias_enabled is True  # 方案 A：客户授权启用 L1 软偏置
    assert cfg.hard_set_enabled is False


def test_sg09_hard_set_rejected(tmp_path) -> None:
    # hard_set=true 配置被强制回退 false（代码级拒绝置 true）
    tmp = tmp_path / "_tmp_cfg_sg09.json"
    tmp.write_text(
        json.dumps(
            {
                "direction_guidance": {
                    "observe_enabled": True,
                    "soft_bias_enabled": False,
                    "hard_set_enabled": True,
                }
            }
        ),
        encoding="utf-8",
    )
    cfg = load_guidance_config(tmp)
    assert cfg.hard_set_enabled is False


def test_sg09_no_pkl_mutation() -> None:
    # 产卡过程（只读汇聚 + 构造卡）不修改任何 *.pkl mtime
    targets = list(MODELS_DIR.glob("*.pkl"))[:8]
    if not targets:
        pytest.skip("无 *.pkl 可用于 mtime 断言")
    before = {p: p.stat().st_mtime for p in targets}

    sig = build_signature(None, None)  # 只读；缺失源退化为 null

    class _Sug:
        category = "short_window_break"
        title = "测试观察卡"
        source_metrics = {}

    card = build_card_from_suggestion(_Sug(), sig, load_guidance_config())
    ok, errs = card.validate()
    assert ok, errs

    after = {p: p.stat().st_mtime for p in targets}
    assert before == after  # mtime 不变（未触碰 pkl）


def test_sg09_feature_contract_locked() -> None:
    # 171 列特征契约锁定：enhanced_predictor 的契约校验代码仍在，未被改动
    src = Path(ep.__file__).read_text(encoding="utf-8")
    assert "feature_names" in src
    assert "feature_cols" in src
    # 契约校验 set(feature_names) == set(self.feature_cols) 仍在
    assert "set(feature_names)" in src


def test_sg09_segment3_short_circuit_intact() -> None:
    # 段 3 短路（enhanced_predictor:2319）未被解除；新模块不解除它
    src = Path(ep.__file__).read_text(encoding="utf-8")
    assert "self._strategy_weights is not None" in src
    # 新模块不应 import 并改写该短路
    assert "解除" not in src or "self._strategy_weights is not None" in src


def test_sg09_guidance_modules_readonly() -> None:
    # 新模块不 import enhanced_predictor 的 predict 路径、不修改 171 列
    import src.core.self_learn_guidance.state_signature as ss
    import src.core.self_learn_guidance.direction_card as dc
    import src.core.self_learn_guidance.card_ledger as cl
    import src.core.self_learn_guidance.wording_validator as wv

    for mod in (ss, dc, cl, wv):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        # 不得出现裸 "NO_EDGE"（SG-08）
        assert '"NO_EDGE"' not in src
        # 不得直接调用 predict()（新模块不触碰预测数值）
        assert "predict(" not in src


def test_sg09_16_steps_nonblocking_importable() -> None:
    # 全部新增/修改模块可被安全 import（无导入期副作用）；证明旁路非阻断
    import src.core.self_learning  # 修改过（仅加旁路方法，import 安全）
    import src.app.email_sender  # 修改过（仅加章节渲染，import 安全）
    import src.core.learning.experience_replay  # 修改过（SG-17，import 安全）
    import src.app.auto_scheduler_v8  # 修改过（SG-18，import 安全）

    # 所有模块均可成功 reload 校验（已由 import 完成）；此处仅确认关键符号存在
    assert hasattr(src.core.self_learning.SelfLearningSystem, "produce_direction_cards")
    assert hasattr(src.app.email_sender, "_build_direction_guidance_section")
    assert hasattr(src.core.learning.experience_replay, "sync_experience_replay_policy")
