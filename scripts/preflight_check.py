#!/usr/bin/env python
"""PL5 日循环启动前生产体检（只读，不写业务数据）。

用法:  venv/Scripts/python.exe scripts/preflight_check.py
退出码: 0 = 全绿 / 1 = 存在 FAIL 项
"""

from __future__ import annotations

import importlib
import json
import os
import py_compile
import shutil
import sys
import tempfile
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, str, str]] = []  # (level, name, detail)


def ok(name: str, detail: str = "") -> None:
    RESULTS.append(("PASS", name, detail))


def warn(name: str, detail: str = "") -> None:
    RESULTS.append(("WARN", name, detail))


def fail(name: str, detail: str = "") -> None:
    RESULTS.append(("FAIL", name, detail))


# ---------------------------------------------------------------- 1. 解释器
def check_interpreter() -> None:
    exe = Path(sys.executable)
    ver = "%d.%d.%d" % sys.version_info[:3]
    inside_venv = "venv" in str(exe).lower()
    if not inside_venv:
        warn("解释器", f"未使用项目 venv: {exe}")
    if exe.name.lower() == "py.exe":
        fail("解释器", "venv python 指向 py.exe，会派生子进程导致双开")
    else:
        ok("解释器", f"{exe.name} {ver} @ {exe}")


# ---------------------------------------------------------------- 2. 依赖
CORE_DEPS = [
    "pandas",
    "numpy",
    "sklearn",
    "lightgbm",
    "hmmlearn",
    "scipy",
    "statsmodels",
    "requests",
    "joblib",
    "yaml",
    "psutil",
]


def check_deps() -> None:
    missing = []
    vers = []
    for m in CORE_DEPS:
        try:
            mod = importlib.import_module(m)
            vers.append(f"{m}={getattr(mod, '__version__', 'n/a')}")
        except Exception as exc:
            missing.append(f"{m}({exc.__class__.__name__})")
    if missing:
        fail("核心依赖", "缺失: " + ", ".join(missing))
    else:
        ok("核心依赖", f"{len(CORE_DEPS)} 项全部可导入")
    try:
        importlib.import_module("xgboost")
        vers.append("xgboost=OK")
    except Exception:
        vers.append("xgboost=未装(可选,LightGBM 优先)")
    RESULTS.append(("INFO", "依赖版本", " | ".join(vers)))


# ---------------------------------------------------------------- 3. 业务模块
KEY_MODULES = [
    "src/app/auto_scheduler_v8.py",
    "src/app/analyze_and_send.py",
    "src/core/data/collector.py",
    "src/core/features/engineer.py",
    "src/core/features/experiments_state.py",
    "src/core/features/decorrelate.py",
    "src/core/training/hyperparam_tuner.py",
    "src/core/evaluation/walkforward_evaluator.py",
    "src/core/knowledge_graph.py",
    "src/research/logic_registry.py",
    "src/research/experiment_runner.py",
    "src/research/research_ledger.py",
    "src/research/feature_combinator.py",
    "src/research/production_logics.py",
    "src/research/legacy_yield_audit.py",
    "monitor/pl5_proc_utils.py",
    "monitor/cycle_sentinel.py",
    "monitor/pl5_guard.py",
    "pl5_launcher.py",
    "pl5_daily.py",
]


def check_compile() -> None:
    bad = []
    # Windows 上不能用 os.devnull 当 cfile（py_compile 内部 replace 会抛 FileExistsError），
    # 改为编译到临时目录，结束后整体删除。
    tmpdir = tempfile.mkdtemp(prefix="pl5_preflight_")
    try:
        for idx, rel in enumerate(KEY_MODULES):
            p = ROOT / rel
            if not p.exists():
                bad.append(f"{rel}(缺失)")
                continue
            try:
                py_compile.compile(str(p), doraise=True, cfile=os.path.join(tmpdir, f"m{idx}.pyc"))
            except Exception as exc:
                bad.append(f"{rel}: {exc.__class__.__name__}: {exc}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if bad:
        fail("关键模块语法", "; ".join(bad))
    else:
        ok("关键模块语法", f"{len(KEY_MODULES)} 个文件 py_compile 全过")


def check_imports() -> None:
    mods = [
        "src.app.auto_scheduler_v8",
        "src.core.features.engineer",
        "src.core.features.experiments_state",
        "src.core.knowledge_graph",
        "src.research.logic_registry",
        "src.research.experiment_runner",
        "monitor.pl5_proc_utils",
    ]
    bad = []
    for m in mods:
        try:
            importlib.import_module(m)
        except Exception as exc:
            bad.append(f"{m}: {exc.__class__.__name__}: {exc}")
    if bad:
        fail("模块导入", " || ".join(bad))
    else:
        ok("模块导入", f"{len(mods)} 个核心模块导入成功")


# ---------------------------------------------------------------- 4. 配置
def check_config() -> None:
    cfg_path = ROOT / "config" / "scheduler_config_v8.json"
    if not cfg_path.exists():
        fail("调度配置", "config/scheduler_config_v8.json 缺失")
        return
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception as exc:
        fail("调度配置", f"JSON 解析失败: {exc}")
        return
    fe = cfg.get("feature_experiments", {})
    rs = cfg.get("research_sweep", {})
    ok(
        "调度配置",
        "decorrelate=%s cyclic=%s research_sweep=%s"
        % (fe.get("decorrelate_enabled"), fe.get("cyclic_enabled"), rs.get("enabled")),
    )
    # 其余 config/*.json 合法性
    bad = []
    for p in (ROOT / "config").glob("*.json"):
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            bad.append(f"{p.name}: {exc.__class__.__name__}")
    if bad:
        fail("config JSON 合法性", "; ".join(bad))
    else:
        ok("config JSON 合法性", "全部可解析")


# ---------------------------------------------------------------- 5. 数据
def _last_period_local() -> str | None:
    f = ROOT / "data" / "raw" / "pl5_history.txt"
    if not f.exists():
        return None
    lines = [ln for ln in f.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
    if not lines:
        return None
    return lines[-1].split()[0]


def check_data() -> None:
    local = _last_period_local()
    if local is None:
        fail("本地数据", "data/raw/pl5_history.txt 缺失或为空")
    else:
        ok("本地数据", f"末期号 {local}")

    # 数据源探测：429/5xx 属瞬时限流，必须带指数退避重试（与 collector 的容错语义一致）
    import time

    import requests

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    last_err = ""
    for attempt in range(1, 5):
        try:
            r = requests.get("https://data.17500.cn/pl5_asc.txt", timeout=30, headers=headers)
            if r.status_code in (429, 500, 502, 503, 504):
                last_err = f"HTTP {r.status_code}"
                time.sleep(3 * attempt)
                continue
            r.raise_for_status()
            rows = [ln for ln in r.text.splitlines() if ln.strip()]
            remote = rows[-1].split()[0]
            ok(
                "数据源连通",
                f"HTTP {r.status_code} (第 {attempt} 次尝试), 远端末期号 {remote}, 共 {len(rows)} 期",
            )
            if local and remote != local:
                warn("数据同步", f"本地 {local} < 远端 {remote}，data_fetch 将补齐（正常）")
            # 【跨年重置 2026-12-31】2026351 的下一期是 2027001（不是 2026352）；
            # 远端行含日期时走开奖日历推算，异常回退 +1（仅 INFO 展示）。
            _next_period = str(int(remote) + 1)
            try:
                _parts = rows[-1].split()
                if len(_parts) >= 2 and _parts[0].strip() == remote:
                    from src.core.adaptive.period_calendar import compute_next_period

                    _next_period = str(compute_next_period(int(remote), _parts[1].strip()))
            except Exception:
                pass
            RESULTS.append(("INFO", "本轮目标期", _next_period))
            return
        except Exception as exc:
            last_err = f"{exc.__class__.__name__}: {exc}"
            time.sleep(3 * attempt)
    warn("数据源连通", f"4 次重试均未成功（{last_err}）；瞬时限流，data_fetch 内置退避重试将接管")


# ---------------------------------------------------------------- 6. 运行环境
def check_env() -> None:
    try:
        import psutil

        vm = psutil.virtual_memory()
        free_mb = vm.available / 1024 / 1024
        line = f"总 {vm.total/1024/1024:.0f}MB / 可用 {free_mb:.0f}MB"
        if free_mb < 900:
            fail("内存", line + " —— 低于 900MB 安全线")
        elif free_mb < 1500:
            warn("内存", line + " —— 偏紧")
        else:
            ok("内存", line)
    except Exception as exc:
        warn("内存", str(exc))

    for drive, floor in (("F:\\", 5), ("C:\\", 3)):
        try:
            usage = shutil.disk_usage(drive)
            free_gb = usage.free / 1024**3
            line = f"{drive} 可用 {free_gb:.1f}GB"
            if free_gb < floor:
                fail("磁盘", line)
            elif free_gb < floor * 3:
                warn("磁盘", line)
            else:
                ok("磁盘", line)
        except Exception as exc:
            warn("磁盘", f"{drive} {exc}")

    # 写权限
    for rel in ("logs", "data/processed", "models", "data/archive"):
        d = ROOT / rel
        d.mkdir(parents=True, exist_ok=True)
        try:
            fd, tmp = tempfile.mkstemp(dir=str(d))
            os.close(fd)
            os.unlink(tmp)
        except Exception as exc:
            fail("目录可写", f"{rel}: {exc}")
            break
    else:
        ok("目录可写", "logs / data/processed / models / data/archive")


# ---------------------------------------------------------------- 7. 自愈体系
def check_selfheal() -> None:
    try:
        from monitor.pl5_proc_utils import current_cycle_start

        cs = current_cycle_start(datetime.now())
        ok("周期窗口函数", f"current_cycle_start = {cs:%Y-%m-%d %H:%M}")
    except Exception as exc:
        fail("周期窗口函数", f"{exc.__class__.__name__}: {exc}")

    st = ROOT / "logs" / "scheduler_v8_status.json"
    if st.exists():
        try:
            s = json.loads(st.read_text(encoding="utf-8"))
            ok(
                "上轮状态",
                "last_successful_run=%s success=%s %s/%s"
                % (
                    s.get("last_successful_run"),
                    s.get("last_run_success"),
                    s.get("last_run_success_count"),
                    s.get("last_run_total"),
                ),
            )
        except Exception as exc:
            warn("上轮状态", str(exc))
    else:
        warn("上轮状态", "scheduler_v8_status.json 不存在（首轮）")


# ---------------------------------------------------------------- main
def main() -> int:
    for fn in (
        check_interpreter,
        check_deps,
        check_compile,
        check_imports,
        check_config,
        check_data,
        check_env,
        check_selfheal,
    ):
        try:
            fn()
        except Exception:
            fail(fn.__name__, traceback.format_exc(limit=3))

    print("=" * 78)
    print("PL5 日循环启动前体检  " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 78)
    icon = {"PASS": "[OK  ]", "WARN": "[WARN]", "FAIL": "[FAIL]", "INFO": "[INFO]"}
    for level, name, detail in RESULTS:
        print(f"{icon[level]} {name:<16} {detail}")
    n_fail = sum(1 for r in RESULTS if r[0] == "FAIL")
    n_warn = sum(1 for r in RESULTS if r[0] == "WARN")
    print("-" * 78)
    print(
        f"结论: FAIL={n_fail}  WARN={n_warn}  "
        + ("可以启动日循环" if n_fail == 0 else "禁止启动，先修复")
    )
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
