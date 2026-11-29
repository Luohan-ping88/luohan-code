"""O-96 回归锁：单日志文件含多轮主链时，「本轮启动时刻」的锚点必须取最后一轮。

背景（2026-10-19 复检实战事故）：

* 10-17 夜审计 GATE_BLOCK（P3/pytest 4 项失败）把主链阻塞了约 7h22m，
  10-18 白天 06:07:57 补跑一轮、当晚 23:56:01 再跑一轮。两轮都按「文件创建日」
  追加进同一个 `logs/daily_cycle_run_PROD_20261018.log`。
* 旧口径 `_first_log_ts()` 取**首行** ⇒ 本轮启动被错算成 06:07:57 且日期被
  错锚到 10-19 ⇒ 两个只读检测器同时失真：
  - `_recheck_audit_gate_order.py` 把 10-18 夜 23:32→23:55 的审计判成
    「陈旧 6.2h > 6.0h」⇒ 误报 FAIL-OPEN（exit 2，实际应为 0）；
  - `_recheck_selfheal_freshness.py` 伪造出 22503s「defer 尾部静默」并对
    健康的 O-60 5min 复述机制发出「可能未生效」告警。

纪律：
* 断言**行为**（返回码 + 输出），不断言实现文本 —— 防腐烂。
* C2 交叉校验第二证据：锚点须与 `logs/workflow_state.json:start_time` 一致。
* C4/C5 覆盖 `_recheck_worktree_drift.py --launch` 的**静默降级**缺陷
  （传错格式时原实现静默跳过生产判定，守卫失败不可感知）。
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _load(name: str, fname: str):
    spec = importlib.util.spec_from_file_location(
        name, _ROOT / "scripts" / fname
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GATE = _load("gate_mod_o96", "_recheck_audit_gate_order.py")
FRESH = _load("fresh_mod_o96", "_recheck_selfheal_freshness.py")


# --------------------------------------------------------------------------
# 构造：单文件两轮（白天补跑 + 夜间正式轮），mtime 落在夜间轮的收尾时刻
# --------------------------------------------------------------------------
_TWO_SEG = """[06:07:57] [INFO] ============================================================
[06:07:57] [INFO] PL5 V10.3 自动调度器
[06:07:57] [INFO] ============================================================
[06:07:58] [INFO] 配置加载成功
[12:26:17] [INFO] 单次流程执行成功
[23:56:01] [INFO] ============================================================
[23:56:01] [INFO] PL5 V10.3 自动调度器
[23:56:01] [INFO] ============================================================
[23:56:02] [INFO] 配置加载成功
[06:16:04] [INFO] 单次流程执行成功
"""

_ONE_SEG = """[23:56:01] [INFO] ============================================================
[23:56:01] [INFO] PL5 V10.3 自动调度器
[23:56:01] [INFO] ============================================================
[06:16:04] [INFO] 单次流程执行成功
"""

_NO_BANNER = """[23:56:01] [INFO] 配置加载成功
[06:16:04] [INFO] 单次流程执行成功
"""


def _write(tmp_path: Path, text: str, mtime: datetime) -> Path:
    p = tmp_path / "daily_cycle_run_PROD_20990101.log"
    p.write_text(text, encoding="utf-8")
    import os

    ts = mtime.timestamp()
    os.utime(p, (ts, ts))
    return p


# 文件 mtime = 夜间轮收尾（次日 06:16）
_MT = datetime(2026, 10, 19, 6, 16, 4)


def test_c1_multi_segment_takes_last_banner(tmp_path):
    """C1（核心）：两轮同文件 ⇒ 取最后一个 banner，且日期正确回退一天。"""
    p = _write(tmp_path, _TWO_SEG, _MT)
    ts, nseg = GATE._last_launch_ts(str(p))
    assert nseg == 2, "应识别出 2 轮（多轮文件是本事故的根因特征）"
    assert ts == datetime(2026, 10, 18, 23, 56, 1), ts
    # 旧口径对照：首行会被错锚成 10-19 06:07:57
    assert GATE._first_log_ts(str(p)) == datetime(2026, 10, 19, 6, 7, 57)


def test_c1b_freshness_same_anchor(tmp_path):
    """C1b：freshness 侧必须用同一口径，否则 defer 静默被伪造。"""
    p = _write(tmp_path, _TWO_SEG, _MT)
    ts, nseg = FRESH._last_launch_ts(str(p))
    assert nseg == 2
    assert ts == datetime(2026, 10, 18, 23, 56, 1), ts


def test_c2_single_segment_unchanged(tmp_path):
    """C2：单轮文件行为不退化（与旧口径一致）。"""
    p = _write(tmp_path, _ONE_SEG, _MT)
    ts, nseg = GATE._last_launch_ts(str(p))
    assert nseg == 1
    assert ts == GATE._first_log_ts(str(p)) == datetime(2026, 10, 18, 23, 56, 1)


def test_c3_banner_missing_falls_back(tmp_path):
    """C3：banner 缺失（格式变更）时退回首行口径，绝不返回 None 造成静默漏判。"""
    p = _write(tmp_path, _NO_BANNER, _MT)
    ts, nseg = GATE._last_launch_ts(str(p))
    assert nseg == 0
    assert ts == GATE._first_log_ts(str(p))


def test_c4_gate_order_reports_segment_count(tmp_path, capsys, monkeypatch):
    """C4：多轮文件必须在输出里显式提示段数（守卫决策可感知）。"""
    p = _write(tmp_path, _TWO_SEG, _MT)
    monkeypatch.chdir(_ROOT)
    # [2026-10-19] 隔离：本用例只校验「多轮文件的段数提示」，不得耦合生产
    # `logs/pre_cycle_audit_exit.json`。该走 `__audit_window()` 会读到当天真实
    # attest（若当轮为 GATE_BLOCK 则 status/code 非 finished/0 ⇒ rc=2），
    # 使本用例的通过与否取决于「当天审计结论」，属测试污染（与 O-93/c14 同类）。
    monkeypatch.setattr(GATE, "LOGS", str(tmp_path / "_isolated_logs"))
    rc = GATE.main(["x", str(p)])
    out = capsys.readouterr().out
    assert "2 轮" in out, out
    # 本轮启动 = 23:56:01，审计 23:55:28 收口 ⇒ 合规
    assert "2026-10-18 23:56:01" in out, out
    assert rc in (0, 3), rc


def test_c4b_anchor_disagreement_is_loud(tmp_path, capsys, monkeypatch):
    """C4b（反 fail-open）：banner 锚点与 workflow_state 实质不一致 ⇒ 必须 exit 3。

    场景：末段 banner 属于一次「秒退的崩溃轮」（历史 26/100 日志文件含多个 banner），
    真实那一轮的 start_time 与之偏差巨大。此时无论判 pass 还是 fail 都不可信，
    只能「无法判定」——静默挑一个继续判才是事故源。
    """
    p = _write(tmp_path, _TWO_SEG, _MT)
    monkeypatch.chdir(_ROOT)
    monkeypatch.setattr(
        GATE, "_workflow_state_start", lambda: datetime(2026, 10, 18, 6, 7, 58)
    )
    rc = GATE.main(["x", str(p)])
    out = capsys.readouterr().out
    assert rc == 3, (rc, out)
    assert "无法判定" in out and "不一致" in out, out


def test_c5_drift_launch_bad_format_exits_3():
    """C5（防腐烂/反静默降级）：--launch 格式错误必须显式退出 3，不得静默跳过。"""
    r = subprocess.run(
        [sys.executable, str(_ROOT / "scripts" / "_recheck_worktree_drift.py"),
         "--launch", "not-a-time"],
        cwd=str(_ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace",
    )
    assert r.returncode == 3, (r.returncode, r.stdout, r.stderr)
    assert "无法解析" in (r.stdout + r.stderr)


def test_c6_drift_launch_hhmm_anchors_back_one_day():
    """C6：HH:MM 形式可用，且当该时刻尚未到来时回退到前一日。"""
    r = subprocess.run(
        [sys.executable, str(_ROOT / "scripts" / "_recheck_worktree_drift.py"),
         "--launch", "23:56"],
        cwd=str(_ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace",
    )
    out = r.stdout + r.stderr
    assert "本轮主链启动" in out, out
    # 复检发生在次日 06:xx，「23:56」必须锚到前一天
    # ⛔ 2026-10-21 修正：原此处硬编码 "2026-10-18 23:56" / "2026-10-19 23:56"，
    #    属随日历失效的时间锁断言（10-20 起即滑出窗口，10-21 首次失败）。
    #    脚本行为实测正确（输出 = 今日-1 天的 23:56），通用语义由下一行断言覆盖，故删除。
    assert (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d 23:56") in out, out


@pytest.mark.parametrize("mod", [GATE, FRESH])
def test_c7_banner_regex_matches_production_format(mod):
    """C7（真源校验）：banner 正则必须命中**真实生产日志**的行，不能只命中造的样例。"""
    real = _ROOT / "logs" / "daily_cycle_run_PROD_20261018.log"
    if not real.is_file():
        pytest.skip("生产主链日志不存在（离线环境）")
    hits = 0
    with real.open(encoding="utf-8", errors="ignore") as fh:
        for ln in fh:
            if mod.CYCLE_BANNER.match(ln.rstrip("\n")):
                hits += 1
    assert hits >= 2, "真实日志应命中多个 banner（本轮为 2 轮同文件）"
