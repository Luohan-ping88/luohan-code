#!/usr/bin/env python3
"""学习产物观测（只读）：把学习产物的演变接入可观测中心（OC）。

客户 2026-10-20 需求（Q1/Q2 全做 + Q3 可度量收敛指标）
--------------------------------------------------------
Q1 采集范围**三类全收**：
  1. A 类学习产物（5 个，展开关键字段）—— 影响预测、需审计追溯
  2. B 类会话状态（`models/*_state.json` + `*_history.json`，只记 sha/size/mtime）
  3. 模型层（`enhanced_predictor_v10.pkl` 体积/mtime + `model_version_log.json` 版本）

Q2 用途**三层全做**：
  A. 审计追溯：谁在何时把哪个字段从什么改成什么（`artifacts[*].fields`）
  B. 变化->效果配对：每次权重变化绑定当时质量快照（`effect_pairs`），**只记录不判定**
  C. 驱动写回：另见 `src/core/observability/oc_learning_writeback.py`（本模块只产出证据）

Q3 可度量收敛指标（四项，全部有理论上界；**不由实测最大值反推**）：
  1. 单期权重变动幅度上限 `W_L1_CAP_SINGLE`（simplex L1 满量程=2，取 12.5%）
  2. 权重漂移速率上限 `W_L1_RATE_CAP`（L1 位移 / 间隔快照数）
  3. 跨期校准稳定性 `BRIER_ROLLSD_CAP`（Brier 滚动 sd；理论上界
     sd(Brier)=sqrt((sum p^2 - 0.1)/10)/5 约 0.0041，取 2 倍作告警线）
  4. sum p^2 不得单调上升（连续 `SHARPEN_STREAK_N` 期上升 => SHARPEN_DRIFT）

本模块**绝不判定"变好/变坏"**：命中率是恒等 0.80，校准方向在 <100 期不可判。
它只回答"是否稳定 / 是否漂移 / 是否有结构性变化"。

产物
----
    logs/oc_learning_artifacts.json          当期快照（供 OC collector 消费）
    logs/oc_learning_artifacts_history.jsonl 逐次快照（漂移与效果配对基线）

退出码：0 正常；3 A 类全部缺失/损坏（无法观测）。

用法
----
    venv\\Scripts\\python.exe scripts/learning_artifact_observatory.py
    ... --no-append      # 只算当期不写历史（诊断）
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SCHEMA = "oc.learning_artifacts/1.0"
OUT_PATH = os.path.join(ROOT, "logs", "oc_learning_artifacts.json")
HISTORY_PATH = os.path.join(ROOT, "logs", "oc_learning_artifacts_history.jsonl")

# 1) A 类：展开关键字段（与 commit_learning_artifacts.A_CLASS 保持一致）
A_CLASS = (
    "models/strategy_combo_weights.json",
    "models/best_hyperparams.json",
    "models/best_feature_config.json",
    "models/weight_set_recommendation.json",
    "models/data_version.json",
)
KEY_FIELDS = {
    "models/strategy_combo_weights.json": ("weights", "updated_at"),
    "models/best_hyperparams.json": ("best_cv_score", "method"),
    "models/best_feature_config.json": ("config", "last_updated"),
    "models/weight_set_recommendation.json": ("generated_at", "n_records", "periods"),
    "models/data_version.json": ("record_count", "latest_period", "data_hash"),
}

# 2) B 类：会话状态，只记 sha/size/mtime（**动态发现**，新增自动纳入）
B_CLASS_GLOBS = ("models/*_state.json", "models/*_history.json")
B_CLASS_EXCLUDE = ("observability_center_state.json",)  # 自身产出，避免自指

# 3) 模型层
MODEL_PATHS = ("models/enhanced_predictor_v10.pkl", "models/model_version_log.json")

# -- 收敛阈值（**理论上界，不由实测最大值反推**）--
W_L1_FULL_SCALE = 2.0          # simplex 两分布 L1 满量程
W_L1_CAP_SINGLE = 0.25         # 单期位移上限（满量程 12.5%）
W_L1_CAP_STREAK = 0.15         # 连续超限判定用的较松阈值
W_L1_STREAK_N = 3              # 连续 N 期 > streak 阈值 => VOLATILE
W_L1_RATE_CAP = 0.10           # 漂移速率上限（L1 位移 / 间隔快照数）
SHARPEN_STREAK_N = 5           # sum p^2 连续上升期数 => SHARPEN_DRIFT
# 跨期校准稳定性：sd(Brier)=sqrt((sum p^2-0.1)/10)/5，sum p^2~0.1042 => ~0.0041；取 2 倍作告警线
BRIER_ROLLSD_CAP = 0.008
BRIER_ROLL_WINDOW = 20
MIN_SERIES_FOR_VERDICT = 3
MIN_PERIODS_FOR_CALIBRATION_VERDICT = 100


def _p(rel: str) -> str:
    return os.path.join(ROOT, rel)


def _pick_primary_arm(grid: list[dict]) -> dict:
    """从 SPRT 网格里取**预注册主臂**那一格（O-124）。

    ⛔ 不要用"网格中位下标"：网格长度变化时中位下标会漂到别的备择假设，
       报出的 LLR 就不再是主臂的 LLR（实测 n=66 时主臂 −9.098 / 中位臂 −40.008）。

    口径真源 = ``prediction_quality_audit.PRIMARY_ARM_INDEX``；先按 μ1 值匹配
    （网格被外部改写顺序时仍成立），匹配不到再退回下标，最后退回首格。
    """
    if not grid:
        return {}
    try:
        import prediction_quality_audit as PQ  # 局部导入：本模块可能被包外调用
        idx = int(PQ.PRIMARY_ARM_INDEX)
        mu1 = PQ.SPRT_H1_GRID[idx]
    except (ImportError, AttributeError, IndexError, TypeError, ValueError):
        return grid[0]
    for cell in grid:
        try:
            if abs(float(cell.get("mu1")) - float(mu1)) < 1e-12:
                return cell
        except (TypeError, ValueError):
            continue
    return grid[idx] if 0 <= idx < len(grid) else grid[0]


def _sha_file(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:
        return None


def _load_json(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), None
    except FileNotFoundError:
        return None, "missing"
    except json.JSONDecodeError as exc:
        return None, f"parse_error:{exc}"
    except OSError as exc:
        return None, f"io_error:{exc}"


def _stat(path: str) -> dict:
    try:
        st = os.stat(path)
        return {
            "size_bytes": st.st_size,
            "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        }
    except OSError:
        return {}


def _summarize_fields(rel: str, obj) -> dict:
    out = {}
    if not isinstance(obj, dict):
        return out
    for f in KEY_FIELDS.get(rel, ()):
        v = obj.get(f)
        if isinstance(v, dict):
            try:
                items = [(k, float(x)) for k, x in v.items() if isinstance(x, (int, float))]
            except (TypeError, ValueError):
                items = []
            top = sorted(items, key=lambda kv: -kv[1])[:3]
            out[f] = {
                "keys": sorted(v.keys()),
                "n_keys": len(v),
                "sum": round(sum(x for _, x in items), 6) if items else None,
                "top3": [{"k": k, "v": round(x, 5)} for k, x in top],
            }
        elif isinstance(v, (str, int, float)) or v is None:
            out[f] = v
        else:
            out[f] = str(v)[:120]
    return out


def _l1(a: dict, b: dict) -> float | None:
    if not isinstance(a, dict) or not isinstance(b, dict) or not a or not b:
        return None
    keys = set(a) | set(b)
    try:
        return round(sum(abs(float(a.get(k, 0.0)) - float(b.get(k, 0.0))) for k in keys), 6)
    except (TypeError, ValueError):
        return None


def snapshot_artifacts() -> tuple[dict, dict, list[str]]:
    """三类全收。返回 (a_class, inventory, missing)。"""
    a_arts: dict[str, dict] = {}
    missing: list[str] = []
    for rel in A_CLASS:
        full = _p(rel)
        key = os.path.basename(rel).replace(".json", "")
        rec: dict = {"path": rel, "class": "A", "exists": os.path.isfile(full)}
        if not rec["exists"]:
            rec.update(valid_json=False, error="missing")
            missing.append(rel)
            a_arts[key] = rec
            continue
        rec.update(_stat(full))
        rec["sha16"] = _sha_file(full)
        obj, err = _load_json(full)
        if obj is None:
            rec.update(valid_json=False, error=err)
            missing.append(rel)
        else:
            rec.update(valid_json=True, fields=_summarize_fields(rel, obj))
            if key == "strategy_combo_weights":
                rec["weights"] = (obj or {}).get("weights") or {}
        a_arts[key] = rec

    b_arts: dict[str, dict] = {}
    for pat in B_CLASS_GLOBS:
        for full in sorted(glob.glob(_p(pat))):
            name = os.path.basename(full)
            if name in B_CLASS_EXCLUDE:
                continue
            rec = {"path": os.path.relpath(full, ROOT).replace("\\", "/"), "class": "B"}
            rec.update(_stat(full))
            rec["sha16"] = _sha_file(full)
            b_arts[name.replace(".json", "")] = rec

    m_arts: dict[str, dict] = {}
    for rel in MODEL_PATHS:
        full = _p(rel)
        key = os.path.basename(rel).replace(".json", "").replace(".pkl", "")
        rec = {"path": rel, "class": "M", "exists": os.path.isfile(full)}
        if rec["exists"]:
            rec.update(_stat(full))
            rec["sha16"] = _sha_file(full)
            if rel.endswith(".pkl"):
                rec["note"] = "二进制模型包：只记体积/mtime/sha，不解析内容"
        else:
            missing.append(rel)
        m_arts[key] = rec

    inventory = {
        "n_a": len(a_arts),
        "n_b": len(b_arts),
        "n_m": len(m_arts),
        "a_valid": sum(1 for v in a_arts.values() if v.get("valid_json")),
        "b_present": sum(1 for v in b_arts.values() if v.get("sha16")),
        "m_present": sum(1 for v in m_arts.values() if v.get("exists")),
        "a": a_arts,
        "b": b_arts,
        "m": m_arts,
    }
    return a_arts, inventory, missing


def quality_snapshot() -> dict:
    """质量快照（复用 prediction_quality_audit，同源口径）。"""
    try:
        import prediction_quality_audit as PQ
    except Exception as exc:  # 边界统一捕获
        return {"available": False, "error": f"import_error:{exc}"}
    try:
        samples = PQ.build_samples(PQ.load_archive())
        if not samples:
            return {"available": False, "error": "no_samples"}
        cal = PQ.audit_calibration(samples)
        seq = PQ.audit_sequential(samples)
        if not cal.get("n_period"):
            return {"available": False, "error": "no_fused_probs"}
        dec = cal["decomposition"]
        grid = seq.get("grid") or [{}]
        # ⛔ O-124：这里曾用 grid[len(grid) // 2]（0.110 次级臂）取 LLR，于是任务22 在
        # 周期日志里打的是 −40.008，而哨兵主臂（0.105）同轮是 −9.098 —— 同一个指标
        # 两个口径。按 μ1 匹配主臂；网格被外部改写/长度变化时回退到真源下标。
        g = _pick_primary_arm(grid)
        bf = (seq.get("bayes_factor_10") or {}).get("0.02")
        return {
            "available": True,
            "n_period": cal["n_period"],
            "brier": round(cal["period_level"]["brier"]["mean"], 6),
            "brier_delta_vs_uniform": round(dec["total_delta"], 6),
            "sharpen_term": round(dec["sharpen_term"], 6),
            "info_term": round(dec["info_term"] or 0.0, 6),
            "sum_p2": round(dec["sum_p2_mean"], 6),
            "ece": round(cal["ece"]["mean"], 6),
            "p_actual_mean": round(cal["period_level"]["p_actual"]["mean"], 6),
            "sprt_llr": round(g.get("llr_final") or 0.0, 3) if g else None,
            "sprt_verdict": g.get("verdict") if g else None,
            "bf01": round(1.0 / bf, 2) if bf else None,
            "calibration_verdict": (
                "INSUFFICIENT_PERIODS"
                if cal["n_period"] < MIN_PERIODS_FOR_CALIBRATION_VERDICT
                else cal["verdict"]
            ),
            "min_periods_for_calibration_verdict": MIN_PERIODS_FOR_CALIBRATION_VERDICT,
            "watching_positions": seq.get("still_observing_positions") or [],
        }
    except Exception as exc:  # 观测失败绝不能打断主链
        return {"available": False, "error": f"{type(exc).__name__}:{exc}"}


def load_history(limit: int = 500) -> list[dict]:
    if not os.path.isfile(HISTORY_PATH):
        return []
    rows: list[dict] = []
    try:
        with open(HISTORY_PATH, encoding="utf-8", errors="ignore") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    o = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if isinstance(o, dict):
                    rows.append(o)
    except OSError:
        return []
    return rows[-limit:]


def _rollsd(vals: list[float], window: int = BRIER_ROLL_WINDOW) -> float | None:
    tail = [v for v in vals[-window:] if isinstance(v, (int, float))]
    n = len(tail)
    if n < 3:
        return None
    mean = sum(tail) / n
    var = sum((x - mean) ** 2 for x in tail) / (n - 1)
    return round(var ** 0.5, 6)


def convergence(history: list[dict], cur_weights: dict, cur_sum_p2: float | None) -> dict:
    """四项可度量收敛指标（**只判稳定/漂移，不判好坏**）。"""
    series = [h for h in history if isinstance(h.get("weights"), dict)]
    n_series = len(series) + (1 if cur_weights else 0)
    res: dict = {
        "n_series": n_series,
        "min_series_for_verdict": MIN_SERIES_FOR_VERDICT,
        "thresholds": {
            "w_l1_cap_single": W_L1_CAP_SINGLE,
            "w_l1_cap_streak": W_L1_CAP_STREAK,
            "w_l1_streak_n": W_L1_STREAK_N,
            "w_l1_rate_cap": W_L1_RATE_CAP,
            "brier_rollsd_cap": BRIER_ROLLSD_CAP,
            "brier_roll_window": BRIER_ROLL_WINDOW,
            "sharpen_streak_n": SHARPEN_STREAK_N,
            "note": "理论上界（simplex L1 满量程=2；sd(Brier)=sqrt((sum p^2-0.1)/10)/5），不由实测反推",
        },
        "indicators": {},
        "signals": [],
    }
    if n_series < MIN_SERIES_FOR_VERDICT:
        res["verdict"] = "INSUFFICIENT_SERIES"
        res["note"] = f"快照数 {n_series} < {MIN_SERIES_FOR_VERDICT}，仅积累不判定"
        return res

    seq = [h.get("weights") for h in series] + ([cur_weights] if cur_weights else [])
    deltas: list[float] = []
    for i in range(1, len(seq)):
        d = _l1(seq[i - 1], seq[i])
        if d is not None:
            deltas.append(d)

    # 指标 1 单期位移 + 指标 2 漂移速率
    if deltas:
        last = deltas[-1]
        res["indicators"]["w_l1_delta_last"] = last
        streak = 0
        for d in reversed(deltas):
            if d > W_L1_CAP_STREAK:
                streak += 1
            else:
                break
        res["indicators"]["w_l1_streak_over_cap"] = streak
        if last > W_L1_CAP_SINGLE:
            res["signals"].append(f"W_L1_SINGLE_EXCEEDED({last:.3f}>{W_L1_CAP_SINGLE})")
        if streak >= W_L1_STREAK_N:
            res["signals"].append(f"W_L1_VOLATILE({streak} 期>{W_L1_CAP_STREAK})")
        res["indicators"]["w_l1_rate_per_snapshot"] = round(last, 6)
        if last > W_L1_RATE_CAP:
            res["signals"].append(f"W_L1_RATE_EXCEEDED({last:.3f}>{W_L1_RATE_CAP})")

    prev = series[-1].get("weights") if series else None
    if prev and cur_weights:
        churn = sorted(set(prev) ^ set(cur_weights))
        res["indicators"]["keys_churn_last"] = churn
        if churn:
            res["signals"].append(f"STRUCTURAL_CHANGE(keys={churn})")

    # 指标 4 sum p^2 单调性
    p2 = [h.get("sum_p2") for h in history if isinstance(h.get("sum_p2"), (int, float))]
    if cur_sum_p2 is not None:
        p2.append(cur_sum_p2)
    rise = 0
    for i in range(len(p2) - 1, 0, -1):
        if p2[i] > p2[i - 1]:
            rise += 1
        else:
            break
    res["indicators"]["sum_p2_streak_rising"] = rise
    if p2:
        res["indicators"]["sum_p2_last"] = round(float(p2[-1]), 6)
    if rise >= SHARPEN_STREAK_N:
        res["signals"].append(f"SHARPEN_DRIFT(sum p^2 连续 {rise} 期上升)")

    # 指标 3 跨期校准稳定性（Brier 滚动 sd）
    briers = [h.get("brier") for h in history if isinstance(h.get("brier"), (int, float))]
    rsd = _rollsd(briers)
    res["indicators"]["brier_rollsd"] = rsd
    if rsd is not None and rsd > BRIER_ROLLSD_CAP:
        res["signals"].append(
            f"CALIBRATION_UNSTABLE(Brier 滚动 sd {rsd:.5f}>{BRIER_ROLLSD_CAP})"
        )

    pairs = []
    for h in series[-10:]:
        pairs.append(
            {
                "ts": h.get("ts"),
                "period": h.get("period"),
                "n_period": h.get("n_period"),
                "brier": h.get("brier"),
                "sum_p2": h.get("sum_p2"),
                "weights_n_keys": len(h.get("weights") or {}),
            }
        )
    res["effect_pairs"] = pairs
    res["effect_pairs_note"] = (
        "仅供归因：绑定变化当时的质量快照。"
        f"n_period<{MIN_PERIODS_FOR_CALIBRATION_VERDICT} 时**不得**据此判定优劣。"
    )

    if res["signals"]:
        res["verdict"] = "DRIFTING"
    elif deltas and deltas[-1] <= W_L1_CAP_STREAK:
        res["verdict"] = "STABLE"
    else:
        res["verdict"] = "OBSERVING"
    res["note"] = (
        "只判过程稳定性；质量好坏需 >=" + str(MIN_PERIODS_FOR_CALIBRATION_VERDICT) + " 期"
    )
    return res


def run(append: bool = True) -> tuple[dict, int]:
    a_arts, inventory, missing = snapshot_artifacts()
    valid = [v for v in a_arts.values() if v.get("valid_json")]
    if not valid:
        return {"schema": SCHEMA, "error": "all_a_class_missing_or_invalid", "missing": missing}, 3

    q = quality_snapshot()
    cur_w = (a_arts.get("strategy_combo_weights") or {}).get("weights") or {}
    conv = convergence(load_history(), cur_w, q.get("sum_p2") if q.get("available") else None)

    period = None
    dv = (a_arts.get("data_version") or {}).get("fields") or {}
    if isinstance(dv, dict):
        period = dv.get("latest_period")

    result = {
        "schema": SCHEMA,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "period": period,
        "n_artifacts": inventory["n_a"] + inventory["n_b"] + inventory["n_m"],
        "n_valid": len(valid),
        "inventory_summary": {
            k: inventory[k]
            for k in ("n_a", "n_b", "n_m", "a_valid", "b_present", "m_present")
        },
        "artifacts": a_arts,
        "inventory": inventory,
        "quality_snapshot": q,
        "convergence": conv,
        "sources_missing": missing,
    }

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    if append and cur_w:
        row = {
            "ts": result["generated_at"],
            "period": period,
            "weights": cur_w,
            "sum_p2": q.get("sum_p2") if q.get("available") else None,
            "brier": q.get("brier") if q.get("available") else None,
            "n_period": q.get("n_period") if q.get("available") else None,
            "shas": {k: v.get("sha16") for k, v in a_arts.items() if v.get("sha16")},
        }
        try:
            with open(HISTORY_PATH, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            print(f"[LAO] 历史轨迹写入失败(非致命): {exc}", file=sys.stderr)

    return result, 0


def main(argv=None):
    global OUT_PATH
    ap = argparse.ArgumentParser(description="学习产物观测（只读，供 OC 消费）")
    ap.add_argument("--json-out", default=OUT_PATH)
    ap.add_argument("--no-append", action="store_true", help="不写历史轨迹（诊断用）")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    OUT_PATH = args.json_out

    res, rc = run(append=not args.no_append)
    if rc != 0:
        print(
            f"[LAO] 无可观测产物：{res.get('error')}（missing={res.get('missing')}）",
            file=sys.stderr,
        )
        return rc

    if not args.quiet:
        conv = res["convergence"]
        q = res["quality_snapshot"]
        inv = res["inventory_summary"]
        print(
            f"[LAO] 采集 A={inv['n_a']}(有效 {inv['a_valid']}) B={inv['n_b']} "
            f"M={inv['n_m']}  period={res['period']}"
        )
        print(
            f"      收敛 {conv['verdict']}  n_series={conv['n_series']}  "
            f"指标={conv.get('indicators')}"
        )
        for s in conv["signals"]:
            print(f"      [!] {s}")
        if q.get("available"):
            print(
                f"      质量 n_period={q['n_period']} Brier={q['brier']} sum_p2={q['sum_p2']} "
                f"SPRT={q['sprt_verdict']}(LLR {q['sprt_llr']}) 校准={q['calibration_verdict']}"
            )
        if res["sources_missing"]:
            print(f"      缺失/损坏: {res['sources_missing']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
