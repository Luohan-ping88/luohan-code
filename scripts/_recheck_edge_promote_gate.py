"""只读工具（默认）：edge_promote 开闸时机自动判定（预注册规则，防 p-hacking）。

背景（2026-10-19 客户授权）：
    M2 方向卡准入影子（任务21 direction_admission_shadow）默认 edge_promote=false。
    客户指令：「唯一待您未来拍板的是 edge_promote 开闸时机（等影子 EDGE 数据）。
    这一条需写进 PL5 日循环每日 06:20 复检，让人工智能自行判定开闸时机。」
    ⇒ 开闸判定规则**全部预注册固化在本脚本**，复检 AI 只执行不裁量，
      杜绝逐日主观漂移与 p-hacking。规则变更属门限设计，须客户拍板另立项。

数据源（全部只读）：
    影子台账  logs/oc_decisions/admission_shadow/<YYYYMMDD>.jsonl
              （任务21 逐日追加，schema oc.m2_admission_shadow/1.0）
    本工具台账 logs/oc_decisions/edge_promote_gate.jsonl
              （状态变更史：EVAL 仅在 verdict 变化时追加；OPEN/CLOSE 必记）
    config    config/scheduler_config_v8.json :: direction_admission_shadow.edge_promote

预注册开闸规则（R1-R6 全过 -> OPEN_NOW）：
    R1 数据充分性   影子台账有效裁决 >= 30 条（max_cards=1/周期 ⇒ 最早约 30 天后）
    R2 EDGE 存在    存在 gate_verdict_shadow == "EDGE_DETECTED" 的行
    R3 显著性复核   该行 n_paired >= 50 且 fdr_q < 0.05 且 p_perm < 0.05
                    （显式数值复核，不信任 verdict 单字段，防上游语义漂移；
                      阈值对齐 src/core/self_learn_guidance/constants.py
                      N_MIN=50 / FDR_ALPHA=0.05，禁由实测值反推）
    R4 复现性       同 knob 的合格 EDGE 行出现在 >= 2 个不同周期（台账文件日期）
    R5 口径一致     最终候选 knob 的合格 EDGE 行 baseline_effective == "applied"
                    （与生产消费口径对齐；2026-10-19 治本：任务21 台账已双记
                      baseline/baseline_effective，本工具优先消费 effective，
                      旧行无该键时回退 baseline 意图值）
    R6 卫生间隔     距本工具台账最近一次状态变更(OPEN/CLOSE) >= 7 天（防振荡；
                      冷启动无台账时豁免）

对称撤销规则（仅当 config edge_promote=true 时评估）：
    C1 信号消失     自台账最近一次 OPEN 后新增有效裁决 >= 10 条且其中 EDGE == 0
                    -> CLOSE_NEEDED（--apply 时写回 false）
    C2 人工指令     （检测器外：人工直接改 config 后建议补记台账，否则 C1
                    观察基线缺失，从工具首次评估起算）

verdict：
    OPEN_NOW          R1-R6 全过（--apply 时写 config edge_promote=true）
    HOLD              R1 过但 R2-R5 存在未满足项（显式原因码，不猜、不放宽）
    INSUFFICIENT_DATA R1 不过（影子语料冷启动的正常态，非异常）
    CLOSE_NEEDED      已开闸且 C1 触发（--apply 时写回 false）

用法：
    python scripts/_recheck_edge_promote_gate.py            # 只读判定
    python scripts/_recheck_edge_promote_gate.py --apply    # 判定 + 执行动作

退出码：
    0 = 状态一致（CLOSED 且 HOLD/INSUFFICIENT_DATA；或 OPEN 且无撤销触发；
        或 --apply 成功落地）
    2 = 需要动作（OPEN_NOW / CLOSE_NEEDED 且未 --apply 或 --apply 失败）
    3 = 无法判定（config 缺失/解析失败、影子台账整体损坏、--apply 窗口拒绝）

安全护栏：
    --apply 仅允许在黑窗安全时段（05:30 <= 本地时刻 < 20:00，K-11）执行；
    写 config 前自动备份 config/scheduler_config_v8.json.bak_<ts>（K-12 后缀安全）；
    写后回读校验：仅 edge_promote 单键翻转、顶层键数不变、JSON 可解析。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config", "scheduler_config_v8.json")
SHADOW_DIR_PATH = os.path.join(ROOT, "logs", "oc_decisions", "admission_shadow")
GATE_LEDGER_PATH = os.path.join(
    ROOT, "logs", "oc_decisions", "edge_promote_gate.jsonl"
)

# ── 预注册阈值（对齐 src/core/self_learn_guidance/constants.py；禁由实测反推）──
MIN_RECORDS = 30          # R1 数据充分性
N_MIN_PAIRED = 50         # R3 样本量（= N_MIN）
ALPHA = 0.05              # R3 显著性（= FDR_ALPHA）
MIN_KNOB_DAYS = 2         # R4 复现性周期数
MIN_DAYS_SINCE_CHANGE = 7  # R6 卫生间隔
CLOSE_MIN_NEW_RECORDS = 10  # C1 撤销观察窗
APPLY_WINDOW = (5 * 3600 + 30 * 60, 20 * 3600)  # 05:30 - 20:00（K-11 黑窗内）

EDGE_VALUES = ("EDGE_DETECTED", "EDGE")
SHADOW_SCHEMA = "oc.m2_admission_shadow/1.0"
RE_DATE = re.compile(r"(\d{8})")


def _to_float(x):
    """宽容数值解析：None/脏值 -> None（不猜）。"""
    if x is None:
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load_shadow_rows(shadow_dir: str) -> tuple[list[dict], list[str], int]:
    """读全部影子台账行，附 source_date（取自文件名 YYYYMMDD）。

    Returns:
        (rows, errors, n_invalid)：rows = 有效行列表；errors = 不可解析文件名列表
        （整体损坏由调用方判 exit 3，单行脏数据跳过计数）；
        n_invalid = **被剔除的回退污染裁决条数**（fail-closed，不计入 R1）。

    ⛔【F1·2026-10-20】回退污染裁决不得进门控语料：预测走 HIGH-4 均匀分布回退时
    两侧结果恒等 ⇒ 配对差恒 0 ⇒ 会把"无数据"伪装成"无信号"。
    旧记录无 backtest_status 字段 ⇒ 视为有效（向后兼容，不改历史口径）。
    """
    rows: list[dict] = []
    errors: list[str] = []
    n_invalid = 0
    if not os.path.isdir(shadow_dir):
        return rows, errors, n_invalid
    for name in sorted(os.listdir(shadow_dir)):
        if not name.endswith(".jsonl"):
            continue
        m = RE_DATE.search(name)
        if not m:
            errors.append(name)
            continue
        day = m.group(1)
        path = os.path.join(shadow_dir, name)
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for ln in fh:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        obj = json.loads(ln)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if obj.get("schema_version") != SHADOW_SCHEMA:
                        continue
                    if not obj.get("gate_verdict_shadow"):
                        continue
                    if (
                        str(obj.get("backtest_status", "ok")).lower() == "invalid"
                        or obj.get("gate_verdict_shadow") == "INVALID_BACKTEST"
                    ):
                        n_invalid += 1
                        continue
                    obj["_source_date"] = day
                    rows.append(obj)
        except OSError as exc:
            errors.append("%s: %s" % (name, exc))
    return rows, errors, n_invalid


def load_gate_ledger(path: str) -> list[dict]:
    """读本工具台账（状态变更史）。缺失/空 -> []。"""
    if not os.path.isfile(path):
        return []
    out: list[dict] = []
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except OSError:
        return []
    return out


def _parse_ts(s) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s)).replace(tzinfo=None)
    except ValueError:
        return None


def _display_path(p: str) -> str:
    """相对 ROOT 的展示路径；跨盘符（Windows C:/F:）时退回绝对路径。"""
    try:
        return os.path.relpath(p, ROOT)
    except ValueError:
        return p


def evaluate(
    rows: list[dict],
    ledger: list[dict],
    config_edge_promote: bool,
    now: datetime | None = None,
) -> tuple[str, dict, list[str], dict]:
    """按预注册规则判定。

    Returns:
        (verdict, rules, reasons, evidence)
        rules: {"R1": bool, ..., "R6": bool, "C1": bool|None}
        reasons: HOLD/CLOSE 显式原因码（空 = 无）
        evidence: 汇总证据（进台账/打印）
    """
    now = now or datetime.now()
    rules: dict = {}
    reasons: list[str] = []

    # ── R1 数据充分性 ──
    rules["R1"] = len(rows) >= MIN_RECORDS
    if not rules["R1"]:
        verdict = "INSUFFICIENT_DATA"
        reasons.append(
            "R1: 有效裁决 %d/%d 条（影子语料积累中，max_cards=1/周期）"
            % (len(rows), MIN_RECORDS)
        )
        # R1 不过时不判 R2-R6（数据不足以支撑任何后续判定）
        evidence = {
            "n_records": len(rows),
            "n_edge_raw": sum(
                1 for r in rows if r.get("gate_verdict_shadow") in EDGE_VALUES
            ),
            "shadow_files_errors": 0,
        }
        return verdict, rules, reasons, evidence
    rules["R2"] = any(r.get("gate_verdict_shadow") in EDGE_VALUES for r in rows)

    # ── R2-R5 层层收窄：EDGE 行 -> 合格行（R3） -> 候选 knob（R4） -> 口径（R5）──
    edge_rows = [r for r in rows if r.get("gate_verdict_shadow") in EDGE_VALUES]
    qualified: list[dict] = []
    for r in edge_rows:
        n = r.get("n_paired")
        n = int(n) if isinstance(n, (int, float)) else -1
        fdr = _to_float(r.get("fdr_q"))
        pp = _to_float(r.get("p_perm"))
        if n >= N_MIN_PAIRED and fdr is not None and fdr < ALPHA \
                and pp is not None and pp < ALPHA:
            qualified.append(r)
    rules["R3"] = bool(qualified)

    knob_days: dict[str, set[str]] = {}
    for r in qualified:
        knob = str(r.get("knob") or r.get("card_id") or "?")
        knob_days.setdefault(knob, set()).add(r["_source_date"])
    candidate_knobs = {k for k, d in knob_days.items() if len(d) >= MIN_KNOB_DAYS}
    rules["R4"] = bool(candidate_knobs)

    rules["R5"] = any(
        _row_baseline(r) == "applied"
        and str(r.get("knob") or r.get("card_id") or "?") in candidate_knobs
        for r in qualified
    )

    # ── R6 卫生间隔（OPEN/CLOSE 状态变更）──
    changes = [
        _parse_ts(e.get("ts"))
        for e in ledger
        if e.get("event") in ("OPEN", "CLOSE")
    ]
    changes = [c for c in changes if c is not None]
    if changes:
        last = max(changes)
        gap = (now - last).total_seconds() / 86400.0
        rules["R6"] = gap >= MIN_DAYS_SINCE_CHANGE
        r6_note = "距上次状态变更 %.1f 天" % gap
    else:
        rules["R6"] = True  # 冷启动豁免
        r6_note = "无状态变更史（冷启动豁免）"

    if not (rules["R2"] and rules["R3"] and rules["R4"] and rules["R5"]):
        if not rules["R2"]:
            reasons.append(
                "R2: 影子台账 %d 条中 0 条 EDGE_DETECTED（无信号期的检验常态，非预设结论）"
                % len(rows)
            )
            # R2 不过时 R3-R5 无从谈起，标注为未评估
            for k in ("R3", "R4", "R5"):
                rules[k] = False if k not in rules else rules[k]
        else:
            if not rules["R3"]:
                reasons.append(
                    "R3: EDGE 行 %d 条中 0 条过显著性复核"
                    "（n_paired>=%d 且 fdr_q<%.2f 且 p_perm<%.2f）"
                    % (len(edge_rows), N_MIN_PAIRED, ALPHA, ALPHA)
                )
            elif not rules["R4"]:
                reasons.append(
                    "R4: 合格 EDGE 行未跨 >=%d 个周期（knob/日期: %s）"
                    % (
                        MIN_KNOB_DAYS,
                        "; ".join(
                            "%s=%d天" % (k, len(d))
                            for k, d in sorted(knob_days.items())[:5]
                        ),
                    )
                )
            elif not rules["R5"]:
                reasons.append(
                    "R5: 候选 knob（%s）无 baseline=applied 的合格 EDGE 行"
                    "（生产消费口径对齐缺失；可评估把 config "
                    "direction_admission_shadow.baseline 切到 applied 重积累）"
                    % ",".join(sorted(candidate_knobs)[:5])
                )
        verdict = "HOLD"
    elif not rules["R6"]:
        # R6 卫生间隔独立于 R2-R5 链：规则位已满足也不得在冷却期内开闸
        verdict = "HOLD"
        reasons.append(
            "R6: %s，未满 %d 天卫生间隔（防振荡）"
            % (r6_note, MIN_DAYS_SINCE_CHANGE)
        )
    else:
        verdict = "OPEN_NOW"

    # ── C1 对称撤销（仅已开闸时评估）──
    c1 = None
    if config_edge_promote:
        opens = [
            _parse_ts(e.get("ts"))
            for e in ledger
            if e.get("event") == "OPEN"
        ]
        opens = [o for o in opens if o is not None]
        if opens:
            since = max(opens)
            new_rows = [
                r for r in rows if _row_ts(r) and _row_ts(r) > since
            ]
            new_edges = [
                r for r in new_rows
                if r.get("gate_verdict_shadow") in EDGE_VALUES
            ]
            c1 = len(new_rows) >= CLOSE_MIN_NEW_RECORDS and not new_edges
            rules["C1"] = c1
            if c1:
                verdict = "CLOSE_NEEDED"
                reasons.append(
                    "C1: 自最近 OPEN(%s) 后新增裁决 %d 条且 EDGE=0（信号消失）"
                    % (since.date(), len(new_rows))
                )
            else:
                reasons.append(
                    "ⓘ 已开闸：OPEN(%s) 后新增裁决 %d 条/EDGE %d 条"
                    "（C1 观察窗 %d 条）"
                    % (since.date(), len(new_rows), len(new_edges),
                       CLOSE_MIN_NEW_RECORDS)
                )
        else:
            rules["C1"] = None
            reasons.append(
                "⚠️ config edge_promote=true 但台账无 OPEN 记录（疑人工开闸）；"
                "C1 观察基线自本次评估起算"
            )

    evidence = {
        "n_records": len(rows),
        "n_edge_raw": len(edge_rows),
        "n_qualified": len(qualified),
        "candidate_knobs": sorted(candidate_knobs)[:8],
        "knob_days": {
            k: len(d) for k, d in sorted(knob_days.items())[:8]
        },
        "r6_note": r6_note,
        "has_baseline_applied": any(
            _row_baseline(r) == "applied" for r in qualified
        ),
    }
    return verdict, rules, reasons, evidence


def _row_ts(r: dict) -> datetime | None:
    return _parse_ts(r.get("ts"))


def _row_baseline(r: dict) -> str:
    """行级生效口径：baseline_effective 优先（任务21 落盘的真实口径），
    缺省（旧行）回退 baseline 意图值。2026-10-19 治本 R5 盲点
    （applied 缺失回退 default 时旧行只记意图值致 R5 失真）。"""
    be = r.get("baseline_effective")
    if be:
        return str(be)
    return str(r.get("baseline") or "")


def _read_config_edge_promote() -> tuple[bool | None, int | None, str | None]:
    """读 config 当前 edge_promote 与顶层键数。失败 -> (None, None, err)。"""
    if not os.path.isfile(CONFIG_PATH):
        return None, None, "config 缺失: %s" % CONFIG_PATH
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        return None, None, "config 解析失败: %s" % exc
    cfg = data.get("direction_admission_shadow") or {}
    ep = cfg.get("edge_promote")
    if ep is None:
        return None, len(data), "config 缺 direction_admission_shadow.edge_promote 键"
    return (ep is True), len(data), None


def append_gate_ledger(path: str, record: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def write_config_edge_promote(new_val: bool) -> str:
    """备份 + 仅翻转 edge_promote 单键 + 回读校验。返回备份路径。

    ⛔ 绝不动其他键；顶层键数不变 + 回读值核对，任一不符即抛异常（半途不落盘：
    先写临时文件再 os.replace 原子替换）。
    """
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    _old_top = len(data)
    cfg = data.get("direction_admission_shadow")
    if not isinstance(cfg, dict):
        raise RuntimeError("direction_admission_shadow 节缺失/非 dict，拒绝写入")
    cfg["edge_promote"] = bool(new_val)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = CONFIG_PATH + ".bak_" + stamp
    with open(CONFIG_PATH, "rb") as fh:
        raw_before = fh.read()
    with open(bak, "wb") as fh:
        fh.write(raw_before)
    tmp = CONFIG_PATH + ".tmp_edgepromote"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    # 回读校验（临时文件上做，通过后才原子替换）
    with open(tmp, encoding="utf-8") as fh:
        check = json.load(fh)
    if len(check) != _old_top:
        os.remove(tmp)
        raise RuntimeError("顶层键数变化 %d -> %d，拒绝写入" % (_old_top, len(check)))
    got = (check.get("direction_admission_shadow") or {}).get("edge_promote")
    if got is not bool(new_val):
        os.remove(tmp)
        raise RuntimeError("回读 edge_promote=%r != 期望 %r，拒绝写入" % (got, new_val))
    os.replace(tmp, CONFIG_PATH)
    return bak


def _in_apply_window(now: datetime) -> bool:
    sec = now.hour * 3600 + now.minute * 60 + now.second
    return APPLY_WINDOW[0] <= sec < APPLY_WINDOW[1]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="edge_promote 开闸时机判定（预注册规则）")
    ap.add_argument("--apply", action="store_true",
                    help="verdict 需要动作时实际写 config（默认只读）")
    ap.add_argument("--no-ledger", action="store_true",
                    help="不写本工具台账（诊断用；正常复检勿用）")
    args = ap.parse_args(argv[1:])
    now = datetime.now()

    print("[E-PG] edge_promote 开闸时机判定（预注册 R1-R6 + C1）")
    cur, _n_top, err = _read_config_edge_promote()
    if cur is None:
        print("       判定     : 无法判定（%s）" % err)
        return 3
    print("       config edge_promote 当前值 : %s" % cur)

    rows, src_errors, n_invalid = load_shadow_rows(SHADOW_DIR_PATH)
    if src_errors:
        print("       ⚠️ %d 个影子台账文件名异常/读取失败: %s"
              % (len(src_errors), "; ".join(src_errors[:3])))
    if n_invalid:
        print("       ⛔ 剔除 %d 条回退污染裁决（backtest_status=invalid，不计入 R1）" % n_invalid)
    ledger = load_gate_ledger(GATE_LEDGER_PATH)
    verdict, rules, reasons, evidence = evaluate(rows, ledger, cur, now)
    evidence["n_invalid"] = n_invalid

    print("       影子台账  : %d 条有效裁决（%s）"
          % (evidence.get("n_records", 0), SHADOW_DIR_PATH))
    if evidence.get("n_records", 0) >= MIN_RECORDS:
        print("       规则      : R1✓ R2=%s R3=%s R4=%s R5=%s R6=%s%s"
              % (
                  "✓" if rules.get("R2") else "✗",
                  "✓" if rules.get("R3") else "✗",
                  "✓" if rules.get("R4") else "✗",
                  "✓" if rules.get("R5") else "✗",
                  "✓" if rules.get("R6") else "✗",
                  " C1=%s" % rules.get("C1") if "C1" in rules else "",
              ))
        if evidence.get("knob_days"):
            print("       EDGE 复核 : 原始 EDGE %d 条 -> 合格 %d 条；knob/周期数: %s"
                  % (evidence.get("n_edge_raw", 0), evidence.get("n_qualified", 0),
                     ", ".join("%s=%d" % kv for kv in evidence["knob_days"].items())))
    for rs in reasons:
        print("       %s" % rs)
    print("       判定     : %s" % verdict)

    # ── 台账留痕（EVAL 仅在 verdict 变化时追加；OPEN/CLOSE 必记）──
    last_eval_verdict = None
    for e in ledger:
        if e.get("event") == "EVAL":
            last_eval_verdict = e.get("verdict")
    if not args.no_ledger and verdict != last_eval_verdict:
        append_gate_ledger(GATE_LEDGER_PATH, {
            "schema_version": "oc.edge_promote_gate/1.0",
            "ts": now.isoformat(),
            "event": "EVAL",
            "verdict": verdict,
            "config_edge_promote": cur,
            "reasons": reasons,
            "rules": rules,
            "evidence": evidence,
        })

    if verdict in ("HOLD", "INSUFFICIENT_DATA"):
        return 0  # CLOSED 且一致：无动作
    if verdict == "OPEN_NOW":
        if cur is True:
            print("       状态     : 已开闸且 R1-R6 持续满足（一致性确认）")
            return 0
        if not args.apply:
            print("       动作     : 需要开闸（加 --apply 执行；写前自动备份 config）")
            return 2
        return _do_apply("OPEN", True, verdict, rules, reasons, evidence, now, args)
    if verdict == "CLOSE_NEEDED":
        if cur is False:
            print("       状态     : 已关闸且 C1 满足（一致性确认，无需动作）")
            return 0
        if not args.apply:
            print("       动作     : 需要撤销（加 --apply 执行；写前自动备份 config）")
            return 2
        return _do_apply("CLOSE", False, verdict, rules, reasons, evidence, now, args)
    print("       判定     : 无法判定（未知 verdict %s）" % verdict)
    return 3


def _do_apply(
    event: str,
    new_val: bool,
    verdict: str,
    rules: dict,
    reasons: list[str],
    evidence: dict,
    now: datetime,
    args,
) -> int:
    if not _in_apply_window(now):
        print("       动作     : ❌ --apply 被窗口护栏拒绝"
              "（仅 05:30-20:00 允许，当前 %s；K-11 黑窗 22:00→次日 20:15）"
              % now.strftime("%H:%M:%S"))
        return 3
    try:
        bak = write_config_edge_promote(new_val)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        print("       动作     : ❌ 写 config 失败（生产未变）: %s" % exc)
        return 2
    print("       动作     : ✅ %s 已落地 edge_promote=%s（备份 %s）"
          % (event, new_val, _display_path(bak)))
    if not args.no_ledger:
        append_gate_ledger(GATE_LEDGER_PATH, {
            "schema_version": "oc.edge_promote_gate/1.0",
            "ts": now.isoformat(),
            "event": event,
            "verdict": verdict,
            "config_edge_promote_before": not new_val,
            "config_edge_promote_after": new_val,
            "reasons": reasons,
            "rules": rules,
            "evidence": evidence,
            "config_backup": _display_path(bak),
        })
    print("       生效     : 下一周期 22:00 主链新进程加载 config（任务21 晋升通道激活）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
