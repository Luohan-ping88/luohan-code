"""复刻 auto_scheduler_v8.py L4461-4495 的经验回放「预测快照」记录块，定位被 DEBUG 吞掉的异常。

安全性：把 experience_replay._PREDICTION_FILE 重定向到系统临时目录，
        绝不写入生产 logs/experience_replay/prediction_records.jsonl。
"""
import json
import pathlib
import sys
import tempfile
import traceback

ROOT = pathlib.Path(r"F:/PL5")
sys.path.insert(0, str(ROOT))

from src.core.learning import experience_replay as er  # noqa: E402

tmp = pathlib.Path(tempfile.gettempdir()) / "er_repro_prediction_records.jsonl"
if tmp.exists():
    tmp.unlink()
er._PREDICTION_FILE = tmp  # 重定向，保护生产文件
print("写入重定向 ->", tmp)

fp = ROOT / "logs" / "final_prediction.json"
data = json.loads(fp.read_text(encoding="utf-8"))
print("archived keys:", list(data.keys())[:12])
print("next_period =", data.get("next_period"))
print("feature_config keys:", list((data.get("feature_config") or {}).keys())[:12])

prediction = data["predictions"]
feat_setup = data["feature_config"] or {}
# 生产里 feature_cols 来自 L4311/4332(特征列列表)；此处用归档里的特征列或占位列表
feature_cols = feat_setup.get("feature_cols") or [f"f{i}" for i in range(171)]

try:
    _target = int(data["next_period"])
    _per_strat = {
        pos: (pred.get("top_k", []) if isinstance(pred, dict) else [])
        for pos, pred in prediction.items()
    }
    _per_model = {
        pos: (pred.get("model_top_k", {}) if isinstance(pred, dict) else {})
        for pos, pred in prediction.items()
    }
    _fgs = []
    if feat_setup.get("feature_selection_method"):
        _fgs.append(str(feat_setup["feature_selection_method"]))
    if feat_setup.get("select_top") is not None:
        _fgs.append(f"top{feat_setup['select_top']}")
    _sel = None  # 生产为 getattr(self,'_selected_strategy_name',None)
    if _sel:
        _fgs.append(str(_sel))

    ok = er.record_prediction(
        run_id=f"pred-{_target}",
        cycle="2026-08-30",
        target_period=_target,
        used_features=feat_setup,
        per_strategy_topk={"ensemble": _per_strat},
        per_model_topk=_per_model,
        feature_groups=_fgs,
        contract_used={
            "feature_cols": feature_cols,
            "use_version": feat_setup.get("use_version"),
        },
    )
    lines = len([ln for ln in tmp.open(encoding="utf-8") if ln.strip()]) if tmp.exists() else 0
    print("\nRESULT: record_prediction ok =", ok, "| 临时文件行数 =", lines)
    if lines:
        rec = json.loads(tmp.read_text(encoding="utf-8").strip().splitlines()[0])
        print("写入记录 kind =", rec.get("kind"), "| target_period =", rec.get("target_period"))
        print("per_strategy_topk 键 =", list((rec.get("per_strategy_topk") or {}).keys()))
        print("per_model_topk 键(位置) =", list((rec.get("per_model_topk") or {}).keys()))
        pm = rec.get("per_model_topk") or {}
        if pm:
            first_pos = next(iter(pm))
            print(f"  {first_pos} 下模型 =", list((pm.get(first_pos) or {}).keys()))
except Exception as e:
    print("\nEXCEPTION:", type(e).__name__, ":", e)
    traceback.print_exc()
