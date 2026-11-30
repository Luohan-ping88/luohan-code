#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OC 真实 apply 闭环离线巡检脚本（gated / 默认 dry-run / 零生产变更）。

用途：
  在离线（非生产主链）环境跑 OC「学会变/调/用」的「用」闭环，验证双门 + 开关纪律：
    - 默认 dry-run（apply_enabled=False）：只评估、绝不写台账、绝不改生产预测；
    - 即便显式 --apply，也只在双门皆 VERDICT_EDGE 且 OC_APPLY_ENABLED 开启时，
      才把已批准晋升追加到 logs/oc_promotion_ledger.jsonl（可回滚审计台账），
      仍不直接改任何生产 pkl / 预测文件。

铁律：
  - 本脚本不 import monitor.pl5_guard / monitor.pl5_keepalive；
  - 默认运行对生产零写入（**结构化校验** applied 计数恒为 0 且台账未被新建）；
  - --apply 仍受 OC_APPLY_ENABLED 全局开关与双门双重约束，不会静默改预测；
  - report/bus 每轮**覆盖写**，故另追加一行紧凑历史（``oc_apply_report_history.jsonl``，
    位于 ``--out``）供跨轮 diff —— 免去「先 cp 快照再跑」的手工补丁。历史写失败 ⇒ rc=3，**不静默**。

退出码契约（ADR-05）：
  0 = 全绿；2 = 零写回违约（红线，优先级最高）；3 = 巡检自身产物落盘/持久化失败。
  上层 cron / 告警只需判 rc != 0，无需解析 stdout。
  注意：零写回校验**不使用 assert**（`python -O` 会剥离 assert，导致校验静默失效）。

用法：
  python scripts/run_oc_apply.py                      # 默认 dry-run，零变更
  python scripts/run_oc_apply.py --apply              # 允许写审计台账（仍受双门+全局开关约束）
  python scripts/run_oc_apply.py --actuators regime,regret
  python scripts/run_oc_apply.py --effect-data eq.json   # 提供预组装的 effect_data 映射
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.observability import (  # noqa: E402
    OC_APPLY_ENABLED,
    OcBus,
    OcStateBuilder,
    apply_promotion,
    collect_learning_actuators,
    load_effect_data_provider,
)


def resolve_apply_enabled(cli_apply: bool) -> bool:
    """CLI ``--apply`` **只能叠加**在代码级全局开关之上，不得绕过。

    ``OC_APPLY_ENABLED`` 是「禁静默改预测」的最终闸门（设计红线：不得以"让闭环跑通"
    为由放开）。此前本脚本把 ``--apply`` 直接当 effective 开关传入，
    既与脚本自报的 ``apply_enabled(实际)=args.apply and OC_APPLY_ENABLED`` 相矛盾，
    也让 CLI 成为一个静默后门 —— 现改为两者取与。
    """
    return bool(cli_apply and OC_APPLY_ENABLED)


#: 审计台账相对路径（零写回校验的观测对象；与 oc_control._write_back_actuator 对齐）
LEDGER_REL = Path("logs") / "oc_promotion_ledger.jsonl"

#: W1 追加式历史留存（每轮一行紧凑摘要，供跨轮 diff —— 免去「先 cp 快照再跑」的手工补丁）。
#: 输出到 ``--out`` 目录（**不得**内联绝对/生产路径，否则测试会踩 O-8 生产零写入哨兵）；
#: 与台账 ``LEDGER_REL`` 不同路径 ⇒ 与零写回校验**解耦**，不影响 applied 判据。
HISTORY_REL = Path("oc_apply_report_history.jsonl")
_HISTORY_SCHEMA_VERSION = 1


def _utc_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _history_record(run_id, rc, apply_decisions, *, provider, apply_enabled, generated_at) -> dict:
    """构造本轮历史行（紧凑、机器可读；**不含**任何写回判定）。"""
    per = {}
    for name, res in (apply_decisions or {}).items():
        d = res.get("detail") or {}
        pw = d.get("power") or {}
        per[name] = {
            "double_gate_passed": bool(res.get("double_gate_passed")),
            "applied": bool(res.get("applied")),
            "blocked_by": res.get("blocked_by"),
            "overall": (d.get("classification") or {}).get("overall"),
            # W2：门二候选覆盖度（不适用 / 未接线 / 瞬时无数据 / 已接线）
            "gate2_status": res.get("gate2_status") or d.get("gate2_status"),
            "gate1_mde": pw.get("gate1_mde"),
            "gate2_mde": pw.get("gate2_mde"),
            "gate2_mde_basis": pw.get("gate2_mde_basis"),
            "n_nonzero": pw.get("n_nonzero"),
            "admission_verdict": (d.get("admission_gate") or {}).get("verdict"),
        }
    return {
        "schema_version": _HISTORY_SCHEMA_VERSION,
        "run_id": run_id,
        "ts_iso": generated_at,
        "rc": int(rc),
        "provider": provider,
        "apply_enabled": bool(apply_enabled),
        "n_actuators": len(per),
        "n_passed": sum(1 for v in per.values() if v["double_gate_passed"]),
        "applied_count": sum(1 for v in per.values() if v["applied"]),
        "per_actuator": per,
    }


def _zero_write_violations(applied_count, ledger_path, ledger_size_before) -> list:
    """未生效模式下的零写回纪律校验（纯函数、可单测、**不依赖 assert**）。

    ADR-05：原先用 ``assert applied_count == 0`` 兜底，``python -O`` 会整行剥离 assert
    ⇒ 校验静默失效但仍打印「通过」（假绿）。改为显式分支 + 非零退出码，并把判据抽成
    纯函数以便单测。

    双重判据（返回违规清单；空列表 = 通过）：
      ① 写回计数非零；
      ② 台账相对运行前**被新建 / 被追加（字节数变化）/ 被删除**
         —— 防「计数漏算但文件已落盘或被追加」这类纵深削弱。
    ``ledger_size_before``：运行前台账字节数；``None`` = 运行前不存在。
    """
    violations: list = []
    if int(applied_count) != 0:
        violations.append(f"applied_count={applied_count} != 0（未生效模式出现写回）")
    p = Path(ledger_path)
    size_now = p.stat().st_size if p.exists() else None
    if ledger_size_before is None:
        if size_now is not None:
            violations.append(f"台账被新建：{p}（{size_now} B）")
    elif size_now is None:
        violations.append(f"台账被删除：{p}（运行前 {ledger_size_before} B）")
    elif size_now != int(ledger_size_before):
        violations.append(f"台账被改动：{p}（{ledger_size_before} B → {size_now} B）")
    return violations


def _load_effect_data(path):
    if not path:
        return {}
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception as e:
        _emit(f"[WARN] 无法读取 --effect-data {path}: {e}", file=sys.stderr)
        return {}


_RAW_PRINT = print  # 内置输出原始引用，作为编码回退的最终落点（避免回退路径递归）


def _emit(*args, **kwargs) -> None:
    """控制台输出统一入口（编码安全，不改任何业务逻辑）。

    根因（2026-11-09 复检实锤）：主链 ``oc_decision_sweep`` 是 import 后**同进程**
    调用本模块 ``main()``，stdout 继承 Windows 控制台 GBK 编码；展示文案含
    emoji 时内置输出直接抛 UnicodeEncodeError，整个双门巡检被上层 except 吞成
    「学习写回双门巡检失败(非阻断)」，``apply_gate_rc`` 恒为 None ⇒ A1 接线从未跑完。

    这里只对**不可编码字符**做 backslashreplace 回退：正常 UTF-8 环境输出逐字不变，
    GBK 环境把不可编码字符转义为 ASCII 后重发。退出码、写盘、双门判据一律不变。
    """
    try:
        _RAW_PRINT(*args, **kwargs)
    except UnicodeEncodeError:
        safe = tuple(
            a.encode("gbk", "backslashreplace").decode("gbk") if isinstance(a, str) else a
            for a in args
        )
        _RAW_PRINT(*safe, **kwargs)


def main(argv=None):
    ap = argparse.ArgumentParser(description="OC apply 闭环离线巡检（默认 dry-run）")
    ap.add_argument("--repo", default=str(_ROOT), help="仓库根目录（默认脚本上级目录）")
    ap.add_argument("--out", default=None, help="巡检输出目录（默认 <repo>/logs/oc_apply）")
    ap.add_argument("--actuators", default="", help="逗号分隔的执行器名；缺省=全部学习执行器")
    ap.add_argument("--effect-data", default="", help="预组装 effect_data 映射 {actuator: {pairs, paired_diffs}}")
    ap.add_argument("--provider", default="null", choices=["null", "file", "prod"],
                    help="effect_data 来源：null=恒空(默认零变更) / file=轻量只读(门一真实) / prod=生产接线(门二真实回测,较重)")
    ap.add_argument("--apply", action="store_true", help="双门 EDGE 即自动生效（晋升台账+产物落盘；仍受双门+全局开关约束）")
    ap.add_argument("--anti-conservative", action="store_true",
                    help="声明上游 gate_health=anti_conservative（门偏松）：该态 EDGE 不可信，恒不写台账")
    ap.add_argument("--gate-health", default="",
                    help="上游 noninferiority_gate 校准诊断标签（calibrated/conservative/"
                         "structurally_unreachable/anti_conservative/not_applicable_effect_nonzero）；"
                         "缺省=未提供（不影响放行，仅影响只读分类标注口径）")
    args = ap.parse_args(argv)

    repo = Path(args.repo)
    out = Path(args.out) if args.out else repo / "logs" / "oc_apply"
    out.mkdir(parents=True, exist_ok=True)

    bus = OcBus(out / "oc_apply_bus.jsonl", mode="w")
    builder = OcStateBuilder(out)

    _emit("=" * 78)
    _emit("OC 真实 apply 闭环离线巡检")
    _emit(f"  仓库根 : {repo}")
    _emit(f"  输出目录 : {out}")
    apply_enabled = resolve_apply_enabled(args.apply)
    _emit(f"  全局开关 OC_APPLY_ENABLED = {OC_APPLY_ENABLED}")
    _emit(f"  本次 apply_enabled(实际) = {apply_enabled}（--apply 只能叠加，不能绕过全局开关）")
    _emit("=" * 78)

    findings = collect_learning_actuators(bus, builder, repo)
    # dead_code 是扫描结果而非真实执行器，排除出 apply 循环
    actuators = [k for k in findings.keys() if k != "dead_code"]
    if args.actuators:
        wanted = {a.strip() for a in args.actuators.split(",") if a.strip()}
        actuators = [a for a in actuators if a in wanted]

    effect_data_map = _load_effect_data(args.effect_data)
    provider = load_effect_data_provider(repo, kind=args.provider) if args.provider in ("file", "prod") else None

    rows = []
    applied_count = 0
    ledger_path = repo / LEDGER_REL
    # F2：行为校验前置快照（字节数；None = 运行前不存在）——比"存在性"更强，可捕获追加
    ledger_size_before = ledger_path.stat().st_size if ledger_path.exists() else None
    for name in actuators:
        if provider is not None:
            pairs = provider.pairs(name)
            if args.provider == "prod" and hasattr(provider, "paired_diffs_full"):
                diffs = provider.paired_diffs_full(name)   # 重活（>15min）
            else:
                diffs = provider.paired_diffs(name)        # 廉价（raw 重组）
            effect_data = {"pairs": pairs, "paired_diffs": diffs} if (pairs or diffs) else {}
        else:
            effect_data = effect_data_map.get(name) or {}
        # W2：门二候选覆盖度（由 provider.paired_diffs 写入；null/file provider 均有该属性）
        g2_status = getattr(provider, "last_gate2_status", None) if provider is not None else None
        g2_reason = getattr(provider, "last_gate2_reason", None) if provider is not None else None
        res = apply_promotion(
            actuator=name,
            effect_data=effect_data,
            repo_root=repo,
            apply_enabled=apply_enabled,
            anti_conservative=bool(args.anti_conservative),
            gate_health=(str(args.gate_health or "").strip().lower() or None),
            gate2_status=g2_status,
            gate2_reason=g2_reason,
            bus=bus,
            builder=builder,
        )
        passed = res.get("double_gate_passed")
        applied = res.get("applied")
        applied_count += int(bool(applied))
        rows.append((name, passed, res.get("apply_enabled"), applied,
                     (res.get("detail") or {}).get("signal_gate"),
                     (res.get("detail") or {}).get("admission_gate")))
        _emit(f"- {name:20s} 双门通过={passed}  apply_enabled={res.get('apply_enabled')}  "
              f"applied={applied}  gate2_status={res.get('gate2_status')}")

    # ── 产物写回通道自动评估+执行（2026-11-08 客户令「智能决策为主，无需客户拍板」）──
    # 4 个候选产物走「实时双门 → EDGE ⇒ 自动落盘生产产物(proposed 驱动, .ocbak 可回退)」。
    # 全程无人工环节；未过门（i.i.d. 稳态）⇒ 零生产变更，诚实留痕。
    try:
        from src.core.observability import oc_learning_writeback as _wback

        for _art in _wback.CANDIDATE_ARTIFACTS:
            _r = _wback.evaluate_and_execute(
                _art, repo, apply_enabled=apply_enabled, provider=provider,
                anti_conservative=bool(args.anti_conservative),
                gate_health=(str(args.gate_health or "").strip().lower() or None),
                bus=bus, builder=builder,
            )
            applied_count += int(bool(_r.get("applied")))
            if _r.get("evaluated"):
                rows.append((_art, _r.get("double_gate_passed"), apply_enabled,
                             _r.get("applied"), None, None))
                _emit(f"- [写回通道] {_art:24s} 提案={'有' if _r.get('had_proposal') else '无'}  "
                      f"双门通过={_r.get('double_gate_passed')}  applied={_r.get('applied')}  "
                      f"生产落盘={_r.get('production_applied')}")
            else:
                _emit(f"- [写回通道] {_art:24s} 跳过({_r.get('reason') or _r.get('error')})")
        # 防重复：collect_learning_actuators 扫 logs/ 产物，与 models/ 候选天然不相交
        # （如未来相交，phase-1 与 phase-2 各自的 apply_promotion 独立判门，台账可分辨）
    except Exception as _wb_exc:
        _emit(f"[WARN] 写回通道评估异常（非阻断，sweep 继续）: {type(_wb_exc).__name__}:{_wb_exc}",
              file=sys.stderr)

    # ── 落盘（F3：失败不得静默；巡检自身产物不可信 ⇒ 退出码 3）────────────────
    rc_persist = 0
    try:
        bus.flush()
    except Exception as e:
        _emit(f"[FAIL] bus.flush() 落盘失败：{e!r}", file=sys.stderr)
        rc_persist = 3
    try:
        (out / "oc_apply_report.json").write_text(
            json.dumps(builder.gates.get("apply_decisions", {}), ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
    except Exception as e:
        _emit(f"[FAIL] oc_apply_report.json 落盘失败：{e!r}", file=sys.stderr)
        rc_persist = 3

    # ── W1：追加式历史留存（跨轮可比；与台账 / 零写回校验**解耦**）────────────
    run_id = uuid.uuid4().hex[:12]
    generated_at = _utc_iso()
    try:
        rec = _history_record(
            run_id, rc_persist, builder.gates.get("apply_decisions", {}),
            provider=args.provider, apply_enabled=apply_enabled, generated_at=generated_at,
        )
        with (out / HISTORY_REL).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception as e:
        _emit(f"[FAIL] 历史留存落盘失败：{e!r}", file=sys.stderr)
        rc_persist = 3

    _emit("-" * 78)
    _emit(f"学习执行器总数 : {len(actuators)}")
    _emit(f"双门通过数     : {sum(1 for r in rows if r[1])}")
    _emit(f"实际写回(台账) : {applied_count}")
    _emit(f"全局开关       : {OC_APPLY_ENABLED}")
    if not apply_enabled:
        # 零变更纪律校验：显式分支 + 非零退出码（**不用 assert** —— python -O 会剥离 assert）
        violations = _zero_write_violations(applied_count, ledger_path, ledger_size_before)
        if violations:
            _emit("❌ 未生效模式出现写回，违反零变更纪律！", file=sys.stderr)
            for m in violations:
                _emit(f"   - {m}", file=sys.stderr)
            return 2                      # 2 = 零写回违约（红线，优先级高于 3）
        why = "dry-run" if not args.apply else "全局开关 OC_APPLY_ENABLED=False"
        _emit(f"✅ 零变更纪律校验通过：{why} ⇒ 无任何写回（生产预测/台账均未改动）。")
        if args.apply:
            _emit("ℹ️  已指定 --apply，但代码级全局开关未开启 ⇒ 不写台账（红线：禁止绕过开关）。")
    else:
        _emit("ℹ️  --apply 模式：双门通过者自动生效（晋升台账 + 产物落盘，proposed 驱动可回退；"
              "2026-11-08 客户令：智能决策为主，无人工确认环节）。")
    _emit("=" * 78)
    return rc_persist                    # 3 = 巡检产物落盘失败；0 = 全绿


if __name__ == "__main__":
    raise SystemExit(main())
