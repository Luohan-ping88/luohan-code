"""融合仲裁层（Fusion Arbitration Layer）——「候选—裁决—留痕」收敛口。

设计文档：``deliverables/software-company/pl5-deep-autolearn-architecture-2026-10-28.md``
（ARCH-PL5-DEEP-AUTOLEARN-2026-10-28 v1.0，§1.3 / §3.1 / §3.2 / §3.3）。

本包承担 P0-1 的核心职责：把 ``enhanced_predictor.py:3006`` 原先的**四选一 if/elif
隐式优先级抢占**，替换为**「候选全收 + 单点仲裁 + 强制留痕」的显式收敛口**，
使每一份学习产物都能被审计到「被采纳」或「被拒绝且给出了原因」。

架构分层（§1.3）：
    Pure Core（本包 ``weight_arbiter``）：无 IO、无全局状态、输入→输出确定，
        可脱离主链离线复算（A6 门控可复算性）。
    Thin Adapter（``enhanced_predictor._resolve_fusion_weights``）：只负责采集上下文、
        调用 Core、写台账、异常 fail-closed。

三条不可逾越红线（写死，不参与任何方案选择）：
    R1 契约 171 列禁弱化 —— 本包只影响 6 个融合权重标量，零触碰 feature_cols /
        ``src/core/features/engineer.py`` / ``auto_scheduler_v8.py:1962-1966``。
        契约锁不可删（它防止 75↔785 列翻转导致预测回退均匀分布）。
    R2 不承诺命中率 —— 本包不含任何命中率指标，门限沿用既有值（A7 diff=0）。
        （【2026-11-03】原表述「i.i.d. 上限不可承诺」已改：上限不是承诺对象，
          这里只是本包不改动命中率口径。）
    R3 敌不动我不动 —— 默认 ``mode=strategy_override``（位等价）+ 影子；
        任何异常 fail-closed 回退 legacy。

【导入零副作用 · 对齐 ``src/core/constants.py:14`` 的纪律】
本模块被 ``enhanced_predictor.py`` 在**预测热路径**上导入，因此：
    * 导入期**不做**任何文件读写、不创建目录、不注册全局钩子；
    * 配置读取（``load_config``）与台账落盘（``ArbitrationLedger``）均为显式调用；
    * 重量级依赖（``weight_set_evaluator`` / pandas）在 ``rebuild_weight_set`` 内
      **惰性导入**，不在模块顶层引入。
"""

from __future__ import annotations

from src.core.fusion.ledger import (
    MUTATION_APPLIED_LOG,
    MUTATION_SOURCE_FILE,
    MUTATION_SOURCE_MAP,
    ArbitrationLedger,
    MutationAnchorError,
    get_ledger,
    resolve_mutation_source_lines,
)
from src.core.fusion.weight_arbiter import (
    CANDIDATE_SOURCES,
    ORDER,
    ArbitrationConfig,
    ArbitrationDecision,
    ArbitrationError,
    FusionCandidate,
    FusionContext,
    FusionWeightArbiter,
    RejectedCandidate,
    load_config,
    log_discarded,
    resolve_fusion_weights,
)

__all__: list[str] = [
    "ORDER",
    "CANDIDATE_SOURCES",
    "ArbitrationConfig",
    "ArbitrationDecision",
    "ArbitrationError",
    "ArbitrationLedger",
    "FusionCandidate",
    "FusionContext",
    "FusionWeightArbiter",
    "RejectedCandidate",
    "MUTATION_APPLIED_LOG",
    "MUTATION_SOURCE_FILE",
    "MUTATION_SOURCE_MAP",
    "MutationAnchorError",
    "get_ledger",
    "load_config",
    "log_discarded",
    "resolve_fusion_weights",
    "resolve_mutation_source_lines",
]
