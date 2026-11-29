"""【R3】逐特征消融正式门报告生成器（对照验证报告 2026-10-05 整改项 R3）。

从 logs/feature_ablation_state.json（run_and_persist_feature_level 累积）生成
docs/audit/feature_ablation_report_<YYYYMMDD>.md：
  * 覆盖进度（已测/总数 171）与轮转计划；
  * 逐列贡献分（近 10 次测量均值）+ 组归属；
  * 贡献 ≈0 / 为负候选清单（供 invalid_feature_mask 流程评审——**仅列候选，
    不自动置 mask**，处置须拍板）；
  * 方法学局限如实标注（单列掩码≠重训；相关列分摊贡献；仅 stacking 分支）。

用法：
  venv/Scripts/python.exe scripts/feature_ablation_report.py [--out docs/audit]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "logs" / "feature_ablation_state.json"
CONTRACT_PKL = ROOT / "models" / "enhanced_predictor_v10.pkl"
DEFAULT_OUT_DIR = ROOT / "docs" / "audit"

_METHOD_NOTE = (
    "方法学局限（不得包装成因果结论）：消融=将该列置为训练期均值(分布外输入)，"
    "不等价于去掉该列重训；仅度量消费特征矩阵的分支(stacking)，序列类模型"
    "(hmm/copula/bsts/mamba/itransformer)不受影响；强相关列之间贡献互相分摊，"
    "单列 Δ≈0 不必然无价值。处置铁律：本报告只列候选，置 invalid_feature_mask "
    "须人工拍板。"
)


def _contract_count() -> int:
    try:
        import pickle

        d = pickle.load(open(CONTRACT_PKL, "rb"))
        return len(d.get("feature_cols") or [])
    except Exception:
        return -1


def _fmt_delta(v: float) -> str:
    return f"{v:+.4f}"


def build_report(state: dict) -> str:
    feats: dict = state.get("features", {})
    last_run = state.get("last_run", {}) or {}
    n_contract = _contract_count()
    total = n_contract if n_contract > 0 else len(feats)
    lines: list[str] = []
    lines.append("# 逐特征消融正式门报告（R3）")
    lines.append("")
    lines.append(f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append(
        f"- 覆盖进度：已测 **{len(feats)}/{total}** 列"
        f"（轮转每周期 {last_run.get('measured_count', '≤8')} 列，多周期累积全覆盖）"
    )
    if last_run:
        lines.append(
            f"- 最近一轮：cycle={last_run.get('cycle')} 基线Top8="
            f"{last_run.get('baseline_top8')} n_periods={last_run.get('n_periods')}"
            f" 耗时={last_run.get('elapsed_s')}s"
        )
    lines.append("")
    lines.append(f"> {_METHOD_NOTE}")
    lines.append("")

    if not feats:
        lines.append("暂无测量数据（轮转尚未运行或状态文件为空）。")
        return "\n".join(lines)

    rows = sorted(feats.items(), key=lambda kv: kv[1].get("delta_mean", 0.0), reverse=True)
    lines.append("## 贡献分排序（delta_mean = baseline_top8 − masked_top8，>0 有正向贡献）")
    lines.append("")
    lines.append("| # | 特征列 | 组 | delta_mean | 最近 delta | CI(最近) | n_runs |")
    lines.append("|---|--------|----|-----------:|-----------:|----------|-------:|")
    for i, (name, f) in enumerate(rows, 1):
        lines.append(
            f"| {i} | `{name}` | {f.get('group') or '—'} | {_fmt_delta(f.get('delta_mean', 0.0))} "
            f"| {_fmt_delta(f.get('delta_last', 0.0))} "
            f"| [{_fmt_delta(f.get('ci_low_last', 0.0))}, {_fmt_delta(f.get('ci_high_last', 0.0))}] "
            f"| {f.get('n_runs', 0)} |"
        )
    lines.append("")

    n_neg = sum(1 for _, f in feats.items() if f.get("delta_mean", 0.0) <= 0)
    lines.append(f"## invalid_feature_mask 候选（delta_mean ≤ 0，共 {n_neg} 列，**仅候选不自动处置**）")
    lines.append("")
    negs = [x for x in rows if x[1].get("delta_mean", 0.0) <= 0]
    if negs:
        lines.append("| 特征列 | 组 | delta_mean | n_runs |")
        lines.append("|--------|----|-----------:|-------:|")
        for name, f in negs:
            lines.append(
                f"| `{name}` | {f.get('group') or '—'} "
                f"| {_fmt_delta(f.get('delta_mean', 0.0))} | {f.get('n_runs', 0)} |"
            )
    else:
        lines.append("暂无（当前已测列均有非负贡献分）。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="R3 逐特征消融报告生成器")
    ap.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="报告输出目录")
    args = ap.parse_args()

    if not STATE_PATH.exists():
        print(f"[R3] 状态文件不存在: {STATE_PATH}（先运行逐特征消融轮转）")
        return 1
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[R3] 状态文件读取失败: {e}")
        return 1

    report = build_report(state)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"feature_ablation_report_{datetime.now().strftime('%Y%m%d')}.md"
    out_path.write_text(report, encoding="utf-8")
    print(f"[R3] 报告已生成: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
