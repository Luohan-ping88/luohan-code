#!/usr/bin/env python3
"""学习产物 A 类自动入库（客户 2026-10-20 拍板 A 的唯一授权 auto-commit）。

为什么存在
----------
`models/*.json` 里有一部分不是"可再生会话状态"，而是**模型学习产物**：
它们的每一次变化（尤其 3 键→6 键这类结构性变化）都必须留痕，否则无法 bisect
"哪一期改了哪个权重"。2026-10-20 客户明确要求 strategy_combo_weights 入库，
据此确立 A/B 二分：

A 类（本脚本唯一管辖的 5 个）：
    models/strategy_combo_weights.json    多策略组合权重
    models/best_hyperparams.json          超参搜索（cv_score + 各模型超参）
    models/best_feature_config.json       特征选择契约（select_top / method）
    models/weight_set_recommendation.json 权重集推荐（baseline + candidate）
    models/data_version.json              数据版本锚点（09-27 事故第一证据）

B 类（`*_state.json` / `*_history.json` / prediction_history / suggestion_history /
model_version_log / observability_center_* / shadow_tracks）**不在本脚本范围**，
不逐期提交（diff 属预期噪声）。

安全边界
--------
* **只允许显式 5 条路径**，绝不 `git add -A` / `git add models/`；
* 提交前**逐个 json.load 校验**，空/损坏 ⇒ 一律不提交（exit 3）；
* **严禁 push**（本脚本不含任何 push 逻辑）；
* 默认 dry-run，只有 `--apply` 才真提交；
* `models/*.json` 的 .gitignore 白名单**不可撤**（撤销即回退 09-27 污染事故的逐值还原能力）。

用法
----
    venv\\Scripts\\python.exe scripts/commit_learning_artifacts.py            # 只报告
    venv\\Scripts\\python.exe scripts/commit_learning_artifacts.py --apply    # 真提交

退出码：0 无变化或已提交；2 有变化但未 apply（需动作）；3 JSON 异常/环境异常。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

A_CLASS = (
    "models/strategy_combo_weights.json",
    "models/best_hyperparams.json",
    "models/best_feature_config.json",
    "models/weight_set_recommendation.json",
    "models/data_version.json",
)

# 这些字段的变化会写进 commit message（便于日后 bisect 时一眼看出改了什么）
KEY_FIELDS = {
    "models/strategy_combo_weights.json": ("weights", "updated_at"),
    "models/best_feature_config.json": ("config", "last_updated"),
    "models/data_version.json": ("record_count", "latest_period", "data_hash"),
    "models/best_hyperparams.json": ("best_cv_score", "method"),
    "models/weight_set_recommendation.json": ("generated_at", "n_records", "periods"),
}


def _git(*args: str) -> tuple[int, str]:
    """跑 git（禁 shell，避免消息里的反引号被命令替换）。"""
    try:
        p = subprocess.run(
            ["git", "-C", ROOT, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, f"{type(exc).__name__}: {exc}"


def changed_files() -> list[str]:
    rc, out = _git("diff", "--name-only", "HEAD", "--", *A_CLASS)
    if rc != 0:
        return []
    return [ln.strip() for ln in out.splitlines() if ln.strip() in A_CLASS]


def numstat(paths: list[str]) -> dict[str, tuple[int, int]]:
    if not paths:
        return {}
    rc, out = _git("diff", "--numstat", "HEAD", "--", *paths)
    res: dict[str, tuple[int, int]] = {}
    for ln in out.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 3:
            try:
                res[parts[2].strip()] = (int(parts[0]), int(parts[1]))
            except ValueError:
                continue
    return res


def _load(path: str):
    with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
        return json.load(fh)


def validate(paths: list[str]) -> tuple[list[str], dict[str, str]]:
    """返回 (bad, summaries)。bad 非空 ⇒ 阻止整批提交。"""
    bad: list[str] = []
    summaries: dict[str, str] = {}
    for rel in paths:
        full = os.path.join(ROOT, rel)
        try:
            if os.path.getsize(full) <= 0:
                bad.append(f"{rel}: 空文件")
                continue
            obj = _load(rel)
        except (OSError, json.JSONDecodeError) as exc:
            bad.append(f"{rel}: {type(exc).__name__}: {exc}")
            continue

        # 与 HEAD 版本对比关键字段（供 message 用「旧→新」）
        rc, head_txt = _git("show", f"HEAD:{rel}")
        try:
            old = json.loads(head_txt) if rc == 0 and head_txt.strip() else {}
        except json.JSONDecodeError:
            old = {}

        bits = []
        for f in KEY_FIELDS.get(rel, ()):
            o, n = old.get(f), obj.get(f) if isinstance(obj, dict) else None
            if f == "weights" and isinstance(n, dict):
                bits.append(f"keys={len(n)}(was {len(old.get(f) or {})})")
                top = sorted(n.items(), key=lambda kv: -kv[1])[:3]
                bits.append("top3=" + ",".join(f"{k}:{v:.4f}" for k, v in top))
            elif o != n:
                bits.append(f"{f} {o}→{n}")
        summaries[rel] = "; ".join(bits) or "非关键字段变化"
    return bad, summaries


def build_message(paths: list[str], summaries: dict[str, str], stats: dict) -> str:
    period = "unknown"
    try:
        dv = _load("models/data_version.json")
        period = str(dv.get("latest_period") or "unknown")
    except (OSError, json.JSONDecodeError):
        pass

    lines = [f"chore(models): 学习产物自动入库 {period}", ""]
    for p in paths:
        a, d = stats.get(p, (0, 0))
        lines.append(f"- {p}: +{a}/-{d}  {summaries.get(p, '')}")
    lines += [
        "",
        "A 类学习产物（strategy_combo_weights / best_hyperparams / best_feature_config /",
        "weight_set_recommendation / data_version）的演变必须留痕，便于日后 bisect",
        "「哪一期改了哪个权重」。提交前已逐文件 json.load 校验。",
        "",
        "复检 §3.6 自动入库（客户 2026-10-20 授权：显式 5 路径、禁 push、禁 git add -A）。",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="A 类学习产物自动入库（默认 dry-run）")
    ap.add_argument("--apply", action="store_true", help="真正提交（缺省只报告）")
    ap.add_argument("--json-out", default=os.path.join(ROOT, "logs", "learning_artifact_commit.json"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    if _git("rev-parse", "--abbrev-ref", "HEAD")[0] != 0:
        print("[LA] 不在 git 仓库内或 git 不可用", file=sys.stderr)
        return 3

    paths = changed_files()
    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "watched": list(A_CLASS),
        "changed": paths,
        "applied": False,
        "bad": [],
        "summaries": {},
        "numstat": {},
        "commit": None,
    }

    if not paths:
        result["action"] = "NO_CHANGE"
        _dump(args.json_out, result)
        if not args.quiet:
            print("[LA] A 类学习产物：无变化")
        return 0

    stats = numstat(paths)
    bad, summaries = validate(paths)
    result.update({"numstat": {k: list(v) for k, v in stats.items()},
                   "summaries": summaries, "bad": bad})

    if bad:
        result["action"] = "BLOCKED_INVALID_JSON"
        _dump(args.json_out, result)
        print("[LA] ⛔ 学习产物 JSON 异常，已阻止入库：", file=sys.stderr)
        for b in bad:
            print(f"       - {b}", file=sys.stderr)
        return 3

    if not args.apply:
        result["action"] = "PENDING"
        _dump(args.json_out, result)
        if not args.quiet:
            print(f"[LA] 检出 {len(paths)} 个 A 类文件有变化（dry-run，未提交）：")
            for p in paths:
                a, d = stats.get(p, (0, 0))
                print(f"       +{a}/-{d}  {p}  |  {summaries.get(p, '')}")
            print("       → 加 --apply 才会提交")
        return 2

    # 只 add 显式路径
    rc, out = _git("add", "--", *paths)
    if rc != 0:
        result["action"] = "GIT_ADD_FAILED"
        result["error"] = out[-500:]
        _dump(args.json_out, result)
        print(f"[LA] git add 失败: {out[-300:]}", file=sys.stderr)
        return 3

    msg = build_message(paths, summaries, stats)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=".txt", prefix="la_msg_")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(msg)
        rc, out = _git("commit", "-F", tmp)
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass

    if rc != 0:
        result["action"] = "COMMIT_FAILED"
        result["error"] = out[-500:]
        _dump(args.json_out, result)
        print(f"[LA] commit 失败: {out[-300:]}", file=sys.stderr)
        return 3

    rc2, logline = _git("log", "-1", "--oneline")
    result.update({"applied": True, "action": "COMMITTED",
                   "commit": logline.strip() if rc2 == 0 else None})
    _dump(args.json_out, result)
    if not args.quiet:
        print(f"[LA] ✅ 已入库：{result['commit']}")
        for p in paths:
            print(f"       {p}  |  {summaries.get(p, '')}")
        print("       ⛔ 未 push（本脚本不含 push 逻辑）")
    return 0


def _dump(path: str, obj) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


if __name__ == "__main__":
    sys.exit(main())
