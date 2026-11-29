# -*- coding: utf-8 -*-
"""F-11 影子：校准上移到「权重派生之前」对动态权重分支的影响（只读估算）。

背景
    原实现：权重派生（`_get_dynamic_weights`）读**未校准**的 p_*，融合读**校准后**的 p_*
    ⇒ itransformer 的 mean_max_p≈0.30 仍会把它顶到高权重，而它的输出又已被压平，
    「把过度自信的模型压下去」只落实一半。
    客户 2026-10-24 拍板：把校准上移到权重派生之前。

本脚本量化这一步在 `_get_dynamic_weights` 分支上的影响：
    · 置信度变化（peakiness/熵/top2 差分）
    · 权重变化（固定 base=self.DEFAULT_WEIGHTS、history 均匀 ⇒ 差异只来自 confidence）
    · 融合后 NLL / Brier / ΣP(top8) 的变化
⛔ 只读：不写 models/、不改 config/、不碰预测路径。
⚠️ 局限：无法复现线上的 `_model_performance_history` 与 `_prev_weights`（运行时状态），
    故以「固定 base + 均匀 history」隔离 confidence 通道；这是**方向性估算**，
    不是线上逐位复现。真实占用率需下一周期对比 fusion_trace 的 weights_used。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.optimization_gate import paired_permutation_test  # noqa: E402
from src.core.evaluation.weight_set_evaluator import MODELS, _fuse, load_records  # noqa: E402
from src.core.models.model_inference_calibration import (  # noqa: E402
    active_signature,
    apply_strategy,
)

UNIFORM = np.full(10, 0.1)
BASE = {"stacking": 0.2, "hmm": 0.15, "copula": 0.15, "bsts": 0.2, "mamba": 0.15,
        "itransformer": 0.15}   # 仅作对照锚：真实 base 取 self.weights（运行时可被 regret/regime 覆盖）


def confidence(p):
    p = np.clip(np.asarray(p, float), 1e-12, None)
    p = p / p.sum()
    peak = float(p.max())
    ent = float(-np.sum(p * np.log(p)) / np.log(10))
    s = np.sort(p)[::-1]
    top2 = float(s[0] - s[1]) if len(s) >= 2 else 0.0
    return peak * (1 - ent) + top2 * 0.5


def dynamic_weights(probas):
    conf = np.array([confidence(probas[m]) for m in MODELS])
    cn = conf / (conf.sum() + 1e-12)
    hist = np.full(len(MODELS), 0.5)
    hn = hist / hist.sum()
    base = np.array([BASE[m] for m in MODELS])
    w = base * (0.6 * cn + 0.4 * hn)
    return w / w.sum()


def temp_scale(p):
    e = -np.sum(p * np.log(p + 1e-12)) / np.log(10)
    t = float(np.clip(0.5 + 1.5 * e, 0.5, 2.0))
    q = np.exp(np.log(p + 1e-12) / t)
    return q / q.sum()


def main():
    recs = load_records()
    sig = active_signature()
    ys, pers = [r["digit"] for r in recs], [r["period"] for r in recs]

    w_delta = []
    ps_raw, ps_cal = [], []
    for r in recs:
        raw = {m: r["probas"][m] for m in MODELS}
        cal = dict(raw)
        for m, cfg in sig.items():
            cal[m] = apply_strategy(cal[m], cfg["strategy"], cfg.get("param"))
        w0 = dynamic_weights(raw)
        w1 = dynamic_weights(cal)
        w_delta.append(w1 - w0)
        # 生产链：加权融合 → 温度 → mix(0.35/0.65/0.0)；p_voted 取决于权重，这里用 _fuse 作近似锚
        ps_raw.append(temp_scale(_fuse(raw, dict(zip(MODELS, w0)))))
        ps_cal.append(temp_scale(_fuse(cal, dict(zip(MODELS, w1)))))

    wd = np.array(w_delta)
    print("=== 动态权重变化（校准前 → 校准后，固定 base+均匀 history）===")
    for i, m in enumerate(MODELS):
        print(f"  {m:<14} Δw mean={wd[:, i].mean():+.5f}  min={wd[:, i].min():+.5f}  max={wd[:, i].max():+.5f}")

    def met(ps):
        nll = brier = sp = mx = 0.0
        for p, y in zip(ps, ys):
            nll -= math.log(max(p[y], 1e-12))
            oh = np.zeros(10)
            oh[y] = 1.0
            brier += float(np.sum((p - oh) ** 2))
            sp += float(np.sort(p)[::-1][:8].sum())
            mx += float(p.max())
        n = len(ys)
        return {"nll": nll / n, "brier": brier / n, "sp8": sp / n, "maxp": mx / n}

    a, b = met(ps_raw), met(ps_cal)
    print("\n=== 融合输出（动态权重分支，仅到 temperature 层）===")
    for k in ("nll", "brier", "sp8", "maxp"):
        print(f"  {k:<6} 校准前 {a[k]:.5f} → 校准后 {b[k]:.5f}  Δ{b[k] - a[k]:+.5f}")

    def pn(ps):
        bucket = {}
        for p, y, per in zip(ps, ys, pers):
            bucket.setdefault(per, []).append(-math.log(max(p[y], 1e-12)))
        return [float(np.mean(bucket[k])) for k in sorted(bucket)]

    perm = paired_permutation_test([-v for v in pn(ps_raw)], [-v for v in pn(ps_cal)],
                                   n_perm=2000, seed=20261024)
    print(f"\n配对置换：ΔNLL={b['nll'] - a['nll']:+.6f}  p={perm['p_value']:.4f}  n_pairs={perm['n_pairs']}")
    out = {"delta_w": {m: float(wd[:, i].mean()) for i, m in enumerate(MODELS)},
           "before": a, "after": b, "perm": perm, "calib_signature": sig}
    (ROOT / "logs").mkdir(exist_ok=True)
    (ROOT / "logs" / "shadow_f11_calib_before_weights.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
