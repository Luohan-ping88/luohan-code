#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SSL 预训练 vs 生产主链：训练参数 / 特征策略实际差异对照（只读）。

【2026-11-07 客户要求】"让自监督学习模型看到训练参数和特征策略的实际差异"。

回答的问题：SSL 预训练用的参数/特征，与生产主链**实际**训练用的参数/特征，
差异到底在哪、有多大、影响什么。

三份真源（全部只读，绝不写生产）：
  1. SSL 侧   : ``.tmp/ssl_bridge/active.json``（离线产物，含 config_snapshot 预训练参数）
                 + ``config/ssl_bridge.json``（桥接策略）
  2. 生产参数 : ``data/archive/prediction_archive.json`` 最新有效期的
                 ``training_info.param_snapshot``（2026-11-03 A1 起，归档时刻采集的
                 stacking 超参 / lr 状态 / ensemble 策略，见 collect_param_snapshot）
  3. 特征契约 : ``models/feature_config_v9.json``（20 特征族，策略真源）
                 + ``models/enhanced_predictor_v10.pkl`` 顶层 ``feature_cols``（171 列，契约真源）
                 vs SSL 输入（``src/core/ssl_pretrain/data.py::load_snapshot`` 只取
                 period+5 位数字 ⇒ SSL 工作在 5 维原始数字空间）

输出：``results/ssl_param_diff/ssl_param_diff_<时间戳>.json`` + 同名 ``.md``。
⛔ 不改 SSL 产物、不写 logs/ models/ data/ config/ 任何生产哨兵根。
用法：venv/Scripts/python.exe scripts/ssl_param_diff.py [--open-dir]
"""
from __future__ import annotations

import argparse
import io
import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
SSL_ARTIFACT = ROOT / ".tmp" / "ssl_bridge" / "active.json"
SSL_BRIDGE_CFG = ROOT / "config" / "ssl_bridge.json"
FEATURE_CFG = ROOT / "models" / "feature_config_v9.json"
PKL_PATH = ROOT / "models" / "enhanced_predictor_v10.pkl"
OUT_DIR = ROOT / "results" / "ssl_param_diff"


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return {"_error": repr(e)}


def _latest_valid_param_snapshot(arch: dict) -> tuple[str | None, dict]:
    """最新一条「对账有效」且带 param_snapshot 的归档记录。"""
    best_key, best_snap = None, {}
    for key in sorted(arch.keys(), key=str):
        rec = arch.get(key) or {}
        if not isinstance(rec, dict):
            continue
        if (rec.get("reconciliation") or {}).get("valid", True) is False:
            continue  # 回溯补录期的参数快照不代表当期训练
        snap = ((rec.get("training_info") or {}).get("param_snapshot")) or {}
        if isinstance(snap, dict) and snap and "error" not in snap:
            best_key, best_snap = str(rec.get("period") or key), snap
    return best_key, best_snap


def _pkl_feature_cols() -> tuple[int, list[str], str]:
    """契约真源：pkl 顶层 feature_cols（只读加载）。"""
    try:
        with io.open(PKL_PATH, "rb") as fh:
            data = pickle.load(fh)
        cols = data.get("feature_cols") if isinstance(data, dict) else None
        if isinstance(cols, list) and cols:
            return len(cols), [str(c) for c in cols], str(PKL_PATH.name)
    except Exception as e:
        return 0, [], f"加载失败: {e!r}"
    return 0, [], "pkl 无 feature_cols"


def build_diff() -> dict:
    artifact = _read_json(SSL_ARTIFACT)
    bridge_cfg = _read_json(SSL_BRIDGE_CFG)
    feature_cfg = _read_json(FEATURE_CFG)
    arch = _read_json(ARCHIVE)

    snap_period, snap = _latest_valid_param_snapshot(arch if isinstance(arch, dict) else {})
    ssl_cfg = artifact.get("config_snapshot") if isinstance(artifact, dict) else {}
    ssl_cfg = ssl_cfg if isinstance(ssl_cfg, dict) else {}
    n_cols, cols, pkl_note = _pkl_feature_cols()
    families = sorted(feature_cfg.keys()) if isinstance(feature_cfg, dict) else []
    families = [f for f in families if not f.startswith("_")]

    ssl_params = {
        "objective": ssl_cfg.get("objective"),
        "drift_lambda": ssl_cfg.get("drift_lambda"),
        "perturb_profile": ssl_cfg.get("perturb_profile"),
        "seed": ssl_cfg.get("seed"),
        "ab_arm": ssl_cfg.get("ab_arm"),
        "repeats": ssl_cfg.get("repeats"),
        "offline_only": ssl_cfg.get("offline_only"),
        "data_window": artifact.get("data_window") if isinstance(artifact, dict) else None,
        "final_verdict": artifact.get("final_verdict") if isinstance(artifact, dict) else None,
    }
    prod_params = {
        "period": snap_period,
        "stacking_hyperparams": snap.get("hyperparams"),
        "best_cv_score": snap.get("best_cv_score"),
        "lr": snap.get("lr"),
        "ensemble": snap.get("ensemble"),
        "evolution": snap.get("evolution"),
        "snapshot_kind": snap.get("snapshot_kind"),
        "captured_at": snap.get("captured_at"),
        "source_staleness_hours": snap.get("sources"),
    }
    prod_feat = {
        "contract_cols": n_cols,
        "contract_source": pkl_note,
        "feature_families_config_v9": families,
        "family_count": len(families),
        "bridge_require_contract_cols": bridge_cfg.get("require_contract_cols"),
        "bridge_feature_contract_source": bridge_cfg.get("feature_contract_source"),
    }
    ssl_feat = {
        "input_space": "raw_digits_5d (period,wan,qian,bai,shi,ge)",
        "input_dim": 5,
        "uses_171_contract": False,
        "note": "src/core/ssl_pretrain/data.py::load_snapshot 只取 6 列原始数字",
    }

    dims = []
    # 维度1：特征空间
    dims.append({
        "dimension": "特征空间",
        "ssl": ssl_feat,
        "production": {"input_dim": n_cols, "space": "handcrafted_features_171d", **{k: v for k, v in prod_feat.items() if k != "contract_cols"} , "contract_cols": n_cols},
        "verdict": "ORTHOGONAL" if n_cols > 0 else "UNKNOWN",
        "impact": (
            "SSL 与主链工作在两个不相交的输入空间：SSL 在 5 维原始数字上做 "
            "f1_masked_denoise，主链在 171 列手工特征上监督拟合。SSL 预训练参数"
            "（objective/drift_lambda/perturb/seed/repeats）没有一个作用在 171 列"
            "契约上；在 NOT_ADMITTED + apply_to_prediction=false 下对预测数值影响为 0。"
            "若要 SSL 真正支持主链，必须先把两者映射到同一特征空间（当前不存在该映射）。"
        ) if n_cols > 0 else "契约未读取到，需人工核查 pkl。",
    })
    # 维度2：训练参数
    diffs = []
    if isinstance(prod_params.get("ensemble"), dict):
        ens = prod_params["ensemble"]
        for k_prod, k_ssl in (
            ("method", "objective"),
            ("feature_selection", "perturb_profile"),
        ):
            if ens.get(k_prod) is not None and ssl_params.get(k_ssl) is not None:
                if str(ens.get(k_prod)) != str(ssl_params.get(k_ssl)):
                    diffs.append(f"生产 {k_prod}={ens.get(k_prod)!r} vs SSL {k_ssl}={ssl_params.get(k_ssl)!r}")
    dims.append({
        "dimension": "训练参数",
        "ssl": ssl_params,
        "production": prod_params,
        "verdict": "DIFFERS" if (diffs or not prod_params.get("stacking_hyperparams")) else "PARTIAL",
        "diff_examples": diffs[:6],
        "impact": (
            "两套参数属于不同范式：SSL 是自监督目标（掩码去噪 + 漂移正则），"
            "生产是监督集成（stacking 超参 + lr 调度 + ensemble 权重）。参数名几乎"
            "无交集，不存在『同一参数两边不一致』的问题；真正的问题是把 SSL 的"
            "参数产物接到主链前，缺少可验证的迁移路径。"
        ),
    })
    # 维度3：数据窗口
    dw = ssl_params.get("data_window")
    dims.append({
        "dimension": "数据窗口",
        "ssl": dw,
        "production": {"period": snap_period, "note": "主链训练窗口见 pkl/data_count（归档 training_info）"},
        "verdict": "OVERLAPS" if isinstance(dw, list) and len(dw) == 2 else "UNKNOWN",
        "impact": "SSL 快照窗口覆盖 2004001 至最新，与主链同一份 CSV 真源；窗口本身不是差异点。",
    })

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "ssl_artifact": str(SSL_ARTIFACT.relative_to(ROOT)),
        "artifact_exists": SSL_ARTIFACT.exists(),
        "bridge_enabled": bridge_cfg.get("enabled"),
        "apply_to_prediction": bridge_cfg.get("apply_to_prediction"),
        "dimensions": dims,
        "production_feature_contract": prod_feat,
        "notes": [
            "本报告只读；不改 SSL 产物、不写生产哨兵根。",
            "生产参数快照口径=at_archive_time（归档时刻读到的值，非训练内存快照）。",
            "有效口径：只取 reconciliation.valid != False 的归档期（回溯补录期参数不代表当期）。",
        ],
    }


def render_md(d: dict) -> str:
    L = ["# SSL 预训练 vs 生产主链：训练参数 / 特征策略实际差异", ""]
    L.append(f"> 生成时间 {d['generated_at']} · 产物 {d['ssl_artifact']}（存在={d['artifact_exists']}）"
             f" · bridge.enabled={d['bridge_enabled']} · apply_to_prediction={d['apply_to_prediction']}")
    L.append("")
    for dim in d["dimensions"]:
        v = dim.get("verdict", "?")
        L.append(f"## {dim['dimension']} — **{v}**")
        L.append("")
        L.append(f"- **SSL 侧**: `{json.dumps(dim.get('ssl'), ensure_ascii=False, default=str)}`")
        prod = dim.get("production") or {}
        slim = {k: prod.get(k) for k in list(prod)[:8]}
        L.append(f"- **生产侧**: `{json.dumps(slim, ensure_ascii=False, default=str)}`")
        if dim.get("diff_examples"):
            L.append("- **差异点**: " + "；".join(dim["diff_examples"]))
        L.append(f"- **影响**: {dim.get('impact', '')}")
        L.append("")
    L.append("## 特征契约明细")
    pf = d.get("production_feature_contract") or {}
    L.append(f"- 契约列数：**{pf.get('contract_cols')}**（真源 {pf.get('contract_source')}）")
    L.append(f"- 特征族（feature_config_v9.json，{pf.get('family_count')} 族）："
             f"{', '.join(pf.get('feature_families_config_v9') or [])}")
    L.append("")
    for note in d.get("notes") or []:
        L.append(f"> {note}")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--open-dir", action="store_true", help="生成后打印输出目录")
    args = ap.parse_args()

    d = build_diff()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    jp, mp = OUT_DIR / f"ssl_param_diff_{stamp}.json", OUT_DIR / f"ssl_param_diff_{stamp}.md"
    jp.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    mp.write_text(render_md(d), encoding="utf-8")
    print(f"✅ JSON: {jp}")
    print(f"✅ MD  : {mp}")
    for dim in d["dimensions"]:
        print(f"  [{dim['verdict']:9s}] {dim['dimension']}")
    if args.open_dir:
        print(OUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
