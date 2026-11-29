"""OC Shadow→Hypothesis Bridge —— 影子赛道→假设池自动生成器（纯 OC 侧，只读影子）。

定位（2026-10-19 深审报告 §3 缺口②）
------------------------------------------------
影子赛道（``shadow_track_registry``，config/shadow_gate_config.json A3 observe=true
启用后写入 ``models/shadow_tracks.json``）是「被否决提案语料」的第一手来源，
但假设池（``oc_decision.HypothesisPool``）此前只支持手工种子。
本模块把影子赛道**终态记录**自动转化为假设池条目，打通：

    shadow_track（L2 组序贯）→ hypothesis（L1 越狱假设池）→ adjudicate（L2 门裁决）

转化规则（显式声明，全部可审计）：
  - ``PROMOTED`` → claim_type=superiority（组序贯验证通过的主张），status=testing；
  - ``DEMOTED``  → 登记反例知识：status=rejected，meta_evidence 记录观测统计
    （供元层 rejected_proposal_score「被否决提案后续战绩」统计消费）；
  - ``RESET``    → status=parked（结构性变点窗口作废，观测不可用）；
  - ``ACTIVE``/``QUEUED`` → 跳过（在跑不转化，等终态）；
  - ``hypothesis_id = "sh2h-<track_id>"``（幂等锚点：重复执行经 HypothesisPool.add
    的幂等更新语义，绝不产生重复条目）。

硬边界（代码级）：
  1. **只读** ``models/shadow_tracks.json`` —— 绝不写回、绝不改影子状态
     （影子赛道 append-only 纪律不受本模块影响）；
  2. 写盘仅经 ``HypothesisPool.flush`` → ``logs/oc_decisions/hypotheses.json``；
  3. 零预测指标断言 —— 转化只搬运影子赛道预注册结构与观测计数（n/hits/p0/looks），
     不引入任何 Top-8/命中率主张（§3.7.6 纪律）；
  4. fail-closed：登记表缺失/损坏时返回 0 条 + 显式 reason，绝不静默伪造语料。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from src.core.observability.oc_decision import (
    CLAIM_SUPERIORITY,
    HYP_PARKED,
    HYP_REJECTED,
    HYP_TESTING,
    HypothesisPool,
)

# oc_shadow_to_hypothesis.py -> observability(0)/core(1)/src(2)/PL5(3)
_REPO_ROOT = Path(__file__).resolve().parents[3]

# 只读源：影子赛道登记表（_PATH 后缀 + 全大写，conftest ISOLATION_TARGET_MODULES 登记后
# 哨兵反射可在测试中重定向；测试侧仍一律显式注入 tmp 路径——双保险）。
SHADOW_TRACKS_SOURCE_PATH = _REPO_ROOT / "models" / "shadow_tracks.json"

SCHEMA_VERSION = "oc.shadow2hyp/1.0"

# 需要转化的终态集合（ACTIVE/QUEUED 在跑不转化）
_TERMINAL_STATUSES = frozenset({"PROMOTED", "DEMOTED", "RESET"})

# 影子状态 → (claim_type, 假设池状态)
_STATUS_ROUTE = {
    "PROMOTED": (CLAIM_SUPERIORITY, HYP_TESTING),
    "DEMOTED": (CLAIM_SUPERIORITY, HYP_REJECTED),   # 主张未获组序贯支持 → 反例知识
    "RESET": (CLAIM_SUPERIORITY, HYP_PARKED),
}


def load_shadow_track_seeds(
    repo_root: Optional[Path] = None, source_path: Optional[Path] = None
) -> dict[str, Any]:
    """只读影子登记表，产出可转化种子。

    Returns:
        dict:
            present(bool)         登记表是否存在且可解析；
            reason(str)           不可转化时的显式原因（fail-closed 报告）；
            tracks(list[dict])    **终态** track 的摘要（转化候选）；
            summary(dict)         按状态计数（含 ACTIVE/QUEUED，供巡检）；
            source(str)           实际读取路径。
    """
    root = Path(repo_root) if repo_root else _REPO_ROOT
    path = Path(source_path) if source_path else root / "models" / "shadow_tracks.json"
    out: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "present": False,
        "reason": "",
        "tracks": [],
        "summary": {},
        "source": str(path),
    }
    if not path.exists():
        out["reason"] = "shadow_tracks.json 尚未创建（observe 未生效或主链未加载新配置）"
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        out["reason"] = f"登记表损坏: {type(exc).__name__}: {exc}"[:200]
        return out
    raw_tracks = data.get("tracks") if isinstance(data, dict) else None
    if not isinstance(raw_tracks, list):
        out["reason"] = "登记表结构非法（tracks 非列表）"
        return out

    out["present"] = True
    summary: dict[str, int] = {}
    for td in raw_tracks:
        if not isinstance(td, dict):
            continue
        status = str(td.get("status", ""))
        summary[status] = summary.get(status, 0) + 1
        if status not in _TERMINAL_STATUSES:
            continue
        observations = td.get("observations") or []
        n_obs = len(observations)
        n_hits = sum(
            1
            for o in observations
            if isinstance(o, (list, tuple)) and len(o) >= 2 and bool(o[1])
        )
        out["tracks"].append(
            {
                "track_id": td.get("track_id"),
                "site_id": td.get("site_id"),
                "hypothesis": td.get("hypothesis", ""),
                "status": status,
                "created_period": td.get("created_period"),
                "hit_spec": td.get("hit_spec"),
                "p0": td.get("p0"),
                "looks": list(td.get("looks") or []),
                "alpha_tier": td.get("alpha_tier"),
                "n_observations": n_obs,
                "n_hits": n_hits,
                "note": td.get("note", ""),
            }
        )
    out["summary"] = summary
    return out


def convert_tracks_to_hypotheses(pool: HypothesisPool, tracks: list[dict[str, Any]]) -> dict[str, Any]:
    """把种子写入假设池（幂等）。只操作内存 pool，落盘由调用方 ``pool.flush()``。

    Raises:
        ValueError: tracks 中出现非法状态（理论上 load 已过滤，防御性保留）。
    """
    added = 0
    updated = 0
    skipped = 0
    for t in tracks:
        status = t.get("status")
        route = _STATUS_ROUTE.get(status)
        if route is None:
            skipped += 1
            continue
        claim_type, hyp_status = route
        track_id = t.get("track_id")
        if not track_id:
            skipped += 1
            continue
        hypothesis_id = f"sh2h-{track_id}"
        statement = (
            f"[shadow:{t.get('site_id')}] {t.get('hypothesis', '')} "
            f"(终态={status}, 观测={t.get('n_observations')}期/"
            f"命中={t.get('n_hits')}, hit_spec={t.get('hit_spec')}, {t.get('alpha_tier')})"
        )
        meta_evidence = {
            "origin": "shadow_track",
            "track_id": track_id,
            "site_id": t.get("site_id"),
            "shadow_status": status,
            "created_period": t.get("created_period"),
            "hit_spec": t.get("hit_spec"),
            "p0": t.get("p0"),
            "looks": t.get("looks"),
            "alpha_tier": t.get("alpha_tier"),
            "n_observations": t.get("n_observations"),
            "n_hits": t.get("n_hits"),
            "note": t.get("note", ""),
        }
        before = {it.get("hypothesis_id") for it in pool.list()}
        item = pool.add(
            hypothesis_id=hypothesis_id,
            statement=statement,
            claim_type=claim_type,
            meta_evidence=meta_evidence,
            status=hyp_status,
        )
        if hypothesis_id in before:
            updated += 1
        else:
            added += 1
        # 终态时间线：把影子终态写入 history（幂等更新路径只追加 updated 事件，
        # 这里补一条影子转化事件便于审计溯源）
        item.setdefault("history", []).append(
            {"ts": item.get("created_at", ""), "event": "shadow_terminal_ingest", "status": status}
        )
    return {
        "n_candidates": len(tracks),
        "added": added,
        "updated": updated,
        "skipped": skipped,
    }


def rejected_proposal_score_from_tracks(
    repo_root: Optional[Path] = None, source_path: Optional[Path] = None
) -> dict[str, Any]:
    """「被否决提案后续战绩」元层指标的真实数据源（§3.7.6 白名单键）。

    语义：影子赛道被否决（DEMOTED）= 组序贯判「伪信号支持不足」；这些提案的
    影子观测窗口内**实际命中率**即其「战绩」。i.i.d. 下期望 ≈ p0（基线），
    无区分度但**真实**——本函数只做观察记录，不做好坏判断。

    Returns:
        dict:
            available(bool)      有被否决赛道观测可供统计；
            score(float|None)    aggregate 命中率 sum(hits)/sum(obs)（0-1）；
            n_rejected_tracks    DEMOTED 赛道数；
            total_obs/total_hits 观测池合计；
            mean_p0              各赛道 p0 均值（参照基线）；
            note                 语义说明（随指标一起落盘，供审计）。
            无数据/登记表缺失 → available=False + score=None（诚实 pending，
            绝不编造 0.5 之类的中性值）。
    """
    seeds = load_shadow_track_seeds(repo_root=repo_root, source_path=source_path)
    out: dict[str, Any] = {
        "available": False,
        "score": None,
        "n_rejected_tracks": 0,
        "total_obs": 0,
        "total_hits": 0,
        "hit_rate": None,
        "mean_p0": None,
        "note": "被否决提案=影子 DEMOTED；score=其影子窗口内 aggregate 命中率（观察记录，非好坏判断）",
    }
    if not seeds["present"]:
        out["note"] = f"影子登记表不可用：{seeds['reason']}"[:120]
        return out
    rejected = [t for t in seeds["tracks"] if t.get("status") == "DEMOTED"]
    total_obs = sum(int(t.get("n_observations") or 0) for t in rejected)
    total_hits = sum(int(t.get("n_hits") or 0) for t in rejected)
    out["n_rejected_tracks"] = len(rejected)
    out["total_obs"] = total_obs
    out["total_hits"] = total_hits
    if rejected and total_obs > 0:
        p0s = [float(t.get("p0")) for t in rejected if t.get("p0") is not None]
        out["mean_p0"] = round(sum(p0s) / len(p0s), 6) if p0s else None
        out["hit_rate"] = round(total_hits / total_obs, 6)
        out["score"] = out["hit_rate"]
        out["available"] = True
    else:
        out["note"] = "影子 DEMOTED 赛道存在但无有效观测（pending）" if rejected else "尚无被否决赛道（observe 待生效）"
    return out


def run_shadow_to_hypothesis(
    repo_root: Optional[Path] = None,
    pool: Optional[HypothesisPool] = None,
    source_path: Optional[Path] = None,
    flush: bool = True,
) -> dict[str, Any]:
    """一键执行：load seeds → convert →（可选）flush。

    Returns:
        dict: seeds 摘要 + 转化统计 + flush 结果（纯只读影子 + 假设池台账双保证）。
    """
    seeds = load_shadow_track_seeds(repo_root=repo_root, source_path=source_path)
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "seeds_present": seeds["present"],
        "reason": seeds["reason"],
        "track_summary": seeds["summary"],
        "n_terminal_tracks": len(seeds["tracks"]),
    }
    if not seeds["tracks"]:
        # fail-closed 显式报告：无可转化种子不是错误，但要可见
        result["convert"] = {"n_candidates": 0, "added": 0, "updated": 0, "skipped": 0}
        result["flushed"] = False
        return result
    if pool is None:
        pool = HypothesisPool(repo_root=repo_root)
    result["convert"] = convert_tracks_to_hypotheses(pool, seeds["tracks"])
    if flush:
        flush_path = pool.flush()
        result["flushed"] = flush_path is not None
        result["pool_path"] = str(flush_path) if flush_path else None
    else:
        result["flushed"] = False
    return result
