#!/usr/bin/env python3
"""分支梳理：与 main 的分叉、领先提交、合并状态与弃用建议（只读，不删不改写）。

输出 ``branch_inventory.csv`` 与 ``branch_inventory.md``：
* 领先/落后提交数（git rev-list --count）；
* 是否已合并（tip 是否为 main 祖先）；
* 分叉提交里改到的顶层目录，用于识别「只提交了报告/产物」的快照分支；
* 弃用建议（可用 / 保留评审 / 归档后弃用）。

注意：本脚本**不执行**任何 git 写操作（不删分支、不改写历史）。
"""
from __future__ import annotations

import csv
import os
import subprocess
from pathlib import Path

REPO = Path(os.environ.get("PL5_REPO", "/workspace/luohan-code-5p08g7lh")).resolve()
OUT = Path(__file__).resolve().parents[1]
MAIN = "main"
BASE_REF = "1c8c6ab"  # 本任务基线（远端 main）

SNAPSHOT_PREFIXES = (
    "deliverables/",
    "results/",
    "docs/",
    "tmp/",
    "logs/",
    "data/archive/reports/",
)


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, check=False
    ).stdout.strip()


def refs() -> list[str]:
    out = []
    for pattern in ("refs/heads", "refs/remotes/origin"):
        for line in git(
            "for-each-ref",
            "--format=%(refname:short)\t%(objectname:short)\t%(committerdate:short)\t%(subject)",
            pattern,
        ).splitlines():
            if not line.strip():
                continue
            name = line.split("\t")[0]
            if name in {"origin", "origin/HEAD"}:
                continue
            out.append(line)
    return out


def is_merged(ref: str) -> bool:
    rc = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ref, MAIN], cwd=REPO, check=False
    ).returncode
    return rc == 0


def count(a: str, b: str) -> int:
    try:
        return int(git("rev-list", "--count", f"{a}..{b}") or 0)
    except ValueError:
        return 0


def changed_areas(ref: str) -> list[str]:
    files = git("diff", "--name-only", f"{MAIN}...{ref}").splitlines()
    areas = sorted({f.split("/")[0] + "/" for f in files if "/" in f})
    return areas[:8]


def classify(name: str, ahead: int, behind: int, merged: bool, areas: list[str],
             has_merge_base: bool = True) -> str:
    if merged:
        return "已合并→可删除"
    if ahead == 0:
        return "无独立提交→可删除"
    if not has_merge_base:
        return "无共同祖先（独立历史）→归档后弃用"
    if name.startswith("research/"):
        return "研究分支→保留并评审"
    snapshot_only = bool(areas) and all(a.startswith(SNAPSHOT_PREFIXES) for a in areas)
    if snapshot_only:
        return "仅报告/产物提交→归档后可弃用"
    if behind == 0 and ahead <= 4:
        return "可分叉快进候选（需评审）"
    return "已分叉→归档后弃用（需评审）"


rows = []
for line in refs():
    name, sha, date, subject = (line.split("\t") + ["", "", ""])[:4]
    local = not name.startswith("origin/")
    short = name[len("origin/"):] if not local else name
    ahead = count(MAIN, name)
    behind = count(name, MAIN)
    merged = is_merged(name)
    mb = git("merge-base", MAIN, name)
    has_mb = bool(mb)
    areas = changed_areas(name) if (ahead and not merged and has_mb) else []
    rows.append(
        {
            "branch": short,
            "scope": "local" if local else "remote",
            "tip": sha,
            "last_commit": date,
            "subject": subject,
            "ahead_of_main": ahead,
            "behind_main": behind,
            "merged_into_main": merged,
            "merge_base": mb[:8] if has_mb else "none",
            "changed_top_areas": " ".join(areas),
            "recommendation": classify(short, ahead, behind, merged, areas, has_mb),
        }
    )

rows.sort(key=lambda r: (-r["ahead_of_main"], r["branch"]))

csv_path = OUT / "branch_inventory.csv"
with csv_path.open("w", newline="", encoding="utf-8") as fh:
    writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)

by_rec: dict[str, list[dict]] = {}
for r in rows:
    by_rec.setdefault(r["recommendation"], []).append(r)

md = [
    "# 分支梳理清单（只读，未删除任何分支）",
    "",
    f"- 基线：`{BASE_REF}`（远端 main）；分支总数 {len(rows)}"
    f"（本地 {sum(1 for r in rows if r['scope']=='local')} / 远端 "
    f"{sum(1 for r in rows if r['scope']=='remote')}）",
    "- 判定口径：`ahead = git rev-list --count main..branch`；`merged = git merge-base "
    "--is-ancestor branch main`。",
    "",
    "## 分类汇总",
    "",
    "| 建议 | 数量 |",
    "|---|---|",
]
for rec in sorted(by_rec, key=lambda k: -len(by_rec[k])):
    md.append(f"| {rec} | {len(by_rec[rec])} |")
md += ["", "## 有独立提交的分支（逐条）", "", "| 分支 | 范围 | ahead | behind | 已合并 | merge-base | 改动顶层目录 | 建议 |", "|---|---|---|---|---|---|---|---|"]
for r in rows:
    if r["ahead_of_main"] == 0 and not r["merged_into_main"]:
        continue
    md.append(
        f"| `{r['branch']}` | {r['scope']} | {r['ahead_of_main']} | {r['behind_main']} | "
        f"{'是' if r['merged_into_main'] else '否'} | {r['merge_base']} | {r['changed_top_areas'] or '-'} | "
        f"{r['recommendation']} |"
    )
md += [
    "",
    "## 建议口径",
    "",
    "- **已合并→可删除**：tip 已是 main 祖先，删除不丢任何提交；",
    "- **无独立提交→可删除**：与 main 同点或仅落后；",
    "- **仅报告/产物提交→归档后可弃用**：分叉只改 `deliverables/`、`results/`、`docs/` 等，"
    "内容已在本轮报告中引用；",
    "- **研究分支→保留并评审**：`research/*` 含未合并的方法论/实验提交，不按快照处理；",
    "- **可分叉快进候选/已分叉→归档后弃用**：含生产代码改动但未合并，需人工评审后"
    " cherry-pick 或整体归档（本轮未删、未改写历史）。",
]
(OUT / "branch_inventory.md").write_text("\n".join(md) + "\n", encoding="utf-8")
print(f"rows={len(rows)} -> {csv_path}")
