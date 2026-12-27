"""覆盖率棘轮门禁（只升不降）。

背景：CI 原先用 ``--cov-fail-under=80`` 绝对阈值。2026-12-01 全量实测（commit 022b743，
3570 passed）总覆盖率 45.15%，80% 是长期目标而非当前可达基线。直接保留 80 会让 CI 永久红；
直接删除门禁又会放任覆盖率继续退化。因此改为棘轮：

- 覆盖率 **低于基线** → FAIL（回退必须补测试，或显式 ``--snapshot`` 并说明原因）；
- 覆盖率 **高于基线** → PASS 并提示 ``--snapshot``，把基线棘轮到新值（只升不降）；
- 80% 目标保留在基线文件 ``target_percent`` 字段中，供后续迭代对照。

【2026-12-25 per-file 档】除全局总量外，``coverage_per_file_baseline.json`` 登记
``src/app/*`` 的单文件基线（scope 字段可扩展）。任一登记文件低于其基线即 FAIL，
从而把「拆大文件/删代码」造成的局部回退拦在 CI，而不是被全局总量掩盖。
per-file 基线由 ``--snapshot`` 与全局基线一起刷新（同一份报告、同一次测量）。

用法（CI）：
    python -m pytest tests -q --cov=src --cov-report=term-missing --cov-report=json
    python scripts/lint/coverage_gate.py --check
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).with_name("coverage_baseline.json")
PER_FILE_BASELINE_PATH = Path(__file__).with_name("coverage_per_file_baseline.json")
DEFAULT_REPORT = ROOT / "coverage.json"

# 浮点比较容差：覆盖率 JSON 为双精度，基线保留 2 位小数。
_EPSILON = 0.005


def load_baseline() -> dict:
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def load_per_file_baseline() -> dict | None:
    """per-file 基线（可选）。缺失时只做全局棘轮，保持向后兼容。"""
    if not PER_FILE_BASELINE_PATH.exists():
        return None
    return json.loads(PER_FILE_BASELINE_PATH.read_text(encoding="utf-8"))


def read_total_percent(report_path: Path) -> float:
    """读取 pytest-cov JSON 报告的总覆盖率百分比。"""
    data = json.loads(report_path.read_text(encoding="utf-8"))
    return float(data["totals"]["percent_covered"])


def _file_percent(data: dict, path: str) -> float | None:
    """读取单文件覆盖率；报告未包含该文件（被删/未采集）时返回 None。"""
    entry = (data.get("files") or {}).get(path)
    if not entry:
        return None
    summary = entry.get("summary") or {}
    if "percent_covered" in summary:
        return float(summary["percent_covered"])
    return None


def _baseline_scopes(per_file: dict) -> list[str]:
    """读取 per-file scope（兼容单 scope 旧格式与多 scope 新格式）。"""
    scopes = per_file.get("scopes")
    if isinstance(scopes, list) and scopes:
        return [str(s) for s in scopes]
    return [str(per_file.get("scope", "src/app/"))]


def _git(*args: str) -> str | None:
    """执行只读 git 命令；失败（浅克隆/无 git）返回 None。"""
    try:
        out = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    # 成功时返回 stdout（可能为空串）：`git cat-file -e` 命中时**没有输出**，
    # 若在这里把空串折成 None，verify_provenance 会把「对象存在」误判成「不在对象库」。
    return out.stdout.strip()


def collect_provenance() -> dict:
    """采集基线 provenance：commit / tree sha / CI run URL / 是否浅克隆。"""
    commit = _git("rev-parse", "HEAD")
    tree = _git("rev-parse", "HEAD^{tree}")
    ci_url = os.environ.get("PL5_CI_RUN_URL") or ""
    if not ci_url and os.environ.get("GITHUB_RUN_ID"):
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        ci_url = f"{server}/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    return {
        "measured_commit": commit,
        "measured_tree_sha": tree,
        "ci_run_url": ci_url or None,
        "is_shallow": (ROOT / ".git" / "shallow").exists(),
    }


def verify_provenance(baseline: dict | None = None) -> int:
    """核对 per-file 基线的 commit/tree 是否可在当前克隆中复现。

    浅克隆（``.git/shallow`` 存在）无法证明历史 commit 存在，此时输出可复现
    命令与剩余风险并返回 3（不伪装成 PASS）；非浅克隆校验 commit 对象与 tree。
    """
    per_file = baseline if baseline is not None else load_per_file_baseline()
    if not per_file:
        print("[coverage_gate] FAIL: per-file 基线不存在")
        return 2
    commit = str(per_file.get("measured_commit") or "")
    tree = str(per_file.get("measured_tree_sha") or "")
    if not commit or not tree:
        print("[coverage_gate] FAIL: 基线缺少 measured_commit / measured_tree_sha")
        return 2
    if (ROOT / ".git" / "shallow").exists():
        print(
            "[coverage_gate] WARN: 当前是浅克隆，无法校验历史 commit/tree。\n"
            f"  基线 commit={commit} tree={tree}\n"
            "  可复现命令（在完整克隆上执行）:\n"
            f"    git cat-file -e {commit}^{{commit}}\n"
            f"    git rev-parse {commit}^{{tree}}   # 应等于 {tree}\n"
            "    python scripts/lint/coverage_gate.py --verify-provenance\n"
            "  剩余风险: 浅克隆仅能证明当前工作树，不能证明基线来自该 commit；"
            "在完整克隆复核前，provenance 视为未验证。"
        )
        return 3
    if _git("cat-file", "-e", f"{commit}^{{commit}}") is None:
        print(f"[coverage_gate] FAIL: 基线 commit {commit} 不在当前仓库对象库中")
        return 1
    actual = _git("rev-parse", f"{commit}^{{tree}}")
    if actual != tree:
        print(
            f"[coverage_gate] FAIL: tree 不匹配 baseline={tree} actual={actual} (commit={commit})"
        )
        return 1
    print(f"[coverage_gate] PASS: provenance 可复现 commit={commit} tree={tree}")
    return 0


def check_per_file(report_path: Path, baseline: dict | None, data: dict) -> int:
    """per-file 只降不升档：任一登记文件覆盖率低于其基线即失败。"""
    if baseline is None:
        print("[coverage_gate] per-file 基线缺失，跳过 per-file 棘轮（仅全局）")
        return 0
    files: dict[str, float] = baseline.get("files") or {}
    if not files:
        print("[coverage_gate] per-file 基线为空，跳过 per-file 棘轮")
        return 0
    regressions: list[str] = []
    missing: list[str] = []
    measured = 0
    for path, floor in sorted(files.items()):
        current = _file_percent(data, path)
        if current is None:
            missing.append(path)
            continue
        measured += 1
        if current < float(floor) - _EPSILON:
            regressions.append(f"{path}: {float(floor):.2f}% -> {current:.2f}%")
    print(
        f"[coverage_gate] per-file 基线 {len(files)} 个文件"
        f"（scope={' + '.join(_baseline_scopes(baseline))}），"
        f"实测 {measured} 个（报告未含 {len(missing)} 个）"
    )
    for path in missing:
        print(f"[coverage_gate] WARN 报告未包含基线文件: {path}")
    if regressions:
        print("[coverage_gate] FAIL: 以下文件覆盖率回退（只降不升）:")
        for line in regressions:
            print(f"  - {line}")
        return 1
    print("[coverage_gate] PASS（per-file 未回退）")
    return 0


def check(report_path: Path) -> int:
    baseline = load_baseline()
    data = json.loads(report_path.read_text(encoding="utf-8"))
    floor = float(baseline["total_percent"])
    current = float(data["totals"]["percent_covered"])
    target = baseline.get("target_percent", 80.0)
    print(
        f"[coverage_gate] current={current:.2f}% baseline={floor:.2f}% target={target:.2f}% "
        f"(report={report_path})"
    )
    rc = 0
    if current < floor - _EPSILON:
        print(
            f"[coverage_gate] FAIL: 覆盖率回退 {floor:.2f}% -> {current:.2f}%。"
            "请为新代码补测试；若为删除冗余代码等正当下降，请 --snapshot 更新基线并在提交说明中给出理由。"
        )
        rc = 1
    elif current > floor + _EPSILON:
        print(
            f"[coverage_gate] PASS（有提升）：请执行 --snapshot 将基线棘轮到 {current:.2f}%，防止回退。"
        )
    else:
        print("[coverage_gate] PASS（未回退）")
    if check_per_file(report_path, load_per_file_baseline(), data) != 0:
        rc = 1
    return rc


def snapshot(report_path: Path) -> int:
    baseline = load_baseline()
    data = json.loads(report_path.read_text(encoding="utf-8"))
    current = float(data["totals"]["percent_covered"])
    baseline["total_percent"] = round(current, 2)
    BASELINE_PATH.write_text(
        json.dumps(baseline, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"[coverage_gate] snapshot written: total_percent={baseline['total_percent']}")
    return _snapshot_per_file(data)


def snapshot_per_file(report_path: Path) -> int:
    """只刷新 per-file 基线，不改全局 total_percent。

    用于「按 scoped 报告扩 per-file scope」的场景：全局基线仍由 CI 的
    ``--cov=src`` 全量报告维护，避免用局部 scope 的总量覆盖全局棘轮。
    """
    data = json.loads(report_path.read_text(encoding="utf-8"))
    return _snapshot_per_file(data)


def _snapshot_per_file(data: dict) -> int:
    per_file = load_per_file_baseline() or {
        "scope": "src/app/",
        "scopes": ["src/app/"],
        "measured_by": "python -m pytest tests/unit --cov=src/app --cov=src/core/evaluation --cov-report=json",
        "note": "per-file 棘轮；只降不升。",
    }
    scopes = _baseline_scopes(per_file)
    files = {
        path: round(_file_percent(data, path) or 0.0, 2)
        for path in (data.get("files") or {})
        if any(path.startswith(scope) for scope in scopes)
    }
    per_file["files"] = dict(sorted(files.items()))
    per_file["scopes"] = scopes
    per_file["scope"] = " + ".join(scopes)
    per_file["measured_at"] = date.today().isoformat()
    provenance = collect_provenance()
    per_file["measured_commit"] = provenance["measured_commit"]
    per_file["measured_tree_sha"] = provenance["measured_tree_sha"]
    per_file["ci_run_url"] = provenance["ci_run_url"]
    per_file["measured_by"] = (
        f"python -m pytest tests/unit --cov={' --cov='.join(s.strip('/') for s in scopes)} "
        "--cov-report=json"
    )
    per_file["verify_commands"] = [
        f"git cat-file -e {provenance['measured_commit']}^{{commit}}",
        f"git rev-parse {provenance['measured_commit']}^{{tree}}  # 应等于 measured_tree_sha",
        "python scripts/lint/coverage_gate.py --verify-provenance",
    ]
    per_file["note"] = (
        "per-file 棘轮（只降不升）。scope 可扩展；新增文件在下一次 --snapshot 时纳入。"
        "measured_tree_sha 是测量时工作树对应的 git tree，用于非浅克隆复核。"
    )
    PER_FILE_BASELINE_PATH.write_text(
        json.dumps(per_file, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"[coverage_gate] per-file snapshot written: {len(files)} files (scope={per_file['scope']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="覆盖率棘轮门禁")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="回退即失败")
    group.add_argument("--snapshot", action="store_true", help="把基线更新为当前值")
    group.add_argument(
        "--snapshot-per-file",
        action="store_true",
        help="只刷新 per-file 基线（不改全局 total_percent）",
    )
    group.add_argument(
        "--verify-provenance",
        action="store_true",
        help="核对基线 commit/tree 是否可在当前克隆复现（浅克隆返回 3）",
    )
    parser.add_argument(
        "--report", type=Path, default=DEFAULT_REPORT, help="pytest-cov JSON 报告路径"
    )
    args = parser.parse_args(argv)
    if args.verify_provenance:
        return verify_provenance()
    if args.snapshot_per_file:
        if not args.report.exists():
            print(f"[coverage_gate] FAIL: 覆盖率报告不存在: {args.report}")
            return 2
        return snapshot_per_file(args.report)
    if not args.report.exists():
        print(f"[coverage_gate] FAIL: 覆盖率报告不存在: {args.report}")
        return 2
    return check(args.report) if args.check else snapshot(args.report)


if __name__ == "__main__":
    sys.exit(main())
