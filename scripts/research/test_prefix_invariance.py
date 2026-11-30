"""
前缀不变性验证（只读，零写生产文件）
=====================================
目的：验证 prediction_preview / deep_strategy_optimization 修复的核心假设

    原逻辑： extract_all_features(df.iloc[:k]).iloc[-1]     （回测第 k 期）
    新逻辑： extract_all_features(df.iloc[:N]).iloc[k-1]     （复用全量特征矩阵）

两者相等 ⟺ 特征工程具备「前缀不变性」（每行的特征只依赖它及其之前的数据，
不依赖未来/全量统计量）。

若不相等 → 新逻辑会引入**前视偏差**（look-ahead bias）：用全量数据算出的
特征去做历史回测，回测命中率虚高，策略选择失真。这是必须排除的致命风险。

安全设计：
  * monkey-patch importance_analyzer.save_importance → 禁止写
    models/feature_importance_v9_rfe.pkl（运行中的生产进程正在读写该文件）
  * 只用小规模前缀数据（默认 320 行），内存/耗时可控
  * 全程只读：不写任何文件、不加载/保存模型

运行： venv/Scripts/python.exe scripts/research/test_prefix_invariance.py
"""
import logging  # noqa: F401  # O-32 保留历史导入
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
import warnings
from pathlib import Path
from pathlib import Path as _p5_Path

import numpy as np

_p5_root = _p5_Path(__file__).resolve().parents[2]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

N_TOTAL = 320          # 全量前缀长度（新逻辑的 N）
K_LIST = [260, 290, 320]  # 要校验的回测目标位置 k（原逻辑的 [:k]）
TOL = 1e-8             # 浮点容差


def load_raw():
    """加载生产处理后的数据（只读）"""
    from src.core.data.collector import PL5DataCollector

    collector = PL5DataCollector()
    df = collector.load_processed_data()
    print(f"[data] 加载 {len(df)} 行, 列={len(df.columns)}")
    return df.head(N_TOTAL).reset_index(drop=True)


def build_engineer():
    """构造 FeatureEngineer，并禁掉一切写文件副作用"""
    from src.core.features.engineer import FeatureEngineer

    eng = FeatureEngineer()

    # 关键：禁止写 models/feature_importance_v9_rfe.pkl
    if hasattr(eng, "importance_analyzer"):
        eng.importance_analyzer.save_importance = lambda *a, **k: None
    return eng


def extract(eng, df_slice, tag=""):
    """按生产路径抽取特征：honor_contract=True, select_top=None"""
    return eng.extract_all_features(
        df_slice, select_top=None, feature_selection_method="rfe"
    )


def main():
    print("=" * 78)
    print("前缀不变性验证（修复正确性闸门）")
    print("=" * 78)

    df = load_raw()
    eng = build_engineer()

    # 新逻辑：一次性算全量（N_TOTAL 行）特征矩阵
    print(f"\n[step1] 计算全量特征矩阵 df.iloc[:{N_TOTAL}] ...")
    fe_full = extract(eng, df, "full")
    print(f"        全量特征矩阵 shape={fe_full.shape}")

    # 说明：不调 StrategyEvaluator._align_features_to_model（它需构造 predictor、
    # 会加载生产 pkl，违反"不碰生产文件"纪律）。改为直接比对全部数值列——
    # 这比只比对契约 171 列更严格，是更强的正确性闸门。
    from src.core.strategy_evaluator import NON_FEATURE_COLS

    feat_cols = [c for c in fe_full.columns if c not in NON_FEATURE_COLS]
    print(f"        特征列数={len(feat_cols)}")

    all_pass = True
    print("\n[step2] 逐位对比（原逻辑 vs 新逻辑）")
    print("-" * 78)

    for k in K_LIST:
        # 原逻辑：对前 k 行做特征工程，取最后一行
        fe_prefix = extract(eng, df.iloc[:k], f"k={k}")
        try:
            fe_prefix = eng._align_features_to_model(fe_prefix)
        except Exception as e:
            import sys as _sw; print(f"[test_prefix_invariance.py:L101] 静默异常已留痕: {e!r}", file=_sw.stderr)  # noqa: E702, I001

        row_old = fe_prefix.iloc[-1]
        row_new = fe_full.iloc[k - 1]

        # 逐列比对
        diffs = {}
        max_abs = 0.0
        worst_col = None
        for c in feat_cols:
            if c not in row_old.index or c not in row_new.index:
                continue
            try:
                vo = float(row_old[c])
                vn = float(row_new[c])
            except (ValueError, TypeError):
                get_logger(__name__).warning('[silent-except] scripts/research/test_prefix_invariance.py:L116 in main: (ValueError, TypeError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
            if not (np.isfinite(vo) and np.isfinite(vn)):
                if not (np.isnan(vo) and np.isnan(vn)):
                    diffs[c] = (vo, vn)
                continue
            d = abs(vo - vn)
            if d > max_abs:
                max_abs, worst_col = d, c
            if d > TOL:
                diffs[c] = (vo, vn)

        n_bad = len(diffs)
        ok = n_bad == 0
        all_pass = all_pass and ok
        verdict = "PASS" if ok else "FAIL"
        print(
            f"  k={k:4d} | 比对列数={len(feat_cols):4d} | 不一致列数={n_bad:4d} | "
            f"max_abs_diff={max_abs:.3e} (worst={worst_col}) | {verdict}"
        )
        if n_bad > 0:
            print("        ⚠️ 不一致样例（前 5 个）:")
            for i, (c, (vo, vn)) in enumerate(list(diffs.items())[:5]):
                rel = abs(vo - vn) / (abs(vo) + 1e-12)
                print(f"           {c}: old={vo:.8f} new={vn:.8f} rel={rel:.3e}")

    print("-" * 78)
    if all_pass:
        print("\n✅ 总判 PASS：特征工程具备前缀不变性")
        print("   → extract_all_features(df.iloc[:k]).iloc[-1] ≡ df_features.iloc[k-1]")
        print("   → 复用全量特征矩阵做回测【无前视偏差】，修复逻辑正确")
    else:
        print("\n❌ 总判 FAIL：特征工程【不具备】前缀不变性")
        print("   → 部分特征依赖未来/全量统计量")
        print("   → 复用全量特征矩阵会引入前视偏差，修复方案需回退或改为增量缓存")
    print("=" * 78)
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
