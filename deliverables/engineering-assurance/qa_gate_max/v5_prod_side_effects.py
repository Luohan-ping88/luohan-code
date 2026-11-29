#!/usr/bin/env python
"""V5: 生产零副作用 + 配置回滚口径验证。

步骤（全部在受控受试环境内，结束前把 state 还原为原始字节）：
  1. 快照：models/signal_gate_state.json / models/*.pkl / data/archive/prediction_archive.json
     / config/** 的 md5 + mtime；logs/signal_gate_ledger.jsonl 行数。
  2. 按**生产调用方式**（cfg = model_config.yaml 的 signal_gate 块）调用一次
     run_signal_gate_sweep(cfg)。
  3. 复检快照：只允许 ledger 追加 + state 更新；其余必须逐字节不变。
  4. 把 cfg 的 gate_mode 改 legacy 再调一次，核对状态口径回到旧语义，
     并与 HEAD 版模块在同一 pairs 上的判定对齐。
  5. 从备份恢复 state 原始字节，验证 md5 复原。

另核对：config/model_config.yaml 的本次改动行数与内容（gate_mode / max_stat_gate.n_sim）。

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v5_prod_side_effects.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import yaml  # noqa: E402

from src.core.adaptive import signal_gate as sg  # noqa: E402
from src.core.config import DATA_DIR, LOGS_DIR, MODELS_DIR  # noqa: E402

STATE = os.path.join(MODELS_DIR, "signal_gate_state.json")
LEDGER = os.path.join(LOGS_DIR, "signal_gate_ledger.jsonl")
ARCHIVE = os.path.join(DATA_DIR, "archive", "prediction_archive.json")
BAK = os.path.join(HERE, "_state_backup.json")


def md5(p: str) -> str | None:
    """文件 md5；不存在返回 None。"""
    if not os.path.exists(p):
        return None
    h = hashlib.md5()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def stamp(p: str) -> dict:
    """md5 + mtime + size。"""
    if not os.path.exists(p):
        return {"exists": False}
    st = os.stat(p)
    return {"exists": True, "md5": md5(p), "mtime": st.st_mtime, "size": st.st_size}


def snapshot() -> dict:
    """受保护文件快照。"""
    files: list[str] = [STATE, ARCHIVE, os.path.join(MODELS_DIR, "shadow_tracks.json")]
    for d, exts in ((MODELS_DIR, (".pkl",)), (os.path.join(ROOT, "config"), (".yaml", ".yml", ".json"))):
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(exts):
                    files.append(os.path.join(d, name))
    snap = {os.path.relpath(p, ROOT): stamp(p) for p in files}
    snap["_ledger_lines"] = sum(1 for _ in open(LEDGER, encoding="utf-8")) if os.path.exists(LEDGER) else 0
    return snap


def diff(snap_a: dict, snap_b: dict) -> tuple[list[str], list[str]]:
    """比较两份快照，返回 (变更文件, 新增/删除文件)。"""
    changed, appeared = [], []
    for k in sorted(set(snap_a) | set(snap_b)):
        if k == "_ledger_lines":
            continue
        a, b = snap_a.get(k, {"exists": False}), snap_b.get(k, {"exists": False})
        if a.get("exists") != b.get("exists"):
            appeared.append(f"{k}: {a.get('exists')} -> {b.get('exists')}")
        elif a.get("md5") != b.get("md5") or a.get("mtime") != b.get("mtime"):
            changed.append(k)
    return changed, appeared


def load_cfg() -> dict:
    """读 signal_gate 配置块（与 auto_scheduler_v8 的做法一致）。"""
    with open(os.path.join(ROOT, "config", "model_config.yaml"), encoding="utf-8") as fh:
        return (yaml.safe_load(fh) or {}).get("signal_gate", {}) or {}


def load_old():
    """加载 HEAD 版模块（用于 legacy 口径对照）。"""
    old_path = os.path.join(HERE, "_old_signal_gate_head.py")
    if not os.path.exists(old_path):
        subprocess.run(["git", "show", "HEAD:src/core/adaptive/signal_gate.py"],
                       cwd=ROOT, check=True, stdout=open(old_path, "wb"))
    spec = importlib.util.spec_from_file_location("old_signal_gate_head", old_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["old_signal_gate_head"] = mod
    spec.loader.exec_module(mod)
    return mod


def cfg_diff_lines() -> dict:
    """config/model_config.yaml 本次改动的行数与增删内容。"""
    d = subprocess.run(["git", "diff", "-U0", "HEAD", "--", "config/model_config.yaml"],
                       cwd=ROOT, capture_output=True, text=True, check=True).stdout
    added = [ln[1:] for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    removed = [ln[1:] for ln in d.splitlines() if ln.startswith("-") and not ln.startswith("---")]
    eff = [ln for ln in added if ln.strip() and not ln.strip().startswith("#")]
    return {"added_lines": len(added), "removed_lines": len(removed),
            "effective_added": eff, "raw_added": added}


def main() -> int:
    """入口。"""
    rows: list[tuple[str, bool, str]] = []
    cfg = load_cfg()
    print("# V5 生产零副作用\n")
    print(f"- 生产配置 signal_gate 块: gate_mode={cfg.get('gate_mode')!r}, "
          f"max_stat_gate={cfg.get('max_stat_gate')!r}, enabled={cfg.get('enabled')}, "
          f"permutation={cfg.get('permutation')}")
    print(f"- 当前 models/signal_gate_state.json（改动前）: "
          f"{json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else '缺失'}\n")

    shutil.copy2(STATE, BAK) if os.path.exists(STATE) else None
    snap0 = snapshot()

    # ---------- 1. 生产口径调用 ----------
    r_max = sg.run_signal_gate_sweep(cfg)
    snap1 = snapshot()
    ch, ap = diff(snap0, snap1)
    rows.append(("生产口径 sweep 后仅 ledger 追加 + state 更新", ch == [os.path.relpath(STATE, ROOT)],
                 f"变更={ch}；增删={ap or '无'}；ledger {snap0['_ledger_lines']}->{snap1['_ledger_lines']} 行"))
    rows.append(("不触碰 models/*.pkl", not any(p.endswith(".pkl") for p in ch),
                 f"pkl 变更={[p for p in ch if p.endswith('.pkl')] or '无'}"))
    rows.append(("不触碰 data/archive/prediction_archive.json",
                 os.path.relpath(ARCHIVE, ROOT) not in ch, f"变更列表={ch}"))
    rows.append(("不触碰 config/**", not any(p.startswith("config" + os.sep) for p in ch),
                 f"config 变更={[p for p in ch if p.startswith('config')] or '无'}"))
    rows.append(("ledger 恰好追加 1 行", snap1["_ledger_lines"] - snap0["_ledger_lines"] == 1,
                 f"{snap0['_ledger_lines']} -> {snap1['_ledger_lines']}"))

    st = json.load(open(STATE, encoding="utf-8"))
    need = {"gate_mode", "p_max", "max_stat", "mde_pp", "mde_basis_n", "edge_detected"}
    rows.append(("state 为新 schema（含 gate_mode/p_max/max_stat/mde_pp）", need <= set(st),
                 f"keys={sorted(st)}"))
    rows.append(("state.gate_mode == 'max'", st.get("gate_mode") == "max", f"{st.get('gate_mode')!r}"))
    ledger_last = json.loads(open(LEDGER, encoding="utf-8").read().strip().splitlines()[-1])
    rows.append(("ledger 末行 type=signal_gate_sweep 且含 gate_mode/p_max",
                 ledger_last.get("type") == "signal_gate_sweep"
                 and "gate_mode" in ledger_last and "p_max" in ledger_last,
                 f"type={ledger_last.get('type')} gate_mode={ledger_last.get('gate_mode')} "
                 f"p_max={ledger_last.get('p_max')} verdict={ledger_last.get('verdict')}"))

    # ---------- 2. legacy 回滚口径 ----------
    cfg_leg = dict(cfg)
    cfg_leg["gate_mode"] = "legacy"
    r_leg = sg.run_signal_gate_sweep(cfg_leg)
    st2 = json.load(open(STATE, encoding="utf-8"))
    old = load_old()
    pairs = sg.build_historical_pairs()
    ref = old.run_signal_gate_evaluation(
        pairs,
        baseline=float(cfg.get("baseline", 0.8)),
        threshold_grid=cfg.get("threshold_grid"),
        alpha=float((cfg.get("permutation") or {}).get("alpha", 0.05)),
        n_perm=int((cfg.get("permutation") or {}).get("n_perm", 200)),
        min_n=int(cfg.get("min_n", 50)),
        seed=int((cfg.get("permutation") or {}).get("seed", 20260814)),
    )
    same = (
        st2.get("verdict") == ref["verdict"]
        and st2.get("fdr_edge") == ref["fdr_edge"]
        and st2.get("perm_passed") == ref["perm"]["perm_passed"]
        and st2.get("edge_detected") == bool(ref["fdr_edge"] and ref["perm"]["perm_passed"])
        and st2.get("best_threshold") == (ref["best_cell"] or {}).get("threshold")
        and st2.get("coverage") == ref["coverage"]
    )
    rows.append(("gate_mode=legacy 后 state 口径回到旧语义（对齐 HEAD 模块）", same,
                 f"state={ {k: st2.get(k) for k in ('verdict', 'fdr_edge', 'perm_passed', 'edge_detected', 'best_threshold')} }"
                 f" vs HEAD={ {'verdict': ref['verdict'], 'fdr_edge': ref['fdr_edge'], 'perm_passed': ref['perm']['perm_passed'], 'best_threshold': (ref['best_cell'] or {}).get('threshold')} }"))
    rows.append(("legacy 模式下 p_max/max_stat 为 None（不写假值）",
                 st2.get("p_max") is None and st2.get("max_stat") is None,
                 f"p_max={st2.get('p_max')} max_stat={st2.get('max_stat')}"))

    # ---------- 3. 还原 state ----------
    if os.path.exists(BAK):
        shutil.copy2(BAK, STATE)
        restored = md5(STATE) == snap0[os.path.relpath(STATE, ROOT)]["md5"]
        rows.append(("state 已从备份还原（md5 复原）", restored,
                     f"md5 {md5(STATE)} == {snap0[os.path.relpath(STATE, ROOT)]['md5']}"))

    # ---------- 4. 配置文件改动行数 ----------
    cd = cfg_diff_lines()
    rows.append(("config/model_config.yaml 改动 = 6 行新增 0 行删除",
                 cd["added_lines"] == 6 and cd["removed_lines"] == 0,
                 f"added={cd['added_lines']} removed={cd['removed_lines']}；生效行={cd['effective_added']}"))

    print("| 检查项 | 结论 | 证据 |")
    print("|---|---|---|")
    for name, ok, ev in rows:
        print(f"| {name} | {'PASS' if ok else 'FAIL'} | {ev} |")
    ok_all = all(r[1] for r in rows)
    print(f"\n**V5 结论: {'PASS' if ok_all else 'FAIL'}**")
    print(f"\n- 受控调用产生的 ledger 追加行数 = {snap1['_ledger_lines'] - snap0['_ledger_lines'] + 1}"
          "（生产口径 1 行 + legacy 回滚 1 行；本项属允许的追加）")
    print(f"- 结果对照: max 口径 verdict={r_max['verdict']} p_max={r_max['p_max']} "
          f"edge={r_max['edge_detected']}；legacy 口径 verdict={r_leg['verdict']} "
          f"p_perm={r_leg['perm']['p_perm']}")
    with open(os.path.join(HERE, "v5_result.json"), "w", encoding="utf-8") as fh:
        json.dump({"rows": [{"check": n, "pass": o, "evidence": e} for n, o, e in rows],
                   "cfg": cfg, "max": {k: r_max.get(k) for k in
                                       ("verdict", "p_max", "max_stat", "null_q95", "n_cells",
                                        "mde_pp", "mde_basis_n", "gate_mode")},
                   "legacy": {k: r_leg.get(k) for k in ("verdict", "fdr_edge", "gate_mode")},
                   "config_diff": cd}, fh, ensure_ascii=False, indent=1, default=str)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
