"""P2-12 第二十一轮（2026-12-06）：归档源 pre_sale_prediction 缺 uncertainty_detail
时的兜底重算。

实证：归档 2026325 的 ``source=precomputed_reuse``，取自
``logs/pre_sale_prediction.json``（23 键，无该字段）；``final_prediction.json``
（26 键，有）不是归档源。故第十八轮只在 final 路径附加仍导致归档 0 留痕。

本文件锁定 ``_uncertainty_detail_for_position``：
  1. 缺失 → 用纯函数 summary_from_record(fused_probs+model_top_k) 重算，8 键齐全；
  2. 已透传 → 原样保留，不重算；
  3. 配置 disabled → None；
  4. 缺输入 → None（fail-safe，不抛错）；
  5. 只保留 UNCERTAINTY_DETAIL_KEYS 白名单键；
  6. 等价性：top_k/probabilities/uncertainty/weights 前后一致。
"""

import copy
import json

import scripts.prediction_archive as pa

POS = "wan"


def _base_pos():
    # 2026-12-28：fused_probs 是归档事实源，top_k 必须是其合法 Top-8；
    # 旧夹具用 [0.1]*8+[0.05,0.05] 搭配乱序 top_k（自相矛盾），已被写时校验修正。
    fused = [0.09, 0.12, 0.07, 0.18, 0.05, 0.08, 0.10, 0.15, 0.06, 0.10]
    return {
        "top_k": [3, 7, 1, 9, 6, 0, 5, 2],
        "probabilities": [round(round(fused[i], 5), 4) for i in [3, 7, 1, 9, 6, 0, 5, 2]],
        "uncertainty": 0.62,
        "weights_used": {"stacking": 1.0},
        "fused_probs": fused,
        "model_top_k": {
            "a": [3, 7, 1, 9, 0, 5, 2, 8],
            "b": [7, 3, 9, 1, 5, 0, 8, 2],
            "c": [1, 3, 7, 0, 9, 5, 2, 8],
        },
        "conformal_set": [0, 1, 2],
        "conformal_coverage": 0.9,
        "conformal_source": "empirical",
    }


def _patch_io(monkeypatch, saved, tmp_path):
    monkeypatch.setattr(pa, "_load_archive", lambda: {})
    monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
    monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)


def _save(monkeypatch, tmp_path, pos):
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    rec = pa.save_prediction("2099201", {POS: pos})
    return rec["predictions"][POS]


def test_fallback_recomputes_when_missing(monkeypatch, tmp_path):
    pos = _base_pos()
    value_keys = ("top_k", "probabilities", "uncertainty", "weights_used",
                  "fused_probs", "model_top_k")
    before = copy.deepcopy({k: pos[k] for k in value_keys})

    out = _save(monkeypatch, tmp_path, pos)
    ud = out["uncertainty_detail"]
    assert isinstance(ud, dict), "缺失时应兜底重算，不得为 None"
    assert set(ud) == set(pa.UNCERTAINTY_DETAIL_KEYS)
    for k in value_keys:
        assert pos[k] == before[k], f"源位置 {k} 被改动"
        assert out[k] == before[k], f"归档 {k} 不一致"
    json.dumps(out)  # 可序列化


def test_passthrough_preferred_when_present(monkeypatch, tmp_path):
    pos = _base_pos()
    pos["uncertainty_detail"] = {"aleatoric": 0.111, "epistemic": 0.222}
    out = _save(monkeypatch, tmp_path, pos)
    assert out["uncertainty_detail"]["aleatoric"] == 0.111
    assert out["uncertainty_detail"]["epistemic"] == 0.222


def test_disabled_config_yields_none(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pa,
        "_load_prediction_enhancements",
        lambda: {"uncertainty_decomposition": {"enabled": False}},
    )
    out = _save(monkeypatch, tmp_path, _base_pos())
    assert out["uncertainty_detail"] is None


def test_missing_inputs_fail_safe(monkeypatch, tmp_path):
    pos = _base_pos()
    pos.pop("fused_probs")
    pos.pop("model_top_k")
    out = _save(monkeypatch, tmp_path, pos)  # 不抛错
    assert out["uncertainty_detail"] is None


def test_whitelist_only(monkeypatch, tmp_path):
    pos = _base_pos()
    pos["uncertainty_detail"] = {"aleatoric": 0.1, "evil_key": 999}
    out = _save(monkeypatch, tmp_path, pos)
    assert set(out["uncertainty_detail"]) == {"aleatoric"}


# ── 配置读取与重算异常的降级路径（第二十一轮新增代码 184-215 行） ──


def test_load_enhancements_reads_repo_config(monkeypatch):
    monkeypatch.setattr(pa, "_ENHANCEMENT_CFG_CACHE", None)
    cfg = pa._load_prediction_enhancements()
    assert isinstance(cfg, dict)
    assert cfg["uncertainty_decomposition"]["enabled"] is True


def test_load_enhancements_cache_hit_skips_io(monkeypatch):
    cached = {"uncertainty_decomposition": {"enabled": False}}
    monkeypatch.setattr(pa, "_ENHANCEMENT_CFG_CACHE", cached)

    def _boom(*_a, **_k):
        raise AssertionError("缓存命中时不应再读文件")

    monkeypatch.setattr("builtins.open", _boom)
    assert pa._load_prediction_enhancements() is cached


def test_load_enhancements_unreadable_config_is_empty(monkeypatch):
    monkeypatch.setattr(pa, "_ENHANCEMENT_CFG_CACHE", None)
    monkeypatch.setattr("builtins.open", lambda *_a, **_k: (_ for _ in ()).throw(OSError("x")))
    assert pa._load_prediction_enhancements() == {}
    # 异常结果也被缓存，避免每个位置重复尝试 IO
    assert pa._ENHANCEMENT_CFG_CACHE == {}


def test_recompute_exception_yields_none(monkeypatch, tmp_path):
    import src.core.models.uncertainty_decomposition as ud

    def _raise(*_a, **_k):
        raise RuntimeError("recompute failed")

    monkeypatch.setattr(ud, "summary_from_record", _raise)
    out = _save(monkeypatch, tmp_path, _base_pos())
    assert out["uncertainty_detail"] is None


def test_recompute_non_dict_yields_none(monkeypatch, tmp_path):
    import src.core.models.uncertainty_decomposition as ud

    monkeypatch.setattr(ud, "summary_from_record", lambda *_a, **_k: [0.1, 0.2])
    out = _save(monkeypatch, tmp_path, _base_pos())
    assert out["uncertainty_detail"] is None


def test_present_empty_dict_is_not_recomputed(monkeypatch, tmp_path):
    pos = _base_pos()
    pos["uncertainty_detail"] = {}
    out = _save(monkeypatch, tmp_path, pos)
    assert out["uncertainty_detail"] == {}
