"""【拍板项①】R8 遗漏池契约准入门评估（客户已批准走证据链，2026-10-05）。

批准 ≠ 免门：契约准入 = 特征门（R2 FDR 守门）+ 拍板 两个必要条件，
本脚本产出证据包，交由证据链裁定是否扩契约 171→186。

评估内容：
  1. R2 feature_group_gate：遗漏池 15 列 (组×位置) 卡方 + 组内 Bonferroni + BH-FDR
  2. 逐列消融适用性判定（introspect 结论：契约外列不在模型输入，消融结构性不适用）

判定（写进报告，不自动改契约）：
  * 门 PASSED 且存在非零正贡献 → 建议进入契约扩展流程（retrain 路径 + validate_contract_lock）
  * 否则 → 维持契约外 ride-along，R3 轮转继续攒证据

用法：venv/Scripts/python.exe scripts/omission_pool_gate_eval.py
退出码：0=报告已出（无论过门与否）；2=数据/环境故障
"""

from __future__ import annotations

import pickle
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PKL = ROOT / "models" / "enhanced_predictor_v10.pkl"
PROCESSED = ROOT / "data" / "processed" / "pl5_processed.csv"
OUT_MD = ROOT / "docs" / "audit" / "omission_pool_gate_20261005.md"
OMISSION_SUFFIXES = ("_omission_cur", "_omission_mean100", "_omission_max100")


def main() -> int:
    import pandas as pd

    from src.core.features.engineer import FeatureEngineer
    from src.core.features.feature_group_gate import (
        VERDICT_PASSED,
        run_gate,
    )
    from src.core.utils.time_utils import now_utc8

    print("[R8门] 加载预测器 pkl ...")
    state = pickle.load(open(PKL, "rb"))
    predictor = types.SimpleNamespace(**state) if isinstance(state, dict) else state
    feature_cols = list(getattr(predictor, "feature_cols", None) or [])
    st = getattr(predictor, "stacking", None)
    if not feature_cols or not isinstance(st, dict) or not st:
        print("[R8门] pkl 契约/stacking 不可用，中止")
        return 2

    print("[R8门] 加载 processed 数据 ...")
    df = pd.read_csv(PROCESSED).sort_values("period").reset_index(drop=True)
    print(f"[R8门] 数据: {len(df)} 期 (末行 {df['period'].iloc[-1]})")

    print("[R8门] 构建特征矩阵 (honor_contract=True) ...")
    engineer = FeatureEngineer(use_config=True)
    df_features = engineer.extract_all_features(df, honor_contract=True)
    print(f"[R8门] 特征矩阵: {df_features.shape}")

    omission_cols = [
        c for c in df_features.columns
        if any(c.endswith(s) for s in OMISSION_SUFFIXES)
    ]
    if len(omission_cols) != 15:
        print(f"[R8门] 遗漏池列数异常: {len(omission_cols)} (期望 15)，中止")
        return 2
    in_contract = [c for c in omission_cols if c in feature_cols]
    print(f"[R8门] 遗漏池 15 列; 其中已在契约: {len(in_contract)}")

    # ── 第 1 步：R2 组级统计守门（FDR）──
    print("[R8门] 第 1 步: feature_group_gate (卡方+组内Bonferroni+BH-FDR) ...")
    gate = run_gate(
        df_features,
        omission_cols,
        group_map={"omission_pool": omission_cols},
    )
    gate_tests = [t for t in gate["tests"] if t.get("group") == "omission_pool"]
    gate_summary = gate["group_summary"].get("omission_pool", {})
    gate_verdict = gate_summary.get("group_verdict", "UNKNOWN")

    # ── 第 2 步：消融适用性判定（结构性说明，非测量）──
    # introspect 结论（enhanced_predictor.py:710 predict_proba_position）：
    #   row 直接 reshape 后喂基模型（训练于契约 171 维）→ 契约外列不在模型输入，
    #   掩码遗漏列对模型输出零效应 ⇒ 逐列消融对遗漏列**结构性不适用**（测了恒 0）。
    #   遗漏列获取证据的唯一路径 = 先门后影子训练对照（见报告「后续」）。
    abl_note = (
        "逐列掩码消融对契约外列结构性不适用：stacking 基模型训练于契约 171 维，"
        "遗漏列不在模型输入（predict_proba_position 直接按位喂 row），掩码零效应。"
        "R3 轮转消融池 = 契约列，遗漏列不在其中（select_features_for_cycle 基于契约）。"
    )
    try:
        from src.core.features.group_ablation import DEFAULT_N_PERIODS  # noqa: F401
    except ImportError:
        pass

    # ── 判定 ──
    gate_pass = gate_verdict == VERDICT_PASSED
    if gate_pass:
        verdict_text = "门 PASSED → 进入下一阶段：171+15 影子训练对照回测（显著为正才扩契约，retrain 路径 + validate_contract_lock.py）"
    else:
        verdict_text = "未达准入门 → 维持契约外 ride-along（与 i.i.d. 零假设一致；无准入动作）"

    lines = [
        "# R8 遗漏池契约准入门评估（2026-10-05）",
        "",
        f"- 生成时间：{now_utc8().isoformat(timespec='seconds')}",
        "",
        "- 背景：客户已批准走证据链；**批准≠免门**，契约准入须「门 PASSED + 拍板」双条件。",
        f"- 数据：{len(df)} 期（末行 {df['period'].iloc[-1]}）；遗漏池 {len(omission_cols)} 列（契约外 ride-along，契约列含 {len(in_contract)}）。",
        "",
        "## 1. R2 组级统计守门（卡方+组内Bonferroni+BH-FDR）",
        "",
        f"- 组级判定：**{gate_verdict}**",
        "",
        "| 位置 | n_features | min_p | group_p | q_value | verdict |",
        "|---|---|---|---|---|---|",
    ]
    for t in gate_tests:
        lines.append(
            f"| {t.get('position', '-')} | {t.get('n_features', '-')} "
            f"| {t.get('min_p', '-')} | {t.get('group_p', '-')} "
            f"| {t.get('q_value', '-')} | {t['verdict']} |"
        )
    lines += [
        "",
        "## 2. 逐列消融适用性（结构性说明）",
        "",
        f"- {abl_note}",
        "",
        "## 3. 判定",
        "",
        f"- 门判定：**{gate_verdict}**（5 位置×遗漏池组，alpha={gate.get('alpha')}）。",
        f"- **结论：{verdict_text}**",
        "",
        "## 4. 后续",
        "",
        "- ride-along 不变：15 列继续随矩阵计算（不影响契约锁与模型输入）。",
        "- 证据路径（若未来要准入）：先 R2 门 PASSED（当前未过）→ 再做 171+15 影子训练对照 7738 期回测 Top8 差值 → 显著为正才扩契约（仅可叠加，171→186）。",
        "- 本评估只读不写：未触碰 feature_ablation_state.json / pkl / 契约。",
    ]
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[R8门] 判定: {gate_verdict} -> {verdict_text}")
    print(f"[R8门] 报告已生成: {OUT_MD}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
