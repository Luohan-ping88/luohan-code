# -*- coding: utf-8 -*-
"""PL5 自监督预训练（可选离线阶段）的轻量包入口。

设计约束：本模块是**惰性入口**。顶层不 import 任何重模块（numpy / pandas /
sklearn / statsmodels / 既有统计设施），以保证「总开关关闭」路径零副作用、
训练链语句序列逐字节等价。真正的类与函数通过 PEP 562 ``__getattr__`` 按需加载。

本包默认不进生产路由；i.i.d. 全程为「工作假设 / 未拒绝」，不是已证事实。

运行时状态（2026-11-07 客户拍板收口登记；改动本段须同步收口报告
``deliverables/engineering-assurance/pl5-ssl-pretrain-runtime-status-2026-11-07.md``）：

* ``PL5_SSL_PRETRAIN`` 默认 ``"0"``（``config.py:37``）。关闭路径在
  ``stage.py:255-269`` 立即返回：未读数据、未 import 重模块、零产物、
  ``online_delta_s=0.0``、训练链语句序列逐字节等价。
* **未接入生产主链**：本包调用方只有 ``scripts/run_ssl_pretrain_offline.py``
  （独立离线 CLI）与 ``tests/unit/test_ssl_pretrain_*.py``；
  ``workflow_state`` 的 26 个任务、``auto_scheduler_v8.py`` 任务映射、
  ``enhanced_predictor.py`` 均无引用；``config/`` 无对应配置项。
* 启用态也**只产出 ``.tmp/`` 下的对照报告**（M1-M6 / G0-G5 / AST 等价凭证）：
  不训练权重、不写 pkl、不产出可供主模型加载的表征或特征列。
* 预注册终态为 ``NOT_ADMITTED``（未过 G1/G3/G4），维持 off 臂为生产默认；
  按 D6「未验证不进生产」不进生产路由，不设攒样本等待计划。
  【2026-11-08 客户令「一切按照智能决策为主，无需客户拍板」】终态由 SSL 门
  （M1-M6）自动裁决：``final_verdict=PASS`` 即自动准入（``migration.admission_status``
  为唯一裁决读取口，无人工批准环节）；NOT_ADMITTED 期间维持 off 臂与影子对照。

⇒ 本包是**离线对照 / 证伪度量工具，不是主模型训练组件**；对主模型训练
不提供运行时技术支持。这是设计边界，不是未完成的接线或缺陷。
"""
from __future__ import annotations

from typing import Any

__version__ = "1.0.0"

__all__ = ["SSLConfig", "run_ssl_pretrain_stage", "__version__"]

# 名称 -> (子模块名, 属性名)。只有被显式访问时才触发 import。
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "SSLConfig": ("config", "SSLConfig"),
    "run_ssl_pretrain_stage": ("stage", "run_ssl_pretrain_stage"),
}


def __getattr__(name: str) -> Any:
    """按需解析导出；未登记的名称按标准语义抛 AttributeError。"""
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    module_name, attr_name = target
    module = import_module(f"{__name__}.{module_name}")
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """让 dir() 也能看到惰性导出。"""
    return sorted(set(globals()) | set(__all__))
