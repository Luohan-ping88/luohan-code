#!/usr/bin/env python3
"""预测归档模块冒烟测试(隔离临时目录, 不污染真实归档)。"""

import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pandas as pd  # noqa: E402

import scripts.prediction_archive as pa  # noqa: E402

# 隔离到临时目录
TMP = Path(tempfile.mkdtemp(prefix="archive_smoke_"))
pa.ARCHIVE_JSON = TMP / "prediction_archive.json"
pa.REPORTS_DIR = TMP / "reports"
pa.AUDIT_HTML = TMP / "audit_report.html"
pa.AUDIT_JSON = TMP / "audit_report.json"

random.seed(42)

# 真实历史开奖(末40期)作为"真实数字"
df = pd.read_csv(ROOT / "data" / "processed" / "pl5_processed.csv")
df["period"] = df["period"].astype(int)
recent = df.tail(40)
print(f"[smoke] 使用真实开奖末 {len(recent)} 期做合成预测演示")


def make_topk(actual, weak=False):
    """构造8码: 控制 actual 落入的 rank 以模拟命中率。weak 位置 top8 更低。"""
    in_top8 = random.random() < (0.82 if not weak else 0.62)
    if in_top8:
        r = random.randint(0, 7)  # 命中 Top8, rank 决定 Top5/Top3
    else:
        r = random.randint(8, 9)  # 未进 Top8
    rest = [d for d in range(10) if d != actual]
    random.shuffle(rest)
    if in_top8:
        out = [actual] + rest[:7]
        out[0], out[r] = out[r], out[0]  # 放到 rank r
    else:
        out = rest[:8]
    return out[:8]


N = 0
for _, row in recent.iterrows():
    per = int(row["period"])
    preds = {}
    for pos in pa.POSITIONS:
        a = int(row[pos])
        preds[pos] = {
            "top_k": make_topk(a, weak=(pos == "ge")),
            "probabilities": [0.15 - i * 0.01 for i in range(8)],
            "uncertainty": 0.3,
            "weights_used": {"stacking": 0.2},
        }
    pa.save_prediction(
        period=per,
        predictions=preds,
        analysis_data={"form_analysis": {pos: {"trend": "上升"} for pos in pa.POSITIONS}},
        source="smoke",
    )
    N += 1

# 写出临时 CSV(含这些期号真实开奖)
tmp_csv = TMP / "pl5_processed.csv"
recent.to_csv(tmp_csv, index=False)

# 对账
summary = pa.reconcile_all(str(tmp_csv))
print(f"[smoke] reconcile 结果: {summary}")

# 审计
rep = pa.build_audit(window=40)
print(
    f"[smoke] audit n={rep['n_reconciled']} 最弱={rep['worst_position']} 最强={rep['best_position']}"
)
for pos in pa.POSITIONS:
    d = rep["positions"][pos]
    def _p(v):
        return f"{v:.1%}" if isinstance(v, (int, float)) else "-"
    print(
        f"   {pa.POS_NAMES[pos]}: Top8={_p(d['top8'])} Top5={_p(d['top5'])} Top3={_p(d['top3'])} "
        f"[{rep['root_causes'][pos]['level']}]"
    )

# 断言
assert summary["reconciled"] == N, "reconcile 数量不符"
assert rep["n_reconciled"] == N
assert pa.AUDIT_HTML.exists() and pa.AUDIT_JSON.exists()
html = pa.AUDIT_HTML.read_text(encoding="utf-8")
assert "各位置达成率对照" in html and "Top8(基数)" in html
print(f"[smoke] OK. 产物: {pa.AUDIT_HTML}")
print(f"[smoke] 临时目录(测试完可删): {TMP}")


def _p(v):
    return f"{v:.1%}" if isinstance(v, (int, float)) else "-"
