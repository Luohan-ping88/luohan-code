"""
xgboost 接入日循环 vs 不接入日循环 —— 受控 A/B 实验

设计：
- 基线(不接入)：集成基学习器 = {rf, lgbm}（即当前生产代码在 LightGBM 存在时的实际构成）
- 处理(接入)：集成基学习器 = {rf, lgbm, xgb}（把 StackingEnsemble 中遮蔽 xgboost 的
              `elif _HAS_XGBOOST` 改为独立 `if`，使其成为真正并存的集成成员）
- 两组使用**完全相同**的训练数据、特征、超参（仅 n_estimators 统一调小以加速），
  唯一差异是 stacking 基学习器是否包含 xgboost。HMM/BSTS/元学习器两边相同，对照干净。
- OOS：在最近 K 期上做前向预测（与生产的 _out_of_sample_top1 同机制，无数据泄漏），
  统计每位置 Top-8 命中率，并做 McNemar 配对检验 + 二项检验(vs 0.8 基线)。

不触碰 workflow_state / 生产进程；独立隔离运行。
主逻辑在 __main__ 内，import 本模块仅暴露 XGBWrapper，不会触发整段实验。
"""

import json
import os
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
import time
import traceback
import warnings
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

warnings.filterwarnings("ignore")
import numpy as np  # noqa: E402

# 内存安全 env（同 pl5_launcher 的 L1 闸门语义，避免线程爆炸 OOM）
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

from lightgbm import LGBMClassifier  # noqa: E402
from scipy import stats  # noqa: E402
from sklearn.ensemble import RandomForestClassifier  # noqa: E402
from xgboost import XGBClassifier  # noqa: E402


class XGBWrapper(XGBClassifier):
    """兼容 XGBoost 3.x 的 shim。生产 enhanced_predictor._fit_position_models 的 xgb 分支
    在 XGBoost 3.x 下有隐藏 bug：
      - 写死 eval_metric='multi_error'（3.x 无此指标名，正确为 mlogloss）→ 在 set_params 阶段烤入 booster 致训练崩溃
      - 经 set_params 注入 early_stopping_rounds（3.x 已移除该构造参数）
      - fit() 经 _fit_position_models/_merge_lr 注入 early_stopping_rounds/eval_set/callbacks（3.x 的 fit() 不接受）
    LightGBM 在时该分支被遮蔽，故生产未暴露。本 wrapper 兜底翻译/剥离，使 xgb 在 3.x 可训练；
    A/B 两组都不依赖 early-stopping，丢弃这些 kwarg 不改变对照有效性。"""

    _EVAL_MAP = {"multi_error": "mlogloss", "multi_logloss": "mlogloss"}  # 类级常量映射，无运行时可变状态，按既有语义保留

    def set_params(self, **params):
        em = params.get("eval_metric")
        if em in self._EVAL_MAP:
            params["eval_metric"] = self._EVAL_MAP[em]
        params.pop("early_stopping_rounds", None)  # 3.x 已移除该构造参数
        params.pop("use_label_encoder", None)  # 3.x 已移除
        return super().set_params(**params)

    def fit(self, X, y, *args, **kwargs):
        kwargs.pop("early_stopping_rounds", None)
        kwargs.pop("eval_set", None)
        kwargs.pop("callbacks", None)
        return super().fit(X, y, *args, **kwargs)


import logging  # noqa: F401, E402  # O-32 保留历史导入

from src.core.data.collector import PL5DataCollector  # noqa: E402
from src.core.features.engineer import FeatureEngineer  # noqa: E402
from src.core.models.enhanced_predictor import (  # noqa: E402
    _HAS_LIGHTGBM,
    _HAS_XGBOOST,
    EnhancedPL5Predictor,
    StackingEnsemble,
)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
K_HOLDOUT = int(os.environ.get("AB_K", "60"))  # OOS 期数
N_EST = int(os.environ.get("AB_NEST", "40"))  # 基学习器树数（调小加速）
MAX_D = 6
RS = 42
LR = 0.1


def log(msg):
    print(msg, flush=True)


def mem_mb():
    try:
        import psutil

        return psutil.virtual_memory().available / 1048576
    except Exception:
        return -1.0


# ---- 构造两种模型配置（monkeypatch StackingEnsemble._get_model_configs） ----
def make_config_fn(include_xgb: bool):
    def _cfg(cls, config):
        model_configs = {
            "rf": {
                "class": RandomForestClassifier,
                "params": {
                    "n_estimators": N_EST // 2,
                    "max_depth": MAX_D // 2,
                    "random_state": RS,
                    "n_jobs": 1,
                },
            },
        }
        if _HAS_LIGHTGBM:
            model_configs["lgbm"] = {
                "class": LGBMClassifier,
                "params": {
                    "n_estimators": N_EST // 2,
                    "max_depth": MAX_D // 2,
                    "random_state": RS,
                    "n_jobs": 1,
                    "learning_rate": LR,
                    "verbose": -1,
                    "num_leaves": min(31, 2**MAX_D) if MAX_D > 0 else 31,
                },
            }
        if include_xgb and _HAS_XGBOOST:
            model_configs["xgb"] = {
                "class": XGBWrapper,
                "params": {
                    "n_estimators": N_EST // 2,
                    "max_depth": MAX_D // 2,
                    "random_state": RS,
                    "n_jobs": 1,
                    "learning_rate": LR,
                    "verbosity": 0,
                },
            }
        return model_configs

    return classmethod(_cfg)


def wilson_ci(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = (z * ((p * (1 - p) + z * z / (4 * n)) ** 0.5) / (n**0.5)) / denom
    return (max(0, centre - half), min(1, centre + half))


def run_mode(name, include_xgb):
    log(f"\n[运行] 模式={name}  include_xgb={include_xgb}  内存空闲≈{mem_mb():.0f}MB")
    StackingEnsemble._get_model_configs = make_config_fn(include_xgb)
    predictor = EnhancedPL5Predictor()
    predictor._adaptive_lr = None  # 关 per-round LR，两组都不注入 callbacks，唯一差异=集成成员
    log(f"  fit 开始 (train {len(train_df)} 期, 特征 {len(feature_cols)} 维) ...")
    t0 = time.time()
    predictor.fit(train_df, feature_cols, parallel=False)
    log(f"  fit 完成, 耗时 {time.time()-t0:.1f}s")
    members = list(predictor.stacking.get(POSITIONS[0]).BASE_MODELS.keys())
    log(f"  实际训练集成成员 = {members}")

    hit = {p: 0 for p in POSITIONS}
    n = {p: 0 for p in POSITIONS}
    decisions = {p: [] for p in POSITIONS}
    for i in range(cutoff, len(df_features) - 1):
        test_row = df_features.iloc[i]
        test_features = test_row[feature_cols].values.astype(float)
        recent_data = {pos: df_features[pos].values[max(0, i - 10) : i] for pos in POSITIONS}
        actual = {pos: int(df_features[pos].iloc[i + 1]) for pos in POSITIONS}
        try:
            pred = predictor.predict(test_features, recent_data, top_k=8)
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/xgboost_ab_experiment.py:L177 in run_mode: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
        for pos in POSITIONS:
            top_k = pred.get(pos, {}).get("top_k", [])
            h = 1 if actual[pos] in top_k[:8] else 0
            hit[pos] += h
            n[pos] += 1
            decisions[pos].append(h)
    overall_hit = sum(hit.values())
    overall_n = sum(n.values())
    rate = overall_hit / overall_n if overall_n else 0.0
    log(f"  Top-8 命中: {overall_hit}/{overall_n} = {rate:.4f}")
    return {
        "name": name,
        "members": members,
        "hit": hit,
        "n": n,
        "overall_hit": overall_hit,
        "overall_n": overall_n,
        "rate": rate,
        "decisions": decisions,
    }


def main():
    global train_df, feature_cols, cutoff, df_features
    log("=" * 70)
    log("xgboost 接入 vs 不接入 受控 A/B 实验")
    log(f"  _HAS_LIGHTGBM={_HAS_LIGHTGBM}  _HAS_XGBOOST={_HAS_XGBOOST}")
    log(f"  OOS 期数 K={K_HOLDOUT}  n_estimators={N_EST}  内存安全 env 已设")
    log("=" * 70)

    # 结构性证明：当前生产代码（_HAS_XGBOOST=True 但 elif 被 LGBM 遮蔽）实际模型集合
    orig = StackingEnsemble._get_model_configs
    structural_set = list(orig({}).keys())
    log(f"\n[结构性证明] 当前生产代码(未改)实际集成成员 = {structural_set}")
    log(
        f"  => xgboost 是否被纳入？ {'是' if 'xgb' in structural_set else '否（被 LightGBM 分支遮蔽，elif 永不触发）'}"
    )
    log("  => 即『接入(xgboost已装)』与『不接入(xgboost未装)』在当前代码下**结构等价**\n")

    # ---- 1. 载入数据 + 构建特征（仅一次，两组共用） ----
    log("[1/4] 载入本地数据并构建特征 ...")
    t0 = time.time()
    collector = PL5DataCollector()
    df = collector.load_local_data()
    if df is None or len(df) == 0:
        df = collector.update_data()  # 兜底（通常不需要）
    assert df is not None and len(df) > 0, "数据加载失败"
    log(f"  数据 {len(df)} 期, 末期 {df['period'].iloc[-1]}")
    engineer = FeatureEngineer()
    df_features = engineer.extract_all_features(df, select_top=None, feature_selection_method="rfe")
    feature_cols = [
        c
        for c in df_features.columns
        if c
        not in ("date", "period", "full_number", "parse_line", "wan", "qian", "bai", "shi", "ge")
    ]
    log(f"  特征 {len(feature_cols)} 维, 耗时 {time.time()-t0:.1f}s")

    cutoff = len(df_features) - K_HOLDOUT
    train_df = df_features.iloc[:cutoff].copy()
    log(f"  训练 {len(train_df)} 期, OOS {K_HOLDOUT} 期 (idx {cutoff}..{len(df_features)-1})")

    # ---- 2. 跑两组 ----
    baseline = run_mode("不接入(基线 {rf,lgbm})", include_xgb=False)
    treatment = run_mode("接入(处理 {rf,lgbm,xgb})", include_xgb=True)

    # 恢复原始方法（保持模块干净）
    StackingEnsemble._get_model_configs = orig

    # ---- 3. 统计检验 ----
    log("\n[3/4] 统计检验")

    results = {
        "meta": {
            "K_HOLDOUT": K_HOLDOUT,
            "n_estimators": N_EST,
            "structural_member_set_production_code": structural_set,
            "note": "当前生产代码 xgboost 被 LightGBM 遮蔽，基线即生产实际构成；"
            "处理组为把 xgboost 改为并存成员后的对照。",
        },
        "baseline": {
            k: baseline[k]
            for k in ("name", "members", "hit", "n", "overall_hit", "overall_n", "rate")
        },
        "treatment": {
            k: treatment[k]
            for k in ("name", "members", "hit", "n", "overall_hit", "overall_n", "rate")
        },
        "per_position": {},
        "tests": {},
    }

    b_dec = np.array([d for p in POSITIONS for d in baseline["decisions"][p]])
    t_dec = np.array([d for p in POSITIONS for d in treatment["decisions"][p]])
    both = int(np.sum((b_dec == 1) & (t_dec == 1)))
    b_only = int(np.sum((b_dec == 1) & (t_dec == 0)))
    t_only = int(np.sum((b_dec == 0) & (t_dec == 1)))
    mcnemar_stat = None
    mcnemar_p = None
    if (b_only + t_only) > 0:
        k = min(b_only, t_only)
        mcnemar_p = stats.binomtest(k, b_only + t_only, 0.5).pvalue
        mcnemar_stat = (abs(b_only - t_only) - 1) ** 2 / (b_only + t_only)
    results["tests"]["mcnemar"] = {
        "baseline_only_hit": b_only,
        "treatment_only_hit": t_only,
        "both_hit": both,
        "stat": mcnemar_stat,
        "p_value": mcnemar_p,
        "interpretation": (
            "p>0.05 => 两组命中分布无显著差异"
            if (mcnemar_p is None or mcnemar_p > 0.05)
            else "p<=0.05 => 存在显著差异"
        ),
    }

    for p in POSITIONS:
        bk, bn = baseline["hit"][p], baseline["n"][p]
        tk, tn = treatment["hit"][p], treatment["n"][p]
        br = bk / bn if bn else 0
        tr = tk / tn if tn else 0
        bci = wilson_ci(bk, bn)
        tci = wilson_ci(tk, tn)
        bp = stats.binomtest(bk, bn, 0.8).pvalue if bn else None
        tp = stats.binomtest(tk, tn, 0.8).pvalue if tn else None
        results["per_position"][p] = {
            "baseline_rate": br,
            "baseline_ci": bci,
            "baseline_vs_08_p": bp,
            "treatment_rate": tr,
            "treatment_ci": tci,
            "treatment_vs_08_p": tp,
            "delta": tr - br,
        }

    b_all_p = stats.binomtest(baseline["overall_hit"], baseline["overall_n"], 0.8).pvalue
    t_all_p = stats.binomtest(treatment["overall_hit"], treatment["overall_n"], 0.8).pvalue
    results["tests"]["overall_vs_08"] = {
        "baseline_rate": baseline["rate"],
        "baseline_p": b_all_p,
        "treatment_rate": treatment["rate"],
        "treatment_p": t_all_p,
        "delta_rate": treatment["rate"] - baseline["rate"],
    }

    log(
        f"\n  基线 Top-8 命中率 = {baseline['rate']:.4f}  (95%CI {wilson_ci(baseline['overall_hit'], baseline['overall_n'])})"
    )
    log(
        f"  处理 Top-8 命中率 = {treatment['rate']:.4f}  (95%CI {wilson_ci(treatment['overall_hit'], treatment['overall_n'])})"
    )
    log(f"  Δ(处理-基线)      = {treatment['rate'] - baseline['rate']:+.4f}")
    log(f"  McNemar 配对检验: b_only={b_only} t_only={t_only} p={mcnemar_p}")
    log(f"  基线 vs 0.8 二项p = {b_all_p:.4f}  |  处理 vs 0.8 二项p = {t_all_p:.4f}")

    # ---- 4. 落盘 ----
    out = os.path.join(ROOT, "logs", "xgboost_ab_results.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    log(f"\n[4/4] 结果已落盘: {out}")
    log("=" * 70)
    log("结论速览:")
    log("  当前生产代码下 xgboost 被遮蔽 →『接入』==『不接入』(结构等价)")
    log(
        f"  若改为并存成员，Top-8 命中率 Δ = {treatment['rate'] - baseline['rate']:+.4f}，"
        f"McNemar p={mcnemar_p} → {'无统计学显著差异' if (mcnemar_p is None or mcnemar_p > 0.05) else '存在显著差异'}"
    )
    log("=" * 70)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("!!! A/B 实验失败 !!!")
        log(traceback.format_exc())
        # 写失败标记，便于外部检测
        with open(os.path.join(ROOT, "logs", "xgboost_ab_FAILED.log"), "a", encoding="utf-8") as f:
            f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] FAILED: {e!r}\n")
            f.write(traceback.format_exc())
        raise
