#!/usr/bin/env python3
"""test_oc_mainchain_wiring.py — OC 主链接线回归锁（2026-10-19 客户授权批次）。

锁定：
  - 任务20 oc_decision_sweep / 任务21 direction_admission_shadow 注册 + 处理器存在；
  - config-gated 语义：enabled=false（或缺省/非布尔真值）不挂主链；
  - 【2026-10-25 审计 H1/H7 变更】enabled=true 时插入主链，位于 send_report
    **之后**——影子决策不得阻塞交付（direction_admission_shadow 家族曾实测
    卡 ~24min/CPU 100%，置于交付前会等量拖慢邮件）；
  - 顺序耦合保留：oc_decision_sweep 先插、direction_admission_shadow 后插
    （后者吃到本周期更新的 signal_gate_state / horizon_drift_state）。
"""
import pytest

from src.app.auto_scheduler_v8 import AutoSchedulerV8

_BASE_CHAIN = [
    "data_fetch",
    "send_report",
]

_EN = "oc_decision_sweep"
_M2 = "direction_admission_shadow"


def _sched(config: dict) -> AutoSchedulerV8:
    """跳过重型 __init__ 的裸调度器：预设主链 + config，直接跑 _build_task_map。"""
    obj = AutoSchedulerV8.__new__(AutoSchedulerV8)
    # 【2026-10-25 审计 H7 兼容】_build_task_map 现会访问 self.orchestrator
    # （登记 active_tasks）。真 __init__（auto_scheduler_v8.py:108/:149）保证该
    # 属性恒存在（真对象或 None）；本 fixture 绕过 __init__，必须补 None 占位，
    # 语义=「无编排器 ⇒ 跳过 active_tasks 登记、完成判定回退 task_order」。
    obj.orchestrator = None
    obj.custom_tasks = list(_BASE_CHAIN)
    obj.config = config
    obj._build_task_map()
    return obj


class TestOcWiringRegistry:
    def test_handlers_exist(self):
        for name in (_EN, _M2):
            assert callable(getattr(AutoSchedulerV8, name.replace("_sweep", "_sweep") if False else f"task_{name}")), (
                f"处理器 task_{name} 缺失"
            )

    def test_disabled_by_default_no_chain(self):
        """缺省 config（无 oc_decision/direction_admission_shadow 节）→ 两任务不挂链。
        （整链守恒由 test_scheduler_chain.EXPECTED_MAIN_CHAIN 负责，此处只锁新增任务。）"""
        sched = _sched({})
        assert _EN not in sched.custom_tasks
        assert _M2 not in sched.custom_tasks

    def test_disabled_explicit_no_chain(self):
        sched = _sched({"oc_decision": {"enabled": False}, "direction_admission_shadow": {"enabled": False}})
        assert _EN not in sched.custom_tasks
        assert _M2 not in sched.custom_tasks

    def test_non_bool_truthy_treated_as_off(self):
        """严格 `is True`（与 lateral_supply 同款）：真字符串 1 等非布尔真值一律视为关闭。"""
        sched = _sched({"oc_decision": {"enabled": "1"}, "direction_admission_shadow": {"enabled": "yes"}})
        assert _EN not in sched.custom_tasks
        assert _M2 not in sched.custom_tasks


class TestOcWiringEnabled:
    def test_oc_enabled_inserts_after_send_report(self):
        """【H1/H7】影子决策在交付之后（不得阻塞邮件）。"""
        sched = _sched({"oc_decision": {"enabled": True}})
        assert sched.custom_tasks.index(_EN) > sched.custom_tasks.index("send_report")
        assert _M2 not in sched.custom_tasks  # M2 未开不挂

    def test_m2_enabled_inserts_after_send_report(self):
        sched = _sched({"direction_admission_shadow": {"enabled": True}})
        assert sched.custom_tasks.index(_M2) > sched.custom_tasks.index("send_report")
        assert _EN not in sched.custom_tasks

    def test_both_enabled_ordering(self):
        """顺序耦合：oc_decision_sweep 先插、M2 后插 ⇒ M2 更晚执行（吃最新影子状态）；
        两者都在 send_report 之后（交付不被影子阻塞）。"""
        sched = _sched(
            {
                "oc_decision": {"enabled": True},
                "direction_admission_shadow": {"enabled": True},
            }
        )
        chain = sched.custom_tasks
        assert chain.index(_EN) > chain.index("send_report")
        assert chain.index(_EN) < chain.index(_M2)

    def test_enable_then_disable_idempotent_removal(self):
        """启用后再次以 disabled 配置跑 _build_task_map → 任务被移除（幂等清理语义）。"""
        sched = _sched({"oc_decision": {"enabled": True}})
        assert _EN in sched.custom_tasks
        sched.config = {"oc_decision": {"enabled": False}}
        sched._build_task_map()
        assert _EN not in sched.custom_tasks
