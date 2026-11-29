"""O-35 决策敏感性期报（只读）：逐期给出「翻转临界 margin」与「两次推理 max|Δp|」。

为什么要有这个工具（纪律来源）：
    ⛔ 「统计不可检出」≠「对输出无影响」。离散输出（Top-8 是哪 8 个号）由
    **相邻名次的概率差（margin）** 决定，而不是由差值的统计显著性决定。
    因此每期必须同时报两个数：
      1) margin(rank8/9) —— 第 8 名与第 9 名的概率差，纯噪声超过它就会换号；
      2) max|Δp|         —— 同周期两次独立推理（final vs pre_sale，C5 影子自检）
                            的 fused_probs 最大绝对偏差，衡量「实际数值抖动量级」。
    判读：max|Δp| << margin ⇒ 本轮交付稳定（确定性成立）；
          max|Δp| 接近/超过 margin ⇒ 该位置处于 churn 风险区，须盯 ary。

数据来源（全部只读，不写任何生产文件）：
    - data/archive/prediction_archive.json   每期 fused_probs（10 维）
    - health/determinism_check.json          C5 双推理 max|Δp|（整体 + 逐位置）

用法:
    venv/Scripts/python.exe scripts/o35_decision_margin_report.py            # 最近 3 期
    venv/Scripts/python.exe scripts/o35_decision_margin_report.py --last 10
    venv/Scripts/python.exe scripts/o35_decision_margin_report.py --period 2026267
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
DET_CHECK = ROOT / "health" / "determinism_check.json"
POSITIONS = ("wan", "qian", "bai", "shi", "ge")


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (json.JSONDecodeError, OSError) as exc:
        print(f"[WARN] 读取失败 {path}: {exc!r}")
        return None


def margins_of(entry):
    """返回 {pos: (margin_8_9, margin_1_2)}；数据缺失则该位为 None。"""
    out = {}
    preds = entry.get("predictions") or {}
    for pos in POSITIONS:
        fused = (preds.get(pos) or {}).get("fused_probs") or []
        if len(fused) < 10:
            out[pos] = (None, None)
            continue
        order = sorted(range(10), key=lambda i: -fused[i])
        m89 = fused[order[7]] - fused[order[8]]
        m12 = fused[order[0]] - fused[order[1]]
        out[pos] = (m89, m12)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--last", type=int, default=3, help="最近 N 期（默认 3）")
    ap.add_argument("--period", type=str, default="", help="指定单期（优先于 --last）")
    args = ap.parse_args()

    archive = _load_json(ARCHIVE)
    if not archive:
        print(f"[FAIL] 无法读取 {ARCHIVE}")
        return 2
    det = _load_json(DET_CHECK) or {}

    periods = sorted(archive.keys())
    if args.period:
        if args.period not in archive:
            print(f"[FAIL] 台账无此期: {args.period}（范围 {periods[0]}–{periods[-1]}）")
            return 2
        targets = [args.period]
    else:
        targets = periods[-args.last:]

    det_period = str(det.get("next_period") or "")
    det_pos = det.get("per_position") or {}
    overall_dp = det.get("max_abs_dp")

    print("O-35 决策敏感性期报（margin = 翻转临界；max|Δp| = 双推理实际抖动）")
    if det_period:
        print(f"C5 影子自检期号 = {det_period} | n_matched={det.get('n_matched_positions')}"
              f"/5 | 整体 max|Δp| = {overall_dp}")
    else:
        print("C5 影子自检记录缺失（health/determinism_check.json 无 next_period）")
    print()

    for per in targets:
        mg = margins_of(archive[per])
        same_period = (per == det_period)
        print(f"── 期 {per} "
              f"{'(同 C5 期，max|Δp| 可用)' if same_period else '(非 C5 期，max|Δp| 仅参考)'}")
        print("   位置   margin(8/9)   margin(1/2)   max|Δp|    判读")
        worst = None
        for pos in POSITIONS:
            m89, m12 = mg[pos]
            dp = (det_pos.get(pos) or {}).get("max_abs_dp") if same_period else None
            if m89 is None:
                print(f"   {pos:<5}  {'NA':>12}  {'NA':>11}  {'NA':>8}    fused_probs 缺失")
                continue
            if dp is None:
                verdict = "无 C5 对照"
            elif dp == 0:
                verdict = "确定性成立（双推理逐位一致）"
            elif dp >= m89:
                verdict = "⚠️ churn 风险（抖动 ≥ 翻转临界）"
            elif dp >= 0.5 * m89:
                verdict = "抖动达临界 50%+，观察"
            else:
                verdict = "稳定"
            print(f"   {pos:<5}  {m89:>12.3e}  {m12:>11.3e}  "
                  f"{('NA' if dp is None else format(dp, '.3e')):>8}   {verdict}")
            if worst is None or m89 < worst[1]:
                worst = (pos, m89)
        if worst and worst[1] is not None:
            print(f"   最薄位 = {worst[0]} (margin {worst[1]:.3e})："
                  f"任何量级接近该值的数值扰动都足以换掉该位第 8 个号")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
