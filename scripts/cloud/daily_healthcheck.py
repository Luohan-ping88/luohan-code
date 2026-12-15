"""云端日循环健康检查（方案 A 巡检 / 方案 B 兜底）。

判定逻辑全部在 ``scripts/cloud/policy.py``（纯函数、可单测），本脚本只负责读盘、
输出 JSON 与可选告警。仅用标准库，GitHub Actions 托管运行器无需安装依赖即可跑。

退出码：0=健康；1=异常（无记录/未收尾/断档/退出码非 0）；2=检查自身出错。

用法：
    python scripts/cloud/daily_healthcheck.py
    python scripts/cloud/daily_healthcheck.py --alert --max-age-hours 26
    python scripts/cloud/daily_healthcheck.py --now 2026-12-15T09:00:00+08:00
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.cloud import alert as alert_mod  # noqa: E402
from scripts.cloud import heartbeat as heartbeat_mod  # noqa: E402
from scripts.cloud import policy  # noqa: E402

_REASON_TEXT = {
    "ok": "最近一轮正常完成",
    "no_history": "没有任何日循环记录",
    "no_finish": "最近一轮只有 start、没有 finish（可能被杀/仍在跑）",
    "stale": "最近一轮完成时间已超过阈值（断档）",
    "failed": "最近一轮退出码非 0（有失败任务或异常）",
    "cloud_not_enabled": "云端方案尚未启用（心跳 enabled=false），不告警",
}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _status_summary(path: Path) -> dict:
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"available": False}
    if not isinstance(status, dict):
        return {"available": False}
    return {
        "available": True,
        "last_run": status.get("last_run"),
        "last_successful_run": status.get("last_successful_run"),
        "last_run_success": status.get("last_run_success"),
        "success_count": status.get("last_run_success_count"),
        "total": status.get("last_run_total"),
        "failed_tasks": status.get("last_failed_tasks", []),
        "timeout_tasks": status.get("last_timeout_tasks", []),
    }


def build_report(
    root: Path,
    history_path: Path,
    status_path: Path,
    now: datetime | None,
    max_age_hours: float,
    heartbeat_path: Path | None = None,
) -> dict:
    """组装报告（纯读盘，便于单测）。

    优先读心跳（方案 A 回写到 data/archive/ 的小 JSON），因为 CI 检出后没有 logs/；
    心跳缺失时回退读本地历史文件（方案 A 自己巡检用）。
    """
    heartbeat = heartbeat_mod.load_heartbeat(heartbeat_path) if heartbeat_path else None
    if heartbeat is not None:
        records = policy.heartbeat_records(heartbeat)
        source = "heartbeat"
    else:
        records = policy.parse_history(_read_text(history_path))
        source = "history"

    verdict = policy.evaluate_last_run(records, now=now, max_age_hours=max_age_hours)
    if isinstance(heartbeat, dict) and heartbeat.get("enabled") is False:
        # 仓库内预置的初始心跳：云端主执行尚未启用，不构成故障，也不得告警。
        verdict.update({"ok": True, "reason": "cloud_not_enabled", "age_hours": None})
    verdict["source"] = source
    verdict["heartbeat_path"] = str(heartbeat_path) if heartbeat_path else None
    verdict["heartbeat_updated_at"] = (
        heartbeat.get("updated_at") if isinstance(heartbeat, dict) else None
    )
    verdict["history_path"] = str(history_path)
    verdict["history_exists"] = history_path.exists()
    verdict["history_records"] = len(records)
    verdict["status"] = _status_summary(status_path)
    verdict["checked_at"] = (policy.to_local(now) or datetime.now(policy.LOCAL_TZ)).isoformat()
    verdict["reason_text"] = _REASON_TEXT.get(verdict["reason"], verdict["reason"])
    if source == "heartbeat" and heartbeat.get("host"):
        verdict["host"] = heartbeat.get("host")
    return verdict


def _alert_body(report: dict, note: str = "") -> tuple[str, str]:
    lines = [
        "PL5 云端日循环巡检发现异常。",
        f"判定: {report.get('reason')} —— {report.get('reason_text')}",
    ]
    if note:
        lines.append(f"阶段明细: {note}")
    lines += [
        f"检查时间: {report.get('checked_at')}",
        f"最近开始: {report.get('last_started_at')}",
        f"最近完成: {report.get('last_finished_at')}",
        f"距上次完成(小时): {report.get('age_hours')}",
        f"退出码: {report.get('exit_code')}",
        f"错误: {report.get('error')}",
        f"历史文件: {report.get('history_path')}（存在={report.get('history_exists')}，"
        f"记录数={report.get('history_records')}）",
    ]
    status = report.get("status") or {}
    if status.get("available"):
        lines += [
            f"状态文件 last_run: {status.get('last_run')}",
            f"状态文件 last_run_success: {status.get('last_run_success')}",
            f"失败任务: {status.get('failed_tasks')}",
            f"超时任务: {status.get('timeout_tasks')}",
        ]
    text = "\n".join(lines)
    html = (
        "<div style=\"font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;"
        "font-size:13px;line-height:1.8\">"
        "<h3 style=\"color:#C62828;margin:0 0 8px\">PL5 云端日循环异常</h3>"
        + "".join(f"<div>{ln}</div>" for ln in lines)
        + "</div>"
    )
    return text, html


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 云端日循环健康检查")
    parser.add_argument("--repo", default=str(_ROOT), help="仓库根目录")
    parser.add_argument("--history", default="", help="历史 JSONL 路径（默认 logs/...）")
    parser.add_argument("--status", default="", help="调度器状态 JSON 路径（默认 logs/...）")
    parser.add_argument(
        "--heartbeat",
        default="",
        help="心跳文件路径（默认 data/archive/cloud_cycle_heartbeat.json）",
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=policy.DEFAULT_MAX_AGE_HOURS,
        help="最近一轮完成时间的最大允许小时数",
    )
    parser.add_argument("--alert", action="store_true", help="异常时发送告警邮件")
    parser.add_argument(
        "--note", default="", help="补充到告警正文的阶段明细（如各阶段退出码）"
    )
    parser.add_argument("--now", default="", help="覆盖当前时间（ISO8601，便于复现）")
    args = parser.parse_args(argv)

    root = Path(args.repo).resolve()
    history_path = (
        Path(args.history) if args.history else root / "logs" / "cloud_daily_cycle_history.jsonl"
    )
    status_path = Path(args.status) if args.status else root / "logs" / "scheduler_v8_status.json"
    heartbeat_path = (
        Path(args.heartbeat)
        if args.heartbeat
        else root / "data" / "archive" / "cloud_cycle_heartbeat.json"
    )

    try:
        now = policy.parse_ts(args.now) if args.now else None
        if args.now and now is None:
            print(json.dumps({"error": f"无法解析 --now: {args.now}"}, ensure_ascii=False))
            return 2
        report = build_report(
            root, history_path, status_path, now, args.max_age_hours, heartbeat_path
        )
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 2

    if not report["ok"] and args.alert:
        body_text, body_html = _alert_body(report, note=args.note)
        subject = f"[PL5] 云端日循环异常: {report['reason']}"
        report["alert_sent"] = alert_mod.send_alert(
            subject, body_text, body_html, root=root
        )

    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
