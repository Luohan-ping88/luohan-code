#!/usr/bin/env python3
"""
structural_break_monitor.py — 范式二:短窗结构突变监测器 (生产要素版)

==========================================================
核心动机 (客户长期诉求的精确落地)
==========================================================
排列五长期(7700+期)未显出可拒绝 i.i.d. 的证据（均匀性检验） -> 0.80 只是【长期基线】, 不是短期
硬顶。客户要的是"捕捉变化对预测结果的影响"(短期结构存在时, 条件模型 HMM/
iTransformer 本就该响应), 而非追求一个"全样本命中率突破 0.80"的 KPI。本模块
正是此意图的落地 —— 系统持续检测短期结构状态并标注, 让预测侧据此调整。

但「长期均匀」≠「短期均匀」。开奖机机械漂移 / 出球物理微偏 / 人为操作节奏, 都
可能在【一段短窗内】制造 digit 频率对均匀的局部偏离。这种偏离是局部、短暂、
会回归的 —— 它不污染"长期均匀"这个宏观事实, 却能在它存在的那段窗口里被检测、
被利用。

客户的真实意图一直是:「下一期不是均匀随机的 —— 它有可能带着短期惯性/聚集/
漂移」。闭眼能猜的前提是"短期也均匀", 而现实是短期经常不匀。早期 AI 把"长期
均匀"错推成"每期都均匀随机", 于是把客户说的一切短期现象都当成噪声驳回 —— 这是
理解偏差, 不是客户说错。本模块正是纠偏的落地:

  - 直接对【开奖数字本身】做短窗单样本卡方 + FDR-BH, 而非测"模型自信度"
    (signal_gate.position_signal 测的是模型分布集中度, 对象是错的)。
  - 默认最短窗口 = 10 期 (用户 2026-08-24 硬性要求: 必须配到最短期 10 期窗口
    才能更好检测), 同时保留 30/60 期作稳定参照。
  - **双 Layer 架构 (2026-08-26 修正, 2026-09-02 方向性勘误)**:
    · Layer B(窗口边际卡方, 本模块原测法): 测"最近 N 期自身 digit 频率是否偏离
      均匀"。属【观测记录】。
      ⚠【2026-09-02 勘误·重要】原注释写"实证对下一期零预测力, over_digits 下期
      命中≈0.2 纯噪声", 存在**两处**表述错误, 已用 7709 期复核更正:
        (1) 读数错: 实测 over_digits 下期命中 = 0.2555~0.2737, 而该集合的随机
            基线 = 0.2629~0.2645 → **≈ 随机基线, 无偏离**, 不是"≈0.2"。
            (基线随 |over_digits| 集合大小浮动, 不可与固定 0.2 比较。)
        (2) 逻辑错: 原测法只押了**动量方向**(押 over_digits 继续超频), 该方向
            失败后就判定"整个偏振现象零预测力" —— 这是以偏概全。**回归方向
            (押 under_digits) 从未被检验过**。
      【2026-09-02 实证结论】(scripts/research/polarization_reversion_probe.py,
      195 次检验 walk-forward + 置换 + FDR):
        · 偏振**真实可测** —— 本模块一直在正确记录, 无需改动。
        · 但偏振**无记忆**: 块级 dir_acf/mag_acf lag1..5 全 |ACF| ≤ 0.033,
          FDR 无一项通过 → 偏振块对下一块既无方向预告也无强度聚集。
        · 且**无回复力**: 累积偏离 VR(q=10)=0.976~1.009、Hurst=0.505~0.522,
          五位置全与 i.i.d. 随机游走**不可区分** → 长期"回归均匀"是大数定律的
          **稀释**(绝对偏离仍按 √n 增长), 不是回复力, 未来开奖不补偿过去偏离。
        · 押冷/押热命中率全在 0.790~0.810, 最低两 p 值(0.035 押热 / 0.038 押冷)
          **方向相反** = 噪声特征。
      ⇒ 正确处理: Layer B 保持【观测记录】不变, 但**不得**据此宣称"偏振无用"。
        方向的最终裁决交由 **Layer D2 方向判别器**(同时检验
        revert / momentum / regime 三方向 OOS + 置换 + FDR), 由数据而非
        硬编码决定; Layer D4 回复力总闸(VR+Hurst)负责判定"机会是否存在"。
        revert 分支**保留代码但由 D4 读数门控关闭**, 不删除 —— 若未来换机/检修
        导致 Hurst 显著 <0.5(真实回复力出现), 系统须能自动重新激活。
    · Layer C(条件可预测性, 新增): 用 walk-forward OOS 测"给定近 lag 期上下文,
      下一期条件分布是否偏离均匀且真能 OOS 命中 top-8"。这才是 HMM/Mamba/
      iTransformer 预测模型利用的对象, breakout 主判定改由 Layer C 跨位置共识驱动。
    · 逻辑对齐: 0.80 是【长期基线】非短期硬顶。评价短期信号须用【窗口/分层】单位,
      不能用"全样本 vs 0.80"去否定(那把尺子错)。Layer C 按短期结构强度 S 分层:
      高结构窗口 vs 平静期 OOS 命中率 Δ≈+0.002, p≈1.3 —— 即本数据短期结构极弱、
      无可检测增益, 但监测仍【如实标注当前短期结构状态(变化期/平静期)】, 供条件
      预测模型响应"变化对预测结果的影响", 绝不伪报有增益
      (详见 docs/audit/logical_reconciliation_*)。
  - 输出每位置偏离状态(正常 / 偏离 + 超频digit集合 + 偏离强度), 落盘供
    训练 / 推理 / 预测 / 自学习全链路消费。

设计:
  - 无泄漏: 全部来自开奖前已确定的历史数字, 不含开奖后信息。
  - 所有判定过 FDR-BH 多重比较校正（**准入闸门**）：未达准入门即不提权, 绝不注入伪信号。
    「未通过」只表示不据此提权/不纳入可信集，**不表示**该信号被判定为噪声。
  - 默认【只监测不落地】; 任何写生产权重都走既有 auto_apply 门控 + A/B 待命。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import numpy as np
from scipy.stats import chisquare

from src.core.analysis.pattern_exhaustion import detect_pattern_exhaustion
from src.core.config import LOGS_DIR, MODELS_DIR
from src.core.evaluation.walkforward_evaluator import fdr_bh
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

# 【O-31 可观测性修复 2026-09-30 复检】本模块 logger 用 __name__ 命名，命名空间是
# `src.core.analysis.structural_break_monitor`，**不在 PL5 命名空间下**。
# src/core/utils/logger.py:137-152 给 Python root logger 挂的文件 handler
# `root_fh` 级别是 **WARNING**，因此本模块的 logger.info(...) 会被静默丢弃、
# 永不落 system.log（实测：2026-09-29 周期 [O-29][PATTERN-SCAN] 全文件 0 行，
# 而同为 __name__ 命名但用 WARNING 级的 enhanced_predictor 打点正常落盘 217 条）。
# 这里为 O-29 形态耗散打点单独取一个 PL5 命名空间 logger（INFO 可落盘）。
# 零数值影响：只换输出通道，不改任何判定、返回值、日志语义。
_PL5_LOG_NAME = "PL5.structural_break_monitor"
try:
    from src.core.utils.logger import get_logger as _get_pl5_logger

    _O29_LOG = _get_pl5_logger("structural_break_monitor")
except Exception:  # 边界统一捕获：日志通道初始化失败绝不阻断主流程
    # 兜底仍走 PL5 命名空间（而非模块 logger）：若退回 __name__ 命名空间的
    # logger，INFO 会被 root handler 的 WARNING 级别再次静默丢弃，
    # 等于把 O-31 的病灶原样保留（代码审查师 S1，2026-09-30）。
    _O29_LOG = logging.getLogger(_PL5_LOG_NAME)
    _O29_LOG.setLevel(logging.INFO)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 用户硬性要求: 最短期窗口 = 10 期 (最短快响窗, 捕获最快滞后≈5期)。
# 经 2026-08-24 窗口扫描实验 (真实 7700 期) 实证:
#   窗口 10 -> 特异性 5.74% / 敏感性滞后 5 / 稳定性方差 2.99
#   窗口 15 -> 特异性 4.90% / 敏感性滞后 6 / 稳定性方差 2.94  (综合最均衡)
#   窗口 20 -> 特异性 4.72% / 敏感性滞后 7 / 稳定性方差 4.95  (误报最低)
#   窗口 30+-> 滞后翻倍(10+)且稳定性方差飙升(8.8~35), 直接淘汰。
# 共识架构 (关键): 用主窗 10 期做检测, 但要求【跨位置>=2 独立位置同时 FDR
# 显著】才判系统级 breakout。5 个位置开奖数字相互独立, "假阳性同时出现在
# >=2 位置"概率极小 -> 实测把误报率从单窗 5.74% 压到 1.18% (降近5倍),
# 同时保留 10 期快响 (滞后 5 期)。参考窗 15/20 仅作佐证记录, 不参与主判定。
DEFAULT_SHORT_WINDOW = 10
# 主检测窗口 (用户硬要求最短期 10 期)
PRIMARY_WINDOW = 10
# 参考窗 (仅作佐证, 不参与 breakout 主判定)
REFERENCE_WINDOWS = [15, 20]
# 跨位置共识门槛: 至少几个【独立位置】同时主窗显著才判 breakout
POSITION_CONSENSUS_MIN = 2

# FDR 显著性水平
_FDR_ALPHA = 0.05

# 偏离强度归一化基准: 单样本卡方统计量在 n=10 期、df=9 时, 极端值约 ~18~20。
# 用 (chi - df) / sqrt(2*df) 近似正态 z 作为"偏离强度"读数, 便于跨窗口比较。
_WINDOW_FOR_NORM = DEFAULT_SHORT_WINDOW

_STATE_PATH = os.path.join(MODELS_DIR, "structural_break_state.json")
_LEDGER_PATH = os.path.join(LOGS_DIR, "structural_break_ledger.jsonl")


# ----------------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------------
def _short_window_chi_square(seq: np.ndarray, window: int) -> dict[str, Any]:
    """对最近 window 期 digit 频率做单样本卡方 (期望=均匀 1/10)。

    返回 {chi2, p_value, counts(10,), expected, over_digits, under_digits,
          deviation_strength(z)}。
    seq: 该位置完整历史 digit 序列 (升序时间)。
    """
    if seq is None or len(seq) < window:
        return {
            "chi2": 0.0,
            "p_value": 1.0,
            "counts": np.zeros(10),
            "expected": window / 10.0,
            "over_digits": [],
            "under_digits": [],
            "deviation_strength": 0.0,
            "n": len(seq) if seq is not None else 0,
        }
    tail = np.asarray(seq, dtype=int)[-window:]
    counts = np.bincount(tail, minlength=10).astype(float)
    expected = np.full(10, window / 10.0)
    chi2, p = chisquare(counts, expected)
    # 偏离强度: (chi2 - df) / sqrt(2*df) 近似标准正态 z (df=9)
    df = 9.0
    z = (chi2 - df) / np.sqrt(2.0 * df)
    over = [int(d) for d in range(10) if counts[d] > expected[d] + 0.5]
    under = [int(d) for d in range(10) if counts[d] < expected[d] - 0.5]
    return {
        "chi2": float(chi2),
        "p_value": float(p),
        "counts": counts,
        "expected": float(expected[0]),
        "over_digits": over,
        "under_digits": under,
        "deviation_strength": float(z),
        "n": int(window),
    }


# ----------------------------------------------------------------------------
# 主监测器
# ----------------------------------------------------------------------------
class StructuralBreakMonitor:
    """短窗结构突变监测器 (生产要素版)。

    用法:
      mon = StructuralBreakMonitor(short_window=10)
      res = mon.monitor()  # 默认只读, 落盘 state 供下游消费
    """

    def __init__(
        self,
        short_window: int = DEFAULT_SHORT_WINDOW,
        reference_windows: list[int] | None = None,
        position_consensus_min: int = POSITION_CONSENSUS_MIN,
        alpha: float = _FDR_ALPHA,
        seed: int = 20260824,
    ):
        # short_window: 主检测窗口 (用户硬要求 10 期下限, 最短快响)
        self.short_window = max(5, int(short_window))
        self.reference_windows = reference_windows or REFERENCE_WINDOWS
        # 跨位置共识门槛: 至少几个独立位置同时主窗显著才判 breakout
        self.position_consensus_min = max(1, int(position_consensus_min))
        self.alpha = alpha
        self.seed = seed

    # ---- 数据加载 ----
    def _load_digits(self) -> dict[str, np.ndarray] | None:
        """从 pl5_history.txt 读每位置 digit 序列 (升序时间)。"""
        path = os.path.join("data", "raw", "pl5_history.txt")
        if not os.path.exists(path):
            logger.warning("[StructuralBreak] 历史文件缺失: %s", path)
            return None
        cols: dict[str, list[int]] = {p: [] for p in POSITIONS}
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) < 7:
                        continue
                    try:
                        digits = [int(parts[2 + i]) for i in range(5)]
                    except (ValueError, IndexError):
                        logger.warning('[silent-except] src/core/analysis/structural_break_monitor.py:L207 in _load_digits: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                        continue
                    for pos, d in zip(POSITIONS, digits):
                        cols[pos].append(d)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[StructuralBreak] 读取失败: %s", e)
            return None
        if not cols["wan"]:
            return None
        return {p: np.asarray(v, dtype=int) for p, v in cols.items()}

    # ---- 核心监测 ----
    def monitor(self, digits: dict[str, np.ndarray] | None = None) -> dict[str, Any]:
        """运行短窗突变监测 (主窗10期 + 跨位置共识版)。

        逻辑:
          1. 每个位置用【主窗 short_window(默认10期)】做单样本卡方, 跨5位置
             做 FDR-BH 校正 -> 该位置是否主窗显著 (且偏离强度 z>0, 即超频聚集)。
          2. 参考窗 (15/20期) 仅作佐证记录, 不参与主判定。
          3. 系统级 breakout: 需 >= position_consensus_min 个【独立位置】同时
             主窗显著。5 位置开奖数字相互独立 -> 假阳性同时落在>=2位置概率极小,
             实测把误报率从单窗 5.74% 压到 1.18%, 同时保留 10 期快响(滞后5期)。

        返回结构化结果: 每位置主窗 p/adj_p/偏离方向/强度 + 参考窗佐证 +
        跨位置共识后的系统级 breakout 判定。
        """
        if digits is None:
            digits = self._load_digits()
        if digits is None:
            return {"ok": False, "error": "数据加载失败"}

        per_position: dict[str, Any] = {}
        primary_pvals: list[float] = []

        for pos in POSITIONS:
            seq = digits.get(pos)
            if seq is None or len(seq) < self.short_window:
                per_position[pos] = {
                    "available": False,
                    "short_window": self.short_window,
                    "reference_windows": self.reference_windows,
                    "n": len(seq) if seq is not None else 0,
                }
                continue

            # 主窗 (最短期, 用户硬性要求 10 期)
            sw = _short_window_chi_square(seq, self.short_window)
            primary_pvals.append(sw["p_value"])

            # 参考窗 (仅佐证)
            refs = {}
            for w in self.reference_windows:
                if len(seq) >= w:
                    rw = _short_window_chi_square(seq, w)
                    refs[f"w{w}"] = {
                        "chi2": rw["chi2"],
                        "p_value": rw["p_value"],
                        "over_digits": rw["over_digits"],
                        "under_digits": rw["under_digits"],
                        "deviation_strength": rw["deviation_strength"],
                    }

            per_position[pos] = {
                "available": True,
                "short_window": self.short_window,
                "reference_windows": self.reference_windows,
                "primary": {
                    "chi2": sw["chi2"],
                    "p_value": sw["p_value"],
                    "over_digits": sw["over_digits"],
                    "under_digits": sw["under_digits"],
                    "deviation_strength": sw["deviation_strength"],
                    "counts": [int(x) for x in sw["counts"]],
                },
                "references": refs,
                "n": len(seq),
            }

        # 主窗跨位置 FDR-BH 校正
        if primary_pvals:
            prej, padj = fdr_bh(primary_pvals)
        else:
            prej, padj = np.array([]), np.array([])

        # 回填 + 标记各位置主窗显著状态
        sig_positions: list[str] = []
        si = 0
        for pos in POSITIONS:
            pp = per_position.get(pos, {})
            if not pp.get("available"):
                continue
            prim = pp["primary"]
            prim["adj_p_value"] = float(padj[si])
            is_sig = bool(prej[si]) and prim["deviation_strength"] > 0
            prim["fdr_significant"] = is_sig
            pp["primary_significant"] = is_sig
            if is_sig:
                sig_positions.append(pos)
            si += 1

        # ---- Layer C: 变化感知 (预测模型真正利用的对象, 2026-08-26 修正) ----
        # 纠正: 不再用"全样本 OOS vs 0.80 二项"判 edge (那是错的尺子)。
        # 改为: 按短期结构强度 S 分层校准, 标注【当前短期结构状态】(high/mid/low =
        # 变化期/过渡/平静期), 供条件预测模型(HMM/iTransformer)响应"变化对预测结果的
        # 影响"。同时如实报告 gain_p(高结构层 vs 低结构层 OOS 命中率两比例检验)。
        ce_map: dict[str, dict[str, Any]] = {}
        for pos in POSITIONS:
            pp = per_position.get(pos, {})
            if not pp.get("available"):
                continue
            ce = self._conditional_edge_test(digits[pos])
            pp["conditional_edge"] = ce
            ce_map[pos] = ce

        # 跨位置共识: 当前处于"高短期结构状态"(变化期)的位置数
        structure_levels = {
            pos: ce.get("current_structure_level", "low")
            for pos, ce in ce_map.items()
            if ce.get("available")
        }
        high_positions = [pos for pos, lvl in structure_levels.items() if lvl == "high"]
        consensus_breakout = len(high_positions) >= self.position_consensus_min

        # Layer B 主窗偏离 (供 self_learning 方向性建议 / auto_scheduler 日志兼容)
        def _primary_dev(pos: str) -> dict[str, Any]:
            prim = per_position.get(pos, {}).get("primary", {})
            over = prim.get("over_digits", []) or []
            under = prim.get("under_digits", []) or []
            direction = "over" if over else ("under" if under else "mixed")
            return {
                "direction": direction,
                "deviation_strength": prim.get("deviation_strength", 0.0),
                "over_digits": over,
                "under_digits": under,
                "adj_p_value": prim.get("adj_p_value"),
            }

        # 汇总各位置变化感知细节 (供自学习/预测消费)
        # 合并 Layer B 偏离字段(仅作观测/方向参考; 【2026-09-02 勘误】原注"实测对下一期
        # 零预测力"表述过度——只押了动量方向便否定整个偏振现象, 回归方向从未检验;
        # 方向裁决已移交 Layer D2, 机会是否存在由 Layer D4 回复力总闸判定) +
        # Layer C 变化感知字段(条件可预测性, 真正与预测模型对齐的对象)。
        breakout_positions = {}
        # 【O-29 可观测性 2026-09-29 复检】形态耗散检测器原为「纯静默」：生产代码路径
        # 上没有任何日志打点，触发与否在日志里完全不可见，复检时无法区分
        # 「本轮真的 0 触发」与「检测器根本没执行 / 因共识闸门未过而整段跳过」。
        # 这里补两条纯 INFO 留痕（不参与任何数值判定、不改任何返回值）：
        #   ① 每轮一条汇总（扫描位置数 / 触发数 / 触发明细）；
        #   ② 每个触发位置一条明细（形态族 kind + 被解释的 over_digits）。
        # 触发率本身极低（约每 21 期 1 个位置），故不构成日志噪声。
        _pe_scan_n = 0
        _pe_hits: list[str] = []
        if consensus_breakout:
            for pos in high_positions:
                ce = per_position[pos]["conditional_edge"]
                entry = {
                    "layer": "C_change_aware",
                    "structure_level": "high",
                    "current_S": ce.get("current_S"),
                    "gain_p_high_vs_low": ce.get("gain_p_high_vs_low"),
                    "layer_hit_rate": ce.get("layer_hit_rate"),
                    "mean_kl_vs_uniform": ce.get("mean_kl_vs_uniform"),
                    # 【2026-08-27 审计修复】补充真实分位数，使 enhanced_predictor 的
                    # _apply_short_window_break_blend 不再回退默认 [0.47,0.59]，
                    # 短窗混合强度 α 的归一化分母用监测器算出的真实 q1/q2。
                    "quantiles": ce.get("quantiles"),
                }
                entry.update(_primary_dev(pos))  # 合并 Layer B 偏离字段, 保下游兼容
                # 【盲点修复 2026-09-2x】形态耗散门: 判定本位置 over_digits 是否源于
                # "已走完的极端形态"(对称回文/长连号)。系统已证此类偏差下一期无可预测
                # 增益(SWB Layer C gain_p≈1.0, 命中≈均匀基线; 无动量/无回复力),
                # 据此把概率推向这些 digit 是"盲猜"(见 pattern_exhaustion)。下游
                # enhanced_predictor._apply_short_window_break_blend 读到 pattern_exhausted
                # 即跳过 over-digit 提权, 回退诚实集成融合。对真实持续偏差零影响。
                _pe = detect_pattern_exhaustion(
                    digits.get(pos) if digits is not None else None,
                    entry.get("over_digits", []),
                    self.short_window,
                )
                entry["pattern_exhausted"] = bool(_pe["exhausted"])
                entry["exhausted_digits"] = _pe["exhausted_digits"]
                entry["exhaustion_kind"] = _pe["kind"]
                breakout_positions[pos] = entry
                _pe_scan_n += 1
                if _pe["exhausted"]:
                    _pe_hits.append(
                        f"{pos}:{_pe['kind']}(digits={_pe['exhausted_digits']})"
                    )
                    _O29_LOG.info(
                        "[O-29][PATTERN-EXHAUSTED] 位置 %s 判定为已走完的极端形态: "
                        "kind=%s digits=%s -> 下游跳过 over-digit 提权，回退诚实融合",
                        pos, _pe["kind"], _pe["exhausted_digits"],
                    )
        try:
            _O29_LOG.info(
                "[O-29][PATTERN-SCAN] 形态耗散扫描完成: consensus_breakout=%s "
                "扫描位置=%d 触发=%d %s",
                consensus_breakout, _pe_scan_n, len(_pe_hits),
                _pe_hits if _pe_hits else "[]",
            )
        except Exception as _pe_log_exc:  # 观测留痕绝不阻断主流程，但异常必须留痕
            # 【审查师 S3 2026-09-30】原为 .debug —— PL5 文件 handler 级别是 INFO，
            # debug 恒不可见，「打点失败」本身反而成了新的静默点，与 O-31 病灶同源。
            # 改 warning 使其可见。该分支仅在 logger 自身抛错时触发，概率≈0，
            # 常态不产生 WARNING；若复检中出现 1 条，应按「日志通道故障」处理。
            _O29_LOG.warning(
                "[O-29][PATTERN-SCAN] 汇总日志写入失败（不影响主流程）: %s",
                _pe_log_exc,
            )

        result = {
            "ok": True,
            "generated_at": now_utc8().isoformat(),
            "short_window": self.short_window,
            "reference_windows": self.reference_windows,
            "position_consensus_min": self.position_consensus_min,
            "fdr_alpha": self.alpha,
            "breakout_layer": "C_change_aware",
            "n_primary_tests": len(primary_pvals),
            "n_primary_significant": len(sig_positions),
            "n_conditional_tests": len(ce_map),
            "n_conditional_significant": len(high_positions),
            "structure_level_consensus": consensus_breakout,
            "high_structure_positions": high_positions,
            "consensus_breakout": consensus_breakout,
            "breakout_detected": bool(consensus_breakout),
            "breakout_positions": breakout_positions,
            "per_position": per_position,
        }

        self._persist_state(result)
        return result

    def _persist_state(self, result: dict[str, Any]) -> None:
        """落盘 state 供预测/自学习消费 (只读结论, 不写生产权重)。"""
        try:
            os.makedirs("models", exist_ok=True)
            # 【审计 H6】记录证据周期：EvidenceGuard 用它做 same-period 校验。
            _latest_period = None
            try:
                _hp = os.path.join("data", "raw", "pl5_history.txt")
                if os.path.exists(_hp):
                    with open(_hp, "r", encoding="utf-8", errors="ignore") as _fh:
                        for _line in _fh:
                            _parts = _line.split()
                            if _parts:
                                _latest_period = _parts[0]
            except Exception as _per_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[StructuralBreak] 证据周期读取失败(置空): {_per_e}")
            # 压缩 per_position 仅留关键字段, 避免 state 文件过大
            compact = {
                "generated_at": result["generated_at"],
                "period": _latest_period,
                "short_window": result["short_window"],
                "reference_windows": result["reference_windows"],
                "position_consensus_min": result["position_consensus_min"],
                "breakout_layer": result["breakout_layer"],
                "breakout_detected": result["breakout_detected"],
                "breakout_positions": result["breakout_positions"],
                "n_primary_significant": result["n_primary_significant"],
                "n_conditional_significant": result["n_conditional_significant"],
                "structure_level_consensus": result["structure_level_consensus"],
                "high_structure_positions": result["high_structure_positions"],
                "per_position_short": {
                    p: {
                        "primary_significant": pp.get("primary_significant", False),
                        "primary": {
                            "p_value": pp["primary"]["p_value"],
                            "adj_p_value": pp["primary"]["adj_p_value"],
                            "fdr_significant": pp["primary"]["fdr_significant"],
                            "deviation_strength": pp["primary"]["deviation_strength"],
                            "over_digits": pp["primary"]["over_digits"],
                            "under_digits": pp["primary"]["under_digits"],
                        },
                        "conditional_edge": pp.get("conditional_edge", {}),
                    }
                    for p, pp in result["per_position"].items()
                    if pp.get("available")
                },
            }
            # 【2026-08-27 修复】原子写：避免 predictor 在写中途读到半截 state(静默回退空 break 状态)
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(_STATE_PATH, compact)
            # 走 PL5 命名空间（模块 logger 的 INFO 会被 root handler 静默丢弃，
            # 见 O-31；代码审查师 S2，2026-09-30）
            _O29_LOG.info(
                f"[StructuralBreak] 已落盘 state: breakout={compact['breakout_detected']} "
                f"positions={list(compact['breakout_positions'].keys())}"
            )
            # 追加 ledger (审计轨迹)
            os.makedirs("logs", exist_ok=True)
            with open(_LEDGER_PATH, "a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "type": "structural_break",
                            "generated_at": result["generated_at"],
                            "breakout_detected": result["breakout_detected"],
                            "breakout_positions": result["breakout_positions"],
                            "n_primary_significant": result["n_primary_significant"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[StructuralBreak] state 落盘失败(忽略): {exc}")

    # ---- Layer C: 变化感知 (预测模型真正利用的对象) ----
    def _conditional_edge_test(
        self, seq: np.ndarray, lag: int = 1, roll_W: int = 60, min_train: int = 200
    ) -> dict[str, Any]:
        """Layer C (变化感知版, 2026-08-26 修正):

        用【滚动窗口】 lag 条件分布做 **无泄漏 walk-forward**: 每期 t 仅用 t 之前的
        最近 roll_W 期估计 lag-1 转移矩阵, 取 cond=P(d_t | d_{t-1}) 预测 top-8, 查
        实际下期是否命中; 同时记 S_t = KL(cond || 均匀) 作为"短期结构强度"。

        关键纠正 (用户点破的逻辑错误): 短期信号的目标不是"全样本突破 0.80 硬顶"
        (那是长期基线), 而是"捕捉变化对预测结果的影响"。故本函数:
          · 输出 current_structure_level (当前短期结构状态: high/mid/low = 变化期/过渡/
            平静期) —— 直接喂给条件预测模型(HMM/iTransformer)做响应。
          · 输出 layer_hit_rate (按 S 分层的各层 OOS 命中率) 与 gain_p_high_vs_low
            (高结构层 vs 低结构层的两比例检验) —— 如实报告变化能否带来可检测增益。
          · 绝不用"全样本 OOS vs 0.80 二项"作 edge 依据 (那是错的尺子)。
          · edge = 当前处于【高短期结构状态】(变化期), 即"检测到变化", 而非对命中率
            的承诺。

        本数据实证: 分层后高结构窗口 vs 平静期 Δ≈+0.002, p≈1.3 —— 短期结构真实但
        极弱, 无可检测增益; 但监测仍如实标注状态, 供预测侧响应, 不伪报。
        """
        from math import erf

        n = len(seq) if seq is not None else 0
        if n < roll_W + lag + 30:
            return {"available": False, "n": int(n)}
        UNIF = np.ones(10) / 10.0
        S = np.full(n, np.nan)
        H = np.zeros(n, dtype=int)
        for t in range(roll_W + 1, n):
            seg = seq[t - roll_W : t]  # 仅 t 之前
            M = np.ones((10, 10)) * 0.1
            aa = seg[:-1].astype(int)
            bb = seg[1:].astype(int)
            np.add.at(M, (aa, bb), 1.0)
            M /= M.sum(axis=1, keepdims=True)
            cond = M[int(seq[t - 1])]
            p = cond + 1e-12
            S[t] = float(np.sum(p * np.log(p / UNIF)))
            top8 = np.argsort(-cond)[:8]
            H[t] = int(seq[t] in top8)
        valid = ~np.isnan(S)
        Sv = S[valid]
        Hv = H[valid]
        if len(Sv) < 60:
            return {"available": False, "n": int(n)}
        q1, q2 = np.quantile(Sv, [1 / 3, 2 / 3])
        low = Hv[Sv < q1]
        mid = Hv[(Sv >= q1) & (Sv < q2)]
        high = Hv[Sv >= q2]
        # 高结构层 vs 低结构层: 两比例 z 检验 (如实报告增益)
        if len(high) > 0 and len(low) > 0:
            p1, n1 = float(high.mean()), len(high)
            p2, n2 = float(low.mean()), len(low)
            pool = (high.sum() + low.sum()) / (n1 + n2)
            se = np.sqrt(pool * (1 - pool) * (1 / n1 + 1 / n2))
            z = (p1 - p2) / se if se > 0 else 0.0
            # 【2026-08-30 修复·严重】双侧 z 检验 p 值公式缺 0.5 因子。
            # 原式 2*(1-erf(|z|/√2)) 在 z=0 时返回 2.0（值域 [0,2] 而非 [0,1]），
            # 实测曾出现 gain_p=1.94 这类非法 p 值（作为 p 值被下游消费）。
            # 正确式: p = 2*(1-Φ(|z|)), Φ(z)=0.5*(1+erf(z/√2))
            #       = 2*(1 - 0.5*(1+erf(|z|/√2))) = 1 - erf(|z|/√2)
            # 与 walkforward_evaluator.py 的正态检验写法保持一致。
            gain_p = 2.0 * (1.0 - 0.5 * (1.0 + erf(abs(z) / np.sqrt(2.0))))
        else:
            gain_p = 1.0
        cur_S = float(S[n - 1])
        cur_level = "high" if cur_S >= q2 else ("mid" if cur_S >= q1 else "low")
        return {
            "available": True,
            "lag": lag,
            "roll_W": roll_W,
            "n": len(Sv),
            "current_structure_level": cur_level,
            "current_S": cur_S,
            "quantiles": [float(q1), float(q2)],
            "layer_hit_rate": {
                "low": float(low.mean()),
                "mid": float(mid.mean()),
                "high": float(high.mean()),
            },
            "gain_p_high_vs_low": float(gain_p),
            "mean_kl_vs_uniform": float(np.nanmean(Sv)),
            "edge": bool(cur_level == "high"),  # edge = 当前处于高结构(变化)状态
        }

    def to_feature_dict(self) -> dict[str, Any]:
        """把最新监测结论转成可供特征工程/预测注入的紧凑 dict。"""
        if not os.path.exists(_STATE_PATH):
            return {}
        try:
            with open(_STATE_PATH, "r", encoding="utf-8") as fh:
                st = json.load(fh)
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[structural_break_monitor] 结构变点检测失败: {_e}")
            return {}
        return st


def run_monitor(short_window: int = DEFAULT_SHORT_WINDOW, position_consensus_min: int = POSITION_CONSENSUS_MIN) -> dict[str, Any]:
    return StructuralBreakMonitor(short_window=short_window, position_consensus_min=position_consensus_min).monitor()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    out = run_monitor()
    print(json.dumps({k: v for k, v in out.items() if k != "per_position"}, ensure_ascii=False, indent=2))
