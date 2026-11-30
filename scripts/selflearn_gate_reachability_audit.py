#!/usr/bin/env python
"""R2 门控可达性 + 落地阻塞原因结构化体检器（**只读**）。

立项背景（DESIGN_智能自学习子模型升级_20260926.md §1.2 R2 / PRD §0 F-4）：
  09-14 起自学习方向卡**零落地**。09-16 已做"四重门可达性修复"
  （``N_PERM_RUN`` 200→2000 + FDR 按 ``(knob, category)`` 分族 BH），
  但修复**是否真的解除死门从未被实测验证**——闭式判据显示：族内
  ``m′=104`` 时 ``104/(2000+1)=0.05197 ≥ α=0.05``，**仍结构性不可达**。

本脚本做什么：
  1. 只读扫描方向卡台账，按族 ``(knob, category)`` 实测 **族内 m′ 分布**
     （与 ``apply_fdr_grouped`` 同口径：``insufficient_sample`` 的卡不计入 m′）；
  2. 复用**生产判据** ``admission_gate.check_reachability``（只调用，不改判据）
     逐族判定 ``reachable``；
  3. 输出每族 ``block_reasons[]``（≥3 类结构化留痕：死门 / A/B 冻结 /
     样本或置换轮数不足 / 影子期 / 连续全拒 / 无 EDGE）；
  4. 额外跑**闭式探针**（缺省含文档口径 ``m′=104 / n_perm=2000``），
     用于锁定"修复未解除死门"这一结论，不依赖当前台账样本。

本脚本**不做什么**（硬边界）：
  * 不修改任何阈值 / 判据 / 常量；
  * 不解除 A/B running 冻结（``self_learning.py:3636-3669``，需用户拍板 Q-1）；
  * 不写入任何生产台账（仅写**新增**台账 logs/self_learn_health/gate_reachability.jsonl）；
  * 不触发任何落地动作。

用法：
  python scripts/selflearn_gate_reachability_audit.py
  python scripts/selflearn_gate_reachability_audit.py --period 20260926 --json-out results/r2.json
  python scripts/selflearn_gate_reachability_audit.py --probe 104:2000 --probe 52:2000
  python scripts/selflearn_gate_reachability_audit.py --no-ledger   # 纯打印，不落台账
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from datetime import datetime
from pathlib import Path
from pathlib import Path as _p5_Path
from typing import Any

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.self_learn_guidance.admission_gate import check_reachability  # noqa: E402
from src.core.self_learn_guidance.constants import (  # noqa: E402
    FDR_ALPHA,
    N_PERM_MIN,
    N_PERM_RUN,
)
from src.core.self_learn_health import paths as health_paths  # noqa: E402

_LOGGER = get_logger(__name__)

LOG_PREFIX = "[self-learn-health]"

# ---------------------------------------------------------------------------
# 阻塞原因词表（闭式，禁止散点自造）
# ---------------------------------------------------------------------------
REASON_UNREACHABLE_M_PRIME = "UNREACHABLE_M_PRIME"          # 结构性死门：m′/(n_perm+1) >= α
REASON_NO_CANDIDATES = "NO_CANDIDATES"                      # 族内无有效候选
REASON_INSUFFICIENT_PERM = "INSUFFICIENT_PERM"              # n_perm < N_PERM_MIN（强制 BELOW_GATE）
REASON_INSUFFICIENT_SAMPLE = "INSUFFICIENT_SAMPLE"          # 族内全部卡样本不足（不进 BH）
REASON_AB_FREEZE_RUNNING = "AB_FREEZE_RUNNING"              # phase2 A/B running/paused 冻结写盘
REASON_ALL_REJECT_STREAK = "ALL_REJECT_STREAK"              # 连续多期全 BELOW_GATE
REASON_SHADOW_PERIOD = "SHADOW_PERIOD"                      # 影子期（L0_OBSERVE，本就不落地）
REASON_NO_EDGE_VERDICT = "NO_EDGE_VERDICT"                  # 族内无 EDGE 裁决

BLOCK_REASON_CLASSES: tuple[str, ...] = (
    REASON_UNREACHABLE_M_PRIME,
    REASON_NO_CANDIDATES,
    REASON_INSUFFICIENT_PERM,
    REASON_INSUFFICIENT_SAMPLE,
    REASON_AB_FREEZE_RUNNING,
    REASON_ALL_REJECT_STREAK,
    REASON_SHADOW_PERIOD,
    REASON_NO_EDGE_VERDICT,
)

_DEFAULT_CARDS_DIR = _ROOT / "logs" / "direction_cards"
_DEFAULT_GATE_STATS = _ROOT / "logs" / "direction_card_gate_stats.json"
_DEFAULT_AB_STATE = _ROOT / "logs" / "phase2_ab_experiment.json"


# ---------------------------------------------------------------------------
# 只读采集
# ---------------------------------------------------------------------------
def _read_json(path: Path, default: Any) -> Any:
    """只读读取 JSON（缺失/损坏返回 ``default``，绝不抛异常）。"""
    try:
        if not Path(path).exists():
            return default
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("%s 读取失败(降级): path=%s err=%s", LOG_PREFIX, path, exc)
        return default


def list_card_files(cards_dir: Path) -> list[Path]:
    """列出方向卡台账文件（按期号升序）。"""
    try:
        return sorted(Path(cards_dir).glob("*.jsonl"))
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("%s 方向卡目录不可读: %s err=%s", LOG_PREFIX, cards_dir, exc)
        return []


def load_all_cards(cards_dir: Path) -> list[tuple[str, list[dict[str, Any]]]]:
    """按加载全部期号的方向卡（只读），供 ``--all-periods`` 全史扫描。

    Returns:
        [(period, cards), ...]：按期号升序。
    """
    out: list[tuple[str, list[dict[str, Any]]]] = []
    for fp in list_card_files(cards_dir):
        raw = _read_json(fp, [])
        cards: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for rec in raw:
                if not isinstance(rec, dict):
                    continue
                inner = rec.get("card")
                cards.append(inner if isinstance(inner, dict) else rec)
        out.append((fp.stem, cards))
    return out


def load_cards(cards_dir: Path, period: str | None = None) -> tuple[list[dict[str, Any]], str]:
    """加载方向卡（缺省取最新一期）。

    Args:
        cards_dir: 方向卡目录。
        period: 期号（``20260926``）；缺省取目录下最新文件。

    Returns:
        (cards, period)：卡列表与所用期号。
    """
    files = list_card_files(cards_dir)
    if not files:
        return [], str(period or "-")
    if period:
        target = Path(cards_dir) / f"{period}.jsonl"
        chosen = [f for f in files if f.name == target.name]
        if not chosen:
            _LOGGER.warning("%s 指定期号无台账: %s（回退最新一期）", LOG_PREFIX, period)
            chosen = files[-1:]
    else:
        chosen = files[-1:]
    out: list[dict[str, Any]] = []
    used_period = str(period or "-")
    for fp in chosen:
        used_period = fp.stem
        raw = _read_json(fp, [])
        if isinstance(raw, list):
            for rec in raw:
                if not isinstance(rec, dict):
                    continue
                # 台账条为信封结构 ``{"ts","status","card"}``：统一解包为卡本体
                inner = rec.get("card")
                out.append(inner if isinstance(inner, dict) else rec)
    return out, used_period


def family_key_of(card: dict[str, Any]) -> tuple[str, str]:
    """取族键 ``(knob, category)``——与 ``constants.FDR_FAMILY_KEY_FIELDS`` 同口径。"""
    knob = str(card.get("knob") or "-")
    direction = card.get("direction")
    category = "-"
    if isinstance(direction, dict):
        category = str(direction.get("category") or "-")
    return knob, category


def family_stats(cards: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """按族聚合候选数 / 有效候选数 m′ / n_perm 分布（只读）。

    口径与 ``apply_fdr_grouped`` 严格一致：``insufficient_sample`` 的卡不进 BH，
    故**不计入 m′**；n_perm 取族内最大值（保守估计），缺失时回退 ``N_PERM_RUN``。
    """
    stats: dict[tuple[str, str], dict[str, Any]] = {}
    for card in cards:
        key = family_key_of(card)
        slot = stats.setdefault(
            key,
            {
                "n_total": 0,
                "n_insufficient": 0,
                "m_prime": 0,
                "n_perm_values": [],
                "n_edge": 0,
                "strengths": set(),
            },
        )
        slot["n_total"] += 1
        evidence = card.get("evidence") if isinstance(card.get("evidence"), dict) else {}
        insufficient = bool(evidence.get("insufficient_sample"))
        if insufficient:
            slot["n_insufficient"] += 1
        else:
            slot["m_prime"] += 1
        raw_nperm = evidence.get("n_perm")
        nperm = int(raw_nperm) if isinstance(raw_nperm, (int, float)) and int(raw_nperm) > 0 else N_PERM_RUN
        slot["n_perm_values"].append(nperm)
        if str(card.get("gate_verdict") or "").upper().find("EDGE") >= 0 and "BELOW" not in str(
            card.get("gate_verdict") or ""
        ).upper():
            slot["n_edge"] += 1
        strength = card.get("strength")
        if isinstance(strength, str):
            slot["strengths"].add(strength)
    return stats


def ab_freeze_status(ab_path: Path) -> tuple[bool, str]:
    """只读读取 phase2 A/B 实验状态（与 ``self_learning._phase2_ab_state`` 同口径）。"""
    data = _read_json(ab_path, {})
    if not isinstance(data, dict):
        return False, "none"
    status = str(data.get("status", "") or "").strip().lower()
    return (status in ("running", "paused")), (status or "none")


def all_reject_streak(gate_stats_path: Path) -> int:
    """只读读取连续全 BELOW_GATE 期数（P-2 台账）。"""
    data = _read_json(gate_stats_path, [])
    if not isinstance(data, list) or not data:
        return 0
    last = data[-1]
    if isinstance(last, dict):
        try:
            return int(last.get("all_reject_count", 0) or 0)
        except (TypeError, ValueError):
            return 0
    return 0


# ---------------------------------------------------------------------------
# 体检
# ---------------------------------------------------------------------------
def audit_family(
    key: tuple[str, str],
    slot: dict[str, Any],
    *,
    alpha: float,
    ab_active: bool,
    ab_status: str,
    streak: int,
    streak_threshold: int = 3,
) -> dict[str, Any]:
    """单族可达性体检 + 阻塞原因结构化留痕（**只调用生产判据，不改判据**）。

    Returns:
        dict：``{family_key, knob, category, n_total, n_insufficient, m_prime,
        n_perm, ratio, reachable, note, block_reasons[]}``。
    """
    m_prime = int(slot.get("m_prime", 0))
    n_perm_values = list(slot.get("n_perm_values") or [])
    n_perm = max(n_perm_values) if n_perm_values else 0
    reachable, note = check_reachability(m_prime, n_perm, alpha)
    ratio = (m_prime / (n_perm + 1)) if (m_prime > 0 and n_perm > 0) else None

    block_reasons: list[str] = []
    if not reachable:
        block_reasons.append(REASON_UNREACHABLE_M_PRIME)
    if m_prime <= 0:
        block_reasons.append(REASON_NO_CANDIDATES)
    if slot.get("n_total") and int(slot["n_insufficient"]) >= int(slot["n_total"]):
        block_reasons.append(REASON_INSUFFICIENT_SAMPLE)
    if n_perm_values and max(n_perm_values) < N_PERM_MIN:
        block_reasons.append(REASON_INSUFFICIENT_PERM)
    if ab_active:
        block_reasons.append(REASON_AB_FREEZE_RUNNING)
    if streak >= streak_threshold:
        block_reasons.append(REASON_ALL_REJECT_STREAK)
    strengths = set(slot.get("strengths") or set())
    if strengths and all(str(s).upper().startswith("L0") for s in strengths):
        block_reasons.append(REASON_SHADOW_PERIOD)
    if int(slot.get("n_edge", 0)) <= 0:
        block_reasons.append(REASON_NO_EDGE_VERDICT)

    return {
        "family_key": f"{key[0]}|{key[1]}",
        "knob": key[0],
        "category": key[1],
        "n_total": int(slot.get("n_total", 0)),
        "n_insufficient": int(slot.get("n_insufficient", 0)),
        "m_prime": m_prime,
        "n_perm": n_perm,
        "ratio": ratio,
        "reachable": bool(reachable),
        "note": note,
        "block_reasons": block_reasons,
        "strengths": sorted(str(s) for s in strengths),
    }


def closed_form_probe(m_prime: int, n_perm: int, alpha: float = FDR_ALPHA) -> dict[str, Any]:
    """闭式探针：直接对给定 ``(m′, n_perm)`` 调生产判据（不依赖运行数据）。

    用途：锁定"文档口径 m′=104 / n_perm=2000 仍结构性不可达"这一结论。
    """
    reachable, note = check_reachability(m_prime, n_perm, alpha)
    ratio = (m_prime / (n_perm + 1)) if (m_prime > 0 and n_perm > 0) else None
    return {
        "family_key": f"PROBE|m_prime={m_prime},n_perm={n_perm}",
        "knob": "PROBE",
        "category": "closed_form",
        "m_prime": int(m_prime),
        "n_perm": int(n_perm),
        "alpha": float(alpha),
        "ratio": ratio,
        "reachable": bool(reachable),
        "note": note,
        "block_reasons": [REASON_UNREACHABLE_M_PRIME] if not reachable else [],
    }


def run_audit(
    cards_dir: Path = _DEFAULT_CARDS_DIR,
    period: str | None = None,
    alpha: float = FDR_ALPHA,
    probes: list[tuple[int, int]] | None = None,
    gate_stats_path: Path = _DEFAULT_GATE_STATS,
    ab_state_path: Path = _DEFAULT_AB_STATE,
    all_periods: bool = False,
) -> dict[str, Any]:
    """执行完整体检（只读），返回结构化报告字典。

    Args:
        cards_dir: 方向卡台账目录。
        period: 期号；缺省最新一期。
        alpha: FDR 显著性水平（缺省 ``FDR_ALPHA``）。
        probes: 闭式探针 ``[(m_prime, n_perm), ...]``；缺省 ``[(104, 2000)]``。
        gate_stats_path: P-2 全拒统计台账。
        ab_state_path: phase2 A/B 实验状态文件。
        all_periods: True 时额外扫全史（按期号给族内 m′ 分布）。

    Returns:
        dict：完整体检报告（可 JSON 序列化）。
    """
    if probes is None:
        probes = [(104, 2000)]
    cards, used_period = load_cards(cards_dir, period)
    stats = family_stats(cards)
    ab_active, ab_status = ab_freeze_status(ab_state_path)
    streak = all_reject_streak(gate_stats_path)

    families = [
        audit_family(
            key,
            slot,
            alpha=alpha,
            ab_active=ab_active,
            ab_status=ab_status,
            streak=streak,
        )
        for key, slot in sorted(stats.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    ]
    probe_records = [closed_form_probe(m, n, alpha) for m, n in probes]

    all_records = families + probe_records
    m_prime_values = [int(r["m_prime"]) for r in all_records]
    ratios = [float(r["ratio"]) for r in all_records if r.get("ratio") is not None]
    max_m_prime = max(m_prime_values) if m_prime_values else 0
    max_ratio = max(ratios) if ratios else None

    reason_classes = sorted({c for r in all_records for c in r["block_reasons"]})
    unreachable_count = sum(1 for r in all_records if not r["reachable"])

    per_period: list[dict[str, Any]] = []
    if all_periods:
        for per, per_cards in load_all_cards(cards_dir):
            per_stats = family_stats(per_cards)
            per_period.append(
                {
                    "period": per,
                    "m_prime": {f"{k[0]}|{k[1]}": int(v["m_prime"]) for k, v in sorted(per_stats.items())},
                    "n_cards": len(per_cards),
                }
            )

    return {
        "schema_version": "1.0",
        "generated_at": datetime.now().astimezone().isoformat(),
        "period": used_period,
        "alpha": float(alpha),
        "n_perm_run": int(N_PERM_RUN),
        "n_perm_min": int(N_PERM_MIN),
        "sources": {
            "cards_dir": str(cards_dir),
            "gate_stats": str(gate_stats_path),
            "ab_state": str(ab_state_path),
            "n_cards": len(cards),
        },
        "ab_freeze": {"active": bool(ab_active), "status": ab_status},
        "all_reject_streak": int(streak),
        "families": families,
        "closed_form_probes": probe_records,
        "per_period_m_prime": per_period,
        "m_prime_distribution": {
            "values": sorted(m_prime_values),
            "max": max_m_prime,
            "n_families": len(families),
        },
        "max_m_prime": max_m_prime,
        "max_ratio": max_ratio,
        "unreachable_count": unreachable_count,
        "block_reason_classes": reason_classes,
        "disclaimer": (
            "本体检只读测量，未改任何判据/阈值，未解除 A/B 冻结；"
            "reachable=false 表示在该 (m′, n_perm) 口径下 EDGE 数学上不可达（与信号强度无关），"
            "不构成对任何信号真伪的判定。"
        ),
    }


def _render(report: dict[str, Any]) -> str:
    """把报告渲染为可读文本（健康判定一律结构化键值，禁止子串匹配）。"""
    lines: list[str] = []
    lines.append(f"{LOG_PREFIX} R2 门控可达性体检  period={report['period']}  alpha={report['alpha']}")
    lines.append(
        f"  来源: cards={report['sources']['n_cards']} 张  "
        f"A/B冻结={report['ab_freeze']['active']}(status={report['ab_freeze']['status']})  "
        f"连续全拒={report['all_reject_streak']} 期"
    )
    lines.append(f"  族内 m′ 分布: {report['m_prime_distribution']['values']}  max={report['max_m_prime']}")
    lines.append(
        "  max(m′)/(n_perm+1) = "
        + ("None（无可计算族）" if report["max_ratio"] is None else f"{report['max_ratio']:.6f}")
    )
    lines.append("")
    lines.append("  【实测族】")
    if not report["families"]:
        lines.append("    （无方向卡记录）")
    for fam in report["families"]:
        ratio = fam["ratio"]
        ratio_txt = "None" if ratio is None else f"{ratio:.6f}"
        lines.append(
            f"    {fam['family_key']:<48} m′={fam['m_prime']:<4} n_perm={fam['n_perm']:<5} "
            f"ratio={ratio_txt:<9} reachable={fam['reachable']}"
        )
        lines.append(f"        block_reasons = {fam['block_reasons']}")
    lines.append("")
    lines.append("  【闭式探针（不依赖运行数据）】")
    for probe in report["closed_form_probes"]:
        ratio = probe["ratio"]
        ratio_txt = "None" if ratio is None else f"{ratio:.6f}"
        lines.append(
            f"    m′={probe['m_prime']} n_perm={probe['n_perm']} alpha={probe['alpha']} "
            f"ratio={ratio_txt} reachable={probe['reachable']}"
        )
        lines.append(f"        {probe['note']}")
    lines.append("")
    if report.get("per_period_m_prime"):
        lines.append("  【全史族内 m′ 扫描】")
        for row in report["per_period_m_prime"]:
            lines.append(f"    period={row['period']}  n_cards={row['n_cards']}  m′={row['m_prime']}")
        hist_values = [v for row in report["per_period_m_prime"] for v in row["m_prime"].values()]
        if hist_values:
            lines.append(
                f"    全史 m′: min={min(hist_values)} max={max(hist_values)} "
                f"均值={sum(hist_values) / len(hist_values):.3f} 期数={len(report['per_period_m_prime'])}"
            )
        lines.append("")
    lines.append(f"  阻塞原因类别({len(report['block_reason_classes'])}): {report['block_reason_classes']}")
    lines.append(f"  不可达记录数: {report['unreachable_count']}")
    lines.append(f"  声明: {report['disclaimer']}")
    return "\n".join(lines)


def _parse_probes(raw: list[str] | None) -> list[tuple[int, int]] | None:
    """解析 ``--probe M:NPERM`` 参数。"""
    if not raw:
        return None
    out: list[tuple[int, int]] = []
    for item in raw:
        try:
            m_str, n_str = str(item).split(":")
            out.append((int(m_str), int(n_str)))
        except ValueError:
            _LOGGER.warning("%s --probe 参数无法解析(跳过): %s（格式 M:NPERM，如 104:2000）", LOG_PREFIX, item)
    return out or None


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Returns:
        int：进程退出码（0=体检完成；非 0 仅表示参数/IO 异常，不表示健康与否）。
    """
    parser = argparse.ArgumentParser(
        description="R2 门控可达性 + 落地阻塞原因结构化体检器（只读，不改判据、不解除 A/B 冻结）"
    )
    parser.add_argument("--period", default=None, help="期号（缺省取最新一期方向卡台账）")
    parser.add_argument("--cards-dir", default=str(_DEFAULT_CARDS_DIR), help="方向卡台账目录")
    parser.add_argument("--gate-stats", default=str(_DEFAULT_GATE_STATS), help="P-2 全拒统计台账")
    parser.add_argument("--ab-state", default=str(_DEFAULT_AB_STATE), help="phase2 A/B 实验状态文件")
    parser.add_argument("--alpha", type=float, default=FDR_ALPHA, help="FDR 显著性水平")
    parser.add_argument(
        "--probe",
        action="append",
        default=None,
        help="闭式探针，格式 M:NPERM（可重复；缺省 104:2000）",
    )
    parser.add_argument("--json-out", default=None, help="报告 JSON 落盘路径（可选）")
    parser.add_argument(
        "--all-periods",
        action="store_true",
        help="额外扫描全部期号，输出按期号的族内 m′ 分布",
    )
    parser.add_argument(
        "--no-ledger",
        action="store_true",
        help="不写 logs/self_learn_health/gate_reachability.jsonl（纯打印）",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    report = run_audit(
        cards_dir=Path(args.cards_dir),
        period=args.period,
        alpha=float(args.alpha),
        probes=_parse_probes(args.probe),
        gate_stats_path=Path(args.gate_stats),
        ab_state_path=Path(args.ab_state),
        all_periods=bool(args.all_periods),
    )
    print(_render(report))

    if args.json_out:
        try:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{LOG_PREFIX} 报告已落盘: {out_path}")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            _LOGGER.warning("%s 报告落盘失败(非阻断): %s", LOG_PREFIX, exc)
    if not args.no_ledger:
        ok = health_paths.append_jsonl(health_paths.gate_reachability_path(), report)
        print(f"{LOG_PREFIX} 台账 append: {health_paths.gate_reachability_path()} ok={ok}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
