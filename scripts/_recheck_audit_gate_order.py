"""只读工具：判定本轮「审计门」是否真正先于主链启动（门禁顺序校验）。

背景（O-52，首见 2026-10-09 复检）：
    设计上 21:55 启动前审计 (run_audit_clean) 持锁 -> guard defer -> 审计
    GATE_PASS 释放锁 -> guard 拉起主链。若审计未按时启动/启动晚于主链，则
    门禁实际 fail-open：审计即使判 GATE_BLOCK 也无法阻止主链。

判据（全部只读，零副作用）：
    t_launch  = 主链日志中**最后一个**调度器 banner 的时刻（本轮启动）
                [O-96] 单日志可含多轮，取首行会错锚到更早那一轮
    t_audit_s = logs/pre_cycle_audit_run_<前晚>.log 抬头时间
    t_audit_e = logs/pre_cycle_audit_exit.json 的 updated_at
    GATE 顺序合规 <=> t_audit_e <= t_launch（审计先收口，主链后启动）

用法：
    python scripts/_recheck_audit_gate_order.py            # 自动定位最新主链日志
    python scripts/_recheck_audit_gate_order.py <logpath>  # 指定主链日志

退出码：
    0 = 顺序合规（审计先于主链收口）
    2 = FAIL-OPEN（主链先于审计启动，门禁失效）
    3 = 无法判定（缺文件/缺时间戳）
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = os.path.join(ROOT, "logs")

TS_HEAD = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]")
# [O-96 2026-10-19] 主链日志按「文件创建日」命名且**同日多轮会追加进同一文件**
# （实测 2026-10-18：白天补跑 06:07:57→12:26:17 + 夜间 23:56:01→06:16:04 同文件）。
# 故「新一轮开始」的标志 = 调度器 banner 行；取**最后一个** banner 才是本轮启动。
CYCLE_BANNER = re.compile(
    r"^\[(\d{2}):(\d{2}):(\d{2})\][^\n]*PL5 V[\d.]+\s+自动调度器"
)
AUDIT_HEAD = re.compile(
    r"PL5 日循环启动前.+?(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})"
)

# [O-70 2026-10-15] 审计 attest 距主链启动的**最大合理时长**。
# 审计由 WorkBuddy 自动化（每日约 22:56）拉起，约 21~23min 收口后主链拉起
# ⇒ 正常 age 为**分钟级**。若审计根本没跑，`pre_cycle_audit_exit.json` 里留下的
# 是**上一轮**的陈旧 attest，age 为**小时级（约 24h）**。
# 取 6h 留足余量（>10 倍真实值，符合「理论边界 + 余量≥30%」），避免误报。
AUDIT_MAX_AGE_SEC = 6 * 3600


def _latest_cycle_log() -> str | None:
    cands = [
        p
        for p in glob.glob(os.path.join(LOGS, "daily_cycle_run_*.log"))
        if os.path.isfile(p)
    ]
    if not cands:
        return None
    return max(cands, key=os.path.getmtime)


def _resolve_day(path: str, h: int, mi: int, s: int) -> datetime:
    """把日志里的 HH:MM:SS 结合文件 mtime 还原成完整时刻。

    主链跨午夜：若该时刻 > mtime 时刻（+5min 容差），说明它属前一日。
    """
    mt = datetime.fromtimestamp(os.path.getmtime(path))
    base = mt.replace(hour=0, minute=0, second=0, microsecond=0)
    cand = base + timedelta(hours=h, minutes=mi, seconds=s)
    if cand > mt + timedelta(minutes=5):
        cand -= timedelta(days=1)
    return cand


def _first_log_ts(path: str) -> datetime | None:
    """主链日志首行时间戳（只有 HH:MM:SS，日期由文件 mtime 反推）。

    ⚠️ 遗留口径：单文件含多轮时会取到**最早那一轮**，见 `_last_launch_ts`。
    """
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for ln in fh:
            m = TS_HEAD.match(ln.strip())
            if m:
                return _resolve_day(path, *map(int, m.groups()))
    return None


def _last_launch_ts(path: str) -> tuple[datetime | None, int]:
    """本轮（= 文件中**最后一轮**）主链启动时刻 + 文件内 banner 段数。

    [O-96 2026-10-19] 实战事故：10-17 夜审计 GATE_BLOCK 阻塞主链 7h22m，
    10-18 白天 06:07:57 补跑一轮、当晚 23:56:01 再跑一轮，两轮按「文件创建日」
    追加进同一个 `daily_cycle_run_PROD_20261018.log`。旧的 `_first_log_ts`
    取首行 ⇒ 把本轮启动错算成 06:07:57（并把日期错锚成 10-19）⇒
    `_recheck_audit_gate_order.py` 误报 FAIL-OPEN（exit 2，实为 exit 0）、
    `_recheck_selfheal_freshness.py` 伪造 22503s「defer 静默」告警。

    取**最后一个调度器 banner** 才是本轮启动；banner 缺失时退回首行口径。
    """
    last: tuple[int, int, int] | None = None
    nseg = 0
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for ln in fh:
            m = CYCLE_BANNER.match(ln.rstrip("\n"))
            if m:
                last = tuple(map(int, m.groups()))  # type: ignore[assignment]
                nseg += 1
    if last is None:
        return _first_log_ts(path), 0
    return _resolve_day(path, last[0], last[1], last[2]), nseg


def _workflow_state_start() -> datetime | None:
    """交叉校验第二证据：logs/workflow_state.json 的 start_time。"""
    p = os.path.join(LOGS, "workflow_state.json")
    if not os.path.isfile(p):
        return None
    try:
        js = json.loads(open(p, encoding="utf-8").read())
        st = js.get("start_time")
        if st:
            return datetime.fromisoformat(st).replace(tzinfo=None)
    except Exception:
        return None
    return None


def _audit_window(logpath: str):
    """返回 (审计开始, 审计结束, 判定行)。"""
    mt = datetime.fromtimestamp(os.path.getmtime(logpath))
    # 审计 run log 按「前晚日期」命名（主链跨午夜，审计属启动前一日）
    day = mt.date()
    if mt.hour < 12:  # 主链次日凌晨收尾 -> 审计属前一日
        day = day - timedelta(days=1)
    stamp = day.strftime("%Y%m%d")
    run_log = os.path.join(LOGS, "pre_cycle_audit_run_%s.log" % stamp)
    start = None
    if os.path.isfile(run_log):
        with open(run_log, encoding="utf-8", errors="ignore") as fh:
            for ln in fh:
                m = AUDIT_HEAD.search(ln)
                if m:
                    y, mo, d, h, mi, s = (int(x) for x in m.groups())
                    start = datetime(y, mo, d, h, mi, s)
                    break
    end = None
    status = None
    code = None
    exit_json = os.path.join(LOGS, "pre_cycle_audit_exit.json")
    if os.path.isfile(exit_json):
        try:
            js = json.loads(open(exit_json, encoding="utf-8").read())
            ua = js.get("updated_at")
            if ua:
                end = datetime.fromisoformat(ua).replace(tzinfo=None)
            # [O-70] 正向证据：不只取时间，还要看审计是否真的「跑完并通过」
            status = js.get("status")
            code = js.get("exit_code")
        except Exception:
            end = None
    return start, end, run_log, status, code


def main(argv: list[str]) -> int:
    logpath = argv[1] if len(argv) > 1 else _latest_cycle_log()
    if not logpath or not os.path.isfile(logpath):
        print("[O-52] 无法定位主链日志")
        return 3
    t_launch, nseg = _last_launch_ts(logpath)
    t_as, t_ae, run_log, status, code = _audit_window(logpath)
    print("[O-52] 审计门顺序校验")
    print("       主链日志 : %s" % os.path.basename(logpath))
    if nseg > 1:
        print(
            "       ⓘ 单文件含 %d 轮；按「最后一个 banner」取本轮启动"
            "（O-96：过早的旧轮会被 _first_log_ts 误当本轮）" % nseg
        )
    print("       主链启动 : %s" % (t_launch or "NA"))
    ws = _workflow_state_start()
    if ws and t_launch:
        delta = abs((ws - t_launch).total_seconds())
        if delta <= 120:
            print("       交叉校验 : workflow_state.start_time=%s（一致）" % ws)
        else:
            # [O-96] 两个锚点实质性不一致 ⇒ 本轮到底是「哪个 banner 在跑」无法定论，
            # 例如末段 banner 属于一次秒退的崩溃轮。此时任何 pass/fail 都不可信，
            # 按「守卫失败必须可感知」一律转 **无法判定(3)**，绝不静默挑一个继续判。
            print(
                "       交叉校验 : workflow_state.start_time=%s（⚠ 与 banner 偏差 %.0fs）"
                % (ws, delta)
            )
            print(
                "       判定     : 无法判定 —— 启动锚点交叉校验不一致"
                "（可能末段 banner 是一次崩溃轮）；请人工确认后复跑"
            )
            return 3
    print("       审计 run : %s" % os.path.basename(run_log))
    print("       审计开始 : %s" % (t_as or "NA"))
    print("       审计结束 : %s" % (t_ae or "NA"))
    print("       审计 attest : status=%s exit_code=%s" % (status, code))
    if not (t_launch and t_ae):
        print("       判定     : 无法判定（缺时间戳）")
        return 3

    # [O-70 2026-10-15] 补**正向证据校验**。原实现只判 `t_ae <= t_launch`（顺序），
    # 存在致命盲区：若审计**根本没跑**（WorkBuddy 自动化未触发），exit.json 里留的
    # 是**上一轮**的陈旧 attest，`t_ae <= t_launch` 依然成立 ⇒ 误判「合规」，
    # 而实际是 fail-open —— 主链未经审计直接启动且日志零告警。
    # 故补两个正向条件：① attest 属于本轮窗口；② 审计真的跑完并通过。
    if t_ae > t_launch:
        gap = (t_ae - t_launch).total_seconds()
        print(
            "       判定     : ❌ FAIL-OPEN —— 主链先于审计收口 %.0fs"
            "（本轮审计无法真正拦截主链）" % gap
        )
        return 2
    age = (t_launch - t_ae).total_seconds()
    if age > AUDIT_MAX_AGE_SEC:
        print(
            "       判定     : ❌ FAIL-OPEN —— 审计 attest 非本轮（陈旧 %.1fh > %.1fh）"
            % (age / 3600.0, AUDIT_MAX_AGE_SEC / 3600.0)
        )
        print(
            "                  本轮极可能**未经审计**直接启动：审计自动化未触发"
            " ⇒ 无锁 ⇒ guard 不 defer ⇒ 主链无审计开跑且零告警（O-70）。"
        )
        return 2
    if status != "finished" or code != 0:
        print(
            "       判定     : ❌ FAIL-OPEN —— 审计未正常收口"
            "（status=%s exit_code=%s，期望 finished/0）" % (status, code)
        )
        return 2
    print(
        "       判定     : ✅ 合规（审计先收口 %.0fs + attest 属本轮 + 状态/退出码正常）"
        % age
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
