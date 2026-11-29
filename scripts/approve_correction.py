#!/usr/bin/env python
"""校正建议人工批准 CLI（方案A 消费闭环·2026-09-27）。

correction_advisory 的影子铁律：系统绝不自动落地（auto_apply 跳过）。
本 CLI 是人工拍板的唯一入口：批准后写 logs/applied_corrections.json，
预测器下次 predict 在 p_final 定稿后对指定 (位置,数字) 做有界回拉向 10% 公平基线
（修模型自身系统性偏置，非赌彩票）。幅度封顶/到期期号/kill-switch 由
config/scheduler_config_v8.json 的 self_learn_health 节控制。

用法:
  python scripts/approve_correction.py --list                       # 列待批准建议
  python scripts/approve_correction.py --id SUG-xxx --dry-run       # 预览将写入什么（不落盘）
  python scripts/approve_correction.py --id SUG-xxx                 # 批准落地
  python scripts/approve_correction.py --show                       # 查看当前生效校正
  python scripts/approve_correction.py --revoke --position wan --digit 7 --direction up
                                                                    # 撤销生效校正（删条目即还原）

退出码: 0=成功 / 1=未找到或失败。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SUGGESTION_HISTORY_PATH = ROOT / "models" / "suggestion_history.json"
CORRECTIONS_PATH = ROOT / "logs" / "applied_corrections.json"


def _load_suggestions() -> list[dict]:
    """读建议历史（兼容 list / dict(suggestions) 两种格式），失败置空。"""
    try:
        raw = json.loads(SUGGESTION_HISTORY_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"[提示] 建议历史不存在: {SUGGESTION_HISTORY_PATH}")
        print("（correction_advisory 由日循环优化步产出；今晚 22:00 后重试）")
        return []
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        print(f"[错误] 建议历史读取失败: {exc}")
        return []
    if isinstance(raw, dict):
        return raw.get("suggestions", []) or []
    return raw or []


def cmd_list(_args: argparse.Namespace) -> int:
    sugs = _load_suggestions()
    ca = [r for r in sugs if isinstance(r, dict) and r.get("category") == "correction_advisory"]
    pending = [r for r in ca if r.get("status") == "pending"]
    applied = [r for r in ca if r.get("status") == "applied"]
    if not ca:
        print("当前无 correction_advisory 记录（等待日循环优化步产出）。")
        return 0
    print(f"correction_advisory 共 {len(ca)} 条：待批准 {len(pending)} / 已批准 {len(applied)}")
    if pending:
        print("\n== 待批准（按列出顺序即建议队列顺序）==")
        for r in pending:
            sm = r.get("source_metrics") or {}
            print(
                f"  [{r.get('id')}] {sm.get('position')}位 digit{sm.get('digit')} {sm.get('direction')}"
                f"  σ={sm.get('sigma')}  有效持续≈{sm.get('approx_persistence_draws')}期"
                f"  尺度{sm.get('confirmed_scales')}"
            )
            print(f"      动作: {sm.get('recommended_action')}")
            print(f"      批准: python scripts/approve_correction.py --id {r.get('id')} --dry-run")
    if applied:
        print("\n== 已批准 ==")
        for r in applied[-5:]:
            print(f"  [{r.get('id')}] applied_at={r.get('applied_at')}")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    from src.core.self_learning import SelfLearningSystem

    sl = SelfLearningSystem()
    target = next(
        (
            r
            for r in reversed(sl.suggestion_history)
            if r.get("id") == args.id and r.get("category") == "correction_advisory"
        ),
        None,
    )
    if target is None:
        print(f"[错误] 未找到 correction_advisory 建议: id={args.id}（用 --list 查看）")
        return 1
    result = sl.apply_suggestion(
        suggestion_id=args.id, dry_run=bool(args.dry_run), human_approved=True
    )
    print(result.get("message", "(无消息)"))
    if result.get("applied"):
        pu = result.get("params_updated") or {}
        print(
            f"  条目: {pu.get('position')}位 digit{pu.get('digit')} {pu.get('direction')}"
            f"  幅度封顶={pu.get('magnitude_cap')}  到期期号={pu.get('expires_period')}"
        )
        print(f"  产物: {CORRECTIONS_PATH}（预测器下次 predict 读取生效；撤销用 --revoke）")
        return 0
    return 1


def cmd_show(_args: argparse.Namespace) -> int:
    if not CORRECTIONS_PATH.exists():
        print(f"当前无生效校正（{CORRECTIONS_PATH} 不存在）→ 预测零影响。")
        return 0
    try:
        data = json.loads(CORRECTIONS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        print(f"[错误] 校正产物读取失败: {exc}")
        return 1
    corrs = data.get("corrections") or []
    if not corrs:
        print("当前无生效校正（产物存在但为空）→ 预测零影响。")
        return 0
    from src.core.utils.data_period import read_latest_period

    cur = read_latest_period(ROOT / "data" / "raw" / "pl5_history.txt")
    print(f"当前生效校正 {len(corrs)} 条（数据末尾期号: {cur}）:")
    for c in corrs:
        expired = (
            "【已过期·本次predict跳过】"
            if isinstance(c.get("expires_period"), int) and cur is not None and c["expires_period"] < cur
            else ""
        )
        print(
            f"  {expired}{c.get('position')}位 digit{c.get('digit')} {c.get('direction')}"
            f"  幅度封顶={c.get('magnitude_cap')}  到期={c.get('expires_period')}"
            f"  批准于={str(c.get('approved_at', ''))[:19]}"
        )
        print(f"      依据: {str(c.get('rationale', ''))[:80]}")
    return 0


def cmd_revoke(args: argparse.Namespace) -> int:
    if args.position is None or args.digit is None or args.direction is None:
        print("[错误] --revoke 需要同时给 --position / --digit / --direction")
        return 1
    if not CORRECTIONS_PATH.exists():
        print("[提示] 无生效校正产物，无需撤销。")
        return 0
    try:
        data = json.loads(CORRECTIONS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        print(f"[错误] 校正产物读取失败: {exc}")
        return 1
    corrs = data.get("corrections") or []
    kept = [
        c
        for c in corrs
        if not (
            c.get("position") == args.position
            and int(c.get("digit", -1)) == int(args.digit)
            and c.get("direction") == args.direction
        )
    ]
    removed = len(corrs) - len(kept)
    if removed == 0:
        print(f"[提示] 未找到匹配条目: {args.position}位 digit{args.digit} {args.direction}")
        return 1
    from src.core.utils.atomic_io import atomic_write_json

    atomic_write_json(CORRECTIONS_PATH, {**data, "corrections": kept})
    print(f"已撤销 {removed} 条: {args.position}位 digit{args.digit} {args.direction}（删条目即还原，下次 predict 生效）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="correction_advisory 人工批准 CLI（方案A）")
    ap.add_argument("--list", action="store_true", help="列待批准/已批准的校正建议")
    ap.add_argument("--id", help="按建议 ID 批准（配合 --dry-run 可预览）")
    ap.add_argument("--dry-run", action="store_true", help="预览将写入什么，不落盘")
    ap.add_argument("--show", action="store_true", help="查看当前生效校正（logs/applied_corrections.json）")
    ap.add_argument("--revoke", action="store_true", help="撤销生效校正（需 --position/--digit/--direction）")
    ap.add_argument("--position", choices=["wan", "qian", "bai", "shi", "ge"], help="位置（撤销用）")
    ap.add_argument("--digit", type=int, help="数字 0-9（撤销用）")
    ap.add_argument("--direction", choices=["up", "down"], help="方向（撤销用）")
    args = ap.parse_args()

    if args.list:
        return cmd_list(args)
    if args.id:
        return cmd_approve(args)
    if args.show:
        return cmd_show(args)
    if args.revoke:
        return cmd_revoke(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
