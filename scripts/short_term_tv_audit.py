#!/usr/bin/env python
"""短期结构审计 CLI（只读）—— S1 + S2 的稳定入口。

用法::

    # 全部（默认）
    F:/PL5/venv/Scripts/python.exe scripts/short_term_tv_audit.py

    # 仅条件连长 + 块级序列依赖（S1）
    ... scripts/short_term_tv_audit.py --mode s1

    # 仅时变层（S2）
    ... scripts/short_term_tv_audit.py --mode s2 --min-seg 300

设计约束（2026-11-07 客户质疑后重建）：
  ⛔ 纯只读：不改模型/权重/契约，不接主链，不写 logs/models/data/health/config。
  ⛔ 判据只回答「是否达到准入门」，不回答「是否是真信号」。
     未过门一律表述为「未达准入门」，禁止写「噪声 / 伪信号 / 不可预测」。
  ⛔ 全期池化结果不得用于回溯否决局部模式。
  ✅ 等价性一律走三值口径（``src/core/ssl_pretrain/feasibility.py``）：
     样本量不足以支撑 margin 时输出「该样本量下不可判定」，而非「未确立等价」。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# ⛔ 只把 ROOT 放进 sys.path。原有一行 `sys.path.insert(0, str(HERE))` 是为
# `import _tv_core / _tv_timevarying` 服务的；2026-11-07 提升到
# `src/core/adaptive/` 后已无用途。留着它会把 227 个 `scripts/*.py` 放到
# sys.path[0]：一旦日后出现 `scripts/json.py` 之类同名文件，就会静默遮蔽
# 标准库/三方包（当前实测无碰撞，属潜伏隐患）。
sys.path.insert(0, str(ROOT))

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
FEATURES = {"odd": lambda d: d % 2 == 1, "big": lambda d: d >= 5}


def _load():
    import logging

    logging.disable(logging.CRITICAL)
    # 扇入守卫（tests/unit/test_gate_api_surface.py::TestFanInGuard）要求新增调用方
    # 一律走契约冻结 facade；gate_api.__all__ 已显式导出 _load_history。
    from src.core.adaptive.gate_api import _load_history

    hist = _load_history()
    keys = sorted(hist.keys())
    import numpy as np

    X = np.asarray([[int(hist[k][p]) for p in POSITIONS] for k in keys], dtype=np.int8)
    return X, keys


def run_s1(X, rng, n_perm: int, min_events: int) -> dict:
    import numpy as np

    from src.core.adaptive import state_conditional as C

    cond = {}
    for fname, fn in FEATURES.items():
        for j, pos in enumerate(POSITIONS):
            b = fn(X[:, j]).astype(float)
            cond[f"{pos}_{fname}"] = C.cond_curve_test(b, 11, rng, n_perm=n_perm,
                                                       min_events=min_events)
    block = []
    for fname, fn in FEATURES.items():
        for j, pos in enumerate(POSITIONS):
            b = fn(X[:, j]).astype(float)
            for w in (30, 60, 150, 500):
                r = C.block_dependence(b, w, rng, n_perm=n_perm)
                if r.get("insufficient"):
                    continue
                block.append({"feature": fname, "pos": pos, **r})
    q_r = C.bh_fdr(np.array([r["p_perm_r"] for r in block]))
    for r, q in zip(block, q_r):
        r["q_bh_r"] = round(float(q), 4)
        r["effect_ok"] = bool(abs(r["r_lag1"]) >= 0.10)
        r["admitted"] = bool(r["q_bh_r"] < 0.05 and r["p_perm_r"] < 0.05 and r["effect_ok"])

    cond_pass = [k for k, v in cond.items() if v.get("p_perm") is not None
                 and v["p_perm"] < 0.05]
    return {
        "cond_curve": cond,
        "cond_curve_any_p_lt_0.05": cond_pass,
        "block_dependence": block,
        "block_n_tests": len(block),
        "block_n_admitted": int(sum(r["admitted"] for r in block)),
    }


def run_s2(X, keys, rng, min_seg: int, max_cp: int, n_boot: int,
           explore_fraction: float) -> dict:
    import numpy as np

    from src.core.adaptive import time_varying_equivalence as T

    n = X.shape[0]
    res = {"n": int(n), "min_seg": min_seg, "max_cp": max_cp}

    # 等价性可行性（三值口径）—— 每个 margin 都**真算** 50 格 TOST，不用占位值
    from src.core.ssl_pretrain.feasibility import classify

    def _tost_all50(margin_pp: float, alpha: float = 0.05) -> bool:
        n_cells_eq = 0
        for j in range(X.shape[1]):
            for d in range(10):
                k = int((X[:, j] == d).sum())
                if T.tost_pvalue(k, n, 0.10, margin_pp / 100.0) < alpha:
                    n_cells_eq += 1
        return n_cells_eq == 50, n_cells_eq

    feas = {}
    for margin in (0.5, 1.0, 1.5, 2.0):
        passed, n_eq = _tost_all50(margin)
        rec = classify(margin, n, passed)
        rec["cells_equivalent"] = f"{n_eq}/50"
        feas[f"±{margin}pp"] = rec
    res["tost_feasibility"] = feas
    res["tost_by_window"] = T.rolling_tost_feasibility(X)

    # 全期分段 + 极端段定位
    m_all, det_all = T.segment_maxdev(X, min_seg, max_cp)
    res["full_segments"] = {"max_abs_dev_pp": round(m_all, 4),
                            "n_segments": len(det_all),
                            "top10": [dict(c, pos=POSITIONS[c["pos"]]) for c in det_all[:10]]}

    # 时间切分：探索 vs 验证（独立分段）
    cut = int(round(n * explore_fraction))
    Xe, Xv = X[:cut], X[cut:]
    m_e, det_e = T.segment_maxdev(Xe, min_seg, max_cp)
    m_v, det_v = T.segment_maxdev(Xv, min_seg, max_cp)
    boot = T.bootstrap_maxdev(Xv.shape[0], Xv.shape[1], min_seg, rng,
                             n_boot=n_boot, max_cp=max_cp)
    thr = float(np.percentile(boot, 95))
    p_main = (int((boot >= m_v).sum()) + 1) / (n_boot + 1)
    res["split_sample"] = {
        "explore_n": int(Xe.shape[0]), "explore_from": int(keys[0]),
        "explore_to": int(keys[cut - 1]),
        "validate_n": int(Xv.shape[0]), "validate_from": int(keys[cut]),
        "validate_to": int(keys[-1]),
        "explore_max_abs_dev_pp": round(m_e, 4),
        "validate_max_abs_dev_pp": round(m_v, 4),
        "validate_null_p95_pp": round(thr, 4),
        "p_value": round(p_main, 4),
        "primary_passed": bool(m_v > thr),
        "explore_top3": [dict(c, pos=POSITIONS[c["pos"]]) for c in det_e[:3]],
        "validate_top": (dict(det_v[0], pos=POSITIONS[det_v[0]["pos"]]) if det_v else None),
    }
    # 候选同格同向复现
    rep = []
    for c in det_e[:3]:
        j, d = c["pos"], c["digit"]
        dev_v = (float((Xv[:, j] == d).mean()) - 0.10) * 100.0
        rep.append({"pos": POSITIONS[j], "digit": d,
                    "dev_explore_pp": c["dev_pp"], "dev_validate_pp": round(dev_v, 4),
                    "same_direction": bool(np.sign(dev_v) == np.sign(c["dev_pp"])),
                    "replicated_1pp": bool(np.sign(dev_v) == np.sign(c["dev_pp"])
                                           and abs(dev_v) >= 1.0)})
    res["split_sample"]["replication"] = rep
    res["split_sample"]["n_replicated"] = int(sum(r["replicated_1pp"] for r in rep))
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="短期结构审计（只读）")
    ap.add_argument("--mode", choices=("s1", "s2", "all"), default="all")
    ap.add_argument("--min-seg", type=int, default=300)
    ap.add_argument("--max-cp", type=int, default=4)
    ap.add_argument("--min-events", type=int, default=30,
                    help="C(k) 最小事件数；低于此的 k 层统计量退化，须排除")
    ap.add_argument("--n-perm", type=int, default=1000)
    # ⛔ 默认值必须等于预注册常量（N_BOOT=500，见
    # deliverables/engineering-assurance/pl5-short-term-tv-preregistration-2026-11-07.md §3）。
    # 曾默认 300 ⇒ 默认运行得 p=0.9136，而报告记录的 p=0.9281 来自 500 ⇒
    # 任何人用默认参数都复现不出报告数字，属可复现性陷阱。
    ap.add_argument("--n-boot", type=int, default=500)
    ap.add_argument("--explore-fraction", type=float, default=0.70)
    ap.add_argument("--seed", type=int, default=20261107)
    ap.add_argument("--out", default=str(ROOT / ".tmp" / "short_term_tv_audit.json"))
    a = ap.parse_args()

    # 统一相对路径锚点：项目 logger 在 import 期按 CWD 建相对 logs/，
    # 固定到仓根以免在调用者 CWD 下留空目录。
    os.chdir(ROOT)

    import numpy as np

    # ⛔ 每个阶段各取一个**独立同种子**的生成器，绝不共享随机流。
    # 缺陷实证（2026-11-07）：共享单一 rng 时 `--mode all` 会因 S1 先消耗随机数
    # 而使 S2 的自助零分布整体移位 —— 同样 `--seed 20261107 --n-boot 500`，
    # `--mode s2` 得 p95=6.7702/p=0.9281，`--mode all` 得 p95=6.7763/p=0.9182。
    # 预注册只锁了 SEED 与 N_BOOT，没锁「此前跑过哪些分析」⇒ 协议本身不确定。
    # 各阶段独立取流后：单跑 ≡ 合跑（逐位一致），且与预注册运行 6.7702/0.9281 对齐。
    def _rng() -> np.random.Generator:
        return np.random.default_rng(a.seed)
    X, keys = _load()
    print(f"样本 {X.shape[0]} 期  {keys[0]} -> {keys[-1]}")

    out = {"params": vars(a), "n": int(X.shape[0]),
           "first": int(keys[0]), "last": int(keys[-1])}

    if a.mode in ("s1", "all"):
        print("\n=== S1 条件连长 C(k) + 块级序列依赖 ===")
        r1 = run_s1(X, _rng(), a.n_perm, a.min_events)
        out["s1"] = r1
        for k, v in r1["cond_curve"].items():
            if v.get("p_perm") is None:
                print(f"  C(k) {k:<12} 不可判（{v.get('note', '')[:40]}）")
                continue
            print(f"  C(k) {k:<12} max|C-0.5|={v['max_abs_dev']} "
                  f"null_p95={v['null_p95']} p={v['p_perm']} k*={v.get('peak_k')}")
        print(f"  ⇒ C(k) 单项 p<0.05: {r1['cond_curve_any_p_lt_0.05'] or '无'}")
        print(f"  ⇒ 块级 {r1['block_n_tests']} 检验，FDR+置换+效应量 准入 "
              f"{r1['block_n_admitted']}/{r1['block_n_tests']}")

    if a.mode in ("s2", "all"):
        print("\n=== S2 时变层 ===")
        r2 = run_s2(X, keys, _rng(), a.min_seg, a.max_cp, a.n_boot, a.explore_fraction)
        out["s2"] = r2
        print("  等价性可行性（三值口径）：")
        for k, v in r2["tost_feasibility"].items():
            print(f"    {k:<8} {v['verdict']:<22} 50格等价 {v['cells_equivalent']:<6} "
                  f"需 {v['n_required']:>6} 期 / 实际 {v['n_available']} "
                  f"({'可及' if v['feasible'] else '不可及'})")
        ss = r2["split_sample"]
        print(f"  全期分段 max|Δp|={r2['full_segments']['max_abs_dev_pp']}pp "
              f"（{r2['full_segments']['n_segments']} 段）")
        print(f"  探索 {ss['explore_n']} 期 max={ss['explore_max_abs_dev_pp']}pp | "
              f"验证 {ss['validate_n']} 期 max={ss['validate_max_abs_dev_pp']}pp "
              f"vs H0 自助 p95={ss['validate_null_p95_pp']}pp  p={ss['p_value']}")
        print(f"  主终点: {'PASS' if ss['primary_passed'] else 'FAIL（未达准入门）'}")
        print(f"  候选同格同向复现: {ss['n_replicated']}/{len(ss['replication'])}")

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n→ {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
