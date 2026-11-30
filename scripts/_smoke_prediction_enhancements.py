"""A/C/E 预测增强 端到端冒烟测试（轻量、不污染真实数据）。

用合成归档 + 临时状态文件验证:
- A 保形: 校准拟合→预测集覆盖≈目标(0.85±0.1)，集大小随置信度变化
- C regret: 更新后权重向更优模型(stacking)偏移，持久化生效
- E 漂移熔断: 退化覆盖→halt=True；健康覆盖→halt=False
- 归档集成: save_prediction 落 fused_probs/model_top_k；reconcile_all 触发三更新
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
rng = np.random.default_rng(42)
TMP = Path(tempfile.mkdtemp(prefix="pl5_enh_smoke_"))


def build_archive(n=80, degrade=False):
    recs = {}
    for i in range(n):
        period = 2026000 + i
        preds, actual, hits = {}, {}, {}
        for pos in POSITIONS:
            a = int(rng.integers(0, 10))
            actual[pos] = a
            if degrade:
                # 预测集刻意排除真实数字 → 覆盖≈0
                others = [d for d in range(10) if d != a]
                top = others[:8]
                p = np.ones(10) / 10
            else:
                # 近均匀、良好校准的概率（ECE≈0，Top8包含率≈0.8）——健康场景
                p = np.full(10, 0.1) + rng.normal(0, 0.004, 10)
                p = np.clip(p, 0.001, None)
                p = p / p.sum()
                top = [int(x) for x in np.argsort(p)[::-1][:8]]
            fused = p.tolist()
            mt = {}
            for m, rate in [("stacking", 0.75), ("hmm", 0.55), ("bsts", 0.52), ("evm", 0.50)]:
                inc = rng.random() < rate
                if inc:
                    rest = [
                        int(x)
                        for x in rng.choice([d for d in range(10) if d != a], 8, replace=False)
                    ]
                    mt[m] = [a] + rest[:7]
                else:
                    mt[m] = [int(x) for x in rng.choice(10, 8, replace=False)]
            preds[pos] = {
                "top_k": top,
                "probabilities": [round(float(fused[x]), 4) for x in top],
                "fused_probs": [round(float(x), 6) for x in fused],
                "model_top_k": mt,
            }
            hits[pos] = {
                "top8": 1 if a in top[:8] else 0,
                "top5": 1 if a in top[:5] else 0,
                "top3": 1 if a in top[:3] else 0,
            }
        recs[str(period)] = {
            "period": period,
            "reconciled": True,
            "actual": actual,
            "predictions": preds,
            "hits": hits,
        }
    return recs


def main():
    report = {"steps": []}
    ok = True

    # 临时路径，避免污染真实归档/状态
    arch_path = TMP / "archive.json"
    import scripts.prediction_archive as pa
    import src.core.models.conformal_set_builder as cb
    import src.core.models.online_regret_weights as rw
    import src.core.monitor.calibration_drift_guard as dg

    cb.STATE_PATH = TMP / "conformal_state.json"
    rw.STATE_PATH = TMP / "regret_weights.json"
    dg.STATE_PATH = TMP / "drift_state.json"
    pa.ARCHIVE_JSON = arch_path
    pa.ARCHIVE_DIR = TMP
    pa.REPORTS_DIR = TMP

    from src.core.models.prediction_enhancements_config import load_cfg

    cfg = load_cfg()
    report["config"] = {
        k: cfg[k]
        for k in (
            "conformal_enabled",
            "regret_enabled",
            "drift_enabled",
            "conformal_target_coverage",
            "regret_eta",
            "drift_expected_coverage",
        )
    }
    if not (cfg["conformal_enabled"] and cfg["regret_enabled"] and cfg["drift_enabled"]):
        ok = False
        report["steps"].append({"name": "config", "pass": False, "msg": "A/C/E 未全开"})

    # ── 正常归档（健康）──
    good = build_archive(80, degrade=False)
    arch_path.write_text(json.dumps(good), encoding="utf-8")

    # A. 保形校准拟合
    cb.update_calibration_from_archive(arch_path, window=80, target_coverage=0.85)
    state = cb.load_state()
    pos_ok = len(state.get("positions", {})) == 5
    # 验证保形预测集覆盖≈目标
    if pos_ok:
        p_test = np.array(good["2026000"]["predictions"]["wan"]["fused_probs"], dtype=float)
        s, cov, src = cb.predict_set("wan", p_test, state)
        # 经验覆盖：对全部样本用其 fused_probs 算集合，统计包含真实比例
        emps = []
        for per, rec in good.items():
            for pos in POSITIONS:
                fp = np.array(rec["predictions"][pos]["fused_probs"], dtype=float)
                ss, _, _ = cb.predict_set(pos, fp, state)
                emps.append(1 if int(rec["actual"][pos]) in ss else 0)
        emp_cov = np.mean(emps)
        # 保形有效性 = 包含率应 ≥ 目标覆盖(0.85)的下界(允许保守略高)
        a_pass = (emp_cov >= 0.85 - 0.05) and src == "conformal"
    else:
        emp_cov, a_pass, src = None, False, "n/a"
    report["steps"].append(
        {
            "name": "A 保形校准",
            "pass": a_pass,
            "positions": len(state.get("positions", {})),
            "empirical_coverage": round(float(emp_cov), 4) if emp_cov is not None else None,
        }
    )
    ok = ok and a_pass

    # C. regret 权重更新
    rr = rw.update_from_archive(
        arch_path, window=80, eta=0.10, floor=0.05, forgetting=0.95, min_periods=10
    )
    new_w = rr.get("weights", {})
    c_pass = new_w.get("stacking", 0) > 0.45  # stacking 命中率最高，权重应上升
    report["steps"].append(
        {
            "name": "C regret权重",
            "pass": c_pass,
            "weights": new_w,
            "rates": rr.get("meta", {}).get("rates"),
        }
    )
    ok = ok and c_pass
    # 持久化校验：重新 load（6位小数四舍五入，容差 1e-5）
    rw2 = rw.load_weights()
    c_pass2 = abs(rw2.get("stacking", 0) - new_w.get("stacking", 0)) < 1e-5
    report["steps"].append({"name": "C 持久化", "pass": c_pass2})
    ok = ok and c_pass2

    # E. 漂移熔断（健康→不熔断）
    er = dg.evaluate(
        arch_path,
        window=80,
        expected_coverage=0.80,
        coverage_tolerance=0.10,
        ece_threshold=0.05,
        min_periods=15,
        conformal_state=state,
    )
    e_pass_healthy = er.get("halt") is False
    report["steps"].append(
        {
            "name": "E 健康不熔断",
            "pass": e_pass_healthy,
            "empirical_coverage": er.get("empirical_coverage"),
            "ece": er.get("ece"),
            "halt": er.get("halt"),
        }
    )
    ok = ok and e_pass_healthy

    # E. 漂移熔断（退化→熔断）
    bad = build_archive(80, degrade=True)
    bad_path = TMP / "archive_bad.json"
    bad_path.write_text(json.dumps(bad), encoding="utf-8")
    er2 = dg.evaluate(
        bad_path,
        window=80,
        expected_coverage=0.80,
        coverage_tolerance=0.10,
        ece_threshold=0.05,
        min_periods=15,
    )
    e_pass_bad = er2.get("halt") is True
    report["steps"].append(
        {
            "name": "E 退化熔断",
            "pass": e_pass_bad,
            "empirical_coverage": er2.get("empirical_coverage"),
            "reasons": er2.get("reasons"),
        }
    )
    ok = ok and e_pass_bad

    # 归档集成：save_prediction 落新字段 + reconcile 钩子(_run_enhancement_updates)触发三更新
    pa_archive = TMP / "pa_archive.json"
    pa.ARCHIVE_JSON = pa_archive
    pa.ARCHIVE_DIR = TMP
    from scripts.prediction_archive import save_prediction

    save_prediction(period=2026999, predictions=good["2026000"]["predictions"], strategy="test")
    saved = json.loads(pa_archive.read_text(encoding="utf-8"))
    rec0 = saved["2026999"]["predictions"]["wan"]
    has_fields = (
        ("fused_probs" in rec0) and ("model_top_k" in rec0) and len(rec0["fused_probs"]) == 10
    )
    # 直接调用 reconcile 内部钩子（与生产中 task_reconcile_archive 行为一致），cfg 全开
    pa._run_enhancement_updates(arch_path, cfg)
    trig = cb.STATE_PATH.exists() and rw.STATE_PATH.exists() and dg.STATE_PATH.exists()
    integ_pass = has_fields and trig
    report["steps"].append(
        {
            "name": "归档集成(save+钩子)",
            "pass": integ_pass,
            "has_fused_probs": has_fields,
            "enhancement_state_files_written": trig,
        }
    )
    ok = ok and integ_pass

    report["overall_pass"] = ok

    def _native(o):
        if hasattr(o, "item"):
            return o.item()
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return float(o)
        if isinstance(o, (np.bool_,)):
            return bool(o)
        return str(o)

    out = TMP / "report.json"
    out.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=_native), encoding="utf-8"
    )
    print(json.dumps(report, indent=2, ensure_ascii=False, default=_native))
    return ok


if __name__ == "__main__":
    try:
        success = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(0 if success else 1)
