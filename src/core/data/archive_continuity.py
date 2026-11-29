# -*- coding: utf-8 -*-
"""预测台账期号连续性检查 · 可导入核心（只读，零副作用）—— O-25 / P1 2026-09-28。

背景（2026-09-28 根因核查，见 docs/ 与 sre-engineer-2 回报）：
    `data/archive/prediction_archive.json` 存在 5 个缺期（2026190、2026202、
    2026203、2026224、2026233），全部真实开奖过。根因是「周期中断 × 目标期号按
    最新已开奖期+1 推进」：某周期在 final_prediction 之前中断 → 该期号被下一
    周期永久跳过；而全库此前没有任何台账断号检测机制（`src/core/data/
    validator.py` 的缺号检查只作用于开奖数据，不校验 archive）。

本模块为 `scripts/check_prediction_archive_continuity.py`（CLI）的可导入核心：
    - load_periods() / find_gaps()：原脚本函数平移至此，脚本反向 import 复用，
      避免同一逻辑两份实现漂移；
    - evaluate_continuity()：结构化只读评估，供调度器周期早期调用；
    - warn_if_continuity_broken()：调度器入口，检出问题仅 logger.warning，
      不阻塞、不改期号、不补录。

语义说明（重要，避免误报）：
    - 「断号」只在 [archive 最小期, archive 最大期] 区间内判定（区间外的开奖
      期号属回填前/未产出，不算断号，与 CLI 口径一致）。
    - 已知历史断号基线 KNOWN_GAP_BASELINE = 5：只有断号数**多于**基线才判定
      「新增断号」，避免既有债务每天告警造成噪音。
    - 「刚开奖期无预测」用成员判定 last_draw not in archive，而非
      latest_pred == last_draw + 1：后者在 data_fetch 时刻（23:16）恒不成立
      —— 当日预测要等到次日 final_prediction（18:00 前后）才入库，用等式
      判定会每天误报。成员判定在 data_fetch 时刻语义明确：刚入库开奖的那期
      应当已在前一周期被预测并归档，缺失即断号已成型。
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # .../src/core/data/x.py -> F:/PL5
DEFAULT_ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
DEFAULT_HISTORY = ROOT / "data" / "raw" / "pl5_history.txt"

EXIT_OK = 0
EXIT_BREAK = 1
EXIT_FAULT = 2

# 已知历史断号基线（2026-09-28 根因核查确认的 5 期存量债务）。
KNOWN_GAP_BASELINE = 5


def load_periods(archive_path: Path, history_path: Path):
    """返回 (sorted archive 期号, sorted history 期号)；解析失败抛 ValueError/OSError。"""
    archive = json.loads(Path(archive_path).read_text(encoding="utf-8"))
    arch_periods = sorted(int(k) for k in archive if str(k).isdigit())

    hist_periods: list[int] = []
    with open(history_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            field = line.split()[0]
            if field.isdigit():
                hist_periods.append(int(field))
    if not hist_periods:
        raise ValueError(f"开奖数据无有效期号: {history_path}")
    return arch_periods, sorted(hist_periods)


def find_gaps(arch_periods, hist_periods):
    """在 [archive 最小期, archive 最大期] 区间内，history 有而 archive 缺的期号。"""
    if not arch_periods:
        return [], None, None
    lo, hi = arch_periods[0], arch_periods[-1]
    arch_set = set(arch_periods)
    gaps = [p for p in hist_periods if lo <= p <= hi and p not in arch_set]
    return sorted(gaps), lo, hi


def evaluate_continuity(archive_path=None, history_path=None) -> dict:
    """只读评估台账连续性，返回结构化结果；任何读取异常归入 status='fault'。

    Returns:
        {
          "status": "ok" | "break" | "fault",
          "gaps": [...],            # 区间内缺失期号（升序）
          "n_gaps": int,
          "new_gaps": bool,         # 断号数 > KNOWN_GAP_BASELINE（既有债务之外的新增）
          "last_draw": int|None,    # 开奖数据末行期号
          "missing_last_draw": bool,# 刚开奖期不在台账 → 断号已成型
          "latest_pred": int|None,
          "lo"/"hi"/"n_periods": 区间与台账条数,
          "messages": [str, ...],   # 人类可读告警文案（供 CLI / logger 复用）
        }
    """
    archive_path = Path(archive_path) if archive_path else DEFAULT_ARCHIVE
    history_path = Path(history_path) if history_path else DEFAULT_HISTORY

    res = {
        "status": "ok",
        "gaps": [],
        "n_gaps": 0,
        "known_gap_baseline": KNOWN_GAP_BASELINE,
        "new_gaps": False,
        "last_draw": None,
        "missing_last_draw": False,
        "latest_pred": None,
        "lo": None,
        "hi": None,
        "n_periods": 0,
        "messages": [],
    }

    try:
        arch_periods, hist_periods = load_periods(archive_path, history_path)
    except Exception as exc:  # 故障：不可读/不可解析，交由调用方决定呈现方式
        res["status"] = "fault"
        res["messages"].append(f"[FAULT] 读取失败: {exc}")
        return res

    gaps, lo, hi = find_gaps(arch_periods, hist_periods)
    last_draw = hist_periods[-1] if hist_periods else None
    latest_pred = arch_periods[-1] if arch_periods else None

    res.update(
        {
            "gaps": gaps,
            "n_gaps": len(gaps),
            "new_gaps": len(gaps) > KNOWN_GAP_BASELINE,
            "last_draw": last_draw,
            "latest_pred": latest_pred,
            "lo": lo,
            "hi": hi,
            "n_periods": len(arch_periods),
            "missing_last_draw": bool(last_draw and last_draw not in set(arch_periods)),
        }
    )

    if res["new_gaps"]:
        res["messages"].append(
            f"[断号新增] 台账断号 {len(gaps)} 期已超过已知基线 {KNOWN_GAP_BASELINE} 期，"
            f"新增缺失: {[g for g in gaps if g not in _KNOWN_HISTORICAL_GAPS]}"
        )
    if res["missing_last_draw"]:
        res["messages"].append(
            f"[断号成型] 刚开奖的第 {last_draw} 期无预测记录"
            f"（其所属周期在 final_prediction 之前中断，且后续周期不会回补）"
        )

    res["status"] = "break" if (res["new_gaps"] or res["missing_last_draw"]) else "ok"
    return res


# 2026-09-28 根因核查确认的存量断号（仅用于告警文案中区分「新增」，不影响判定）
_KNOWN_HISTORICAL_GAPS = {2026190, 2026202, 2026203, 2026224, 2026233}


def warn_if_continuity_broken(logger, archive_path=None, history_path=None) -> dict:
    """调度器周期早期调用的只读告警入口。

    检出问题仅 logger.warning，绝不抛异常、不阻塞、不改期号、不补录。
    返回 evaluate_continuity() 的结果（故障时 status='fault'，记 WARNING 一次）。
    """
    try:
        res = evaluate_continuity(archive_path, history_path)
    except Exception as e:  # 双重防御：评估本身不应有任何路径抛出
        logger.warning(f"[台账连续性] 检查异常(忽略，不影响主链): {e!r}")
        return {"status": "fault", "messages": [f"[FAULT] 检查异常: {e}"]}

    if res["status"] == "fault":
        logger.warning(f"[台账连续性] {res['messages'][0]}")
    elif res["status"] == "break":
        for msg in res["messages"]:
            logger.warning(f"[台账连续性] {msg}")
    else:
        logger.info(
            f"[台账连续性] 正常: 台账 {res['n_periods']} 条"
            f"（{res['lo']}–{res['hi']}），存量断号 {res['n_gaps']}/{res['known_gap_baseline']} 期，"
            f"最新开奖第 {res['last_draw']} 期已有预测记录"
        )
    return res
