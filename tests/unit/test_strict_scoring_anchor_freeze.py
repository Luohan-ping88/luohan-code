"""冻结锚点静态基线回归锁（2026-11-11 根治轮）。

背景：``test_strict_scoring.py`` 的 62 期冻结锚点原先从活生产
``models/prediction_history.json`` 取「前 62 个不同期号」。该文件是
100 条滚动窗口，主链每轮追加一期就挤出最早一期 ⇒ 锚点窗口整体平移
一期（2026222 被 2026287 取代）⇒ 22 项锚点确定性误报，且
``pre_cycle_deep_audit.py`` 把 pytest_fail 判为 PROBLEM，会 GATE_BLOCK
当晚日循环（爆炸半径约 23h）。

修法：锚点常量/判据/去重口径**一字不改**，把输入窗口固化为静态基线
``deliverables/engineering-assurance/baselines/strict_scoring_anchor62.json``，
fixture 不再读取任何活生产数据文件。

本文件提供四层机械证据：
1. 正向：静态基线精确复现全部冻结锚点（防误杀：正常数据不判失败）。
2. 反向：窗口平移一期后锚点必然失配（证明判据未被放宽/未削）。
3. 反向：锚点常量段 SHA256 与冻结时一致（证明没有改数值迁就实现）。
4. 静态锁：tokenize 剥注释 + AST 剥 docstring，断言 fixture 不含活生产
   数据读取；并补正向断言，防止锁退化成对空集的恒真检查。
"""

from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import re
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.core.evaluation import strict_scoring as ss  # noqa: E402

BASELINE = (
    ROOT / "deliverables" / "engineering-assurance" / "baselines"
    / "strict_scoring_anchor62.json"
)
SUBJECT = ROOT / "tests" / "unit" / "test_strict_scoring.py"

# 冻结锚点期望值（与 test_strict_scoring.py 的 ANCHOR_* 常量逐字对应；
# 这些值在任何修复轮都不得改动 —— 改了就是削判据）。
EXPECT = {
    "mean_log_score": 2.318924,
    "mean_brier": 0.903034,
    "chi2": 15.161,
    "p_value": 0.0865998,
    "rank_le_8_ratio": 0.7613,
    "rank1_ratio": 0.1000,
}
EXPECT_HIST = [31, 34, 35, 24, 42, 25, 21, 24, 40, 34]
EXPECT_POS = {
    "wan": 2.325931,
    "qian": 2.316391,
    "bai": 2.326207,
    "shi": 2.320471,
    "ge": 2.305618,
}
# 锚点常量段的 SHA256（冻结时实测，见本报告 §7.4）。
ANCHOR_CONSTANTS_SHA256 = "48d25338d6bf37f1dc30f254512aeac4360f6a8fbb6a697a26453c3af006e1d1"


def _baseline_payload() -> dict:
    assert BASELINE.is_file(), f"冻结锚点静态基线缺失: {BASELINE}"
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def _materialize(payload: dict, out: Path, records: list[dict]) -> tuple[Path, Path]:
    """把基线 records + 冻结开奖行物化到 tmp_path（零生产写入）。"""
    hist = out / "prediction_history.json"
    hist.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    draws = out / "pl5_processed.csv"
    with draws.open("w", encoding="utf-8", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(payload["draw_header"])
        w.writerows(payload["draw_rows"])
    return hist, draws


# ── 1. 正向用例：静态基线精确复现全部冻结锚点（防误杀） ──────────────────

def test_forward_frozen_baseline_reproduces_all_anchors(tmp_path: Path) -> None:
    payload = _baseline_payload()
    assert payload["schema"] == "pl5.strict_scoring_anchor/1.0"
    assert payload["n_records"] == 86
    assert payload["n_periods"] == 62
    assert payload["first_period"] == "2026222"
    assert payload["last_period"] == "2026286"

    hist, draws = _materialize(payload, tmp_path, payload["records"])
    rep = ss.build_report(hist, draws)
    pooled = rep["pooled"]

    assert rep["n_records_raw"] == 86
    assert rep["n_periods"] == 62
    assert rep["n_observations"] == 310
    assert pooled["mean_log_score"] == pytest.approx(EXPECT["mean_log_score"], abs=1e-6)
    assert pooled["mean_brier"] == pytest.approx(EXPECT["mean_brier"], abs=1e-6)
    assert pooled["chi2"] == pytest.approx(EXPECT["chi2"], abs=1e-3)
    assert pooled["p_value"] == pytest.approx(EXPECT["p_value"], abs=1e-6)
    assert pooled["rank_le_8_ratio"] == pytest.approx(EXPECT["rank_le_8_ratio"], abs=1e-4)
    assert pooled["rank1_ratio"] == pytest.approx(EXPECT["rank1_ratio"], abs=1e-4)
    assert list(pooled["rank_histogram"]) == EXPECT_HIST
    for pos, exp in EXPECT_POS.items():
        assert rep["per_position"][pos]["mean_log_score"] == pytest.approx(exp, abs=1e-6)


# ── 2. 反向用例：窗口平移一期 ⇒ 锚点必然失配（证明判据未削） ──────────────

def test_reverse_shifted_window_breaks_anchors(tmp_path: Path) -> None:
    """模拟活生产滚动：去掉 2026222、追加 2026287。

    若把 fixture 改回「从活文件取前 62 期」，本用例构造的平移窗口就会
    成为真实输入。断言平移后 pooled 值明显偏离冻结锚点 ⇒ 22 项锚点断言
    仍然敏感，修复并没有通过放宽数值来「让测试变绿」。
    """
    payload = _baseline_payload()
    records = [dict(r) for r in payload["records"]]
    first = [r for r in records if str(r.get("period")) == "2026222"]
    last = [r for r in records if str(r.get("period")) == "2026286"]
    assert len(first) == 1 and len(last) == 1

    shifted = [r for r in records if str(r.get("period")) != "2026222"]
    newcomer = dict(last[0])
    newcomer["period"] = "2026287"
    shifted.append(newcomer)

    draw_rows = [list(row) for row in payload["draw_rows"]]
    header = list(payload["draw_header"])
    pi = header.index("period")
    tail = [r for r in draw_rows if r[pi] == "2026286"]
    assert tail, "基线缺少 2026286 开奖行"
    extra = list(tail[-1])
    extra[pi] = "2026287"
    draw_rows.append(extra)
    shifted_payload = dict(payload)
    shifted_payload["draw_rows"] = draw_rows

    hist, draws = _materialize(shifted_payload, tmp_path, shifted)
    rep = ss.build_report(hist, draws)
    pooled = rep["pooled"]

    # 容差与 test_strict_scoring.py 锚点用例逐字对齐（abs=1e-6）：只要偏移
    # 超过该容差，对应锚点断言就会变红 ⇒ 证明数值判据仍敏感、未被放宽。
    anchor_tol = 1e-6
    assert pooled["mean_log_score"] != pytest.approx(
        EXPECT["mean_log_score"], abs=anchor_tol
    ), "窗口平移后 log_score 锚点仍复现 ⇒ 判据已被削"
    assert pooled["mean_brier"] != pytest.approx(
        EXPECT["mean_brier"], abs=anchor_tol
    ), "窗口平移后 Brier 锚点仍复现 ⇒ 判据已被削"
    assert abs(pooled["mean_log_score"] - EXPECT["mean_log_score"]) > anchor_tol
    assert abs(pooled["mean_brier"] - EXPECT["mean_brier"]) > anchor_tol
    assert list(pooled["rank_histogram"]) != EXPECT_HIST


# ── 3. 反向用例：锚点常量段一字未改（机械指纹） ─────────────────────────

def _anchor_constant_block(src: str) -> str:
    """抽取从 ANCHOR_N_RECORDS_RAW 到 ANCHOR_POSITION_FIXED_ALPHA_08 结束的常量段。"""
    m = re.search(r"^ANCHOR_N_RECORDS_RAW\s*=", src, re.M)
    assert m, "未找到锚点常量段起点"
    end = src.find("@pytest.fixture", m.start())
    assert end > m.start()
    return src[m.start():end]


def test_anchor_constants_fingerprint_unchanged() -> None:
    src = SUBJECT.read_text(encoding="utf-8")
    block = _anchor_constant_block(src)
    digest = hashlib.sha256(block.encode("utf-8")).hexdigest()
    assert digest == ANCHOR_CONSTANTS_SHA256, (
        "锚点常量段被改动 —— 禁止通过改数值/容差迁就实现"
    )
    # 正向断言：指纹确实覆盖了关键常量，不是对空串做哈希
    for name in (
        "ANCHOR_MEAN_LOG_SCORE", "ANCHOR_MEAN_BRIER", "ANCHOR_RANK_HISTOGRAM",
        "ANCHOR_CHI2", "ANCHOR_POSITION_LOG_SCORE", "PSEUDO_MEAN_LOG_SCORE",
        "ANCHOR_ALPHA_STAR", "ANCHOR_POSITION_JENSEN_BIAS",
    ):
        assert name in block, f"常量段指纹未覆盖 {name}"


# ── 4. 静态锁：fixture 不得读活生产数据（tokenize 剥注释 + AST 剥 docstring） ─

def _fixture_code_without_comments_and_docstring() -> tuple[str, ast.FunctionDef]:
    src = SUBJECT.read_text(encoding="utf-8")
    tree = ast.parse(src)
    node = next(
        (n for n in tree.body
         if isinstance(n, ast.FunctionDef) and n.name == "_frozen_anchor_window"),
        None,
    )
    assert node is not None, "未找到 _frozen_anchor_window fixture"
    seg = ast.get_source_segment(src, node)
    assert seg
    # AST 剥 docstring：按行列定位，用占位等长空白替换，避免源码偏移
    doc = ast.get_docstring(node, clean=False)
    if doc is not None and node.body:
        d = node.body[0]
        lines = seg.splitlines(keepends=True)
        base = node.lineno
        for i in range(d.lineno - base, d.end_lineno - base + 1):
            if 0 <= i < len(lines):
                lines[i] = re.sub(r"\S", " ", lines[i])
        seg = "".join(lines)
    # tokenize 剥注释（含行内注释），只保留真实代码 token
    kept: list[str] = []
    for tok in tokenize.generate_tokens(io.StringIO(seg).readline):
        if tok.type in (
            tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE,
            tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER,
        ):
            continue
        kept.append(tok.string)
    return " ".join(kept), node


def test_fixture_never_reads_live_production_data() -> None:
    code, node = _fixture_code_without_comments_and_docstring()
    # 反向断言：函数体内不得出现任何活生产数据读取
    forbidden = (
        "HISTORY_PATH . read_text",   # tokenize 后属性访问被空格分隔
        "DRAWS_PATH . open",
        "prediction_history . json",
        "pl5_processed . csv",
        "_anchor_window_records",
    )
    for frag in forbidden:
        assert frag not in code, f"fixture 仍在读取活生产数据: {frag}"
    # 正向断言：锁检查的是真实代码，且 fixture 确实改读静态基线
    assert len(code) > 200, "静态锁退化为对空集检查"
    assert "ANCHOR_BASELINE_PATH" in code, "fixture 未引用冻结基线"
    assert "ANCHOR_BASELINE_PATH . read_text" in code, "fixture 未实际读取基线文件"
    assert "json . loads" in code
    assert "records" in code and "draw_rows" in code
    # 正向断言：autouse fixture + module 作用域仍在，保证所有锚点用例都走基线
    decos = [ast.unparse(d) for d in node.decorator_list]
    assert any("fixture" in d for d in decos)
    assert any("autouse=True" in d for d in decos)
    assert any('scope="module"' in d or "scope='module'" in d for d in decos)
