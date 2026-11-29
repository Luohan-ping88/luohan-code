"""OC 重活窗口守卫（P0 批次④）。

背景：`--provider prod` 的门二真实回测需拟合 held-out 预测器（实测单次 >280s），
必须在**专用安全窗**执行，避免与生产日循环（23:01→晨间）和审计门（22:56 触发）争资源。

纪律：
- 纯 stdlib；`pl5_proc_utils` 走**路径式导入**（避免触发 monitor 包 __init__ 断裂，禁 import pl5_guard）。
- 窗口边界集中定义，禁在调用处内联副本。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

# 重活禁止窗 [22:30, 07:00)：覆盖审计触发(22:56) + 周期起点(23:01) + 整段晨间主链。
_HEAVY_BLOCK_START_HM: tuple[int, int] = (22, 30)
_HEAVY_BLOCK_END_HM: tuple[int, int] = (7, 0)


def _min_of_day(hm: tuple[int, int]) -> int:
    return hm[0] * 60 + hm[1]


def in_heavy_block(now: datetime | None = None) -> bool:
    """是否处于重活禁止窗（跨午夜区间 [22:30, 07:00)）。"""
    now = now or datetime.now()
    t = now.hour * 60 + now.minute
    return t >= _min_of_day(_HEAVY_BLOCK_START_HM) or t < _min_of_day(_HEAVY_BLOCK_END_HM)


def pre_audit_lock_active(repo_root=None):
    """读 pl5_proc_utils 单源 `pre_audit_lock_active()`；不可用返回 ``None``（未知）。

    路径式导入 monitor 目录（`sys.path.insert` + 顶层 import），绕开 `import monitor.*`
    的包 __init__（该包首 import 断裂）。
    """
    try:
        import sys
        root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]
        d = str(root / "monitor")
        if d not in sys.path:
            sys.path.insert(0, d)
        import pl5_proc_utils as pu
        return bool(pu.pre_audit_lock_active())
    except Exception:
        return None


def should_defer(now: datetime | None = None, *, lock=None, force: bool = False) -> tuple[bool, str]:
    """重活是否应推迟。返回 ``(defer, reason)``；``force=True`` 恒不推迟。"""
    if force:
        return False, "force"
    if in_heavy_block(now):
        return True, f"heavy-block-window({(now or datetime.now()):%H:%M})"
    if lock is True:
        return True, "pre_audit_lock_active"
    return False, "ok"
