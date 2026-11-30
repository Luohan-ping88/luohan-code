"""decorrelate SVD 修复回归验证（真实全量数据，覆盖两条生产路径）。"""

import os
import sys
import time

for _k in (
    "LOKY_MAX_CPU_COUNT",
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_k] = "1"

ROOT = r"F:\PL5"
sys.path.insert(0, ROOT)
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

FAILS = []


def chk(name, ok, detail=""):
    print(f"  {'✅' if ok else '❌'} {name}" + (f"  {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


df = pd.read_csv(os.path.join(ROOT, "data/processed/pl5_processed.csv"))
print(f"[data] 全量 {len(df)} 期\n")

from src.core.features import engineer as eng_mod  # noqa: E402
from src.core.features.decorrelate import (  # noqa: E402
    BASIC_COLS,
    _condition_number,
    _load_mask_store,
    _schema_hash,
    active_version_cols,
    apply_decorrelate,
    load_decorrelate_mask,
    prune_correlated,
)

ver_cols = active_version_cols()
print(f"[ctx ] 当前特征版本钉住 {len(ver_cols)} 列（受保护）\n")

# ---------- T1: _condition_number 面对脏矩阵永不抛 ----------
print("[T1] _condition_number 鲁棒性（永不抛异常）")
rng = np.random.default_rng(0)
base = rng.normal(size=(200, 6))
cases = {
    "含NaN": np.c_[base, np.full((200, 1), np.nan)],
    "含Inf": np.c_[base, np.full((200, 1), np.inf)],
    "零方差列": np.c_[base, np.ones((200, 1))],
    "全NaN": np.full((50, 5), np.nan),
    "完全共线": np.c_[base, base[:, [0]] * 2],
    "单列": base[:, :1],
    "空": np.zeros((5, 0)),
}
for nm, M in cases.items():
    try:
        v = _condition_number(M)
        chk(f"{nm} 未抛异常", True, f"cond={v}")
    except Exception as e:
        chk(f"{nm} 未抛异常", False, f"{type(e).__name__}: {e}")

# ---------- T2: 生产路径 A —— select_top=None（947 列，原报错路径） ----------
print("\n[T2] 生产路径A: select_top=None → 947 列全量（原 SVD 报错路径）")
eng_mod.is_decorrelate_active = lambda: False
eng = eng_mod.FeatureEngineerV9()
t0 = time.time()
fx_full = eng.extract_all_features(df, select_top=None)
print(f"  特征矩阵 {fx_full.shape}  耗时{time.time()-t0:.1f}s")

t0 = time.time()
try:
    pruned, rep = apply_decorrelate(fx_full, corr_thresh=0.95)
    dt = time.time() - t0
    chk("apply_decorrelate 不再抛异常", True, f"{dt:.1f}s")
    print(
        f"     特征 {rep['feature_cols_before']} -> {rep['feature_cols_after']} "
        f"(移除 {rep['removed']}, 受保护 {rep['protected']}, 回补 {rep['protected_restored']})"
    )
    mr = rep["mask_report"]
    print(f"     条件数 {mr.get('condition_before')} -> {mr.get('condition_after')}")
    print(f"     可分析列 {mr.get('n_analyzable')} / 跳过脏列 {mr.get('n_skipped_dirty')}")
    print(f"     冗余度 {mr.get('redundancy_before')} -> {mr.get('redundancy_after')}")
    chk("确实发生了剪枝", rep["removed"] > 0, f"移除 {rep['removed']} 列")
    chk("条件数有效(非NaN)", mr.get("condition_before") is not None)
    cb, ca = mr.get("condition_before"), mr.get("condition_after")
    if cb and ca:
        chk("条件数下降", ca <= cb, f"{cb:.3e} -> {ca:.3e}")
    # 特征契约保护
    missing = [c for c in ver_cols if c in fx_full.columns and c not in pruned.columns]
    chk("特征版本钉住列全部保留", not missing, f"缺失={missing[:5]}")
    # basic 列不动
    kept_basic = [c for c in BASIC_COLS if c in fx_full.columns and c not in pruned.columns]
    chk("basic 列未被剪", not kept_basic, f"缺失={kept_basic}")
except Exception as e:
    import traceback

    chk("apply_decorrelate 不再抛异常", False, f"{type(e).__name__}: {e}")
    traceback.print_exc()

# ---------- T3: 掩码持久化（不再死循环重算） ----------
print("\n[T3] 掩码持久化 + 命中复用")
schema_full = _schema_hash([c for c in fx_full.columns if c not in BASIC_COLS])
m = load_decorrelate_mask(schema_full)
chk("掩码已落盘", m is not None, f"schema={schema_full}")
t0 = time.time()
pruned2, rep2 = apply_decorrelate(fx_full, corr_thresh=0.95)
dt2 = time.time() - t0
chk("二次调用命中缓存(<2s)", dt2 < 2.0, f"{dt2:.2f}s")
chk("两次结果一致", list(pruned2.columns) == list(pruned.columns))

# ---------- T4: 生产路径 B —— RFE 100 列，验证多 schema 并存不覆盖 ----------
print("\n[T4] 生产路径B: select_top=100 (RFE) + 多 schema 并存")
eng2 = eng_mod.FeatureEngineerV9()
fx_rfe = eng2.extract_all_features(df, select_top=100)
try:
    pruned_r, rep_r = apply_decorrelate(fx_rfe, corr_thresh=0.95)
    chk("RFE 路径正常", True, f"{rep_r['feature_cols_before']} -> {rep_r['feature_cols_after']}")
    store = _load_mask_store()
    n_masks = len(store.get("masks", {}))
    chk("掩码 store 多条并存(不再互相覆盖)", n_masks >= 2, f"已存 {n_masks} 条 schema")
    chk("路径A掩码未被路径B覆盖", load_decorrelate_mask(schema_full) is not None)
except Exception as e:
    chk("RFE 路径正常", False, f"{type(e).__name__}: {e}")

# ---------- T5: 重复列名不再索引错位 ----------
print("\n[T5] 重复列名鲁棒性")
X = pd.DataFrame(rng.normal(size=(120, 4)), columns=["a", "b", "a", "c"])
X.iloc[:, 2] = X.iloc[:, 0]  # 让重名的两列完全相同
try:
    kept, r = prune_correlated(X, corr_thresh=0.95)
    chk("重复列名未崩溃", True, f"kept={kept}")
    chk("完全相同列被剪掉一列", r["n_removed"] >= 1, f"removed={r['n_removed']}")
except Exception as e:
    chk("重复列名未崩溃", False, f"{type(e).__name__}: {e}")

# ---------- T6: protect 语义 ----------
print("\n[T6] protect 保护语义")
Y = pd.DataFrame({"p": base[:, 0], "q": base[:, 0] * 1.0 + 1e-9, "z": base[:, 1]})
kept_np, _ = prune_correlated(Y, corr_thresh=0.95)
kept_p, _ = prune_correlated(Y, corr_thresh=0.95, protect={"p"})
chk("无保护时高相关对被剪", len(kept_np) < 3, f"kept={kept_np}")
chk("受保护列必定保留", "p" in kept_p, f"kept={kept_p}")

print("\n" + "=" * 62)
if FAILS:
    print(f"❌ 回归未通过，失败 {len(FAILS)} 项: {FAILS}")
    sys.exit(1)
print("✅ 全部回归通过")
