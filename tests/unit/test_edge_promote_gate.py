"""回归锁：edge_promote 开闸时机自动检测器（scripts/_recheck_edge_promote_gate.py）。

背景（2026-10-19 客户授权「让人工智能自行判定开闸时机」）：
    客户要求把 edge_promote 开闸判定写进每日 06:20 复检。判定规则全部预注册
    固化在检测器（R1 数据充分性 / R2 EDGE 存在 / R3 显著性复核 / R4 复现性 /
    R5 口径一致 / R6 卫生间隔 + C1 对称撤销），复检 AI 只执行不裁量。

守卫性质：
    ① 规则行为锁 —— 每条预注册规则的通过/不通过路径（防未来放宽阈值/跳规则）；
    ② O-8 生产零写入锁 —— 测试全程 CONFIG/SHADOW/GATE_LEDGER 路径注入 tmp；
    ③ --apply 动作锁 —— 写前备份、单键翻转、顶层键数不变、窗口护栏、台账必记。
"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

_SPEC = importlib.util.spec_from_file_location(
    "recheck_edge_promote_gate", ROOT / "scripts" / "_recheck_edge_promote_gate.py"
)
MOD = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(MOD)


# ────────────────────────── 公共工具 ──────────────────────────


@pytest.fixture(autouse=True)
def _isolate_paths(tmp_path, monkeypatch):
    """O-8：三路径全部注入 tmp，测试绝不触生产 config/台账/影子台账。"""
    cfg = tmp_path / "scheduler_config_v8.json"
    cfg.write_text(
        json.dumps(
            {
                "direction_admission_shadow": {"enabled": True, "edge_promote": False},
                "other_top_key": {"keep": 1},
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    shadow_dir = tmp_path / "admission_shadow"
    shadow_dir.mkdir()
    ledger = tmp_path / "edge_promote_gate.jsonl"
    monkeypatch.setattr(MOD, "CONFIG_PATH", str(cfg), raising=False)
    monkeypatch.setattr(MOD, "SHADOW_DIR_PATH", str(shadow_dir), raising=False)
    monkeypatch.setattr(MOD, "GATE_LEDGER_PATH", str(ledger), raising=False)
    yield {"config": cfg, "shadow_dir": shadow_dir, "ledger": ledger}


def _shadow_file(shadow_dir: Path, day: str, rows: list[dict]) -> None:
    with open(shadow_dir / f"{day}.jsonl", "a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _row(
    verdict="BELOW_GATE",
    n_paired=100,
    fdr=0.40,
    pp=0.40,
    knob="k1",
    baseline="applied",
    baseline_effective=None,
    day="20261120",
    ts=None,
) -> dict:
    d = {
        "schema_version": "oc.m2_admission_shadow/1.0",
        "ts": ts or f"{day[:4]}-{day[4:6]}-{day[6:8]}T23:00:00",
        "card_id": f"card-{knob}",
        "knob": knob,
        "shadow": True,
        "baseline": baseline,
        "n_paired": n_paired,
        "gate_verdict_shadow": verdict,
        "paired_diff": 0.01,
        "p_perm": pp,
        "fdr_q": fdr,
    }
    if baseline_effective is not None:
        d["baseline_effective"] = baseline_effective
    return d


def _bulk(shadow_dir: Path, n: int, **kw) -> None:
    """灌 n 条 BELOW_GATE 垫底行（默认全同日，供 R1 计数）。"""
    _shadow_file(
        shadow_dir, kw.pop("day", "20261120"), [_row(**kw) for _ in range(n)]
    )


NOW = datetime.now().replace(microsecond=0)  # 相对真实时间，main()/evaluate() 同基准


# ────────────────────────── R1 数据充分性 ──────────────────────────


def test_r1_cold_start_insufficient_exit0(_isolate_paths):
    """冷启动（目录空）→ INSUFFICIENT_DATA；CLOSED+INSUFFICIENT 是一致态 exit 0。"""
    rc = MOD.main(["x", "--no-ledger"])
    assert rc == 0
    cur, _n, err = MOD._read_config_edge_promote()
    assert cur is False and err is None


def test_r1_29_records_insufficient(_isolate_paths):
    _bulk(_isolate_paths["shadow_dir"], 29)
    verdict, rules, reasons, _ev = MOD.evaluate(
        MOD.load_shadow_rows(_isolate_paths["shadow_dir"])[0], [], False, NOW
    )
    assert verdict == "INSUFFICIENT_DATA"
    assert rules["R1"] is False
    assert any(r.startswith("R1:") for r in reasons)


def test_r1_boundary_30_records_proceeds_to_r2(_isolate_paths):
    """边界：恰 30 条 → 过 R1，进 R2（无 EDGE → HOLD R2）。"""
    _bulk(_isolate_paths["shadow_dir"], 30)
    verdict, rules, reasons, _ev = MOD.evaluate(
        MOD.load_shadow_rows(_isolate_paths["shadow_dir"])[0], [], False, NOW
    )
    assert rules["R1"] is True
    assert verdict == "HOLD"
    assert rules["R2"] is False
    assert any(r.startswith("R2:") for r in reasons)


# ────────────────────────── R3 显著性复核 ──────────────────────────


def _edge_setup(shadow_dir: Path, **edge_kw):
    """30 条垫底 + 2 日合格 EDGE。

    时间基准（相对真实 NOW，与 main() 一致）：EDGE 行在 NOW-5d/NOW-4d，
    供 C1 测试把 OPEN 放在 NOW-3d（晚于 EDGE —— 开闸必然发生在 EDGE 观察之后）
    且晚于 late 行（NOW-1d）之前 —— 三段时序不得倒置。
    """
    _bulk(shadow_dir, 30, day="20260101")
    base = dict(verdict="EDGE_DETECTED", fdr=0.01, pp=0.01, knob="k1",
                baseline="applied", n_paired=100)
    base.update(edge_kw)
    _shadow_file(shadow_dir, "20260101", [
        _row(day="20260101", ts=(NOW - timedelta(days=5)).isoformat(), **base)
    ])
    _shadow_file(shadow_dir, "20260102", [
        _row(day="20260102", ts=(NOW - timedelta(days=4)).isoformat(), **base)
    ])


@pytest.mark.parametrize(
    "kw",
    [
        {"n_paired": 49},      # 样本量不足（N_MIN=50 边界）
        {"fdr": 0.05},         # fdr_q 恰在 alpha 上（须严格小于）
        {"pp": 0.06},          # p_perm 不显著
        {"fdr": None},         # 脏值
    ],
)
def test_r3_edge_but_not_qualified_holds(_isolate_paths, kw):
    _edge_setup(_isolate_paths["shadow_dir"], **kw)
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, reasons, _ev = MOD.evaluate(rows, [], False, NOW)
    assert verdict == "HOLD"
    assert rules["R3"] is False
    assert any(r.startswith("R3:") for r in reasons)


def test_r3_boundary_n_paired_50_qualifies(_isolate_paths):
    """边界：n_paired=50（=N_MIN）合格。"""
    _edge_setup(_isolate_paths["shadow_dir"], n_paired=50)
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, _r, _ev = MOD.evaluate(rows, [], False, NOW)
    assert rules["R3"] is True
    assert verdict == "OPEN_NOW"  # R4/R5 也满足（2 日 + applied）


# ────────────────────────── R4 复现性 ──────────────────────────


def test_r4_same_day_only_holds(_isolate_paths):
    """合格 EDGE 仅同日两行 → 不算复现（按文件日期去重）。"""
    _bulk(_isolate_paths["shadow_dir"], 30, day="20261120")
    _shadow_file(
        _isolate_paths["shadow_dir"], "20261128",
        [_row(verdict="EDGE_DETECTED", fdr=0.01, pp=0.01, day="20261128")] * 2,
    )
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, reasons, ev = MOD.evaluate(rows, [], False, NOW)
    assert verdict == "HOLD"
    assert rules["R4"] is False
    assert any(r.startswith("R4:") for r in reasons)
    assert ev["knob_days"] == {"k1": 1}


# ────────────────────────── R5 口径一致 ──────────────────────────


def test_r5_default_baseline_holds(_isolate_paths):
    """跨 2 日合格 EDGE 但 baseline=default → HOLD（生产消费口径未对齐）。"""
    _edge_setup(_isolate_paths["shadow_dir"], baseline="default")
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, reasons, ev = MOD.evaluate(rows, [], False, NOW)
    assert verdict == "HOLD"
    assert rules["R4"] is True
    assert rules["R5"] is False
    assert any(r.startswith("R5:") for r in reasons)
    assert ev["has_baseline_applied"] is False


def test_r5_baseline_effective_overrides(_isolate_paths):
    """[2026-10-19 治本] baseline_effective 优先于 baseline 意图值：
    意图 applied 但实际回退 default（effective=default）⇒ R5 不得放行。"""
    _bulk(_isolate_paths["shadow_dir"], 30, day="20260101")
    base = dict(verdict="EDGE_DETECTED", fdr=0.01, pp=0.01, knob="k1",
                baseline="applied", baseline_effective="default", n_paired=100)
    _shadow_file(_isolate_paths["shadow_dir"], "20260101", [
        _row(day="20260101", ts=(NOW - timedelta(days=5)).isoformat(), **base)
    ])
    _shadow_file(_isolate_paths["shadow_dir"], "20260102", [
        _row(day="20260102", ts=(NOW - timedelta(days=4)).isoformat(), **base)
    ])
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, _r, ev = MOD.evaluate(rows, [], False, NOW)
    assert rules["R5"] is False and verdict == "HOLD"
    assert ev["has_baseline_applied"] is False


def test_r5_baseline_effective_applied_passes(_isolate_paths):
    """effective=applied（真实生效）⇒ R5 放行（旧行无 effective 键回退 baseline）。"""
    _bulk(_isolate_paths["shadow_dir"], 30, day="20260101")
    _shadow_file(_isolate_paths["shadow_dir"], "20260101", [
        _row(verdict="EDGE_DETECTED", fdr=0.01, pp=0.01,
             day="20260101", ts=(NOW - timedelta(days=5)).isoformat(),
             baseline="applied", baseline_effective="applied")
    ])
    _shadow_file(_isolate_paths["shadow_dir"], "20260102", [
        _row(verdict="EDGE_DETECTED", fdr=0.01, pp=0.01,
             day="20260102", ts=(NOW - timedelta(days=4)).isoformat(),
             baseline="applied")  # 旧行无 effective 键 → 回退 baseline
    ])
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, _r, _ev = MOD.evaluate(rows, [], False, NOW)
    assert rules["R5"] is True and verdict == "OPEN_NOW"


# ────────────────────────── R6 卫生间隔 ──────────────────────────


def _ledger_line(path: Path, event: str, ts: datetime) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": event, "ts": ts.isoformat()}) + "\n")


def test_r6_cooldown_5d_holds_8d_passes(_isolate_paths):
    _edge_setup(_isolate_paths["shadow_dir"])
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    led = _isolate_paths["ledger"]
    _ledger_line(led, "CLOSE", NOW - timedelta(days=5))
    verdict, rules, reasons, _ev = MOD.evaluate(rows, MOD.load_gate_ledger(str(led)), False, NOW)
    assert verdict == "HOLD" and rules["R6"] is False
    assert any("卫生间隔" in r for r in reasons)
    # 第二段用独立台账：evaluate 取 max(changes)，叠加两条会互相污染
    led.write_text("", encoding="utf-8")
    _ledger_line(led, "CLOSE", NOW - timedelta(days=8))
    verdict2, rules2, _r2, _e2 = MOD.evaluate(rows, MOD.load_gate_ledger(str(led)), False, NOW)
    assert rules2["R6"] is True and verdict2 == "OPEN_NOW"


# ────────────────────────── C1 对称撤销 ──────────────────────────


def test_c1_signal_gone_close_needed(_isolate_paths):
    """config=true + OPEN 后 10 条新裁决全无 EDGE → CLOSE_NEEDED。"""
    _edge_setup(_isolate_paths["shadow_dir"])
    led = _isolate_paths["ledger"]
    _ledger_line(led, "OPEN", NOW - timedelta(days=3))
    # OPEN 之后（ts 更新）新增 10 条无 EDGE
    late = [
        _row(day="20261129", ts=(NOW - timedelta(days=1)).isoformat())
        for _ in range(10)
    ]
    _shadow_file(_isolate_paths["shadow_dir"], "20261129", late)
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, reasons, _ev = MOD.evaluate(rows, MOD.load_gate_ledger(str(led)), True, NOW)
    assert verdict == "CLOSE_NEEDED"
    assert rules["C1"] is True
    assert any(r.startswith("C1:") for r in reasons)


def test_c1_below_window_no_close(_isolate_paths):
    """OPEN 后仅 9 条新裁决（< 观察窗 10）→ 不触发撤销。"""
    _edge_setup(_isolate_paths["shadow_dir"])
    led = _isolate_paths["ledger"]
    _ledger_line(led, "OPEN", NOW - timedelta(days=8))
    late = [
        _row(day="20261129", ts=(NOW - timedelta(days=1)).isoformat())
        for _ in range(9)
    ]
    _shadow_file(_isolate_paths["shadow_dir"], "20261129", late)
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, rules, _r, _ev = MOD.evaluate(rows, MOD.load_gate_ledger(str(led)), True, NOW)
    assert verdict == "OPEN_NOW"
    assert rules["C1"] is False


def test_c1_open_after_new_edge_stays(_isolate_paths):
    """OPEN 后新裁决含 EDGE → 撤销不触发（保持 OPEN）。"""
    _edge_setup(_isolate_paths["shadow_dir"])
    led = _isolate_paths["ledger"]
    _ledger_line(led, "OPEN", NOW - timedelta(days=8))
    late = [
        _row(day="20261129", verdict="EDGE_DETECTED", fdr=0.01, pp=0.01,
             ts=(NOW - timedelta(days=1)).isoformat())
        for _ in range(10)
    ]
    _shadow_file(_isolate_paths["shadow_dir"], "20261129", late)
    rows, _err, _ninv = MOD.load_shadow_rows(_isolate_paths["shadow_dir"])
    verdict, _rules, _r, _ev = MOD.evaluate(rows, MOD.load_gate_ledger(str(led)), True, NOW)
    assert verdict == "OPEN_NOW"


# ────────────────────────── --apply 动作锁 ──────────────────────────


def test_apply_open_writes_config_backup_and_ledger(_isolate_paths, monkeypatch):
    _edge_setup(_isolate_paths["shadow_dir"])
    monkeypatch.setattr(MOD, "_in_apply_window", lambda now: True)  # 时段无关
    rc = MOD.main(["x", "--apply"])
    assert rc == 0
    cfg = _isolate_paths["config"]
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["direction_admission_shadow"]["edge_promote"] is True
    assert data["other_top_key"] == {"keep": 1}  # 其他键零扰动
    assert len(list(cfg.parent.glob("scheduler_config_v8.json.bak_*"))) == 1
    lines = _isolate_paths["ledger"].read_text(encoding="utf-8").splitlines()
    events = [json.loads(ln)["event"] for ln in lines]
    assert events[-1] == "OPEN"
    assert "EVAL" in events


def test_apply_close_restores_false(_isolate_paths, monkeypatch):
    _edge_setup(_isolate_paths["shadow_dir"])
    monkeypatch.setattr(MOD, "_in_apply_window", lambda now: True)  # 时段无关
    # 模拟「已开闸」状态（C1 撤销只在 config=true 时评估）
    cfg = _isolate_paths["config"]
    d = json.loads(cfg.read_text(encoding="utf-8"))
    d["direction_admission_shadow"]["edge_promote"] = True
    cfg.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    led = _isolate_paths["ledger"]
    _ledger_line(led, "OPEN", NOW - timedelta(days=3))
    late = [_row(day="20260103", ts=(NOW - timedelta(days=1)).isoformat())
            for _ in range(10)]
    _shadow_file(_isolate_paths["shadow_dir"], "20260103", late)
    rc = MOD.main(["x", "--apply"])
    assert rc == 0
    data = json.loads(_isolate_paths["config"].read_text(encoding="utf-8"))
    assert data["direction_admission_shadow"]["edge_promote"] is False
    events = [json.loads(ln)["event"]
              for ln in led.read_text(encoding="utf-8").splitlines()]
    assert events[-1] == "CLOSE"


def test_apply_window_guard_rejects(_isolate_paths, monkeypatch):
    """窗口护栏：非 05:30-20:00 时段 --apply 拒绝且生产零变化。"""
    _edge_setup(_isolate_paths["shadow_dir"])
    monkeypatch.setattr(MOD, "APPLY_WINDOW", (0, 1), raising=False)  # 必不在窗内
    rc = MOD.main(["x", "--apply"])
    assert rc == 3
    data = json.loads(_isolate_paths["config"].read_text(encoding="utf-8"))
    assert data["direction_admission_shadow"]["edge_promote"] is False  # 未变
    assert not list(_isolate_paths["config"].parent.glob("*.bak_*"))


def test_eval_ledger_dedup_same_verdict(_isolate_paths):
    """同 verdict 复跑不重复追加 EVAL（台账=状态变更史，不膨胀）。"""
    _edge_setup(_isolate_paths["shadow_dir"])
    MOD.main(["x", "--no-ledger"])  # 只读跑两次
    MOD.main(["x", "--no-ledger"])
    assert not _isolate_paths["ledger"].exists()  # --no-ledger 不写


def test_eval_ledger_appends_only_on_change(_isolate_paths):
    _edge_setup(_isolate_paths["shadow_dir"])
    MOD.main(["x"])  # 第一次：EVAL(HOLD/OPEN_NOW 依当前行)
    MOD.main(["x"])  # 第二次同 verdict → 不追加
    lines = _isolate_paths["ledger"].read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["event"] == "EVAL"


def test_config_missing_exit3(_isolate_paths, monkeypatch):
    monkeypatch.setattr(MOD, "CONFIG_PATH",
                        str(_isolate_paths["config"].parent / "nope.json"), raising=False)
    assert MOD.main(["x"]) == 3


def test_shadow_rows_skip_dirty_lines(_isolate_paths):
    """脏行（坏 JSON/异 schema/空 verdict）跳过不计数（不猜、不崩）。"""
    d = _isolate_paths["shadow_dir"]
    with open(d / "20261120.jsonl", "w", encoding="utf-8") as fh:
        fh.write("not-json\n")
        fh.write(json.dumps({"schema_version": "other/1.0", "gate_verdict_shadow": "X"}) + "\n")
        fh.write(json.dumps({"schema_version": "oc.m2_admission_shadow/1.0",
                             "gate_verdict_shadow": None}) + "\n")
        fh.write(json.dumps(_row()) + "\n")
    rows, errors, _ninv = MOD.load_shadow_rows(str(d))
    assert len(rows) == 1 and errors == []
    assert rows[0]["_source_date"] == "20261120"
