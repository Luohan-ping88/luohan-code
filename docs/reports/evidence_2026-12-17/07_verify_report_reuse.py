import json, sys, time
from pathlib import Path
sys.path.insert(0, ".")
from src.app.analyze_and_send import analyze_and_send
pred = json.load(open("results/prediction_2026338.json"))["predictions"]
t=time.time()
r = analyze_and_send(precomputed_predictions=pred, send_email=False)
print("RESULT_TYPE", type(r).__name__)
print("RESULT", json.dumps(r, ensure_ascii=False, default=str)[:1000] if isinstance(r,(dict,list)) else r)
print("SEC", round(time.time()-t,2))
print("REPORTS", sorted(str(p) for p in Path("data/archive/reports").glob("*.html"))[-2:])
