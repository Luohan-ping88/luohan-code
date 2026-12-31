"""方向 E（B21 延续）：前向登记—观测闭环 + 任意时有效证据累积器（云端副本实跑打分）。

本轮与 12-30 的差别：
  1. 打分对象是**云端副本日循环脚本**在 2026-12-31 夜间真实产出的
     ``prediction_2026349.json``（无人工干预、无回看），而不是研究脚本的合成预测；
  2. 上游数据源 ``data.17500.cn`` 本轮返回 **HTTP 429**（限流/封禁），
     2026349/2026350 两期真实开奖只能来自仓库内研究数据集（12-30 轮已落盘），
     本脚本把这一事实写进 ``upstream_status``，不伪造已采集；
  3. 证据累积器按 ``Σ ln(10·q_actual)`` 逐观测累加，``E_t = exp(Σ)`` 在「模型 = 均匀」
     零假设下是**非负鞅**（每个观测的条件期望 = 1），故任意时点 ``P(sup E ≥ 1/α) ≤ α``
     （Ville），阈值 ``1/0.05 = 20``，``ln 20 = 2.9957``。

运行：``python w5_forward_registry.py --prediction <path> --based-on 2026348``
"""

from __future__ import annotations

import argparse
import json
import math
import urllib.error
import urllib.request
from pathlib import Path

import eve_common as C

PRIOR_REGISTRY = Path(__file__).resolve().parents[2] / "radical_eve_20261230" / "results" / "forward_registry.json"
UPSTREAM = "https://data.17500.cn/pl5_asc.txt"


def probe_upstream(timeout: float = 20.0) -> dict:
    req = urllib.request.Request(UPSTREAM, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            tail = body.decode("utf-8", "ignore").strip().splitlines()[-1:] or [""]
            return {"status": int(resp.status), "bytes": len(body), "last_line": tail[0][:120]}
    except urllib.error.HTTPError as exc:
        return {"status": int(exc.code), "bytes": 0, "error": f"HTTPError {exc.code}"}
    except Exception as exc:  # 网络边界：仅记录，不阻断
        return {"status": None, "bytes": 0, "error": f"{type(exc).__name__}: {exc}"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prediction", required=True)
    ap.add_argument("--based-on", default="2026348")
    args = ap.parse_args()

    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20261231.md（B21 延续）"}
    payload["upstream_status"] = probe_upstream()

    # 期号 → 真实数字
    idx = {p: i for i, p in enumerate(data.period)}
    pred_path = Path(args.prediction)
    pred = json.loads(pred_path.read_text(encoding="utf-8"))
    target = str(pred["period"])
    payload["prediction_file"] = str(pred_path)

    entries = []
    cum = 0.0
    top8_hits = 0
    for pos in C.POSITIONS:
        item = pred["predictions"][pos]
        order = list(item["top_k"])
        probs = list(item["probabilities"])
        actual = int(data.digits[idx[target], C.POSITIONS.index(pos)])
        q = float(probs[order.index(actual)]) if actual in order else 0.0
        contrib = math.log(10.0 * q) if q > 0 else float("-inf")
        cum += contrib if math.isfinite(contrib) else 0.0
        top8_hits += int(actual in order[:8])
        entries.append({
            "period": target,
            "position": pos,
            "based_on": args.based_on,
            "actual": actual,
            "in_top8": actual in order[:8],
            "q_actual": q,
            "log10q": math.log10(q) if q > 0 else None,
            "contrib_ln10q": contrib if math.isfinite(contrib) else None,
            "cum_ln": cum,
        })
    payload["new_entries"] = entries
    payload["target_period"] = target
    payload["actual_digits"] = [int(x) for x in data.digits[idx[target]]]
    payload["top8_hits"] = top8_hits

    # 承接 12-30 轮的累积证据
    prior_cum = 0.0
    prior_n = 0
    if PRIOR_REGISTRY.exists():
        prior = json.loads(PRIOR_REGISTRY.read_text(encoding="utf-8"))
        for e in prior.get("entries", []):
            q = e.get("q_actual")
            if q:
                prior_cum += math.log(10.0 * q)
                prior_n += 1
        payload["prior"] = {"path": str(PRIOR_REGISTRY), "entries": prior_n, "cum_ln": prior_cum}

    total_cum = prior_cum + cum
    payload["evidence"] = {
        "cum_ln": total_cum,
        "e_value": math.exp(total_cum),
        "ville_threshold_e": 20.0,
        "ville_threshold_ln": math.log(20.0),
        "reject_uniform_at_any_time": bool(total_cum >= math.log(20.0)),
        "n_observations": prior_n + len(entries),
    }

    payload["verdicts"] = {
        "E-v1_no_anytime_evidence_against_uniform": bool(total_cum < math.log(20.0)),
        "E-v2_prediction_from_pipeline_no_lookahead": bool(int(args.based_on) < int(target)),
        "E-v3_upstream_available": bool(payload["upstream_status"].get("status") == 200),
    }
    pool = C.write_json("forward_registry_eve_20261231.json", payload)

    # 合并成新登记表（保留旧条目，追加本轮）
    merged = {
        "schema": "pl5_forward_registry_v2",
        "created": "2026-12-31",
        "fields": ["period", "position", "actual", "q_actual", "contrib_ln10q", "cum_ln", "source"],
        "entries": [],
        "cum_ln": total_cum,
        "e_value": math.exp(total_cum),
        "note": "贡献 = ln(10·q_actual)；均匀零假设下逐观测条件期望为 1 ⇒ 非负鞅，Ville 任意时有效",
    }
    if PRIOR_REGISTRY.exists():
        prior = json.loads(PRIOR_REGISTRY.read_text(encoding="utf-8"))
        for e in prior.get("entries", []):
            q = e.get("q_actual")
            merged["entries"].append({
                "period": e.get("period"), "position": e.get("position"),
                "actual": e.get("actual"), "q_actual": q,
                "contrib_ln10q": math.log(10.0 * q) if q else None,
                "source": "2026-12-30 研究脚本",
            })
    for e in entries:
        merged["entries"].append({
            "period": e["period"], "position": e["position"], "actual": e["actual"],
            "q_actual": e["q_actual"], "contrib_ln10q": e["contrib_ln10q"],
            "cum_ln": e["cum_ln"], "source": "2026-12-31 云端副本日循环 prediction_%s.json" % target,
        })
    reg = C.write_json("forward_registry.json", merged)
    print(f"[w5] {pool}\n[w5] {reg}")
    print(f"[w5] upstream={payload['upstream_status']} target={target} top8={top8_hits}/5 "
          f"cum_ln={total_cum:+.4f} e={math.exp(total_cum):.3f}")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
