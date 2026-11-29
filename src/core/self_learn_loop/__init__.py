# -*- coding: utf-8 -*-
"""超智能自学习闭环专用子包（SDD Spec v2.1 §3，M1 起）。

落地原则：一期宿主为单机主链，新模块统一落本包（不新建空壳目录）。

【2026-10-25 审计退役】M1/M4 协议骨架中仅有测试/内部引用的
request_validator / idempotency / representation / response /
consumer_matrix / metric_consumer / ewc 已归档到 _archive/auto_20261025/；
本包保留生产/基准真实使用的 error_codes、trace、audit_log、decision_router。
"""
