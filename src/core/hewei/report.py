"""和尾链产物落盘与邮件报告段（SPEC §9.1 / §10 / 附录 C）。

产物一律写入 ``results/hewei_chain/``（观测产物目录，不进 models/、不改预测数值）：
- ``latest.json``：当期精简摘要（邮件与外部消费的唯一入口）
- ``<run_id>_report.json``：完整报告（极值 + 回测指标 + 裁决）
- ``<run_id>_chains.jsonl``：全量链生命周期日志
- ``<run_id>_extremes.json`` / ``<run_id>_backtest.json`` / ``<run_id>_control.json``
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.core.utils.atomic_io import atomic_write_json, atomic_write_text

OUTPUT_SUBDIR = "hewei_chain"
LATEST_NAME = "latest.json"


def output_dir(root: Path) -> Path:
    return Path(root) / OUTPUT_SUBDIR


def write_artifacts(report: dict[str, Any], *, root: Path, write_latest: bool = True) -> dict[str, str]:
    """落盘全部产物，返回 {逻辑名: 绝对路径}。

    ``write_latest=False`` 用于并列诊断跑（例如按位置派生的修正映射），
    保证不覆盖现行 ``latest.json``（日循环与邮件读取的入口）。
    """
    target = output_dir(root)
    target.mkdir(parents=True, exist_ok=True)
    run_id = report["run_id"]

    paths: dict[str, str] = {}
    chains = list(report.get("chains_log") or [])
    chains_path = target / f"{run_id}_chains.jsonl"
    body = "\n".join(json.dumps(item, ensure_ascii=False) for item in chains)
    atomic_write_text(chains_path, body + ("\n" if body else ""))
    paths["chains"] = str(chains_path)

    for name, payload in (
        ("extremes", report.get("extremes")),
        ("backtest", report.get("backtest")),
        ("control", report.get("control")),
    ):
        path = target / f"{run_id}_{name}.json"
        atomic_write_json(path, payload)
        paths[name] = str(path)

    records = (report.get("backtest") or {}).get("records") or []
    payload = {k: v for k, v in report.items() if k != "chains_log"}
    payload["backtest"] = {
        k: v for k, v in (report.get("backtest") or {}).items() if k != "records"
    }
    payload["chains_written"] = len(chains)
    payload["records_written"] = len(records)
    report_path = target / f"{run_id}_report.json"
    atomic_write_json(report_path, payload)
    paths["report"] = str(report_path)

    latest_path = target / LATEST_NAME
    if write_latest:
        atomic_write_json(latest_path, build_latest(payload))
        paths["latest"] = str(latest_path)
    return paths


def build_latest(report: dict[str, Any]) -> dict[str, Any]:
    """精简摘要：只保留邮件/外部消费需要读的字段。"""
    backtest = report.get("backtest") or {}
    metrics = backtest.get("metrics") or {}
    control = report.get("control") or {}
    extremes = report.get("extremes") or {}
    used = (report.get("verdict") or {}).get("conditions", [{}])
    used_varieties = []
    for cond in used:
        if cond.get("id") == 3:
            used_varieties = cond.get("used_varieties") or []
    return {
        "generated_at": report.get("generated_at"),
        "run_id": report.get("run_id"),
        "spec_version": report.get("spec_version"),
        "status": report.get("status"),
        "mode": report.get("mode"),
        "enabled": report.get("enabled"),
        "params_frozen": report.get("params_frozen"),
        "frozen_signature": report.get("frozen_signature"),
        "data": report.get("data"),
        "split_issue": report.get("split_issue"),
        "conclusion": (report.get("verdict") or {}).get("conclusion"),
        "conditions": (report.get("verdict") or {}).get("conditions"),
        "reasons": (report.get("verdict") or {}).get("reasons"),
        "metrics": {
            "n_periods": metrics.get("n_periods"),
            "mean_excluded_per_position": metrics.get("mean_excluded_per_position"),
            "wrong_exclusion_rate": metrics.get("wrong_exclusion_rate"),
            "excluded_total": metrics.get("excluded_total"),
            "hit_total": metrics.get("hit_total"),
        },
        "control": {
            "trials": control.get("trials"),
            "rate_mean": control.get("rate_mean"),
            "rate_sd": control.get("rate_sd"),
        },
        "extremes_summary": {
            "n_varieties": len(extremes),
            "n_reliable": sum(1 for v in extremes.values() if v.get("reliable")),
            "used": used_varieties,
        },
        "chains": report.get("chain_summary"),
        "resonance": report.get("resonance_summary"),
        "note": "辅助信号：只做研究留痕与对照回测，不改变主预测概率，不构成投注建议。",
    }


def build_email_section(latest: dict[str, Any]) -> str:
    """邮件报告段落（纯文本，HTML 侧由调用方转义）。"""
    if not latest:
        return ""
    lines: list[str] = []
    status = latest.get("status")
    conclusion = latest.get("conclusion") or "未运行"
    lines.append(f"  状态: {status}｜参数冻结: {latest.get('params_frozen')}")
    lines.append(f"  裁决: {conclusion}")

    metrics = latest.get("metrics") or {}
    power = metrics.get("mean_excluded_per_position")
    if power is not None:
        lines.append(f"  排除力度: {float(power):.3f} 个/位置（目标 ≥ 2）")
    rate = metrics.get("wrong_exclusion_rate")
    control = latest.get("control") or {}
    if rate is not None:
        cmean = control.get("rate_mean")
        extra = "" if cmean is None else f"，随机对照 {float(cmean):.4f}"
        lines.append(f"  剔错率: {float(rate):.4f}{extra}")

    reasons = latest.get("reasons") or []
    for reason in reasons:
        lines.append(f"  ▶ {reason}")

    ext = latest.get("extremes_summary") or {}
    if ext:
        lines.append(
            f"  极值: 可用 {ext.get('n_reliable', 0)}/{ext.get('n_varieties', 0)} 个形态分层"
        )
        if ext.get("used"):
            lines.append(f"  参与判定的极值: {', '.join(ext['used'])}")

    chains = latest.get("chains") or {}
    if chains:
        lines.append(
            f"  链: 活跃 {chains.get('active', 0)} / 死链 {chains.get('dead', 0)}"
            f"（验证段新增死链 {chains.get('dead_validation', 0)}）"
        )
    resonance = latest.get("resonance_summary") or {}
    top = resonance.get("top") or []
    if top:
        lines.append("  共振 Top: " + ", ".join(f"和尾{k}×{v}" for k, v in top))

    data = latest.get("data") or {}
    if data:
        lines.append(
            f"  数据: {data.get('n_periods')} 期（{data.get('first_issue')}–{data.get('last_issue')}）"
            f"，切分点 {latest.get('split_issue')}，异常期 {data.get('n_anomalies')}"
        )
    lines.append("  说明: 辅助信号，只做研究留痕；不改主预测概率，不构成投注建议。")
    return "\n".join(lines)


def read_latest(root: Path) -> dict[str, Any] | None:
    """读取最新摘要（缺失/损坏返回 None，调用方 fail-open）。"""
    path = output_dir(root) / LATEST_NAME
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
