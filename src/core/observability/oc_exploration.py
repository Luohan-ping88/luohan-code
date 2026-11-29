"""OC Exploration Engine —— 大范围探索引擎（仅 OC 离线层，L1 越狱域）。

定位（决策菜单 §3.7 策略调整）
------------------------------------------------
客户策略：「OC 需先做大范围训练参数、学习率、逻辑组合电路，再经过长期实战，
逐步完善收敛到更佳策略组合」= **explore → validate → converge**。

本模块承担 **① 大范围探索**：在三维搜索空间（训练参数 × 学习率 × 逻辑拓扑）
中采样产出「策略基因组」（strategy genome）候选池。

**生死线（§3.7.3，代码级保证）**：
  - 本模块**绝不**修改生产 HPO（``hyperparam_tuner``）的搜索空间/收窄模式；
  - 本模块**绝不**写 ``best_hyperparams.json`` / ``model_config`` / 任何训练配置；
  - 本模块只写 ``logs/oc_decisions/genomes.json``（候选池，原子写）；
  - 生产路径与 OC 探索**只经候选池单向衔接**（D14），OC 不直接改写生产。

**评分纪律（§3.7.6，代码级断言锁）**：
  genome 评分只能用元层健康度指标；``score_genome`` 对传入的指标 dict 做
  ``_FORBIDDEN_METRIC_KEYS`` 黑名单校验，出现预测类指标（top8/hit/accuracy 等）
  直接 ``raise ValueError`` —— 把「禁预测指标入评分」从文档纪律变成代码闸门。
"""
from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

_TZ = timezone(timedelta(hours=8))

# oc_exploration.py -> observability(0)/core(1)/src(2)/PL5(3)
_REPO_ROOT = Path(__file__).resolve().parents[3]
OC_GENOME_POOL_PATH = _REPO_ROOT / "logs" / "oc_decisions" / "genomes.json"

SCHEMA_VERSION = "oc.genome/1.0"

# ---------------------------------------------------------------------------
# 三维搜索空间（「大范围」：放宽至生产收紧空间之外）
# ---------------------------------------------------------------------------
# 生产 HPO 实况（best_hyperparams.json）已被 07-13 OOM 教训收紧 + 自适应收窄：
#   n_estimators [100,150,200]、max_depth [4,6,8]、learning_rate [0.056,0.08]
# OC 大范围模式**放宽到静态空间之外**（含正则化两极），但仅在离线层跑。
_WIDE_PARAM_SPACE: dict[str, list[Any]] = {
    "n_estimators": [60, 100, 150, 200, 300],
    "max_depth": [3, 4, 6, 8],
    "learning_rate": [0.02, 0.03, 0.05, 0.08, 0.1, 0.15],
    "reg_alpha": [0.0, 0.1, 0.35, 0.5, 0.7, 1.0],
    "reg_lambda": [0.5, 1.0, 2.0, 5.0],
    "subsample": [0.7, 0.8, 0.9],
    "colsample_bytree": [0.7, 0.8, 0.9],
}

# 学习率调度档（adaptive_lr_state.json 当前只有单点推荐；此处做网格分档）
_LR_SCHEDULES = ("cosine", "constant", "linear")

# 逻辑拓扑变体（「逻辑组合电路」维度）：
#   每个拓扑描述「哪些 gate 接哪些 coordinator + knob 组合 + 路由优先序」。
#   decision_router.py 的 5-way 路由（fallback/observe/gray/review/apply）已建成未接线
#   （回测 AUC≈0.5，与 i.i.d. 一致）；此处把它作为可搜索的拓扑维度，
#   但**接线仍守 M2 评审**（D12）。
_LOGIC_TOPOLOGIES = (
    {
        "topology_id": "baseline_sequential",
        "description": "既有链式：signal_gate → super_learning → training_action",
        "gate_wiring": ["signal_gate", "super_learning"],
        "knob_combo": ["K1", "K3"],
        "router_priority": ["fallback", "observe", "review", "gray", "apply"],
    },
    {
        "topology_id": "parallel_quorum",
        "description": "并行法定数：多门并跑后过半共识（影子期）",
        "gate_wiring": ["signal_gate", "noninferiority", "shadow_track"],
        "knob_combo": ["K1", "K2", "K5"],
        "router_priority": ["fallback", "observe", "gray", "review", "apply"],
    },
    {
        "topology_id": "guard_first",
        "description": "守卫优先：预算/成本守卫前置，风险钳制最严",
        "gate_wiring": ["budget_guard", "signal_gate", "super_learning"],
        "knob_combo": ["K3"],
        "router_priority": ["fallback", "observe", "review", "apply", "gray"],
    },
    {
        "topology_id": "observe_heavy",
        "description": "重观测：全部门 observe 化，apply 仅在人工确认后",
        "gate_wiring": ["signal_gate", "shadow_track", "orientation_head"],
        "knob_combo": ["K1", "K2", "K3", "K5"],
        "router_priority": ["fallback", "observe", "review", "gray", "apply"],
    },
)

# ---------------------------------------------------------------------------
# 评分黑名单（断言锁）：预测类指标严禁入 genome 评分
# ---------------------------------------------------------------------------
_FORBIDDEN_METRIC_KEYS = frozenset(
    {
        "top8",
        "top_8",
        "top8_accuracy",
        "top8_hit",
        "hit",
        "hits",
        "hit_rate",
        "accuracy",
        "precision",
        "recall",
        "auc",
        "f1",
        "logloss",
        "win",
        "winning",
        "中奖",
        "命中",
        "命中率",
    }
)


def _check_metrics(metrics: dict[str, Any]) -> None:
    """评分指标黑名单闸门：出现预测类指标直接 raise（代码级纪律，非文档约定）。"""
    for k in metrics:
        kl = str(k).lower()
        if kl in _FORBIDDEN_METRIC_KEYS or any(b in kl for b in ("top8", "hit", "accuracy", "auc")):
            raise ValueError(
                f"genome 评分禁入预测类指标: {k!r}（§3.7.6：i.i.d. 伯努利噪声会主导收敛方向）"
            )


def _iso_now() -> str:
    return datetime.now(_TZ).isoformat()


def _stable_id(*parts: Any) -> str:
    """稳定短 ID（仅用于去重/排序，**非**安全用途）。

    [2026-10-19] 显式 `usedforsecurity=False`：消除 Bandit B324(HIGH) 告警，
    并声明此处 SHA1 不承载任何安全语义（碰撞不产生安全问题）。
    """
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


# ---------------------------------------------------------------------------
# ① 大范围探索：采样策略基因组
# ---------------------------------------------------------------------------
def sample_genomes(
    n: int = 20,
    seed: int = 20261019,
    param_space: Optional[dict[str, list[Any]]] = None,
    topologies: Optional[tuple] = None,
    schedules: Optional[tuple] = None,
) -> list[dict[str, Any]]:
    """从三维空间随机采样 n 条策略基因组。

    维度：
      1. 训练参数（放宽空间，含正则化两极）
      2. 学习率（base_lr × schedule_type 网格分档）
      3. 逻辑拓扑（gate 接线 + knob 组合 + 路由优先序）

    返回的 genome **不含任何评分**（评分留给长期实战阶段按元层健康度累积）。
    """
    rng = random.Random(seed)
    ps = param_space or _WIDE_PARAM_SPACE
    topos = topologies or _LOGIC_TOPOLOGIES
    schs = schedules or _LR_SCHEDULES
    out: list[dict[str, Any]] = []
    for i in range(max(0, int(n))):
        params = {k: rng.choice(v) for k, v in ps.items()}
        lr = {"base_lr": rng.choice(ps["learning_rate"]), "schedule_type": rng.choice(schs)}
        topo = dict(topos[rng.randrange(len(topos))])
        gid = _stable_id(i, json.dumps(params, sort_keys=True), lr, topo["topology_id"])
        out.append(
            {
                "schema_version": SCHEMA_VERSION,
                "genome_id": gid,
                "created_at": _iso_now(),
                "params": params,
                "learning_rate": lr,
                "logic_topology": topo,
                "status": "sampled",  # sampled → shadow_running → scored → promoted/demoted
                "meta_health": None,  # ② 长期实战阶段填充（元层指标，禁预测指标）
            }
        )
    return out


# ---------------------------------------------------------------------------
# ② 元层健康度评分（只用 §3.7.6 指标；预测指标黑名单闸门）
# ---------------------------------------------------------------------------
def score_genome(
    genome: dict[str, Any],
    metrics: dict[str, Any],
    weights: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """按元层健康度给 genome 评分。

    Args:
        metrics: 元层指标 dict，合法键仅限：
            ``stall_rate``（通道空转率，越低越好）、
            ``gate_health``（闸门健康度 0-1，calibrated=1）、
            ``coord_latency_ms``（协调时延，越低越好）、
            ``degrade_rate``（降级率，越低越好）、
            ``rejected_proposal_score``（被否决提案后续战绩 0-1）。
        weights: 各指标权重（缺省等权）。

    Raises:
        ValueError: metrics 含预测类指标（黑名单闸门）。
    """
    _check_metrics(metrics)
    w = weights or {
        "stall_rate": 0.25,
        "gate_health": 0.25,
        "coord_latency_ms": 0.15,
        "degrade_rate": 0.20,
        "rejected_proposal_score": 0.15,
    }
    # 归一化到「越大越好」：负向指标取 1/(1+x) 形式的有界变换
    def _pos(key: str, x: float) -> float:
        if key in ("stall_rate", "degrade_rate"):
            return 1.0 / (1.0 + max(0.0, float(x)))
        if key == "coord_latency_ms":
            return 1.0 / (1.0 + max(0.0, float(x)) / 1000.0)
        return max(0.0, min(1.0, float(x)))

    parts = {k: _pos(k, float(metrics.get(k, 0.0))) for k in w}
    score = sum(w[k] * parts[k] for k in w)
    genome = dict(genome)
    genome["meta_health"] = {
        "scored_at": _iso_now(),
        "raw": {k: metrics.get(k) for k in w},
        "normalized": {k: round(v, 6) for k, v in parts.items()},
        "score": round(float(score), 6),
        "weights": w,
    }
    genome["status"] = "scored"
    return genome


# ---------------------------------------------------------------------------
# 候选池落盘（原子写；绝不写生产配置）
# ---------------------------------------------------------------------------
def flush_genome_pool(genomes: list[dict[str, Any]], repo_root: Optional[Path] = None) -> Optional[Path]:
    try:
        from src.core.utils.atomic_io import atomic_write_json

        path = Path(repo_root) / "logs" / "oc_decisions" / "genomes.json" if repo_root else OC_GENOME_POOL_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            path,
            {
                "schema_version": SCHEMA_VERSION,
                "flushed_at": _iso_now(),
                "count": len(genomes),
                "genomes": genomes,
            },
            indent=2,
        )
        return path
    except Exception:
        return None  # fail-open


def rank_genomes(genomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 meta_health.score 降序（未评分排最后）。收敛阶段的排序输入。"""
    def _key(g: dict[str, Any]):
        mh = g.get("meta_health")
        return (mh or {}).get("score", -1.0)

    return sorted(genomes, key=_key, reverse=True)
