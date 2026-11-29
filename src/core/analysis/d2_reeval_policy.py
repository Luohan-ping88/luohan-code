"""
d2_reeval_policy.py — D2 方向判别器「何时重算」策略层（C 方案 C2/C3 支撑模块）
================================================================================

【为什么单独成模块】
2026-09-09 缺陷复盘：``self_learning._generate_direction_arbiter_suggestions()``
原用 ``if not os.path.exists(_STATE_PATH): run_direction_arbiter()`` 做惰性自举 ——
**只判存在、从不判新鲜度**，导致 2026-09-02 08:37:46 落盘的裁决（7709 期）在
数据已到 7716 期时仍在被消费，整整 7 天零重算。客户拍板 C 方案：

    「排列五的开奖号码的变化频率超出了想象，不检根本就跟不上数据模式的变化频率。」

本模块把「何时重算」这个**策略**从消费点里抽出来，好处：
  1. 消费点(self_learning)只管「要不要跑」，不再夹带统计与文件判据；
  2. 判据集中一处，可单测、可 env 覆盖、可审计；
  3. 不污染 structural_break_monitor.py —— 那是**生产要素**，每周期被主链调用并
     原子写 state，给它加跨模块写会扩大生产关键路径的失败面（见 C3 设计说明）。

【三条触发路径】
  · ``bootstrap``       —— state 文件不存在（首次自举，保持原行为）；
  · ``stale``           —— 裁决老化超过阈值（默认 1 天，env 可覆盖）；
  · ``structural_break``—— 结构断点监视器检出「新断点」，**强制**重算，不等老化。

【幂等性保证（C3 核心）】
「新断点」的判据是**断点签名变化**，不是「文件刷新了」：
  · 签名 = (breakout_detected, structure_level_consensus, n_primary_significant,
            n_conditional_significant, high_structure_positions, breakout_positions)
    的规范化字符串，与 ``generated_at`` 无关（generated_at 每周期都变，不能做判据）；
  · 只有 ``breakout_detected == True`` 且签名 != 上次重算时记录的签名，才判「新断点」；
  · 重算完成后 D2 会把本次签名写进 state 的 ``reevaluation.last_break_signature``，
    故同一轮内不会重复触发、进程重启后也不会误触发、断点持续存在期间也不会每轮触发。

【只读·不写生产权重】本模块只读 models/*.json 的元信息，写操作仅由调用方
(direction_arbiter.run_direction_arbiter / self_learning) 在自有 state 上执行。
所有函数对异常一律降级返回「不触发 / None」，绝不抛给调用方。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import os
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8, parse_iso_aware

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

# ── 默认阈值（天） ────────────────────────────────────────────
# 2026-09-09 实测（tmp 隔离）：D2 单次全量重算 = 40.5 秒（7716 期, 45 检验 × 500 置换）。
# 远低于 10 分钟预算 => 默认 1 天（= 每个日循环重算一次）成立，无需放宽到 3 天。
DEFAULT_D2_MAX_AGE_DAYS = 1.0
DEFAULT_POLARIZATION_MAX_AGE_DAYS = 1.0

ENV_D2_MAX_AGE_DAYS = "PL5_DIRECTION_ARBITER_MAX_AGE_DAYS"
ENV_POLARIZATION_MAX_AGE_DAYS = "PL5_POLARIZATION_MAX_AGE_DAYS"
ENV_REGIME_EXPLOITER_MAX_AGE_DAYS = "PL5_REGIME_EXPLOITER_MAX_AGE_DAYS"

DEFAULT_REGIME_EXPLOITER_MAX_AGE_DAYS = 1.0

# 结构断点 state 路径（与 structural_break_monitor._STATE_PATH 一致）
try:  # pragma: no cover - 配置缺失时退化为相对路径，绝不阻断
    from src.core.config import MODELS_DIR

    STRUCTURAL_BREAK_STATE_PATH = os.path.join(str(MODELS_DIR), "structural_break_state.json")
except Exception:  # pragma: no cover  # 边界统一捕获全部异常（兜底）
    STRUCTURAL_BREAK_STATE_PATH = os.path.join("models", "structural_break_state.json")


# ------------------------------------------------------------ 通用工具
def safe_int(value: Any, default: int = 0) -> int:
    """把任意值安全转为 int；None/布尔/脏数据一律返回 default（供消费点兜底，不抛异常）。"""
    try:
        if value is None or isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_generated_at(value: Any) -> datetime | None:
    """解析 generated_at 字段。兼容 'YYYY-MM-DD HH:MM:SS' 与 ISO 'YYYY-MM-DDTHH:MM:SS.ffffff'。

    Args:
        value: 任意来源的时间字符串。

    Returns:
        解析成功的 datetime；无法解析返回 None。
    """
    if not isinstance(value, str) or not value.strip():
        return None
    txt = value.strip().replace("Z", "")
    try:
        return parse_iso_aware(txt)
    except ValueError as _e:
        logger.warning(f"[d2_reeval_policy] 解析失败(非阻断): {_e}")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return parse_iso_aware(txt, fmt=fmt)
        except ValueError as _e:
            logger.warning(f"[d2_reeval_policy] 解析失败(非阻断): {_e}")
            continue
    return None


def _env_max_age_days(env_key: str, default: float) -> float:
    """读取 env 覆盖的老化阈值（天）。非法值/非正数一律回退默认，不抛异常。

    Args:
        env_key: 环境变量名。
        default: 默认值（天）。

    Returns:
        正数阈值（天）。
    """
    raw = os.environ.get(env_key)
    if raw is None or not str(raw).strip():
        return float(default)
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning(f"[d2_reeval_policy] env {env_key}={raw!r} 非法, 回退默认 {default} 天")
        return float(default)
    if val <= 0:
        logger.warning(f"[d2_reeval_policy] env {env_key}={val} 非正, 回退默认 {default} 天")
        return float(default)
    return val


def read_state(path: str) -> dict[str, Any] | None:
    """安全读取 JSON state；文件缺失/损坏返回 None（不抛异常）。"""
    try:
        if not path or not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[d2_reeval_policy] state 读取失败(降级为缺失): {path} -> {e}")
        return None


def state_age_days(path: str, state: dict[str, Any] | None = None) -> float | None:
    """计算 state 老化天数：优先用文件内 generated_at（内容真值），回退文件 mtime。

    Args:
        path: state 文件路径。
        state: 已读入的 state（可选，避免重复读盘）。

    Returns:
        老化天数（float）；无法判定返回 None。
    """
    if state is None:
        state = read_state(path)
    now = now_utc8()
    if state:
        dt = _parse_generated_at(state.get("generated_at"))
        if dt is not None:
            return max((now - dt).total_seconds() / 86400.0, 0.0)
    try:
        if os.path.exists(path):
            return max((now - datetime.fromtimestamp(os.path.getmtime(path), tz=ZoneInfo("Asia/Shanghai"))).total_seconds() / 86400.0, 0.0)
    except OSError as e:
        logger.warning(f"[d2_reeval_policy] mtime 读取失败: {path} -> {e}")
    return None


def is_stale(path: str, env_key: str, default_days: float,
             state: dict[str, Any] | None = None) -> tuple[bool, float | None, float]:
    """通用新鲜度判定：文件缺失 或 老化超阈值 -> True。

    Args:
        path: state 文件路径。
        env_key: 阈值 env 覆盖键。
        default_days: 默认阈值（天）。
        state: 已读入的 state（可选）。

    Returns:
        ``(need_recompute, age_days, max_age_days)``。age_days 为 None 表示无法判定。
    """
    max_age = _env_max_age_days(env_key, default_days)
    exists = bool(path) and os.path.exists(path)
    if not exists:
        return True, None, max_age
    age = state_age_days(path, state)
    if age is None:
        # 读不出年龄时保守重算（宁可多跑 40 秒，也不要继续消费未知陈旧裁决）
        return True, None, max_age
    return (age > max_age), age, max_age


# ------------------------------------------------------------ C3 结构断点签名
def structural_break_signature(path: str | None = None) -> dict[str, Any] | None:
    """读取结构断点监视器 state，抽取**与 generated_at 无关**的断点签名。

    签名只取「断点状态本身」，不含 generated_at —— 后者每周期都刷新，若纳入判据
    会导致每个日循环都误判「新断点」，触发退化成无条件重算（违背 C3 本意）。

    Args:
        path: structural_break_state.json 路径，默认取模块常量。

    Returns:
        签名 dict；文件缺失/损坏/字段缺失时返回 None。
    """
    target = path or STRUCTURAL_BREAK_STATE_PATH
    sb = read_state(target)
    if not sb:
        return None
    try:
        breakout_positions = sb.get("breakout_positions") or {}
        pos_keys = sorted(str(k) for k in breakout_positions.keys()) if isinstance(breakout_positions, dict) else []
        high = sb.get("high_structure_positions") or []
        high_sorted = sorted(str(h) for h in high) if isinstance(high, (list, tuple)) else []
        return {
            "breakout_detected": bool(sb.get("breakout_detected", False)),
            "structure_level_consensus": bool(sb.get("structure_level_consensus", False)),
            "n_primary_significant": int(sb.get("n_primary_significant", 0) or 0),
            "n_conditional_significant": int(sb.get("n_conditional_significant", 0) or 0),
            "high_structure_positions": high_sorted,
            "breakout_positions": pos_keys,
            "breakout_layer": str(sb.get("breakout_layer", "") or ""),
        }
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[d2_reeval_policy] 断点签名抽取失败(降级为无签名): {e}")
        return None


def generated_at_of(path: str) -> str | None:
    """读取某个 state 文件的 generated_at 字符串（不存在返回 None）。"""
    st = read_state(path)
    return st.get("generated_at") if st else None


def upstream_newer(downstream_path: str, upstream_path: str) -> bool:
    """判定上游 state 的 generated_at 是否**新于**下游 state。

    用途：D5(regime_exploiter) 是 D2 裁决的纯函数，D2 一旦重算，即便 D5 自身未老化
    也必须刷新，否则报告里看到的仍是旧 reason（C1 动态文案就白改了）。

    Args:
        downstream_path: 下游 state（如 regime_exploiter_state.json）。
        upstream_path: 上游 state（如 direction_arbiter_state.json）。

    Returns:
        上游更新返回 True；任一缺失/无法解析时返回 False（保守：不额外触发）。
    """
    d_up = _parse_generated_at(generated_at_of(upstream_path))
    d_down = _parse_generated_at(generated_at_of(downstream_path))
    if d_up is None or d_down is None:
        return False
    return d_up > d_down


def signature_token(sig: dict[str, Any] | None) -> str | None:
    """把签名 dict 规范化为稳定字符串（键排序），用于相等比较与落盘。"""
    if not sig:
        return None
    try:
        return json.dumps(sig, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[d2_reeval_policy] 签名序列化失败: {e}")
        return None


def break_generated_at(path: str | None = None) -> str | None:
    """返回结构断点 state 的 generated_at（仅用于报告展示，不参与触发判据）。"""
    sb = read_state(path or STRUCTURAL_BREAK_STATE_PATH)
    return sb.get("generated_at") if sb else None


def detect_new_break(prev_token: str | None, path: str | None = None) -> tuple[bool, str | None, dict[str, Any] | None]:
    """判定「是否检出新断点」（幂等）。

    判据：当前 signature 的 ``breakout_detected`` 为 True，且规范化签名 != 上次记录的签名。

    Args:
        prev_token: 上次重算时记录的签名 token（来自 D2 state 的
            ``reevaluation.last_break_signature``）；旧 state 无此字段时为 None。
        path: structural_break_state.json 路径。

    Returns:
        ``(new_break, token_now, sig_now)``。
    """
    sig = structural_break_signature(path)
    if not sig:
        return False, None, None
    token = signature_token(sig)
    # 【为什么 breakout_detected=False 时直接返回 False，而不是「签名变就触发」】
    # ① 本函数是**事件触发**语义：只有「检出断点」才是需要立刻重估 D2 的事件。
    #    breakout_detected=False 时，签名里其余字段（n_primary_significant /
    #    n_conditional_significant / high_structure_positions 等）本来就会在噪声
    #    水平上逐周期抖动 —— 那是**监测器的读数波动**，不是"新断点事件"。
    #    若把这些抖动也当事件，强制重算就失去了"事件"的意义。
    # ② 不会因此漏检：本函数只管「立即触发」，不管「最终是否重算」。
    #    decide_recompute() 还有老化兜底（默认 1 天，实测单次重算 40.5 秒），
    #    无断点期间签名怎么变，最迟下一个日循环仍会走 stale 路径重算。
    #    差别只是「不享受立即触发」，不是「永远不重算」。
    # ③ 若改成「签名变（不论 breakout_detected）即触发」：由于上述字段逐周期抖动，
    #    几乎每个周期签名都会变 -> 每个周期都判定 need_recompute=True ->
    #    C3 的断点触发**退化成无条件每周期重算**，与 C2 的老化阈值完全等价，
    #    C3 这条独立触发路径就白设计了（且会把 40.5 秒开销强加给每个周期）。
    # 仍返回 token/sig：便于调用方在"非事件"情形下也记录当前签名，保持 state 自洽。
    if not sig.get("breakout_detected"):
        return False, token, sig
    return (token != prev_token), token, sig


# ------------------------------------------------------------ 决策入口
def decide_recompute(state_path: str,
                     env_key: str = ENV_D2_MAX_AGE_DAYS,
                     default_days: float = DEFAULT_D2_MAX_AGE_DAYS,
                     break_state_path: str | None = None) -> dict[str, Any]:
    """D2 重算决策（供 self_learning 消费点调用）。

    优先级：文件缺失(bootstrap) > 新断点(structural_break) > 老化(stale) > 不重算(fresh)。

    Args:
        state_path: models/direction_arbiter_state.json 路径。
        env_key: 老化阈值 env 键。
        default_days: 默认老化阈值（天）。
        break_state_path: 结构断点 state 路径（测试可注入）。

    Returns:
        dict: ``{need_recompute, trigger, age_days, max_age_days, new_break,
        break_token, prev_break_token, break_generated_at, reason}``
        · trigger ∈ {"bootstrap", "structural_break", "stale", "fresh"}
    """
    out: dict[str, Any] = {
        "need_recompute": False,
        "trigger": "fresh",
        "age_days": None,
        "max_age_days": _env_max_age_days(env_key, default_days),
        "new_break": False,
        "break_token": None,  # nosec B105 -- 状态字段名含 token, 值 None, 非凭据
        "prev_break_token": None,  # nosec B105 -- 状态字段名含 token, 值 None, 非凭据
        "break_generated_at": None,
        "reason": "",
    }
    state = read_state(state_path)
    stale = False
    age: float | None = None
    if state is None:
        out.update(need_recompute=True, trigger="bootstrap",
                   reason="D2 state 缺失 -> 首次自举重算")
    else:
        stale, age, max_age = is_stale(state_path, env_key, default_days, state)
        out.update(age_days=(round(age, 4) if age is not None else None),
                   max_age_days=max_age)

    prev_token = None
    if state:
        prev_reeval = state.get("reevaluation")
        if isinstance(prev_reeval, dict):
            prev_token = prev_reeval.get("last_break_signature")
    out["prev_break_token"] = prev_token

    new_break, token_now, _sig = detect_new_break(prev_token, break_state_path)
    out["break_token"] = token_now
    out["new_break"] = bool(new_break)
    out["break_generated_at"] = break_generated_at(break_state_path)

    if new_break:
        out.update(need_recompute=True, trigger="structural_break",
                   reason="结构断点监视器检出新断点(签名变化) -> 强制重算, 不等老化阈值")
    elif out["trigger"] != "bootstrap" and stale:
        out.update(need_recompute=True, trigger="stale",
                   reason=f"D2 裁决老化 {(age or 0):.2f} 天 > 阈值 {out['max_age_days']} 天 -> 重算")
    elif out["trigger"] != "bootstrap":
        out["reason"] = (f"D2 裁决新鲜(老化 {(age or 0):.2f} 天 ≤ 阈值 {out['max_age_days']} 天)"
                         f"且无新断点 -> 复用现有裁决")
    return out


__all__ = [
    "DEFAULT_D2_MAX_AGE_DAYS",
    "DEFAULT_POLARIZATION_MAX_AGE_DAYS",
    "ENV_D2_MAX_AGE_DAYS",
    "ENV_POLARIZATION_MAX_AGE_DAYS",
    "STRUCTURAL_BREAK_STATE_PATH",
    "break_generated_at",
    "decide_recompute",
    "detect_new_break",
    "generated_at_of",
    "is_stale",
    "read_state",
    "safe_int",
    "signature_token",
    "state_age_days",
    "structural_break_signature",
    "upstream_newer",
]
