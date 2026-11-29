"""信号经验池：未达门信号**不再判噪声**，统一转入累积观察（只读源，不写生产状态）。

政策来源：2026-11-03 客户拍板 ——
  「所有的经验信号不再判定为噪声，目的是先让模型进行经验积累，有东西可学，
    在经过长期学习分析得出自主进化。」

因此本模块只做三件事：
  1. 采集：从各信号状态文件抽取「未达门/未显著」的条目（不丢弃、不重算门控）
  2. 累积：按 key 去重，记录 first_period / last_period / n_periods（累积期数）
  3. 留痕：status 恒为 "accumulating"，judged_as_noise 恒为 False

⛔ 边界：不修改任何门控判定、不写任何 models/*.json、不影响预测输出。
   池中信号要「生效」仍须未来经长期重估（FDR/置换）后由人工或既有门控放行。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(r"F:\PL5")
MODELS = ROOT / "models"
OUT_DIR = ROOT / "logs" / "learn_digest"
POOL = OUT_DIR / "signal_pool.jsonl"
POLICY = "2026-11-03 客户决策：未达门信号不判噪声，转入经验池累积，待长期分析后决定是否进化"


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def harvest(period: str | None = None) -> list[dict]:
    """从各状态文件抽取未达门信号（只读）。返回条目列表。"""
    period = str(period or "") or datetime.now().strftime("%Y%m%d")
    items: list[dict] = []

    def add(source, key, **kw):
        items.append(
            {
                "key": "%s::%s" % (source, key),
                "source": source,
                "signal": key,
                "period": period,
                "status": "accumulating",
                "judged_as_noise": False,
                "policy": POLICY,
                **kw,
            }
        )

    # 1) 信号门控扫描
    sg = _load(MODELS / "signal_gate_state.json")
    if isinstance(sg, dict) and not sg.get("edge_detected"):
        add(
            "signal_gate",
            "gate_verdict",
            original_verdict=str(sg.get("verdict") or "BELOW_GATE"),
            p_max=sg.get("p_max"),
            gate_mode=sg.get("gate_mode"),
            mde_pp=sg.get("mde_pp"),
        )

    # 2) 多视界漂移
    hd = _load(MODELS / "horizon_drift_state.json")
    if isinstance(hd, dict) and not hd.get("edge_detected"):
        for part in ("partA_horizon_near_recency", "partB_drift_subset", "partC_stationarity"):
            if isinstance(hd.get(part), dict):
                add("horizon_drift", part, original_verdict="no_edge")

    # 3) 方向裁决（D2）
    da = _load(MODELS / "direction_arbiter_state.json")
    if isinstance(da, dict):
        for direction in ("revert", "momentum", "drift"):
            blk = da.get(direction)
            if isinstance(blk, dict) and not blk.get("passed"):
                add(
                    "direction_arbiter",
                    direction,
                    p_perm=blk.get("p_perm"),
                    fdr_q=blk.get("fdr_q"),
                    original_verdict=str(blk.get("verdict") or "no_edge"),
                )

    # 4) i.i.d. 断裂监测（n_tests_total 个假设，0 显著 = 全部待累积）
    ib = _load(MODELS / "iid_breakout_state.json")
    if isinstance(ib, dict):
        n_tests = int(ib.get("n_tests_total") or 0)
        n_sig = int(ib.get("n_significant_fdr") or 0)
        if n_tests and n_sig == 0:
            add(
                "iid_breakout",
                "all_lenses_batch",
                n_tests_total=n_tests,
                n_significant_fdr=n_sig,
                original_verdict="not_significant",
                note="%d 个透镜检验全未过 FDR，按新政策整体入池累积" % n_tests,
            )

    return items


def merge_into_pool(items: list[dict]) -> dict:
    """按 key 幂等合并：已存在则累加 n_periods / 更新 last_period 与读数。"""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    existing: dict[str, dict] = {}
    if POOL.exists():
        for line in POOL.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("key"):
                existing[rec["key"]] = rec

    added = updated = 0
    for it in items:
        cur = existing.get(it["key"])
        if cur is None:
            it["first_period"] = it["period"]
            it["last_period"] = it["period"]
            it["n_periods"] = 1
            existing[it["key"]] = it
            added += 1
        else:
            if str(cur.get("last_period")) != str(it["period"]):
                cur["n_periods"] = int(cur.get("n_periods") or 0) + 1
                cur["last_period"] = it["period"]
            # 读数刷新（保留 latest）
            for k in ("p_max", "mde_pp", "p_perm", "fdr_q", "n_tests_total", "original_verdict"):
                if it.get(k) is not None:
                    cur[k] = it[k]
            updated += 1

    tmp = POOL.with_suffix(".jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for rec in existing.values():
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp.replace(POOL)
    return {"added": added, "updated": updated, "total": len(existing)}


def summarize() -> dict:
    """池概览：按 source 分组 + 长度分布，供报告与经验纪要引用。"""
    if not POOL.exists():
        return {"total": 0, "by_source": {}, "n_periods_hist": {}}
    rows = []
    for line in POOL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    by_source: dict[str, int] = {}
    hist: dict[int, int] = {}
    for r in rows:
        by_source[r.get("source", "?")] = by_source.get(r.get("source", "?"), 0) + 1
        n = int(r.get("n_periods") or 0)
        hist[n] = hist.get(n, 0) + 1
    return {"total": len(rows), "by_source": by_source, "n_periods_hist": dict(sorted(hist.items()))}


def main():
    items = harvest()
    stat = merge_into_pool(items)
    s = summarize()
    print("[signal_pool] 本次采集=%d 新增=%d 更新=%d 池总量=%d"
          % (len(items), stat["added"], stat["updated"], stat["total"]))
    print("[signal_pool] 按来源:", s["by_source"])
    print("[signal_pool] 累积期数分布:", s["n_periods_hist"])
    print("[signal_pool] 政策:", POLICY)


if __name__ == "__main__":
    main()
