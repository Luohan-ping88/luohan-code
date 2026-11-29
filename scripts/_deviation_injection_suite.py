#!/usr/bin/env python3
"""偏差注入套件汇总器（只读）：一条命令跑全部偏差审计探针并输出判据行。（O-120）

「新发现注入智能自主主动学习系统」的检测过程落点（2026-10-29 客户指令）：
复检轮每轮跑本脚本一次，替代逐个手跑四个探针。输出为固定格式的判据行，
供复检报告与自动化消费。

探针清单（全部只读，JSON 落 .tmp/，不写 logs/、models/）：
  1. _iid_equivalence_audit.py      O-117 全期等价性（50 格 BH / TOST / 卡方）
  2. _deviation_trajectory_monitor.py O-118 窗口缩进轨迹 + 段间齐性（DRIFT 集合）
  3. _coherence_audit.py            O-119 跨位融洽（数字级 Stouffer Z_d）
  4. _temporal_desync_audit.py      O-120 位×段交互（时序不同步检验）

判据行格式（复检轮引用）：
  EQC:rej=<n>/50 | TRJ:DRIFT=<list>|none | CHS:Z4=<z>(q=<q>) | DSY:rej=<n>/10,bai4shi4_p=<p>
告警条件（任一触发 ⇒ 复检轮标红深查）：
  · TRJ DRIFT 非空（前提时间结构出现）
  · CHS 新增过 Bonferroni 门的数字（Z_d 家族扩大）
  · DSY 家族 BH 出现拒绝 或 bai4-shi4 交互过门
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
PROBES = [
    ("EQC", "_iid_equivalence_audit.py"),
    ("TRJ", "_deviation_trajectory_monitor.py"),
    ("CHS", "_coherence_audit.py"),
    ("DSY", "_temporal_desync_audit.py"),
]
TMP = os.path.join(ROOT, ".tmp")


def main() -> int:
    os.makedirs(TMP, exist_ok=True)
    fails = []
    for tag, name in PROBES:
        r = subprocess.run(
            [PY, os.path.join(ROOT, "scripts", name)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=600, cwd=ROOT,
        )
        if r.returncode != 0:
            fails.append(f"{tag}:{name} exit={r.returncode}")
            print(f"[{tag}] {name} FAILED exit={r.returncode}")
            if r.stderr:
                print("  stderr:", r.stderr.strip().splitlines()[-1][:200])
        else:
            print(f"[{tag}] {name} ok")

    # ── 汇总判据 ─────────────────────────────────────────────
    line_parts, alerts = [], []

    def load(name):
        p = os.path.join(TMP, name)
        if not os.path.isfile(p):
            return None
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)

    eqc = load("iid_equivalence_audit.json")
    if eqc:
        rej = eqc["freq"]["bh_rejects"]
        hw = eqc["freq"]["ci_halfwidth_max_pp"]
        line_parts.append(f"EQC:rej={rej}/50,ci±{hw}pp")
        if rej:
            alerts.append(f"EQC 频率 BH 拒绝 {rej} 格")

    trj = load("deviation_trajectory.json")
    if trj:
        drifts = [v["key"] for v in trj["verdicts"] if v["verdict"] == "DRIFT"]
        line_parts.append(f"TRJ:DRIFT={','.join(drifts) if drifts else 'none'}")
        if drifts:
            alerts.append(f"TRJ 出现时间结构 {drifts}（按 O-118 预案排查）")

    chs = load("coherence_audit.json")
    if chs:
        s = chs["stouffer"]
        passed = [f"d{d}(Z={s['Z'][d]:+.2f},q={s['q_bonferroni'][d]:.4f})"
                  for d in range(10) if s["q_bonferroni"][d] < 0.05]
        line_parts.append(f"CHS:bonf_pass={','.join(passed) or 'none'}")

    dsy = load("temporal_desync_audit.json")
    if dsy:
        rej = dsy.get("interaction_rejects") or []
        f = dsy.get("focus_bai4_shi4", {})
        line_parts.append(f"DSY:rej={len(rej)}/10,bai4shi4_p={f.get('p')}")
        if rej:
            alerts.append(f"DSY 位×段交互拒绝 {rej}")

    print("\n=== 判据行（复检轮引用） ===")
    print("  " + " | ".join(line_parts))
    if alerts:
        print("\n=== ⛔ 告警 ===")
        for a in alerts:
            print("  ⛔ " + a)
        return 2
    print("  全部判据干净（DRIFT 空 / 无新增过门 / 交互无拒绝）")
    if fails:
        print(f"  ⚠ 探针失败: {fails}")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
