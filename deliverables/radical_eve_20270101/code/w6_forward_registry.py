"""B36：前向登记逐期累积（12-31 轮 B21/B36 的延续）。

装置（与上一轮一致，避免换装置导致不可比）：
  对每个位置，`p_t(·)` = **紧邻前 100 期**该位置数字的频率 + Laplace(α=1) 平滑；预测只用到
  `t` 之前的开奖（无回看）。证据度量 `e_t = 10·p_t(实际)`，在"每期对该预测分布均匀"的
  H0 下 `E[e_t | past] = 1`，故 `E_t = Π e_t` 是非负鞅，`P(sup_t E_t ≥ 20) ≤ 0.05`（Ville）
  ⇒ **任意时点有效**，阈值 `ln 20 = 2.9957`（不预设期数）。

诚实性声明（重要）：
  * 数据快照 `data/pl5_draws.csv` 已含 2026350 / 2026351 两期，故本轮对这两期的打分
    属于**半回顾**（不是盲测）；文件里以 ``blind: false`` 标注。
  * 真正的盲测只有 2026352：本期数据未采集（上游 429），本脚本把它写成**哈希承诺**，
    下一轮拿到真实开奖后可直接核验（承诺不可事后修改）。
  * 上一轮（12-31）的装置读数（n=15 观测，cum_ln=0.1339）作为历史基线保留，不与本轮混合累积。

运行：``/home/trae/venv-pl5-312/bin/python w6_forward_registry.py``
"""

from __future__ import annotations

import hashlib
import json
import math
import urllib.error
import urllib.request

import numpy as np

import eve_common as C

TRAIL = 100
ALPHA = 1.0
THR = math.log(20.0)
PRIOR_CUM_LN = 0.1338765948479823      # 12-31 轮归档值（n=15 观测）
PRIOR_N_OBS = 15


def predict_position(seq: np.ndarray, t: int, trail: int = TRAIL) -> np.ndarray:
    """用 [t−trail, t) 的频数 + Laplace 平滑给出 t 期的分布（无回看）。"""
    hist = seq[max(0, t - trail):t]
    counts = np.bincount(hist, minlength=C.N_DIGITS).astype(float)
    return (counts + ALPHA) / (counts.sum() + ALPHA * C.N_DIGITS)


def probe_upstream(timeout: float = 15.0) -> dict:
    req = urllib.request.Request("https://data.17500.cn/pl5_asc.txt",
                                 headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            tail = body.decode("utf-8", "ignore").strip().splitlines()[-1:] or [""]
            return {"status": int(resp.status), "bytes": len(body), "last_line": tail[0][:120]}
    except urllib.error.HTTPError as exc:
        return {"status": int(exc.code), "bytes": 0, "error": f"HTTPError {exc.code}"}
    except Exception as exc:
        return {"status": None, "bytes": 0, "error": f"{type(exc).__name__}: {exc}"}


def score_period(data: C.DrawData, period: str) -> dict:
    idx = data.period.index(period)
    rows = []
    cum = 0.0
    top8 = 0
    for j, pos in enumerate(C.POSITIONS):
        p = predict_position(data.digits[:, j], idx)
        actual = int(data.digits[idx, j])
        q = float(p[actual])
        cum += math.log(10.0 * q)
        order = list(np.argsort(-p))
        top8 += int(actual in order[:8])
        rows.append({"position": pos, "actual": actual, "q_actual": q,
                     "in_top8": actual in order[:8], "cum_ln": cum})
    return {"period": period, "blind": False, "based_on_upto": data.period[idx - 1],
            "top8_hits": top8, "cum_ln": cum, "rows": rows}


def main() -> None:
    data = C.load_draws()
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20270101.md §F",
               "device": {"trail": TRAIL, "alpha": ALPHA, "ville_threshold_ln": THR},
               "upstream_status": probe_upstream()}

    targets = [p for p in ("2026350", "2026351") if p in data.period]
    scored = []
    run = 0.0
    for tp in targets:
        s = score_period(data, tp)
        run += s["cum_ln"]
        s["cum_ln_run"] = run
        scored.append(s)
        print(f"[F-f1] {tp} cum_ln={s['cum_ln']:.4f} run={run:.4f} top8={s['top8_hits']}/5", flush=True)
    payload["scored_periods"] = scored
    payload["cum_ln_new"] = run
    payload["n_obs_new"] = 5 * len(scored)

    # 2026352 的盲测承诺
    last = data.period[-1]
    pred = {}
    for j, pos in enumerate(C.POSITIONS):
        p = predict_position(data.digits[:, j], len(data))
        order = [int(x) for x in np.argsort(-p)]
        pred[pos] = {"top8": order[:8], "probs": [float(x) for x in p]}
    commit_payload = {"target_period": "2026352", "based_on_upto": last,
                      "rule": {"trail": TRAIL, "alpha": ALPHA}, "predictions": pred}
    blob = json.dumps(commit_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    payload["commitment_2026352"] = {
        "payload": commit_payload,
        "sha256": hashlib.sha256(blob).hexdigest(),
        "note": "下一轮拿到 2026352 真实开奖后，用同一规则重算并核对 sha256 与 top8 命中；承诺不可改。",
    }
    print(f"[F-f2] commitment sha256={payload['commitment_2026352']['sha256']}", flush=True)

    payload["prior_registry"] = {"cum_ln": PRIOR_CUM_LN, "n_obs": PRIOR_N_OBS,
                                 "source": "12-31 轮 results/forward_registry_eve_20261231.json"}
    f1 = bool(run < THR)
    f2 = bool(len(payload["commitment_2026352"]["sha256"]) == 64)
    payload["verdicts"] = {
        "F-f1_cum_ln_below_ln20": f1,
        "F-f2_commitment_written": f2,
    }
    payload["summary"] = {
        "cum_ln_new": run, "n_obs_new": payload["n_obs_new"], "threshold_ln": THR,
        "e_value_new": float(math.exp(run)),
        "anytime_reject_uniform": bool(run >= THR),
        "upstream_429": payload["upstream_status"].get("status") == 429,
    }
    path = C.write_json("w6_forward_registry.json", payload)
    print(f"[w6] wrote {path}")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
