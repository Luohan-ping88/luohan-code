"""统一原子写工具：写临时文件 → flush → fsync → os.replace 替换。

所有跨进程/跨任务共享的产物（状态文件、策略文件、pkl）都应经此写入，
避免读者在写中途读到半截文件（被 try/except 静默回退默认权重或空状态）。

- os.replace 在同盘内是原子替换（Windows 下亦等价 MoveFileEx），临时文件与
  终态同目录，绝不会跨盘，安全。
- 失败时清理临时文件并上抛，调用方按原逻辑处理。
"""
import json
import logging
import os
import pickle  # nosec B403 -- 内部受控 pkl 持久化(不可信源走 safe_pickle 受限反序列化)
import time
from pathlib import Path
from typing import Any

# 【2026-09-24 O-9 批次B】模块级日志器：except 块禁止 print（客户硬约束）
# 递归风险已评估：本模块仅 import 标准库，且不反向依赖 src.core.utils.logger，
# 在此记录日志不会触发 handler → 写盘 → 再记录的循环。
_LOGGER = logging.getLogger("PL5.src.core.utils.atomic_io")

# 瞬态持锁错误码（Windows）：写出瞬间由外部进程/扫描器/内存映射造成，退避重试通常可自愈。
#   32 = ERROR_SHARING_VIOLATION  文件被另一进程打开（无删除共享）
#   33 = ERROR_LOCK_VIOLATION     文件区域被锁
#   5  = ERROR_ACCESS_DENIED      多为 Defender 实时扫描/内存映射在 os.replace 瞬间排他持锁
# 真实权限不足（如只读属性/无 ACL）也会是 5，但重试仅浪费 ~1s 后照常上抛，不掩盖错误。
_TRANSIENT_WINERRORS = frozenset({5, 32, 33})


def _atomic_replace(tmp, dst, max_retries=5):
    """Windows 上 os.replace 可能因外部瞬态持锁抛 WinError（见 _TRANSIENT_WINERRORS）。

    此处做退避重试：命中瞬态错误码则 sleep(0.1*(n+1)) 后重试；其他 OSError（含真实权限
    不足）立即上抛（保留原语义）；重试耗尽则清理临时文件并上抛，杜绝半截/残留。

    历史：2026-08-29 观测到反馈写回 `enhanced_predictor_v10.pkl` 因 winerror==5 失败
    （原实现仅重试 32，把一次本可自愈的瞬态锁变成硬失败）。扩到 {5,32,33} 后该场景自愈。
    """
    last_err = None
    for _attempt in range(max_retries):
        try:
            os.replace(tmp, dst)
            return
        except OSError as e:
            last_err = e
            if getattr(e, "winerror", None) in _TRANSIENT_WINERRORS:
                time.sleep(0.1 * (_attempt + 1))
                continue
            raise
    try:
        if os.path.exists(tmp):
            os.unlink(tmp)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        # 用 warning 而非 error：紧跟的 raise last_err 会让主错误单独上报，
        # 此处仅记录次级失败（临时文件残留），避免同一故障双份 ERROR。
        _LOGGER.warning("[atomic_io] 临时文件清理失败，将残留 %s: %r", tmp, e)
    raise last_err


# 公共别名：供模型保存/迁移点（enhanced_predictor 等）复用 WinError 32 退避重试
atomic_replace = _atomic_replace


def atomic_write_text(
    path: Any,
    content: str,
    *,
    encoding: str = "utf-8",
    fsync: bool = True,
) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    try:
        with open(tmp, "w", encoding=encoding) as f:
            f.write(content)
            if fsync:
                f.flush()
                os.fsync(f.fileno())
        _atomic_replace(tmp, p)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            # 同 L50 处：主错误由外层 raise 上抛，此处仅记录次级失败（.tmp 残留）。
            _LOGGER.warning("[atomic_io] 临时文件清理失败，将残留 %s: %r", tmp, e)
        raise


def atomic_write_json(
    path: Any,
    obj: Any,
    *,
    indent: int = 2,
    encoding: str = "utf-8",
    fsync: bool = True,
    default: Any = str,
    logger: Any = None,
) -> None:
    """原子 + 持久化写 JSON（唯一实现；Q-02 统一三处副本至此）。

    ``logger`` 为可选注入：失败时留痕再上抛，兼容 continuous_review 等原副本
    的「warning 后上抛、由调用方决定降级」语义。
    """
    try:
        atomic_write_text(
            path,
            json.dumps(obj, ensure_ascii=False, indent=indent, default=default),
            encoding=encoding,
            fsync=fsync,
        )
    except OSError as e:
        if logger is not None:
            logger.warning("atomic_write_json 写入失败(%s): %r", path, e)
        raise


def atomic_write_pickle(path: Any, obj: Any, *, fsync: bool = True) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    try:
        with open(tmp, "wb") as f:
            pickle.dump(obj, f)
            if fsync:
                f.flush()
                os.fsync(f.fileno())
        _atomic_replace(tmp, p)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            # 同上：主错误由外层 raise 上抛，此处仅记录 pickle 落盘的 .tmp 残留。
            _LOGGER.warning("[atomic_io] 临时文件清理失败，将残留 %s: %r", tmp, e)
        raise
