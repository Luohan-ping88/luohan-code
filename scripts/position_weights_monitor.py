"""M7 常态化监控：模型×位置自适应权重的滚动统计监控（2026-09-23 P0+ 固化）。

用途：替代原「N>=800 才重跑」的一次性重启条件——本脚本可反复运行，数据随
prediction_records.jsonl 自动增长（MDE 随 N 缩减），每次输出主检验 p 值并追加
轨迹到 logs/m7_position_monitor.jsonl，供跨期方向一致性判断。

只读分析 + 仅写自身轨迹文件；不触碰生产主链。建议每 30 期运行一次（可由
每日复检 automation 按期号间隔调用，接线属代码改动需拍板）。

用法：
  python scripts/position_weights_monitor.py            # 全量滚动窗口
  python scripts/position_weights_monitor.py --last 500 # 限定最近 N 期

判定纪律（预注册，勿随结果调整）：
  - 主检验 3 项（交互 omnibus / Friedman 模型维度 / Friedman 位置维度），
    Bonferroni alpha/3 = 0.0167；任一过门 -> 升级人工评审。
  - 升级加严条件：过门且方向与上一次轨迹一致（跨期复现）才算数。
  - 次要检验（Cochran Q x5，alpha/5）与 McNemar 定位仅作线索，不作门。
"""
import io
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy import stats as st

ROOT = Path(r"F:\PL5")
JSONL = ROOT / "logs" / "experience_replay" / "prediction_records.jsonl"
TRACK = ROOT / "logs" / "m7_position_monitor.jsonl"
POS = ["wan", "qian", "bai", "shi", "ge"]
MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
N_PERM = 2000
ALPHA_MAIN = 0.05 / 3
ALPHA_COCH = 0.05 / 5


def load(last=None):
    recs = [json.loads(l) for l in io.open(JSONL, encoding="utf-8") if l.strip()]
    outcome = {d["target_period"]: d["actual_outcome"] for d in recs
               if d.get("kind") == "prediction_outcome"}
    samples = sorted(
        [(d["target_period"], d["per_model_topk"], outcome[d["target_period"]])
         for d in recs if d.get("kind") == "prediction" and d.get("per_model_topk")
         and d["target_period"] in outcome and len(outcome[d["target_period"]]) == 5],
        key=lambda x: x[0])
    # 【2026-09-23 数据质量修正】2026070-2026229 的 155 期为回填占位，六模型
    # per_model_topk 全为空向量——不过滤会被当 0 命中稀释全部统计量（实测把
    # 真实 ~0.8 命中率稀释成 0.09-0.14）。只保留六模型五位置全 8 码的期。
    n_raw = len(samples)
    samples = [(tp, pm, oc) for tp, pm, oc in samples
               if all(len((pm.get(p) or {}).get(m) or []) == 8
                      for m in MODELS for p in POS)]
    if last:
        samples = samples[-last:]
    print(f"[数据过滤] 原始配对 {n_raw} -> 有效 {len(samples)}（剔除 per_model_topk 占位期）")
    return samples


def build(samples):
    N = len(samples)
    hit = np.zeros((6, 5, N), dtype=np.int8)
    depth = np.full((6, 5, N), 9, dtype=np.int8)
    for t, (_, pmtk, actual) in enumerate(samples):
        for pi, p in enumerate(POS):
            a = actual[pi]
            for mi, m in enumerate(MODELS):
                topk = (pmtk.get(p) or {}).get(m) or []
                if a in topk:
                    hit[mi, pi, t] = 1
                    depth[mi, pi, t] = topk.index(a) + 1
    return hit, depth


def interaction_omnibus(hit, rng):
    N = hit.shape[2]
    agg = hit.sum(2)
    exp = np.outer(agg.sum(1), agg.sum(0)) / agg.sum()
    obs = ((agg - exp) ** 2 / exp).sum()
    cnt = 0
    for _ in range(N_PERM):
        A = hit.copy()
        for t in range(N):
            A[:, :, t] = A[rng.permutation(6), :, t]
            A[:, :, t] = A[:, rng.permutation(5), t]
        ag = A.sum(2)
        e2 = np.outer(ag.sum(1), ag.sum(0)) / ag.sum()
        if ((ag - e2) ** 2 / e2).sum() >= obs - 1e-12:
            cnt += 1
    return obs, (1 + cnt) / (1 + N_PERM)


def friedman_perm(S, rng):
    obs = st.friedmanchisquare(*[S[:, i] for i in range(S.shape[1])]).statistic
    cnt = 0
    for _ in range(N_PERM):
        Sp = np.apply_along_axis(rng.permutation, 1, S)
        if st.friedmanchisquare(*[Sp[:, i] for i in range(S.shape[1])]).statistic >= obs - 1e-12:
            cnt += 1
    return obs, (1 + cnt) / (1 + N_PERM)


def cochran_q_perm(col_matrix, rng):
    def q(M):
        n, k = M.shape
        col = M.sum(0)
        G = col.sum()
        denom = k * G - (M.sum(1) ** 2).sum()
        if denom <= 0:
            return 0.0
        return (k - 1) * (k * (col ** 2).sum() - G ** 2) / denom
    obs = q(col_matrix)
    cnt = sum(1 for _ in range(N_PERM)
              if q(np.apply_along_axis(rng.permutation, 1, col_matrix)) >= obs - 1e-12)
    return obs, (1 + cnt) / (1 + N_PERM)


def main():
    last = None
    if "--last" in sys.argv:
        last = int(sys.argv[sys.argv.index("--last") + 1])
    rng = np.random.default_rng(20260923)
    samples = load(last)
    N = len(samples)
    hit, depth = build(samples)

    results = {"run_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "N": N,
               "period_range": [samples[0][0], samples[-1][0]]}

    agg = hit.sum(2)
    print(f"N={N}  ({samples[0][0]} -> {samples[-1][0]})")
    print("top-8 命中率矩阵（行=模型 列=万/千/百/十/个）:")
    for mi, m in enumerate(MODELS):
        row = hit[mi].mean(1)
        results.setdefault("rates", {})[m] = [round(float(v), 4) for v in row]
        print(f"  {m:13s}" + "".join(f"{v:8.4f}" for v in row))

    obs, p = interaction_omnibus(hit, rng)
    print(f"[主] 交互 omnibus: chi2={obs:.2f} p={p:.4f} -> {'显著' if p < ALPHA_MAIN else '未过'}")
    results["interaction"] = {"chi2": round(obs, 2), "p": round(p, 4)}

    S_model = depth.transpose(2, 0, 1).reshape(N, -1).sum(1)
    S_model = depth.sum(axis=(1, 2)).T if False else depth.sum(axis=1).T  # (N,6) 每模型深度和
    obs, p = friedman_perm(S_model, rng)
    print(f"[主] Friedman 模型维度: chi2={obs:.2f} p={p:.4f} -> {'显著' if p < ALPHA_MAIN else '未过'}")
    results["friedman_model"] = {"chi2": round(obs, 2), "p": round(p, 4)}

    S_pos = depth.sum(axis=0).T  # (N,5) 每位置深度和
    obs, p = friedman_perm(S_pos, rng)
    print(f"[主] Friedman 位置维度: chi2={obs:.2f} p={p:.4f} -> {'显著' if p < ALPHA_MAIN else '未过'}")
    results["friedman_pos"] = {"chi2": round(obs, 2), "p": round(p, 4)}

    results["cochran"] = {}
    for pi, p_name in enumerate(POS):
        obs, p = cochran_q_perm(hit[:, pi, :].T.astype(float), rng)
        results["cochran"][p_name] = {"Q": round(obs, 2), "p": round(p, 4)}
        print(f"[次] Cochran Q {p_name:4s}: Q={obs:.2f} p={p:.4f} -> {'显著' if p < ALPHA_COCH else '未过'}")

    # 配对 MDE
    disc = []
    for mi in range(6):
        for a in range(5):
            for b in range(a + 1, 5):
                x, y = hit[mi, a], hit[mi, b]
                disc.append(int(((x == 1) & (y == 0)).sum() + ((x == 0) & (y == 1)).sum()))
    med = float(np.median(disc))
    mde = (2.660 + 0.842) * (med / N / N) ** 0.5
    print(f"[MDE] 配对设计: 中位不一致对={med:.0f}, MDE≈±{mde*100:.1f}pp")
    results["mde_pair_pp"] = round(mde * 100, 1)

    any_main = (results["interaction"]["p"] < ALPHA_MAIN or
                results["friedman_model"]["p"] < ALPHA_MAIN or
                results["friedman_pos"]["p"] < ALPHA_MAIN)
    results["any_main_pass"] = bool(any_main)
    print(f"[判定] 主检验过门: {'是 -> 升级人工评审（并核对方向与上次轨迹是否一致）' if any_main else '否 -> 继续常态监控'}")

    TRACK.parent.mkdir(parents=True, exist_ok=True)
    with open(TRACK, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(results, ensure_ascii=False) + "\n")
    print(f"轨迹已追加: {TRACK}")


if __name__ == "__main__":
    main()
