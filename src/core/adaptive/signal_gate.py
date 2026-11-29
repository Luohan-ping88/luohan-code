"""src/core/adaptive/signal_gate.py

逐期信号门控 / 选择性预测 (selective prediction) —— 用户 2026-08-14 定稿范式。

核心思想: lottery 序列 = 多数期未显出可拒绝零假设的证据 + 少数期可能存在局部时效性结构（检验与感知分离，感知走 LSK）
(regime / 异常 / 模式重现)。智能模型应先判断「这期有没有信号」, 仅对
信号期高置信输出并加权 top-N, 对其余期诚实标注「无信号 / 低置信」。

本模块实现四块:
  A. SignalDetector        : 基于开奖前合法可得的 6 模型分布, 计算逐期信号分 s∈[0,1]
                             (无泄漏: 全部来自预测时已有的模型输出, 不含开奖后信息)
  B. 条件化门控检验       : 历史中 s>阈值的子集上, top-N 命中率是否显著 > 基线(0.80)
                             (walk-forward + 二项检验 + max-statistic 门 / 参数化 bootstrap;
                              legacy 回滚口径: FDR-BH + 标签置换双门)
  C. 选择性策略           : 高信号期提升/信任 top-N (锐化概率、标注 high conviction);
                             低信号期标注 low/none
  D. 新成功指标           : 覆盖度 ↔ 标记子集命中率, 落盘 logs/signal_gate_ledger.jsonl

【2026-10-24 门控口径变更·客户拍板】默认门控由「双门取交」改为**单一 max-statistic 门**：
  旧双门（gate1 = 25 格 FDR-BH 对绝对基线 0.8；gate2 = 最优格子集内标签置换）
  检验的是**两个不同的零假设**，取交后 α_eff 实测塌到 0.67%（名义 5%），
  5pp 功效 ≈ 0.00–0.04 —— α 偏低与功效损失同源。
  新默认（``gate_mode="max"``）：统计量 = 网格标准化超额的 max，
  零分布 = 参数化 bootstrap（hit ~ Bernoulli(baseline)，与 score 独立），
  ``p_max = (0.5+#{null>obs}+0.5*#{null==obs})/(1+n_sim)``（mid-p：并列折半），
  ``edge_detected = p_max < alpha``。
  为什么用 mid-p：max_z 离散（n=82 时相邻取值间距 ~0.11σ），零分布与观测量并列率 ~7%；
  若把并列全计在拒绝侧，FPR 实测仅 3.3%（CI 不含 5%）⇒ α_eff 打折、功效白白损失。
  QA 实测 mid-p 下 FPR = 0.0550，Wilson 95% CI [0.0366, 0.0819] 覆盖名义 5%。
  旧口径保留为 ``gate_mode="legacy"`` 供回滚（逐字段一致）。
  语义边界不变：verdict 仍是**准入闸门**（BELOW_GATE ≠ 判死），不回溯否决局部模式。

【2026-09-10 语义限定·客户范式修订】
  本模块的 verdict 是**准入闸门**，不是真伪判官，也不是回溯否决器：
  - 旧口径「未通过即判死」的准确含义是**未达准入门 → 不提权**：不据此提权、
    不纳入可信集、不锐化；
  - **不表示**该信号被判定为噪声或伪信号；
  - **不得**用于回溯否决「仅对当前开奖趋势有效」的局部模式。
    局部模式只看**条件分布与波动范围**：src/core/analysis/local_state_kinetics.py。
"""

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import math
import os
import time
from typing import Any

import numpy as np

from src.core.config import DATA_DIR, LOGS_DIR, MODELS_DIR
from src.core.evaluation.walkforward_evaluator import (
    BASELINE,
    POSITIONS,
    binomial_two_sided_p,
    fdr_bh,
)
from src.core.utils.logger import get_logger

K_DEFAULT = 8
BASELINE_DEFAULT = BASELINE[K_DEFAULT]  # 0.80

MODEL_KEYS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]

# ----------------------------------------------------------------------
# verdict 常量与历史兼容层（2026-09-10 重命名：NO_EDGE -> BELOW_GATE）
# ----------------------------------------------------------------------
# 语义：BELOW_GATE = **未达准入门**（不据此提权 / 不纳入可信集 / 不锐化），
#       **不是**「该信号被证明是噪声」。旧名 NO_EDGE 于 2026-09-10 退役。
VERDICT_EDGE = "EDGE_DETECTED"
VERDICT_BELOW_GATE = "BELOW_GATE"  # 未达准入门（旧名 NO_EDGE，2026-09-10 退役）


def normalize_verdict(v: Any) -> Any:
    """把历史 / 新值归一到当前 verdict 常量。

    兼容已落盘的 state 文件：`logs/signal_gate_ledger.jsonl`、
    `models/signal_gate_state.json`、`models/pl5_basic_features_comprehensive_state.json`
    中已存在裸值 "NO_EDGE"；带括号的历史 verdict（如 "NO_EDGE (consistent with i.i.d.)"）
    同样归一为 ``VERDICT_BELOW_GATE``。

    这是 2026-09-10 重命名后的**向前兼容层，勿删**：所有对 verdict 的**判定用途**
    都必须先过本函数，否则读历史 state 会漏判。

    Args:
        v: 任意 verdict 取值（str / None / 其他）。

    Returns:
        归一后的 verdict 字符串；``None`` 原样返回；无法识别的原样返回。
    """
    if v is None:
        return None
    s = str(v).strip()
    if s.startswith("BELOW_GATE"):
        return VERDICT_BELOW_GATE
    if s.startswith("EDGE_DETECTED"):
        return VERDICT_EDGE
    if s.startswith("NO_EDGE"):  # 历史兼容
        return VERDICT_BELOW_GATE
    return s


_LEDGER_PATH = os.path.join(LOGS_DIR, "signal_gate_ledger.jsonl")
_STATE_PATH = os.path.join(MODELS_DIR, "signal_gate_state.json")


# ----------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------
def _entropy(p: np.ndarray) -> float:
    """香农熵（自然对数）；输入按和归一化（1e-12 平滑），零向量熵为 0。"""

    p = np.asarray(p, dtype=float)
    p = p / (p.sum() + 1e-12)
    nz = p[p > 1e-12]
    return float(-np.sum(nz * np.log(nz)))


def _concentration(p: np.ndarray) -> float:
    """信息熵集中度的归一化: 1 - H(p)/log(10) ∈ [0,1]; 分布越尖越高。"""
    return 1.0 - _entropy(p) / math.log(10.0)


def _get_dist(d: dict[str, Any], key: str) -> np.ndarray | None:
    """从模型分布 dict 取 10 维概率向量，兼容 ``key``/``p_key`` 字段名；形状不符返回 None。"""

    for k in (key, "p_" + key):
        if k in d:
            v = d[k]
            if v is not None:
                arr = np.asarray(v, dtype=float)
                if arr.shape == (10,):
                    return arr
    return None


# ----------------------------------------------------------------------
# A. SignalDetector
# ----------------------------------------------------------------------
def position_signal(model_dists: dict[str, Any]) -> float:
    """单个位置的开奖前信号分 ∈ [0,1] (无泄漏, 仅用 6 模型分布)。

    信号 = 0.5 × 集中度 + 0.5 × 一致性:
      - 集中度: 各模型分布「尖度」的均值 (模型越自信 = 越尖)
      - 一致性: 6 模型平均分布的「尖度」 (模型间越一致 = 越尖)
    两者高 → 模型们罕见地既自信又彼此认同 → 提示该期可能有可榨取结构。
    """
    dists = [_get_dist(model_dists, k) for k in MODEL_KEYS]
    dists = [d for d in dists if d is not None]
    if len(dists) < 2:
        return 0.0
    conc = float(np.mean([_concentration(d) for d in dists]))
    mean_dist = np.mean(np.stack(dists), axis=0)
    agree = _concentration(mean_dist)
    return 0.5 * conc + 0.5 * agree


def detect_signal(
    model_dists_by_pos: dict[str, dict[str, Any]], positions: list[str] = POSITIONS
) -> dict[str, float]:
    """逐期信号分 (按位置)。返回 {pos: signal_score}。"""
    out = {}
    for pos in positions:
        md = model_dists_by_pos.get(pos, {})
        out[pos] = position_signal(md)
    return out


def conviction_from_signal(
    s: float, high_threshold: float = 0.65, low_threshold: float = 0.50
) -> str:
    """信号分映射置信档位：>=high 为 high，>=low 为 low，否则 none。"""

    if s >= high_threshold:
        return "high"
    if s >= low_threshold:
        return "low"
    return "none"


# ----------------------------------------------------------------------
# B. 条件化 FDR 检验
# ----------------------------------------------------------------------
def _permutation_gate(
    obs_rate: float, labels: np.ndarray, s_idx: np.ndarray, n_perm: int = 200, seed: int = 20260814
) -> tuple[float, np.ndarray]:
    """标签置换零分布门: 在 s>=tau 子集内随机打乱 hit 标签, 重算命中率,
    返回 p_perm = 置换命中率 >= 观测命中率 的比例。"""
    rng = np.random.default_rng(seed)
    n = len(labels)
    if s_idx.sum() == 0:
        return 1.0, np.array([0.0])
    perm_stats = np.empty(n_perm)
    for b in range(n_perm):
        perm = rng.permutation(n)
        perm_labels = labels[perm]
        sub = perm_labels[s_idx]
        perm_stats[b] = float(sub.sum() / len(sub))
    # 【2026-08-30 修复·严重】置换 p 值必须使用 (1+ge)/(1+n_perm) 的 +1 校正。
    # 原式 mean(perm_stats >= obs_rate) 在 n_perm=200 时可精确为 0，
    # 使 perm_passed 恒真 —— 系统性偏向"显著"，是伪信号来源之一。
    # 对照 experiment_runner.py:_permutation_gate 的正确写法。
    ge = int(np.sum(perm_stats >= obs_rate))
    p = (1.0 + ge) / (1.0 + n_perm)
    return p, perm_stats


def _derive_grid(scores: np.ndarray, quants=(0.60, 0.70, 0.80, 0.90, 0.95)) -> list[float]:
    """从信号分分布派生阈值网格 (尺度无关): 取分位, 去重排序。"""
    if len(scores) == 0:
        return [0.55]
    qs = np.quantile(np.asarray(scores, dtype=float), quants)
    return sorted(set(round(float(x), 4) for x in qs))


# ----------------------------------------------------------------------
# B2. 门控模式常量（2026-10-24 客户拍板：默认改为单一 max-statistic 门）
# ----------------------------------------------------------------------
# 病因（旧双门 = gate1 FDR vs 绝对基线 ∧ gate2 标签置换 vs 子集率）：
#   两道门检验的是**两个不同的零假设**，取交后 α_eff 塌到 ~0.7%（名义 5%），
#   5pp 功效 ≈ 0.00–0.04。α 偏低与功效损失同源，故收敛为**单一**门：
#   统计量 = 25 格（位置×阈值）标准化超额的 max，零分布 = 参数化 bootstrap
#   （hit ~ Bernoulli(baseline)，与 score 独立），
#   p_max = (0.5+#{null>obs}+0.5*#{null==obs})/(1+n_sim)  ← mid-p，见 _evaluate_max_stat。
GATE_MODE_MAX = "max"  # 默认：单一 max-statistic 门（FWER 控制）
GATE_MODE_LEGACY = "legacy"  # 回滚：原「FDR-BH ∧ 标签置换」双门
GATE_MODES = (GATE_MODE_MAX, GATE_MODE_LEGACY)
DEFAULT_GATE_MODE = GATE_MODE_MAX
DEFAULT_N_SIM = 2000  # 参数化 bootstrap 次数上限（207 期下整轮 < 1s）

# 解析式 MDE 用到的正态分位：Φ⁻¹(0.95)=1.6448536…, Φ⁻¹(0.80)=0.8416212…
# （客户口径写作 1.645 / 0.8416，两者差异 < 1e-4，不影响 pp 级结论）
Z_ALPHA_ONE_SIDED_05 = 1.6448536269514722
Z_POWER_80 = 0.8416212335729143


def _normalize_gate_mode(gate_mode: Any) -> str:
    """归一 gate_mode；无法识别的取值**告警并回退**到默认 ``"max"``。

    回退（而非抛异常）是刻意的：本门控由日循环任务 ``signal_gate_sweep`` 调用，
    配置笔误不应让整轮任务失败；但必须留下 WARNING 级别的痕迹，避免静默降级。

    Args:
        gate_mode: 任意配置取值（``"max"`` / ``"legacy"`` / 其他）。

    Returns:
        归一后的模式字符串，恒为 :data:`GATE_MODES` 之一。
    """
    mode = str(gate_mode or "").strip().lower()
    if mode in GATE_MODES:
        return mode
    get_logger(__name__).warning(
        "[signal_gate] 未知 gate_mode=%r，回退默认 %r（合法值: %s）",
        gate_mode,
        DEFAULT_GATE_MODE,
        list(GATE_MODES),
    )
    return DEFAULT_GATE_MODE


def _cell_z(k: int, n: int, baseline: float) -> float:
    """单格标准化超额 ``z = (k - n*p0) / sqrt(n*p0*(1-p0))``。

    **有符号**（不取绝对值）：只有命中率**高于**基线才构成 edge 证据；
    取绝对值会把「显著低于基线」也当成信号——旧 ``argmin(adjusted)`` 选格
    在真实数据上就落到过 ``qian`` 的 0.677（低于 0.8）这种格子上。

    Args:
        k: 该格命中数。
        n: 该格样本量。
        baseline: 零假设命中率（top-8 ⇒ 0.8）。

    Returns:
        标准化超额 z；``n <= 0`` 或方差退化时返回 0.0（中性，不贡献 max）。
    """
    if n <= 0:
        return 0.0
    var = float(n) * baseline * (1.0 - baseline)
    if var <= 0.0:
        return 0.0
    return (float(k) - float(n) * baseline) / math.sqrt(var)


def _build_pos_data(
    pairs: list[tuple[int, float, dict[str, int]]],
) -> dict[str, dict[str, np.ndarray]]:
    """把 ``(period, s, {pos: hit})`` 序列按位置拆成 ``{"s": ndarray, "hit": ndarray}``。

    Args:
        pairs: 历史 (期号, 信号分, {位置: 0/1}) 三元组序列。

    Returns:
        以 :data:`POSITIONS` 为键的字典（顺序即 POSITIONS 顺序，保证确定性）；
        某位置无样本时对应数组为空。
    """
    pos_data: dict[str, dict[str, np.ndarray]] = {pos: {"s": [], "hit": []} for pos in POSITIONS}
    for _period, s, hits in pairs:
        for pos in POSITIONS:
            if pos in hits:
                pos_data[pos]["s"].append(s)
                pos_data[pos]["hit"].append(int(hits[pos]))
    for pos in pos_data:
        pos_data[pos]["s"] = np.asarray(pos_data[pos]["s"], dtype=float)
        pos_data[pos]["hit"] = np.asarray(pos_data[pos]["hit"], dtype=int)
    return pos_data


def _eval_grid(
    pos_data: dict[str, dict[str, np.ndarray]],
    grid: list[float],
    min_n: int,
    baseline: float,
) -> tuple[list[tuple[str, float, int, int, float, float]], list[float]]:
    """对 (位置 × 阈值) 网格逐格计算双侧二项 p；样本不足 ``min_n`` 的格跳过。

    格顺序为「位置优先、阈值次序」（``POSITIONS`` × ``grid``），
    与改造前闭包版逐格顺序**完全一致** —— legacy 模式的 ``argmin(adjusted)``
    平局判定依赖该顺序，不得调整。

    Args:
        pos_data: :func:`_build_pos_data` 的输出。
        grid: 阈值网格。
        min_n: 每格最小样本量。
        baseline: 零假设命中率。

    Returns:
        ``(cells, pvals)``；``cells[i] = (pos, tau, n, k, rate, p)``。
    """
    pvals: list[float] = []
    cells: list[tuple[str, float, int, int, float, float]] = []
    for pos in POSITIONS:
        s = pos_data[pos]["s"]
        hit = pos_data[pos]["hit"]
        if len(s) < min_n:
            continue
        for tau in grid:
            idx = s >= tau
            n = int(idx.sum())
            if n < min_n:
                continue
            k = int(hit[idx].sum())
            rate = k / n
            p = binomial_two_sided_p(k, n, baseline)
            pvals.append(p)
            cells.append((pos, tau, n, k, rate, p))
    return cells, pvals


def _resolve_cells(
    pos_data: dict[str, dict[str, np.ndarray]],
    threshold_grid: list[float],
    min_n: int,
    baseline: float,
) -> tuple[list[tuple[str, float, int, int, float, float]], list[float], list[float]]:
    """构造网格 + 回退：用户给的自适应阈值（如 0.55~0.75）与实际信号分尺度不符时，
    改用数据分位网格（尺度无关）。

    Args:
        pos_data: :func:`_build_pos_data` 的输出。
        threshold_grid: 首选阈值网格。
        min_n: 每格最小样本量。
        baseline: 零假设命中率。

    Returns:
        ``(cells, pvals, grid_used)`` —— ``grid_used`` 是**实际生效**的网格
        （回退发生时与入参不同，落盘/报告必须用这个）。
    """
    cells, pvals = _eval_grid(pos_data, threshold_grid, min_n, baseline)
    grid_used = list(threshold_grid)
    if not cells:
        all_s = (
            np.concatenate([v["s"] for v in pos_data.values() if len(v["s"])])
            if any(len(v["s"]) for v in pos_data.values())
            else np.array([])
        )
        if len(all_s):
            grid_used = _derive_grid(all_s)
            cells, pvals = _eval_grid(pos_data, grid_used, min_n, baseline)
    return cells, pvals, grid_used


def _max_stat_null(
    cells: list[tuple[str, float, int, int, float, float]],
    pos_data: dict[str, dict[str, np.ndarray]],
    baseline: float,
    n_sim: int,
    seed: int,
) -> np.ndarray:
    """参数化 bootstrap 零分布：逐次生成 ``hit_null ~ Bernoulli(baseline)``（与 score 独立），
    在同一批格子上重算 z，取 ``max``，重复 ``n_sim`` 次。

    实现要点（三点都会影响 p 值，改动需谨慎）：
      1. **标签按信号分降序排列**后再取「前 n 个」作为子集，与 ``s >= tau`` 完全等价
         （阈值子集是嵌套前缀，故重叠结构 = ``min(n_i, n_j)`` 与真实一致）；
      2. 每个位置用 ``SeedSequence([seed, pos_index, 97])`` 派生独立 RNG ——
         某一位置的样本量变化不会平移其他位置的随机流，结果可复现；
      3. n 视为**给定**（条件于观测到的 score），只重抽标签 —— score 分布不参与零假设。

    Args:
        cells: 网格格列表（``(pos, tau, n, k, rate, p)``）。
        pos_data: 位置数据。
        baseline: 零假设命中率。
        n_sim: 仿真次数。
        seed: 随机种子（沿用 ``cfg["permutation"]["seed"]``）。

    Returns:
        形状 ``(n_sim,)`` 的 ``null_max`` 数组。
    """
    n_cells = len(cells)
    z_cols = np.zeros((int(n_sim), n_cells), dtype=float)
    by_pos: dict[str, list[tuple[int, int]]] = {}
    for idx, (pos, _tau, n, _k, _rate, _p) in enumerate(cells):
        by_pos.setdefault(pos, []).append((idx, int(n)))

    for pos_i, pos in enumerate(POSITIONS):
        specs = by_pos.get(pos)
        if not specs:
            continue
        s = pos_data[pos]["s"]
        n_tot = int(s.size)
        if n_tot <= 0:
            continue
        # 按 score 降序：阈值子集 = 前 n 个（含并列，n 已由 s>=tau 精确计数，故不重不漏）
        order = np.argsort(-s, kind="stable")
        rng = np.random.default_rng(
            np.random.SeedSequence([int(seed) & 0x7FFFFFFF, int(pos_i), 97])
        )
        # 先按原始期序抽，再按 score 降序**重排列** —— 使「前 n 列」就是真实的
        # s>=tau 子集（而不是依赖「i.i.d. 下标签可交换」的等价性论证）。
        draws = (rng.random((int(n_sim), n_tot)) < float(baseline))[:, order]
        cum = np.cumsum(draws, axis=1, dtype=np.int32)
        for idx, n in specs:
            if n <= 0 or n > n_tot:
                continue
            denom = math.sqrt(float(n) * baseline * (1.0 - baseline))
            if denom <= 0.0:
                continue
            k_sim = cum[:, n - 1].astype(float)
            z_cols[:, idx] = (k_sim - float(n) * baseline) / denom
        # 显式释放本位置的大数组，把峰值内存压在单位置量级
        del draws, cum, order

    if n_cells == 0:
        return np.zeros(int(n_sim), dtype=float)
    return np.max(z_cols, axis=1)


def _mde_pp(baseline: float, n_ref: int | None) -> float | None:
    """解析式 80% 功效最小可检出效应（pp，单侧 α=0.05）。

    ``MDE_pp = (z_{0.95} + z_{0.80}) * sqrt(p0*(1-p0)/n) * 100``

    **注意口径**：该式是**单格**（一次检验、样本量 n）的解析 MDE，**不含** max-statistic
    的多重性代价，因此是真实 MDE 的**下限（乐观值）**。``n_ref`` 必须显式给出并随结果
    一起落盘（``mde_basis_n``），否则无法判断这个 pp 数对应多少个样本。

    Args:
        baseline: 零假设命中率。
        n_ref: 参考样本量（本模块取「样本量最大的格」= 功效最好的格）。

    Returns:
        pp 单位的 MDE；``n_ref`` 缺失/非正时返回 ``None``。
    """
    if n_ref is None or int(n_ref) <= 0:
        return None
    n = float(n_ref)
    return float((Z_ALPHA_ONE_SIDED_05 + Z_POWER_80) * math.sqrt(baseline * (1.0 - baseline) / n) * 100.0)


def _evaluate_legacy(
    cells: list[tuple[str, float, int, int, float, float]],
    adjusted: np.ndarray,
    pos_data: dict[str, dict[str, np.ndarray]],
    alpha: float,
    n_perm: int,
    seed: int,
) -> dict[str, Any]:
    """legacy 双门（回滚路径）：BH 选最优格 → 该格子集内标签置换。

    本函数是改造前 ``run_signal_gate_evaluation`` 尾部逻辑的**逐字迁移**，
    ``argmin/adjusted`` 选择、``p_perm`` 计算、`+1` 校正均未改动；
    目的是让 ``gate_mode="legacy"`` 与改造前逐字段一致（回滚可验证）。

    Args:
        cells: 网格格列表。
        adjusted: BH 调整后 p 值（与 ``cells`` 同序）。
        pos_data: 位置数据。
        alpha: 显著性水平。
        n_perm: 置换次数。
        seed: 置换随机种子。

    Returns:
        含 ``best_i`` / ``perm`` / max-stat 占位字段（``None``）的决策字典。
    """
    best_i = int(np.argmin(adjusted))
    pos, tau, _n, _k, rate, _p = cells[best_i]
    s_all = pos_data[pos]["s"]
    hit_all = pos_data[pos]["hit"]
    s_idx = s_all >= tau
    p_perm, _ = _permutation_gate(rate, hit_all, s_idx, n_perm=n_perm, seed=seed)
    perm_passed = p_perm < alpha
    return {
        "best_i": best_i,
        "perm": {"p_perm": float(p_perm), "perm_passed": bool(perm_passed)},
        "p_max": None,
        "max_stat": None,
        "null_q95": None,
        "n_sim_used": 0,
        "edge_detected": None,  # 由调用方按 fdr_edge ∧ perm_passed 计算
    }


def _evaluate_max_stat(
    cells: list[tuple[str, float, int, int, float, float]],
    pos_data: dict[str, dict[str, np.ndarray]],
    baseline: float,
    alpha: float,
    n_sim: int,
    seed: int,
) -> dict[str, Any]:
    """max-statistic 门（默认）：``max_z`` 对参数化 bootstrap 零分布取 p。

    判定 ``edge_detected = p_max < alpha``；``best_cell`` 取 ``argmax(z)``（有符号，
    故必然是「超额最大」的那一格，不会像 BH 双侧那样落到低于基线的格）。

    Args:
        cells: 网格格列表。
        pos_data: 位置数据。
        baseline: 零假设命中率。
        alpha: 显著性水平（FWER，因取 max 即并集检验）。
        n_sim: bootstrap 次数。
        seed: 随机种子。

    Returns:
        含 ``best_i`` / ``p_max`` / ``max_stat`` / ``null_q95`` 的决策字典。
    """
    zs = np.asarray([_cell_z(k, n, baseline) for (_pos, _tau, n, k, _rate, _p) in cells], dtype=float)
    best_i = int(np.argmax(zs))
    max_stat = float(zs[best_i])
    null_max = _max_stat_null(cells, pos_data, baseline, n_sim, seed)
    # 【2026-10-23 口径校准】mid-p：并列（null == obs）**折半**计入。
    # 为什么必须改：max_z 是离散统计量（n=82 时相邻取值间距约 0.11σ），null 与 obs 的
    # 并列率高达 ~7%；旧写法把并列全部计在拒绝侧 ⇒ QA 实测 FPR 0.0317/0.0336（CI
    # 不含名义 5%），即 α_eff 只有名义值的 2/3（保守 ⇒ 白白损失功效）。
    # 选哪种：用「0.5 偏移」版本 (0.5 + n_gt + 0.5*n_eq)/(1 + n_sim)，而非纯
    # (n_gt + 0.5*n_eq)/n_sim —— 二者渐近等价（差 0.5/(n_sim+1) ≈ 2.5e-4），但本写法
    # ① 保持 p 严格 > 0 这一项目既有不变量（下游无需特殊处理 p==0）；
    # ② QA 在同样 1200 个 H0 数据集上实测的就是这一写法：FPR 0.0550，Wilson CI
    #    [0.0366, 0.0819] **覆盖**名义 0.05。
    # 不改零分布构造 ⇒ legacy 路径与 _max_stat_null 本身逐字段不受影响。
    n_gt = int(np.sum(null_max > max_stat))
    n_eq = int(np.sum(null_max == max_stat))
    p_max = (0.5 + float(n_gt) + 0.5 * float(n_eq)) / (1.0 + int(n_sim))
    return {
        "best_i": best_i,
        "perm": {
            "p_perm": None,  # legacy 标签置换门在本模式下**不参与判定**
            "perm_passed": None,
            "note": "legacy 标签置换门未启用（gate_mode='max'）",
        },
        "p_max": float(p_max),
        "max_stat": max_stat,
        "null_q95": float(np.quantile(null_max, 0.95)),
        "n_sim_used": int(n_sim),
        "edge_detected": bool(p_max < alpha),
    }


def _no_data_result(
    pairs: list[tuple[int, float, dict[str, int]]], baseline: float, gate_mode: str, n_sim: int
) -> dict[str, Any]:
    """无有效格（数据不足 / 全被 ``min_n`` 过滤）时的结构化返回。

    Args:
        pairs: 历史对（仅用于 ``n_periods``）。
        baseline: 零假设命中率。
        gate_mode: 已归一的门控模式。
        n_sim: 请求的 bootstrap 次数。

    Returns:
        与正常路径**同构**的结果字典（新增字段一律给 ``None``/``False``）。
    """
    return {
        "verdict": "NO_DATA",
        "fdr_edge": False,
        "perm": {"p_perm": 1.0, "perm_passed": False},
        "best_cell": None,
        "coverage": 0.0,
        "flagged_hit_rate": None,
        "baseline": baseline,
        "n_cells": 0,
        "n_periods": len(pairs),
        "gate_mode": gate_mode,
        "edge_detected": False,
        "p_max": None,
        "max_stat": None,
        "null_q95": None,
        "n_sim": int(n_sim) if gate_mode == GATE_MODE_MAX else 0,
        "mde_pp": None,
        "mde_basis_n": None,
        "mde_pp_at_n_periods": _mde_pp(baseline, len(pairs)),
        "threshold_grid_used": [],
    }


def evaluate_signal_gate(
    pairs: list[tuple[int, float, dict[str, int]]],
    baseline: float = BASELINE_DEFAULT,
    threshold_grid: list[float] | None = None,
    alpha: float = 0.05,
    n_perm: int = 200,
    min_n: int = 50,
    seed: int = 20260814,
    gate_mode: str = DEFAULT_GATE_MODE,
    n_sim: int = DEFAULT_N_SIM,
) -> dict[str, Any]:
    """对历史 (period, signal_score, hits_per_position) 做单一 max-statistic 门控。

    pairs: [(period, s, {pos: hit_0_or_1}), ...]

    门控口径由 ``gate_mode`` 决定：

    - ``"max"``（默认）: 对 (位置 × 阈值) 网格每格算标准化超额
      ``z = (k - n*baseline)/sqrt(n*baseline*(1-baseline))``，统计量取 ``max_z``；
      零分布用**参数化 bootstrap**（``hit_null ~ Bernoulli(baseline)``，与 score 独立）
      在同批格子上重算 max，``p_max = (0.5+#{null>max_z}+0.5*#{null==max_z})/(1+n_sim)``
      （mid-p）；
      判定 ``edge_detected = p_max < alpha``（并集检验 ⇒ FWER 控制）。
    - ``"legacy"``（回滚）: 原「FDR-BH 选最优格 ∧ 该格子集标签置换」双门，逐字段不变。

    本函数**纯计算**：不写盘、不触发影子赛道挂钩（挂钩在
    :func:`run_signal_gate_evaluation` 里）。这样脚本/校验可以零副作用地调用。

    Args:
        pairs: 历史 (期号, 信号分, {位置: 0/1}) 序列。
        baseline: 零假设命中率（top-8 ⇒ 0.8）。
        threshold_grid: 阈值网格；``None`` 用默认 0.55~0.75（与真实信号分尺度不符时
            自动回退到数据分位网格，见 :func:`_resolve_cells`）。
        alpha: 显著性水平。
        n_perm: legacy 置换次数（max 模式下不使用）。
        min_n: 每格最小样本量。
        seed: 随机种子（bootstrap 与置换共用）。
        gate_mode: ``"max"``（默认）| ``"legacy"``；未知值告警后回退 ``"max"``。
        n_sim: max 模式 bootstrap 次数。

    Returns:
        结构化结果，含 verdict / edge_detected / best_cell / coverage /
        gate_mode / p_max / max_stat / null_q95 / n_sim / mde_pp 等字段。
    """
    mode = _normalize_gate_mode(gate_mode)
    n_sim = max(1, int(n_sim))

    if threshold_grid is None:
        threshold_grid = [0.55, 0.60, 0.65, 0.70, 0.75]

    pos_data = _build_pos_data(pairs)
    # 回退: 给定网格无有效格 -> 改用数据分位网格 (尺度无关)
    cells, pvals, grid_used = _resolve_cells(pos_data, threshold_grid, min_n, baseline)

    if not pvals:
        return _no_data_result(pairs, baseline, mode, n_sim)

    pvals = np.asarray(pvals, dtype=float)
    reject, adjusted = fdr_bh(pvals)  # 正确解包: (reject_mask, adjusted_p)
    fdr_edge = bool(reject.any())

    if mode == GATE_MODE_LEGACY:
        info = _evaluate_legacy(cells, adjusted, pos_data, alpha, n_perm, seed)
        perm_passed = info["perm"]["perm_passed"]
        edge_detected = bool(fdr_edge and perm_passed)
    else:
        info = _evaluate_max_stat(cells, pos_data, baseline, alpha, n_sim, seed)
        edge_detected = bool(info["edge_detected"])

    best_i = int(info["best_i"])
    pos, tau, n, k, rate, p = cells[best_i]
    s_idx = pos_data[pos]["s"] >= tau
    coverage = float(s_idx.mean()) if s_idx.size else 0.0
    verdict = VERDICT_EDGE if edge_detected else VERDICT_BELOW_GATE

    # MDE 口径：解析式取「样本量最大的格」（功效最好的格）；同时给出按总期数的换算值，
    # 两者不同是因为阈值子集只吃掉一部分期数（真实数据上 ~40%），必须显式暴露。
    n_ref = int(max(c[2] for c in cells))
    mde_pp = _mde_pp(baseline, n_ref)
    mde_pp_full = _mde_pp(baseline, len(pairs))

    return {
        # 【2026-09-10 语义限定】verdict 是**准入闸门**结论，不是真伪判官：
        #   "BELOW_GATE"（旧名 "NO_EDGE"）== 全历史统计未达准入门 → 仅表示「不据此提权 / 不纳入可信集」；
        #   **不得**被下游读作「该信号是噪声 / 伪信号」，**不得**用于回溯否决局部时效性模式。
        #   局部模式的条件分布与波动范围另见 src/core/analysis/local_state_kinetics.py。
        "verdict": verdict,
        "verdict_note": (
            "准入闸门结论（非真伪判定）：BELOW_GATE 仅表示全历史统计未达准入门，"
            "不表示信号为噪声/伪信号，亦不得用于回溯否决局部模式。"
        ),
        # 【2026-10-24】fdr_edge 保持旧语义（25 格 FDR-BH 是否有任一拒绝）= 诊断量；
        # 真正的**判定**是 edge_detected（max 模式 = p_max<alpha；legacy = fdr_edge∧perm_passed）。
        "fdr_edge": fdr_edge,
        "edge_detected": bool(edge_detected),
        "gate_mode": mode,
        "perm": info["perm"],
        "p_max": info["p_max"],
        "max_stat": info["max_stat"],
        "null_q95": info["null_q95"],
        "n_sim": int(info["n_sim_used"]),
        "mde_pp": mde_pp,
        "mde_basis_n": n_ref,
        "mde_pp_at_n_periods": mde_pp_full,
        "threshold_grid_used": list(grid_used),
        "best_cell": {
            "position": pos,
            "threshold": tau,
            "n": n,
            "k": k,
            "rate": rate,
            "baseline": baseline,
            "p": float(p),
            "adj_p": float(adjusted[best_i]),
        },
        "coverage": coverage,
        "flagged_hit_rate": rate,
        "baseline": baseline,
        "n_cells": len(cells),
        "n_periods": len(pairs),
    }


def run_signal_gate_evaluation(
    pairs: list[tuple[int, float, dict[str, int]]],
    baseline: float = BASELINE_DEFAULT,
    threshold_grid: list[float] | None = None,
    alpha: float = 0.05,
    n_perm: int = 200,
    min_n: int = 50,
    seed: int = 20260814,
    gate_mode: str = DEFAULT_GATE_MODE,
    n_sim: int = DEFAULT_N_SIM,
) -> dict[str, Any]:
    """:func:`evaluate_signal_gate` + 影子赛道挂钩（本模块对外的正式入口）。

    保留旧签名前缀（``pairs, baseline, threshold_grid, alpha, n_perm, min_n, seed``）
    的位置顺序不变，``gate_mode`` / ``n_sim`` 追加在末尾 —— 旧调用方无需改动即得
    新默认口径（``gate_mode="max"``）。

    Args:
        pairs: 历史 (期号, 信号分, {位置: 0/1}) 序列。
        baseline: 零假设命中率。
        threshold_grid: 阈值网格。
        alpha: 显著性水平。
        n_perm: legacy 置换次数。
        min_n: 每格最小样本量。
        seed: 随机种子。
        gate_mode: ``"max"``（默认）| ``"legacy"``。
        n_sim: max 模式 bootstrap 次数。

    Returns:
        与 :func:`evaluate_signal_gate` 相同的结果字典。
    """
    result = evaluate_signal_gate(
        pairs,
        baseline=baseline,
        threshold_grid=threshold_grid,
        alpha=alpha,
        n_perm=n_perm,
        min_n=min_n,
        seed=seed,
        gate_mode=gate_mode,
        n_sim=n_sim,
    )

    # ── 影子赛道挂钩（DEFAULT OFF；未显式 enable 不生效，绝不改生产行为）──
    try:
        from src.core.analysis import shadow_track_adapters as _sta

        if _sta.is_shadow_enabled("signal_gate"):
            _sta.shadow_propose(
                "signal_gate",
                hypothesis=(
                    f"signal_gate verdict={result['verdict']} gate_mode={result['gate_mode']} "
                    f"fdr_edge={result['fdr_edge']} p_max={result['p_max']}"
                ),
            )
    except Exception:
        # 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
        # 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
        # 渲染标签与本迁移前逐字符相同。
        get_logger(__name__).warning(
            '[silent-except] src/core/adaptive/signal_gate.py:L304 in signal_gate: '
            '影子赛道挂钩异常被静默吞掉，已留痕',
            exc_info=True,
        )
    return result


# ----------------------------------------------------------------------
# C. 选择性策略
# ----------------------------------------------------------------------
def selective_sharpen(pos_result: dict[str, Any], gamma: float = 1.3) -> dict[str, Any]:
    """高信号期: 锐化概率 (把质量更集中到 top 选择上), 表达「更信任 top-N」。

    仅在 auto_apply 且信号高时调用; 不改变 top_k 数字, 仅调概率分布形态。
    """
    probs = np.asarray(pos_result.get("probabilities", []), dtype=float)
    if probs.size == 0:
        return pos_result
    sharp = np.power(probs + 1e-12, gamma)
    sharp = sharp / (sharp.sum() + 1e-12)
    pos_result = dict(pos_result)
    pos_result["probabilities"] = [float(x) for x in sharp]
    pos_result["signal_sharpened"] = True
    return pos_result


# ----------------------------------------------------------------------
# D. 历史对构造 + 主扫描
# ----------------------------------------------------------------------
def _load_history() -> dict[int, dict[str, int]]:
    """pl5_history.txt: 期号 日期 万 千 百 十 个 ... -> {period: {pos: digit}}。"""
    out: dict[int, dict[str, int]] = {}
    path = os.path.join(DATA_DIR, "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
                out[period] = {pos: d for pos, d in zip(POSITIONS, digits)}
            except (ValueError, IndexError):
                get_logger(__name__).warning('[silent-except] src/core/adaptive/signal_gate.py:L300 in _load_history: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
    return out


def _reconstruct_dist(top_k: list[int], probs: list[float]) -> np.ndarray:
    """从 archive 的 final top_k+概率 重建 10 维分布 (供无 raw 分时的集中度信号)。"""
    p = np.zeros(10)
    s = 0.0
    for d, pr in zip(top_k, probs):
        di = int(d)
        if 0 <= di < 10:
            p[di] = float(pr)
            s += float(pr)
    rem = 1.0 - s
    unassigned = [d for d in range(10) if p[d] == 0.0]
    if unassigned and rem > 1e-6:
        for d in unassigned:
            p[d] = rem / len(unassigned)
    return p / (p.sum() + 1e-12)


def _load_archive_topk() -> dict[int, dict[str, dict[str, list[float]]]]:
    """prediction_archive.json: {period_str: {predictions:{pos:{top_k:[8], probabilities:[8]}}}}。"""
    out: dict[int, dict[str, dict[str, list[float]]]] = {}
    path = os.path.join(DATA_DIR, "archive", "prediction_archive.json")  # 【M-60】改用 DATA_DIR 配置路径常量
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        arch = json.load(fh)
    for pid, block in arch.items():
        try:
            period = int(pid)
        except (ValueError, TypeError):
            get_logger(__name__).warning('[silent-except] src/core/adaptive/signal_gate.py:L333 in _load_archive_topk: (ValueError, TypeError) 异常被静默吞掉，已留痕', exc_info=True)
            continue
        preds = (block or {}).get("predictions", {})
        rec = {}
        for pos, pr in preds.items():
            if pos in POSITIONS and isinstance(pr, dict) and "top_k" in pr:
                rec[pos] = {
                    "top_k": [int(x) for x in pr["top_k"]],
                    "probabilities": [float(x) for x in pr.get("probabilities", [])],
                }
        if rec:
            out[period] = rec
    return out


def _load_raw_model_dists() -> dict[int, dict[str, dict[str, list[float]]]]:
    """raw_model_scores.jsonl: 每行 {period, position, p_stacking,...,p_itransformer}。"""
    out: dict[int, dict[str, dict[str, list[float]]]] = {}
    path = os.path.join(DATA_DIR, "archive", "raw_model_scores.jsonl")
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                get_logger(__name__).warning('[silent-except] src/core/adaptive/signal_gate.py:L361 in _load_raw_model_dists: json.JSONDecodeError 异常被静默吞掉，已留痕', exc_info=True)
                continue
            period = int(rec.get("period", 0))
            pos = rec.get("position")
            if period == 0 or pos not in POSITIONS:
                continue
            dists = {}
            for k in MODEL_KEYS:
                v = rec.get(k) or rec.get("p_" + k)
                if isinstance(v, list):
                    dists[k] = v
            if not dists:
                continue
            out.setdefault(period, {}).setdefault(pos, dists)
    return out


def build_historical_pairs() -> list[tuple[int, float, dict[str, int]]]:
    """构造历史 (period, signal_score, hits) 对 (无泄漏)。

    - signal_score: 优先用该期开奖前已落盘的真实 6 模型分布 (raw_model_scores.jsonl,
      含集成一致性); 缺时退化为用 archive 的 final 分布重建 (仅集中度信号)。
    - hits: 实际开奖数字 ∈ 该期 top_k(archive) -> 1 else 0
    - 实际开奖数字来自 pl5_history.txt (开奖后真值, 仅作标签, 不进特征)
    """
    history = _load_history()
    archive = _load_archive_topk()
    raw = _load_raw_model_dists()
    pairs: list[tuple[int, float, dict[str, int]]] = []
    common = set(history) & set(archive)
    for period in sorted(common):
        rec = archive[period]
        actual = history[period]
        # 选分布: 有真实 6 模型分则用之(含一致性), 否则用 final 分布重建
        if period in raw and all(pos in raw[period] for pos in POSITIONS):
            model_by_pos = {pos: raw[period][pos] for pos in POSITIONS}
        else:
            model_by_pos = {}
            for pos in POSITIONS:
                if pos in rec:
                    p10 = _reconstruct_dist(rec[pos]["top_k"], rec[pos]["probabilities"])
                    model_by_pos[pos] = {k: p10 for k in MODEL_KEYS}
        sig = detect_signal(model_by_pos)
        hits = {}
        for pos in POSITIONS:
            if pos in rec:
                hits[pos] = 1 if actual[pos] in set(rec[pos]["top_k"]) else 0
        if hits:
            s = float(np.mean(list(sig.values()))) if sig else 0.0
            pairs.append((period, s, hits))
    return pairs


def run_signal_gate_sweep(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """主扫描: 构造历史对 -> 门控检验（默认 max-statistic 门）-> 写 ledger + state。

    配置键（``cfg``）：
      - ``gate_mode``: ``"max"``（默认）| ``"legacy"``（回滚原双门）
      - ``max_stat_gate.n_sim``: bootstrap 次数（默认 2000）
      - ``permutation.{n_perm,seed,alpha}``、``baseline``、``threshold_grid``、``min_n``

    Args:
        cfg: 配置字典；``None`` 视为空。

    Returns:
        含 verdict / gate_mode / p_max / best_cell / mde_pp 等字段的结果字典。
    """
    if cfg is None:
        cfg = {}
    baseline = float(cfg.get("baseline", BASELINE_DEFAULT))
    threshold_grid = cfg.get("threshold_grid", [0.55, 0.60, 0.65, 0.70, 0.75])
    perm = cfg.get("permutation", {}) or {}
    n_perm = int(perm.get("n_perm", 200))
    seed = int(perm.get("seed", 20260814))
    alpha = float(perm.get("alpha", 0.05))
    min_n = int(cfg.get("min_n", 50))
    gate_mode = _normalize_gate_mode(cfg.get("gate_mode", DEFAULT_GATE_MODE))
    max_stat_cfg = cfg.get("max_stat_gate", {}) or {}
    n_sim = int(max_stat_cfg.get("n_sim", DEFAULT_N_SIM))

    t0 = time.time()
    pairs = build_historical_pairs()
    result = run_signal_gate_evaluation(
        pairs,
        baseline=baseline,
        threshold_grid=threshold_grid,
        alpha=alpha,
        n_perm=n_perm,
        min_n=min_n,
        seed=seed,
        gate_mode=gate_mode,
        n_sim=n_sim,
    )
    result["elapsed_sec"] = round(time.time() - t0, 2)
    result["config"] = {
        "baseline": baseline,
        "threshold_grid": threshold_grid,
        "n_perm": n_perm,
        "alpha": alpha,
        "min_n": min_n,
        "gate_mode": gate_mode,
        "n_sim": n_sim,
    }
    result["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    # 写入 ledger (追加)
    os.makedirs("logs", exist_ok=True)
    with open(_LEDGER_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "signal_gate_sweep", **result}, ensure_ascii=False) + "\n")

    # 写入 state (供 auto_apply 读取验证阈值)
    try:
        os.makedirs("models", exist_ok=True)
        state = {
            "verdict": result["verdict"],
            # fdr_edge 保持旧语义（网格 BH 诊断量），判定结论单独落 edge_detected，纯增量字段
            "fdr_edge": result["fdr_edge"],
            "edge_detected": result["edge_detected"],
            "gate_mode": result["gate_mode"],
            "p_max": result["p_max"],
            "max_stat": result["max_stat"],
            "mde_pp": result["mde_pp"],
            "mde_basis_n": result["mde_basis_n"],
            "perm_passed": result["perm"]["perm_passed"],
            "best_threshold": (result["best_cell"] or {}).get("threshold"),
            "coverage": result["coverage"],
            "flagged_hit_rate": result["flagged_hit_rate"],
            "baseline": baseline,
            "updated_at": result["generated_at"],
            # 【审计 H6】显式记录证据周期，供 EvidenceGuard 做 same-period 校验。
            "period": str(pairs[-1][0]) if pairs else None,
        }
        from src.core.utils.atomic_io import atomic_write_json

        # 【2026-08-29 加固】统一走 atomic_io：tmp+fsync+os.replace 自带 WinError 32 退避重试
        # （状态文件半截会让预测路径读到撕裂状态并影响信号门锐化判定，后果实际存在）
        atomic_write_json(_STATE_PATH, state)
    except Exception as e:  # 边界统一捕获全部异常（兜底）——【2026-09-23 H1】写盘失败必须留痕（原完全吞掉，状态丢失无人知晓）
        get_logger(__name__).error(
            "[signal_gate] 信号门状态写盘失败 (%s): %r —— auto_apply 将读到旧状态/缺失状态，判定链路静默退化",
            _STATE_PATH, e, exc_info=True,
        )
        try:
            if os.path.exists(_STATE_PATH + ".tmp"):
                os.remove(_STATE_PATH + ".tmp")
        except Exception as e2:  # 边界统一捕获异常并记录（含异常对象）
            get_logger(__name__).error("[signal_gate] 状态 .tmp 清理亦失败: %r", e2)

    return result


def load_runtime_conclusions() -> dict[str, Any]:
    """读取日循环思考模块已落盘的结论，供预测路径读取形成闭环（只读不写）。

    读取对象（均由对应任务落盘到 models/ 下，结构见各模块）：
      - signal_gate_state.json   : 信号门控 sweep 的 verdict/fdr_edge/perm_passed/阈值/覆盖度
      - drift_history.json       : 漂移检测的最近 level / drift_score
      - horizon_drift_state.json : 多视界漂移扫描的 edge_detected / verdict

    任何文件缺失/异常都跳过该源、绝不抛异常；全缺返回 {}。本函数仅把「已落盘的思考结论」
    原样读回，不做任何三态映射或行为改变——闭环的"读"这一环，消费方自行决定用法。
    """
    concl: dict[str, Any] = {}

    def _rd(path: str) -> Any:
        """容错读 JSON：不存在或解析失败返回 None。（load_runtime_conclusions 内嵌套）"""

        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:  # 边界统一捕获全部异常（兜底）
            return None

    st = _rd(os.path.join(MODELS_DIR, "signal_gate_state.json"))
    if isinstance(st, dict):
        concl["signal_verdict"] = st.get("verdict")
        concl["signal_fdr_edge"] = bool(st.get("fdr_edge", False))
        concl["signal_perm_passed"] = bool(st.get("perm_passed", False))
        concl["signal_best_threshold"] = st.get("best_threshold")
        concl["signal_coverage"] = st.get("coverage")

    dh = _rd(os.path.join(MODELS_DIR, "drift_history.json"))
    if isinstance(dh, list) and dh:
        last = dh[-1] or {}
        if isinstance(last, dict):
            concl["drift_level"] = last.get("level")
            concl["drift_score"] = last.get("drift_score")

    hd = _rd(os.path.join(MODELS_DIR, "horizon_drift_state.json"))
    if isinstance(hd, dict):
        concl["horizon_drift_edge"] = hd.get("edge_detected")
        concl["horizon_drift_verdict"] = hd.get("verdict")

    ib = _rd(os.path.join(MODELS_DIR, "iid_breakout_state.json"))
    if isinstance(ib, dict):
        concl["iid_breakout_alert"] = ib.get("breakout_alert")
        concl["iid_holds"] = ib.get("iid_assumption_holds")
        concl["iid_oos_breakout"] = ib.get("oos_breakout")
        concl["iid_departure_lenses"] = ib.get("independent_departure_lenses")

    return concl
