import json
import os
import sys

ROOT = "F:/PL5"
files = {
    "feedback_learning_history": f"{ROOT}/models/feedback_learning_history.json",
    "learning_history": f"{ROOT}/models/learning_history.json",
    "suggestion_history": f"{ROOT}/models/suggestion_history.json",
    "prediction_history": f"{ROOT}/models/prediction_history.json",
    "verified_predictions": f"{ROOT}/logs/verified_predictions.json",
    "evaluation_feedback": f"{ROOT}/logs/evaluation_feedback.json",
}


def summ(name, path):
    print("=" * 70)
    print(name, "->", path)
    if not os.path.exists(path):
        print("  [MISSING]")
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print("  [ERR]", e)
        return
    if isinstance(data, list):
        print(f"  type=list len={len(data)}")
        if data:
            item = data[0]
            if isinstance(item, dict):
                print("  item0 keys:", list(item.keys()))
                for k, v in item.items():
                    s = str(v)
                    print(f"    {k}: {type(v).__name__} = {s[:90]}")
            else:
                print("  item0 type:", type(item).__name__, str(item)[:120])
    elif isinstance(data, dict):
        print("  type=dict keys:", list(data.keys())[:40])
        for k in list(data.keys())[:10]:
            v = data[k]
            print(f"    {k}: {type(v).__name__} = {str(v)[:90]}")
    else:
        print("  type=", type(data).__name__)


for n, p in files.items():
    summ(n, p)
