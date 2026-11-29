"""src/core/adaptive/gate_api.py

信号门控的**契约冻结层**（contract-freeze facade）。

===========================================================================
一、这是什么，以及它**不是**什么
===========================================================================
这是一层**纯转发 facade**：本模块不含任何逻辑——没有包装函数、没有默认参数
改写、没有类型转换、没有 try/except。它唯一做的事是 ``from .signal_gate import ...``
把 29 个名字搬到自己的命名空间，并显式声明 ``__all__``。

它**不是解耦层**。导入 ``gate_api`` 仍然会在 ``sys.modules`` 里加载
``signal_gate`` 以及它依赖的整个 import 链（``walkforward_evaluator`` /
``src.core.config`` / ``logger`` 等），**扇入（fan-in）不会因此下降一个字节**。
``signal_gate.py`` 依旧是 1099 行、依旧同时承载「判定器 / 判定词表 / 数据加载器 /
后处理」四种互不相关的职责。这层 facade 不解决内聚问题，它只冻结接口。

真正的收益是**变更爆炸半径**：从今往后，判断「谁会因为改 signal_gate 而挂掉」
只需要读本文件的 ``__all__``，不再需要扫全仓 30 个 import 点。

===========================================================================
二、从今往后：新增调用方只准 import ``gate_api``
===========================================================================
本文件建立之日，全仓有 **30 个文件**直接 import ``signal_gate``
（``src`` 14 / ``scripts`` 7 / ``tests`` 9，见
``tests/unit/test_gate_api_surface.py`` 的扇入守卫）。这 30 个是**存量**，
本轮一个都不改（改动 30 个生产调用点的风险远大于收益，且有 O-104 前科）。

但**新增**调用方一律 ``from src.core.adaptive.gate_api import ...``：

* ``gate_api`` 承诺稳定的符号名与 ``__all__``；改动它要过契约守卫测试；
* 直接 import ``signal_gate`` 会被扇入守卫测试判红（数量上限 30，只减不增）。

这样一来，``signal_gate`` 的内部整形（拆分、改名、下沉）可以逐步推进，
而**对外可见面**始终锁定在 ``__all__`` 这一张表上。

===========================================================================
三、为什么连 10 个私有名（``_`` 前缀）也一起导出——这是刻意的止损，不是疏忽
===========================================================================
``__all__`` 里有 10 个私有名::

    _build_pos_data  _cell_z  _derive_grid  _load_history  _load_raw_model_dists
    _max_stat_null   _mde_pp  _normalize_gate_mode  _permutation_gate  _resolve_cells

独立扫全仓的实际引用（AST 口径，见 :mod:`tests.unit.test_gate_api_surface`）确认：
这些名字**此刻就被本模块之外的代码直接引用**。其中 ``_load_history`` 有 3 个生产
调用点（``pl5_basic_features`` / ``local_state_kinetics`` / ``oc_effect_data``），
``_cell_z`` / ``_max_stat_null`` / ``_resolve_cells`` / ``_build_pos_data`` / ``_mde_pp``
被 ``scripts/validate_midp_recheck.py`` 与 ``tests/unit/test_signal_gate_max_stat.py``
用来做口径校准与数值核对。

所以导出它们不是「顺手多导几个」，而是一个**明确的事实认定**：

    这些私有 API 事实上已经是公共契约。

如果 facade 只导出「名字不带下划线」的部分，那 10 处引用会立刻断在 import 阶段，
而它们是不会被改的存量调用方——换句话说，facade 会在建成的当天就制造一起
全仓 ImportError。更糟的是这会掩盖真相：把「已被外部依赖」伪装成「内部实现细节」，
下一个人就会心安理得地重命名 ``_cell_z``，然后在生产上收获一次 ImportError。

因此本层**选择把真相写进契约**：这 10 个名字被正式承认是公共面，改动它们
必须同步修改本文件与守卫测试——让破坏变成「必须显式操作」，而不是「偶然发生」。
这也是本层唯一能提供的保护：不阻止你改，但强迫你看见你在改什么。

（附注：``POSITIONS`` 不是 ``signal_gate`` 定义的名字，而是它从
``src.core.evaluation.walkforward_evaluator`` 导入后又被动再导出的名字，全仓有 5 处
经 ``signal_gate`` 拿到它。本层同样保留它以避免断链，但**它的规范归属地是
``walkforward_evaluator``**，新代码请直接从那里导入，不要依赖这条传递路径。）

===========================================================================
四、这一层为什么存在：O-104
===========================================================================
2026-10-24，``signal_gate.DEFAULT_GATE_MODE`` 从 ``"legacy"`` 改为 ``"max"``。
``max`` 模式下 ``perm['p_perm']`` 被**刻意**置为 ``None``（判定改由 ``p_max`` 承担），
而下游 ``auto_scheduler_v8.task_signal_gate_sweep`` 仍写
``f"p_perm={result['perm']['p_perm']:.4f}"`` ⇒ ``NoneType.__format__`` 抛
``TypeError`` ⇒ 任务 FAILED ⇒ guard 判定 pipeline DOWN ⇒ 自动重启 ⇒ 同一处再炸
⇒ 打满当日重启配额 6/6，产线停机一整天。

一句话：**一次判定口径变更，因为缺少一层显式的接口契约，直接烧掉了一整天产线。**

本层不能阻止口径变更，但它把「谁依赖了什么」变成一份可被测试机械校验的清单
（``tests/unit/test_gate_api_surface.py`` 同时钉住对象同一性、白名单、扇入、
默认口径与「判定 p 值必须可被 ``:.4f`` 格式化」）。契约一旦显式化，
同类事故就从「静默烧产线」退化为「CI 变红」。

===========================================================================
维护约定
===========================================================================
1. 只允许出现 ``from .signal_gate import (...)`` 与 ``__all__ = (...)`` 两种语句。
   任何逻辑（哪怕一个默认参数）都不得进入本文件。
2. 新增导出 = 修改 ``__all__`` + 修改守卫测试里的 ``EXPECTED_WHITELIST``，
   两处必须同步，且必须在 code review 里说明理由。
3. 删除导出 = 先改完全部调用点，再改 ``__all__``。顺序反了就是 O-104 的复制。
"""

from .signal_gate import (
    BASELINE_DEFAULT,
    DEFAULT_GATE_MODE,
    DEFAULT_N_SIM,
    GATE_MODE_LEGACY,
    GATE_MODE_MAX,
    POSITIONS,
    VERDICT_BELOW_GATE,
    VERDICT_EDGE,
    Z_ALPHA_ONE_SIDED_05,
    Z_POWER_80,
    _build_pos_data,
    _cell_z,
    _derive_grid,
    _load_history,
    _load_raw_model_dists,
    _max_stat_null,
    _mde_pp,
    _normalize_gate_mode,
    _permutation_gate,
    _resolve_cells,
    build_historical_pairs,
    conviction_from_signal,
    evaluate_signal_gate,
    load_runtime_conclusions,
    normalize_verdict,
    position_signal,
    run_signal_gate_evaluation,
    run_signal_gate_sweep,
    selective_sharpen,
)

# 契约白名单：一字不多、一字不少。由 tests/unit/test_gate_api_surface.py 机械校验。
__all__ = (
    "BASELINE_DEFAULT",
    "DEFAULT_GATE_MODE",
    "DEFAULT_N_SIM",
    "GATE_MODE_LEGACY",
    "GATE_MODE_MAX",
    "POSITIONS",
    "VERDICT_BELOW_GATE",
    "VERDICT_EDGE",
    "Z_ALPHA_ONE_SIDED_05",
    "Z_POWER_80",
    "_build_pos_data",
    "_cell_z",
    "_derive_grid",
    "_load_history",
    "_load_raw_model_dists",
    "_max_stat_null",
    "_mde_pp",
    "_normalize_gate_mode",
    "_permutation_gate",
    "_resolve_cells",
    "build_historical_pairs",
    "conviction_from_signal",
    "evaluate_signal_gate",
    "load_runtime_conclusions",
    "normalize_verdict",
    "position_signal",
    "run_signal_gate_evaluation",
    "run_signal_gate_sweep",
    "selective_sharpen",
)
