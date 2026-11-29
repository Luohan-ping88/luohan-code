"""F4-2 统一概率出口（2026-09-21）。

收口径不改行为（P1）：预测概率只有一套真源 `fused_probs`（10 维未归一全分布），
`probabilities`（top-8 重归一化）仅保留兼容字段。统计/台账一律以 `fused_probs`
与 `sum_top8` 为源，消除 `probabilities` 退化为常数（和恒≈1）导致 τ 门回测
AUC≈0.5 的根因。

所有函数均为纯计算，不落盘、不读状态、零副作用；旧 `probabilities` 仍按 list 形态
保留以兼容既有消费方（F4-3 双写同步时再切 `values` 形态）。
"""
from __future__ import annotations

from typing import Any

_POSITIONS = ("wan", "qian", "bai", "shi", "ge")
_EXPORT_SOURCE = "probability_export.v1"

# ── F4-5 唯一真源声明（canonical declaration）──────────────────────────
# 预测概率口径的单一真源：任何统计 / 台账 / 门控 / 回测一律以此为准。
#   fused_probs : 10 维未归一全分布（predictor 的 p_final 原样透传，永不 round）
#   sum_top8    : fused_probs 降序前 8 之和（期置信度 / τ 门 / 校准评估统一分数）
# 兼容字段（**不得**作为统计源，仅保留以兼容既有消费方）：
#   probabilities : 候选概率列表，可能被「佐证锐化 / 均匀混合」改写，
#                   重归一化后和≈1（无区分度），故严禁用作置信度/门控分数。
# 禁止：对 fused_probs 做 round / 排序去重 / 截断后再参与任何统计口径。
CANONICAL_PROB_FIELD = "fused_probs"
CANONICAL_SCORE_FIELD = "sum_top8"
LEGACY_PROB_FIELD = "probabilities"


def _as_floats(seq) -> list[float]:
    out: list[float] = []
    for v in seq or []:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            continue
    return out


def sum_top8(fused_probs: list[float], top_k: int = 8) -> float:
    """top-k 未归一概率和（期置信度 / τ 门 / 校准评估的统一分数源）。

    等同旧 B1 `mean8` 计算口径（取 fused_probs 降序前 8 求和），数值不变（±1e-9）。
    """
    vals = _as_floats(fused_probs)
    if len(vals) < top_k:
        return float(sum(vals))
    return float(sum(sorted(vals, reverse=True)[:top_k]))


def build_probability_payload(
    fused_probs: list[float], top_k: int = 8
) -> dict[str, Any]:
    """统一预测概率出口。

    - `fused_probs`: 10 维全分布，**永不 round**（截断会污染下游统计）。
    - `probabilities`: top-k 重归一化（list 形态，保留兼容）；附加 `renormalized` 标记。
    - `sum_top8`: top-k 未归一概率和（统一分数源）。
    不新增任何会改变预测数值的字段（P1）。
    """
    fp = _as_floats(fused_probs)[:10]
    # top-k 重归一化（与历史行为一致：从 fused_probs 降序前 k 取数字再归一）
    top = sorted(fp, reverse=True)[:top_k]
    s = float(sum(top))
    probabilities = [float(p) / s for p in top] if s > 0 else [float(p) for p in top]
    payload: dict[str, Any] = {
        "fused_probs": [float(p) for p in fp],  # 原样透传，无 round
        "probabilities": probabilities,  # list 形态，兼容旧消费方
        "sum_top8": sum_top8(fp, top_k),
    }
    return payload


def sync_dual_write(
    pos_dict: dict[str, Any],
    fused_probs: list[float] | None = None,
    top_k: int = 8,
    overwrite_probabilities: bool = False,
) -> dict[str, Any]:
    """F4-3：对位置字典对齐概率出口字段（**非破坏**，P1 收口径不改行为）。

    - `fused_probs`：10 维未归一全分布，设为真源（无 round）。缺参时读
      `pos_dict["fused_probs"]`；两者皆无 → 原样返回（安全 no-op，P2）。
    - `sum_top8`：由 fused_probs 派生的统一分数（τ 门/校准/期置信度同源）。
    - `probabilities`：**默认不覆盖**——保持既有「佐证锐化/均匀混合」行为
      （prediction 主链 L5089-5121 会改写该字段，覆盖即等于回退其行为，
      违反 P1）。仅当 `overwrite_probabilities=True` 或字段缺失时才写入
      top-k 重归一化值（供无锐化路径 / 测试使用）。
    - `_probability_export`：标注口径版本（setdefault，不覆盖已有）。
    返回原地修改后的 pos_dict。
    """
    fp = fused_probs if fused_probs is not None else pos_dict.get("fused_probs")
    if not isinstance(fp, (list, tuple)) or len(fp) == 0:
        return pos_dict
    payload = build_probability_payload(list(fp), top_k)
    pos_dict["fused_probs"] = payload["fused_probs"]
    pos_dict["sum_top8"] = payload["sum_top8"]
    if overwrite_probabilities or "probabilities" not in pos_dict:
        pos_dict["probabilities"] = payload["probabilities"]
    pos_dict.setdefault("_probability_export", _EXPORT_SOURCE)
    return pos_dict


def top8_digit_set(fused_probs: list[float], top_k: int = 8) -> set[int]:
    """返回 fused_probs 中 top-k 的 digit 集合（用于 F4-4 双写一致性断言）。"""
    fp = _as_floats(fused_probs)
    order = sorted(range(len(fp)), key=lambda i: fp[i], reverse=True)[:top_k]
    return {int(i) for i in order}


def _resolve_fused(rec: dict[str, Any], pos: str) -> list[float] | None:
    """从两种真实形态解析某位置的 10 维 fused_probs；均无 → None。

    形态1（调度器 prediction 字典）：rec[pos] = {"top_k":[...], "fused_probs":[...]}
    形态2（经验回放快照）：rec["_fused_by_pos"][pos] 或 rec["extra"]["_fused_by_pos"][pos]
    """
    node = rec.get(pos)
    if isinstance(node, dict) and isinstance(node.get("fused_probs"), (list, tuple)):
        return list(node["fused_probs"])
    holders = (rec, rec.get("extra") or {})
    for holder in holders:
        if not isinstance(holder, dict):
            continue
        fb = holder.get("_fused_by_pos")
        if isinstance(fb, dict) and isinstance(fb.get(pos), (list, tuple)):
            return list(fb[pos])
    return None


def _resolve_digits(rec: dict[str, Any], pos: str) -> list[int] | None:
    """解析某位置权威 top-k 数字列表；均无 → None。

    形态1：rec[pos]["top_k"]（调度器 prediction 字典）
    形态2：rec["per_strategy_topk"]["ensemble"][pos]（快照权威候选数字）
    形态3：rec["top_k_{pos}"] / rec["probabilities_{pos}"]（兼容旧命名）
    """
    node = rec.get(pos)
    if isinstance(node, dict) and isinstance(node.get("top_k"), (list, tuple)):
        return [int(x) for x in node["top_k"]]
    pst = rec.get("per_strategy_topk")
    ens = pst.get("ensemble") if isinstance(pst, dict) else None
    if isinstance(ens, dict):
        lst = ens.get(pos)
        if isinstance(lst, (list, tuple)):
            return [int(x) for x in lst]
    lst = rec.get(f"top_k_{pos}")
    if lst is None:
        lst = rec.get(f"probabilities_{pos}")
    if isinstance(lst, (list, tuple)):
        return [int(x) for x in lst]
    return None


def assert_dual_write_consistency(
    rec: dict[str, Any], top_k: int = 8
) -> tuple[bool, list[str]]:
    """F4-4：断言 fused_probs 的 top-k 数字集合 == 该位置权威 top-k 数字集合。

    不变量（predictor 构造上必然成立）：`top_k = argsort(-p_final)[:k]`
    而 `fused_probs = p_final` 全 10 维 —— 二者数字集合恒等。
    任何使「候选数字 / 重归一化概率」与「真源分布」脱钩的改动（例如误对
    概率排序、截断、按值去重）都会被本断言捕获；不一致 → fail-closed。

    历史记录无 fused_probs 时该位置跳过（不误伤）。返回 (ok, errors)。
    """
    errors: list[str] = []
    for pos in _POSITIONS:
        fp = _resolve_fused(rec, pos)
        if fp is None:
            continue
        digits = _resolve_digits(rec, pos)
        if digits is None:
            continue
        set_fp = top8_digit_set(fp, top_k)
        set_digits = {int(x) for x in digits}
        if set_fp != set_digits:
            errors.append(
                f"{pos}: fused_probs top-{top_k} 数字集 {sorted(set_fp)} "
                f"≠ 权威 top_k 数字集 {sorted(set_digits)}"
            )
    return (len(errors) == 0, errors)
