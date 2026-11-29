#!/usr/bin/env python
"""predict() 等价性对照工具 —— 重构验收基线（噪声带口径，非"逐位相等"）。

背景（2026-11-05 实测）
----------------------
`EnhancedPL5Predictor.predict()` 每次调用开头会 `np.random.seed(...)`（当
`PL5_FIX_SEED_FOR_PREDICTION=1`），但**同输入同代码连跑两次结果仍不同**：
实测 5 位置融合分布最大 |Δ| ≈ 4.4e-03。因此「Δ=0 / 逐位相等」这个验收标准
在本项目**物理上不成立**；正确口径是：
    重构后的差异必须落在「同代码重复调用」的固有噪声带内，且 top-8 集合一致。

本工具做三件事
------------
1. `--self-check [--runs N]`：量化固有噪声带（同代码 N 次调用的逐字段最大 |Δ|）
2. `--snapshot`：落盘基线 = 第 1 次结果 + 噪声带
3. `--check`：跑一次，逐字段比对「是否超出噪声带」，并单独校验 top-8 集合

隔离（绝不碰生产）
----------------
- 只 predict，不 fit / 不 save_models（不写 pkl）
- monkeypatch `_persist_fusion_trace` / `_persist_raw_model_scores`（不写 jsonl，改内存捕获）
- 只读 `data/processed` 与 `models/`

用法
----
    python scripts/predict_delta0.py --self-check --runs 5
    python scripts/predict_delta0.py --snapshot --runs 3
    python scripts/predict_delta0.py --check
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASELINE = ROOT / "deliverables" / "engineering-assurance" / "baselines" / "predict-delta0.json"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
FIXED_PERIOD = 2026295  # 与 2026-11-04 周期目标期号一致（仅用于种子与 trace 期号）
DROP_KEYS = {"ts", "timestamp", "generated_at", "duration", "duration_ms", "elapsed"}
TOP_KEYS = ("top_k",)


def _jsonable(obj, ndigits: int = 12):
    """递归转成可稳定序列化的结构；浮点统一 round，避免 repr 抖动。"""
    try:
        import numpy as np

        if isinstance(obj, np.ndarray):
            return [round(float(x), ndigits) for x in obj.ravel().tolist()]
        if isinstance(obj, (np.floating,)):
            return round(float(obj), ndigits)
        if isinstance(obj, (np.integer,)):
            return int(obj)
    except Exception:
        pass
    if isinstance(obj, dict):
        return {str(k): _jsonable(v, ndigits) for k, v in sorted(obj.items()) if k not in DROP_KEYS}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v, ndigits) for v in obj]
    if isinstance(obj, float):
        return round(obj, ndigits)
    if isinstance(obj, (int, bool)) or obj is None or isinstance(obj, str):
        return obj
    return str(obj)


def _flatten(obj, prefix: str = "", out: dict | None = None) -> dict:
    """把嵌套结构压平成 {字段路径: 值}；列表**按索引**展开（禁用 [*] 折叠，
    否则同族元素互相覆盖，篡改首元素会漏检 —— 2026-11-05 负向哨兵实测坑）。"""
    if out is None:
        out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            _flatten(v, f"{prefix}.{k}", out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _flatten(v, f"{prefix}[{i}]", out)
    else:
        out[prefix] = obj
    return out


def _git_head() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _load_inputs():
    """按主链 `task_final_prediction` 的口径重建 predict 输入（只读）。"""
    import pandas as pd

    from src.core.config import ModelConfig
    from src.core.features.engineer import FeatureEngineer
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    data = pd.read_csv(ROOT / "data" / "processed" / "pl5_processed.csv")
    data = data.sort_values("period").reset_index(drop=True)

    engineer = FeatureEngineer(enable_parallel=False)
    features = engineer.extract_all_features(
        data,
        select_top=None,
        feature_selection_method="contract_aligned",
        detect_drift=False,
        enable_scaler=False,
        honor_contract=True,
    )

    predictor = EnhancedPL5Predictor(ModelConfig())
    if not predictor.load_models() or not predictor.is_trained:
        raise RuntimeError("生产模型加载失败（load_models=False 或 is_trained=False）")

    model_cols = list(getattr(predictor, "feature_cols", None) or [])
    if not model_cols:
        raise RuntimeError("模型未携带 feature_cols，拒绝在特征集不明的情况下建基线")

    missing = [c for c in model_cols if c not in features.columns]
    if missing:
        raise RuntimeError(
            f"特征集失配：模型需要 {len(model_cols)} 列，缺 {len(missing)} 列，例如 {missing[:5]}"
        )

    return {
        "predictor": predictor,
        "test_features": features.iloc[-1][list(model_cols)].values.astype(float),
        "feature_names": list(model_cols),
        "recent_original_data": {pos: data[pos].values[-10:] for pos in POSITIONS},
        "rows": int(len(data)),
        "last_period": int(data["period"].iloc[-1]),
    }


def _run_once(inputs, use_rl: bool = True, use_unc: bool = True, model_weights=None) -> dict:
    import src.core.models.enhanced_predictor as ep

    captured = {"fusion": [], "raw": []}
    orig_fusion, orig_raw = ep._persist_fusion_trace, ep._persist_raw_model_scores

    def _cap_fusion(period, position, trace):
        captured["fusion"].append({"period": period, "position": position, "trace": _jsonable(trace)})

    def _cap_raw(period, position, vectors, weights_used, calib=None):
        captured["raw"].append(
            {
                "period": period,
                "position": position,
                "vectors": _jsonable(vectors),
                "weights_used": _jsonable(weights_used),
                "calib": _jsonable(calib),
            }
        )

    ep._persist_fusion_trace = _cap_fusion
    ep._persist_raw_model_scores = _cap_raw
    try:
        pred = inputs["predictor"].predict(
            inputs["test_features"],
            inputs["recent_original_data"],
            top_k=8,
            use_rl=use_rl,
            use_uncertainty=use_unc,
            period=FIXED_PERIOD,
            feature_names=inputs["feature_names"],
            model_weights=model_weights,
            ensemble_method_override=None,
        )
        contract_failure = bool(getattr(inputs["predictor"], "contract_failure", False))
    finally:
        ep._persist_fusion_trace = orig_fusion
        ep._persist_raw_model_scores = orig_raw

    return {
        "contract_failure": contract_failure,
        "positions": _jsonable(pred),
        "fusion_trace": captured["fusion"],
        "raw_scores": captured["raw"],
    }


def _top_sets(result: dict) -> dict:
    out = {}
    for pos, payload in (result.get("positions") or {}).items():
        if isinstance(payload, dict):
            out[pos] = list(payload.get("top_k") or [])
    return out


def _noise_band(runs: list[dict]) -> dict:
    """同代码多次调用 ⇒ 每个字段族的固有 |Δ| 上界。"""
    flats = [_flatten(r) for r in runs]
    keys = set().union(*[set(f) for f in flats]) if flats else set()
    band = {}
    for k in keys:
        vals = [f.get(k) for f in flats]
        nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if len(nums) >= 2:
            band[k] = round(max(nums) - min(nums), 12)
    return band


def _check_against(result: dict, base: dict, band: dict) -> list:
    """返回超带差异；数值字段按噪声带判定，top_k 按集合判定。"""
    cur = _flatten(result)
    old = _flatten(base)
    diffs = []
    for k in sorted(set(old) | set(cur)):
        if ".top_k" in k:
            continue
        a, b = old.get(k), cur.get(k)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
            tol = band.get(k, 0.0) or 0.0
            tol = max(tol * 1.5, 1e-12)
            if abs(float(a) - float(b)) > tol:
                diffs.append(f"{k}: {a} vs {b} (|Δ|={abs(float(a) - float(b)):.3e} > 带宽 {tol:.3e})")
        elif a != b:
            diffs.append(f"{k}: {a!r} vs {b!r}")

    old_top, cur_top = _top_sets({"positions": base.get("positions")}), _top_sets({"positions": result.get("positions")})
    for pos in sorted(set(old_top) | set(cur_top)):
        if set(old_top.get(pos, [])) != set(cur_top.get(pos, [])):
            diffs.append(f"positions.{pos}.top_k 集合不同: {old_top.get(pos)} vs {cur_top.get(pos)}")
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser(description="predict() 等价性对照工具（噪声带口径）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--self-check", action="store_true", help="量化固有噪声带")
    g.add_argument("--snapshot", action="store_true", help="生成/覆盖基线（结果+噪声带）")
    g.add_argument("--check", action="store_true", help="与基线比对（容差=噪声带）")
    ap.add_argument("--runs", type=int, default=3, help="self-check/snapshot 的重复次数")
    ap.add_argument("--baseline", default=str(BASELINE))
    ap.add_argument("--no-rl", action="store_true", help="诊断用：关闭 RL 路径")
    ap.add_argument("--no-unc", action="store_true", help="诊断用：关闭不确定性路径")
    ap.add_argument(
        "--dynamic-weights",
        action="store_true",
        help="诊断用：沿用生产动态权重（model_weights=None）；默认固定 1/6 以隔离自适应状态",
    )
    args = ap.parse_args()

    os.environ["PL5_FIX_SEED_FOR_PREDICTION"] = "1"
    use_rl, use_unc = not args.no_rl, not args.no_unc
    # 【2026-11-05 实测】model_weights=None 时 predict 会先跑 _apply_dynamic_weights_if_enabled
    # 且该步在 np.random.seed 之前、并会就地改写 self.weights ⇒ 同输入连续调用权重漂移达 7.6e-2。
    # 做重构等价验收必须固定权重，否则比的是自适应状态而不是被测逻辑。
    model_weights = None if args.dynamic_weights else [1.0 / 6] * 6

    t0 = time.time()
    inputs = _load_inputs()
    print(
        f"[Δ0] 输入就绪 rows={inputs['rows']} last_period={inputs['last_period']} "
        f"features={len(inputs['feature_names'])} load={time.time() - t0:.1f}s "
        f"rl={use_rl} unc={use_unc}",
        flush=True,
    )

    if args.check:
        path = Path(args.baseline)
        if not path.exists():
            print(f"[Δ0] ❌ 基线不存在: {path}", flush=True)
            return 3
        base = json.loads(path.read_text(encoding="utf-8"))
        cur = _run_once(inputs, use_rl, use_unc, model_weights)
        diffs = _check_against(cur, base.get("result", {}), base.get("noise_band", {}))
        if diffs:
            print(f"[Δ0] ❌ 超出噪声带：{len(diffs)} 处", flush=True)
            for d in diffs[:20]:
                print("   ", d, flush=True)
            return 1
        print(
            f"[Δ0] ✅ 等价（全部字段落在噪声带内，top-8 集合一致；"
            f"基线 git={base.get('meta', {}).get('git')}）",
            flush=True,
        )
        return 0

    runs = []
    for i in range(max(1, args.runs)):
        t = time.time()
        runs.append(_run_once(inputs, use_rl, use_unc, model_weights))
        print(f"[Δ0] run {i + 1}/{args.runs} 完成 {time.time() - t:.1f}s", flush=True)

    band = _noise_band(runs)
    worst = sorted(band.items(), key=lambda kv: -kv[1])[:8]
    nonzero = sum(1 for v in band.values() if v > 0)
    print(f"[Δ0] 固有噪声：{nonzero}/{len(band)} 个字段族存在差异；Top8 上界：", flush=True)
    for k, v in worst:
        print(f"    {k}  Δmax={v:.3e}", flush=True)

    if args.self_check:
        print(
            "[Δ0] ✅ 噪声带已量化。结论：predict 非逐位确定，"
            "验收须用「不超带 + top-8 集合一致」，禁用「Δ=0」口径。",
            flush=True,
        )
        return 0

    payload = {
        "meta": {
            "git": _git_head(),
            "period": FIXED_PERIOD,
            "rows": inputs["rows"],
            "last_period": inputs["last_period"],
            "n_features": len(inputs["feature_names"]),
            "runs": len(runs),
            "use_rl": use_rl,
            "use_unc": use_unc,
            "weights_mode": "dynamic" if args.dynamic_weights else "fixed_uniform",
            "seed_env": os.environ.get("PL5_FIX_SEED_FOR_PREDICTION"),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
        "result": runs[0],
        "noise_band": band,
    }
    path = Path(args.baseline)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[Δ0] ✅ 基线写入 {path}（{path.stat().st_size} bytes）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
