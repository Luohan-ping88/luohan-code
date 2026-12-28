#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""数据面体检闸门（只读、永不阻塞）。

定位
----
日循环的数据面体检：只回答一个问题——
**今天要跑模型的那份历史数据，还是不是我们以为的那份？**

P1-1（2026-12-28）已接入主链：
    ``src/app/auto_scheduler_v8.py`` 的 ``task_fetch_data`` 在数据入库后，通过
    ``run_data_quality_gate_hook()`` 以**子进程 + 硬超时**触发一次本脚本，成功即
    产出 ``logs/data_quality.json`` 供 ``health_aggregator`` 的健康分量消费。
    此前本脚本「不进主链」⇒ 该文件在日循环里从未产出 ⇒ 健康快照常驻
    ``data_quality_unhealthy``（契约断裂）。

不做的事（刻意的）
------------------
* 不阻塞主链：调用方带超时；异常/超时/非 0 退出只记 warning，绝不让 cycle 失败；
* 不返回非 0 退出码（GATE_BLOCK 一夜跳一轮的代价 > 一次脏数据告警）；
* 不改任何生产数据（纯读 + 写两个产物：JSON 与 HTML）。

产物
----
* ``logs/data_quality.json``  —— 机器消费唯一接口（固定 schema，见 SCHEMA 常量）
* ``reports/daily/data_quality_<YYYY-MM-DD>.html`` —— 人看

严重度判定（写死在 :func:`decide_severity`，不靠外部配置漂移）
    bad  : 期号重复 / 每位数字越界 / 字段数不符 / 缺失率 > 1% / 行数较上轮减少
    warn : 断号数超过已知基线 / 日期回退 / 检出异常值
    ok   : 其余

用法
----
    venv/Scripts/python.exe scripts/data_quality_gate.py
    venv/Scripts/python.exe scripts/data_quality_gate.py --json-out logs/data_quality.json

作者：工程保障团队 ｜ 版本 1.0.0
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = "pl5.data_quality/1.0"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = PROJECT_ROOT / "data" / "raw" / "pl5_history.txt"
DEFAULT_JSON = PROJECT_ROOT / "logs" / "data_quality.json"
DEFAULT_HTML_DIR = PROJECT_ROOT / "reports" / "daily"

EXPECTED_COLS = 10                    # period date d1..d5 + 3 个附加数值列
DIGIT_COLS = (2, 3, 4, 5, 6)          # 第 2~6 列为五位号码
KNOWN_GAP_BASELINE = 0                # 原始开奖数据应逐期连续；>0 即有缺期（台账的 5 期断号属预测归档，不在此口径）
MISSING_RATE_BAD = 0.01               # 缺失率超过 1% 判 bad
IQR_K = 3.0                           # 附加数值列的异常值倍数（宽松，仅提示）
STALE_DAYS_WARN = 3                   # 末行日期距今超过 N 天判"数据停更"


def _parse_line(line: str) -> list[str] | None:
    """按空白切分一行；空行返回 None。"""
    parts = line.strip().split()
    return parts or None


def load_history(path: Path) -> dict[str, Any]:
    """读取历史文件并做结构解析（不抛异常给上层，问题记进 issues）。"""
    rows: list[list[str]] = []
    bad_field_rows: list[int] = []
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for lineno, line in enumerate(fh, start=1):
            parts = _parse_line(line)
            if parts is None:
                continue
            rows.append(parts)
            if len(parts) != EXPECTED_COLS:
                bad_field_rows.append(lineno)
    return {"rows": rows, "bad_field_rows": bad_field_rows}


def analyze(raw: dict[str, Any]) -> dict[str, Any]:
    """计算全部指标，返回结果字典（字段即对下游的契约）。"""
    import pandas as pd  # 局部导入：无 pandas 时由 main 兜底成 unknown

    rows = raw["rows"]
    cols = ["period", "stat_date", "d1", "d2", "d3", "d4", "d5", "n1", "n2", "n3"]
    width = max((len(r) for r in rows), default=EXPECTED_COLS)
    padded = [r + [None] * (width - len(r)) for r in rows]
    df = pd.DataFrame(padded, columns=cols[:width] if width <= len(cols)
                      else cols + [f"extra{i}" for i in range(width - len(cols))])

    total_cells = int(df.shape[0] * df.shape[1])
    missing_cells = int(df.isna().sum().sum())
    missing_rate = (missing_cells / total_cells) if total_cells else 0.0

    periods = df["period"].dropna().astype(str)
    dup_periods = int(periods.duplicated().sum())

    # 断号：期号 = 4 位年份 + 3 位流水，只在同一年内比较（跨年必然跳号，不是断号）
    gaps: list[str] = []
    try:
        by_year: dict[str, list[int]] = {}
        for text in periods:
            if text.isdigit() and len(text) >= 5:
                by_year.setdefault(text[:4], []).append(int(text[4:]))
        for year, issues in sorted(by_year.items()):
            ordered = sorted(set(issues))
            for prev_issue, next_issue in zip(ordered, ordered[1:]):
                for missed in range(prev_issue + 1, next_issue):
                    gaps.append(f"{year}{missed:03d}")
    except (TypeError, ValueError):
        gaps = []

    # 数字合法性：每位必须 0-9
    digit_violations = 0
    for idx in DIGIT_COLS:
        if idx >= df.shape[1]:
            continue
        series = df.iloc[:, idx].dropna()
        for value in series:
            try:
                if not (0 <= int(value) <= 9):
                    digit_violations += 1
            except (TypeError, ValueError):
                digit_violations += 1

    # 日期单调性
    date_regressions = 0
    try:
        dates = pd.to_datetime(df["stat_date"], errors="coerce")
        valid = dates.dropna()
        date_regressions = int((valid.diff() < pd.Timedelta(0)).sum())
    except Exception:
        date_regressions = 0

    # 附加数值列异常值（IQR，仅提示）
    outlier_rows = 0
    numeric_cols = [c for c in df.columns if c not in ("period", "stat_date")]
    for col in numeric_cols:
        series = pd.to_numeric(df[col], errors="coerce").dropna()
        if series.empty:
            continue
        q1, q3 = series.quantile(0.25), series.quantile(0.75)
        iqr = q3 - q1
        if iqr <= 0:
            continue
        low, high = q1 - IQR_K * iqr, q3 + IQR_K * iqr
        outlier_rows += int(((series < low) | (series > high)).sum())

    # 数据新鲜度：末行日期距今 > STALE_DAYS_WARN 天 ⇒ 数据管道可能已停更
    last_date = None
    stale_days = None
    try:
        last_ts = pd.to_datetime(df["stat_date"], errors="coerce").dropna().max()
        if last_ts is not None:
            last_date = last_ts.strftime("%Y-%m-%d")
            stale_days = int((pd.Timestamp(datetime.now().date()) - last_ts.normalize()).days)
    except Exception:
        pass

    return {
        "rows": int(df.shape[0]),
        "cols": int(df.shape[1]),
        "missing_cells": missing_cells,
        "missing_rate": round(missing_rate, 6),
        "dup_periods": dup_periods,
        "gaps": len(gaps),
        "gap_periods": gaps[:20],
        "digit_violations": digit_violations,
        "date_regressions": date_regressions,
        "outlier_rows": outlier_rows,
        "bad_field_rows": len(raw["bad_field_rows"]),
        "first_period": periods.iloc[0] if len(periods) else None,
        "last_period": periods.iloc[-1] if len(periods) else None,
        "last_date": last_date,
        "stale_days": stale_days,
    }


def decide_severity(stats: dict[str, Any], prev_rows: int | None) -> tuple[str, list[str]]:
    """按固定阈值判定严重度，返回 (severity, reasons)。"""
    reasons: list[str] = []
    bad = []
    if stats["dup_periods"] > 0:
        bad.append(f"期号重复 {stats['dup_periods']} 条")
    if stats["digit_violations"] > 0:
        bad.append(f"数字越界 {stats['digit_violations']} 处")
    if stats["bad_field_rows"] > 0:
        bad.append(f"字段数异常 {stats['bad_field_rows']} 行")
    if stats["missing_rate"] > MISSING_RATE_BAD:
        bad.append(f"缺失率 {stats['missing_rate']:.2%} > {MISSING_RATE_BAD:.0%}")
    if prev_rows is not None and stats["rows"] < prev_rows:
        bad.append(f"行数减少 {prev_rows} → {stats['rows']}")

    warn = []
    if stats["gaps"] > KNOWN_GAP_BASELINE:
        warn.append(f"断号 {stats['gaps']} 期 > 基线 {KNOWN_GAP_BASELINE}")
    if stats["date_regressions"] > 0:
        warn.append(f"日期回退 {stats['date_regressions']} 处")
    if stats["missing_cells"] > 0:
        warn.append(f"存在缺失单元格 {stats['missing_cells']} 个")
    if stats.get("stale_days") is not None and stats["stale_days"] > STALE_DAYS_WARN:
        warn.append(f"数据已 {stats['stale_days']} 天未更新（阈值 {STALE_DAYS_WARN} 天）")
    # 附注：outlier_rows 只做观测，**不参与 severity**——附加数值列本身波动大，
    # 用它告警会天天 warn，最终没人看（告警疲劳）。

    if bad:
        return "bad", bad + warn
    if warn:
        return "warn", warn
    return "ok", reasons


def render_html(payload: dict[str, Any]) -> str:
    """把结果渲染成一页可读的 HTML（无外部依赖）。"""
    sev = payload.get("severity", "unknown")
    color = {"ok": "#0f7b3f", "warn": "#a15c00", "bad": "#a41f1f"}.get(sev, "#6b7785")
    rows = [
        ("数据源", payload.get("source")),
        ("生成时间", payload.get("generated_at")),
        ("末行期号", payload.get("last_period")),
        ("末行日期 / 距今天数", f"{payload.get('last_date')} / {payload.get('stale_days')}"),
        ("行数 / 列数", f"{payload.get('rows')} / {payload.get('cols')}"),
        ("缺失率", f"{(payload.get('missing_rate') or 0):.4%}"),
        ("期号重复", payload.get("dup_periods")),
        ("断号期数", f"{payload.get('gaps')}（基线 {KNOWN_GAP_BASELINE}）"),
        ("数字越界", payload.get("digit_violations")),
        ("字段数异常行", payload.get("bad_field_rows")),
        ("日期回退", payload.get("date_regressions")),
        ("异常值（提示）", payload.get("outlier_rows")),
        ("耗时", f"{payload.get('elapsed_sec')}s"),
    ]
    tr = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
    reasons = payload.get("reasons") or []
    reason_html = ("<ul>" + "".join(f"<li>{r}</li>" for r in reasons) + "</ul>") if reasons else "<p>无异常项</p>"
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>数据面体检 · {payload.get('last_period')}</title>
<style>
body{{font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#1f2933;
background:#f7f9fb;margin:0;padding:28px}}
h1{{font-size:19px;margin:0 0 4px}}
.sev{{display:inline-block;padding:2px 10px;border-radius:10px;color:#fff;background:{color};font-size:13px}}
table{{border-collapse:collapse;background:#fff;margin-top:16px;min-width:420px}}
th,td{{border:1px solid #e3e8ee;padding:6px 12px;text-align:left;font-size:13px}}
th{{background:#eef2f8;width:150px}}
.note{{color:#6b7785;font-size:12px;margin-top:14px}}
</style></head><body>
<h1>数据面体检 · 末行期号 {payload.get('last_period')}</h1>
<p>严重度：<span class="sev">{sev.upper()}</span></p>
<table>{tr}</table>
<h3 style="font-size:15px;margin-top:22px">判定依据</h3>
{reason_html}
<p class="note">本报告由 scripts/data_quality_gate.py 自动生成，只读、不阻塞主链；
严重度 bad 时应在启动前人工复核，warn 记录即可。</p>
</body></html>"""


def _prev_rows(json_path: Path) -> int | None:
    """读上一轮的行数，用于发现"数据变少"（最危险的一类静默故障）。"""
    try:
        prev = json.loads(json_path.read_text(encoding="utf-8"))
        value = prev.get("rows")
        return int(value) if value is not None else None
    except Exception:
        return None


def _atomic_write(path: Path, text: str) -> None:
    """原子写：先写**进程唯一**的 .tmp 再 replace。

    ⛔ tmp 名必须带 pid：本脚本会被 schtasks(06:25) 与复检 automation 同时触发，
    共用同一个 .tmp 会互相覆盖（Windows 上 replace 期间另一进程写入会抛
    PermissionError 或写出半截内容）。唯一名 + 原子 replace ⇒ 读者只会看到完整文件。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        # Windows 上并发 os.replace 同一目标可能抛 PermissionError（共享冲突）：
        # 重试几次即可（各写各的 tmp，最终内容必为完整 JSON）。
        last_exc: OSError | None = None
        for attempt in range(4):
            try:
                tmp.replace(path)
                last_exc = None
                break
            except OSError as exc:
                last_exc = exc
                time.sleep(0.05 * (attempt + 1))
        if last_exc is not None:
            raise last_exc
    finally:
        if tmp.exists():          # replace 成功后 tmp 已不存在；失败时清理残留
            try:
                tmp.unlink()
            except OSError:
                pass


def run(source: Path = DEFAULT_SOURCE, json_out: Path = DEFAULT_JSON,
        html_dir: Path = DEFAULT_HTML_DIR) -> dict[str, Any]:
    """执行体检并落盘；任何异常都收敛成 severity=unknown，绝不抛出。"""
    started = time.perf_counter()
    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": str(source),
    }
    try:
        if not source.exists():
            raise FileNotFoundError(f"数据源不存在: {source}")
        raw = load_history(source)
        stats = analyze(raw)
        prev = _prev_rows(json_out) if json_out.exists() else None
        severity, reasons = decide_severity(stats, prev)
        payload.update(stats)
        payload.update({"severity": severity, "reasons": reasons, "prev_rows": prev})
    except Exception as exc:  # 永不抛出：体检自身失败不能拖垮调用方
        payload.update({
            "severity": "unknown",
            "reasons": [f"体检执行失败: {type(exc).__name__}: {exc}"],
            "error": f"{type(exc).__name__}: {exc}",
        })
    payload["elapsed_sec"] = round(time.perf_counter() - started, 3)

    try:
        _atomic_write(json_out, json.dumps(payload, ensure_ascii=False, indent=2))
    except Exception:
        pass
    try:
        day = datetime.now().strftime("%Y-%m-%d")
        _atomic_write(html_dir / f"data_quality_{day}.html", render_html(payload))
    except Exception:
        pass
    return payload


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：**恒返回 0**（调用方据此判定"体检已执行"而非"数据合格"）。"""
    parser = argparse.ArgumentParser(description="PL5 数据面体检（只读、永不阻塞）")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE), help="历史数据文件")
    parser.add_argument("--json-out", default=str(DEFAULT_JSON), help="机器可读结果")
    parser.add_argument("--html-dir", default=str(DEFAULT_HTML_DIR), help="HTML 输出目录")
    parser.add_argument("--print", action="store_true", help="把结果打印到 stdout")
    args = parser.parse_args(argv)

    payload = run(Path(args.source), Path(args.json_out), Path(args.html_dir))
    if args.print:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
