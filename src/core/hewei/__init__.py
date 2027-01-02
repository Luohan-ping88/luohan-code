"""和尾形态学链（专有模型 · 辅助信号）引擎包。

对应客户规格：``SPEC_v1.0.md``（彩票「和尾形态学」量化分析引擎 · 完整脚本规则文档）。
本包只做形态学统计与对照回测，属数据研究脚本，不构成任何投注建议。

模块划分（单一职责，便于单测隔离）：
- ``params``     冻结参数、配置加载与指纹（SPEC §6.2 / §5 规则冻结）
- ``tails``      和尾计算与形态推进判据（SPEC §2.1 / §2.3 / §8.1）
- ``chains``     链状态机与生命周期（SPEC §3 / §8.2 / §10）
- ``extremes``   极值实证与 4.4 三项稳健性校验（SPEC §4）
- ``backtest``   纯向前滚动、随机对照、共振与三条件裁决（SPEC §5 / §8.4–§8.5 / §9）
- ``report``     产物落盘与邮件报告段（SPEC §9.1 / 附录 C）
- ``engine``     流程编排与日循环入口（SPEC §7）

默认关闭：``config/hewei_chain.yaml`` 的 ``enabled`` 与 ``params_frozen`` 均为 false，
日循环不挂链、引擎拒绝进入冻结验证段，直到客户确认冻结参数（SPEC §7 步骤 0）。
"""

from __future__ import annotations

from src.core.hewei.params import Combo, ComboTerm, HeWeiConfigError, HeWeiParams, load_params

__all__ = [
    "Combo",
    "ComboTerm",
    "HeWeiConfigError",
    "HeWeiParams",
    "load_params",
]
