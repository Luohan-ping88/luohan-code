"""只读工具：自愈层常驻进程「字节码新鲜度」检测 + 审计 defer 尾部静默时长。

背景（O-62，首见 2026-10-11 复检）：
    三层自愈（L1 guard 60s / L2 sentinel 5min / L3 主自动化）里的 guard /
    keepalive 是**常驻长生命周期进程**。它们只在启动时把 monitor/*.py 载入
    内存，之后即使源码被改，也不会自动生效 —— 唯一的内建重载触发点是
    `monitor/pl5_proc_utils.py` 的 md5 指纹变化（[GUARD-SELF] 自重建）。

    2026-10-10 的 commit `7d570a2` 改了 `monitor/pl5_guard.py`（O-60：审计
    defer 复述间隔 30min -> 5min）与 `monitor/cycle_sentinel.py`，但**未回写
    pl5_proc_utils.py** ⇒ guard PID 3768（2026-10-08 14:18:08 启动）始终运行
    旧字节码 ⇒ O-60 在生产从未生效（实测 10-10 周期 23:13:57 一条 WARNING 后
    到 23:20:14 主链拉起，**6m11s 静默**，与 10-09 的 7m16s 同类）。

    本工具把这类「改了自愈层却静默不生效」变成**每轮可观测**：
      ① 常驻进程 create_time  vs  monitor/*.py 的 mtime  -> 陈旧即退出码 2
      ② 审计 defer 最后一条 WARNING -> 主链启动 的静默时长（与复述间隔对照）

判据（全部只读，零副作用、零进程操作）：
    进程识别：cmdline 末元素以 .py 结尾且 basename 命中 guard/keepalive/sentinel
              （排除自身 PID；排除父进程非 python 的 shell 包装，O-54 教训）
    陈旧     : 任一 monitor/*.py 的 mtime > 进程 create_time（+60s 容差）
    静默     : 主链启动时刻 - guard.log 中最后一条 defer WARNING 时刻
              > 复述间隔（默认 300s）⇒ 判定复述未在生效（与 O-60 相关）

用法：
    python scripts/_recheck_selfheal_freshness.py            # 自动定位最新主链日志
    python scripts/_recheck_selfheal_freshness.py <logpath>  # 指定主链日志

退出码：
    0 = 新鲜（所有常驻进程均晚于其依赖源码的最后修改）
    2 = 陈旧（存在常驻进程早于 monitor/*.py 最后修改 —— 改动未生效）
    3 = 无法判定（缺 psutil / 缺进程 / 缺时间戳）
"""
from __future__ import annotations

import glob
import os
import re
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = os.path.join(ROOT, "logs")
MONITOR = os.path.join(ROOT, "monitor")
SRC = os.path.join(ROOT, "src")

# 只关心「常驻长生命周期自愈进程」；一次性脚本不受重载问题影响
WATCH = ("pl5_guard.py", "pl5_keepalive.py", "cycle_sentinel.py")
FRESH_TOLERANCE_SEC = 60.0

# [O-81 2026-10-15] 各常驻进程**真正依赖**的源码（按实际 import 闭包实测；键=进程脚本名，
# 值=相对仓库根的正斜杠路径）。
#
# 原实现把 `monitor/pl5_proc_utils.py` **无条件**并给全部三个进程，导致：
#   · 假阳性：keepalive 并不依赖它 —— 实测 `monitor/pl5_keepalive.py` 顶层仅
#     `runpy/sys/pathlib`，`monitor/prevent_sleep.py` 仅 `ctypes/logging/sys/time/
#     datetime/pathlib` + `src.core.utils.logger`，两者对 `pl5_proc_utils` 引用数 **0/0**。
#     只要有人回写 proc_utils（如 md5 nudge），keepalive 就被天天误判「陈旧」。
#   · 假阴性（更危险）：`_monitor_mtimes()` 只 glob `monitor/*.py`，`src/` 下的
#     `src/core/utils/logger.py` 永远进不了采集范围 —— 改了它会被误判「新鲜」。
#
# 防 fail-open：本表为显式白名单，新增依赖若忘记登记会**漏判**。故另配
# `_check_deps_coverage()` 用 AST 静态扫描各进程脚本的本地 import，与表比对，
# 未覆盖的一律显式提示（降噪不得以漏报为代价）。
PROC_DEPS = {
    "pl5_guard.py": (
        "monitor/pl5_guard.py",
        "monitor/pl5_proc_utils.py",
        "monitor/__init__.py",
        "src/core/utils/logger.py",
        # 【2026-10-25 补登记】guard 引入 alert_center 告警通道（restart_cap 满等
        # 场景 raise/resolve_alert，:386/:404/:438）——漏登记会静默漏报新鲜度。
        "src/core/monitoring/alert_center.py",
        # 【2026-12-24 补登记】guard 的拉起改走 cycle_recovery 终态机（诊断/修复/
        # 判活）；它是**运行期行为**的一部分，改它同样需要 guard 重载才生效。
        "monitor/cycle_recovery.py",
    ),
    "pl5_keepalive.py": (
        "monitor/pl5_keepalive.py",
        "monitor/prevent_sleep.py",
        "src/core/utils/logger.py",
    ),
    "cycle_sentinel.py": (
        "monitor/cycle_sentinel.py",
        "monitor/pl5_proc_utils.py",
        "monitor/__init__.py",
        "src/core/utils/logger.py",
        # 【2026-10-25 补登记】sentinel 引入 alert_center（:65 顶层）与
        # health_aggregator（:183 读统一健康快照）。
        "src/core/monitoring/alert_center.py",
        "src/core/monitoring/health_aggregator.py",
        # 【2026-12-24 补登记】sentinel 的拉起同样改走 cycle_recovery 终态机。
        "monitor/cycle_recovery.py",
    ),
}
# [O-62 2026-10-12] 旧注释写 `monitor/pl5_guard.py:285` 是漂移值（该文件无此常量）。
# 实测真值：AUDIT_DEFER_WARN_AFTER_SEC(=15min) 在 :317、AUDIT_DEFER_WARN_EVERY_SEC
# (=5min) 在 :318 —— **此处不再钉行号**，改按**常量名**对齐，从根上消除漂移源
# （Cody 建议：钉行号本身就是一类会随源码编辑腐烂的耦合；要对齐就对齐标识符）。
# 不直接 `from monitor.pl5_guard import ...`：该模块顶层会 basicConfig 挂
# logs/pl5_guard.log handler，只读诊断脚本引入它有副作用。
DEFER_WARN_EVERY_SEC = 5 * 60  # 对齐 monitor/pl5_guard.py: AUDIT_DEFER_WARN_EVERY_SEC（O-60）

TS_HEAD = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]")
# [O-96 2026-10-19] 「新一轮开始」标志行；取**最后一个**才是本轮启动
# （单日志可含多轮：白天补跑 + 夜间正式轮追加进同一文件）
CYCLE_BANNER = re.compile(
    r"^\[(\d{2}):(\d{2}):(\d{2})\][^\n]*PL5 V[\d.]+\s+自动调度器"
)
DATE_HEAD = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})")

# 三种行首格式都要认（同一文件里混排，见 _last_defer_warning_tod 文档）：
#   ① 控制台旧格式     `[HH:MM:SS] [WARNING] pre-cycle audit lock held for ...`
#   ② handler 直写格式 `2026-10-13 23:13:18,123 [WARNING] pre-cycle audit lock held for ...`
#   ③ 控制台新格式     `[2026-10-27 09:35:00] [WARNING] pre-cycle audit lock held for ...`
#      【2026-10-27 O-54 修复】pl5_guard 的 StreamHandler 换成 DatedCleanFormatter 后产生。
# 只认①会在 guard 外部重启（日志改由 handler 直写）后静默退化：本次扫描取不到末条 ⇒
# 要么整段静默跳过，要么取到更早的①行、被 _anchor_tod 锚到当日 ⇒ **伪造 O-60 告警**。
# ⛔ ②① 分支**必须保留**：2026-10-27 之前的历史日志全部只有这两种格式。
DEFER_WARN = re.compile(
    r"(?:^\[(\d{2}):(\d{2}):(\d{2})\]"
    r"|^\d{4}-\d{2}-\d{2}[ T](\d{2}):(\d{2}):(\d{2})"
    r"|^\[(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\])"
    r".*pre-cycle audit lock held for"
)


def _latest_cycle_log() -> str | None:
    cands = [
        p
        for p in glob.glob(os.path.join(LOGS, "daily_cycle_run_*.log"))
        if os.path.isfile(p)
    ]
    return max(cands, key=os.path.getmtime) if cands else None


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
    """主链日志首行时间戳（遗留口径，见 `_last_launch_ts`）。"""
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for ln in fh:
            m = TS_HEAD.match(ln.strip())
            if m:
                return _resolve_day(path, *map(int, m.groups()))
    return None


def _last_launch_ts(path: str) -> tuple[datetime | None, int]:
    """本轮（文件中**最后一轮**）主链启动时刻 + banner 段数。

    [O-96 2026-10-19] 单日志文件可含多轮（白天补跑 + 夜间正式轮）。取首行会
    把本轮启动错算成更早那一轮 ⇒ defer 尾部静默被伪造成本轮的 22503s 告警。
    取**最后一个调度器 banner**；banner 缺失时退回首行口径。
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


def _source_mtimes() -> dict[str, datetime]:
    """采集常驻进程可能依赖的源码 mtime（键 = 相对仓库根的正斜杠路径）。

    [O-81] 原实现只 `glob(MONITOR + "/*.py")` ⇒ `src/` 下的真实依赖
    （如 `src/core/utils/logger.py`，keepalive 经 `prevent_sleep.py` 间接依赖）
    **永远进不了采集范围** ⇒ 改了它会被误判「新鲜」，属**假阴性**。
    现覆盖 monitor/ 与 src/ 两个目录（含子目录）。
    """
    out: dict[str, datetime] = {}
    seen: set[str] = set()
    for base in (MONITOR, SRC):
        for pat in (os.path.join(base, "*.py"), os.path.join(base, "**", "*.py")):
            for p in glob.glob(pat, recursive=True):
                ap = os.path.abspath(p)
                if ap in seen:
                    continue
                seen.add(ap)
                rel = os.path.relpath(ap, ROOT).replace("\\", "/")
                out[rel] = datetime.fromtimestamp(os.path.getmtime(ap))
    return out


def _check_deps_coverage() -> list[str]:
    """AST 静态扫描各常驻脚本的**本地** import，与 PROC_DEPS 比对，返回未覆盖项。

    [O-81 防 fail-open] PROC_DEPS 是显式白名单；若将来有人给某个常驻进程新增了
    本地依赖却忘了登记，判定会**静默漏报**（把真陈旧当成新鲜）。这里主动扫出来
    提示，保证「降噪」不以「漏报」为代价。
    """
    import ast

    gaps: list[str] = []
    for proc, deps in PROC_DEPS.items():
        path = os.path.join(MONITOR, proc)
        if not os.path.isfile(path):
            continue
        try:
            tree = ast.parse(open(path, encoding="utf-8-sig", errors="ignore").read())
        except SyntaxError:
            continue
        covered = set(deps)
        for node in ast.walk(tree):
            mod = None
            if isinstance(node, ast.Import):
                for al in node.names:
                    mod = al.name
                    if _is_local_dep(mod) and not _dep_covered(mod, covered):
                        gaps.append("%s -> %s" % (proc, mod))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level:  # 相对导入：按 monitor 包内同目录处理
                    mod = "monitor." + (mod or "")
                if _is_local_dep(mod) and not _dep_covered(mod, covered):
                    gaps.append("%s -> %s" % (proc, mod))
    return sorted(set(gaps))


def _is_local_dep(mod: str) -> bool:
    return bool(mod) and (mod == "monitor" or mod.startswith(("monitor.", "src.")))


def _dep_covered(mod: str, covered: set[str]) -> bool:
    """把模块名映射成可能的相对路径，判断是否已被 PROC_DEPS 覆盖。"""
    for prefix, base in (("monitor.", "monitor/"), ("src.", "src/")):
        if mod.startswith(prefix):
            rel = base + mod[len(prefix):].replace(".", "/") + ".py"
            pkg = base + mod[len(prefix):].replace(".", "/") + "/__init__.py"
            if rel in covered or pkg in covered:
                return True
    if mod == "monitor":
        return "monitor/__init__.py" in covered
    return False


def _selfheal_procs() -> list[tuple[str, int, datetime]]:
    """返回 [(脚本名, pid, create_time)]；排除自身 PID 与非 python 父进程。"""
    try:
        import psutil
    except Exception:
        return []
    me = os.getpid()
    found: list[tuple[str, int, datetime]] = []
    for p in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
        try:
            cl = p.info["cmdline"] or []
            if not cl or p.info["pid"] == me:
                continue
            last = cl[-1]
            if not str(last).lower().endswith(".py"):
                continue
            base = os.path.basename(str(last)).lower()
            if base not in WATCH:
                continue
            # O-54 教训：bash.exe 的 cmdline 会携带 `python -c "..."` 整段文本，
            # 只看 cmdline 末元素会自匹配；再要求「父进程是 python」或
            # 「已被托孤（parent=None，由计划任务/keepalive 拉起后父进程退出）」。
            parent = p.parent()
            pname = (parent.info["name"] or "") if parent is not None else ""
            if pname and "python" not in pname.lower():
                continue
            found.append(
                (
                    base,
                    p.info["pid"],
                    datetime.fromtimestamp(p.info["create_time"]),
                )
            )
        except Exception:
            continue
    # 同名多实例按 pid 排序，便于人工核对
    found.sort(key=lambda x: (x[0], x[1]))
    return found


def _last_defer_warning_tod() -> tuple[int, int, int] | None:
    """pl5_guard.log 中最后一条「持锁超阈」WARNING 的**时刻**（不含日期）。

    O-54：pl5_guard.log 是二进制/GBK，且时间戳两种格式混杂（带日期的
    `2026-... ,123 [WARNING]` 与仅 `[HH:MM:SS]`）。正向扫描用「最近一次见到的
    完整日期」去补全是不可靠的 —— 实测会把 10-10 的 `[23:13:57]` 误判成 10-04。
    因此本函数**只返回时刻**，日期由调用方锚定到主链启动日（见 _anchor_tod）。

    O-60 续修（2026-10-14）：两种行首格式都必须命中（见 DEFER_WARN 注释）——
    只认 `[HH:MM:SS]` 时，guard 外部重启后末条 WARNING 只在 handler 直写格式里，
    扫描会退化为「取到更早的旧行」并被锚到今天 ⇒ 伪造静默告警。

    O-54 续修（2026-10-27）：新增第三分支 ③ `[YYYY-MM-DD HH:MM:SS]`（guard 的
    StreamHandler 换成 DatedCleanFormatter 后产生）。三分支按「命中即取对应三元组」，
    ①② 的历史行为**逐字不变**。③ 当前仍走 `_anchor_tod` 锚定（保持调用方契约），
    但行内已自带日期，人眼可直接核对 —— 后续可改为直取日期。
    """
    path = os.path.join(LOGS, "pl5_guard.log")
    if not os.path.isfile(path):
        return None
    result: tuple[int, int, int] | None = None
    with open(path, "rb") as fh:
        for raw in fh:
            s = raw.decode("gbk", errors="replace").strip()
            if not s:
                continue
            m = DEFER_WARN.match(s)
            if not m:
                continue
            g = m.groups()
            if g[0] is not None:  # ① [HH:MM:SS]
                hms = g[0:3]
            elif g[3] is not None:  # ② YYYY-MM-DD HH:MM:SS
                hms = g[3:6]
            else:  # ③ [YYYY-MM-DD HH:MM:SS] -> 日期在 g[6:9]，时刻在 g[9:12]
                hms = g[9:12]
            result = (int(hms[0]), int(hms[1]), int(hms[2]))
    return result


def _anchor_tod(tod: tuple[int, int, int], anchor: datetime) -> datetime | None:
    """把 `tod`(时,分,秒) 锚定到 anchor 之前最近的同名时刻。

    guard 的 defer 必然发生在主链启动前的同一晚，所以取「不晚于 anchor 且
    距 anchor <12h」的那一次。超出 12h 视为不可靠，返回 None。
    """
    h, mi, se = tod
    cand = anchor.replace(hour=h, minute=mi, second=se, microsecond=0)
    while cand > anchor:
        cand -= timedelta(days=1)
    if (anchor - cand).total_seconds() > 12 * 3600:
        return None
    return cand


def main(argv: list[str]) -> int:
    print("[O-62] 自愈层常驻进程字节码新鲜度")
    procs = _selfheal_procs()
    mtimes = _source_mtimes()
    newest = max(mtimes.values()) if mtimes else None
    newest_name = (
        max(mtimes.items(), key=lambda kv: kv[1])[0] if mtimes else "NA"
    )

    if not procs:
        print("       ⚠️ 未检测到任何常驻自愈进程（guard/keepalive/sentinel）")
        print("       判定     : 无法判定")
        return 3
    if newest is None:
        print("       判定     : 无法判定（monitor/*.py 缺失）")
        return 3

    print("       monitor/*.py 最新修改: %s (%s)" % (newest, newest_name))
    # [O-81 防 fail-open] 显式依赖表若漏登记会静默漏报 —— 主动扫描并提示
    gaps = _check_deps_coverage()
    if gaps:
        print("       ⚠️ PROC_DEPS 覆盖缺口（请补登记）: %s" % "; ".join(gaps[:6]))
    stale: list[tuple[str, int, datetime, str]] = []
    for name, pid, born in procs:
        # [O-81] 只看该进程**真正依赖**的源码（PROC_DEPS 显式表，按实际 import
        # 闭包实测）。原实现无条件并 `pl5_proc_utils.py` ⇒ 对 keepalive 是假阳性。
        want = PROC_DEPS.get(name)
        if not want:
            # 未登记的进程（防御）：退化为「自身脚本」并显式提示，绝不静默漏判
            print("       ⚠️ %s 未在 PROC_DEPS 登记，退化为仅判自身脚本" % name)
            want = tuple(f for f in mtimes if f == name or f.endswith("/" + name))
        missing = [f for f in want if f not in mtimes]
        if missing:
            print("       ⚠️ %s 的依赖未落入采集范围: %s" % (name, ", ".join(missing)))
        deps = {f: t for f, t in mtimes.items() if f in want}
        newer = {
            f: t
            for f, t in deps.items()
            if (t - born).total_seconds() > FRESH_TOLERANCE_SEC
        }
        flag = "陈旧" if newer else "新鲜"
        print(
            "       %-20s pid=%-7d 启动 %s -> %s%s"
            % (
                name,
                pid,
                born.strftime("%Y-%m-%d %H:%M:%S"),
                flag,
                (
                    "（晚于它改动的: %s）"
                    % ", ".join(sorted(newer)[:4])
                    if newer
                    else ""
                ),
            )
        )
        if newer:
            top = max(newer.items(), key=lambda kv: kv[1])
            stale.append((name, pid, born, top[0]))

    # ── defer 尾部静默（O-60 是否真在生效的间接证据） ──
    logpath = argv[1] if len(argv) > 1 else _latest_cycle_log()
    silence = None
    if logpath and os.path.isfile(logpath):
        t_launch, nseg = _last_launch_ts(logpath)
        if nseg > 1:
            print(
                "       ⓘ 主链日志含 %d 轮；本轮启动取最后一个 banner"
                "（O-96）" % nseg
            )
        tod = _last_defer_warning_tod()
        t_warn = _anchor_tod(tod, t_launch) if (tod and t_launch) else None
        if t_launch and t_warn and t_launch >= t_warn:
            silence = (t_launch - t_warn).total_seconds()
            print(
                "       defer 尾部静默: %.0fs（末条 WARNING %s -> 主链启动 %s；"
                "复述间隔 %ds）\n"
                "       ⓘ 该值为**上界**：终点取主链启动时刻，含「锁已释放 → 内存/"
                "配额检查 → 拉起」这段非静默延迟。严格下界应取 launch 前最后一个"
                "只有 keep-alive 的静默 tick（10-11 周期实测上界 378s / 下界 310s）。"
                "阈值判据暂冻结（改阈值属门限设计，须按「理论边界 + 余量≥30%%」"
                "单独立项），勿直接引用该数作定量结论。"
                % (silence, t_warn, t_launch, DEFER_WARN_EVERY_SEC)
            )
            if silence > DEFER_WARN_EVERY_SEC:
                print(
                    "       ⚠️ 静默 > 复述间隔：O-60(5min 复述) 可能未在常驻 guard 中生效"
                )
    if stale:
        print(
            "       判定     : ❌ 陈旧 —— %s"
            % "; ".join(
                "%s(pid=%d) 早于 %s" % (n, p, f) for n, p, _b, f in stale
            )
        )
        # [O-62 2026-10-12] 旧提示「回写 pl5_proc_utils.py 触发 [GUARD-SELF]」**已过时**：
        # O-62 的 _DEP_FILES 联合指纹定义在 monitor/pl5_guard.py:73（把 pl5_guard.py
        # 自身纳入指纹），而当前 guard 跑的是 10-08 的旧字节码 —— 那段逻辑根本不在
        # 里面。即「自重载逻辑写在需要被重载的文件里」⇒ **鸡生蛋僵局**：靠自愈层
        # 自身永远修不好（实测 pl5_proc_utils.py mtime 2026-10-08 08:30:29 早于
        # guard 启动 10-08 14:18:08，从未被回写过，可佐证）。
        # 唯一破局手段 = **外部重启 guard**，属红线，须人工授权；窗口应避开
        # 22:56–23:25（审计 + 拉起）。
        # [O-81] 处置提示**按陈旧方动态生成**。原实现无条件打印「唯一破局=外部
        # 重启 guard」，而陈旧方可能是 keepalive ⇒ 会诱导运维对一个**健康且新鲜**
        # 的 guard 执行红线动作。这是本轮唯一可能造成误操作生产进程的措辞缺陷。
        guard_stale = [s for s in stale if s[0] == "pl5_guard.py"]
        if guard_stale:
            print("       处置提示 : ⛔ 自愈层已无法自愈（鸡生蛋僵局）——O-62 的联合指纹"
                  "定义在 monitor/pl5_guard.py（按 _DEP_FILES 常量对齐，勿钉行号），"
                  "旧 guard 字节码里没有它；回写 monitor/pl5_proc_utils.py 也不再是"
                  "充分条件。唯一破局=外部重启 guard（红线，须人工授权；窗口避开"
                  " 22:56–23:25）。")
        else:
            others = ", ".join("%s(pid=%d)" % (n, p) for n, p, _b, _f in stale)
            print("       处置提示 : ⚠️ 陈旧方为 %s，**不是 guard**" % others)
            print("                  ⇒ **不得据此重启 guard**（其字节码新鲜，重启属"
                  "红线且零收益）。")
            print("                  可选项：① 评估该进程是否已无实际作用、可否退役；"
                  "② 确需刷新其字节码时，须**单独**申请外部重启授权（避开 22:56–23:25）。")
        return 2
    print("       判定     : ✅ 新鲜（所有常驻进程均晚于 monitor/*.py）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
