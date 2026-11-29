# -*- coding: utf-8 -*-
"""生成 data_pipeline 的测试数据（CSV / JSON / Excel / SQLite）与完整配置。"""
import json
import random
import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
FIX = ROOT / "fixtures"
FIX.mkdir(exist_ok=True)
random.seed(20261025)

# ---------- 1. CSV：含重复行、缺失、脏类型、异常值 ----------
cities = ["北京", "上海", "广州", "深圳", "杭州", "成都"]
channels = ["自然流量", "搜索广告", "社交裂变", "老客复购"]
rows = []
for i in range(240):
    day = pd.Timestamp("2026-09-01") + pd.Timedelta(days=i % 30)
    qty = random.randint(1, 12)
    price = round(random.uniform(19.9, 399.0), 2)
    rows.append({
        "order_id": f"SO{100000 + i}",
        "stat_date": day.strftime("%Y-%m-%d"),
        "city": random.choice(cities),
        "channel": random.choice(channels),
        "qty": qty,
        "amount": round(qty * price, 2),
        "rating": round(random.uniform(1.0, 5.0), 1) if random.random() > 0.08 else None,
    })

df = pd.DataFrame(rows)
# 注入缺失
for idx in random.sample(range(len(df)), 18):
    df.loc[idx, "amount"] = None
for idx in random.sample(range(len(df)), 9):
    df.loc[idx, "city"] = None
# 注入异常值（3 条极端金额）
for idx in random.sample(range(len(df)), 3):
    df.loc[idx, "amount"] = 99999.0
# 注入重复行
df = pd.concat([df, df.sample(6, random_state=7)], ignore_index=True)
# 注入脏数值（字符串混入）
df.loc[df.index[:5], "qty"] = ["3", "4", "5", "6", "7"]
df.to_csv(FIX / "sales.csv", index=False, encoding="utf-8-sig")

# ---------- 2. JSON：数组 + 嵌套对象 ----------
events = [
    {"event_id": f"E{i:04d}", "user": {"id": f"U{random.randint(1, 90):03d}", "city": random.choice(cities)},
     "type": random.choice(["view", "cart", "pay"]), "ts": (pd.Timestamp("2026-09-01") + pd.Timedelta(hours=i)).isoformat(),
     "value": round(random.uniform(1, 500), 2)}
    for i in range(80)
]
(FIX / "events.json").write_text(json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8")

# ---------- 3. Excel：两个 sheet ----------
with pd.ExcelWriter(FIX / "finance.xlsx", engine="openpyxl") as writer:
    df.head(60).to_excel(writer, sheet_name="明细", index=False)
    pd.DataFrame({
        "月份": ["2026-07", "2026-08", "2026-09"],
        "预算": [120000, 135000, 150000],
        "实际": [118400, 141200, 156800],
    }).to_excel(writer, sheet_name="预算", index=False)

# ---------- 4. SQLite ----------
db = FIX / "app.db"
if db.exists():
    db.unlink()
with sqlite3.connect(db) as conn:
    df.head(100).to_sql("orders", conn, index=False, if_exists="replace")

# ---------- 5. 完整配置（分组 + 透视 + 重采样） ----------
cfg = {
    "source": {"kind": "csv", "path": str(FIX / "sales.csv"), "options": {"encoding": "utf-8-sig"}},
    "cleaning": {
        "drop_duplicates": True,
        "dedupe_subset": ["order_id"],
        "missing_strategy": "fill",
        "fill_numeric": "median",
        "fill_categorical": "mode",
        "type_map": {"qty": "int", "amount": "float", "stat_date": "datetime", "rating": "float"},
        "outlier_method": "iqr",
        "outlier_threshold": 1.5,
        "outlier_action": "clip",
    },
    "aggregation": {
        "group_by": ["city", "channel"],
        "metrics": {
            "订单数": ["order_id", "count"],
            "销量": ["qty", "sum"],
            "销售额": ["amount", "sum"],
            "客单价": ["amount", "mean"],
            "评分均值": ["rating", "mean"],
        },
        "pivot": {"index": ["city"], "columns": ["channel"], "values": ["amount"], "aggfunc": "sum"},
        "resample": {"time_col": "stat_date", "freq": "W", "agg": {"amount": "sum", "qty": "sum"}},
    },
    "report": {"title": "销售数据质量报告", "output": "sales_quality_report.html", "top_n": 10},
    "out_dir": str(ROOT / "out_full"),
}
(ROOT / "pipeline_full.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
print("fixtures ready:", sorted(p.name for p in FIX.iterdir()))
