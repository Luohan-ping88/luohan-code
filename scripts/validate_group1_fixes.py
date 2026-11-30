"""第 1 组低风险修复验证（隔离：仅读生产代码 + 合成数据，不写任何生产文件）

覆盖:
  G1-1 缓存回退置 contract_failure + 逐位置 fallback 标记（静态断言 + 标记逻辑单测）
  G1-2 短窗状态 generated_at 新鲜度校验（时间判定单测 + 生产状态实测年龄）
  G1-3 置换 p 值 +1 校正（下界 > 0，n_perm=200 时最小 1/201）
  G1-4 gain_p 双侧检验补 0.5 因子（值域 [0,1]，z=0 → 1.0，对照 scipy）
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(f"{name} {detail}")
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}")


from datetime import datetime, timedelta  # noqa: E402

import numpy as np  # noqa: E402

print("== 编译 ==")
import py_compile  # noqa: E402

for rel in [
    "src/core/models/enhanced_predictor.py",
    "src/core/adaptive/signal_gate.py",
    "src/core/analysis/structural_break_monitor.py",
]:
    try:
        py_compile.compile(str(ROOT / rel), doraise=True)
        check(f"compile {Path(rel).name}", True)
    except Exception as e:
        check(f"compile {Path(rel).name}", False, str(e)[:150])

print("== G1-4 gain_p 公式 ==")
src = (ROOT / "src/core/analysis/structural_break_monitor.py").read_text(encoding="utf-8")
new_expr = "2.0 * (1.0 - 0.5 * (1.0 + erf(abs(z) / np.sqrt(2.0))))"
check("新公式已落地", new_expr in src)
check("旧公式已移除", "2.0 * (1.0 - erf(abs(z) / np.sqrt(2.0)))" not in src)

from math import erf, sqrt  # noqa: E402


def gain_p_new(z):
    return 2.0 * (1.0 - 0.5 * (1.0 + erf(abs(z) / sqrt(2.0))))
def gain_p_old(z):
    return 2.0 * (1.0 - erf(abs(z) / sqrt(2.0)))

check("z=0 → p=1.0 (旧式得 2.0)", abs(gain_p_new(0.0) - 1.0) < 1e-12, f"new={gain_p_new(0.0):.3f} old={gain_p_old(0.0):.3f}")
zs = [0.0, 0.5, 1.0, 1.96, 3.0, -2.5]
vals = [gain_p_new(z) for z in zs]
check("全部 z 的 p ∈ [0,1]", all(0.0 <= v <= 1.0 for v in vals), f"{[round(v,4) for v in vals]}")
try:
    from scipy.stats import norm
    ref = [2 * norm.sf(abs(z)) for z in zs]
    check("与 scipy 2*norm.sf(|z|) 一致", all(abs(a - b) < 1e-12 for a, b in zip(vals, ref)))
except ImportError:
    check("与 scipy 对照(SKIP, 无 scipy)", abs(gain_p_new(1.96) - 0.05) < 1e-4, "z=1.96→p≈0.05")

print("== G1-3 置换 p +1 校正 ==")
from src.core.adaptive.signal_gate import _permutation_gate  # noqa: E402

rng = np.random.default_rng(7)
n = 400
labels = rng.integers(0, 2, n).astype(float)
s_idx = np.zeros(n, dtype=bool)
s_idx[:120] = True
# obs_rate 取不可能达到的极大值 → 置换统计量无一超越 → ge=0
p_min, _ = _permutation_gate(obs_rate=1.0, labels=labels, s_idx=s_idx, n_perm=200)
check("ge=0 时 p = 1/(1+n_perm) > 0", abs(p_min - 1 / 201) < 1e-12, f"p={p_min:.6f} (旧式会得 0.0)")
# obs_rate 极小 → 全部超越 → ge=n_perm
p_max, _ = _permutation_gate(obs_rate=-1.0, labels=labels, s_idx=s_idx, n_perm=200)
check("ge=n_perm 时 p = 1.0", abs(p_max - 1.0) < 1e-12, f"p={p_max:.6f}")
p_mid, stats = _permutation_gate(obs_rate=float(labels[s_idx].mean()), labels=labels, s_idx=s_idx, n_perm=200)
check("典型 p 值合理(0.2~0.9)", 0.2 < p_mid < 0.9, f"p={p_mid:.4f}")

print("== G1-2 短窗状态新鲜度 ==")
MAX_AGE = 36.0
def is_fresh(gen_str, now):
    try:
        age_h = (now - datetime.fromisoformat(str(gen_str))).total_seconds() / 3600.0
        return age_h <= MAX_AGE
    except Exception:
        return True  # 解析失败保持原状态（行为等同修复前）
now = datetime(2026, 8, 30, 12, 30)
check("新鲜(14h) 放行", is_fresh("2026-08-29T22:23:14.277629", now))
check("陈旧(40h) 拦截", not is_fresh("2026-08-28T20:00:00", now))
check("边界内(35.9h) 放行", is_fresh((now - timedelta(hours=35.9)).isoformat(), now))
check("边界外(36.1h) 拦截", not is_fresh((now - timedelta(hours=36.1)).isoformat(), now))
# 生产状态实测年龄
import json  # noqa: E402

sp = ROOT / "models" / "structural_break_state.json"
if sp.exists():
    st = json.loads(sp.read_text(encoding="utf-8"))
    g = st.get("generated_at")
    if g:
        age = (datetime.now() - datetime.fromisoformat(str(g))).total_seconds() / 3600.0
        check(f"生产状态年龄 {age:.1f}h → {'放行' if age<=MAX_AGE else '拦截'}", True,
              f"(breakout_detected={st.get('breakout_detected')})")
pred_src = (ROOT / "src/core/models/enhanced_predictor.py").read_text(encoding="utf-8")
check("新鲜度校验已接线", "_SWB_STATE_MAX_AGE_HOURS" in pred_src and "generated_at" in pred_src)
check("陈旧时置 None(不参与混合)", "_swb_state = None" in pred_src)
check("缺少 generated_at 也拦截", "缺少 generated_at" in pred_src)

print("== G1-1 缓存回退标记 ==")
m = re.search(
    r"cached = prediction_cache\.get_latest\(\)(.{0,2200}?)return marked",
    pred_src, re.DOTALL)
block = m.group(1) if m else ""
check("回退块内设置 contract_failure=True", "self.contract_failure = True" in block)
check("逐位置打 fallback 标记", re.search(r"_v\[[\"']fallback[\"']\]\s*=\s*True", block) is not None)
check("标注 fallback_source", "fallback_source" in block)
check("深拷贝后再标记(不污染缓存)", "copy.deepcopy(cached_result)" in block)
check("已 import copy", re.search(r"^import copy$", pred_src, re.MULTILINE) is not None)
# 标记逻辑行为单测：模拟逐位置打标不污染原对象
import copy  # noqa: E402

cached_result = {"wan": {"top_k": [1, 2]}, "qian": {"top_k": [3, 4]}}
marked = copy.deepcopy(cached_result)
for _p, _v in marked.items():
    if isinstance(_v, dict):
        _v["fallback"] = True
        _v["fallback_source"] = "pred_123"
check("原缓存未被污染", "fallback" not in cached_result["wan"])
check("副本已标记", marked["wan"].get("fallback") is True)
check("顶层键未增加(不破坏按位置遍历)", set(marked.keys()) == {"wan", "qian"})

print()
print(f"===== {len(PASS)} PASS / {len(FAIL)} FAIL =====")
if FAIL:
    for f in FAIL:
        print("  -", f)
sys.exit(1 if FAIL else 0)
