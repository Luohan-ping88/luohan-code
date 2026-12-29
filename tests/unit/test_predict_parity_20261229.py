"""端到端零漂移回放：用黄金 pkl + 黄金输入重跑 20 期 ``predict``（2026-12-29 重构验收）。

前置：``deliverables/refactor_20261229/golden/`` 由
``scripts/build_golden_vectors_20261229.py`` 生成（含 ``cases.json`` / ``evidence.json`` /
``model/enhanced_predictor_v10.pkl``）。缺任一即 ``pytest.skip``（**不伪造**）。

为什么需要 ``evidence.json``
--------------------------
``predict`` 在 top3_gap 之后还有两处**读外部文件**的校准：
``_dbr.apply_digit_bias_recalibration``（读 raw_model_scores.jsonl / pl5_history.txt /
scheduler_config_v8.json）与 ``_predictor_runtime.apply_configured_shrinkage``（读同一配置）。
这些文件会被日循环持续改写（实测黄金构建后 7 分钟即被追加），若不冻结，
重放差异来自**证据**而不是**代码**。故构建时把取值快照进 ``evidence.json``，
本测试用同一快照重放，使"代码等价"这一命题可被单独证明。

这不是"削弱断言"：黄金 ``cases.json`` 里的 ``p_final`` 就是在**同一快照**下产生的，
重放必须给出同一结果，否则即真实漂移。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

GOLDEN_DIR = Path(__file__).resolve().parents[2] / "deliverables" / "refactor_20261229" / "golden"
CASES_PATH = GOLDEN_DIR / "cases.json"
EVIDENCE_PATH = GOLDEN_DIR / "evidence.json"
MODEL_PATH = GOLDEN_DIR / "model" / "enhanced_predictor_v10.pkl"

ATOL = 1e-9

pytestmark = pytest.mark.unit


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _require_artifacts() -> dict:
    missing = [p.name for p in (CASES_PATH, EVIDENCE_PATH, MODEL_PATH) if not p.exists()]
    if missing:
        pytest.skip(
            "黄金端到端产物缺失: "
            + ", ".join(missing)
            + "（先跑 scripts/build_golden_vectors_20261229.py，需一次完整 fit）"
        )
    return _load_json(CASES_PATH)


@pytest.fixture(scope="module")
def replay_env():
    """冻结证据 + 加载黄金 pkl，返回 (predictor, cases, trace_capture)。"""
    cases = _require_artifacts()
    evidence = _load_json(EVIDENCE_PATH)

    import src.core.models.enhanced_predictor as ep
    from src.core.models import digit_bias_recalibration as dbr
    from src.core.models import predictor_runtime as prt

    dbr_cfg = dict(evidence["digit_bias_recalibration"]["cfg"] or {})
    marginals = {
        pos: (
            np.asarray(v["pred_marg"], dtype=float),
            np.asarray(v["emp_marg"], dtype=float),
            int(v["n"]),
        )
        for pos, v in (evidence["digit_bias_recalibration"]["marginals"] or {}).items()
    }
    shrink_cfg = dict(evidence["probability_shrinkage"]["cfg"] or {})

    # 模块级属性替换必须先存原实现，模块结束还原（见下方 finally）。
    # 不还原会污染同会话后续用例：实测 test_probability_shrinkage 的
    # mtime 缓存用例会读到这里冻结的 load_shrinkage_cfg（alpha=0.1）而假红。
    _restore: list[tuple[object, str, object]] = [
        (dbr, "_load_cfg", dbr._load_cfg),
        (dbr, "_get_marginals", dbr._get_marginals),
        (prt, "load_shrinkage_cfg", prt.load_shrinkage_cfg),
        (ep, "_persist_fusion_trace", ep._persist_fusion_trace),
        (ep, "_persist_raw_model_scores", ep._persist_raw_model_scores),
        (ep._dguard, "observe", ep._dguard.observe),
        (ep._mpl, "record_model_probs", ep._mpl.record_model_probs),
    ]

    # 冻结末段两处有状态校准（见模块 docstring）
    dbr._load_cfg = lambda cfg=None: dbr_cfg
    dbr._get_marginals = lambda cfg: marginals
    dbr._MARG_CACHE.clear()
    prt.load_shrinkage_cfg = lambda: shrink_cfg

    # 旁路落盘：用内存采集替换两个 append-only 写盘函数（不产生任何文件写入）
    trace_capture: dict = {}
    ep._persist_fusion_trace = lambda period, position, trace: trace_capture.__setitem__(
        (period, position),
        {k: (np.array(v, dtype=float) if isinstance(v, (list, tuple, np.ndarray)) else v)
         for k, v in trace.items()},
    )
    ep._persist_raw_model_scores = lambda *a, **k: None

    # 【O-8 生产零写入】影子通道默认只观测、不改数值，但会向 logs/ 追加文件。
    # 本用例只关心数值等价，故把两个影子观察器置空（对预测结果零影响：
    # _dguard.observe 仅在 mode=shadow 时写日志；_mpl.record_model_probs 只写不读）。
    ep._dguard.observe = lambda *a, **k: None
    ep._mpl.record_model_probs = lambda *a, **k: None

    predictor = ep.EnhancedPL5Predictor()
    predictor.models_dir = GOLDEN_DIR / "model"
    loaded = predictor.load_models(validate_integrity=False)
    assert loaded, "黄金 pkl 加载失败"
    assert predictor.is_trained
    try:
        yield predictor, cases, trace_capture
    finally:
        for obj, attr, orig in reversed(_restore):
            setattr(obj, attr, orig)
        dbr._MARG_CACHE.clear()


def _close(a, b) -> float:
    return float(np.max(np.abs(np.asarray(a, dtype=float) - np.asarray(b, dtype=float))))


class TestEndToEndParity:
    """20 期 × 5 位置，全字段对比黄金 predict_result。"""

    def test_replay_matches_golden(self, replay_env):
        predictor, cases, trace_capture = replay_env
        seed = int(cases.get("seed", 42))
        worst = 0.0
        failures: list[str] = []

        for draw in cases["draws"]:
            np.random.seed(seed + draw["index"])
            recent = {
                k: np.asarray(v, dtype=float) for k, v in draw["recent_original_data"].items()
            }
            result = predictor.predict(
                np.asarray(draw["feature_vector"], dtype=float),
                recent_original_data=recent,
                top_k=int(cases["top_k"]),
                period=int(draw["period"]),
                feature_names=cases["feature_cols"],
            )
            period = int(draw["period"])
            for pos, blk in draw["positions"].items():
                exp = blk["predict_result"]
                got = result[pos]
                tag = f"{period}-{pos}"

                if [int(x) for x in got["top_k"]] != [int(x) for x in exp["top_k"]]:
                    failures.append(f"{tag} top_k {got['top_k']} != {exp['top_k']}")
                if got.get("model_top_k") != exp["model_top_k"]:
                    failures.append(f"{tag} model_top_k")
                if list(got.get("abstained_models") or []) != list(exp["abstained_models"]):
                    failures.append(f"{tag} abstained_models")
                if got.get("fusion_mode") != exp["fusion_mode"]:
                    failures.append(f"{tag} fusion_mode")

                for key in ("probabilities", "fused_probs"):
                    d = _close(got[key], exp[key])
                    worst = max(worst, d)
                    if d > ATOL:
                        failures.append(f"{tag} {key} max|d|={d:.3e}")
                for key in ("weights_used", "weights_effective"):
                    exp_d = exp[key]
                    for name, v in exp_d.items():
                        d = abs(float(got[key][name]) - float(v))
                        worst = max(worst, d)
                        if d > ATOL:
                            failures.append(f"{tag} {key}.{name} d={d:.3e}")
                for key in ("uncertainty", "temperature"):
                    d = abs(float(got[key]) - float(exp[key]))
                    worst = max(worst, d)
                    if d > ATOL:
                        failures.append(f"{tag} {key} d={d:.3e}")

                # 融合逐层快照（阶段级端到端对账）
                tr_new = trace_capture.get((period, pos), {})
                tr_exp = blk["stage_outputs_trace"]
                for layer in (
                    "p_fused",
                    "p_scaled",
                    "p_voted",
                    "consistency",
                    "p_after_mix",
                    "p_after_floor",
                    "p_after_gap",
                    "p_after_swb",
                    "p_after_human",
                    "p_final",
                ):
                    if layer in tr_new and layer in tr_exp:
                        d = _close(tr_new[layer], tr_exp[layer])
                        worst = max(worst, d)
                        if d > ATOL:
                            failures.append(f"{tag} {layer} max|d|={d:.3e}")

        assert not failures, "端到端漂移:\n" + "\n".join(failures[:20]) + f"\n(共 {len(failures)} 项)"
        assert worst <= ATOL, f"max abs diff {worst:.3e} > {ATOL}"

    def test_swb_and_human_corrections_were_noop_in_golden(self, replay_env):
        """黄金构建环境中 SWB 混合与人工校正均未生效（trace 三层逐位相等）。

        若将来证据变化使其生效，本用例会先失败并提示"需重扩黄金"，而不是静默漂移。
        """
        _, cases, _ = replay_env
        for draw in cases["draws"]:
            for pos, blk in draw["positions"].items():
                tr = blk["stage_outputs_trace"]
                assert _close(tr["p_after_swb"], tr["p_after_gap"]) <= ATOL, (draw["period"], pos)
                assert _close(tr["p_after_human"], tr["p_after_swb"]) <= ATOL, (draw["period"], pos)
