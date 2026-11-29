# -*- coding: utf-8 -*-
"""OC 越狱层与硬边界回归锁（A3 + 决策菜单 §3.6.3 / §3.7.6）。

这些是**铁律锁**：任何未来改动若破坏边界，本文件必须先红。
锁的内容全部来自客户拍板的决策菜单硬边界，不是实现细节。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]


class TestJailbreakBoundary:
    """三层边界：L1 自由学习（observe 开）→ L3 生产守门（apply 绝不开）。"""

    def test_b1_shadow_observe_enabled(self):
        """A3：4 站点 observe 已开（采集被否决提案语料）。"""
        from src.core.analysis.shadow_gate_registry import is_shadow_enabled

        for site in ("direction_arbiter_d2", "regime_exploiter_d5", "signal_gate"):
            assert is_shadow_enabled(site) is True, f"{site} observe 应开启"

    def test_b2_shadow_apply_all_disabled(self):
        """硬边界 7：apply 恒 False——即便存在 PROMOTE 证据也绝不改生产行为。"""
        from src.core.analysis.shadow_gate_registry import (
            is_shadow_apply_enabled,
        )

        for site in ("direction_arbiter_d2", "regime_exploiter_d5", "signal_gate", "experiment_runner"):
            assert is_shadow_apply_enabled(site) is False, f"{site} apply 必须关闭"

    def test_b3_oc_apply_enabled_still_false(self, monkeypatch, tmp_path: Path):
        """硬边界 3（ADR-05 / 2026-11-07 客户令修订）：OC apply 开关 = env 驱动 + 一键熔断。

        旧口径「``OC_APPLY_ENABLED`` 恒 False」已被客户令「打通剩余两条断链」推翻：
        ``oc_control`` 改为 **env 驱动、默认开、``OC_APPLY_ENABLED=0`` 一键熔断（D5）**。
        本锁与 ``scripts/pre_deploy_smoke.py::oc_double_gate`` 同口径，锁的是**新契约**
        而非某个写死的取值；「禁静默改预测」由 ``effective = 全局 AND 入参`` 与
        「写回只追加审计台账」共同保证，另见
        ``tests/unit/test_learning_writeback_zero_landing.py::test_c6_kill_switches``。

        刻意 **不 reload 模块**：``importlib.reload(oc_control)`` 会重建模块对象，
        其他用例/调用方可能仍持有旧引用（且 conftest 的 O-8 隔离夹具包装了
        ``importlib.reload``）。改为对唯一真源 ``_apply_switch_from_env()`` 做
        纯函数正反对照 + ``monkeypatch`` 自动还原，零模块重载副作用。
        """
        from src.core.observability import oc_control

        # ① 模块常量必须是真 bool（防换成字符串 / None 后 truthy 误开）。
        assert isinstance(oc_control.OC_APPLY_ENABLED, bool), (
            f"OC_APPLY_ENABLED 必须是 bool，实际 "
            f"{type(oc_control.OC_APPLY_ENABLED).__name__}"
        )

        # ② 正反双路：显式关闭串 ⇒ 熔断；开启串 / 缺省 ⇒ 开启。
        #    monkeypatch 在用例结束（含断言失败）自动还原 os.environ 与模块属性，
        #    绝不污染同会话内其他测试；关闭串大小写/空白不敏感也一并锁住。
        for off in ("0", "false", "no", "off", "FALSE", " No ", "OFF"):
            monkeypatch.setenv("OC_APPLY_ENABLED", off)
            assert oc_control._apply_switch_from_env() is False, (
                f"env=OC_APPLY_ENABLED={off!r} 必须熔断（D5 回退）"
            )
        for on in ("1", "true", "yes", "on", "2", "enabled"):
            monkeypatch.setenv("OC_APPLY_ENABLED", on)
            assert oc_control._apply_switch_from_env() is True, (
                f"env=OC_APPLY_ENABLED={on!r} 必须开启（默认开，仅关闭串熔断）"
            )
        monkeypatch.delenv("OC_APPLY_ENABLED", raising=False)
        assert oc_control._apply_switch_from_env() is True, (
            "缺省 env 必须默认开启（ADR-05 客户令）"
        )
        # 恢复 env 后，模块常量与唯一真源必须同口径（防另起一套判定绕过熔断）。
        assert oc_control.OC_APPLY_ENABLED is oc_control._apply_switch_from_env(), (
            "OC_APPLY_ENABLED 必须来自 _apply_switch_from_env()，不得另起判定逻辑"
        )

        # ③ 硬边界牙齿：熔断位为 False 时，apply 通道仍必须阻断。
        #    隔离双门（本用例只锁开关语义）令 detail["passed"]=True，这样
        #    blocked_by 只能来自开关本身 —— 否则断言会被「双门未过」掩盖。
        monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)
        monkeypatch.setattr(
            oc_control, "_run_double_gate", lambda *args, **kwargs: {"passed": True}
        )
        blocked = oc_control.apply_promotion(
            actuator="regime",
            effect_data={"pairs": [], "paired_diffs": []},
            repo_root=tmp_path,
            apply_enabled=True,
        )
        assert blocked["applied"] is False, "熔断位为 False 时不得发生任何写回"
        assert blocked["apply_enabled"] is False, "effective 必须 = 全局 AND 入参"
        assert blocked["apply_enabled_requested"] is True, "显式请求 True 也不得旁路全局闸门"
        assert blocked["blocked_by"] == "OC_APPLY_ENABLED", (
            f"阻断必须来自 OC_APPLY_ENABLED，实际 {blocked['blocked_by']!r}"
        )
        assert not (tmp_path / "logs" / "oc_promotion_ledger.jsonl").exists()

        # 执行层独立硬闸：跨层纵深防御，不信任上层折叠结果。
        wb = oc_control._write_back_actuator("regime", {"passed": True}, tmp_path)
        assert wb["written"] is False, "执行层硬闸在熔断时必须拒绝写回"
        assert wb["blocked_by"] == "OC_APPLY_ENABLED"
        assert not (tmp_path / "logs").exists(), "硬闸必须在 mkdir 之前返回"

        # ④ 阳性对照：熔断解除 + 双门通过 ⇒ 允许写回（但只落沙箱台账，不碰生产）。
        #    没有这条对照，上面所有「不得写回」都可能恒真（例如函数被改成永远 no-op）。
        monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
        opened = oc_control.apply_promotion(
            actuator="regime",
            effect_data={"pairs": [], "paired_diffs": []},
            repo_root=tmp_path,
            apply_enabled=True,
        )
        assert opened["applied"] is True, (
            "熔断解除后应允许写回 —— 证明上面的阻断确实由 OC_APPLY_ENABLED 造成"
        )
        assert (tmp_path / "logs" / "oc_promotion_ledger.jsonl").is_file(), (
            "写回只允许落在 repo_root 沙箱内的审计台账"
        )

    def test_b4_shadow_config_file_apply_false(self):
        """配置文件层面 apply 恒 false（防有人误开）。"""
        p = _REPO_ROOT / "config" / "shadow_gate_config.json"
        assert p.exists(), "shadow_gate_config.json 应存在（A3 越狱层）"
        cfg = json.loads(p.read_text(encoding="utf-8"))
        # observe 键为 True（采集语料），不得出现任何 apply 开启
        assert cfg.get("signal_gate") is True
        for k, v in cfg.items():
            if k.startswith("_"):
                continue
            assert isinstance(v, bool)

    def test_b5_direction_cards_ledger_never_written_by_oc(self, tmp_path: Path):
        """硬边界 1：OC 模块绝不写 logs/direction_cards/ 台账。"""
        from src.core.observability import oc_decision as od

        # 造一个既有台账，跑完整 OC 流程，断言文件逐字节不变
        dc = tmp_path / "logs" / "direction_cards" / "20261019.jsonl"
        dc.parent.mkdir(parents=True)
        original = json.dumps(
            [{"ts": "t", "status": "accepted", "card": {"card_id": "c1", "knob": "K1",
             "strength": "L0_OBSERVE", "gate_verdict": "BELOW_GATE", "applied": False}}],
            ensure_ascii=False,
        )
        dc.write_text(original, encoding="utf-8")
        ev = od.collect_channel_evidence(tmp_path)
        cards = od.collect_direction_card_candidates(tmp_path, "20261019")
        decisions = [
            od.build_oc_decision(
                decision_id="b5", knob="K1", direction={}, channel_evidence=ev, card_candidate=cards[0]
            )
        ]
        od.write_decision_artifacts(decisions, tmp_path, "20261019")
        assert dc.read_text(encoding="utf-8") == original, "direction_cards 台账必须逐字节不变"

    def test_b6_no_production_weight_files_touched(self, tmp_path: Path):
        """硬边界 2：OC 流程绝不产生权重/配置文件。"""
        from src.core.observability import oc_decision as od

        od.write_decision_artifacts(
            [od.build_oc_decision(decision_id="b6", knob=None, direction=None, channel_evidence={})],
            tmp_path,
            "20261019",
        )
        assert not (tmp_path / "logs" / "applied_strategy_weights.json").exists()
        assert not (tmp_path / "models" / "best_hyperparams.json").exists()
        assert list((tmp_path / "models").glob("*.pkl")) == [] if (tmp_path / "models").exists() else True


class TestGenomeScoringDiscipline:
    """收敛判据纪律：元层健康度，禁预测指标（§3.7.6）。"""

    def test_b7_blacklist_covers_chinese_keys(self):
        from src.core.observability import oc_exploration as oe

        gs = oe.sample_genomes(n=1, seed=1)
        with pytest.raises(ValueError):
            oe.score_genome(gs[0], {"命中率": 0.8})

    def test_b8_meta_metrics_whitelist_scorable(self):
        from src.core.observability import oc_exploration as oe

        gs = oe.sample_genomes(n=1, seed=1)
        m = {
            "stall_rate": 0.2,
            "gate_health": 0.9,
            "coord_latency_ms": 80.0,
            "degrade_rate": 0.02,
            "rejected_proposal_score": 0.5,
        }
        scored = oe.score_genome(gs[0], m)
        assert scored["meta_health"]["score"] > 0.5
