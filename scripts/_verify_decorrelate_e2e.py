"""端到端验证：走真实生产调用链 engineer.extract_all_features(decorrelate_enabled=true)。"""

import logging
import os
import sys

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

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
import pandas as pd  # noqa: E402

# 捕获 engineer 的 WARNING —— 任何 "[decorrelate] 应用失败" 都算失败
CAUGHT = []


class Catch(logging.Handler):
    def emit(self, rec):
        msg = rec.getMessage()
        if "decorrelate" in msg:
            CAUGHT.append((rec.levelname, msg))


get_logger(__name__).addHandler(Catch())

from src.core.features.decorrelate import active_version_cols, apply_decorrelate  # noqa: E402
from src.core.features.engineer import FeatureEngineerV9  # noqa: E402
from src.core.features.experiments_state import corr_thresh, is_decorrelate_active  # noqa: E402

print(f"[cfg ] decorrelate_enabled={is_decorrelate_active()}  corr_thresh={corr_thresh()}")
assert is_decorrelate_active(), "生产开关未开，无法端到端验证"

df = pd.read_csv(os.path.join(ROOT, "data/processed/pl5_processed.csv"))
ver_cols = active_version_cols()
print(f"[ctx ] 全量 {len(df)} 期，特征版本钉住 {len(ver_cols)} 列\n")

FAILS = []


def chk(name, ok, detail=""):
    print(f"  {'✅' if ok else '❌'} {name}" + (f"  {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


# ---- E1: 生产真实调用 select_top=None（原 73 次报错的路径）----
print("[E1] engineer.extract_all_features(select_top=None) 生产链路")
eng = FeatureEngineerV9()
fx = eng.extract_all_features(df, select_top=None)
warns = [m for lv, m in CAUGHT if lv == "WARNING"]
infos = [m for lv, m in CAUGHT if lv == "INFO"]
chk("无 [decorrelate] 应用失败 WARNING", not warns, f"warns={warns}")
chk("出现 已应用去相关剪枝 INFO", any("已应用去相关剪枝" in m for m in infos))
for m in infos:
    print(f"     LOG> {m}")
chk(
    "特征版本钉住列全部存在",
    all(c in fx.columns for c in ver_cols),
    f"缺失={[c for c in ver_cols if c not in fx.columns]}",
)

# ---- E2: 下游特征契约（模拟 _ensure_feature_consistency 零填充检测）----
print("\n[E2] 下游特征契约（零填充风险）")
missing = [c for c in ver_cols if c not in fx.columns]
chk("不会触发静默零填充", not missing, f"将被填0的列={missing}")

# ---- E3: None 格式化隐患压测 ----
print("\n[E3] mask_report 数值字段可被 :.2e 格式化（None 隐患）")
small = fx.head(3).copy()  # 行数极少 → 条件数必为 nan/退化
try:
    _, rep = apply_decorrelate(small, corr_thresh=0.95)
    mr = rep["mask_report"]
    s = (
        f"{mr.get('condition_before', float('nan')):.2e} -> "
        f"{mr.get('condition_after', float('nan')):.2e}"
    )
    chk("退化输入下格式化不抛 TypeError", True, s)
except Exception as e:
    chk("退化输入下格式化不抛 TypeError", False, f"{type(e).__name__}: {e}")

# ---- E4: 训练/预测特征契约一致性（同 schema 必得同结果）----
print("\n[E4] 训练/预测共用掩码 → 列集合确定性")
eng2 = FeatureEngineerV9()
fx2 = eng2.extract_all_features(df, select_top=None)
chk(
    "两次独立调用列集合完全一致",
    list(fx.columns) == list(fx2.columns),
    f"{len(fx.columns)} vs {len(fx2.columns)}",
)

print("\n" + "=" * 62)
if FAILS:
    print(f"❌ 端到端未通过: {FAILS}")
    sys.exit(1)
print("✅ 端到端全部通过")
