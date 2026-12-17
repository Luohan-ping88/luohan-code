"""本轮主链路降规模验证：真实特征工程 + 真实 6 模型训练 + 推理（不写邮件）。

规模：全量 7812 期做特征工程/RFE；取最近 1200 期训练，避免在本沙箱等待生产级
2.5h 动态特征组验证。用于验证「采集→特征→训练→预测」代码路径可运行，
不作为生产模型质量证据。
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor

out = {}
t0 = time.time()
df = PL5DataCollector().load_processed_data()
out["rows"] = len(df)
out["latest_period"] = str(df["period"].iloc[-1])
out["latest_date"] = str(df["date"].iloc[-1])[:10]

t = time.time()
fe = FeatureEngineer()
X = fe.extract_all_features(df, select_top=50, feature_selection_method="rfe")
out["feature_engineering_sec"] = round(time.time() - t, 2)
out["feature_columns"] = X.shape[1]
positions = ["wan", "qian", "bai", "shi", "ge"]
feature_cols = [c for c in X.columns if c not in ["date", "period", "full_number", *positions, "parse_line"]]
out["feature_count"] = len(feature_cols)

train_df = X.tail(1200).reset_index(drop=True)
pred = EnhancedPL5Predictor()
t = time.time()
pred.fit(train_df, feature_cols, parallel=True)
out["fit_sec"] = round(time.time() - t, 2)
out["trained_period"] = pred.trained_period
pred.save_models()
out["models_saved"] = sorted(p.name for p in Path("models").glob("*.pkl"))

last = X.iloc[[-1]][feature_cols].values
recent = {p: X[p].values for p in positions}
t = time.time()
res = pred.predict(last, recent, top_k=8)
out["predict_sec"] = round(time.time() - t, 3)
out["top8"] = {p: res[p]["top_k"] for p in positions}
out["total_sec"] = round(time.time() - t0, 2)
print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
