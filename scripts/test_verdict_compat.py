"""Phase-2 verdict 归一化兼容层（NO_EDGE -> BELOW_GATE）回归测试。

本测试**仅验证** ``src.core.adaptive.signal_gate.normalize_verdict`` 的向前兼容层
确实生效：历史裸值 ``NO_EDGE`` 及其带括号变体必须被归一为 ``BELOW_GATE``，
而非被当作未知值原样返回。这是 2026-09-10 重命名后的回归保护，证明兼容层
「写了且真的有效」。

运行:
    python scripts/test_verdict_compat.py
任意断言失败 -> sys.exit(1)；全部通过 -> 打印 PASS 并 sys.exit(0)。
"""

import sys
from pathlib import Path

# 把仓库根目录 F:/PL5 插到 sys.path 最前，使
# ``from src.core.adaptive.signal_gate import ...`` 能解析。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.adaptive.signal_gate import (
    VERDICT_BELOW_GATE,
    VERDICT_EDGE,
    normalize_verdict,
)


def _assert_equal(actual: object, expected: object, label: str) -> None:
    """断言 actual == expected，失败时打印诊断并退出 1。"""
    if actual != expected:
        print(
            f"[FAIL] {label}: expected {expected!r}, got {actual!r}"
        )
        sys.exit(1)
    print(f"[ok]   {label}: {actual!r}")


def _assert_is(actual: object, expected: object, label: str) -> None:
    """断言 actual is expected（含 None 透传），失败时退出 1。"""
    if actual is not expected:
        print(
            f"[FAIL] {label}: expected identity {expected!r}, got {actual!r}"
        )
        sys.exit(1)
    print(f"[ok]   {label}: {actual!r}")


def main() -> None:
    print("=== Phase-2 verdict 归一化兼容层测试 ===")

    # CORE 回归（用户明确要求）：历史裸值 NO_EDGE -> BELOW_GATE
    _assert_equal(
        normalize_verdict("NO_EDGE"),
        VERDICT_BELOW_GATE,
        "NO_EDGE -> BELOW_GATE（核心回归）",
    )

    # 真实历史变体：src/research/experiment_runner.py:317 实际产出的 verdict
    _assert_equal(
        normalize_verdict("NO_EDGE (consistent with i.i.d.)"),
        VERDICT_BELOW_GATE,
        "NO_EDGE (consistent with i.i.d.) -> BELOW_GATE",
    )

    # 真实历史变体：src/research/hyperparam_validator.py:264 实际产出的 verdict
    _assert_equal(
        normalize_verdict("NO_EDGE (FDR-only, fails permutation gate)"),
        VERDICT_BELOW_GATE,
        "NO_EDGE (FDR-only, fails permutation gate) -> BELOW_GATE",
    )

    # 新值幂等：已是 BELOW_GATE -> BELOW_GATE
    _assert_equal(
        normalize_verdict("BELOW_GATE"),
        VERDICT_BELOW_GATE,
        "BELOW_GATE 幂等",
    )

    # EDGE 主值
    _assert_equal(
        normalize_verdict("EDGE_DETECTED"),
        VERDICT_EDGE,
        "EDGE_DETECTED -> EDGE_DETECTED",
    )

    # EDGE 带括号变体
    _assert_equal(
        normalize_verdict("EDGE_DETECTED (binomial + FDR-BH + permutation)"),
        VERDICT_EDGE,
        "EDGE_DETECTED (binomial + FDR-BH + permutation) -> EDGE_DETECTED",
    )

    # None 透传
    _assert_is(
        normalize_verdict(None),
        None,
        "None 透传",
    )

    # 无法识别的值原样返回
    _assert_equal(
        normalize_verdict("UNKNOWN_XYZ"),
        "UNKNOWN_XYZ",
        "UNKNOWN_XYZ 原样返回",
    )

    print("\n=== PASS: verdict 归一化兼容层全部断言通过 ===")
    sys.exit(0)


if __name__ == "__main__":
    main()
