"""耦合振子共识·影子验证入口（只读，不写生产路径）。

职责：
  1. 从 supervisor 快照读当前六维 verdict；
  2. 从可选的 verdict 历史台账读时序（JSONL，每行一个周期快照）；
  3. 计算耦合振子共识态 + 内置对照；
  4. 对当前仲裁决策施加 fail-safe 门控，输出 A/B 对照；
  5. 全程可把输出重定向到 .tmp/，不写 logs/、不改模型、不 commit。

真实历史不足（<8 周期）时共识态为 insufficient，gate 不介入 —— 无信号不行动。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.supervisor.phase_coupling import (  # noqa: E402
    consensus_state,
    gate_decision,
    self_control,
)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def _read_history(path: Path | None) -> list[dict[str, str]]:
    if path is None or not path.is_file():
        return []
    rows: list[dict[str, str]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            v = rec.get("verdicts") if isinstance(rec, dict) else None
            if isinstance(v, dict):
                rows.append({str(k): str(x) for k, x in v.items()})
    except Exception:
        return []
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PL5 耦合振子共识·影子验证（只读）")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--snapshot", type=Path, default=None, help="supervisor 快照 json")
    ap.add_argument("--history", type=Path, default=None, help="verdict 历史 jsonl（可选）")
    ap.add_argument("--verdicts", default=None,
                    help="受控注入：JSON 字符串 {dim: verdict}，仅影子对照用，非真实数据")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    snap_path = args.snapshot or (root / "logs" / "supervisor_snapshot.json")
    snap = _read_json(snap_path)
    dims = snap.get("dimensions") or {}
    verdicts = {k: (v.get("verdict") if isinstance(v, dict) else v) for k, v in dims.items()}
    history = _read_history(args.history)
    injected = False
    if args.verdicts:
        try:
            injected = True
            verdicts = {str(k): str(v) for k, v in json.loads(args.verdicts).items()}
        except Exception:
            injected = False

    cs = consensus_state(verdicts, history)
    base = {"decision": "execute", "would_execute": True, "will_execute": True}
    gated = gate_decision(dict(base), cs)

    out = {
        "schema": "pl5.phase_coupling_shadow/1.0",
        "snapshot": str(snap_path),
        "verdict_injected": injected,
        "history_rows": len(history),
        "consensus": cs,
        "baseline_decision": base,
        "gated_decision": gated,
        "self_control": self_control(),
        "note": "只读影子；真实历史<8时 insufficient→gate no_change。不写生产。",
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("== 耦合振子共识·影子验证 ==")
        print(f"快照: {snap_path}  历史行数: {len(history)}  受控注入: {injected}")
        print(f"R={cs['r']}  Ψ={cs['psi_deg']}°  状态={cs['state']}")
        print(f"参与维={cs['n_active']}  锁定={cs['locked_dims']}  漂移={cs['drift_dims']}")
        print(f"baseline={base['decision']}  gated={gated['decision']}  "
              f"effect={gated['phase_gate']['effect']}")
        sc = out["self_control"]
        print(f"对照: coherent_ok={sc['coherent_ok']['state']}(R={sc['coherent_ok']['r']}) "
              f"coherent_fail={sc['coherent_fail']['state']}(R={sc['coherent_fail']['r']}) "
              f"high_switch={sc['high_switch']['state']}")
        print(f"门控有牙齿: coherent_fail阻断={sc['gate_coherent_fail_blocks']} "
              f"insufficient不变={sc['gate_insufficient_no_change']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
