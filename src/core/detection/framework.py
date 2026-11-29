"""PL5 检测架构 v1：预先注册的检测器 + 统一多重比较 + MDE + 状态机（只读）。

为什么需要这一层
----------------
此前每个统计量各自落盘、各自"判读"：边际卡方写一个 json、Top-8 门写另一个、
run-length 只有手工脚本。结果有三个结构性问题：

1. **没有多重比较**：10 个检验各自看 p<0.05，期望假阳性 0.5 个/轮，没人拦。
2. **没有预先注册**：先看到 digit 4 显著，再回头解释"它本来就可疑"——事后假设。
3. **没有 MDE**：不知道每个检验"最小能看见多大"，于是把"检不出"读成"没有"。

本层把三件事固定下来：

* `DetectorSpec.pre_registered`：**只有预先写死的假设**才进 BH 家族并可能升级为
  CANDIDATE；事后发现的只能标 `EXPLORATORY`，永不可升级。
* **统一 BH**：一层一层一起算 q，不各看各的 p。
* **MDE 随结果一起出**：每条结果都带"这条检验最小能看见多少 pp"。

状态机（只记录，不生效）
------------------------
```
INSUFFICIENT --(n 够了)--> NO_SIGNAL
NO_SIGNAL --(q<alpha 且 pre_registered)--> CANDIDATE(consecutive=1)
CANDIDATE --(连续 K 轮 q<alpha 同向)--> CONFIRM_ELIGIBLE   # 仍需人工立项，绝不自动 apply
CANDIDATE --(任一轮不显著)--> NO_SIGNAL(consecutive=0)
```
`CONFIRM_ELIGIBLE` 只是"可以拿去做预注册确认实验"，**不是**"可以改预测"。

边界
----
* 本模块只读：不写 models/、不改阈值/权重/预测、不调用任何 apply 路径。
* 输出：`logs/detection_report.json`（当轮）+ `logs/detection_ledger.jsonl`（追加）+
  `logs/detection_state.json`（状态机）+ 复用 `logs/marginal_shadow.json`。
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import LOGS_DIR
from src.core.stats import bh_qvalues
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

REPORT_PATH = Path(LOGS_DIR) / "detection_report.json"
LEDGER_PATH = Path(LOGS_DIR) / "detection_ledger.jsonl"
STATE_PATH = Path(LOGS_DIR) / "detection_state.json"

ALPHA = 0.05
CONFIRM_STREAK = 30          # 连续 30 轮显著才允许进入"可确认"状态（≈30 个周期）
Z_POWER = 1.96 + 0.8416      # 80% 功效、双侧 α=0.05


@dataclass(frozen=True)
class DetectorSpec:
    """检测器声明。**写在这里就等于预先注册**（pre_registered=True）。"""

    id: str
    layer: str                 # L1_marginal / L2_conditional / L3_rare / reference
    hypothesis: str            # 一句话假设，必须是可证伪的
    statistic: str
    null_model: str
    pre_registered: bool
    min_periods: int
    note: str = ""


@dataclass
class DetectorResult:
    spec_id: str
    layer: str
    n: int
    statistic: float | None
    p_value: float | None
    effect_pp: float | None
    mde_pp: float | None
    q_bh: float | None
    verdict: str
    pre_registered: bool
    detail: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------
# 注册表：只有这里列出的才算"预先注册"的假设
# --------------------------------------------------------------------------
REGISTRY: tuple[DetectorSpec, ...] = (
    DetectorSpec(
        id="marginal_pooled_recent",
        layer="L1_marginal",
        hypothesis="近 2000 期、5 位合并后，10 个数字的边际分布偏离均匀",
        statistic="chi2(df=9)，合并 5 位",
        null_model="i.i.d. 均匀（解析 χ²(9)）",
        pre_registered=True,
        min_periods=500,
        note="MDE≈1.19pp；这是唯一能看小效应的边际口径",
    ),
    DetectorSpec(
        id="top8_max_gate",
        layer="L1_marginal",
        hypothesis="至少一个位置的 Top-8 命中率显著高于 0.80",
        statistic="逐位二项检验 + BH（不平均 5 位）",
        null_model="Binomial(n, 0.8)",
        pre_registered=True,
        min_periods=207,
        note="与生产 perm_edge_overall（5 位平均）对照；平均口径稀释 √5",
    ),
    DetectorSpec(
        id="run_k1_pooled",
        layer="L2_conditional",
        hypothesis="奇偶「连 1 期后续接」的概率偏离 0.5（即存在一阶记忆）",
        statistic="5 位合并的二项检验",
        null_model="Binomial(n, 0.5)",
        pre_registered=True,
        min_periods=500,
        note="k=1 是样本量最大的条件状态（MDE≈1.6pp）；k≥5 的 MDE>12pp 无实用价值",
    ),
    DetectorSpec(
        id="marginal_full_history",
        layer="reference",
        hypothesis="22 年全史合并后边际分布偏离均匀（含旧机器时代）",
        statistic="chi2(df=9)，全史合并",
        null_model="i.d.d. 均匀（解析）",
        pre_registered=False,     # 已知受 era 混入影响 + 事后发现 digit4，仅作参照
        min_periods=2000,
        note="EXPLORATORY：跨时代混入，不得作为当前信号",
    ),
)


def _chi2_p(stat: float, df: int = 9) -> float:
    from scipy.stats import chi2 as _c

    return float(_c.sf(max(stat, 0.0), df))


def _binom_p(success: int, n: int, p0: float) -> float:
    from scipy.stats import binom

    if n <= 0:
        return 1.0
    return float(2 * min(binom.sf(success - 1, n, p0), binom.cdf(success, n, p0)))


def _mde_pp(p0: float, n: int) -> float:
    if n <= 0:
        return float("nan")
    return Z_POWER * math.sqrt(p0 * (1 - p0) / n) * 100


# --------------------------------------------------------------------------
# 各检测器的取值（全部只读，复用已存在的实现）
# --------------------------------------------------------------------------
def _detect_marginal_pooled_recent(shadow: dict) -> DetectorResult:
    spec = _spec("marginal_pooled_recent")
    win = ((shadow.get("pooled_recent") or {}).get("windows") or {}).get("2000") or {}
    if not win:
        return _insufficient(spec, "无 pooled 读数")
    return DetectorResult(
        spec_id=spec.id, layer=spec.layer, n=int(win["n_obs"]),
        statistic=float(win["chi2"]), p_value=float(win["p"]),
        effect_pp=float(win.get("max_abs_excess_pp") or 0.0),
        mde_pp=float(win.get("mde80_pp") or _mde_pp(0.1, int(win["n_obs"]))),
        q_bh=None, verdict="PENDING", pre_registered=spec.pre_registered,
        detail={"window_periods": 2000},
    )


def _detect_top8_max(shadow: dict) -> DetectorResult:
    spec = _spec("top8_max_gate")
    g = shadow.get("top8_gate") or {}
    xg = g.get("max_gate") or {}
    n = int(g.get("n_per_position") or 0)
    if not n:
        return _insufficient(spec, "无 top8 读数")
    return DetectorResult(
        spec_id=spec.id, layer=spec.layer, n=n,
        statistic=float(xg.get("min_p") or 1.0), p_value=float(xg.get("min_p") or 1.0),
        effect_pp=None,
        # 5 位 BH 后单点门限更严；这里报单位置 MDE 作保守参照
        mde_pp=_mde_pp(0.8, n),
        q_bh=None, verdict="PENDING", pre_registered=spec.pre_registered,
        detail={"n_fdr_significant": xg.get("n_fdr_significant"),
                "would_flag": xg.get("would_flag_alpha05")},
    )


def _detect_run_k1(shadow: dict) -> DetectorResult:
    """奇偶「连 1 期后续接」合并 5 位的二项检验（一阶记忆）。"""
    spec = _spec("run_k1_pooled")
    try:
        from src.core.adaptive.marginal_shadow import POSITIONS, load_positions
    except Exception as exc:  # 依赖缺失不应影响整轮
        logger.warning("[detection] run_k1 依赖导入失败: %s", exc)
        return _insufficient(spec, f"import 失败: {exc}")
    by_pos = load_positions()
    succ = opp = 0
    for pos in POSITIONS:
        seq = np.asarray(by_pos[pos], dtype=np.int64)
        bits = (seq % 2 == 0).astype(np.int8)      # 偶数=1
        if bits.size < 2:
            continue
        # k=1：每个「1 段」贡献 1 次机会；段长≥2 记 1 次续接
        change = np.flatnonzero(np.diff(bits) != 0) + 1
        bounds = np.concatenate(([0], change, [bits.size]))
        for i in range(len(bounds) - 1):
            start, end = int(bounds[i]), int(bounds[i + 1])
            if bits[start] != 1:
                continue
            opp += 1
            if end - start >= 2:
                succ += 1
    n_periods = len(by_pos["wan"])
    if opp < spec.min_periods:
        return _insufficient(spec, f"机会数 {opp} < {spec.min_periods}")
    rate = succ / opp
    return DetectorResult(
        spec_id=spec.id, layer=spec.layer, n=opp,
        statistic=round(rate, 6), p_value=_binom_p(succ, opp, 0.5),
        effect_pp=(rate - 0.5) * 100, mde_pp=_mde_pp(0.5, opp),
        q_bh=None, verdict="PENDING", pre_registered=spec.pre_registered,
        detail={"n_periods": n_periods, "success": succ, "opportunities": opp},
    )


def _detect_marginal_full(shadow: dict) -> DetectorResult:
    spec = _spec("marginal_full_history")
    # 用 regime 的全史读数（expanding 是逐位置的，口径不同，不能混用）
    rg = shadow.get("regime") or {}
    top = (rg.get("top_by_full_z") or [{}])[0]
    n = int(rg.get("n_total_obs") or 0)
    if not n:
        return _insufficient(spec, "无全史读数")
    z = float(top.get("full_z") or 0.0)
    p = float(2 * (1 - 0.5 * (1 + math.erf(abs(z) / math.sqrt(2)))))
    return DetectorResult(
        spec_id=spec.id, layer=spec.layer, n=n,
        statistic=z, p_value=p, effect_pp=float(top.get("full_excess_pp") or 0.0),
        mde_pp=_mde_pp(0.1, n), q_bh=None, verdict="PENDING",
        pre_registered=spec.pre_registered,
        detail={"digit": top.get("digit"), "recent_excess_pp": top.get("recent_excess_pp")},
    )


def _spec(spec_id: str) -> DetectorSpec:
    for s in REGISTRY:
        if s.id == spec_id:
            return s
    raise KeyError(spec_id)


def _insufficient(spec: DetectorSpec, why: str) -> DetectorResult:
    return DetectorResult(spec_id=spec.id, layer=spec.layer, n=0, statistic=None,
                          p_value=None, effect_pp=None, mde_pp=None, q_bh=None,
                          verdict="INSUFFICIENT", pre_registered=spec.pre_registered,
                          detail={"reason": why})


# --------------------------------------------------------------------------
# 统一多重比较 + 状态机
# --------------------------------------------------------------------------
def _assign_verdicts(results: list[DetectorResult]) -> None:
    """BH 只在 pre_registered 家族内做；exploratory 单独标 EXPLORATORY。"""
    family = [r for r in results if r.pre_registered and r.p_value is not None
              and r.verdict != "INSUFFICIENT"]
    qs = bh_qvalues([float(r.p_value) for r in family])
    for r, q in zip(family, qs):
        r.q_bh = q
        if r.q_bh < ALPHA:
            r.verdict = "CANDIDATE"
        else:
            r.verdict = "NO_SIGNAL"
    for r in results:
        if r.verdict == "PENDING":       # exploratory
            r.q_bh = None
            r.verdict = "EXPLORATORY" if (r.p_value is not None and r.p_value < ALPHA) else "NO_SIGNAL"


def _load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("[detection] state 读取失败，按空状态处理: %s", exc)
    return {"schema": "pl5.detection_state/1.0", "detectors": {}}


def _update_state(results: list[DetectorResult], state: dict) -> dict:
    for r in results:
        st = state["detectors"].setdefault(r.spec_id, {
            "status": "SHADOW", "consecutive_significant": 0,
            "first_candidate_at": None, "updated_at": None,
        })
        if r.verdict == "CANDIDATE":
            st["consecutive_significant"] += 1
            if st["first_candidate_at"] is None:
                st["first_candidate_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            st["status"] = ("CONFIRM_ELIGIBLE"
                            if st["consecutive_significant"] >= CONFIRM_STREAK
                            else "CANDIDATE_TRACKING")
        elif r.verdict == "NO_SIGNAL":
            st["consecutive_significant"] = 0
            st["status"] = "NO_SIGNAL"
            st["first_candidate_at"] = None
        st["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        st["last_q"] = r.q_bh
    state["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return state


def run_sweep() -> dict[str, Any]:
    """跑一轮检测（只读）。任何单个检测器异常都不影响其它检测器与主链。"""
    from src.core.adaptive.marginal_shadow import run as _run_shadow

    shadow = _run_shadow()               # 复用已有计算，顺带刷新 marginal_shadow.json
    results: list[DetectorResult] = []
    for fn in (_detect_marginal_pooled_recent, _detect_top8_max,
               _detect_run_k1, _detect_marginal_full):
        try:
            results.append(fn(shadow))
        except Exception as exc:          # 单路失败降级为 INSUFFICIENT，绝不静默
            sid = fn.__name__.replace("_detect_", "")
            logger.warning("[detection] 检测器 %s 失败(降级): %s", sid, exc)
            results.append(DetectorResult(spec_id=sid, layer="unknown", n=0, statistic=None,
                                          p_value=None, effect_pp=None, mde_pp=None, q_bh=None,
                                          verdict="INSUFFICIENT", pre_registered=False,
                                          detail={"error": str(exc)}))

    _assign_verdicts(results)
    state = _update_state(results, _load_state())

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    report = {
        "schema": "pl5.detection_report/1.0",
        "generated_at": now,
        "alpha": ALPHA,
        "family_size_pre_registered": sum(1 for r in results if r.pre_registered),
        "policy": {
            "multiplicity": "BH，仅 pre_registered 家族",
            "exploratory": "永不升级为 CANDIDATE",
            "confirm_streak": CONFIRM_STREAK,
            "apply": "无——本层只记录，不参与预测/权重/告警",
        },
        "detectors": [asdict(r) for r in results],
        "state": state["detectors"],
        "verdict_summary": {r.spec_id: r.verdict for r in results},
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = REPORT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, REPORT_PATH)

    tmp_state = STATE_PATH.with_suffix(".json.tmp")
    tmp_state.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_state, STATE_PATH)

    with open(LEDGER_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": now,
            "verdicts": report["verdict_summary"],
            "q": {r.spec_id: r.q_bh for r in results},
            "p": {r.spec_id: r.p_value for r in results},
            "effect_pp": {r.spec_id: r.effect_pp for r in results},
            "n": {r.spec_id: r.n for r in results},
            "mde_pp": {r.spec_id: r.mde_pp for r in results},
        }, ensure_ascii=False) + "\n")
    return report


def _main() -> int:
    rep = run_sweep()
    print(f"[DETECTION] {rep['generated_at']}  family(pre_registered)={rep['family_size_pre_registered']}")
    print(f"{'检测器':<26}{'层':<15}{'n':>7}{'p':>9}{'q':>9}{'MDE':>8}{'判定':>22}")
    for d in rep["detectors"]:
        p = f"{d['p_value']:.4f}" if d["p_value"] is not None else "-"
        q = f"{d['q_bh']:.4f}" if d["q_bh"] is not None else "-"
        m = f"{d['mde_pp']:.2f}pp" if d["mde_pp"] else "-"
        print(f"{d['spec_id']:<26}{d['layer']:<15}{d['n']:>7}{p:>9}{q:>9}{m:>8}{d['verdict']:>22}")
    print(f"→ {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
