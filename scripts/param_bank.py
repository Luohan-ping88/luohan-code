"""模型参数库 + 情境路由（MoE 式稀疏启用）· 只读采集，不写生产状态。

客户诉求（2026-11-03，第三轮修正）：
  「应该是修复优化后的参数……必须先经过对账调整复验后再入库」
  「（不能以 i.i.d. 为由放宽验收）**必须完全移除这个 i.i.d. 约束**」

因此本模块是「经验证的专家库」，且**验收标准是相对更优，不是无明显缺陷**：
  CAPTURE  —— 训练产出的参数先进 candidate（待验证），不入专家库
  VERIFY   —— 开奖对账后，与该期**同期基线**比较：必须**严格优于基线**才晋升
  ADJUST   —— 未通过者给调整提示（rejected + adjust_hint），整改后复验
  ROUTE    —— 只从 verified 路由，按情境相似度稀疏启用 top-k

⛔ 设计约束（不再引用 i.i.d. 作为降级理由）：
   - 验收不设「结构下限」这类保底门槛，只认「相对同期基线是否更优」
   - 唯一保留的数学事实：temperature / 线性收缩是**单调保序变换**，
     对同一组概率而言不改变排序 —— 这是排序性质，与数据分布假设无关。
     若要改变选号，必须改「用哪些模型的哪些候选」（如 fusion_mode），
     而不是调温度；这条不影响验收，只用于解释「为何某些参数原语无感」。
   - 数据不足时判「无对照、待积累」，不判「通过」。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"F:\PL5")
# 脚本直跑时 sys.path[0]=scripts/，src 不可达 ⇒ 必须显式引导项目根
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MODELS = ROOT / "models"
ARCH = ROOT / "data" / "archive" / "prediction_archive.json"
OUT_DIR = ROOT / "logs" / "param_bank"
BANK = OUT_DIR / "param_bank.jsonl"
POS5 = ["wan", "qian", "bai", "shi", "ge"]

# 路由可用所需的最少 verified 专家数。低于此值只积累、不路由。
MIN_ROUTE_SAMPLES = 20
DEFAULT_TOPK = 3

# 同期基线窗口（对比「该期之前 N 期的平均命中数」）
BASELINE_WINDOW = 30
# 验收要求：相对基线的最小增益（命中数，5 位制）。>0 = 严格更优
MIN_GAIN_VS_BASELINE = 0.0
# 弃权模型上限（独立于基线的质量护栏，防止「靠退化模型碰巧命中」也算专家）
MAX_ABSTAIN_RATIO = 0.5


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _state_verdicts() -> dict:
    """从状态文件抽取「情境判定」，作为签名的可比较部分（只读）。"""
    out = {}
    sg = _load(MODELS / "signal_gate_state.json")
    if isinstance(sg, dict):
        out["signal_gate"] = str(sg.get("verdict") or "")
    hd = _load(MODELS / "horizon_drift_state.json")
    if isinstance(hd, dict):
        out["horizon_drift"] = "edge" if hd.get("edge_detected") else "no_edge"
    ib = _load(MODELS / "iid_breakout_state.json")
    if isinstance(ib, dict):
        out["iid_hold"] = bool(ib.get("iid_assumption_holds"))
    da = _load(MODELS / "direction_arbiter_state.json")
    if isinstance(da, dict):
        out["direction_ok"] = bool(da.get("ok"))
    return out


def build_signature(df=None) -> dict:
    """构造当期情境签名（签名失败不阻断，返回尽量多的可用字段）。

    df 传入时 data_fingerprint 才有真实值（否则为占位 NO_DF_PREFIX）。
    """
    sig: dict = {"generated_at": datetime.now().isoformat(timespec="seconds")}
    _t = None
    if df is not None:
        try:
            _t = int(len(df))
        except Exception:
            _t = None
    try:
        from src.core.self_learn_guidance.state_signature import build_signature as _bs

        _s = _bs(df, _t)
        sig["data_fingerprint"] = str(getattr(_s, "data_fingerprint", "") or "")
        sig["source_keys"] = sorted((getattr(_s, "sources", {}) or {}).keys())
    except Exception as e:  # 签名不可用不阻断入库
        sig["data_fingerprint"] = ""
        sig["signature_error"] = repr(e)
    try:
        from src.core.self_learn_guidance.state_signature import build_signature as _bs
        from src.core.self_learn_health.bucket_registry import resolve_bucket

        _s = _bs(df, _t)
        _b = resolve_bucket(getattr(_s, "sources", {}) or {})
        sig["bucket_id"] = str(_b.get("bucket_id", "UNCLASSIFIED"))
    except Exception:
        sig["bucket_id"] = "UNCLASSIFIED"
    sig["verdicts"] = _state_verdicts()
    return sig


def capture_params() -> dict:
    """采集当期训推参数（优先归档 param_snapshot，回退 best_hyperparams）。"""
    out: dict = {}
    hp = _load(MODELS / "best_hyperparams.json")
    if isinstance(hp, dict):
        bc = (((hp.get("best_config") or {}).get("stacking") or {}).get("base_config") or {})
        out["hyperparams"] = {
            k: bc.get(k)
            for k in ("n_estimators", "max_depth", "learning_rate", "reg_alpha",
                      "reg_lambda", "min_child_weight", "subsample",
                      "colsample_bytree", "num_leaves")
        }
        out["best_cv_score"] = hp.get("best_cv_score")
        out["hyperparams_updated_at"] = hp.get("last_updated")

    ev = _load(MODELS / "evaluation_feedback.json")
    if isinstance(ev, dict):
        out["model_weights"] = ev.get("model_weights")
        out["ensemble_method"] = ev.get("ensemble_method")
        out["feature_selection"] = ev.get("feature_selection")

    lr = _load(MODELS / "adaptive_lr_state.json")
    if isinstance(lr, dict):
        fh = [x for x in (lr.get("feedback_history") or []) if isinstance(x, dict)]

        def _ck(r):
            try:
                return int(str(r.get("cycle")))
            except Exception:
                return -1

        last = max(fh, key=_ck) if fh else None
        if last:
            out["base_lr"] = last.get("base_lr")
            out["schedule_type"] = last.get("schedule_type")
            out["train_val_gap"] = last.get("train_val_gap")

    try:
        from src.core.models.enhanced_predictor import EnhancedPL5Predictor as _P

        out["fusion_mode"] = str(getattr(_P(), "fusion_mode", "") or "")
    except Exception:
        out["fusion_mode"] = None
    return out


def load_bank() -> list[dict]:
    if not BANK.exists():
        return []
    rows = []
    for line in BANK.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def _score(a: dict, b: dict) -> int:
    """情境相似度（整数分，越大越像）。只用可比较字段，缺字段不计分。"""
    s = 0
    if a.get("bucket_id") and a.get("bucket_id") == b.get("bucket_id"):
        s += 3
    va, vb = a.get("verdicts") or {}, b.get("verdicts") or {}
    for k in ("signal_gate", "horizon_drift", "iid_hold", "direction_ok"):
        if k in va and k in vb and va[k] == vb[k]:
            s += 1
    fa, fb = str(a.get("data_fingerprint") or ""), str(b.get("data_fingerprint") or "")
    if fa and fb and fa[:8] == fb[:8]:
        s += 2  # 数据指纹前缀相同 = 底层分布接近
    return s


def route(sig: dict, k: int = DEFAULT_TOPK, min_score: int = 2) -> list[dict]:
    """按情境相似度检索 top-k **已验证**专家（稀疏启用）。未验收的一律不参与。"""
    bank = [
        r
        for r in load_bank()
        if r.get("status") == "verified" and r.get("signature") and r.get("params")
    ]
    scored = []
    for r in bank:
        sc = _score(sig, r.get("signature") or {})
        if sc >= min_score:
            scored.append((sc, r))
    scored.sort(key=lambda x: (-x[0], str(x[1].get("period"))))
    return [
        {
            "param_id": r.get("param_id"),
            "period": r.get("period"),
            "score": sc,
            "params": r.get("params"),
            "outcome": r.get("outcome"),
        }
        for sc, r in scored[:k]
    ]


def activate(sig: dict, k: int = DEFAULT_TOPK) -> dict:
    """稀疏启用：给出本次应「调用」的专家集合与参数共识（仅建议，不落地）。

    只从 verified 专家里选 —— 未经对账调整复验的参数不进候选池。
    """
    bank = load_bank()
    verified = [r for r in bank if r.get("status") == "verified"]
    with_sig = [r for r in verified if r.get("signature")]
    if len(with_sig) < MIN_ROUTE_SAMPLES:
        return {
            "active": False,
            "reason": "已验证专家不足(%d < %d)，本期只采集不路由" % (len(with_sig), MIN_ROUTE_SAMPLES),
            "bank_size": len(bank),
            "verified": len(verified),
            "with_signature": len(with_sig),
            "activation_ratio": 0.0,
        }

    picked = route(sig, k=k)
    if not picked:
        return {
            "active": False,
            "reason": "无足够相似专家(全部低于 min_score=2)",
            "bank_size": len(bank),
            "with_signature": len(with_sig),
            "activation_ratio": 0.0,
        }

    # 参数共识：数值取中位数（抗离群），类别取众数
    hp_keys = ("n_estimators", "max_depth", "learning_rate", "num_leaves")
    cons: dict = {}
    for key in hp_keys:
        vals = [
            (p["params"].get("hyperparams") or {}).get(key)
            for p in picked
            if isinstance((p["params"].get("hyperparams") or {}).get(key), (int, float))
        ]
        if vals:
            vals.sort()
            cons[key] = vals[len(vals) // 2]

    hits = [p["outcome"].get("top8_hits") for p in picked if isinstance((p.get("outcome") or {}).get("top8_hits"), int)]
    return {
        "active": True,
        "picked": picked,
        "consensus_params": cons,
        "n_active": len(picked),
        "bank_size": len(bank),
        "with_signature": len(with_sig),
        # 稀疏度：本次启用 / 库内可用，体现「不是每次都全量调用」
        "activation_ratio": round(len(picked) / max(len(with_sig), 1), 4),
        "history_top8_hits": hits,
        "history_mean_hits": round(sum(hits) / len(hits), 3) if hits else None,
        "note": "仅建议；参数是否影响结果尚无证据，第一阶段不自动落地",
    }


def capture(period=None) -> dict:
    """采集一条专家记录（签名 + 参数 + 可选结果）。"""
    arch = _load(ARCH) or {}
    per = str(period or "")
    outcome = None
    if per and isinstance(arch.get(per), dict):
        r = arch[per]
        if r.get("reconciled") and r.get("hits"):
            from_pos = ["wan", "qian", "bai", "shi", "ge"]
            outcome = {
                "top8_hits": sum(int(bool((r["hits"].get(p) or {}).get("top8"))) for p in from_pos),
                "reconciled": True,
            }
    # 数据指纹需要真实 df；读失败则退化为占位（不影响入库）
    _df = None
    try:
        import pandas as pd

        _p = ROOT / "data" / "processed" / "pl5_processed.csv"
        if _p.exists():
            _df = pd.read_csv(_p)
    except Exception:
        _df = None

    rec = {
        "param_id": "PB-" + (per or datetime.now().strftime("%Y%m%d%H%M%S")),
        "period": per or None,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "signature": build_signature(_df),
        "params": capture_params(),
        "outcome": outcome,
    }
    return rec


def _write_bank(rows) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = BANK.with_suffix(".jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(BANK)


def store(rec: dict) -> dict:
    """幂等入库：同 param_id 覆盖（保留最早 created_at），新记录 status=candidate。"""
    rows = {r.get("param_id"): r for r in load_bank() if r.get("param_id")}
    pid = rec.get("param_id")
    rec.setdefault("status", "candidate")
    if pid in rows:
        old = rows[pid]
        rec["created_at"] = old.get("created_at") or rec.get("created_at")
        # 已验收状态不被候选覆盖（避免重复入库把 verified 打回 candidate）
        if old.get("status") in ("verified", "rejected"):
            rec["status"] = old["status"]
            for k in ("verify", "verified_at", "outcome", "adjust_hint", "adjusted", "adjust_note"):
                if k in old:
                    rec[k] = old[k]
    rows[pid] = rec
    _write_bank(rows.values())
    return {"total": len(rows), "param_id": pid, "status": rec["status"]}


def _baseline_hits(period, window: int = BASELINE_WINDOW):
    """同期基线：该期**之前** window 期的平均 top8 命中数（5 位制）。

    只用 p < period 的记录 ⇒ 不引入未来信息；历史不足 10 期返回 None（判「无对照」）。
    """
    try:
        per = int(period)
    except Exception:
        return None
    arch = _load(ARCH) or {}
    rows: list[tuple[int, int]] = []
    for k, r in arch.items():
        try:
            p = int(k)
        except Exception:
            continue
        if p >= per:
            continue
        if not (isinstance(r, dict) and r.get("reconciled") and r.get("hits")):
            continue
        n = sum(int(bool((r["hits"].get(x) or {}).get("top8"))) for x in POS5)
        rows.append((p, n))
    if len(rows) < 10:
        return None
    rows.sort()
    tail = [n for _, n in rows[-window:]]
    return round(sum(tail) / len(tail), 4)


def _verify_checks(rec: dict, ar: dict) -> list[dict]:
    """对账后的验收项：**只认「是否跑赢同期基线」**，不设保底门槛。"""
    n_hit = sum(int(bool((ar["hits"].get(p) or {}).get("top8"))) for p in POS5)
    base = _baseline_hits(rec.get("period"))
    checks: list[dict] = [
        {
            "name": "baseline_available",
            "value": base,
            "threshold": "该期之前 ≥10 期已对账",
            "pass": base is not None,
        }
    ]
    delta = None if base is None else round(n_hit - base, 4)
    checks.append(
        {
            "name": "outperform_baseline",
            "value": delta,
            "threshold": "> %g（命中数差，5 位制）" % MIN_GAIN_VS_BASELINE,
            "pass": delta is not None and delta > MIN_GAIN_VS_BASELINE,
        }
    )
    # 质量护栏：防止「靠退化模型碰巧命中」也被当专家
    abst = ((ar.get("predictions") or {}).get("wan") or {}).get("abstained_models")
    if abst is not None:
        ratio = len(abst) / 6.0
        checks.append(
            {
                "name": "abstain_ratio",
                "value": round(ratio, 3),
                "threshold": "<= %.1f" % MAX_ABSTAIN_RATIO,
                "pass": ratio <= MAX_ABSTAIN_RATIO,
            }
        )
    return checks


_ADJUST_HINTS = {
    "baseline_available": "无同期基线（该期之前已对账不足 10 期），无法判定优劣；待积累后复验",
    "outperform_baseline": (
        "未跑赢同期基线（Δ≤0）：该组参数对当前数据模式无增益，"
        "需调整后再复验（换融合口径 fusion_mode / 特征子集 / 模型权重，或剔除退化模型）"
    ),
    "abstain_ratio": "弃权模型过多：先剔除弃权模型权重再训一版，然后复验",
}


def verify_pending() -> dict:
    """对**已开奖**的 candidate 做验收：PASS → verified（进专家库）；FAIL → rejected + 调整提示。

    未开奖的 candidate 保持 pending，不做任何判定（避免用未来信息验收）。
    """
    bank = load_bank()
    arch = _load(ARCH) or {}
    promoted = rejected = pending = 0
    changed = False

    for rec in bank:
        if rec.get("status") not in (None, "candidate"):
            continue
        per = str(rec.get("period") or "")
        ar = arch.get(per) if per else None
        if not isinstance(ar, dict) or not (ar.get("reconciled") and ar.get("hits")):
            pending += 1
            continue

        checks = _verify_checks(rec, ar)
        failed = [c for c in checks if not c["pass"]]
        pos = ["wan", "qian", "bai", "shi", "ge"]
        rec["outcome"] = {
            "top8_hits": sum(int(bool((ar["hits"].get(p) or {}).get("top8"))) for p in pos),
            "per_position": {p: int(bool((ar["hits"].get(p) or {}).get("top8"))) for p in pos},
        }
        rec["verify"] = {
            "checks": checks,
            "verdict": "PASS" if not failed else "FAIL",
            "failed": [c["name"] for c in failed],
        }
        rec["verified_at"] = datetime.now().isoformat(timespec="seconds")
        if failed:
            rec["status"] = "rejected"
            rec["adjust_hint"] = "；".join(_ADJUST_HINTS.get(c["name"], c["name"]) for c in failed)
            rejected += 1
        else:
            rec["status"] = "verified"
            promoted += 1
        changed = True

    if changed:
        _write_bank(bank)
    s = summarize()
    return {
        "promoted": promoted,
        "rejected": rejected,
        "pending": pending,
        "verified_total": s["verified"],
        "candidate_total": s["candidate"],
        "rejected_total": s["rejected"],
    }


def summarize() -> dict:
    bank = load_bank()
    by_status: dict[str, int] = {}
    for r in bank:
        s = r.get("status") or "candidate"
        by_status[s] = by_status.get(s, 0) + 1

    verified = [r for r in bank if r.get("status") == "verified"]
    with_sig = [r for r in verified if r.get("signature")]
    buckets: dict[str, int] = {}
    for r in with_sig:
        b = (r.get("signature") or {}).get("bucket_id", "?")
        buckets[b] = buckets.get(b, 0) + 1
    return {
        "total": len(bank),
        "candidate": by_status.get("candidate", 0),
        "verified": by_status.get("verified", 0),
        "rejected": by_status.get("rejected", 0),
        # 只有「已验证且带签名」的专家才可用于路由
        "with_signature": len(with_sig),
        "buckets": buckets,
        "route_ready": len(with_sig) >= MIN_ROUTE_SAMPLES,
        "min_route_samples": MIN_ROUTE_SAMPLES,
    }


def main():
    rec = capture()
    st = store(rec)
    v = verify_pending()
    s = summarize()
    print("[param_bank] 采集 %s（status=%s）库总量 %d" % (st["param_id"], st["status"], st["total"]))
    print("[param_bank] 验收：晋升=%d 拒绝=%d 待开奖=%d" % (v["promoted"], v["rejected"], v["pending"]))
    print("[param_bank] 分层：candidate=%d verified=%d rejected=%d"
          % (s["candidate"], s["verified"], s["rejected"]))
    print("[param_bank] 可路由=%s (需 verified+签名 ≥%d，当前 %d)"
          % (s["route_ready"], s["min_route_samples"], s["with_signature"]))
    print("[param_bank] 分桶(已验证):", s["buckets"])
    act = activate(rec["signature"] or {})
    if act.get("active"):
        print("[param_bank] 稀疏启用 %d/%d ratio=%.3f 选中=%s"
              % (act["n_active"], act["with_signature"], act["activation_ratio"],
                 [p["param_id"] for p in act["picked"]]))
    else:
        print("[param_bank] 本期不启用:", act.get("reason"))


if __name__ == "__main__":
    main()
