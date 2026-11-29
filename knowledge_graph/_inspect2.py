import json
import os


def peek(name, path, maxlen=4000):
    print("=" * 70)
    print(name, "->", path)
    if not os.path.exists(path):
        print("  [MISSING]")
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            txt = f.read(maxlen)
        data = json.loads(txt)
    except Exception as e:
        print("  [ERR]", e)
        return
    if isinstance(data, dict):
        print("  dict keys:", list(data.keys()))
        for k in list(data.keys())[:12]:
            v = data[k]
            print(f"    {k}: {type(v).__name__} = {str(v)[:110]}")
    elif isinstance(data, list):
        print(f"  list len(>=) {len(data)}")
        if data:
            it = data[0]
            print("  item0 type:", type(it).__name__)
            if isinstance(it, dict):
                print("  item0 keys:", list(it.keys()))
                for k, v in it.items():
                    print(f"    {k}: {type(v).__name__} = {str(v)[:110]}")


ROOT = "F:/PL5"
peek("final_prediction", f"{ROOT}/logs/final_prediction.json")
peek("strategy_combo_weights", f"{ROOT}/models/strategy_combo_weights.json")
peek("strategy_evaluation_history", f"{ROOT}/models/strategy_evaluation_history.json")
peek("strategy_adaptor_state", f"{ROOT}/models/strategy_adaptor_state.json")
