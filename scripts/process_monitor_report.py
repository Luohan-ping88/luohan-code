"""PL5 过程监控 CLI 报告脚本（人工判读用，非主链）。

用法:
    python scripts/process_monitor_report.py [--history PATH] [--out-dir DIR] [--window N]

产出 ``results/process_monitor_report_YYYYMMDD.md`` 与同名 ``.json``
（**独立前缀 ``process_monitor_report_``**，与主链 task_process_monitor 的
``results/process_monitor_<date>.json`` 解耦）。

【2026-10-25 · 审计 A1 补完：消除过程监控同名双写】
本 CLI 原先把产物写成 ``results/process_monitor_<date>.json``——与主链
``task_process_monitor`` **同名**，构成审计 A1 指出的「第三份实现双写」。更严重的是：
本 CLI 直接 dump ``run_process_monitor()`` 的返回，**不含** ``history_last_period``
字段；而 ``scripts/daily_check.py::_reuse_process_monitor()`` 的复用判据正是该字段
（缺字段 ⇒ ``return None, "产物缺 history_last_period"`` ⇒ 永久回退重算）。
即：只要本 CLI 在主链之后跑一次，就会覆盖主链产物并让 A1 的复用机制自毁。
故产出统一加 ``process_monitor_report_`` 前缀，physically 不可能再撞名。

退出码: 0 = 过程正常(normal)；1 = 检出异常/漂移观察(watch/anomaly)。
仅供人工判读，不接任何自动决策门。
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.core.monitoring.process_monitor import (  # noqa: E402
    FAMILY_ALPHA_ANOMALY,
    FAMILY_ALPHA_WATCH,
    POSITION_KEYS,
    load_history,
    run_process_monitor,
)

DEFAULT_HISTORY = PROJECT_ROOT / "data" / "raw" / "pl5_history.txt"
DEFAULT_OUT_DIR = PROJECT_ROOT / "results"

# 产物文件名模板（不含扩展名）。前缀 process_monitor_report_ 是刻意的：
# 主链 task_process_monitor 用 process_monitor_<date>.json，两者不得重名（审计 A1）。
OUTPUT_STEM = "process_monitor_report_%s"

VERDICT_TEXT = {"ok": "正常", "watch": "观察", "anomaly": "异常观察"}


def _render_md(result: Dict[str, Any], history_path: str) -> str:
    """把 run_process_monitor 结果渲染为 Markdown 报告。"""
    lines: List[str] = []
    today = datetime.now().strftime("%Y-%m-%d")
    lines.append("# PL5 过程监控报告（%s）" % today)
    lines.append("")
    lines.append("- 数据源: `%s`" % history_path)
    lines.append(
        "- 记录范围: %d-%d（共 %d 期）" % (result["period_range"][0], result["period_range"][1], result["n_records"])
    )
    params = result["params"]
    lines.append(
        "- 参数: SPC 基线 %d 期 / KL 滑窗 %d 期 / SPC 蒙特卡洛 %d 次 / KL 蒙特卡洛 %d 次 / seed=%d"
        % (params["baseline_n"], params["window"], params["n_mc_spc"], params["n_mc_kl"], params["seed"])
    )
    lines.append("")
    lines.append("## 1. 本期过程可信度结论")
    lines.append("")
    status_label = {"normal": "正常(normal)", "watch": "观察(watch)", "anomaly": "异常观察(anomaly)"}[
        result["process_status"]
    ]
    lines.append("**process_status = %s**" % status_label)
    lines.append("")
    lines.append(result["overall_conclusion"] + "。〔状态：已验证（回测计算）〕")
    lines.append("")
    for note in result["notes"]:
        lines.append("- %s" % note)
    lines.append("")

    audit = result["data_audit"]
    lines.append("## 2. 数据审计")
    lines.append("")
    lines.append("- 结论: %s〔%s〕" % (audit["conclusion"], audit["status_tag"]))
    lines.append(
        "- 判定: %s（缺口 %d / 重复期 %d / 数字越界 %d / 缺字段 %d）"
        % (
            VERDICT_TEXT[audit["verdict"]],
            audit["n_gaps"],
            audit["n_duplicates"],
            audit["n_digit_violations"],
            audit["n_missing_fields"],
        )
    )
    for gap in audit["gaps"][:20]:
        lines.append(
            "  - 缺口: %d 之后至 %d（估计缺失 %s 期）"
            % (gap["after_period"], gap["before_period"], gap["missing_estimate"])
        )
    for dup in audit["duplicates"][:20]:
        lines.append("  - 重复期: %d（出现 %d 次）" % (dup["period"], dup["count"]))
    lines.append("")

    spc_charts = result["spc_charts"]
    lines.append("## 3. 宏观统计量 SPC 控制图（CUSUM h=5σ / EWMA λ=0.2 3σ限）")
    lines.append("")
    if spc_charts.get("skipped"):
        lines.append("**计算已跳过**: %s〔%s〕" % (spc_charts["reason"], spc_charts["status_tag"]))
        lines.append("")
    else:
        lines.append(
            "null 基准由合成 i.i.d. 序列（与真实序列等长同参，固定 seed）标定。"
            "判定（先于真实数据固定）: 真实告警回合数 >= null p95 → 观察(watch); >= null p99 → 异常观察(anomaly); 否则正常。〔%s〕"
            % spc_charts["status_tag"]
        )
        lines.append("")
        lines.append("| 统计量 | 方法 | 真实告警回合 | null均值 | null p95 | null p99 | null max | 判定 | 告警期号(前20) |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for stat in ("sum", "span", "odd_count", "ac_value"):
            for method in ("cusum", "ewma"):
                cell = spc_charts[stat][method]
                lines.append(
                    "| %s | %s | %d | %.2f | %.2f | %.2f | %.2f | %s | %s |"
                    % (
                        stat,
                        method,
                        cell["real_episodes"],
                        cell["syn_mean"],
                        cell["syn_p95"],
                        cell["syn_p99"],
                        cell["syn_max"],
                        VERDICT_TEXT[cell["verdict"]],
                        ", ".join(str(p) for p in cell["alarm_periods"]) or "-",
                    )
                )
        lines.append("")

    kl = result["uniformity_kl"]
    lines.append("## 4. 每位置数字均匀性（Dirichlet 后验滑窗 KL‖uniform 0.1）")
    lines.append("")
    if kl.get("skipped"):
        lines.append("**计算已跳过**: %s〔%s〕" % (kl["reason"], kl["status_tag"]))
        lines.append("")
        return "\n".join(lines)
    thr = kl["thresholds"]
    null_info = kl["kl_max_null"]
    lines.append(
        "滑窗 %d 期，后验均值=(count+1)/(window+10)。判定主据（先于真实数据固定）: 每位置整序列 kl_max 对合成 i.i.d. null kl_max 分布（n_mc=%d）: >= p95 → 观察(watch); >= p99 → 异常观察(anomaly); 否则正常。"
        % (params["window"], null_info["n_mc"])
    )
    lines.append("窗口计数（超 per-window p95=%.5f / p99=%.5f）仅作明细——step=1 重叠滑窗下该计数天然重尾，不作判定主据。〔%s〕" % (thr["p95"], thr["p99"], kl["status_tag"]))
    lines.append("")
    lines.append("| 位置 | kl_max | null p95(kl_max) | null p99(kl_max) | KL均值 | 超p95窗口数 | 超p99窗口数 | null超p99均值 | 判定 | 超p99期号区间(前20) |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for pos in POSITION_KEYS:
        cell = kl[pos]
        ranges = ", ".join("%d~%d" % (r["start_period"], r["end_period"]) for r in cell["over_p99_ranges"]) or "-"
        lines.append(
            "| %s | %.5f | %.5f | %.5f | %.5f | %d | %d | %.1f | %s | %s |"
            % (
                pos,
                cell["kl_max"],
                cell["kl_max_null_p95"],
                cell["kl_max_null_p99"],
                cell["kl_mean"],
                cell["n_over_p95"],
                cell["n_over_p99"],
                cell["syn_over99_mean"],
                VERDICT_TEXT[cell["verdict"]],
                ranges,
            )
        )
    # 5) 多尺度局部漂移扫描（短窗漂移的正确检验）
    scan = result.get("local_scan")
    lines.append("## 5. 多尺度局部漂移扫描（卡方 scan statistic，短窗漂移的正确检验）")
    lines.append("")
    if not scan:
        lines.append("**计算已跳过**（数据审计硬事实短路）。")
        lines.append("")
    else:
        lines.append(scan["method_note"])
        lines.append("")
        lines.append(
            "零分布按尺度用合成 i.i.d.「扫描最大值」标定（n_mc=%d）；判据：真实扫描最大值 ≥ null "
            "族内 Bonferroni 校正分位（K=%d，watch α/K=%.4f、anomaly α'/K=%.5f）→ 观察/异常。〔已验证（蒙特卡洛标定）〕"
            % (
                params.get("n_mc_scan", 400),
                scan.get("family_k", 1),
                FAMILY_ALPHA_WATCH / max(1, scan.get("family_k", 1)),
                FAMILY_ALPHA_ANOMALY / max(1, scan.get("family_k", 1)),
            )
        )
        lines.append("")
        lines.append(
            "| 尺度 W(期) | 扫描窗数 | 各位置最大卡方 | 最大卡方 | null p95 | null p99 | 判定 | MDE ε(80%功效) | 对应数字概率 |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for it in scan["items"]:
            eps = it["mde_eps_at_80pct_power"]
            lines.append(
                "| %d | %d | %s | %.2f | %.2f | %.2f | %s | %s | %s |"
                % (
                    it["scale"],
                    it["n_windows"],
                    ", ".join("%.1f" % v for v in it["max_chi2_per_position"]),
                    it["max_chi2_overall"],
                    it["null_p95"],
                    it["null_p99"],
                    VERDICT_TEXT[it["verdict"]],
                    "-" if eps is None else "%.2f" % eps,
                    "-" if it["mde_digit_prob"] is None else "0.1→%.2f" % it["mde_digit_prob"],
                )
            )
        lines.append("")
        lines.append(
            "> 读法：MDE 列是该尺度上「80% 功效所需的最小漂移强度」。低于该强度的漂移在本数据量下"
            "**不可检出**，属不可检出区——不是「已排除」。长窗（W=1000）一栏对短窗漂移功效≈0，"
            "不可作为「无短窗漂移」的证据。"
        )
        lines.append("")
        lines.append("> 残余误报：%s" % scan["caveat"])
        lines.append("")
    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    """CLI 入口：跑一次全量过程监控并把报告写到独立前缀文件名。

    产物命名（**重要**）：``process_monitor_report_<YYYYMMDD>.md/.json``。
    用 ``process_monitor_report_`` 前缀而非 ``process_monitor_``，是为了与主链
    ``task_process_monitor`` 的 ``results/process_monitor_<date>.json`` 彻底解耦：

    * 审计 A1：同名双写会让「过程监控」出现第三份互相可能不一致的实现；
    * 本 CLI 的 JSON 不含 ``history_last_period``，一旦覆盖主链产物，
      ``scripts/daily_check.py::_reuse_process_monitor()`` 会因缺字段永久回退重算，
      A1 的复用优化当场自毁。
    """
    parser = argparse.ArgumentParser(description="PL5 过程监控报告（只读，不接自动决策门）")
    parser.add_argument("--history", default=str(DEFAULT_HISTORY), help="开奖历史文件路径")
    parser.add_argument(
        "--out-dir",
        default=str(DEFAULT_OUT_DIR),
        help=(
            "报告输出目录（产物为 process_monitor_report_YYYYMMDD.md/.json；"
            "带 report_ 前缀，不会覆盖主链 process_monitor_<date>.json）"
        ),
    )
    parser.add_argument("--window", type=int, default=1000, help="KL 滑窗长度（默认 1000）")
    parser.add_argument(
        "--baseline-n", type=int, default=5000, help="SPC 基线期数（默认 5000）"
    )
    args = parser.parse_args(argv)

    history = load_history(args.history)
    result = run_process_monitor(
        history, baseline_n=args.baseline_n, window=args.window
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    date_tag = datetime.now().strftime("%Y%m%d")
    # 独立前缀：绝不与主链 process_monitor_<date>.json/.md 同名（审计 A1）
    md_path = out_dir / (OUTPUT_STEM % date_tag + ".md")
    json_path = out_dir / (OUTPUT_STEM % date_tag + ".json")

    md_path.write_text(_render_md(result, args.history), encoding="utf-8")
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("process_status = %s" % result["process_status"])
    print("报告已写入: %s" % md_path)
    print("JSON 已写入: %s" % json_path)
    return 0 if result["process_status"] == "normal" else 1


if __name__ == "__main__":
    sys.exit(main())
