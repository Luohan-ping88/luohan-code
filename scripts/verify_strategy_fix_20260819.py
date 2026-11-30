"""Validate strategy fix (2026-08-19): define_strategies data-driven + hmm/copula cap.

Read-only check: imports StrategyEvaluator, asserts all 6 strategies include mamba/
itransformer and sum to 1.0, and replicates the apply_strategy_weights cap arithmetic
to confirm a stale hmm_dominant(0.7) input is neutralized.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402


def cap_weights(model_weights, INFO_CAP=0.12):
    """Replicate enhanced_predictor.apply_strategy_weights cap logic."""
    mw = {k: float(v) for k, v in model_weights.items() if v is not None}
    for bad in ("hmm", "copula"):
        if mw.get(bad, 0.0) > INFO_CAP:
            excess = mw[bad] - INFO_CAP
            mw[bad] = INFO_CAP
            info_keys = [k for k in ("stacking", "bsts", "mamba", "itransformer") if k in mw]
            if info_keys:
                s0 = sum(mw[k] for k in info_keys)
                for k in info_keys:
                    mw[k] = mw[k] + excess * (mw[k] / s0)
    order = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
    resolved = np.array([mw.get(m, 0.0) for m in order], dtype=float)
    s = resolved.sum()
    return resolved / s if s > 0 else resolved


def main():
    from src.core.strategy_evaluator import StrategyEvaluator

    strat = StrategyEvaluator().define_strategies()
    print(f"strategies defined: {list(strat.keys())}")
    ok = True
    for name, cfg in strat.items():
        mw = cfg["model_weights"]
        has_all = all(
            m in mw for m in ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
        )
        total = round(sum(mw.values()), 6)
        hmm_ok = mw["hmm"] <= 0.12 and mw["copula"] <= 0.12
        flag = "OK" if (has_all and abs(total - 1.0) < 1e-6 and hmm_ok) else "FAIL"
        if flag == "FAIL":
            ok = False
        print(f"  {name:16s} sum={total:.3f} all6={has_all} hmm/copula<=0.12={hmm_ok} -> {flag}")
        print(f"      weights={mw}")

    # Replicate cap on a STALE hmm_dominant input (the dangerous legacy case)
    stale = {"stacking": 0.1, "hmm": 0.7, "copula": 0.1, "bsts": 0.1}
    capped = cap_weights(stale)
    print(
        f"\nStale hmm_dominant {stale} -> capped norm {dict(zip(['stacking','hmm','copula','bsts','mamba','itransformer'], np.round(capped,3).tolist()))}"
    )
    cap_ok = capped[1] <= 0.12 + 1e-9  # hmm index 1
    print(f"  hmm capped to <=0.12: {cap_ok}")
    if not cap_ok:
        ok = False

    print("\nRESULT:", "ALL PASS" if ok else "FAILURES PRESENT")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
