#!/usr/bin/env python
"""P-SL 健康检查逻辑回归（隔离 tmp，零生产副作用）。

背景（2026-09-09）：排查脚本两条告警经取证确认为**检查器缺陷**：
  1. 「经验回放策略缺 by_model」—— sync_experience_replay_policy 写出的文件设计上
     从不含 by_model，该判据恒定为真（假告警）。
  2. 「在线遗憾权重键数=7（期望6）」—— 原实现 list(data.keys()) 取的是顶层键
     （含 updated_at/rates/best_rate/n_records/eta/floor），真实权重在 data["weights"]；
     且 isinstance(v, float) 遍历顶层值永远命中不到权重数值 → NaN 安全网失效。

本回归锁定修正后的行为，防止再次引入假告警或安全网失效。

运行：venv/Scripts/python.exe scripts/test_psl_health_checks.py
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pre_cycle_deep_audit.py"

PASS, FAIL = 0, 0


def _load_mod():
    spec = importlib.util.spec_from_file_location("pcda", str(SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["pcda"] = mod
    spec.loader.exec_module(mod)
    return mod


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s  %s" % (name, detail))


def run_regret(mod, tmp: Path):
    print("\n[regret 权重检查]")
    fp = tmp / "regret_weights.json"

    # 1) 真实生产形态：顶层 7 键（含元数据），weights 正好 6 键有限 → 不得报「键数=7」
    prod = {
        "weights": {"stacking": 0.226448, "hmm": 0.142378, "copula": 0.150839,
                    "bsts": 0.102852, "mamba": 0.147921, "itransformer": 0.229563},
        "updated_at": datetime.now().isoformat(),
        "rates": {}, "best_rate": 0.6632, "n_records": 60, "eta": 0.1, "floor": 0.05,
    }
    fp.write_text(json.dumps(prod), encoding="utf-8")
    a, r, f = [], [], []
    mod.check_regret_weights(fp, json.loads(fp.read_text(encoding="utf-8")), "在线遗憾权重", a, r, f)
    check("生产形态(顶层7键/weights6键)不报键数告警", a == [], str(a))
    check("生产形态产出健康 finding", any("6 模型权重有限" in x for x in f), str(f))

    # 2) 顶层键数不再参与判定（旧实现的假告警根因）
    check("不再出现「键数=7（期望6）」", not any("键数=7" in x for x in a), str(a))

    # 3) NaN 权重（DRY_RUN）：应触发修复预案且不删文件
    mod.DRY_RUN = True
    nan = dict(prod, weights=dict(prod["weights"], hmm=float("nan")))
    fp.write_text(json.dumps(nan), encoding="utf-8")
    a, r, f = [], [], []
    mod.check_regret_weights(fp, json.loads(fp.read_text(encoding="utf-8")), "在线遗憾权重", a, r, f)
    check("NaN 权重被检出（安全网生效）", any("NaN" in x for x in r), str(r))
    check("DRY_RUN 下不删除文件", fp.exists())

    # 4) Inf 权重
    inf = dict(prod, weights=dict(prod["weights"], copula=float("inf")))
    fp.write_text(json.dumps(inf), encoding="utf-8")
    a, r, f = [], [], []
    mod.check_regret_weights(fp, json.loads(fp.read_text(encoding="utf-8")), "在线遗憾权重", a, r, f)
    check("Inf 权重被检出", any("NaN/Inf" in x for x in r), str(r))

    # 5) 真实修复路径（DRY_RUN=False，文件在 tmp，rename 为 .bak_）
    mod.DRY_RUN = False
    fp.write_text(json.dumps(nan), encoding="utf-8")
    a, r, f = [], [], []
    mod.check_regret_weights(fp, json.loads(fp.read_text(encoding="utf-8")), "在线遗憾权重", a, r, f)
    _gone = not fp.exists()
    _bak = [p.name for p in tmp.iterdir() if ".bak_" in p.name]
    check("非 DRY_RUN 真实备份且原文件移走",
          _gone and len(_bak) == 1 and any("NaN/Inf" in x for x in r),
          "exists_after=%s bak_files=%s repairs=%s" % (fp.exists(), _bak, r))
    check("备份文件保留原内容（可逆）",
          len(_bak) == 1 and "NaN" in (tmp / _bak[0]).read_text(encoding="utf-8"))
    mod.DRY_RUN = True

    # 6) 非数值权重 → 告警但不自动删
    badt = dict(prod, weights=dict(prod["weights"], mamba="0.147921"))
    fp.write_text(json.dumps(badt), encoding="utf-8")
    a, r, f = [], [], []
    mod.check_regret_weights(fp, json.loads(fp.read_text(encoding="utf-8")), "在线遗憾权重", a, r, f)
    check("非数值权重告警", any("非数值" in x for x in a), str(a))
    check("非数值不触发删除", fp.exists() and r == [], str(r))

    # 7) weights 键数异常（5 键）→ 告警
    five = dict(prod, weights={k: v for k, v in list(prod["weights"].items())[:5]})
    fp.write_text(json.dumps(five), encoding="utf-8")
    a, r, f = [], [], []
    mod.check_regret_weights(fp, json.loads(fp.read_text(encoding="utf-8")), "在线遗憾权重", a, r, f)
    check("weights 键数=5 告警", any("键数=5" in x for x in a), str(a))

    # 8) weights 缺失 → 告警
    fp.write_text(json.dumps({"updated_at": datetime.now().isoformat()}), encoding="utf-8")
    a, r, f = [], [], []
    mod.check_regret_weights(fp, json.loads(fp.read_text(encoding="utf-8")), "在线遗憾权重", a, r, f)
    check("weights 缺失告警", any("weights 缺失" in x for x in a), str(a))


def run_policy(mod, tmp: Path):
    print("\n[经验回放策略检查]")
    fp = tmp / "experience_replay_policy.json"

    # 1) 真实生产形态（sync 写出，从不含 by_model；decisions=[]；updated_at 新鲜）
    prod = {
        "decisions": [],
        "updated_at": datetime.now().isoformat(),
        "generated_by": "sync_experience_replay_policy",
        "min_deployments": 3,
        "baseline": 0.8,
    }
    a, f = [], []
    mod.check_policy_file(prod, "经验回放策略", a, f)
    check("生产形态 0 告警（消除 by_model 假告警）", a == [], str(a))
    check("不再出现「缺 by_model」", not any("by_model" in x for x in a), str(a))
    check("产出新鲜 finding", any("新鲜" in x for x in f), str(f))

    # 2) decisions 非列表
    a, f = [], []
    mod.check_policy_file(dict(prod, decisions={"a": 1}), "经验回放策略", a, f)
    check("decisions 非列表告警", any("非列表" in x for x in a), str(a))

    # 3) updated_at 缺失
    a, f = [], []
    mod.check_policy_file({"decisions": []}, "经验回放策略", a, f)
    check("updated_at 缺失告警", any("updated_at 缺失" in x for x in a), str(a))

    # 4) updated_at 不可解析
    a, f = [], []
    mod.check_policy_file(dict(prod, updated_at="not-a-timestamp"), "经验回放策略", a, f)
    check("updated_at 不可解析告警", any("不可解析" in x for x in a), str(a))

    # 5) 陈旧（72h 前）→ 告警
    old = (datetime.now() - timedelta(hours=72)).isoformat()
    a, f = [], []
    mod.check_policy_file(dict(prod, updated_at=old), "经验回放策略", a, f)
    check("72h 未重算告警", any("未重算" in x for x in a), str(a))

    # 6) 边界：恰好 48h 内不告警（47h）
    ok47 = (datetime.now() - timedelta(hours=47)).isoformat()
    a, f = [], []
    mod.check_policy_file(dict(prod, updated_at=ok47), "经验回放策略", a, f)
    check("47h 仍判新鲜（边界内）", a == [], str(a))

    # 7) 含决策项时正确计数
    a, f = [], []
    mod.check_policy_file(dict(prod, decisions=[{"dim": "model", "action": "boost"}] * 3),
                          "经验回放策略", a, f)
    check("决策条数正确计入", any("3 条决策" in x for x in f), str(f))


def main():
    print("== P-SL 健康检查回归（隔离 tmp，零生产副作用）==")
    mod = _load_mod()
    tmp = Path(tempfile.mkdtemp(prefix="psl_check_"))
    try:
        run_regret(mod, tmp)
        run_policy(mod, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n结果: %d PASS / %d FAIL" % (PASS, FAIL))
    print("PSL_CHECK_%s" % ("ALL_PASS" if FAIL == 0 else "HAS_FAIL"))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
