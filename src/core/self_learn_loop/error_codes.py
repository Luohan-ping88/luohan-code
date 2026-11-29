# -*- coding: utf-8 -*-
"""统一错误码词表（SDD Spec v2.1 §2.2/§2.3，M1-T2a）。

单源 = ``docs/error_codes.md``；本模块与之**双向同步**，由
``tests/unit/test_error_codes_sync.py`` 契约测试锁死（严格等值）。
新增 reason 流程：先改 docs 表 → 测试红 → 改本文件 → 测试绿 → 提交。

设计要点：
- ``REASONS``: reason_code -> (归属 code, 类别)；类别 ``primary`` 决定归属，
  ``attach`` 为附加型标记（可附加于允许组，不改变 code 归属）。
- ``CODE_BY_DECISION``: §2.2 规范映射（5 decision 全覆盖），response 构造层
  （M2 ``response.py``）据此强制校验，消除双轴各自发明的歧义。
- ``validate_response``: 纯函数校验，供测试与（二期）响应构造复用。
"""

from __future__ import annotations

# 响应主 code（docs §1）
CODES: tuple[str, ...] = ("SUCCESS", "REJECTED", "DEGRADED", "ERROR")

# decision 枚举（docs §3；v1.1 §3.1 5-way）
DECISIONS: tuple[str, ...] = ("apply", "gray", "review", "fallback", "observe")

# reason_codes 受控枚举（docs §2 单源的镜像，严格等值）
# reason_code -> (归属 code, 类别: "primary" | "attach")
REASONS: dict[str, tuple[str, str]] = {
    "SHADOW_PERIOD": ("SUCCESS", "attach"),
    "INVALID_INPUT": ("REJECTED", "primary"),
    "CONTRACT_MISMATCH": ("REJECTED", "primary"),
    "GATE_BELOW_THRESHOLD": ("REJECTED", "primary"),
    "OBSERVED_NOT_CONFIRMED": ("REJECTED", "primary"),
    "NEED_HUMAN_REVIEW": ("REJECTED", "primary"),
    "IDEMPOTENT_REPLAY": ("REJECTED", "primary"),
    "RISK_CLAMPED": ("REJECTED", "attach"),
    "FALLBACK_ACTIVATED": ("DEGRADED", "primary"),
    "CIRCUIT_BREAKER_TRIPPED": ("DEGRADED", "primary"),
    "STRUCTURALLY_UNREACHABLE": ("DEGRADED", "primary"),
    "DEPENDENCY_DOWN": ("DEGRADED", "primary"),
    "CONSUMER_MISSING": ("ERROR", "primary"),
    "INTERNAL_ERROR": ("ERROR", "primary"),
    "SECURITY_VIOLATION": ("ERROR", "primary"),
}

# 附加型 reason 允许出现的 code 组（docs §2 语义列的机器可读形式）
ATTACH_ALLOWED_CODES: dict[str, frozenset[str]] = {
    "SHADOW_PERIOD": frozenset({"SUCCESS"}),
    "RISK_CLAMPED": frozenset({"REJECTED", "DEGRADED"}),
}

# code <-> decision 规范映射（docs §3）
CODE_BY_DECISION: dict[str, str] = {
    "apply": "SUCCESS",
    "gray": "SUCCESS",
    "review": "REJECTED",
    "observe": "REJECTED",
    "fallback": "DEGRADED",
}


class ResponseContractError(ValueError):
    """code/decision/reason_codes 组合违反契约（§2.2/§2.3）。"""


def validate_response(
    code: str, decision: str, reason_codes: list[str] | tuple[str, ...]
) -> None:
    """校验 (code, decision, reason_codes) 三元组合法性；违规抛 ResponseContractError。

    规则：
    1. code ∈ CODES，decision ∈ DECISIONS；
    2. (decision, code) 必须命中 CODE_BY_DECISION（ERROR 无专属 decision，单独放行）；
    3. 每个 reason 必须在受控枚举内；
    4. primary reason 的归属 code 必须与响应 code 一致；
    5. attach reason 仅允许出现在 ATTACH_ALLOWED_CODES 声明的 code 组。
    """
    if code not in CODES:
        raise ResponseContractError(f"未知 code: {code!r}（受控枚举 {CODES}）")
    if decision not in DECISIONS:
        raise ResponseContractError(f"未知 decision: {decision!r}（受控枚举 {DECISIONS}）")
    if code == "ERROR":
        pass  # ERROR 无专属 decision（docs §3 注）
    elif CODE_BY_DECISION.get(decision) != code:
        raise ResponseContractError(
            f"decision={decision!r} 规范映射为 {CODE_BY_DECISION.get(decision)!r}，与 code={code!r} 不符"
        )
    for reason in reason_codes:
        entry = REASONS.get(reason)
        if entry is None:
            raise ResponseContractError(
                f"reason {reason!r} 不在受控枚举（禁止自由文本，见 docs/error_codes.md）"
            )
        owner, kind = entry
        if kind == "primary":
            if owner != code:
                raise ResponseContractError(
                    f"primary reason {reason!r} 归属 {owner}，与响应 code={code} 不符"
                )
        else:  # attach
            allowed = ATTACH_ALLOWED_CODES.get(reason, frozenset())
            if code not in allowed:
                raise ResponseContractError(
                    f"attach reason {reason!r} 不允许出现在 code={code}（允许组 {sorted(allowed)}）"
                )
