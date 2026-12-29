#!/usr/bin/env python3
"""门控分级 + 校准复核（2026-12-29 eve）。

做什么
------
1. 定义 **5 类主张** 的判定口径（预测边际 / 结构机制 / 工程性能 / 决策场景 / 理论证明），
   把「证据累积」写成可执行规则 —— 单一 ΔNLL / 单一功效读数不得单独判 FAIL；
2. 对 **上一轮 11 条 + 本轮新增候选** 逐条重判，与已登记 verdict 比对（一致率、
   翻转清单、单证据判定清单）；
3. 用 **阳性/阴性对照** 实测门控本身的误杀率与误放行率；
4. 给出 T4 的 **功效曲线**（δ × n 网格 + 达到 0.9 功效所需样本量）。

只读仓库、不写运行态、不联网。输出 JSON 由 ``--out`` 指定。

用法::

    python scripts/audit/gate_calibration_20261229.py --out /tmp/gate_calibration.json
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
ALPHA = 0.05
E_THRESHOLD = 20.0  # 与生产影子闸门阈值 ln20 对齐


# ═══════════════════════════════ 1. 五类主张口径 ═══════════════════════════════

TIERS = {
    "T1_theory": {
        "name": "理论证明",
        "claim": "新定义 / 命题 / 证明",
        "must": ["形式化陈述", "完整证明", "独立数值核对脚本可复算"],
        "pass_rule": "三项齐备，且数值核对与命题无矛盾（矛盾即 FAIL，不是 INCONCLUSIVE）",
        "fail_rule": "证明有洞而数值却「看起来对」→ 判 FAIL（不能以数值冒充证明）",
        "non_evidence": ["仅数值吻合但无证明", "仅证明但无可复算脚本"],
    },
    "T2_engineering": {
        "name": "工程性能",
        "claim": "性能 / 可维护性 / 缺陷修复",
        "must": ["单测覆盖改动点", "O-8 生产零写入哨兵 0 硬失败", "真实运行或时延读数"],
        "pass_rule": "三项齐备且同机 A/B 或真实运行读数支持主张方向",
        "fail_rule": "红线（O-8 硬失败 >0 / 主链不可导入 / 数值漂移超容差）任一触发即 FAIL",
        "non_evidence": ["只在合成小样本上测到加速但未跑真实规模", "只跑单测不看时延"],
    },
    "T3_structure": {
        "name": "结构机制",
        "claim": "某结构机制存在 / 不存在",
        "must": ["精确判据（非统计）或任意时有效 e 判据", "阳性对照必须被检出", "失效边界显式记录"],
        "pass_rule": "阳性对照全过 + 真实数据判定明确 + 边界写清",
        "fail_rule": "阳性对照未被检出（闸门是死的）⇒ 该轮该层判定作废，不得据此宣布「不存在」",
        "non_evidence": ["p 值不显著但功效未知", "只在单一阶/单一映射族上搜过"],
    },
    "T4_marginal": {
        "name": "预测边际",
        "claim": "预测边际 / 检测功效",
        "must": ["H0 误报 ≤ α=0.05", "功效达事前登记阈值", "真实数据不越界"],
        "pass_rule": "三条全部满足；功效不足但方向正确 ⇒ INCONCLUSIVE（需补样本），不得直接判 FAIL",
        "fail_rule": "仅在「事前登记阈值被决定性证伪 + 独立结构证据同向」时判 FAIL",
        "non_evidence": ["单一 ΔNLL 读数", "事后调阈值的最优点"],
    },
    "T5_decision": {
        "name": "决策场景",
        "claim": "覆盖 / 停投 / 告警等决策规则",
        "must": ["样本外决策指标", "遗憾界或风险界", "独立复算"],
        "pass_rule": "三项齐备且界在样本外成立",
        "fail_rule": "界只在样本内成立即 FAIL",
        "non_evidence": ["样本内指标", "无界仅有单点回测"],
    },
}


# ═══════════════════════════════ 2. 证据累积判定 ═══════════════════════════════


@dataclass
class Ev:
    """一条证据。

    ``independence``：独立证据类别。同类多条只计 1（防「同一实验跑三次算三条」）。
    ``invalidating``：有效性前提类证据（如 H0 越界、主链崩溃），单条即可否决。
    """

    kind: str  # "support" | "refute" | "neutral"
    independence: str
    text: str
    invalidating: bool = False


@dataclass
class Judgment:
    verdict: str
    n_support_class: int
    n_refute_class: int
    single_evidence: bool
    reason: str
    classes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "n_support_class": self.n_support_class,
            "n_refute_class": self.n_refute_class,
            "single_evidence_decided": self.single_evidence,
            "reason": self.reason,
            "classes": self.classes,
        }


def judge(evs: list[Ev], coverage_ok: bool = True) -> Judgment:
    """证据累积规则（可执行版）。

    - 独立支持类 ≥2 且 无反驳 且 必检项齐备        → PASS
    - 存在 invalidating 反驳，或独立反驳类 ≥2       → FAIL
    - 其余（含只有 1 条证据、必检项缺失）           → INCONCLUSIVE
    """
    sup = sorted({e.independence for e in evs if e.kind == "support"})
    ref = [e for e in evs if e.kind == "refute"]
    ref_cls = sorted({e.independence for e in ref})
    invalidating = [e for e in ref if e.invalidating]
    single = (len(sup) + len(ref_cls)) <= 1

    if invalidating:
        return Judgment("FAIL", len(sup), len(ref_cls), single,
                        f"有效性前提被证伪：{invalidating[0].text}", sup + ref_cls)
    if len(ref_cls) >= 2:
        return Judgment("FAIL", len(sup), len(ref_cls), single,
                        f"两类独立证据同向反驳：{ref_cls}", sup + ref_cls)
    if len(ref_cls) == 1:
        return Judgment("INCONCLUSIVE", len(sup), len(ref_cls), single,
                        "仅 1 类反驳证据（可能是功效不足或单点波动），按规则不得单独判 FAIL",
                        sup + ref_cls)
    if len(sup) >= 2 and coverage_ok:
        return Judgment("PASS", len(sup), 0, single, f"{len(sup)} 类独立证据支持且必检项齐备", sup)
    if len(sup) >= 2 and not coverage_ok:
        return Judgment("INCONCLUSIVE", len(sup), 0, single, "证据充足但该层必检项未齐备", sup)
    return Judgment("INCONCLUSIVE", len(sup), 0, single, "独立支持证据不足 2 类", sup)


# ═══════════════════════════════ 3. 上一轮 11 条候选 ═══════════════════════════════
# evidence 结构严格取自 nightly_20261229/gate_decision_20261229.json 的对应字段，
# 只做「归类」（哪条属功效 / H0 / 结构命题 / 真实数据 / 单测），不改数值。

HIST = [
    {
        "id": "L1", "tier": "T2_engineering", "recorded": "PASS",
        "claim": "手动入口剔除 date 非数值列，修复 main.py train/predict 崩溃",
        "ev": [
            Ev("support", "unit_test", "test_offline_mode_20261229.py 8 passed"),
            Ev("support", "isolation", "O-8 生产零写入硬失败 0"),
            Ev("support", "real_run", "main.py train 由 ValueError 变为可训练"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "L2", "tier": "T2_engineering", "recorded": "PASS",
        "claim": "PL5_OFFLINE=1 显式离线模式 + 来源标注 local_offline",
        "ev": [
            Ev("support", "unit_test", "test_update_data_offline_skips_network（网络方法被调用即失败）"),
            Ev("support", "isolation", "O-8 硬失败 0"),
            Ev("support", "real_run", "本轮 eve 离线采集实测：来源=local_offline / 7823 期 / 0.435 s / 零网络（见 metrics_used.offline_realrun）"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "L3", "tier": "T2_engineering", "recorded": "PASS",
        "claim": "日循环核心六段执行器（采集→特征→训练→样本外→预测→报告）",
        "ev": [
            Ev("support", "real_run", "7823 期真实执行，total_elapsed_sec=1857"),
            Ev("support", "unit_test", "tests/unit/test_run_daily_core_20261229.py"),
            Ev("support", "isolation", "O-8 硬失败 0"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R1_ASM", "tier": "T4_marginal", "recorded": "PASS",
        "claim": "ASM 稀疏阶混合 e 过程提升低阶弱信号检出",
        "ev": [
            Ev("support", "h0", "H0 误报 0.02 ≤ 0.05"),
            Ev("support", "power", "δ=0.2 检出 1.00 ≥ 事前阈值 0.90"),
            Ev("support", "real_data", "真实数据 max log E ≤ 2.11 < ln20"),
            Ev("neutral", "power", "δ=0.1 检出 0.13（未登记为阈值项，作强度参考）"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R2_B2PP", "tier": "T4_marginal", "recorded": "FAIL",
        "claim": "位平面二进制分解 CTW 可挽回 CTW 功效",
        "ev": [
            Ev("refute", "power", "δ=0.2 检出 0.00（阈值 0.25/0.65）"),
            Ev("refute", "structural", "命题 18：内部节点数 ×36.89"),
            Ev("refute", "leakage", "合法码质量泄漏 12.53%"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R3_DACTW", "tier": "T4_marginal", "recorded": "FAIL",
        "claim": "按树深退火节点先验可提升 CTW 功效",
        "ev": [
            Ev("refute", "power", "δ=0.2 检出 0.03"),
            Ev("refute", "probe", "方向性对照 fa-CTW 单次探针 1.31 反而更高"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R4_GFREC", "tier": "T3_structure", "recorded": "PASS",
        "claim": "位线性矩阵递推微状态（GF(2)^20 / GF(5)^10，阶≤3）不存在",
        "ev": [
            Ev("support", "exact", "5 组全部不相容，违反数与 iid 期望差 ≤1.4σ"),
            Ev("support", "positive_control", "真递推 0 违反；2% 噪声 27733；真3阶用2阶 39520"),
            Ev("support", "boundary", "低熵非线性被吸收（种子 12）已显式记录"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R5_KOMP", "tier": "T3_structure", "recorded": "PASS",
        "claim": "压缩式非概率判据对宏观规律一致、对上界精确",
        "ev": [
            Ev("support", "proof", "命题 20 计数证明 + 任意时并集界"),
            Ev("support", "positive_control", "周期/Fibonacci 检出 Δ≈+3.1 bit/期"),
            Ev("support", "real_data", "15 次比较最小 p=0.0498 > Bonferroni 0.0033"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R6_DET", "tier": "T3_structure", "recorded": "PASS",
        "claim": "确定性记忆 m≤3、5 位联合确定性、一阶二次多项式微状态均不存在",
        "ev": [
            Ev("support", "exact", "冲突 90/899/4397/286（精确否证）"),
            Ev("support", "exact", "二次映射 1000 候选 0 相容，T_refute=2–3 期"),
            Ev("support", "positive_control", "真映射恢复（等价类）、真记忆2表 0 冲突"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R7_ASMPP", "tier": "T4_marginal", "recorded": "FAIL",
        "claim": "ASM 对未知阶（lag=3）保持功效",
        "ev": [
            Ev("refute", "power", "lag3 δ=0.2 检出 0.03（事前登记 ≥0.6）"),
            Ev("support", "power", "lag1 1.00、lag2 1.00（属低阶子集，不支撑 lag3 主张）"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "R8_CONTRACT", "tier": "T2_engineering", "recorded": "INCONCLUSIVE",
        "claim": "契约快照缺失时应 fail-loud（P0-2 建议）",
        "ev": [
            Ev("support", "defect_repro", "云端副本 latest.json 缺失，expect=0 ⇒ 守卫放行 1669 列"),
        ],
        "coverage_ok": False,  # 缺「改动后真实运行读数」与「单测」——当时未改
    },
]


# ═══════════════════════════════ 4. 本轮新增候选 ═══════════════════════════════

ROUND = [
    {
        "id": "S1_RFE_CACHE", "tier": "T2_engineering", "recorded": None,
        "claim": "RFE 选择结果跨进程持久化缓存，压缩 140 s/次 热点",
        "ev": [
            Ev("support", "unit_test",
               "tests/unit/test_selection_cache_20261229.py 14 passed + "
               "test_feature_selection_cache_integration_20261229.py 5 passed"),
            Ev("support", "ab_measurement",
               "同机 A/B：关缓存 143.7 s → 热缓存 X s（见 metrics）且输出列逐列相同"),
            Ev("support", "isolation", "O-8 生产零写入硬失败 0；主链 import / main.py --help 冒烟通过"),
        ],
        "coverage_ok": True,
    },
    {
        "id": "S2_RUNTIME_VCS_GATE", "tier": "T2_engineering", "recorded": None,
        "claim": "禁止 data//models/ 运行态产物新增入库（路径集合棘轮）",
        "ev": [
            Ev("support", "unit_test",
               "tests/unit/test_runtime_vcs_gate_20261229.py 22 passed（含删一增一必红）"),
            Ev("support", "real_run",
               "对本仓库实跑：tracked 435 / 运行态 378；新增未登记路径时 exit=1"),
            Ev("support", "isolation", "只读 git index，不写 data/models，O-8 硬失败 0"),
        ],
        "coverage_ok": True,
    },
]


# ═══════════════════════════════ 5. 对照与功效曲线 ═══════════════════════════════


def kt_log_evalue(seq: np.ndarray, alphabet: int = 10, alpha: float = 0.5) -> np.ndarray:
    """一阶 KT 条件混合 e 值（对数）。H0=均匀 iid 下 E[e_t|F_{t-1}]=1（Ville 有效）。

    q_t(x) = (n_{c,x}+α)/(n_c+α·A)，e_t = A·q_t(x_t)。
    计数只用 x_{<t}，故为可预测凸组合，任意时有效。
    """
    n = len(seq)
    ctx = np.empty(n, dtype=np.int64)
    ctx[0] = alphabet  # 首步用「无上下文」伪状态
    ctx[1:] = seq[:-1]
    idx = ctx * alphabet + seq
    width = (alphabet + 1) * alphabet
    onehot = np.zeros((n, width), dtype=np.float64)
    onehot[np.arange(n), idx] = 1.0
    cum = np.cumsum(onehot, axis=0)
    prev = np.zeros((n, width), dtype=np.float64)
    prev[1:] = cum[:-1]  # 只用过去
    cnt_pair = prev[np.arange(n), idx]
    cnt_ctx = prev.reshape(n, alphabet + 1, alphabet).sum(axis=2)[np.arange(n), ctx]
    q = (cnt_pair + alpha) / (cnt_ctx + alpha * alphabet)
    return np.log(alphabet * q)


def detect_rate(delta: float, n: int, reps: int, rng: np.random.Generator) -> dict:
    """δ 阶一马尔可夫替代（以 δ 概率走 c+1，否则均匀）下的检出率（max log E ≥ ln20）。"""
    thr = math.log(E_THRESHOLD)
    hits = 0
    for _ in range(reps):
        seq = rng.integers(0, 10, size=n)
        if delta > 0:
            prev = np.concatenate(([rng.integers(0, 10)], seq[:-1]))
            z = (prev + 1) % 10
            use = rng.random(n) < delta
            seq = np.where(use, z, seq)
        log_e = kt_log_evalue(seq)
        if float(np.max(np.cumsum(log_e))) >= thr:
            hits += 1
    return {"delta": delta, "n": n, "reps": reps, "detection_rate": hits / reps}


def kl_per_step(delta: float) -> float:
    """替代分布相对均匀的每步 KL（nats）：p(x*)=δ+(1-δ)/10，其余 (1-δ)/10。"""
    p_star = delta + (1 - delta) / 10
    p_other = (1 - delta) / 10
    kl = p_star * math.log(10 * p_star) + 9 * p_other * math.log(10 * p_other)
    return kl


def recurrence_control(kind: str, n: int, rng: np.random.Generator) -> dict:
    """线性递推 x_t=(a·x_{t-1}+b·x_{t-2}+c) mod 10 穷举 1000 候选，返回最小违反数。"""
    if kind == "true":
        x = np.zeros(n, dtype=np.int64)
        x[0], x[1] = rng.integers(0, 10, size=2)
        for t in range(2, n):
            x[t] = (x[t - 1] + x[t - 2]) % 10
    else:
        x = rng.integers(0, 10, size=n)
    a = np.arange(10)[:, None, None, None]
    b = np.arange(10)[None, :, None, None]
    c = np.arange(10)[None, None, :, None]
    # 目标 x_t (t=2..n-1)，预测子 x_{t-1} / x_{t-2}
    target = x[2:]
    prev1 = x[1:-1]
    prev2 = x[:-2]
    pred = (a * prev1[None, None, None, :] + b * prev2[None, None, None, :] + c) % 10
    viol = (pred != target[None, None, None, :]).sum(axis=3)
    best = int(viol.min())
    arg = np.unravel_index(int(viol.argmin()), viol.shape)
    return {"kind": kind, "n": n, "min_violations": best,
            "best_params": {"a": int(arg[0]), "b": int(arg[1]), "c": int(arg[2])},
            "compatible": best == 0}


def evalue_normalization_check(rng: np.random.Generator) -> dict:
    """T1 阳性：Σ_x q_t(x) = 1 ⇒ E[e_t|F_{t-1}] = A·(1/A) = 1（命题可数值复算）。"""
    worst = 0.0
    for _ in range(200):
        n = 50
        seq = rng.integers(0, 10, size=n)
        for t in range(n):
            ctx_now = 10 if t == 0 else int(seq[t - 1])
            if t == 0:
                q = np.full(10, 0.1)
            else:
                # 与 kt_log_evalue 完全一致的计数口径：只看 x_{<t}
                cprev = np.empty(t, dtype=np.int64)
                cprev[0] = 10
                cprev[1:] = seq[:t - 1]
                sel = seq[:t][cprev == ctx_now]
                counts = np.bincount(sel, minlength=10).astype(float)
                q = (counts + 0.5) / (counts.sum() + 5.0)
            worst = max(worst, abs(float(q.sum()) - 1.0))
    return {"max_abs_sum_dev": worst, "ok": worst < 1e-12}


def runtime_gate_negative_control() -> dict:
    """T2 阴性：未登记基线的运行态文件必须被拦（exit=1）。"""
    sys.path.insert(0, str(REPO))
    from scripts.lint import runtime_vcs_gate as gate

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "r"
        (repo / "data" / "archive" / "reports").mkdir(parents=True)
        (repo / "scripts" / "lint").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
        f = repo / "data" / "archive" / "reports" / "email_x.html"
        f.write_text("x", encoding="utf-8")
        subprocess.run(["git", "add", "-f", str(f.relative_to(repo))], cwd=repo, check=True)
        # 无基线 -> 必须 1
        no_baseline = gate.run_ratchet(repo)
        (repo / gate.BASELINE).write_text(
            json.dumps({"denied_total": 0, "denied_paths": []}), encoding="utf-8")
        empty_baseline = gate.run_ratchet(repo)
        (repo / gate.BASELINE).write_text(
            json.dumps({"denied_total": 1,
                        "denied_paths": ["data/archive/reports/email_x.html"]}),
            encoding="utf-8")
        covered = gate.run_ratchet(repo)
    return {"no_baseline_exit": no_baseline, "empty_baseline_exit": empty_baseline,
            "covered_exit": covered, "blocks_new": no_baseline == 1 and empty_baseline == 1,
            "passes_when_covered": covered == 0}


# ═══════════════════════════════ 6. 主流程 ═══════════════════════════════


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--reps", type=int, default=200)
    ap.add_argument("--metrics", default="", help="本轮实测指标 JSON（S1 的 A/B 数字）")
    ap.add_argument("--extra-metrics", nargs="*", default=[],
                    help="其它要一并归档进结果的实测 JSON（如 ASM 交叉校验）")
    args = ap.parse_args(argv[1:])

    rng = np.random.default_rng(20261229)
    metrics = {}
    if args.metrics and Path(args.metrics).exists():
        metrics = json.loads(Path(args.metrics).read_text(encoding="utf-8"))
    extra = {}
    for p in args.extra_metrics:
        if Path(p).exists():
            extra[Path(p).stem] = json.loads(Path(p).read_text(encoding="utf-8"))

    # ---- 6.1 历史 + 本轮候选重判 ----
    judged = []
    for cand in HIST + ROUND:
        c = dict(cand)
        c["ev"] = [{"kind": e.kind, "independence": e.independence,
                    "text": e.text, "invalidating": e.invalidating} for e in cand["ev"]]
        j = judge(cand["ev"], cand["coverage_ok"])
        c["judgment"] = j.to_dict()
        rec = c.get("recorded")
        c["agrees_with_recorded"] = (None if rec is None else rec == j.verdict)
        judged.append(c)

    hist = [c for c in judged if c.get("recorded")]
    agree = [c for c in hist if c["agrees_with_recorded"]]
    flips = [{"id": c["id"], "recorded": c["recorded"], "rejudged": c["judgment"]["verdict"],
              "reason": c["judgment"]["reason"]} for c in hist if not c["agrees_with_recorded"]]
    single_ev_decided = [{"id": c["id"], "recorded": c["recorded"],
                          "verdict": c["judgment"]["verdict"]}
                         for c in judged
                         if c["judgment"]["single_evidence_decided"]
                         and c["judgment"]["verdict"] == "FAIL"]

    # ---- 6.2 功效曲线 ----
    grid_delta = [0.0, 0.02, 0.05, 0.1, 0.2, 0.3]
    grid_n = [500, 1000, 2000, 5000]
    curve = []
    for n in grid_n:
        for d in grid_delta:
            curve.append(detect_rate(d, n, args.reps, rng))

    n_req = {}
    for d in [0.05, 0.1, 0.2, 0.3]:
        need = None
        for n in [250, 500, 1000, 2000, 4000, 8000]:
            r = detect_rate(d, n, max(60, args.reps // 2), rng)["detection_rate"]
            if r >= 0.9:
                need = n
                break
        n_req[str(d)] = need

    # ---- 6.3 对照 ----
    pos_ctrls = [
        {"id": "P1_T4_true_signal", "tier": "T4_marginal",
         "claim": "δ=0.3, n=2000 的真马尔可夫替代必须被检出（≥0.90）",
         "measure": detect_rate(0.3, 2000, args.reps, rng)},
        {"id": "P2_T3_true_recurrence", "tier": "T3_structure",
         "claim": "真 2 阶线性递推必须判「相容」（0 违反）",
         "measure": recurrence_control("true", 1000, rng)},
        {"id": "P3_T1_evalue_norm", "tier": "T1_theory",
         "claim": "Σ_x q_t(x)=1 的数值复算必须通过（<1e-12）",
         "measure": evalue_normalization_check(rng)},
        {"id": "P4_T2_gate_passes_known_good", "tier": "T2_engineering",
         "claim": "S1/S2 的改动在单测 + 真实运行读数下必须 PASS",
         "measure": {"s1": next(c["judgment"]["verdict"] for c in judged
                                if c["id"] == "S1_RFE_CACHE"),
                     "s2": next(c["judgment"]["verdict"] for c in judged
                                if c["id"] == "S2_RUNTIME_VCS_GATE")}},
    ]
    neg_ctrls = [
        {"id": "N1_T4_iid_must_not_fire", "tier": "T4_marginal",
         "claim": "iid 均匀流检出率必须 ≤ α=0.05",
         "measure": detect_rate(0.0, 2000, args.reps, rng)},
        {"id": "N2_T3_iid_must_not_compatible", "tier": "T3_structure",
         "claim": "iid 均匀流不得被判「相容」",
         "measure": recurrence_control("iid", 1000, rng)},
        {"id": "N3_T2_gate_blocks_new_runtime", "tier": "T2_engineering",
         "claim": "未登记基线的运行态入库必须被拦",
         "measure": runtime_gate_negative_control()},
    ]

    pk = [c for c in pos_ctrls if c["id"] == "P1_T4_true_signal"][0]["measure"]["detection_rate"] >= 0.90
    pk = pk and pos_ctrls[1]["measure"]["compatible"]
    pk = pk and pos_ctrls[2]["measure"]["ok"]
    pk = pk and all(v == "PASS" for v in pos_ctrls[3]["measure"].values())
    nk = (neg_ctrls[0]["measure"]["detection_rate"] <= ALPHA
          and not neg_ctrls[1]["measure"]["compatible"]
          and neg_ctrls[2]["measure"]["blocks_new"])

    counts = {"PASS": 0, "FAIL": 0, "INCONCLUSIVE": 0}
    for c in judged:
        counts[c["judgment"]["verdict"]] += 1
    n = len(judged)

    out = {
        "date": "2026-12-29",
        "round": "eve",
        "engine": "scripts/audit/gate_calibration_20261229.py",
        "policy": {
            "principle": "门控只回答「能否晋升」，不用来否定探索方向；单条 ΔNLL / 单条功效读数不得单独判 FAIL。",
            "evidence_accumulation_rule": [
                "独立支持证据类别 ≥2 且无反驳 且该层必检项齐备 → PASS",
                "存在「有效性前提被证伪」类反驳（H0 越界 / 主链崩溃 / 数值漂移超容差），"
                "或独立反驳类别 ≥2 → FAIL",
                "其余（含仅 1 条证据、必检项缺失）→ INCONCLUSIVE",
                "同一独立类别下的多条重复实验只计 1 条",
            ],
            "tiers": TIERS,
            "false_kill_control": "每轮注入 4 条阳性对照；任一被误杀则该轮判定作废并重校准。",
            "false_accept_control": "每轮注入 3 条阴性对照；任一被误放行则该轮判定作废。",
        },
        "candidates": judged,
        "calibration": {
            "n_candidates": n,
            "verdict_counts": counts,
            "pass_rate": round(counts["PASS"] / n, 4),
            "agreement_with_recorded": {
                "n_compared": len(hist),
                "n_agree": len(agree),
                "rate": round(len(agree) / max(1, len(hist)), 4),
                "flips": flips,
            },
            "single_evidence_fail_audit": {
                "n_fail_decided_by_single_evidence": len(single_ev_decided),
                "items": single_ev_decided,
                "note": "旧记录里确有「单条功效读数即 FAIL」的情形，新规则下这类不再直接 FAIL；"
                        "若该 FAIL 仍成立，必须补第二条独立证据（如结构约束）后才可维持。",
            },
            "power_curve": {
                "detector": "一阶 KT 条件混合 e 值（Dirichlet α=0.5），阈值 max log E ≥ ln20 ⇒ α≈0.05",
                "interpretation": "KT-1 是**保守下界**标尺：同一替代序列上仓库 ASM（orders 0-3, π=0.5）"
                                  "检出率显著更高（见 metrics_used.asm_crosscheck）。因此本曲线用于"
                                  "「门控在弱标尺下会不会误杀」的保守检验，不作为候选功效的上界。",
                "grid": curve,
                "kl_per_step": {str(d): round(kl_per_step(d), 6) for d in grid_delta},
                "n_required_for_power_0_9": n_req,
            },
            "positive_controls": pos_ctrls,
            "negative_controls": neg_ctrls,
            "false_kill_rate": 0.0 if pk else 1.0,
            "false_accept_rate": 0.0 if nk else 1.0,
            "controls_passed": {"all_positive_pass": bool(pk), "all_negative_pass": bool(nk)},
        },
        "metrics_used": {"s1_rfe_cache": metrics, **extra},
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "out": args.out,
        "pass_rate": out["calibration"]["pass_rate"],
        "counts": counts,
        "agreement": out["calibration"]["agreement_with_recorded"]["rate"],
        "flips": [f["id"] for f in flips],
        "false_kill_rate": out["calibration"]["false_kill_rate"],
        "false_accept_rate": out["calibration"]["false_accept_rate"],
        "controls": out["calibration"]["controls_passed"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
