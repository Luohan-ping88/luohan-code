"""自动特征学习引擎（客户诉求：自动发现新特征 + 甄别无效特征）。

设计原则（与项目铁律一致）：
1. 绝不生成伪信号：PL5 未显出可拒绝 i.i.d. 的证据（|r|<0.03，Top-8≈0.80 效验基线，FDR 全 0——证据状态，非「已证实为 i.i.d.」）。
   任何"新发现特征"若在零假设参照（合成均匀序列）上检出"预测力"，必是过拟合/假阳性。
2. 三重门控（仅模块 2 使用）：FDR-BH + 置换检验 + 样本外增益门，且默认关闭，过门才启用。
3. 复用成熟契约：无效特征甄别复用 decorrelate 的 JSON 掩码 + is_*_active() 列级开关机制，
   保证训练/预测特征契约一致（避免特征集错配）。
4. 解耦持久化：与 applied_strategy_weights.json 同一思路——产出文件落地，engineer/自学习读取应用，
   不侵入生产主路径热代码。

默认全关（config feature_auto_learning.* = false），配置开启 + 过门才落地。22:00 新周期加载生效。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.features.auto_feature_learner")

ROOT = Path(__file__).resolve().parent.parent.parent.parent
LOGS = ROOT / "logs"
INVALID_MASK_PATH = LOGS / "invalid_feature_mask.json"
DISCOVERIES_PATH = LOGS / "auto_feature_discoveries.json"

# 永不被甄别/剔除的基础列（与 decorrelate BASIC_COLS 对齐）
PROTECTED_COLS = ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]


# ============================================================
# 模块 1：无效特征甄别（低风险，纯剔除，复用 feature_selector 投票+相关性）
# ============================================================
@dataclass
class InvalidFeatureReport:
    invalid_features: list[str]
    reason: dict[str, list[str]] = field(default_factory=dict)
    vote_scores: dict[str, float] = field(default_factory=dict)
    removed_correlated: list[list[str]] = field(default_factory=list)
    created_at: str = ""


def run_invalid_feature_detection(
    X: pd.DataFrame,
    y: pd.Series | None = None,
    vote_score_bottom_frac: float = 0.20,
    correlation_threshold: float = 0.95,
    write_mask: bool = True,
) -> InvalidFeatureReport:
    """甄别无效特征并持久化 mask。

    复用 feature_selector.MultiMethodFeatureSelector 的投票得分与相关性剪枝结果：
    - 后 20% 低 vote_score 且被相关性剪枝剔除的特征 → 判定 invalid
    - 纯剔除，不引入任何新特征，不会制造伪信号

    Args:
        X: 特征矩阵（训练层产出，已含全部候选特征列）
        y: 目标（可选；若提供则参与投票计算，否则用纯相关性判定）
        vote_score_bottom_frac: 低分阈值（后 N%）
        correlation_threshold: 高相关剪枝阈值
        write_mask: 是否写入 invalid_feature_mask.json（默认 True；观测模式可 False）

    Returns:
        InvalidFeatureReport
    """
    from .feature_selector import MultiMethodFeatureSelector

    feature_cols = [c for c in X.columns if c not in PROTECTED_COLS]
    if len(feature_cols) < 10:
        logger.warning("[InvalidDetector] 特征数过少，跳过甄别")
        return InvalidFeatureReport(invalid_features=[], created_at=_now())

    invalid: list[str] = []
    reason: dict[str, list[str]] = {"low_vote_and_correlated": [], "correlated_only": []}
    vote_scores: dict[str, float] = {}
    removed_correlated: list[list[str]] = []

    try:
        if y is not None and len(feature_cols) >= 5:
            selector = MultiMethodFeatureSelector(
                methods=["rf", "mi", "rfe", "chi2"],
                correlation_threshold=correlation_threshold,
                exclude_cols=PROTECTED_COLS,
            )
            selector.fit(X[feature_cols].fillna(0), y)
            vote_scores = selector.vote_scores
            removed_correlated = [list(p) for p in selector._removed_correlated]

            # 后 N% 低分
            sorted_by_vote = sorted(vote_scores.items(), key=lambda kv: kv[1])
            n_bottom = max(1, int(len(sorted_by_vote) * vote_score_bottom_frac))
            bottom_set = {f for f, _ in sorted_by_vote[:n_bottom]}

            # 被相关性剪枝的特征名集合（pair 中第 2 个）
            corr_removed_set = {p[1] for p in removed_correlated}

            for f in sorted_by_vote:
                fname = f[0]
                if fname in bottom_set and fname in corr_removed_set:
                    invalid.append(fname)
                    reason["low_vote_and_correlated"].append(fname)
                elif fname in corr_removed_set:
                    # 仅高冗余但投票不低：记录但不直接判 invalid（保守）
                    reason["correlated_only"].append(fname)
        else:
            # 无 y：纯相关性判定（退化模式，仅作观测）
            corr = X[feature_cols].corr(method="pearson").abs()
            upper = corr.where(np.triu(np.ones(corr.shape), k=1).astype(bool))
            drops = [c for c in upper.columns if upper[c].max() >= correlation_threshold]
            invalid.extend(drops)
            reason["correlated_only"].extend(drops)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[InvalidDetector] 甄别失败（非阻断）: {e}")
        return InvalidFeatureReport(invalid_features=[], created_at=_now())

    # 永远保护基础列
    invalid = [f for f in invalid if f not in PROTECTED_COLS]

    report = InvalidFeatureReport(
        invalid_features=invalid,
        reason=reason,
        vote_scores=vote_scores,
        removed_correlated=removed_correlated,
        created_at=_now(),
    )
    if write_mask and invalid:
        _save_invalid_mask(report)
    elif write_mask:
        # 即使无 invalid 也写空 mask，保证契约稳定（训练/预测读到空名单）
        _save_invalid_mask(report)
    logger.info(f"[InvalidDetector] 甄别完成: {len(invalid)} 个无效特征 {invalid}")
    return report


def _save_invalid_mask(report: InvalidFeatureReport) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": "1.0",
        "invalid_features": report.invalid_features,
        "reason": report.reason,
        "n_invalid": len(report.invalid_features),
        "created_at": report.created_at,
    }
    from src.core.utils.atomic_io import atomic_write_json
    atomic_write_json(INVALID_MASK_PATH, payload)
    logger.info(f"[InvalidDetector] mask 已写入: {INVALID_MASK_PATH}")


def load_invalid_mask() -> dict | None:
    """读取无效特征 mask（与 load_decorrelate_mask 同契约）。"""
    if not INVALID_MASK_PATH.exists():
        return None
    try:
        return json.loads(INVALID_MASK_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[InvalidDetector] mask 读取失败: {e}")
        return None


def get_invalid_features() -> list[str]:
    """返回当前无效特征名单（训练/预测共用）。"""
    m = load_invalid_mask()
    if not m:
        return []
    return list(m.get("invalid_features", []))


# ============================================================
# 模块 2：自动特征发现引擎（高风险，仅观测，必须过三门）
# ============================================================
@dataclass
class CandidateResult:
    name: str
    transform_type: str
    pos: str = "all"  # 【P2-10 第十四轮】评估目标位置（按位置分别评估，不再池化）
    fdr_q: float = 1.0
    perm_p: float = 1.0
    oos_lift_pp: float = 0.0
    oos_lift_se_pp: float = 0.0  # 【P2-10 第十五轮】5-fold 确认层的均值标准误(pp)
    passed: bool = False
    note: str = ""


class CandidateGenerator:
    """候选变换模板（纯函数、严格 past-only：预测当期时当期开奖未知）。

    【P2-10 第十四轮 2026-12-03 缺陷③修复】PL5 五个位置数字同时开奖，预测任一
    位置时当期所有数字均未知。因此所有候选只允许使用 t 之前的数据：
    滞后(shift k≥1) 天然 past-only；滚动/差分/交互原实现含当期值（泄漏），
    统一先 shift(1) 再计算。生成的是"候选特征"——须经 SignificanceGate 检验，
    绝不自动进训练。
    """

    @staticmethod
    def generate_candidates(df: pd.DataFrame, max_candidates: int = 60) -> list[pd.DataFrame]:
        """生成一组候选特征 DataFrame（每列一个候选变换）。

        模板：滞后 / 滚动统计 / 差分 / 位置交互 / 周期谐波 / 分位。
        所有变换仅用 t 之前的数据（严格 past-only，不含当期开奖——预测当期时
        当期所有位置数字均未知）。
        """
        cands: list[pd.DataFrame] = []
        pos_cols = [c for c in ["wan", "qian", "bai", "shi", "ge"] if c in df.columns]
        if not pos_cols:
            return cands

        arr = df[pos_cols].astype(float)
        for pos in pos_cols:
            s = arr[pos]
            # 滞后
            for k in (1, 2, 3, 5):
                col = s.shift(k)
                cands.append(pd.DataFrame({f"cand_lag_{pos}_{k}": col}, index=df.index))
            # 滚动统计（shift(1) 后开窗：窗口只含 <t 的数据，不含当期）
            for w in (5, 10, 20):
                s_past = s.shift(1)
                cands.append(
                    pd.DataFrame({f"cand_rollmean_{pos}_{w}": s_past.rolling(w).mean()}, index=df.index)
                )
                cands.append(
                    pd.DataFrame({f"cand_rollstd_{pos}_{w}": s_past.rolling(w).std()}, index=df.index)
                )
            # 差分（shift(1)：t-1 与 t-2 之差，不含当期）
            cands.append(pd.DataFrame({f"cand_diff_{pos}": s.diff().shift(1)}, index=df.index))
            cands.append(pd.DataFrame({f"cand_diff2_{pos}": s.diff().diff().shift(1)}, index=df.index))

        # 位置交互（差值/和；shift(1) 仅用过去一期——当期开奖未知）
        for i in range(len(pos_cols)):
            for j in range(i + 1, len(pos_cols)):
                a, b = pos_cols[i], pos_cols[j]
                cands.append(
                    pd.DataFrame(
                        {f"cand_inter_diff_{a}_{b}": (arr[a] - arr[b]).shift(1)}, index=df.index
                    )
                )
                cands.append(
                    pd.DataFrame(
                        {f"cand_inter_sum_{a}_{b}": (arr[a] + arr[b]).shift(1)}, index=df.index
                    )
                )

        # 周期谐波（低频扫描）
        if "period" in df.columns:
            t = pd.to_numeric(df["period"], errors="coerce").astype(float)
            for freq in (7.0, 30.0, 365.0):
                cands.append(
                    pd.DataFrame({f"cand_harm_sin_{int(freq)}": np.sin(2 * np.pi * t / freq)},
                                 index=df.index)
                )

        # 截断到上限（避免爆炸）
        return cands[:max_candidates]


class SignificanceGate:
    """三重门控：FDR-BH + 置换检验 + 样本外增益门。

    任何候选特征必须同时通过三门，才能在 auto_feature_discovery=true 时被启用。
    基线持平态下所有候选应被拦截（验证无伪信号逃逸）。
    """

    def __init__(
        self,
        fdr_q_threshold: float = 0.05,
        permutation_p: float = 0.01,
        oos_lift_pp: float = 0.5,
        n_perm: int = 200,
        seed: int = 20260824,
    ):
        self.fdr_q_threshold = fdr_q_threshold
        self.permutation_p = permutation_p
        self.oos_lift_pp = oos_lift_pp
        self.n_perm = n_perm
        self.seed = seed

    def evaluate(
        self,
        base_X: pd.DataFrame,
        candidate: pd.Series,
        y: pd.Series,
        pos: str,
        k: int = 8,
    ) -> CandidateResult:
        """评估单个候选特征对指定位置 Top-k 命中率的边际增益。

        三阶段（性能优化，避免生产日循环卡死）：
          - 阶段 A1（快速初筛）：70/30 单 split，base+cand vs base 精度差未达
            oos_lift_pp 阈值 → 直接判噪声候选（基线持平态下绝大多数在此被拦）。
          - 阶段 A2（【P2-10 第十五轮 2026-12-03】多折确认）：仅初筛过门槛者，
            跑 5-fold StratifiedKFold 重复测量增益，记录均值±SE（写入
            oos_lift_pp / oos_lift_se_pp）。判据 = 均值 ≥ 阈值 且 均值-2×SE > 0，
            拦截"单 split 侥幸过线、多折不可复现"的噪声点估计。
          - 阶段 B（置换检验）：对 A2 存活者，在单 split 上做置换检验确认增益
            非随机（带早停护栏；对照的是单 split 增益，与 A2 互为独立证据）。
        FDR-BH 在函数外批量校正（第十五轮起为全假设族）。
        """
        from lightgbm import LGBMClassifier  # type: ignore
        from sklearn.model_selection import StratifiedKFold, train_test_split

        name = candidate.name or "cand_unnamed"
        res = CandidateResult(name=name, transform_type="auto", pos=pos)

        try:
            y_pos = y if y.dtype != object else y.astype(int)
            cand_arr = candidate.fillna(0).values.reshape(-1, 1)
            base_arr = base_X.fillna(0).values
            y_arr = y_pos.values

            Xtr, Xte, ytr, yte, cand_tr, cand_te = train_test_split(
                base_arr, y_arr, cand_arr, test_size=0.3, random_state=self.seed,
                stratify=y_arr,
            )

            def _fit_score(X_train, y_train, X_test, y_test) -> float:
                clf = LGBMClassifier(n_estimators=40, num_leaves=15, learning_rate=0.05,
                                     n_jobs=1, verbosity=-1)
                clf.fit(X_train, y_train)
                return float(clf.score(X_test, y_test))

            # 阶段 A1：单 split 初筛（候选同步切分，长度一致）
            base_acc = _fit_score(Xtr, ytr, Xte, yte)
            cand_acc = _fit_score(np.hstack([Xtr, cand_tr]), ytr, np.hstack([Xte, cand_te]), yte)
            gain = cand_acc - base_acc
            res.oos_lift_pp = round(gain * 100.0, 4)

            # A1 初筛：增益未达 OOS 阈值 => 直接判噪声候选，跳过后续（省时）
            if res.oos_lift_pp < self.oos_lift_pp:
                res.note = f"未过OOS增益门(噪声候选, lift={res.oos_lift_pp:.3f}pp)"
                return res

            # 阶段 A2：5-fold 多折确认（均值±SE；判据 均值≥阈值 且 均值-2×SE>0）
            try:
                skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=self.seed)
                x_full = np.hstack([base_arr, cand_arr])
                diffs = []
                for tr_idx, te_idx in skf.split(base_arr, y_arr):
                    b = _fit_score(base_arr[tr_idx], y_arr[tr_idx],
                                   base_arr[te_idx], y_arr[te_idx])
                    c = _fit_score(x_full[tr_idx], y_arr[tr_idx],
                                   x_full[te_idx], y_arr[te_idx])
                    diffs.append(c - b)
                d = np.asarray(diffs, dtype=float)
                mean_gain = float(d.mean())
                se = float(d.std(ddof=1) / np.sqrt(len(d))) if len(d) > 1 else 0.0
                res.oos_lift_pp = round(mean_gain * 100.0, 4)
                res.oos_lift_se_pp = round(se * 100.0, 4)
                if mean_gain * 100.0 < self.oos_lift_pp or (mean_gain - 2.0 * se) <= 0.0:
                    res.note = (f"未过多折OOS确认(均值={res.oos_lift_pp:.3f}pp, "
                                f"SE={res.oos_lift_se_pp:.3f}pp, 单split初筛={gain * 100.0:.3f}pp)")
                    return res
            except ValueError as e:
                # 小样本/类数不足导致分层折失败 → 保守沿用单 split 证据继续阶段 B
                res.note = f"多折确认跳过({e}), 沿用单split证据; "

            # 阶段 B：置换检验（带早停护栏）
            rng = np.random.default_rng(self.seed)
            n_exceed = 0
            n_done = 0
            for _ in range(self.n_perm):
                perm_tr = rng.permutation(cand_tr.ravel()).reshape(-1, 1)
                perm_te = rng.permutation(cand_te.ravel()).reshape(-1, 1)
                perm_acc = _fit_score(np.hstack([Xtr, perm_tr]), ytr, np.hstack([Xte, perm_te]), yte)
                n_done += 1
                if perm_acc - base_acc >= gain:
                    n_exceed += 1
                if n_done >= 20 and (n_exceed / n_done) >= self.permutation_p:
                    break
            perm_p_est = n_exceed / n_done
            res.perm_p = round(float(perm_p_est), 4)

            # 初步通过（FDR 在批量层做，第十五轮起为全假设族）
            if res.perm_p < self.permutation_p:
                res.passed = True
                res.note = "通过置换门+多折OOS确认(待全族FDR校正)"
            else:
                res.note = f"未过置换门(噪声候选, perm_p={res.perm_p:.3f}, n={n_done})"
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            res.note = f"评估失败: {e}"
        return res


def fdr_bh_correct(
    results: list[CandidateResult], q_threshold: float = 0.05
) -> list[CandidateResult]:
    """FDR-BH 多重比较校正（全假设族）。

    【第八轮 2026-12-03 门控审计】阈值参数化（原硬编码 0.05）。
    【第十四轮 2026-12-03】q 值写回结构化字段 fdr_q（原只写 note）。
    【P2-10 第十五轮 2026-12-03】族宽 m 从"仅置换过门者"扩大到**全部有效评估
    结果**（含未过 OOS 初筛者 perm_p=1.0 与评估失败者）。旧窄族是假象来源：
    415 项检验只按过门者数（m=4）校正，全族 Bonferroni 视角下无一存活（报告
    7.16 复核结论）。全族语义：q = perm_p × m_family / rank_in_family；
    未进阶段 B 的候选 perm_p 默认 1.0 → q ≥ 1 必然拦截、状态不变——只有已过
    置换门的候选可能被翻转，向后兼容。无过门者时早退（无可翻转对象）。
    """
    passed = [r for r in results if r.passed]
    if not passed:
        return results
    family = [r for r in results if r.perm_p is not None]
    family_sorted = sorted(family, key=lambda r: (r.perm_p, r.name))
    m = len(family_sorted)
    rank_of = {id(r): i for i, r in enumerate(family_sorted, start=1)}
    for r in sorted(passed, key=lambda r: r.perm_p):
        i = rank_of[id(r)]
        q = r.perm_p * m / i
        r.fdr_q = round(q, 4)
        if q < q_threshold:
            r.passed = True
            r.note = f"FDR-BH 通过(全族m={m}, q={q:.4f})"
        else:
            r.passed = False
            r.note = f"FDR-BH 拦截(全族m={m}, q={q:.4f})"
    return results


def run_auto_feature_discovery(
    df: pd.DataFrame,
    y_by_pos: dict[str, pd.Series] | None = None,
    base_feature_cols: list[str] | None = None,
    write_discoveries: bool = True,
    max_candidates: int = 30,
) -> list[CandidateResult]:
    """自动特征发现（仅观测，写 auto_feature_discoveries.json 不进训练）。

    【P2-10 第十四轮 2026-12-03 缺陷②③修复】
    - 缺陷②：旧实现把 y_by_pos 池化成 5×N 的 y_all，与 N 行 base/候选形状不匹配，
      全部候选 evaluate() 崩溃（"0 通过"是崩溃伪影）。现按位置分别评估，
      结果数 = len(y_by_pos) × 候选数，每条带 pos。
    - 缺陷③：旧实现 base=当期原始数字列（目标在特征中，直接泄漏）且与生产派生
      特征契约不符。现 base 改为"仅过去数据"的滞后参考（每个数字列 lag1..lag3，
      不含任何当期数字）。注意这是轻量参考而非完整生产特征集——候选连这个弱参考
      都超不过 0.5pp OOS 增益的话，在生产特征集上更不可能有真实增益；三门
      （置换 + FDR + OOS）仍然完整生效。

    基线持平态下，所有候选应被三门拦截（验证无伪信号逃逸）。
    配置 auto_feature_discovery=true + 过三门后，由 auto_apply 经 feature_policy.json 落地。

    Args:
        max_candidates: 候选数上限（默认 30）。生产日循环低频触发（如每周），
            控制计算预算，避免 60+ 候选 × 5 位置 × LightGBM 评估卡死训练主链。
    """
    cands = CandidateGenerator.generate_candidates(df, max_candidates=max_candidates)
    if not cands:
        return []
    # base = 仅过去数据的滞后参考（不含任何当期数字 → 无标签泄漏）
    default_digits = [c for c in ("wan", "qian", "bai", "shi", "ge") if c in df.columns]
    digit_cols = [
        c for c in (base_feature_cols if base_feature_cols else default_digits)
        if c in df.columns
    ]
    if not digit_cols:
        digit_cols = default_digits
    lag_frames: dict[str, pd.Series] = {}
    for c in digit_cols:
        s = df[c].astype(float)
        for k in (1, 2, 3):
            lag_frames[f"{c}_lag{k}"] = s.shift(k)
    base_X = pd.DataFrame(lag_frames, index=df.index)

    gate = SignificanceGate()
    results: list[CandidateResult] = []
    if y_by_pos:
        # 按位置分别评估：每个位置用同一 past-only 候选集与其自身 y 对齐
        for pos, y_pos in y_by_pos.items():
            for cand in cands:
                cand_series = cand.iloc[:, 0]
                results.append(gate.evaluate(base_X, cand_series, y_pos, pos=pos))
    else:
        # 无标签：仅记录候选，标记 pending
        for cand in cands:
            results.append(CandidateResult(name=list(cand.columns)[0], transform_type="auto",
                                           note="无标签, 仅候选记录"))

    results = fdr_bh_correct(results, q_threshold=gate.fdr_q_threshold)
    passed = [r for r in results if r.passed]
    n_pos = len(y_by_pos) if y_by_pos else 0
    logger.info(
        f"[AutoDiscovery] 按位置评估 {n_pos} 位置 x {len(cands)} 候选 = {len(results)} 项, "
        f"过三门 {len(passed)} 个 (基线持平态应为 0, 验证无伪信号逃逸)"
    )
    if write_discoveries:
        _save_discoveries(results)
    return results


def _save_discoveries(results: list[CandidateResult]) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": "1.0",
        "created_at": _now(),
        "n_candidates": len(results),
        "n_passed": len([r for r in results if r.passed]),
        "candidates": [
            {
                "name": r.name,
                "transform_type": r.transform_type,
                "pos": r.pos,
                "fdr_q": r.fdr_q,
                "perm_p": r.perm_p,
                "oos_lift_pp": r.oos_lift_pp,
                "oos_lift_se_pp": r.oos_lift_se_pp,
                "passed": r.passed,
                "note": r.note,
            }
            for r in results
        ],
    }
    from src.core.utils.atomic_io import atomic_write_json
    atomic_write_json(DISCOVERIES_PATH, payload)
    logger.info(f"[AutoDiscovery] 候选已写入: {DISCOVERIES_PATH}")


def load_discoveries() -> dict | None:
    if not DISCOVERIES_PATH.exists():
        return None
    try:
        return json.loads(DISCOVERIES_PATH.read_text(encoding="utf-8"))
    except Exception:  # 边界统一捕获全部异常（兜底）
        return None


def get_passed_discoveries() -> list[str]:
    """返回过三门的候选特征名（供 auto_apply 落地）。"""
    d = load_discoveries()
    if not d:
        return []
    return [c["name"] for c in d.get("candidates", []) if c.get("passed")]


def _now() -> str:
    return now_utc8().isoformat(timespec="seconds")
