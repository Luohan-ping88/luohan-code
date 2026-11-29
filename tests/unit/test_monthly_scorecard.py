"""月度成绩单 ``src.core.evaluation.monthly_scorecard`` 单元测试。

设计原则
--------
1. **全部合成数据**（``tmp_path`` 落临时文件），不依赖生产文件的实时状态——
   生产归档每期都在变，测试必须自证。
2. 只测"读数与门判定"这一层，绝不触碰模型/权重/特征/预测契约。
3. 保留**反向用例**：单月极低但 3 个月合并正常时，门必须 OK
   （防止"单月刷告警"这类假阳性复发）。
4. 额外一条"生产数据冒烟"用例只断言不随数据增长而失效的不变量，
   并用 ``skipif`` 保护（归档缺失即跳过）。
"""

from __future__ import annotations

import calendar
import json
import math
from datetime import datetime
from pathlib import Path

import pytest

from src.core.evaluation.monthly_scorecard import (
    ALPHA_ALERT,
    ALPHA_WATCH,
    BASELINE_ALL5,
    BASELINE_POS,
    COVERAGE_WARN_RATE,
    GATE_MONTHS,
    LOOKS_PER_YEAR,
    POSITIONS,
    SCHEMA,
    Z_SUM,
    _binom_cdf_le,
    _fmt_periods,
    build_scorecard,
    load_draws_with_dates,
    mde_pp,
    render_scorecard_md,
)

ROOT = Path(__file__).resolve().parents[2]
PROD_ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"


# ══════════════════════════════════════════════════════════════════════════
# 合成数据构造工具
# ══════════════════════════════════════════════════════════════════════════
def _digits_for(index: int) -> list[int]:
    """确定性生成 5 位号码（同一 index 永远同一组号）。"""
    return [(index + off) % 10 for off in range(5)]


def _top_k(actual: int, include: bool) -> list[int]:
    """构造 8 个互不相同的数字：include=True 时包含实际开奖数字。"""
    others = [d for d in range(10) if d != actual]
    if include:
        return [actual] + others[:7]
    return others[:8]


def _archive_entry(period: str, digits: list[int], pos_hits: int) -> dict:
    """按"前 pos_hits 位命中、其余位不命中"构造一期归档记录。"""
    predictions = {}
    for idx, pos in enumerate(POSITIONS):
        predictions[pos] = {"top_k": _top_k(digits[idx], include=(idx < pos_hits))}
    return {"period": int(period), "predictions": predictions}


def _write_case(
    tmp_path: Path,
    month_specs: list[tuple[str, list[int]]],
    extra_no_draw: int = 0,
    archive_mutator=None,
    drop_archive: set[int] | None = None,
) -> tuple[Path, Path]:
    """按 ``[(YYYY-MM, [每期逐位命中数...]), ...]`` 写临时归档 + 历史文件。

    Args:
        tmp_path: pytest 临时目录。
        month_specs: 月份 → 该月每期的逐位命中数（0..5）；期数 = len(list)。
        extra_no_draw: 额外追加多少期"有归档但无开奖"的记录（模拟最新未开奖期）。
        archive_mutator: 可选，接收 archive dict 原地修改（用于构造异常结构）。
        drop_archive: 可选，**全局期序号**集合（0 起，按 month_specs 顺序展平）：
            这些期仍写进开奖历史，但**不写进归档**——用于构造"有开奖但归档无预测"
            的缺数 / 起始截断场景。

    Returns:
        (archive_path, history_path)
    """
    archive: dict[str, dict] = {}
    history_lines: list[str] = []
    period_no = 2026001
    global_index = 0
    drop = drop_archive or set()
    for month, hits_list in month_specs:
        year, mon = (int(x) for x in month.split("-"))
        max_day = calendar.monthrange(year, mon)[1]
        if len(hits_list) > 3 * max_day:
            raise ValueError(f"{month} 合成期数超限（>{3 * max_day} 期）")
        for i, pos_hits in enumerate(hits_list):
            period = str(period_no)
            digits = _digits_for(period_no)
            # 期数可超过当月天数：日期取模回绕，保证 "YYYY-MM-DD" 始终合法
            date_str = f"{month}-{(i % max_day) + 1:02d}"
            if global_index not in drop:
                archive[period] = _archive_entry(period, digits, pos_hits)
            history_lines.append(
                f"{period} {date_str} " + " ".join(str(d) for d in digits) + " 0 0 100000"
            )
            period_no += 1
            global_index += 1
    for k in range(extra_no_draw):
        period = str(period_no + k)
        archive[period] = _archive_entry(period, _digits_for(period_no + k), 5)

    if archive_mutator is not None:
        archive_mutator(archive)

    archive_path = tmp_path / "prediction_archive.json"
    archive_path.write_text(json.dumps(archive, ensure_ascii=False), encoding="utf-8")
    history_path = tmp_path / "pl5_history.txt"
    history_path.write_text("\n".join(history_lines) + "\n", encoding="utf-8")
    return archive_path, history_path


def _build(tmp_path: Path, month_specs, now, **kwargs) -> dict:
    archive_path, history_path = _write_case(tmp_path, month_specs, **kwargs)
    return build_scorecard(
        archive_path=archive_path, history_path=history_path, now=now
    )


def _equal_months(months: list[str], per_month: int, hits: int) -> list[tuple[str, list[int]]]:
    """每月 ``per_month`` 期、每期 ``hits`` 次逐位命中的规整数据。"""
    return [(month, [hits] * per_month) for month in months]


# ══════════════════════════════════════════════════════════════════════════
# 1. MDE 公式
# ══════════════════════════════════════════════════════════════════════════
class TestMde:
    """MDE 是门限可解释性的根基：公式错 → 所有 pp 读数错。"""

    def test_z_sum_is_frozen_constant(self):
        """z_{0.95}+z_{0.80}=2.4864748，模块必须以常量表达，不得用 1.96。"""
        assert Z_SUM == pytest.approx(2.4865)
        assert Z_SUM == pytest.approx(1.6448536 + 0.8416212, abs=1e-4)

    def test_mde_pos_real_gate(self):
        """逐位口径：真实 3 月窗口 n=425 观测 → MDE≈4.82pp。"""
        got = mde_pp(BASELINE_POS, 425)
        assert got is not None
        assert got == pytest.approx(Z_SUM * math.sqrt(0.8 * 0.2 / 425) * 100, rel=1e-9)
        assert got == pytest.approx(4.82, abs=0.05)
        # 4.7pp 是"每月 30 期 × 3 月 = 450 观测"口径下的值，一并锁死
        assert mde_pp(BASELINE_POS, 450) == pytest.approx(4.69, abs=0.05)

    def test_mde_all5_real_gate(self):
        """全中口径：真实 3 月窗口 n=85 期 → MDE≈12.66pp（功效明显更差）。"""
        got = mde_pp(BASELINE_ALL5, 85)
        assert got is not None
        assert got == pytest.approx(12.66, abs=0.1)
        # 12.3pp 对应 90 期口径
        assert mde_pp(BASELINE_ALL5, 90) == pytest.approx(12.30, abs=0.1)

    def test_mde_all5_is_about_2_6x_worse(self):
        """全中口径的 MDE 约为逐位的 2.6 倍 —— 这是"主判据选逐位"的核心理由。"""
        ratio = mde_pp(BASELINE_ALL5, 85) / mde_pp(BASELINE_POS, 425)
        assert ratio == pytest.approx(2.6, abs=0.15)

    @pytest.mark.parametrize("n", [0, -1, -100])
    def test_mde_invalid_n_returns_none(self, n):
        assert mde_pp(0.8, n) is None

    @pytest.mark.parametrize("p0", [0.0, 1.0, -0.5, 1.5])
    def test_mde_invalid_p0_returns_none(self, p0):
        assert mde_pp(p0, 100) is None

    def test_binom_fallback_matches_scipy(self):
        """无 scipy 时的纯 math 回退必须与 scipy 数值一致（防止降级环境结论漂移）。"""
        scipy_stats = pytest.importorskip("scipy.stats")
        for hits, n, p0 in [(325, 425, 0.8), (0, 20, 0.8), (20, 20, 0.8), (21, 85, 0.32768)]:
            expected = scipy_stats.binomtest(hits, n, p0, alternative="less").pvalue
            assert _binom_cdf_le(hits, n, p0) == pytest.approx(expected, abs=1e-10)


# ══════════════════════════════════════════════════════════════════════════
# 2. 自然月分组
# ══════════════════════════════════════════════════════════════════════════
class TestMonthGrouping:
    """分组错一个月，所有月度/门限读数全错，必须逐边界断言。"""

    def test_month_boundaries(self, tmp_path):
        """跨年 + 月初/月末边界：1/31 归 1 月，2/1 归 2 月，12/31 与次年 1/1 分离。"""
        archive_path = tmp_path / "a.json"
        history_path = tmp_path / "h.txt"
        rows = [
            ("2025001", "2025-12-31", [1, 2, 3, 4, 5]),
            ("2026001", "2026-01-01", [2, 3, 4, 5, 6]),
            ("2026002", "2026-01-31", [3, 4, 5, 6, 7]),
            ("2026003", "2026-02-01", [4, 5, 6, 7, 8]),
            ("2026004", "2026-02-28", [5, 6, 7, 8, 9]),
        ]
        archive = {
            p: {
                "predictions": {
                    pos: {"top_k": _top_k(d[idx], True)} for idx, pos in enumerate(POSITIONS)
                }
            }
            for p, _d, d in rows
        }
        archive_path.write_text(json.dumps(archive), encoding="utf-8")
        history_path.write_text(
            "\n".join(f"{p} {dt} " + " ".join(map(str, d)) + " 0 0 1" for p, dt, d in rows)
            + "\n",
            encoding="utf-8",
        )

        sc = build_scorecard(
            archive_path=archive_path,
            history_path=history_path,
            now=datetime(2026, 3, 5),
        )
        assert "error" not in sc
        by_month = {row["month"]: row["n"] for row in sc["months"]}
        assert by_month == {"2025-12": 1, "2026-01": 2, "2026-02": 2}
        # 升序
        months = [row["month"] for row in sc["months"]]
        assert months == sorted(months)
        # 全部命中 → 每位 100%
        assert sc["all"]["pos_hits"] == sc["all"]["pos_n"] == 25
        assert sc["all"]["all5_hits"] == 5

    def test_load_draws_keeps_date_and_skips_short_rows(self, tmp_path):
        """解析口径：parts[0]=期号、parts[1]=日期、parts[2:7]=五位；不足 7 列跳过。"""
        path = tmp_path / "h.txt"
        path.write_text(
            "\n".join(
                [
                    "2026001 2026-01-01 1 2 3 4 5 0 0 1",
                    "2026002 2026-01-02 6 7 8 9 0 0 0 1",
                    "2026003 2026-01-03 1 2",  # 位数不足 → 跳过
                    "2026004 not-a-date 1 2 3 4 5 0 0 1",  # 日期不可解析 → 跳过
                    "",
                ]
            ),
            encoding="utf-8",
        )
        draws = load_draws_with_dates(path)
        assert set(draws) == {"2026001", "2026002"}
        assert draws["2026001"] == ("2026-01-01", [1, 2, 3, 4, 5])
        assert draws["2026002"][1] == [6, 7, 8, 9, 0]

    def test_missing_history_file_returns_error(self, tmp_path):
        archive_path, _ = _write_case(tmp_path, _equal_months(["2026-01"], 5, 4))
        sc = build_scorecard(
            archive_path=archive_path,
            history_path=tmp_path / "nope.txt",
            now=datetime(2026, 2, 1),
        )
        assert sc["error"]
        assert sc["gate"]["status"] == "INSUFFICIENT"


# ══════════════════════════════════════════════════════════════════════════
# 3. 未开奖期不计入任何 n
# ══════════════════════════════════════════════════════════════════════════
class TestUndrawnPeriodExcluded:
    """归档里有、但还没开奖的期（如 2026291）必须对任何 n 零贡献。"""

    def test_no_draw_period_not_counted(self, tmp_path):
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4)
        base = _build(tmp_path, specs, now=datetime(2026, 4, 2))
        tmp2 = tmp_path / "with_undrawn"
        tmp2.mkdir()
        with_undrawn = _build(tmp2, specs, now=datetime(2026, 4, 2), extra_no_draw=1)

        assert base["periods_matched"] == 30
        assert base["periods_skipped_no_draw"] == 0
        assert with_undrawn["periods_matched"] == 30
        assert with_undrawn["periods_skipped_no_draw"] == 1

        assert with_undrawn["all"]["n"] == base["all"]["n"] == 30
        assert with_undrawn["all"]["pos_n"] == base["all"]["pos_n"] == 150
        assert with_undrawn["all"]["pos_hits"] == base["all"]["pos_hits"]
        assert with_undrawn["all"]["all5_hits"] == base["all"]["all5_hits"] == 0
        assert with_undrawn["all"]["pos_rate"] == pytest.approx(base["all"]["pos_rate"])
        assert with_undrawn["gate"]["p"] == pytest.approx(base["gate"]["p"])
        assert with_undrawn["gate"]["n"] == base["gate"]["n"]

    def test_month_total_matches_sum_of_periods(self, tmp_path):
        """月 n 必须等于该月实际开奖期数（未被未开奖期污染）。"""
        sc = _build(
            tmp_path,
            [("2026-01", [4] * 12), ("2026-02", [4] * 7)],
            now=datetime(2026, 3, 1),
            extra_no_draw=3,
        )
        by_month = {row["month"]: row["n"] for row in sc["months"]}
        assert by_month == {"2026-01": 12, "2026-02": 7}


# ══════════════════════════════════════════════════════════════════════════
# 4. 进行中的月份不参与 gate
# ══════════════════════════════════════════════════════════════════════════
class TestCurrentMonthExcluded:
    """当月未收官 → complete=False，且绝不被算进 3 个月门窗口。"""

    def test_current_month_incomplete_and_excluded(self, tmp_path):
        # 前 3 个月正常(4/5=0.80)，当月极低(0/5)
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4)
        specs.append(("2026-04", [0] * 6))
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 20))

        by_month = {row["month"]: row for row in sc["months"]}
        assert by_month["2026-01"]["complete"] is True
        assert by_month["2026-02"]["complete"] is True
        assert by_month["2026-03"]["complete"] is True
        assert by_month["2026-04"]["complete"] is False

        assert sc["current_month"]["month"] == "2026-04"
        assert sc["current_month"]["complete"] is False

        gate = sc["gate"]
        assert gate["months"] == ["2026-01", "2026-02", "2026-03"]
        assert "2026-04" not in gate["months"]
        assert gate["n"] == 150  # 30 期 × 5 位，当月的 6 期未计入
        assert gate["status"] == "OK"

    def test_boundary_follows_now_month(self, tmp_path):
        """now 已进入下月 → 上月收官为完整月（成绩单能出炉的前提）。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4)
        # now 在 4 月：3 月应完整，门可用
        sc_apr = _build(tmp_path, specs, now=datetime(2026, 4, 1))
        assert sc_apr["months"][-1]["complete"] is True
        assert sc_apr["gate"]["months"] == ["2026-01", "2026-02", "2026-03"]
        # now 仍在 3 月：3 月进行中，门只剩 2 个完整月 → INSUFFICIENT
        tmp2 = tmp_path / "march"
        tmp2.mkdir()
        sc_mar = _build(tmp2, specs, now=datetime(2026, 3, 15))
        assert sc_mar["months"][-1]["complete"] is False
        assert sc_mar["gate"]["status"] == "INSUFFICIENT"

    def test_current_month_row_when_no_draw_exists(self, tmp_path):
        """now 所在月尚无开奖 → 当月行 n=0、complete=False，且不影响门。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4)
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 1))
        assert sc["current_month"]["month"] == "2026-04"
        assert sc["current_month"]["n"] == 0
        assert sc["current_month"]["complete"] is False
        assert sc["current_month"]["pos_rate"] is None
        assert sc["gate"]["status"] == "OK"


# ══════════════════════════════════════════════════════════════════════════
# 5. 反向用例：单月极低不得触发告警
# ══════════════════════════════════════════════════════════════════════════
class TestSingleMonthNeverAlerts:
    """硬规则：单月数值只许展示；门只看最近 3 个完整月合并结果。"""

    def test_low_single_month_but_normal_window_is_ok(self, tmp_path):
        # 2026-01 极低：27 期共 3 次逐位命中（3/135，远低于 0.80）；2/3/4 月正常
        specs = [("2026-01", [0] * 26 + [3])]
        specs += _equal_months(["2026-02", "2026-03", "2026-04"], 27, 4)
        sc = _build(tmp_path, specs, now=datetime(2026, 5, 10))

        low = next(row for row in sc["months"] if row["month"] == "2026-01")
        assert low["pos_hits"] == 3
        assert low["pos_n"] == 135
        assert low["pos_rate"] == pytest.approx(3 / 135)
        # 单月自身 p 极小（如果拿它单独判定，早就 ALERT 了）
        assert low["p_pos"] < ALPHA_ALERT
        assert low["complete"] is True  # 它确实是完整月，只是不在最近 3 个窗口内
        assert low["mde_pos_pp"] == pytest.approx(8.56, abs=0.05)  # n=135 → ±8.56pp

        gate = sc["gate"]
        assert gate["months"] == ["2026-02", "2026-03", "2026-04"]
        assert gate["hits"] / gate["n"] == pytest.approx(0.80)
        assert gate["status"] == "OK", "单月极低不得触发告警（硬规则）"
        assert gate["status_fwer"] == "OK"

    def test_low_current_month_does_not_alert(self, tmp_path):
        """当月（进行中）即使 0/5 也绝不参与判定。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 12, 4)
        specs.append(("2026-04", [0] * 10))
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 25))
        assert sc["current_month"]["pos_hits"] == 0
        assert sc["gate"]["status"] == "OK"
        assert "2026-04" not in sc["gate"]["months"]


# ══════════════════════════════════════════════════════════════════════════
# 6. gate 三态 / 四态
# ══════════════════════════════════════════════════════════════════════════
class TestGateStates:
    """ALERT / WATCH / OK / INSUFFICIENT 四态必须可复现。"""

    def test_ok(self, tmp_path):
        # 90 期 × 4 命中 = 360/450 = 0.80 → p≈0.52
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 30, 4),
            now=datetime(2026, 4, 5),
        )
        gate = sc["gate"]
        assert gate["n"] == 450
        assert gate["hits"] == 360
        assert gate["p"] == pytest.approx(0.5188, abs=1e-3)
        assert gate["status"] == "OK"

    def test_watch(self, tmp_path):
        # 344/450 = 0.7644 → p≈0.0358 ∈ [0.01, 0.05) → WATCH；p > 0.05/12 → 对外 OK
        specs = [
            ("2026-01", [4] * 30),
            ("2026-02", [4] * 30),
            ("2026-03", [4] * 14 + [3] * 16),
        ]
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 5))
        gate = sc["gate"]
        assert gate["hits"] == 344
        assert gate["p"] == pytest.approx(0.03581, abs=1e-4)
        assert gate["p"] < ALPHA_WATCH
        assert gate["p"] >= ALPHA_ALERT
        assert gate["status"] == "WATCH"
        assert gate["status_fwer"] == "OK"
        assert gate["p_fwer_alpha"] == pytest.approx(ALPHA_WATCH / LOOKS_PER_YEAR)

    def test_alert(self, tmp_path):
        # 333/450 = 0.74 → p≈0.00121 < 0.01 → ALERT；仍 > 0.01/12 → 对外 WATCH
        specs = [
            ("2026-01", [4] * 30),
            ("2026-02", [4] * 30),
            ("2026-03", [4] * 3 + [3] * 27),
        ]
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 5))
        gate = sc["gate"]
        assert gate["hits"] == 333
        assert gate["p"] < ALPHA_ALERT
        assert gate["status"] == "ALERT"
        assert gate["status_fwer"] == "WATCH"
        assert gate["p_fwer_alpha"] == pytest.approx(0.05 / 12)

    def test_alert_fwer_when_extremely_low(self, tmp_path):
        """极端退化时对外结论也必须 ALERT（p < 0.01/12）。"""
        specs = [
            ("2026-01", [3] * 30),
            ("2026-02", [3] * 30),
            ("2026-03", [3] * 30),
        ]
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 5))
        gate = sc["gate"]
        assert gate["p"] < ALPHA_ALERT / LOOKS_PER_YEAR
        assert gate["status"] == "ALERT"
        assert gate["status_fwer"] == "ALERT"

    def test_insufficient_when_less_than_gate_months(self, tmp_path):
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02"], 20, 4),
            now=datetime(2026, 3, 5),
        )
        gate = sc["gate"]
        assert gate["status"] == "INSUFFICIENT"
        assert gate["status_fwer"] == "INSUFFICIENT"
        assert gate["p"] is None
        assert gate["months"] == []
        assert gate["n"] == 0
        assert "完整月不足" in gate["reason"]

    def test_gate_uses_exactly_last_three_complete_months(self, tmp_path):
        """完整月多于 3 个时，门只取最近 3 个（更早的月份不稀释）。"""
        specs = _equal_months(["2026-01", "2026-02"], 10, 0)  # 早期极差
        specs += _equal_months(["2026-03", "2026-04", "2026-05"], 10, 4)
        sc = _build(tmp_path, specs, now=datetime(2026, 6, 1))
        gate = sc["gate"]
        assert gate["months"] == ["2026-03", "2026-04", "2026-05"]
        assert gate["n"] == 150
        assert gate["hits"] == 120
        assert gate["status"] == "OK"

    def test_gate_all5_is_display_only(self, tmp_path):
        """全中口径只作为展示字段存在，且不改变 status。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 30, 4)
        specs[0] = ("2026-01", [5] * 30)  # 1 月 30 期全中，明显高于基线
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 5))
        other_dir = tmp_path / "baseline_case"
        other_dir.mkdir()
        sc2_paths = _write_case(
            other_dir, _equal_months(["2026-01", "2026-02", "2026-03"], 30, 4)
        )
        sc2 = build_scorecard(
            archive_path=sc2_paths[0], history_path=sc2_paths[1], now=datetime(2026, 4, 5)
        )
        gate = sc["gate"]
        assert gate["all5_hits"] == 30
        assert gate["n_periods"] == 90
        assert gate["all5_rate"] == pytest.approx(30 / 90)
        assert "p_all5_display_only" in gate
        # 全中变高，但 status 只看逐位（逐位未变 → 两例同状态）
        assert gate["status"] == sc2["gate"]["status"]

    def test_single_month_rows_never_carry_status(self, tmp_path):
        """月行只提供读数（p_pos 等），不得出现任何 status 字段（防止被误用为告警）。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 0)
        sc = _build(tmp_path, specs, now=datetime(2026, 4, 5))
        for row in sc["months"]:
            assert "status" not in row
            assert "status_fwer" not in row
            assert row["p_pos"] < ALPHA_ALERT  # 读数确实极差
        assert sc["gate"]["status"] == "ALERT"  # 门才是唯一告警出口


# ══════════════════════════════════════════════════════════════════════════
# 7. 数据异常：返回 error，绝不抛异常
# ══════════════════════════════════════════════════════════════════════════
class TestRobustness:
    """报表层必须永远能出数：数据坏 ≠ 崩。"""

    def test_missing_archive(self, tmp_path):
        _, history_path = _write_case(tmp_path, _equal_months(["2026-01"], 5, 4))
        sc = build_scorecard(
            archive_path=tmp_path / "missing.json",
            history_path=history_path,
            now=datetime(2026, 2, 1),
        )
        assert sc["error"]
        assert "不存在" in sc["error"]
        assert sc["gate"]["status"] == "INSUFFICIENT"
        assert sc["gate"]["status_fwer"] == "INSUFFICIENT"
        assert sc["months"] == []

    def test_empty_archive_dict(self, tmp_path):
        archive_path = tmp_path / "empty.json"
        archive_path.write_text("{}", encoding="utf-8")
        _, history_path = _write_case(tmp_path, _equal_months(["2026-01"], 5, 4))
        sc = build_scorecard(
            archive_path=archive_path, history_path=history_path, now=datetime(2026, 2, 1)
        )
        assert sc["error"]
        assert "空" in sc["error"]
        assert sc["gate"]["status"] == "INSUFFICIENT"

    def test_broken_json(self, tmp_path):
        archive_path = tmp_path / "broken.json"
        archive_path.write_text("{not json at all", encoding="utf-8")
        _, history_path = _write_case(tmp_path, _equal_months(["2026-01"], 5, 4))
        sc = build_scorecard(
            archive_path=archive_path, history_path=history_path, now=datetime(2026, 2, 1)
        )
        assert sc["error"]
        assert sc["gate"]["status"] == "INSUFFICIENT"

    def test_archive_is_list_not_dict(self, tmp_path):
        archive_path = tmp_path / "list.json"
        archive_path.write_text("[1, 2, 3]", encoding="utf-8")
        _, history_path = _write_case(tmp_path, _equal_months(["2026-01"], 5, 4))
        sc = build_scorecard(
            archive_path=archive_path, history_path=history_path, now=datetime(2026, 2, 1)
        )
        assert sc["error"]
        assert sc["gate"]["status"] == "INSUFFICIENT"

    def test_entry_not_dict_and_predictions_missing(self, tmp_path):
        """条目结构异常（非 dict / 无 predictions）→ 计为该期全不中，不崩。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 5, 4)

        def mutate(archive: dict) -> None:
            keys = sorted(archive)
            archive[keys[0]] = "not-a-dict"
            archive[keys[1]] = {"period": int(keys[1])}  # 无 predictions
            archive[keys[2]] = {"predictions": None}
            archive[keys[3]] = {"predictions": {pos: "bad" for pos in POSITIONS}}
            archive[keys[4]] = {"predictions": {pos: {"top_k": "bad"} for pos in POSITIONS}}

        sc = _build(tmp_path, specs, now=datetime(2026, 4, 1), archive_mutator=mutate)
        assert "error" not in sc
        # 非 dict 条目视为"不可用记录"直接跳过（不污染分母），其余 4 期退化为全不中
        assert sc["all"]["n"] == 14
        # 前 4 期全部退化 → 0 命中；其余 10 期每期 4 命中
        assert sc["all"]["pos_hits"] == 40
        assert sc["all"]["all5_hits"] == 0

    def test_no_overlap_between_archive_and_history(self, tmp_path):
        archive_path, _ = _write_case(tmp_path, _equal_months(["2026-01"], 5, 4))
        history_path = tmp_path / "other.txt"
        history_path.write_text(
            "1999001 1999-01-01 1 2 3 4 5 0 0 1\n", encoding="utf-8"
        )
        sc = build_scorecard(
            archive_path=archive_path, history_path=history_path, now=datetime(2026, 2, 1)
        )
        assert sc["error"]
        assert sc["gate"]["status"] == "INSUFFICIENT"

    def test_render_md_never_raises_on_error_result(self, tmp_path):
        sc = build_scorecard(
            archive_path=tmp_path / "missing.json",
            history_path=tmp_path / "missing.txt",
            now=datetime(2026, 2, 1),
        )
        md = render_scorecard_md(sc)
        assert "月度成绩单" in md
        assert "INSUFFICIENT" in md
        assert "单月数值仅供观察" in md

    def test_render_md_handles_non_dict(self):
        assert "月度成绩单" in render_scorecard_md(None)


# ══════════════════════════════════════════════════════════════════════════
# 8. top_k 异常：集合语义
# ══════════════════════════════════════════════════════════════════════════
class TestTopKSetSemantics:
    """top_k 少于 8 个 / 含重复 / 含非数字 → 一律按集合成员判定，不崩不修正。"""

    def test_duplicates_and_short_top_k(self, tmp_path):
        specs = _equal_months(["2026-01"], 3, 4)
        archive_path, history_path = _write_case(tmp_path, specs)
        archive = json.loads(archive_path.read_text(encoding="utf-8"))
        periods = sorted(archive)
        digits0 = _digits_for(int(periods[0]))

        # 期 1：全部 8 个都是同一个数字（重复）→ 集合只有 1 个元素
        for idx, pos in enumerate(POSITIONS):
            archive[periods[0]]["predictions"][pos] = {"top_k": [digits0[idx]] * 8}
        # 期 2：只有 1 个元素且不含实际数字
        for idx, pos in enumerate(POSITIONS):
            archive[periods[1]]["predictions"][pos] = {
                "top_k": [(digits0[idx] + 5) % 10]
            }
        # 期 3：含字符串与非数字噪声
        digits2 = _digits_for(int(periods[2]))
        for idx, pos in enumerate(POSITIONS):
            archive[periods[2]]["predictions"][pos] = {
                "top_k": [str(digits2[idx]), "x", None, digits2[idx] + 100]
            }
        archive_path.write_text(json.dumps(archive), encoding="utf-8")

        sc = build_scorecard(
            archive_path=archive_path, history_path=history_path, now=datetime(2026, 2, 1)
        )
        assert "error" not in sc
        by_month = {row["month"]: row for row in sc["months"]}
        row = by_month["2026-01"]
        assert row["n"] == 3
        # 期1 全中(5) + 期2 全不中(0) + 期3 全中(5, 字符串数字可解析)
        assert row["pos_hits"] == 10
        assert row["all5_hits"] == 2

    def test_top_k_longer_than_8(self, tmp_path):
        """top_k 超过 8 个也不崩（集合语义天然兼容）。"""
        specs = _equal_months(["2026-01"], 2, 0)
        archive_path, history_path = _write_case(tmp_path, specs)
        archive = json.loads(archive_path.read_text(encoding="utf-8"))
        for period in archive:
            digits = _digits_for(int(period))
            for idx, pos in enumerate(POSITIONS):
                archive[period]["predictions"][pos] = {
                    "top_k": [digits[idx]] + list(range(9))
                }
        archive_path.write_text(json.dumps(archive), encoding="utf-8")
        sc = build_scorecard(
            archive_path=archive_path, history_path=history_path, now=datetime(2026, 2, 1)
        )
        assert sc["all"]["pos_hits"] == 10
        assert sc["all"]["all5_hits"] == 2


# ══════════════════════════════════════════════════════════════════════════
# 9. schema / 契约
# ══════════════════════════════════════════════════════════════════════════
class TestSchema:
    """返回结构是 QA/报表的核对契约，键名不可漂移。"""

    def test_required_keys(self, tmp_path):
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
        )
        for key in ("generated_at", "baseline", "policies", "months", "current_month", "ytd", "all", "gate"):
            assert key in sc, f"缺少顶层键 {key}"
        assert sc["schema"] == SCHEMA
        assert sc["baseline"] == {"pos_top8": BASELINE_POS, "all5": BASELINE_ALL5}
        for key in (
            "month",
            "n",
            "complete",
            "pos_hits",
            "pos_n",
            "pos_rate",
            "all5_hits",
            "all5_rate",
            "indep_all5",
            "resid_pp",
            "mde_pos_pp",
            "mde_all5_pp",
            "p_pos",
            "p_all5",
        ):
            assert key in sc["months"][0], f"月行缺少键 {key}"
        for key in ("status", "status_fwer", "p", "p_fwer_alpha", "n", "hits", "rate", "months", "mde_pos_pp", "reason"):
            assert key in sc["gate"], f"gate 缺少键 {key}"

    def test_policies_are_frozen_constants(self, tmp_path):
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
        )
        pol = sc["policies"]
        assert pol["gate_months"] == GATE_MONTHS == 3
        assert pol["alpha_watch"] == ALPHA_WATCH == 0.05
        assert pol["alpha_alert"] == ALPHA_ALERT == 0.01
        assert pol["looks_per_year"] == LOOKS_PER_YEAR == 12
        assert pol["alpha_fwer_watch"] == pytest.approx(0.05 / 12)
        assert pol["alpha_fwer_alert"] == pytest.approx(0.01 / 12)
        assert pol["z_sum"] == Z_SUM
        assert pol["gate_metric"] == "pos_hit"
        assert pol["single_month_policy"] == "display_only_never_alerts"
        assert pol["all5_policy"] == "display_only_not_used_in_gate"

    def test_indep_and_residual_math(self, tmp_path):
        """独立推算 = pos_rate**5；残差 = (all5_rate - indep)*100（pp）。"""
        specs = [("2026-01", [5] * 4 + [0] * 4)]  # 8 期，4 期全中
        sc = _build(tmp_path, specs, now=datetime(2026, 2, 1))
        row = sc["months"][0]
        assert row["pos_hits"] == 20
        assert row["pos_n"] == 40
        assert row["pos_rate"] == pytest.approx(0.5)
        assert row["indep_all5"] == pytest.approx(0.5**5)
        assert row["all5_rate"] == pytest.approx(0.5)
        assert row["resid_pp"] == pytest.approx((0.5 - 0.5**5) * 100)

    def test_ytd_and_all(self, tmp_path):
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
        )
        assert sc["ytd"]["year"] == "2026"
        assert sc["ytd"]["n"] == sc["all"]["n"] == 30
        assert sc["ytd"]["pos_hits"] == sc["all"]["pos_hits"] == 120
        assert sc["all"]["pos_rate"] == pytest.approx(0.8)
        assert sc["all"]["mde_pos_pp"] == pytest.approx(8.12, abs=0.05)  # n=150 → ±8.12pp

    def test_markdown_contains_required_sections(self, tmp_path):
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
        )
        md = render_scorecard_md(sc)
        assert "### 月度成绩单（当月 / YTD / 全归档）" in md
        assert "| 月份 | 期数 | 逐位率 | 5位全中 | 独立推算 | 残差 | 当月MDE |" in md
        assert "**YTD 2026**" in md
        assert "**全归档**" in md
        assert "**告警门（连续 3 个完整月累计，逐位）**" in md
        assert "对外（FWER 年校正）" in md
        assert "> 单月数值仅供观察，不触发告警；本门只看连续 3 个完整月的合并结果。" in md


# ══════════════════════════════════════════════════════════════════════════
# 10. 归档覆盖可见性（QA P2-①：让"有开奖但归档无预测"不再对门隐形）
# ══════════════════════════════════════════════════════════════════════════
class TestArchiveCoverage:
    """覆盖字段全部只读展示：不改 complete 语义、不改任何门限、不改 status。"""

    def test_coverage_rate_and_history_count(self, tmp_path):
        """coverage_rate = archived/history；history 统计与预测无关。"""
        # 2026-01 开 10 期，其中 3 期归档缺失 → 7/10
        sc = _build(
            tmp_path,
            _equal_months(["2026-01"], 10, 4),
            now=datetime(2026, 2, 1),
            drop_archive={2, 5, 8},
        )
        row = sc["months"][0]
        assert row["history_periods"] == 10
        assert row["archived_periods"] == row["n"] == 7
        assert row["coverage_rate"] == pytest.approx(0.7)
        assert row["truncated_by_archive"] is False
        assert sc["all"]["n"] == 7

    def test_history_periods_zero_yields_none_and_renders(self, tmp_path):
        """history_periods == 0（当月无任何开奖）→ coverage_rate 为 None，渲染不崩。"""
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
        )
        current = sc["current_month"]
        assert current["month"] == "2026-04"
        assert current["history_periods"] == 0
        assert current["archived_periods"] == 0
        assert current["coverage_rate"] is None
        # 渲染整份报告不崩，且期数列退化为纯数字
        md = render_scorecard_md(sc)
        assert "月度成绩单" in md
        assert _fmt_periods({"n": 3, "archived_periods": 3, "history_periods": 0,
                             "coverage_rate": None}) == "3 (3/0)"
        # 覆盖字段整体缺失（旧版入参）也不崩
        assert _fmt_periods({"n": 3}) == "3"

    def test_truncated_by_archive_flag(self, tmp_path):
        """归档从某月第 21 期才开始 → 该月 truncated=True，其余月 False。"""
        specs = [("2026-01", [4] * 31)] + _equal_months(["2026-02"], 10, 4)
        sc = _build(
            tmp_path,
            specs,
            now=datetime(2026, 3, 1),
            drop_archive=set(range(20)),  # 丢掉 1 月前 20 期（归档起始截断）
        )
        by_month = {row["month"]: row for row in sc["months"]}
        assert by_month["2026-01"]["truncated_by_archive"] is True
        assert by_month["2026-02"]["truncated_by_archive"] is False
        assert by_month["2026-01"]["history_periods"] == 31
        assert by_month["2026-01"]["archived_periods"] == 11
        # 截断期**不算**"缺数"（缺数只在归档覆盖区间内统计）
        assert sc["periods_missed_in_archive"] == 0
        assert sc["periods_before_archive_start"] == 20

    def test_periods_missed_in_archive(self, tmp_path):
        """归档覆盖区间内"历史有 vs 归档无"的期数必须精确等于缺数期数。"""
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02"], 10, 4),
            now=datetime(2026, 3, 1),
            drop_archive={3, 7, 12},
        )
        assert sc["periods_missed_in_archive"] == 3
        assert sc["periods_missed_in_archive_list"] == ["2026004", "2026008", "2026013"]
        assert sc["periods_before_archive_start"] == 0
        assert sc["coverage"]["history_periods"] == 20
        assert sc["coverage"]["archived_periods"] == 17
        assert sc["coverage"]["coverage_rate"] == pytest.approx(0.85)

    def test_accounting_identity(self, tmp_path):
        """对账恒等式：history = archived + missed_in_archive + before_start。"""
        specs = [("2026-01", [4] * 31)] + _equal_months(["2026-02", "2026-03"], 10, 4)
        sc = _build(
            tmp_path,
            specs,
            now=datetime(2026, 4, 1),
            drop_archive=set(range(20)) | {25, 40},
        )
        cov = sc["coverage"]
        assert (
            cov["history_periods"]
            == cov["archived_periods"]
            + cov["periods_missed_in_archive"]
            + cov["periods_before_archive_start"]
        )
        assert cov["archived_periods"] == sc["all"]["n"]

    def test_degraded_true_when_gate_month_coverage_low(self, tmp_path):
        """门窗口内某月 coverage 0.8 (<0.9) → degraded=True，但 status 仍按原 p 判定。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4)
        # 每月丢 2 期 → 8/10 = 0.8 < 0.9
        sc = _build(
            tmp_path, specs, now=datetime(2026, 4, 1), drop_archive={2, 5, 12, 15, 22, 25}
        )
        gate = sc["gate"]
        assert gate["coverage_warn_months"] == ["2026-01", "2026-02", "2026-03"]
        assert gate["degraded"] is True
        assert "⚠ 覆盖不足" in gate["reason"]
        # 逐位 96/120 = 0.80 → p 很大 → OK（覆盖不足不得改变判定）
        assert gate["n"] == 120
        assert gate["hits"] == 96
        assert gate["status"] == "OK"
        assert gate["status_fwer"] == "OK"
        md = render_scorecard_md(sc)
        assert "· ⚠ 覆盖不足: 2026-01 8/10" in md

    def test_not_degraded_when_coverage_sufficient(self, tmp_path):
        """全覆盖（1.0）→ degraded=False，reason 不含覆盖告警。"""
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
        )
        gate = sc["gate"]
        assert gate["coverage_warn_months"] == []
        assert gate["degraded"] is False
        assert "覆盖不足" not in gate["reason"]
        assert "⚠ 覆盖不足" not in render_scorecard_md(sc)

    def test_coverage_warn_threshold_is_strict_less(self, tmp_path):
        """阈值口径：严格小于 COVERAGE_WARN_RATE（0.9）才计入；恰好 0.9 不计入。"""
        # 10 期中归档 9 期 → 0.9，不 < 0.9 → 不计入
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
            drop_archive={9, 19, 29},
        )
        gate = sc["gate"]
        for row in sc["months"]:
            assert row["coverage_rate"] == pytest.approx(COVERAGE_WARN_RATE)
        assert gate["coverage_warn_months"] == []
        assert gate["degraded"] is False

    def test_reverse_degraded_but_normal_p_stays_ok(self, tmp_path):
        """【反向用例·必留】degraded=True 但 p 正常 → status 必须仍是 OK。

        覆盖不足只削弱 MDE，**不是**退化证据；绝不能因覆盖不足擅自升 WATCH/ALERT。
        """
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4)  # 80% 命中
        sc = _build(
            tmp_path,
            specs,
            now=datetime(2026, 4, 1),
            drop_archive={0, 1, 2, 10, 11, 12, 20, 21, 22},  # 每月 7/10 = 0.7
        )
        gate = sc["gate"]
        assert gate["degraded"] is True
        assert len(gate["coverage_warn_months"]) == 3
        assert gate["p"] > ALPHA_WATCH
        assert gate["status"] == "OK", "覆盖不足不得触发告警"
        assert gate["status_fwer"] == "OK"

    def test_reverse_degraded_does_not_mask_real_alert(self, tmp_path):
        """反向的另一面：degraded=True 也不能掩盖真实退化（status 仍由 p 决定）。"""
        specs = _equal_months(["2026-01", "2026-02", "2026-03"], 10, 0)  # 0% 命中
        sc = _build(
            tmp_path, specs, now=datetime(2026, 4, 1), drop_archive={2, 5, 12, 15, 22, 25}
        )
        gate = sc["gate"]
        assert gate["degraded"] is True
        assert gate["status"] == "ALERT"

    def test_month_rows_carry_no_status_field(self, tmp_path):
        """覆盖字段同样是只读展示：月行不得因 degraded 出现任何 status。"""
        sc = _build(
            tmp_path,
            _equal_months(["2026-01", "2026-02", "2026-03"], 10, 4),
            now=datetime(2026, 4, 1),
            drop_archive={2, 5, 12, 15, 22, 25},
        )
        for row in sc["months"]:
            assert "status" not in row
            assert "degraded" not in row

    def test_insufficient_gate_has_coverage_keys(self, tmp_path):
        """INSUFFICIENT 门也必须带 coverage_warn_months/degraded，便于下游无脑格式化。"""
        sc = _build(
            tmp_path,
            _equal_months(["2026-01"], 10, 4),
            now=datetime(2026, 2, 5),
            drop_archive={2, 5},
        )
        gate = sc["gate"]
        assert gate["status"] == "INSUFFICIENT"
        assert gate["coverage_warn_months"] == []
        assert gate["degraded"] is False

    def test_error_path_has_coverage_keys(self, tmp_path):
        """数据源异常路径同样必须带覆盖键（渲染永不 KeyError/TypeError）。"""
        sc = build_scorecard(
            archive_path=tmp_path / "missing.json",
            history_path=tmp_path / "missing.txt",
            now=datetime(2026, 2, 1),
        )
        assert sc["error"]
        assert sc["coverage"]["coverage_rate"] is None
        assert sc["periods_missed_in_archive"] is None
        assert sc["gate"]["degraded"] is False
        assert "月度成绩单" in render_scorecard_md(sc)


# ══════════════════════════════════════════════════════════════════════════
# 11. 生产数据冒烟（只断言不随数据增长的稳定不变量）
# ══════════════════════════════════════════════════════════════════════════
@pytest.mark.skipif(not PROD_ARCHIVE.exists(), reason="生产归档不存在，跳过冒烟")
def test_production_smoke():
    """真实数据冒烟：不崩、口径自洽、门状态合法、未开奖期零贡献。"""
    sc = build_scorecard()
    assert "error" not in sc
    assert sc["periods_matched"] > 0

    # 未开奖期（归档有、历史无）只可能出现在尾部，且必须被完全排除
    assert sc["periods_skipped_no_draw"] >= 0
    assert sc["all"]["n"] == sc["periods_matched"]
    assert sc["all"]["pos_n"] == sc["all"]["n"] * 5

    # 每月 n 之和 = 全归档 n（逐期只归一个桶）
    assert sum(row["n"] for row in sc["months"]) == sc["all"]["n"]
    # 逐位命中不可能超过 5n
    for row in sc["months"]:
        assert 0 <= row["pos_hits"] <= row["pos_n"]
        assert 0 <= row["all5_hits"] <= row["n"]

    # 门的月份必须都是 complete=True 的月，且恰好 GATE_MONTHS 个（数据足够时）
    complete = [row["month"] for row in sc["months"] if row["complete"]]
    if len(complete) >= GATE_MONTHS:
        assert sc["gate"]["months"] == complete[-GATE_MONTHS:]
        assert sc["gate"]["n"] == sum(
            row["n"] for row in sc["months"] if row["month"] in sc["gate"]["months"]
        ) * 5
        assert sc["gate"]["status"] in {"OK", "WATCH", "ALERT"}
        assert sc["gate"]["status_fwer"] in {"OK", "WATCH", "ALERT"}
    else:
        assert sc["gate"]["status"] == "INSUFFICIENT"

    # 当月行存在且不参与门
    assert sc["current_month"] is not None
    assert sc["current_month"]["complete"] is False
    if sc["current_month"]["month"] in (sc["gate"].get("months") or []):
        raise AssertionError("进行中的当月混入了告警门窗口")

    # 报告可渲染
    md = render_scorecard_md(sc)
    assert "月度成绩单" in md and "单月数值仅供观察" in md
