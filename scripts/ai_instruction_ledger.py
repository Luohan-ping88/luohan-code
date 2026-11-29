#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客户指示台账工具：查重 / 冲突检测 / 交付门禁 / 人读导出。

解决的问题：长会话里客户记不住自己下过哪些指示，于是重复下达；AI 若每次都当新指示
重做，就会推翻已确认的结论，表现为「幻觉」与「自我怀疑」。本工具把指示固化为可检索
台账，让「这条已经说过了」变成一次命令的确定结果，而不是靠回忆。

用法::

    python scripts/ai_instruction_ledger.py list --active
    python scripts/ai_instruction_ledger.py match "别再用销售数据那套逻辑"
    python scripts/ai_instruction_ledger.py match "换球是有记忆才换的" --top 3
    python scripts/ai_instruction_ledger.py add --file .tmp/new_ins.json
    python scripts/ai_instruction_ledger.py conflicts
    python scripts/ai_instruction_ledger.py lint
    python scripts/ai_instruction_ledger.py gate --task "汇报换球控制环结论"
    python scripts/ai_instruction_ledger.py export-md

纪律：本工具只写 config/client_instruction_ledger.json 与 docs/CLIENT_INSTRUCTIONS.md，
不触碰生产代码路径（src/、monitor/、pl5_*），不参与日循环。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = ROOT / "config" / "client_instruction_ledger.json"
DEFAULT_MD = ROOT / "docs" / "CLIENT_INSTRUCTIONS.md"
TZ = timezone(timedelta(hours=8))

REQUIRED_FIELDS = (
    "id",
    "date",
    "kind",
    "title",
    "verbatim",
    "decoded",
    "scope",
    "binding",
    "status",
)
KINDS = ("DIRECTIVE", "CORRECTION", "SCOPE", "FACT", "APPROVAL", "DEFERRAL")
STATUSES = ("ACTIVE", "SUPERSEDED", "RETIRED", "UNRESOLVED")
VERBATIM_SOURCES = ("chat", "memory")

# 交付门禁的机械检查项：这些是「客户明确纠偏过」的措辞，出现即视为违反 I-001/I-007。
FORBIDDEN_PHRASES = (
    ("完美iid", "I-001", "禁说「完美 i.i.d.」，改用「未拒绝 / 不可区分」"),
    ("完美独立", "I-001", "禁说「完美独立」"),
    ("完全随机", "I-001", "禁断言「完全随机」"),
    ("显著因子", "I-007", "开奖侧禁止「显著因子」类参数估计表述"),
    ("有效特征", "I-007", "开奖侧禁止「有效特征」类表述"),
)
REQUIRED_SECTIONS = (
    ("机制前提", "I-004/I-011", "结论需声明机制前提及其失效后果"),
    ("分辨率", "I-004", "需给出可分辨的最小效应，而非裸结论"),
    ("外部客观标准", "I-010", "需说明凭什么相信这个结果"),
)

PROD_PREFIXES = ("src/", "monitor/", "pl5_", "main.py")

# 禁语扫描的「引用豁免」标记：出现在同一行时视为「在引用/说明该词不可用」，
# 而非「主张该说法」。⛔ 这是行级启发式，不是语义判断——所以命中时会打印原行
# 供人工核对；宁可多报几行上下文，也不要把协议文档本身判成违规。
QUOTE_MARKERS = ("禁", "不得", "禁止", "勿", "❌", "⛔", "反面", "不写", "改写")


def scan_forbidden(text: str) -> tuple[list[tuple[int, str, str]], list[tuple[int, str, str]]]:
    """返回 (真违规, 被豁免的引用)。逐行判定，保留行号便于人工复核。

    ⛔ 归一化必须过滤空串：`⛔`/`❌` 这类纯符号归一后是 ""，而 `"" in line` 恒真，
    会让**每一行**都被当成引用而豁免——那是把自己写成永远 PASS 的假判据。
    """
    normalized_markers = [m for m in (_normalize(x) for x in QUOTE_MARKERS) if m]
    violations: list[tuple[int, str, str]] = []
    exempted: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        flat = _normalize(line)
        for phrase, _iid, msg in FORBIDDEN_PHRASES:
            if _normalize(phrase) not in flat:
                continue
            if any(marker in flat for marker in normalized_markers):
                exempted.append((lineno, phrase, msg))
            else:
                violations.append((lineno, phrase, msg))
    return violations, exempted


# --------------------------------------------------------------------------- io


def _now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def load_ledger(path: Path) -> dict[str, Any]:
    """读取台账；文件不存在视为配置错误（不静默新建）。"""
    if not path.exists():
        raise SystemExit("❌ 台账不存在：%s" % path)
    with path.open("r", encoding="utf-8") as fh:
        doc = json.load(fh)
    if "instructions" not in doc:
        raise SystemExit("❌ 台账缺少 instructions 字段：%s" % path)
    return doc


def save_ledger(doc: dict[str, Any], path: Path) -> None:
    """原子写：先写临时文件再替换，避免半截 JSON。"""
    doc["updated_at"] = _now_iso()
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    tmp.replace(path)


# ------------------------------------------------------------------ 文本相似度


def _normalize(text: str) -> str:
    """全角归一 + 小写 + 只保留中英文数字，去掉标点空白。"""
    t = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", t)


def _bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i : i + 2] for i in range(len(s) - 1)}


def similarity(query: str, text: str) -> float:
    """字符二元组 Jaccard 与包含率的均值。

    中文按字切二元组对「换一种说法但用词相近」比较稳；⛔ 对语义改写（不同词表表达
    同一意思）会低估——这是本指标的已知盲区，所以才额外配 keywords 通道。
    """
    a, b = _normalize(query), _normalize(text)
    if not a or not b:
        return 0.0
    ba, bb = _bigrams(a), _bigrams(b)
    inter = len(ba & bb)
    if not inter:
        return 0.0
    jaccard = inter / len(ba | bb)
    containment = inter / min(len(ba), len(bb))
    return 0.5 * jaccard + 0.5 * containment


def keyword_score(query: str, keywords: list[str]) -> tuple[float, list[str]]:
    """关键词通道：命中 1 个=中等，命中 2 个以上=高。"""
    q = _normalize(query)
    hits = [k for k in keywords if _normalize(k) and _normalize(k) in q]
    if not hits:
        return 0.0, []
    return min(1.0, 0.45 * len(hits)), hits


def score_entry(query: str, entry: dict[str, Any]) -> tuple[float, list[str]]:
    fields = ("title", "verbatim", "decoded")
    best = max(similarity(query, str(entry.get(f, ""))) for f in fields)
    kw, hits = keyword_score(query, list(entry.get("keywords") or []))
    return max(best, kw), hits


# --------------------------------------------------------------------- 子命令


def cmd_match(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    query = args.text
    scored = []
    for entry in doc["instructions"]:
        score, hits = score_entry(query, entry)
        if score >= args.threshold:
            scored.append((score, hits, entry))
    scored.sort(key=lambda x: x[0], reverse=True)
    scored = scored[: args.top]

    print("🔎 查询：%s" % query)
    if not scored:
        print("🆕 未命中已登记指示（阈值 %.2f）⇒ 按新指示处理，执行前先登记。" % args.threshold)
        return 0

    for score, hits, entry in scored:
        if score >= 0.55:
            band = "🔁 高相似"
        else:
            band = "❔ 中等相似"
        print("")
        print("%s  %.3f  %s [%s/%s] %s" % (band, score, entry["id"], entry["kind"], entry["status"], entry["title"]))
        print("    解读：%s" % entry["decoded"])
        if hits:
            print("    命中关键词：%s" % "、".join(hits))
        if entry["status"] == "SUPERSEDED":
            nxt = entry.get("superseded_by") or "(未标注)"
            print("    ⚠️ 该条已被 %s 覆盖 —— 不得沿用它的旧口径。" % nxt)
        elif entry["status"] == "UNRESOLVED":
            print("    ⚠️ 该条含义未定 —— 只能向客户提一个可判定的选择题，不得自行解释后执行。")

    top_score = scored[0][0]
    print("")
    # 多条命中即「一组指示同时适用」：分差小，或次席本身已达关键词级命中（≥0.45），
    # 都说明客户这段话覆盖了不止一条已登记指示 —— 一并执行，不要追问是哪一条。
    ambiguous = (
        len(scored) >= 2
        and top_score >= args.threshold
        and ((top_score - scored[1][0]) < 0.15 or scored[1][0] >= 0.45)
    )
    if ambiguous:
        ids = "、".join(s[2]["id"] for s in scored)
        print("✅ 结论：命中多条相关指示（%s），分差在 0.15 内 ⇒ 视为同一组，**全部适用**。" % ids)
        print("   不要向客户追问「是哪一条」——相关项一并执行即可，追问本身就是重复指示的来源。")
    elif top_score >= 0.55:
        print(
            "✅ 结论：这条指示**已经登记过**。回复客户「已登记为 %s，无需重述」，直接按其解读继续。"
            % scored[0][2]["id"]
        )
    else:
        print("❔ 结论：与 %s 相似但不确定是否同一件事。用一句话向客户确认，不要两种都做。" % scored[0][2]["id"])
    return 0


def _validate_entry(entry: dict[str, Any], doc: dict[str, Any], errors: list[str]) -> None:
    eid = entry.get("id", "<无 id>")
    for field in REQUIRED_FIELDS:
        if not str(entry.get(field, "")).strip():
            errors.append("%s 缺字段 %s" % (eid, field))
    if entry.get("kind") not in KINDS:
        errors.append("%s kind 非法：%s" % (eid, entry.get("kind")))
    if entry.get("status") not in STATUSES:
        errors.append("%s status 非法：%s" % (eid, entry.get("status")))
    vs = entry.get("verbatim_source", "chat")
    if vs not in VERBATIM_SOURCES:
        errors.append("%s verbatim_source 非法：%s" % (eid, vs))
    if not re.fullmatch(r"I-\d{3}", str(entry.get("id", ""))):
        errors.append("%s id 格式应为 I-NNN" % eid)
    try:
        datetime.strptime(str(entry.get("date", "")), "%Y-%m-%d")
    except ValueError:
        errors.append("%s date 非 YYYY-MM-DD" % eid)
    if not entry.get("keywords"):
        errors.append("%s keywords 为空（查重通道会失效）" % eid)
    known = {e["id"] for e in doc["instructions"]}
    for ref in entry.get("supersedes") or []:
        if ref not in known:
            errors.append("%s supersedes 指向不存在的 %s" % (eid, ref))
    for ref in entry.get("contradicts") or []:
        if ref not in known:
            errors.append("%s contradicts 指向不存在的 %s" % (eid, ref))


def cmd_lint(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    errors: list[str] = []
    seen: set[str] = set()
    for entry in doc["instructions"]:
        eid = str(entry.get("id", ""))
        if eid in seen:
            errors.append("id 重复：%s" % eid)
        seen.add(eid)
        _validate_entry(entry, doc, errors)

    print("🧹 lint：%d 条指示" % len(doc["instructions"]))
    if not errors:
        print("✅ 无错误")
        return 0
    for err in errors:
        print("  ❌ %s" % err)
    print("❌ 共 %d 个错误" % len(errors))
    return 1


def _find_conflicts(doc: dict[str, Any]) -> dict[str, list[str]]:
    entries = doc["instructions"]
    active = [e for e in entries if e.get("status") == "ACTIVE"]
    by_id = {e["id"]: e for e in entries}

    hard: list[str] = []
    for entry in active:
        for ref in entry.get("contradicts") or []:
            other = by_id.get(ref)
            if other and other.get("status") == "ACTIVE":
                pair = tuple(sorted((entry["id"], ref)))
                msg = "%s 与 %s 互相矛盾且都是 ACTIVE" % pair
                if msg not in hard:
                    hard.append(msg)

    groups: dict[tuple[str, str], list[str]] = {}
    for entry in active:
        key = (str(entry.get("scope", "")), str(entry.get("binding", "")))
        groups.setdefault(key, []).append(entry["id"])
    soft = [
        "同域（scope=%s, binding=%s）有 %d 条 ACTIVE：%s ⇒ 后者可能已覆盖前者"
        % (scope, binding, len(ids), "、".join(ids))
        for (scope, binding), ids in groups.items()
        if len(ids) > 1
    ]

    stale: list[str] = []
    for entry in entries:
        if entry.get("superseded_by"):
            target = by_id.get(entry["superseded_by"])
            if target is None:
                stale.append("%s 的 superseded_by 指向不存在的 %s" % (entry["id"], entry["superseded_by"]))
            elif entry.get("status") != "SUPERSEDED":
                stale.append("%s 标了 superseded_by 但 status 仍是 %s" % (entry["id"], entry.get("status")))
        for path in entry.get("evidence") or []:
            if not (ROOT / path).exists():
                stale.append("%s 的 evidence 路径不存在：%s" % (entry["id"], path))
    return {"hard": hard, "soft": soft, "stale": stale}


def cmd_conflicts(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    found = _find_conflicts(doc)
    print("⚖️  冲突扫描")
    if found["hard"]:
        print("🔴 HARD（必须裁决后继续）：")
        for msg in found["hard"]:
            print("   - %s" % msg)
    if found["soft"]:
        print("🟡 SOFT（需人工确认是否已被覆盖）：")
        for msg in found["soft"]:
            print("   - %s" % msg)
    if found["stale"]:
        print("⚪ STALE（引用失效，不影响判断但要修）：")
        for msg in found["stale"]:
            print("   - %s" % msg)
    if not any(found.values()):
        print("✅ 无冲突、无失效引用")
    return 1 if found["hard"] else 0


def cmd_list(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    rows = doc["instructions"]
    if args.active:
        rows = [e for e in rows if e.get("status") == "ACTIVE"]
    if args.scope:
        rows = [e for e in rows if e.get("scope") == args.scope]
    print("%-7s %-10s %-6s %-10s %s" % ("ID", "KIND", "STATUS", "SCOPE", "TITLE"))
    for entry in rows:
        print(
            "%-7s %-10s %-6s %-10s %s"
            % (entry["id"], entry["kind"], entry["status"], entry.get("scope", ""), entry["title"])
        )
    print("—— 共 %d 条" % len(rows))
    return 0


def cmd_add(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    path = Path(args.file)
    if not path.exists():
        raise SystemExit("❌ 待登记文件不存在：%s" % path)
    with path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)
    items = payload if isinstance(payload, list) else [payload]

    existing = {e["id"] for e in doc["instructions"]}
    next_no = 1 + max((int(e["id"].split("-")[1]) for e in doc["instructions"]), default=0)
    added = []
    for item in items:
        item = dict(item)
        item.setdefault("date", datetime.now(TZ).strftime("%Y-%m-%d"))
        item.setdefault("status", "UNRESOLVED")
        item.setdefault("supersedes", [])
        item.setdefault("superseded_by", None)
        item.setdefault("contradicts", [])
        item.setdefault("keywords", [])
        item.setdefault("checklist", [])
        item.setdefault("evidence", [])
        item.setdefault("expires", None)
        item.setdefault("verbatim_source", "chat")
        if not item.get("id") or item["id"] in existing:
            item["id"] = "I-%03d" % next_no
            next_no += 1
        existing.add(item["id"])
        doc["instructions"].append(item)
        added.append(item["id"])

    errors: list[str] = []
    for entry in doc["instructions"]:
        _validate_entry(entry, doc, errors)
    if errors:
        print("❌ 登记后校验失败，未写入：")
        for err in errors:
            print("   - %s" % err)
        return 1

    save_ledger(doc, Path(args.ledger))
    print("✅ 已登记：%s" % "、".join(added))
    print("   提醒：status 默认 UNRESOLVED，含义确定后才可置 ACTIVE。")
    return 0


def _git_prod_changes() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except OSError:
        return []
    hits = []
    for line in out.splitlines():
        if not line.strip():
            continue
        p = line[3:].strip().strip('"')
        if p.endswith(".py") and p.startswith(PROD_PREFIXES):
            hits.append(p)
    return hits


def cmd_gate(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    lint_errors: list[str] = []
    for entry in doc["instructions"]:
        _validate_entry(entry, doc, lint_errors)
    found = _find_conflicts(doc)

    print("🚦 交付门禁：%s" % args.task)
    verdicts: list[str] = []

    ok_lint = not lint_errors
    print("[1] 台账无 lint 错误            %s" % ("PASS" if ok_lint else "FAIL(%d)" % len(lint_errors)))
    verdicts.append("FAIL" if not ok_lint else "PASS")

    ok_hard = not found["hard"]
    print("[2] 无 HARD 冲突                %s" % ("PASS" if ok_hard else "FAIL(%d)" % len(found["hard"])))
    verdicts.append("FAIL" if not ok_hard else "PASS")
    if found["soft"]:
        print("    🟡 SOFT 待确认 %d 项（不作为 NO-GO，但必须在回复里点明）" % len(found["soft"]))

    print("[3] 任务是否命中已登记指示      %s" % ("检查中" if args.task else "SKIP"))
    if args.task:
        scored = sorted(
            ((score_entry(args.task, e)[0], e) for e in doc["instructions"]),
            key=lambda x: x[0],
            reverse=True,
        )
        best_score, best = scored[0]
        if best_score >= 0.35:
            print("    → 命中 %s（%.3f）：%s ⇒ 复用其解读，勿重做" % (best["id"], best_score, best["title"]))
        else:
            print("    → 未命中（最高 %.3f）⇒ 按新任务推进，先登记后执行" % best_score)

    prod = _git_prod_changes()
    ok_prod = not prod
    print("[4] 未触碰生产路径 .py          %s" % ("PASS" if ok_prod else "FAIL：" + "、".join(prod)))
    verdicts.append("FAIL" if not ok_prod else "PASS")

    if args.deliverable:
        dpath = Path(args.deliverable)
        if not dpath.exists():
            print("[5] 交付物措辞自检              UNKNOWN（文件不存在：%s）" % dpath)
            verdicts.append("UNKNOWN")
        else:
            text = dpath.read_text(encoding="utf-8")
            flat = _normalize(text)
            violations, exempted = scan_forbidden(text)
            miss = [msg for phrase, _iid, msg in REQUIRED_SECTIONS if _normalize(phrase) not in flat]
            state = "PASS" if not violations and not miss else "FAIL"
            print("[5] 交付物措辞自检              %s" % state)
            for lineno, phrase, msg in violations:
                print("    ❌ 第 %d 行出现禁语「%s」：%s" % (lineno, phrase, msg))
            for lineno, phrase, msg in exempted:
                print("    ⚪ 第 %d 行引用禁语「%s」（含否定标记，按引用放过，请人工扫一眼）" % (lineno, phrase))
            for msg in miss:
                print("    ❌ 缺必需段：%s" % msg)
            verdicts.append(state)
    else:
        print("[5] 交付物措辞自检              UNKNOWN（未提供 --deliverable）")
        verdicts.append("UNKNOWN")

    print("[6] 统计结论是否带阳性对照      UNKNOWN（人工确认：注入/置换是否能看见已知信号）")
    verdicts.append("UNKNOWN")
    print("[7] 是否存在未登记却被当既定前提 UNKNOWN（人工确认：新增事实是否已进台账）")
    verdicts.append("UNKNOWN")

    print("")
    if "FAIL" in verdicts:
        print("⛔ NO-GO：先修 FAIL 项，不得声称已完成。")
        return 2
    if "UNKNOWN" in verdicts:
        print("⚠️ GO(条件)：机械项全 PASS，但有 %d 项 UNKNOWN —— 必须逐条人工确认后才能说「完成」。" % verdicts.count("UNKNOWN"))
        return 0
    print("✅ GO：机械项全 PASS。")
    return 0


def cmd_set_status(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    """改指示状态。SUPERSEDED 必须指明被谁覆盖，并自动回填对方的 supersedes。

    ⛔ 存在此命令的唯一理由是「状态只能由结构化操作改变」：手改 JSON 容易只改一边，
    造成「A 说被 B 覆盖、B 不知道覆盖了 A」的半截覆盖关系。
    """
    by_id = {e["id"]: e for e in doc["instructions"]}
    target = by_id.get(args.id)
    if target is None:
        raise SystemExit("❌ 不存在的指示：%s" % args.id)
    if args.status not in STATUSES:
        raise SystemExit("❌ 非法状态 %r，允许 %s" % (args.status, STATUSES))

    if args.status == "SUPERSEDED":
        if not args.superseded_by:
            raise SystemExit("❌ 置 SUPERSEDED 必须给 --superseded-by")
        successor = by_id.get(args.superseded_by)
        if successor is None:
            raise SystemExit("❌ superseded-by 指向不存在的 %s" % args.superseded_by)
        if successor["id"] == target["id"]:
            raise SystemExit("❌ 不能自我覆盖")
        target["superseded_by"] = successor["id"]
        refs = list(successor.get("supersedes") or [])
        if target["id"] not in refs:
            refs.append(target["id"])
        successor["supersedes"] = refs
    elif args.superseded_by:
        raise SystemExit("❌ --superseded-by 只能与 SUPERSEDED 一起用")

    old = target.get("status")
    target["status"] = args.status
    errors: list[str] = []
    for entry in doc["instructions"]:
        _validate_entry(entry, doc, errors)
    if errors:
        print("❌ 校验失败，未写入：")
        for err in errors:
            print("   - %s" % err)
        return 1
    save_ledger(doc, Path(args.ledger))
    print("✅ %s：%s → %s" % (args.id, old, args.status))
    if args.status == "SUPERSEDED":
        print("   已回填 %s.supersedes += %s" % (args.superseded_by, args.id))
    return 0


def cmd_export_md(args: argparse.Namespace, doc: dict[str, Any]) -> int:
    lines = [
        "# 客户指示台账（人读版）",
        "",
        "> 本文件由 `scripts/ai_instruction_ledger.py export-md` 生成，**请勿手改**。",
        "> 机器真源：`config/client_instruction_ledger.json`。",
        "> 更新时间：%s" % _now_iso(),
        "",
        "## 总表",
        "",
        "| ID | 日期 | 类型 | 状态 | 作用域 | 标题 |",
        "|---|---|---|---|---|---|",
    ]
    for entry in doc["instructions"]:
        lines.append(
            "| %s | %s | %s | %s | %s | %s |"
            % (
                entry["id"],
                entry["date"],
                entry["kind"],
                entry["status"],
                entry.get("scope", ""),
                entry["title"],
            )
        )
    lines += ["", "## 逐条解读", ""]
    for entry in doc["instructions"]:
        lines.append("### %s %s（%s，%s）" % (entry["id"], entry["title"], entry["date"], entry["status"]))
        lines.append("")
        lines.append("- **原文**：%s" % entry["verbatim"])
        lines.append("- **解读**：%s" % entry["decoded"])
        if entry.get("checklist"):
            lines.append("- **必做检查**：")
            for item in entry["checklist"]:
                lines.append("  - %s" % item)
        if entry.get("superseded_by"):
            lines.append("- **已被覆盖**：%s" % entry["superseded_by"])
        lines.append("")

    out = Path(args.out) if args.out else DEFAULT_MD
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    print("✅ 已导出：%s（%d 条）" % (out, len(doc["instructions"])))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="客户指示台账工具")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER), help="台账路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="列出指示")
    p_list.add_argument("--active", action="store_true", help="只看 ACTIVE")
    p_list.add_argument("--scope", default=None)

    p_match = sub.add_parser("match", help="重复指示查重")
    p_match.add_argument("text")
    p_match.add_argument("--top", type=int, default=3)
    p_match.add_argument("--threshold", type=float, default=0.35)

    p_add = sub.add_parser("add", help="登记新指示")
    p_add.add_argument("--file", required=True)

    sub.add_parser("conflicts", help="冲突扫描")
    sub.add_parser("lint", help="台账校验")

    p_status = sub.add_parser("set-status", help="改指示状态")
    p_status.add_argument("id")
    p_status.add_argument("status")
    p_status.add_argument("--superseded-by", default=None)

    p_gate = sub.add_parser("gate", help="交付前门禁")
    p_gate.add_argument("--task", required=True)
    p_gate.add_argument("--deliverable", default=None)

    p_md = sub.add_parser("export-md", help="导出人读版")
    p_md.add_argument("--out", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    doc = load_ledger(Path(args.ledger))
    handlers = {
        "list": cmd_list,
        "match": cmd_match,
        "add": cmd_add,
        "conflicts": cmd_conflicts,
        "lint": cmd_lint,
        "set-status": cmd_set_status,
        "gate": cmd_gate,
        "export-md": cmd_export_md,
    }
    return handlers[args.cmd](args, doc)


if __name__ == "__main__":
    sys.exit(main())
