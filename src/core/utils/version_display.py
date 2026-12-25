"""版本展示口径：邮件/报告一律显示**当前运行代码**的版本。

背景（实测）：邮件"模型版本"历史上直接回显 ``logs/training_info.json`` 里的
``model_version``，而该文件是**上一次训练时**写入的。升级代码到 V10.4 后若不重训，
邮件会继续显示 V10.3 —— 看起来像"升级没生效"，实际是展示口径挂在了历史状态上。

本模块把口径固定为代码版本，旧值保留在 ``model_version_recorded`` 供审计对照。
"""

from __future__ import annotations

from src import SYSTEM_VERSION


def system_version() -> str:
    """当前运行代码的展示版本（如 V10.4）。"""
    return SYSTEM_VERSION


def normalize_version_fields(training_info: dict | None) -> dict:
    """把 training_info 的展示版本统一为当前代码版本，旧记录另存备查。"""
    info = dict(training_info or {})
    recorded = str(info.get("model_version") or "").strip()
    if recorded:
        info.setdefault("model_version_recorded", recorded)
    info["model_version"] = SYSTEM_VERSION
    return info


__all__ = ["normalize_version_fields", "system_version"]
