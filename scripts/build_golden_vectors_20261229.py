"""构建 EnhancedPL5Predictor 重构前的黄金向量基线（2026-12-29 客户授权重构）。

目的
----
把 ``predict()`` 末端「确定性后处理 / 融合 / 校准」阶段的**真实输入输出**在
重构**之前**固化为小体积 JSON，使重构后的纯函数可逐位对账（1e-9 内相等）。

做法（不改任何生产代码）
------------------------
1. 离线加载本地真实历史（``PL5_OFFLINE=1`` + ``collector.load_processed_data()``）；
2. ``build_training_frame(..., allow_no_contract=True)`` —— 本沙箱无契约快照，
   按任务要求显式放行，并在 manifest 留痕；
3. 拟合一个 ``EnhancedPL5Predictor``（``parallel=False``，行数/``select_top``
   通过**既有参数**收敛，不改代码）；
4. 对最后 20 期逐期 ``predict()``，用三处**只读钩子**采集：
   * ``_resolve_fusion_weights``（实例方法包装）=> 校准后的 6 个逐模型概率向量
     + 当次 ``weights``（融合阶段的入口输入）；
   * ``_persist_raw_model_scores``（模块函数替换）=> **校准前**原始向量 + calib 签名；
   * ``_persist_fusion_trace``（模块函数替换）=> 融合管道逐层快照（p_fused /
     p_scaled / p_voted / consistency / p_after_mix / p_after_floor /
     p_after_gap / p_after_swb / p_after_human / p_final / temperature / mix_weights /
     floor_applied），即各阶段的**真实输出**。
   两个落盘函数在钩子里**不写文件**（纯旁路，避免 logs/ 噪声；数值零影响）。
5. ``save_models()`` 之前先把 ``models/`` 整目录备份到 /tmp，落盘后把 pkl 复制到
   ``deliverables/.../golden/model/`` 再从备份整目录还原，保证仓库 models/ 无变化。

产物（均去除不确定性：浮点统一 round 到 12 位小数）
--------------------------------------------------
``deliverables/refactor_20261229/golden/cases.json``     逐期逐位置案例（阶段级 + 端到端）
``deliverables/refactor_20261229/golden/manifest.json``  可复现信息
``deliverables/refactor_20261229/golden/model/enhanced_predictor.pkl`` 拟合产物（存在才落）

运行
----
    PL5_OFFLINE=1 /home/trae/pl5-venv/bin/python scripts/build_golden_vectors_20261229.py
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import sys as _p5_sys
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "deliverables" / "refactor_20261229" / "golden"
MODELS_DIR = ROOT / "models"
BACKUP_DIR = Path("/tmp/pl5_golden_models_backup")

MODEL_NAMES = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")


def _r(x, nd: int = 12) -> float:
    """统一 round，避免 JSON 里出现二进制尾巴噪声。"""
    return round(float(x), nd)


def _vec(v, nd: int = 12) -> list[float]:
    return [_r(x, nd) for x in list(v)]


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), text=True
        ).strip()
    except Exception:  # 无 git 环境下不阻断
        return "unknown"


def _git_status(paths: list[str]) -> str:
    try:
        return subprocess.check_output(
            ["git", "status", "--short", "--", *paths], cwd=str(ROOT), text=True
        ).strip()
    except Exception:
        return "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description="构建 predict/fit 重构黄金基线")
    ap.add_argument("--train-rows", type=int, default=1500, help="训练帧行数上限（既有参数收敛）")
    ap.add_argument("--holdout", type=int, default=20, help="黄金向量覆盖的末期期数")
    ap.add_argument("--select-top", type=int, default=30, help="特征选择上限（既有参数收敛）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--top-k", type=int, default=8)
    ap.add_argument("--seq-len", type=int, default=50, help="recent_original_data 序列长度")
    ap.add_argument("--no-save-model", action="store_true", help="跳过 save_models（不落 pkl）")
    args = ap.parse_args()

    t_start = time.time()
    os.environ.setdefault("PL5_OFFLINE", "1")
    os.environ.setdefault("PL5_ALLOW_NO_CONTRACT", "1")
    # F3 确定性：按 (period, 特征维度) 固定随机种子（既有开关，默认关，这里显式开）
    os.environ.setdefault("PL5_FIX_SEED_FOR_PREDICTION", "1")
    # 融合权重台账重定向到 /tmp，避免 logs/ 噪声（与 tests/conftest.py 同款做法）
    os.environ.setdefault("PL5_FUSION_LEDGER_DIR", "/tmp/pl5_golden_fusion_ledger")
    os.environ.setdefault("PL5_MODEL_PROBS_LEDGER_DIR", "/tmp/pl5_golden_probs_ledger")

    import logging

    logging.disable(logging.WARNING)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    models_status_before = _git_status(["models/"])
    # 【关键】在**任何**训练/预测动作之前整目录备份 models/：fit 会写
    # models/adaptive_lr_state.json 等 state，必须在收尾时回滚到本进程启动前状态。
    if BACKUP_DIR.exists():
        shutil.rmtree(BACKUP_DIR)
    shutil.copytree(MODELS_DIR, BACKUP_DIR)
    try:
        return _run(args, OUT_DIR, BACKUP_DIR, models_status_before, t_start)
    finally:
        for child in list(MODELS_DIR.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        for child in BACKUP_DIR.iterdir():
            if child.is_dir():
                shutil.copytree(child, MODELS_DIR / child.name)
            else:
                shutil.copy2(child, MODELS_DIR / child.name)


def _run(args, OUT_DIR, BACKUP_DIR, models_status_before, t_start) -> int:
    import logging

    logging.disable(logging.WARNING)

    import numpy as np

    import src.core.models.enhanced_predictor as ep
    from src.core.data.collector import PL5DataCollectorV8
    from src.core.features.training_frame import build_training_frame

    # ── 1) 数据 + 训练帧 ────────────────────────────────────────────────
    collector = PL5DataCollectorV8()
    df = collector.load_processed_data()
    if df is None or df.empty:
        raise SystemExit("本地历史数据不可用（data/processed/pl5_processed.csv）")
    total_rows = len(df)
    n_fit = min(args.train_rows, max(60, total_rows - args.holdout))
    sub = df.tail(n_fit + args.holdout).reset_index(drop=True)
    t_feat = time.time()
    feats, feature_cols, meta = build_training_frame(
        sub,
        select_top=args.select_top,
        feature_selection_method="rfe",
        honor_contract=False,
        allow_no_contract=True,
    )
    feat_seconds = time.time() - t_feat

    fit_frame = feats.iloc[:n_fit].reset_index(drop=True)
    hold_frame = feats.iloc[n_fit:].reset_index(drop=True)
    raw_hold = sub.iloc[n_fit:].reset_index(drop=True)

    # ── 2) 拟合（parallel=False，seed 固定） ────────────────────────────
    np.random.seed(args.seed)
    predictor = ep.EnhancedPL5Predictor()
    t_fit = time.time()
    predictor.fit(fit_frame, feature_cols, parallel=False)
    fit_seconds = time.time() - t_fit

    # ── 3) 只读钩子 ────────────────────────────────────────────────────
    captured: dict[tuple, dict] = {}
    rec_raw: dict[tuple, dict] = {}
    rec_trace: dict[tuple, dict] = {}

    def _raw_hook(period, position, vectors, weights_used, calib=None):
        rec_raw[(period, position)] = {
            "raw_model_probs": {k: _vec(np.asarray(vectors[k], dtype=float)) for k in MODEL_NAMES},
            "weights_used": {k: _r(v) for k, v in (weights_used or {}).items()},
            "calib": dict(calib or {}),
        }
        # 不落盘：纯旁路采集，数值零影响

    def _trace_hook(period, position, trace):
        rec_trace[(period, position)] = {
            k: (_vec(v) if isinstance(v, (list, tuple, np.ndarray)) else
                ({kk: (float(vv) if isinstance(vv, (int, float, np.floating)) else vv)
                  for kk, vv in v.items()} if isinstance(v, dict) else v))
            for k, v in trace.items()
        }

    ep._persist_raw_model_scores = _raw_hook
    ep._persist_fusion_trace = _trace_hook

    orig_resolve = predictor._resolve_fusion_weights

    def _resolve_hook(
        model_weights, features, p_stacking, p_hmm, p_copula, p_bsts, p_mamba,
        p_itransformer, use_rl, pos="", period=None,
    ):
        out = orig_resolve(
            model_weights, features, p_stacking, p_hmm, p_copula, p_bsts, p_mamba,
            p_itransformer, use_rl, pos=pos, period=period,
        )
        vecs = [p_stacking, p_hmm, p_copula, p_bsts, p_mamba, p_itransformer]
        captured[(period, pos)] = {
            "calibrated_model_probs": {
                k: _vec(np.asarray(v, dtype=float)) for k, v in zip(MODEL_NAMES, vecs)
            },
            "weights": _vec(np.asarray(out, dtype=float)),
            "use_rl": bool(use_rl),
            "model_weights_arg": (None if model_weights is None else _vec(model_weights)),
        }
        return out

    predictor._resolve_fusion_weights = _resolve_hook  # type: ignore[method-assign]

    # ── 4) 冻结「末段有状态校准」的外部证据（保证端到端可重放） ──────────
    # p_final 在 top3_gap 之后还要过两处**读外部文件**的校准：
    #   * ``_dbr.apply_digit_bias_recalibration``（读 data/archive/raw_model_scores.jsonl
    #     + data/raw/pl5_history.txt + config/scheduler_config_v8.json）；
    #   * ``_predictor_runtime.apply_configured_shrinkage``（读同一 config 文件的
    #     probability_shrinkage 段）。
    # 这两个文件会被其它进程/日循环持续改写（实测构建后 7 分钟 raw_model_scores.jsonl
    # 即被追加），若不在黄金构建时就钉死，端到端重放必然漂移 —— 那时漂移来自**证据**
    # 而不是**代码**，会污染重构结论。故此处把三者取值快照到 evidence.json，
    # 并在**生成黄金向量之前**替换成冻结实现，使基线与重放使用同一套证据。
    from src.core.models import digit_bias_recalibration as _dbr
    from src.core.models import predictor_runtime as _prt

    frozen_dbr_cfg = dict(_dbr._load_cfg() or {})
    frozen_shrink_cfg = dict(_prt.load_shrinkage_cfg() or {})
    frozen_marginals = (
        _dbr._get_marginals(frozen_dbr_cfg) if frozen_dbr_cfg.get("enabled") else {}
    )
    _dbr._load_cfg = lambda cfg=None: frozen_dbr_cfg  # type: ignore[assignment]
    _dbr._get_marginals = lambda cfg: frozen_marginals  # type: ignore[assignment]
    _prt.load_shrinkage_cfg = lambda: frozen_shrink_cfg  # type: ignore[assignment]

    evidence = {
        "digit_bias_recalibration": {
            "cfg": frozen_dbr_cfg,
            "marginals": {
                pos: {
                    "pred_marg": _vec(pred),
                    "emp_marg": _vec(emp),
                    "n": int(n),
                }
                for pos, (pred, emp, n) in (frozen_marginals or {}).items()
            },
        },
        "probability_shrinkage": {"cfg": frozen_shrink_cfg},
        "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "reason": (
            "末段校准读取的外部证据文件会被日循环改写；黄金基线与重放必须共用同一快照，"
            "否则重放漂移来自证据变化而非重构代码"
        ),
    }
    (OUT_DIR / "evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    # ── 5) 逐期 predict 采集 ───────────────────────────────────────────
    digits = {p: sub[p].to_numpy(dtype=float) for p in ("wan", "qian", "bai", "shi", "ge")}
    X = hold_frame[feature_cols].fillna(0).to_numpy(dtype=float)

    draws: list[dict] = []
    t_pred = time.time()
    for i in range(len(hold_frame)):
        period = int(hold_frame["period"].iloc[i])
        offset = n_fit + i  # 在 sub 中的绝对行号
        recent = {
            p: digits[p][max(0, offset - args.seq_len + 1): offset + 1].copy()
            for p in digits
        }
        np.random.seed(args.seed + i)  # 每期固定种子，保证可重放
        result = predictor.predict(
            X[i],
            recent_original_data=recent,
            top_k=args.top_k,
            period=period,
            feature_names=feature_cols,
        )
        draws.append(
            {
                "index": i,
                "period": period,
                "feature_vector": _vec(X[i]),
                "recent_original_data": {p: _vec(recent[p]) for p in recent},
                "positions": {
                    pos: {
                        "stage_inputs": captured.get((period, pos), {}),
                        "stage_outputs_trace": rec_trace.get((period, pos), {}),
                        "raw_scores": rec_raw.get((period, pos), {}),
                        "predict_result": {
                            "top_k": [int(x) for x in result[pos]["top_k"]],
                            "probabilities": _vec(result[pos]["probabilities"]),
                            "uncertainty": _r(result[pos]["uncertainty"]),
                            "weights_used": {
                                k: _r(v) for k, v in result[pos].get("weights_used", {}).items()
                            },
                            "weights_effective": {
                                k: _r(v)
                                for k, v in result[pos].get("weights_effective", {}).items()
                            },
                            "abstained_models": list(result[pos].get("abstained_models", [])),
                            "fusion_mode": result[pos].get("fusion_mode"),
                            "temperature": _r(result[pos].get("temperature", 0.0)),
                            "fused_probs": _vec(result[pos].get("fused_probs", [])),
                            "model_top_k": {
                                k: [int(x) for x in v]
                                for k, v in result[pos].get("model_top_k", {}).items()
                            },
                            "ensemble_method": result[pos].get("ensemble_method"),
                            "fallback": bool(result[pos].get("fallback", False)),
                        },
                    }
                    for pos in ("wan", "qian", "bai", "shi", "ge")
                },
            }
        )
    pred_seconds = time.time() - t_pred

    # ── 6) 保存模型（models/ 的备份/还原由 main() 统一负责） ─────────────
    model_artifact = None
    if not args.no_save_model:
        predictor.save_models()
        src_pkl = MODELS_DIR / ep.MODEL_FILENAME
        if src_pkl.exists():
            (OUT_DIR / "model").mkdir(parents=True, exist_ok=True)
            model_artifact = OUT_DIR / "model" / ep.MODEL_FILENAME
            shutil.copy2(src_pkl, model_artifact)

    models_status_after = _git_status(["models/"])

    # ── 7) 产物落盘 ───────────────────────────────────────────────────
    payload = {
        "schema": "pl5.refactor.golden.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "feature_cols": list(feature_cols),
        "top_k": args.top_k,
        "draws": draws,
    }
    (OUT_DIR / "cases.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    def _count_replayable() -> dict:
        total = replay = 0
        for d in draws:
            for _pos, blk in d["positions"].items():
                total += 1
                tr = blk["stage_outputs_trace"]
                if tr.get("p_fused") and tr.get("p_final"):
                    replay += 1
        return {"stage_cases": total, "stage_cases_with_trace": replay}

    manifest = {
        "schema": "pl5.refactor.golden.manifest.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "purpose": "EnhancedPL5Predictor.predict/fit 拆分重构的零漂移基线",
        "git_sha": _git_sha(),
        "command": (
            "PL5_OFFLINE=1 /home/trae/pl5-venv/bin/python "
            "scripts/build_golden_vectors_20261229.py "
            f"--train-rows {args.train_rows} --holdout {args.holdout} "
            f"--select-top {args.select_top} --seed {args.seed} --top-k {args.top_k} "
            f"--seq-len {args.seq_len}"
            + (" --no-save-model" if args.no_save_model else "")
        ),
        "data": {
            "source": "data/processed/pl5_processed.csv（经 src.core.data.collector 加载）",
            "total_rows_in_file": int(total_rows),
            "train_rows": int(len(fit_frame)),
            "holdout_rows": int(len(hold_frame)),
            "train_period_range": [
                int(fit_frame["period"].iloc[0]),
                int(fit_frame["period"].iloc[-1]),
            ],
            "holdout_period_range": [
                int(hold_frame["period"].iloc[0]),
                int(hold_frame["period"].iloc[-1]),
            ],
            "feature_count": len(feature_cols),
            "feature_frame_meta": meta.to_dict(),
        },
        "fit_config": {
            "parallel": False,
            "incremental": False,
            "select_top": args.select_top,
            "feature_selection_method": "rfe",
            "honor_contract": False,
            "allow_no_contract": True,
            "allow_no_contract_reason": (
                "沙箱无契约快照 models/feature_versions/latest.json，按任务要求显式放行"
            ),
            "train_rows_capped_from": int(total_rows),
            "train_rows_used": int(len(fit_frame)),
            "v10_modules": {
                "mamba": predictor.mamba_predictor is not None,
                "itransformer": predictor.itransformer_predictor is not None,
                "bayesian": predictor.bayesian_quantifier is not None,
            },
            "is_trained": bool(predictor.is_trained),
            "trained_feature_dim": int(predictor.trained_feature_dim),
        },
        "env": {
            "PL5_OFFLINE": os.environ.get("PL5_OFFLINE"),
            "PL5_ALLOW_NO_CONTRACT": os.environ.get("PL5_ALLOW_NO_CONTRACT"),
            "PL5_FIX_SEED_FOR_PREDICTION": os.environ.get("PL5_FIX_SEED_FOR_PREDICTION"),
            "PL5_FUSION_MODE": os.environ.get("PL5_FUSION_MODE", "(unset=>consensus)"),
        },
        "seed": args.seed,
        "predict": {
            "holdout_draws": len(draws),
            "top_k": args.top_k,
            "recent_original_data_len": args.seq_len,
            "capture_hooks": [
                "_resolve_fusion_weights（实例包装）→ 校准后逐模型概率 + weights",
                "_persist_raw_model_scores（替换）→ 校准前原始向量 + calib（不落盘）",
                "_persist_fusion_trace（替换）→ 融合逐层快照（不落盘）",
            ],
        },
        "counts": _count_replayable(),
        "model_artifact": (str(model_artifact.relative_to(ROOT)) if model_artifact else None),
        "models_dir_untouched": {
            "status_before": models_status_before,
            # status_after_* 是 fit/save_models 之后、main() 整目录还原之前的状态：
            # fit 会写 adaptive_lr_state.json，save_models 会写 model_version_log.json，
            # 二者都在收尾时从 /tmp 备份整目录回滚（故最终 git status 为空）。
            "status_after_fit_pre_restore": models_status_after,
            "restore": "main() finally: 清空 models/ 后从 /tmp 备份整目录回拷",
        },
        "timings_seconds": {
            "feature_engineering": round(feat_seconds, 1),
            "fit": round(fit_seconds, 1),
            "predict_20_draws": round(pred_seconds, 1),
            "total": round(time.time() - t_start, 1),
        },
        "rounding": "floats rounded to 12 decimals",
        "frozen_evidence": "evidence.json（dbr cfg/marginals + probability_shrinkage cfg）",
    }
    (OUT_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    print(json.dumps(
        {
            "out_dir": str(OUT_DIR),
            "draws": len(draws),
            "counts": manifest["counts"],
            "timings": manifest["timings_seconds"],
            "models_status_before": models_status_before,
            "models_status_after": models_status_after,
            "model_artifact": manifest["model_artifact"],
            "is_trained": manifest["fit_config"]["is_trained"],
        },
        ensure_ascii=False, indent=1,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
