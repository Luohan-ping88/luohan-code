"""月度成绩单（Monthly Scorecard）——只读、纯函数、零副作用。

设计定位
--------
本模块**只做统计读数与告警门判定**，属于"报表/告警"层。它：

* 不 import 任何模型 / 训练 / 融合模块，不读 pkl，不写任何文件；
* 不改动模型权重、特征、预测契约（``top_k``）等任何模型侧输入；
* 只消费两件外部事实源：
  - ``data/archive/prediction_archive.json``（权威预测归档，键=期号字符串，
    值含 ``predictions.{wan,qian,bai,shi,ge}.top_k``）；
  - ``data/raw/pl5_history.txt``（开奖真源，逐行 ``期号 日期 d1..d5 ...``）。

为什么"逐位命中"而不是"5 位全中"做主判据
------------------------------------------
逐位命中每月有 ``5n`` 个观测；5 位全中只有 ``n`` 个观测。在同等 3 个完整月
（≈85~92 期）下：

* 逐位（p0=0.80，n≈425~460）：MDE ≈ 4.7~4.8pp；
* 全中（p0=0.32768，n≈85~92）：MDE ≈ 12.3~12.7pp。

即全中口径的最小可检出效应是逐位的约 2.6 倍，功效低 2.6 倍——同样的真实退化
在全中口径下大概率"检不出来"。因此**主判据 = 逐位命中**；全中口径（以及
``indep_all5``/``resid_pp``）**只作展示**，不参与判定，避免对同一批数据做双重
检验（双重检验会人为放大假阳性）。

MDE 公式（冻结）
----------------
``MDE_pp = (z_{0.95} + z_{0.80}) * sqrt(p0*(1-p0)/n) * 100``

单侧 α=0.05、power=0.80：``z_{0.95}=1.6448536``、``z_{0.80}=0.8416212``，
和 = ``2.4864748``，模块内以常量 :data:`Z_SUM` = 2.4865 表示（**不使用 1.96**）。

"完整月"定义（日历口径）
------------------------
**禁止**用"期数 ≥ 28"这类经验阈值判断完整性（月长不同、缺期不同，阈值必然误判）。
本模块用日历口径：

1. ``boundary = max(now 所在月份, 最新开奖所在月份)``，称为"进行中边界月"；
2. 某月 ``month < boundary`` 且该月有开奖 → ``complete=True``；
3. ``month >= boundary`` → ``complete=False``（进行中 / 无数据）。

正常情况下 ``now`` 与最新开奖同月，该月即判为不完整；若 ``now`` 已进入下个月
（例如 11 月初回看 10 月），10 月已收官，判为完整月——这符合业务事实，也是
"上月成绩单"能出炉的前提。

告警门规则（B 版，硬规则）
--------------------------
1. 取最近 :data:`GATE_MONTHS`（=3）个 ``complete=True`` 的自然月合并；
2. 主判据 ``p = binomtest(pos_hits, pos_n, 0.80, alternative="less").pvalue``；
3. ``status``（per-look，日常观察）：``p < ALPHA_ALERT(0.01)`` → ``"ALERT"``；
   ``p < ALPHA_WATCH(0.05)`` → ``"WATCH"``；否则 ``"OK"``；
4. ``status_fwer``（对外结论）：把门限除以 :data:`LOOKS_PER_YEAR`（月度看 12 次/年）
   做 Bonferroni 型 FWER 年校正——watch 门 ``0.05/12≈0.00417``、
   alert 门 ``0.01/12≈0.00083``，三态判定同上；
5. **硬规则：单月、单窗口的数值只允许展示，永远不得触发 ALERT/WATCH。**
   门只用 3 个月合并结果；
6. 完整月不足 3 个，或合并后 ``n == 0`` → 两个状态均为 ``"INSUFFICIENT"``，
   不抛异常。

健壮性
------
归档文件缺失 / JSON 坏 / 结构异常 / 历史开奖缺失 → 返回带 ``"error"`` 字段、
且 ``gate.status = "INSUFFICIENT"`` 的 dict，**绝不抛异常**。
某期 ``top_k`` 少于 8 个或含重复 → 按"集合成员判定"（``actual in top_k``）处理，
不崩、也不修正数据。
归档条目本身不是 dict（结构损坏、无法解读）→ 视为"不可用记录"整期跳过，
不污染分母（跳过数记入 ``periods_skipped_malformed``，可与 ``periods_matched``
对账）；条目是 dict 但缺 ``predictions`` 或缺某个位 → 按"该位/该期全不中"计
（这是可判定的"无预测"情形）。

Schema
------
``pl5.monthly_scorecard/1.0``
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime
from pathlib import Path
from typing import Any

try:  # scipy 是项目既有依赖；缺失时用纯 math 精确回退，保证本模块零新依赖
    from scipy.stats import binomtest as _scipy_binomtest
except Exception:  # pragma: no cover - 仅在无 scipy 环境触发
    _scipy_binomtest = None

__all__ = [
    "ALPHA_ALERT",
    "ALPHA_WATCH",
    "BASELINE_ALL5",
    "BASELINE_POS",
    "COVERAGE_WARN_RATE",
    "GATE_MONTHS",
    "LOOKS_PER_YEAR",
    "POSITIONS",
    "SCHEMA",
    "Z_SUM",
    "build_scorecard",
    "load_draws_with_dates",
    "mde_pp",
    "render_scorecard_md",
]

# ── 冻结基线常量（i.i.d. 检验基准，解析值，非拟合；不得改动）────────────────
BASELINE_POS: float = 0.80            # 逐位 top-8 命中基线：8/10
BASELINE_ALL5: float = 0.80**5        # 5 位全中基线：0.8**5 = 0.32768
POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")

# z_{0.95} + z_{0.80}（单侧 α=0.05, power=0.80）= 2.4864748
Z_SUM: float = 2.4865

# ── 告警门策略常量（原样落盘到 policies，便于审计复现）─────────────────────
GATE_MONTHS: int = 3                 # 告警门只看最近 3 个完整月
ALPHA_WATCH: float = 0.05            # per-look watch 门（日常观察）
ALPHA_ALERT: float = 0.01            # per-look alert 门（日常观察）
LOOKS_PER_YEAR: int = 12             # 月度看 12 次/年 → FWER 年校正分母

# ── 归档覆盖可见性阈值（**纯审计/展示口径，不是统计门限**）──────────────────
# 语义：某月"归档有预测的期数 / 该月开奖历史期数"低于该阈值 → 计入
# ``gate.coverage_warn_months``，并把 ``gate.degraded`` 置真（只提示"样本被削弱、
# MDE 已变差"，**不参与 status/status_fwer 的任何判定**）。
# 判定用**严格小于**：``coverage_rate < COVERAGE_WARN_RATE``。
# 实测标定（2026-11）：2026-08 为 28/31 = 0.9032 > 0.9 → **不触发**；
# 2026-03 为 11/31 = 0.3548 → 触发（该月同时因起始截断被 truncated_by_archive 标记）。
COVERAGE_WARN_RATE: float = 0.9

SCHEMA: str = "pl5.monthly_scorecard/1.0"

# 与 src/core/analysis/delta_pattern.py 同约定：src/core/evaluation/ 上三级 = 仓库根
_ROOT: Path = Path(__file__).resolve().parents[3]
ARCHIVE_PATH: Path = _ROOT / "data" / "archive" / "prediction_archive.json"
HISTORY_PATH: Path = _ROOT / "data" / "raw" / "pl5_history.txt"


# ══════════════════════════════════════════════════════════════════════════
# 基础工具：MDE 与二项检验
# ══════════════════════════════════════════════════════════════════════════
def mde_pp(p0: float, n: int) -> float | None:
    """最小可检出效应（percentage point）。

    ``MDE_pp = Z_SUM * sqrt(p0*(1-p0)/n) * 100``

    Args:
        p0: 零假设基线比例（逐位用 0.80，全中用 0.32768）。
        n: 观测数（逐位口径是"期数×5"，全中口径是期数）。

    Returns:
        MDE，单位为百分点（pp）；``n <= 0`` 或 ``p0`` 不在 (0,1) 内时返回 ``None``。
    """
    if n is None or n <= 0:
        return None
    if not (0.0 < float(p0) < 1.0):
        return None
    var = float(p0) * (1.0 - float(p0))
    return Z_SUM * math.sqrt(var / float(n)) * 100.0


def _binom_cdf_le(k: int, n: int, p0: float) -> float:
    """P(X <= k)，X ~ Binomial(n, p0)，纯 math 精确实现（无 scipy 时回退用）。"""
    if n <= 0:
        return 1.0
    k = max(0, min(int(k), int(n)))
    p0 = float(p0)
    if p0 <= 0.0:
        return 1.0
    if p0 >= 1.0:
        return 1.0 if k >= n else 0.0
    log_p0 = math.log(p0)
    log_q0 = math.log1p(-p0)
    total = 0.0
    for i in range(0, k + 1):
        # log C(n,i) = lgamma(n+1) - lgamma(i+1) - lgamma(n-i+1)
        log_comb = (
            math.lgamma(n + 1.0) - math.lgamma(i + 1.0) - math.lgamma(n - i + 1.0)
        )
        total += math.exp(log_comb + i * log_p0 + (n - i) * log_q0)
    return min(1.0, max(0.0, total))


def _p_value_less(hits: int, n: int, p0: float) -> float | None:
    """单侧（``alternative="less"``）二项检验 p 值：H1 为命中率低于基线。

    Args:
        hits: 命中数。
        n: 观测数。
        p0: 零假设基线比例。

    Returns:
        p 值；``n <= 0`` 返回 ``None``。
    """
    if n is None or n <= 0:
        return None
    hits = max(0, min(int(hits), int(n)))
    if _scipy_binomtest is not None:
        return float(_scipy_binomtest(hits, int(n), float(p0), alternative="less").pvalue)
    return _binom_cdf_le(hits, int(n), float(p0))


def _status_from_p(p: float | None, alert_alpha: float, watch_alpha: float) -> str:
    """按 p 值给出三态：``ALERT`` / ``WATCH`` / ``OK``（``p`` 为 None → ``INSUFFICIENT``）。"""
    if p is None:
        return "INSUFFICIENT"
    if p < alert_alpha:
        return "ALERT"
    if p < watch_alpha:
        return "WATCH"
    return "OK"


# ══════════════════════════════════════════════════════════════════════════
# 数据读取
# ══════════════════════════════════════════════════════════════════════════
def load_draws_with_dates(
    path: str | Path | None = None,
) -> dict[str, tuple[str, list[int]]]:
    """读取开奖真源，返回 ``{期号: (日期'YYYY-MM-DD', [5 位数字])}``。

    解析口径与 ``src/core/analysis/delta_pattern.load_history_digits`` 一致
    （``parts[0]=期号``、``parts[2:7]=五位``），但**额外保留日期** ``parts[1]``，
    因此在本模块内独立实现，不改动 ``delta_pattern``。

    位数不足 7 的行、日期不可解析的行一律跳过；纯读取，无副作用。

    Args:
        path: 历史开奖文件路径；``None`` 时用仓库默认 ``data/raw/pl5_history.txt``。

    Returns:
        dict：期号 → (日期字符串, 5 个数字的 list)。
        文件不存在时返回空 dict（由调用方决定如何降级）。
    """
    file_path = Path(path) if path is not None else HISTORY_PATH
    draws: dict[str, tuple[str, list[int]]] = {}
    if not file_path.exists():
        return draws
    text = file_path.read_text(encoding="utf-8", errors="ignore")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 7:
            continue
        date_str = parts[1]
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            continue
        try:
            digits = [int(x) for x in parts[2:7]]
        except ValueError:
            continue
        if len(digits) != 5:
            continue
        draws[str(parts[0])] = (date_str, digits)
    return draws


def _load_archive(path: str | Path | None) -> tuple[dict[str, Any], Path]:
    """读取预测归档。任何异常上抛，由 :func:`build_scorecard` 统一兜底成 error dict。"""
    file_path = Path(path) if path is not None else ARCHIVE_PATH
    if not file_path.exists():
        raise FileNotFoundError(f"预测归档不存在: {file_path}")
    data = json.loads(file_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"预测归档结构异常(期望 dict, 实际 {type(data).__name__})")
    if not data:
        raise ValueError("预测归档为空 dict")
    return data, file_path


# ══════════════════════════════════════════════════════════════════════════
# 命中计算与聚合
# ══════════════════════════════════════════════════════════════════════════
def _top_k_set(predictions: Any, pos: str) -> set[int]:
    """取某位 ``top_k`` 的数字集合（集合语义：少于 8 个 / 含重复都不崩）。"""
    if not isinstance(predictions, dict):
        return set()
    entry = predictions.get(pos)
    if not isinstance(entry, dict):
        return set()
    top_k = entry.get("top_k")
    if not isinstance(top_k, (list, tuple, set)):
        return set()
    result: set[int] = set()
    for value in top_k:
        try:
            result.add(int(value))
        except (TypeError, ValueError):
            continue
    return result


def _period_hits(predictions: Any, digits: list[int]) -> tuple[int, int]:
    """计算单期 (逐位命中数 0-5, 5 位全中 0/1)。"""
    pos_hits = 0
    all5 = True
    for idx, pos in enumerate(POSITIONS):
        if int(digits[idx]) in _top_k_set(predictions, pos):
            pos_hits += 1
        else:
            all5 = False
    return pos_hits, (1 if all5 else 0)


def _empty_aggregate(n: int = 0, pos_hits: int = 0, all5_hits: int = 0) -> dict[str, Any]:
    """构造聚合行（月 / YTD / 全归档共用同一 schema）。"""
    n = int(n)
    pos_hits = int(pos_hits)
    all5_hits = int(all5_hits)
    pos_n = n * len(POSITIONS)
    pos_rate = (pos_hits / pos_n) if pos_n > 0 else None
    all5_rate = (all5_hits / n) if n > 0 else None
    indep_all5 = (pos_rate**5) if pos_rate is not None else None
    resid_pp = (
        (all5_rate - indep_all5) * 100.0
        if (all5_rate is not None and indep_all5 is not None)
        else None
    )
    return {
        "n": n,
        "pos_hits": pos_hits,
        "pos_n": pos_n,
        "pos_rate": pos_rate,
        "all5_hits": all5_hits,
        "all5_rate": all5_rate,
        "indep_all5": indep_all5,
        "resid_pp": resid_pp,
        "mde_pos_pp": mde_pp(BASELINE_POS, pos_n),
        "mde_all5_pp": mde_pp(BASELINE_ALL5, n),
        "p_pos": _p_value_less(pos_hits, pos_n, BASELINE_POS),
        "p_all5": _p_value_less(all5_hits, n, BASELINE_ALL5),
    }


def _month_key(date_str: str) -> str:
    """``'YYYY-MM-DD'`` → ``'YYYY-MM'``（此前的格式已由 load 阶段校验）。"""
    return date_str[:7]


def _period_num(period: Any) -> int | None:
    """期号转整数（用于"归档覆盖区间"比较）；不可解析返回 ``None``。"""
    try:
        return int(str(period).strip())
    except (TypeError, ValueError):
        return None


def _history_month_index(
    draws: dict[str, tuple[str, list[int]]],
) -> dict[str, dict[str, Any]]:
    """按自然月索引**全部开奖历史**（与是否有预测无关）。

    Args:
        draws: :func:`load_draws_with_dates` 的返回值。

    Returns:
        ``{'YYYY-MM': {'periods': [期号...], 'first_period': 该月最早开奖期号,
        'count': 该月开奖期数}}``；``first_period`` 按**日期**取最早
        （同日期时按期号），用于判定"归档起始截断"。
        该月度覆盖口径回答的是"这个月到底开了多少期"，因此不受归档影响。
    """
    index: dict[str, dict[str, Any]] = {}
    for period, (date_str, _digits) in draws.items():
        month = _month_key(date_str)
        bucket = index.setdefault(month, {"periods": [], "earliest": ("", ""), "count": 0})
        bucket["periods"].append(str(period))
        bucket["count"] += 1
        key = (date_str, str(period))
        if bucket["earliest"][0] == "" or key < bucket["earliest"]:
            bucket["earliest"] = key
    for bucket in index.values():
        bucket["first_period"] = bucket["earliest"][1]
    return index


def _coerce_now(now: Any) -> datetime:
    """把 ``now`` 归一成 ``datetime``（None → ``datetime.now()``；支持 ISO 字符串/date）。"""
    if now is None:
        return datetime.now()
    if isinstance(now, datetime):
        return now
    if isinstance(now, date):
        return datetime(now.year, now.month, now.day)
    if isinstance(now, str):
        text = now.strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return datetime.now()
    return datetime.now()


def _baseline_block() -> dict[str, float]:
    """冻结基线快照（落盘供审计对账）。"""
    return {"pos_top8": BASELINE_POS, "all5": BASELINE_ALL5}


def _policies_block() -> dict[str, Any]:
    """告警门策略快照（常量原样落盘，便于审计复现，禁止运行时改口径）。"""
    return {
        "gate_metric": "pos_hit",
        "gate_months": GATE_MONTHS,
        "alpha_watch": ALPHA_WATCH,
        "alpha_alert": ALPHA_ALERT,
        "looks_per_year": LOOKS_PER_YEAR,
        "alpha_fwer_watch": ALPHA_WATCH / float(LOOKS_PER_YEAR),
        "alpha_fwer_alert": ALPHA_ALERT / float(LOOKS_PER_YEAR),
        "fwer_method": "bonferroni_looks_per_year",
        "z_sum": Z_SUM,
        "alpha_one_sided": 0.05,
        "power": 0.80,
        "mde_formula": "MDE_pp = Z_SUM * sqrt(p0*(1-p0)/n) * 100",
        "positions": list(POSITIONS),
        "baseline_pos": BASELINE_POS,
        "baseline_all5": BASELINE_ALL5,
        "complete_month_rule": (
            "boundary = max(now 所在月份, 最新开奖所在月份); "
            "complete = (month < boundary) and 该月有开奖"
        ),
        "single_month_policy": "display_only_never_alerts",
        "all5_policy": "display_only_not_used_in_gate",
        "coverage_warn_rate": COVERAGE_WARN_RATE,
        "coverage_warn_rule": "coverage_rate < COVERAGE_WARN_RATE (严格小于)；degraded = bool(coverage_warn_months)",
        "coverage_policy": "audit_only_never_changes_status",
        "alternative": "less",
    }


def _insufficient_gate(reason: str) -> dict[str, Any]:
    """构造 INSUFFICIENT 门（不足 3 个完整月 / n=0 / 数据异常时统一出口）。"""
    return {
        "status": "INSUFFICIENT",
        "status_fwer": "INSUFFICIENT",
        "p": None,
        "p_fwer_alpha": ALPHA_WATCH / float(LOOKS_PER_YEAR),
        "p_fwer_alert_alpha": ALPHA_ALERT / float(LOOKS_PER_YEAR),
        "n": 0,
        "hits": 0,
        "rate": None,
        "months": [],
        "mde_pos_pp": None,
        # —— 覆盖审计字段（只读展示，恒不参与 status 判定）——
        "coverage_warn_months": [],
        "degraded": False,
        "reason": reason,
    }


def _coverage_warn(window: list[dict[str, Any]]) -> list[str]:
    """门窗口内 ``coverage_rate < COVERAGE_WARN_RATE`` 的月份（严格小于）。

    ``coverage_rate`` 为 ``None``（该月历史期数为 0，理论上不会出现在门窗口里）
    时**不计入**——"无数据"与"覆盖不足"是两件事，不能混为一谈。
    """
    warns: list[str] = []
    for row in window:
        rate = row.get("coverage_rate")
        if rate is None:
            continue
        if float(rate) < COVERAGE_WARN_RATE:
            warns.append(str(row.get("month")))
    return warns


def _coverage_reason_suffix(window: list[dict[str, Any]], warns: list[str]) -> str:
    """``degraded`` 时追加的 reason 片段：``；⚠ 覆盖不足: 2026-03 11/31``。"""
    if not warns:
        return ""
    by_month = {str(row.get("month")): row for row in window}
    parts: list[str] = []
    for month in warns:
        row = by_month.get(month) or {}
        parts.append(
            f"{month} {int(row.get('archived_periods') or 0)}/"
            f"{int(row.get('history_periods') or 0)}"
        )
    return "；⚠ 覆盖不足: " + ", ".join(parts)


def _build_gate(month_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """按 B 版规则构建告警门（只看最近 GATE_MONTHS 个完整月的逐位合并结果）。"""
    complete = [row for row in month_rows if row.get("complete")]
    if len(complete) < GATE_MONTHS:
        return _insufficient_gate(
            f"完整月不足 {GATE_MONTHS} 个(当前 {len(complete)} 个)，门不判定"
        )
    window = complete[-GATE_MONTHS:]
    n_periods = sum(int(row["n"]) for row in window)
    pos_hits = sum(int(row["pos_hits"]) for row in window)
    all5_hits = sum(int(row["all5_hits"]) for row in window)
    pos_n = n_periods * len(POSITIONS)
    months = [str(row["month"]) for row in window]
    if n_periods <= 0 or pos_n <= 0:
        return _insufficient_gate("合并窗口内 n=0，门不判定")

    p = _p_value_less(pos_hits, pos_n, BASELINE_POS)
    alpha_fwer_watch = ALPHA_WATCH / float(LOOKS_PER_YEAR)
    alpha_fwer_alert = ALPHA_ALERT / float(LOOKS_PER_YEAR)
    status = _status_from_p(p, ALPHA_ALERT, ALPHA_WATCH)
    status_fwer = _status_from_p(p, alpha_fwer_alert, alpha_fwer_watch)
    rate = pos_hits / pos_n
    # 覆盖审计：只提示"样本被缺失削弱、MDE 已变差"，**绝不参与 status 判定**
    coverage_warn_months = _coverage_warn(window)
    degraded = bool(coverage_warn_months)
    return {
        # —— 判定字段（主判据 = 逐位）——
        "status": status,
        "status_fwer": status_fwer,
        "p": p,
        "p_fwer_alpha": alpha_fwer_watch,
        "p_fwer_alert_alpha": alpha_fwer_alert,
        # n / hits / rate 均为**逐位观测**口径（与 p 的分母一致）
        "n": pos_n,
        "hits": pos_hits,
        "rate": rate,
        "months": months,
        "mde_pos_pp": mde_pp(BASELINE_POS, pos_n),
        # —— 仅展示字段（不参与判定）——
        "n_periods": n_periods,
        "all5_hits": all5_hits,
        "all5_rate": (all5_hits / n_periods) if n_periods > 0 else None,
        "p_all5_display_only": _p_value_less(all5_hits, n_periods, BASELINE_ALL5),
        "mde_all5_pp": mde_pp(BASELINE_ALL5, n_periods),
        # —— 覆盖审计字段（只读；degraded 不改变 status/status_fwer）——
        "coverage_warn_months": coverage_warn_months,
        "degraded": degraded,
        "reason": (
            f"最近 {GATE_MONTHS} 个完整月({'/'.join(months)})合并: "
            f"逐位 {pos_hits}/{pos_n}={rate:.4f}, p={0.0 if p is None else p:.4f}; "
            f"全中 {all5_hits}/{n_periods} 仅展示不参与判定"
            + _coverage_reason_suffix(window, coverage_warn_months)
        ),
    }


# ══════════════════════════════════════════════════════════════════════════
# 主入口
# ══════════════════════════════════════════════════════════════════════════
def build_scorecard(
    archive_path: str | Path | None = None,
    history_path: str | Path | None = None,
    now: datetime | str | None = None,
) -> dict[str, Any]:
    """构建月度成绩单（纯函数，只读，零副作用）。

    Args:
        archive_path: 预测归档路径；``None`` → 仓库默认归档。
        history_path: 开奖历史路径；``None`` → 仓库默认 ``pl5_history.txt``。
        now: 判定"当月/进行中"的参考时间；``None`` → 系统当前时间。

    Returns:
        dict，schema = :data:`SCHEMA`，键包含：
        ``schema``、``generated_at``、``baseline``、``policies``、``sources``、
        ``months``、``current_month``、``ytd``、``all``、``gate``，
        以及覆盖审计字段 ``periods_missed_in_archive`` /
        ``periods_missed_in_archive_list`` / ``periods_before_archive_start`` /
        ``coverage``（= ``{history_periods, archived_periods, coverage_rate,
        periods_missed_in_archive, periods_before_archive_start}``，与"全归档"行同源）。
        数据异常时额外含 ``error``，且 ``gate.status = "INSUFFICIENT"``。

    覆盖口径（只读、只展示，**不参与任何判定**）：
        * 月行 ``history_periods`` = 该自然月在开奖历史中的期数（与预测无关）；
          ``archived_periods`` = 其中归档有预测的期数（恒等于 ``n``）；
          ``coverage_rate = archived_periods / history_periods``（``history_periods
          == 0`` 时为 ``None``）；
        * ``truncated_by_archive`` = 该月含全归档最早期号，且该期号不是该月在历史里的
          首期（标记"归档起始截断"，如 2026-03 只从 20262070 起有预测）；
        * ``periods_missed_in_archive`` 只统计"归档覆盖期号区间内"真正的缺数，
          **不含**归档起始之前的截断期；截断期数另见
          ``periods_before_archive_start``（两者之和 + ``archived`` =
          ``coverage.history_periods``）。
        * ``gate.degraded`` 仅反映"门窗口内样本被缺失削弱、MDE 已变差"，
          **绝不改变 status/status_fwer**。

    Raises:
        无。任何异常都被捕获并折叠为带 ``error`` 字段的结果 dict。
    """
    now_dt = _coerce_now(now)
    generated_at = now_dt.isoformat()

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": generated_at,
        "baseline": _baseline_block(),
        "policies": _policies_block(),
        "sources": {
            "archive": str(Path(archive_path) if archive_path is not None else ARCHIVE_PATH),
            "history": str(Path(history_path) if history_path is not None else HISTORY_PATH),
        },
        "months": [],
        "current_month": None,
        "ytd": _empty_aggregate(),
        "all": _empty_aggregate(),
        # 覆盖审计字段的降级默认值（数据源不可用时也保持键齐全、可安全格式化）
        "periods_missed_in_archive": None,
        "periods_missed_in_archive_list": [],
        "periods_before_archive_start": None,
        "coverage": {
            "history_periods": 0,
            "archived_periods": 0,
            "coverage_rate": None,
            "periods_missed_in_archive": None,
            "periods_before_archive_start": None,
        },
        "gate": _insufficient_gate("数据源不可用，门不判定"),
    }

    try:
        archive, archive_file = _load_archive(archive_path)
        result["sources"]["archive"] = str(archive_file)
    except Exception as exc:  # 数据源异常绝不外抛：报表层必须永远能出数
        result["error"] = f"预测归档不可用: {exc}"
        result["gate"] = _insufficient_gate(f"预测归档不可用: {exc}")
        return result

    history_file = Path(history_path) if history_path is not None else HISTORY_PATH
    result["sources"]["history"] = str(history_file)
    try:
        draws = load_draws_with_dates(history_file)
    except Exception as exc:
        result["error"] = f"开奖历史不可用: {exc}"
        result["gate"] = _insufficient_gate(f"开奖历史不可用: {exc}")
        return result
    if not draws:
        result["error"] = f"开奖历史为空或不可解析: {history_file}"
        result["gate"] = _insufficient_gate("开奖历史为空或不可解析，门不判定")
        return result

    # —— 逐期累计（只统计"归档有预测 且 已开奖"的期；未开奖期一律不计入任何 n）——
    month_acc: dict[str, list[int]] = {}   # 'YYYY-MM' -> [n, pos_hits, all5_hits]
    year_acc: dict[str, list[int]] = {}    # 'YYYY'    -> [n, pos_hits, all5_hits]
    total = [0, 0, 0]                      # [n, pos_hits, all5_hits]
    matched_periods = 0
    skipped_no_draw = 0
    skipped_malformed = 0
    # 【对账有效性过滤 2026-11-07】回溯补录期（predicted_at 晚于开奖，实测命中率
    # 0.8000 vs 盘前 0.7608）不计入任何分母——否则月度读数被抬高、告警门被推向
    # 假阴性。只读过滤：不动 complete 定义、不动门限、不动 status。
    skipped_retrofilled = 0
    retrofilled_periods: list[str] = []
    latest_date = ""

    for period in sorted(archive.keys(), key=str):
        entry = archive.get(period)
        if not isinstance(entry, dict):
            # 结构损坏的条目（无法解读）→ 整期跳过，不污染分母
            skipped_malformed += 1
            continue
        if entry.get("reconciliation", {}).get("valid", True) is False:
            skipped_retrofilled += 1
            retrofilled_periods.append(str(period))
            continue
        draw = draws.get(str(period))
        if draw is None:
            # 有归档无开奖（如最新一期）→ 不计入任何 n
            skipped_no_draw += 1
            continue
        date_str, digits = draw
        if not isinstance(digits, list) or len(digits) != 5:
            continue
        predictions = entry.get("predictions")
        pos_hits, all5_hit = _period_hits(predictions, digits)

        month_key = _month_key(date_str)
        year_key = date_str[:4]
        for acc, key in ((month_acc, month_key), (year_acc, year_key)):
            bucket = acc.setdefault(key, [0, 0, 0])
            bucket[0] += 1
            bucket[1] += pos_hits
            bucket[2] += all5_hit
        total[0] += 1
        total[1] += pos_hits
        total[2] += all5_hit
        matched_periods += 1
        if date_str > latest_date:
            latest_date = date_str

    result["periods_matched"] = matched_periods
    result["periods_skipped_no_draw"] = skipped_no_draw
    result["periods_skipped_malformed"] = skipped_malformed
    # 【对账有效性过滤 2026-11-07】剔除明细的可见性（与 periods_skipped_* 同风格，
    # 只展示不参与判定），否则"月度 n 变少"无法对账。
    result["periods_skipped_retrofilled"] = skipped_retrofilled
    result["retrofilled_periods_sample"] = retrofilled_periods[:10]

    if matched_periods == 0:
        result["error"] = "归档与开奖历史无交集，无法统计"
        result["gate"] = _insufficient_gate("归档与开奖历史无交集，门不判定")
        return result

    # ══════════════════════════════════════════════════════════════════════
    # 归档覆盖可见性（QA P2-①：让"有开奖但归档无预测"不再对门隐形）
    #   口径全部只读、只展示：不改 complete 定义、不改任何门限、不改 status。
    # ══════════════════════════════════════════════════════════════════════
    history_index = _history_month_index(draws)
    archive_keys = {str(key) for key in archive.keys()}
    arch_nums = [num for num in (_period_num(key) for key in archive_keys) if num is not None]
    min_arch_num = min(arch_nums) if arch_nums else None
    max_arch_num = max(arch_nums) if arch_nums else None

    # 归档覆盖区间内"历史有开奖、归档无预测"的期数（真正的缺数）
    missed_periods: list[str] = []
    before_archive_start = 0
    for period, (date_str, _digits) in draws.items():
        num = _period_num(period)
        if num is None or min_arch_num is None or max_arch_num is None:
            continue
        if str(period) in archive_keys:
            continue
        if min_arch_num <= num <= max_arch_num:
            missed_periods.append(str(period))
        elif num < min_arch_num and _month_key(date_str) in month_acc:
            # 归档起始截断（如 2026-03 的 2026050–2026069）：不含在"缺数"里，
            # 但必须单列，否则"覆盖 241/216/5"三个数字对不上账。
            before_archive_start += 1

    # 全归档最早期号及其所在月（用于 truncated_by_archive 标记）
    earliest_arch_period: str | None = None
    if min_arch_num is not None:
        for key in sorted(archive_keys):
            if _period_num(key) == min_arch_num:
                earliest_arch_period = key
                break
    earliest_month: str | None = None
    if earliest_arch_period is not None and earliest_arch_period in draws:
        earliest_month = _month_key(draws[earliest_arch_period][0])
    elif month_acc:
        earliest_month = min(month_acc.keys())

    result["periods_missed_in_archive"] = len(missed_periods)
    result["periods_missed_in_archive_list"] = sorted(missed_periods)
    result["periods_before_archive_start"] = before_archive_start

    # —— 完整月边界：max(now 所在月份, 最新开奖所在月份) ——
    now_month = f"{now_dt.year:04d}-{now_dt.month:02d}"
    latest_month = _month_key(latest_date)
    boundary_month = max(now_month, latest_month)

    month_rows: list[dict[str, Any]] = []
    for month_key in sorted(month_acc.keys()):
        n, pos_hits, all5_hits = month_acc[month_key]
        row: dict[str, Any] = {
            "month": month_key,
            "complete": bool(month_key < boundary_month and n > 0),
        }
        row.update(_empty_aggregate(n, pos_hits, all5_hits))
        # —— 覆盖字段（只读展示，不影响 complete / gate）——
        hist_bucket = history_index.get(month_key)
        history_periods = int(hist_bucket["count"]) if hist_bucket else 0
        row["history_periods"] = history_periods
        row["archived_periods"] = n
        row["coverage_rate"] = (n / history_periods) if history_periods > 0 else None
        row["truncated_by_archive"] = bool(
            earliest_month is not None
            and month_key == earliest_month
            and hist_bucket is not None
            and str(hist_bucket["first_period"]) != str(earliest_arch_period)
        )
        month_rows.append(row)
    result["months"] = month_rows

    # —— 当月（进行中）行：不参与 gate ——
    current_row = next((row for row in month_rows if row["month"] == now_month), None)
    if current_row is None:
        current_row = {"month": now_month, "complete": False}
        current_row.update(_empty_aggregate())
        hist_bucket = history_index.get(now_month)
        history_periods = int(hist_bucket["count"]) if hist_bucket else 0
        current_row["history_periods"] = history_periods
        current_row["archived_periods"] = 0
        current_row["coverage_rate"] = 0.0 if history_periods > 0 else None
        current_row["truncated_by_archive"] = False
    else:
        current_row = dict(current_row)
        current_row["complete"] = False
    result["current_month"] = current_row

    def _coverage_sum(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """聚合一组月行的覆盖口径（供 YTD / 全归档 / 顶层 coverage 复用）。"""
        hist_sum = sum(int(row.get("history_periods") or 0) for row in rows)
        arch_sum = sum(int(row.get("archived_periods") or 0) for row in rows)
        return {
            "history_periods": hist_sum,
            "archived_periods": arch_sum,
            "coverage_rate": (arch_sum / hist_sum) if hist_sum > 0 else None,
        }

    # —— YTD：按开奖日期年份（取最新开奖所在年，"当年"以数据实际覆盖为准）——
    year_key = latest_date[:4]
    y_n, y_pos, y_all5 = year_acc.get(year_key, [0, 0, 0])
    ytd_row: dict[str, Any] = {"year": year_key, "complete": False}
    ytd_row.update(_empty_aggregate(y_n, y_pos, y_all5))
    ytd_row.update(_coverage_sum([row for row in month_rows if row["month"].startswith(year_key)]))
    result["ytd"] = ytd_row

    # —— 全归档累计 ——
    all_row: dict[str, Any] = {"scope": "all_periods", "complete": False}
    all_row.update(_empty_aggregate(total[0], total[1], total[2]))
    all_coverage = _coverage_sum(month_rows)
    all_row.update(all_coverage)
    result["all"] = all_row

    # —— 顶层覆盖汇总（与"全归档"行同源，便于单点核对）——
    result["coverage"] = dict(
        all_coverage,
        periods_missed_in_archive=len(missed_periods),
        periods_before_archive_start=before_archive_start,
    )

    # —— 告警门（只看完整月；单月/单窗口永不触发）——
    result["gate"] = _build_gate(month_rows)
    return result


# ══════════════════════════════════════════════════════════════════════════
# Markdown 渲染（纯字符串拼接，供复盘报告复用）
# ══════════════════════════════════════════════════════════════════════════
def _fmt_ratio(rate: float | None, num: int | None, den: int | None, digits: int = 4) -> str:
    """``0.7556 (102/135)`` 形式；无数据返回 ``—``。"""
    if rate is None:
        return "—"
    if num is None or den is None:
        return f"{rate:.{digits}f}"
    return f"{rate:.{digits}f} ({int(num)}/{int(den)})"


def _fmt_pp(value: float | None, digits: int = 2) -> str:
    """百分点数值（带符号）；无数据返回 ``—``。"""
    if value is None:
        return "—"
    return f"{value:+.{digits}f}pp"


def _fmt_mde(value: float | None, digits: int = 2) -> str:
    """MDE（百分点）；无数据返回 ``—``。"""
    if value is None:
        return "—"
    return f"±{value:.{digits}f}pp"


def _fmt_periods(row: dict[str, Any]) -> str:
    """期数列：``27 (27/27)`` / ``28 (28/31)`` / ``11 (11/31)⚠️``。

    ``⚠️`` 仅当 ``truncated_by_archive`` 或 ``coverage_rate < COVERAGE_WARN_RATE``；
    无覆盖字段（旧版入参 / 降级行）时退化为纯期数，保证渲染永不崩。
    """
    n = int(row.get("n") or 0)
    archived = row.get("archived_periods")
    history = row.get("history_periods")
    if archived is None or history is None:
        return f"{n}"
    flag = ""
    coverage = row.get("coverage_rate")
    if row.get("truncated_by_archive") or (
        coverage is not None and float(coverage) < COVERAGE_WARN_RATE
    ):
        flag = "⚠️"
    return f"{n} ({int(archived)}/{int(history)}){flag}"


def _row_cells(label: str, row: dict[str, Any]) -> str:
    """把聚合行渲染成 md 表格一行（列：月份|期数|逐位率|5位全中|独立推算|残差|MDE）。"""
    indep = row.get("indep_all5")
    return (
        f"| {label} "
        f"| {_fmt_periods(row)} "
        f"| {_fmt_ratio(row.get('pos_rate'), row.get('pos_hits'), row.get('pos_n'))} "
        f"| {_fmt_ratio(row.get('all5_rate'), row.get('all5_hits'), row.get('n'))} "
        f"| {'—' if indep is None else f'{indep:.4f}'} "
        f"| {_fmt_pp(row.get('resid_pp'))} "
        f"| {_fmt_mde(row.get('mde_pos_pp'))} |"
    )


def render_scorecard_md(scorecard: dict[str, Any]) -> str:
    """把 :func:`build_scorecard` 结果渲染成复盘报告的一节 markdown。

    Args:
        scorecard: :func:`build_scorecard` 的返回值。

    Returns:
        markdown 文本（以空行开头，便于直接追加到既有报告）。数据异常时返回
        一节带错误说明的降级文本，绝不抛异常。
    """
    if not isinstance(scorecard, dict):
        return "\n### 月度成绩单（当月 / YTD / 全归档）\n\n> 成绩单数据不可用（输入非 dict）。\n"

    lines: list[str] = ["", "### 月度成绩单（当月 / YTD / 全归档）", ""]
    error = scorecard.get("error")
    if error:
        lines.append(f"> ⚠️ 成绩单数据不完整：{error}（门状态 INSUFFICIENT，不影响主复盘）")
        lines.append("")

    lines.append("| 月份 | 期数 | 逐位率 | 5位全中 | 独立推算 | 残差 | 当月MDE |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")

    for row in scorecard.get("months") or []:
        label = str(row.get("month"))
        if not row.get("complete"):
            label = f"{label}（进行中）"
        lines.append(_row_cells(label, row))

    current = scorecard.get("current_month") or {}
    months = scorecard.get("months") or []
    if isinstance(current, dict) and int(current.get("n") or 0) > 0:
        if not any(str(m.get("month")) == str(current.get("month")) for m in months):
            lines.append(_row_cells(f"{current.get('month')}（当月，进行中）", current))

    ytd = scorecard.get("ytd") or {}
    if isinstance(ytd, dict):
        lines.append(_row_cells(f"**YTD {ytd.get('year', '')}**", ytd))
    all_row = scorecard.get("all") or {}
    if isinstance(all_row, dict):
        lines.append(_row_cells("**全归档**", all_row))
    lines.append("")

    gate = scorecard.get("gate") or {}
    status = gate.get("status", "INSUFFICIENT")
    status_fwer = gate.get("status_fwer", "INSUFFICIENT")
    p = gate.get("p")
    p_text = "—" if p is None else f"{float(p):.4f}"
    coverage_warn_months = list(gate.get("coverage_warn_months") or [])
    degraded = bool(gate.get("degraded"))
    degraded_text = ""
    if degraded:
        by_month = {str(row.get("month")): row for row in (scorecard.get("months") or [])}
        parts = []
        for month in coverage_warn_months:
            row = by_month.get(month) or {}
            parts.append(
                f"{month} {int(row.get('archived_periods') or 0)}/"
                f"{int(row.get('history_periods') or 0)}"
            )
        degraded_text = " · ⚠ 覆盖不足: " + ", ".join(parts)
    lines.append(
        f"**告警门（连续 {GATE_MONTHS} 个完整月累计，逐位）**：{status} "
        f"p={p_text} n={int(gate.get('n') or 0)} · 对外（FWER 年校正）{status_fwer}"
        f"{degraded_text}"
    )
    gate_months = gate.get("months") or []
    if gate_months:
        lines.append(
            f"- 参与月份：{', '.join(str(m) for m in gate_months)}"
            f"（完整月，共 {int(gate.get('n_periods') or 0)} 期 / 逐位 "
            f"{int(gate.get('n') or 0)} 观测），逐位 {int(gate.get('hits') or 0)}/"
            f"{int(gate.get('n') or 0)}，MDE≈{_fmt_mde(gate.get('mde_pos_pp'))}"
        )
        lines.append(
            f"- 5 位全中口径仅展示：{int(gate.get('all5_hits') or 0)}/"
            f"{int(gate.get('n_periods') or 0)}，不参与判定（观测数少 5 倍，MDE≈"
            f"{_fmt_mde(gate.get('mde_all5_pp'))}，功效约为逐位的 1/2.6）"
        )
    else:
        lines.append(f"- 门理由：{gate.get('reason', '完整月不足，门不判定')}")
    lines.append("")
    lines.append("> 单月数值仅供观察，不触发告警；本门只看连续 3 个完整月的合并结果。")
    # 【对账有效性 2026-11-07】剔除可见性：让"月度 n 为何变少"可对账。
    _retro_n = int(scorecard.get("periods_skipped_retrofilled") or 0)
    if _retro_n:
        _sample = ", ".join(str(x) for x in (scorecard.get("retrofilled_periods_sample") or []))
        lines.append(
            f"> 已剔除回溯补录期 {_retro_n} 期"
            f"（predicted_at 晚于开奖，见归档 reconciliation 标记"
            f"{'：' + _sample + '…' if _sample else ''}）——这些是开奖后回放，"
            f"命中率被抬高，不计入任何分母。"
        )
    lines.append("")
    return "\n".join(lines)
