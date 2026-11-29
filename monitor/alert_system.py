#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容层：monitor.alert_system → src.core.monitoring.alert_center。

【审计 H8/H9 2026-10-25】原实现依赖全仓库不存在的符号，模块不可导入，
属于僵尸告警实现。现统一委托给新的 AlertCenter（去重/确认/恢复/台账），
本文件只保留旧入口名，避免历史调用方 ImportError。
"""

from __future__ import annotations

from typing import Any

from src.core.monitoring.alert_center import AlertCenter, get_alert_center


class AlertManager:
    """旧接口兼容包装；所有状态写入 models/alert_state.json。"""

    def __init__(self, *args: Any, **kwargs: Any):
        self._center: AlertCenter = get_alert_center()

    def check_alerts(self) -> list[dict]:
        return self._center.active()

    def get_active_alerts(self) -> list[dict]:
        return self._center.active()

    def get_alert_history(self, limit: int = 50) -> list[dict]:
        return self._center.history(limit)

    def get_alert_statistics(self) -> dict:
        return self._center.summary()

    def resolve_alert(self, alert_id: str, reason: str = "") -> bool:
        for item in self._center.active():
            if item.get("alert_id") == alert_id:
                return self._center.resolve(
                    str(item.get("source") or ""),
                    dedup_key=item.get("dedup_key"),
                    reason=reason,
                ) > 0
        return False


_global_alert_manager: AlertManager | None = None


def get_global_alert_manager() -> AlertManager:
    global _global_alert_manager
    if _global_alert_manager is None:
        _global_alert_manager = AlertManager()
    return _global_alert_manager


def start_alert_system() -> AlertManager:
    return get_global_alert_manager()


def stop_alert_system() -> None:
    global _global_alert_manager
    _global_alert_manager = None


def main() -> int:
    manager = get_global_alert_manager()
    print(manager.get_alert_statistics())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
