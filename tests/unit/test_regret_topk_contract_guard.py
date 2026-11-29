"""在线遗憾权重 · model_top_k 候选数契约守卫 回归锁（2026-10-05）。

背景（实测缺陷）：
  期号 2026222/2026223/2026225~2026229 共 7 期，6 个模型的 model_top_k 均被
  截断为 **3 个候选**。旧守卫 `len(s) >= 1` 会把这类记录照单全收，使其以
  3/10 = 0.30 的命中率基线冒充 8/10 = 0.80 计入模型战绩：
    · 六模型均值被系统性压低约 8.9pp（实测 0.7049 → 0.7941）
    · 各模型被截出的候选不同 ⇒ 相对排名被随机扰动 ⇒ 权重含纯噪声
  且该污染期落在默认 window=60 之内，直接影响生产权重。

回归锁三条（结构性范式）：
  1. 期望值由契约常量推导（CONTRACT_TOPK），不硬编码散落字面量
  2. 断言「截断记录零影响」而非「某数值等于某值」——守卫失效即失败
  3. test_has_teeth 证明本测试非空转：同等内容的**完整**候选记录必须真能改变结果

⚠️ 构造要点：所有模型若命中率完全相同，mean 基线会把差异全部吸收、权重不动，
   导致 teeth 测试假通过。故必须让各模型命中率【不同】（用 hit 名单控制）。
"""

import pytest

from src.core.models import online_regret_weights as rw

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
ALL = list(rw.MODELS)


def _codes(av, include, n_cand):
    miss = [d for d in range(10) if d != av]
    return sorted(([av] + miss[: n_cand - 1]) if include else miss[:n_cand])


def _make(tmp_path, specs, tag):
    """specs: [{"n":期数, "cand":候选数, "hit":命中该期的模型名列表}, ...]

    hit 中的模型候选集包含真值；其余模型不包含。n_cand=3 用于复现截断污染期。
    ⚠️ tag 必须区分：同名会互相覆盖，导致对照双方读到同一份数据（测试空转）。
    """
    import json
    data = {}
    idx = 0
    for sp in specs:
        for _ in range(sp["n"]):
            idx += 1
            period = 2026000 + idx
            hit = set(sp.get("hit", []))
            cand = sp.get("cand", 8)
            preds, actual = {}, {}
            for pi, pos in enumerate(POSITIONS):
                av = (pi + idx) % 10
                actual[pos] = av
                preds[pos] = {
                    "model_top_k": {
                        m: _codes(av, m in hit, cand) for m in ALL
                    },
                    "top_k": list(range(8)),
                }
            data[str(period)] = {"period": period, "reconciled": True,
                                 "actual": actual, "predictions": preds}
    p = tmp_path / ("archive_%s.json" % tag)
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


BASE = [{"n": 4, "cand": 8, "hit": ["mamba"]}, {"n": 6, "cand": 8, "hit": []}]
EXTRA = {"n": 3, "hit": ["mamba", "stacking"]}


@pytest.fixture()
def state_path(tmp_path, monkeypatch):
    """把状态文件重定向到 tmp，杜绝写生产台账。"""
    monkeypatch.setattr(rw, "STATE_PATH", tmp_path / "regret_weights.json")
    return rw.STATE_PATH


def test_contract_topk_matches_production_contract():
    """契约候选数必须是 8（与 enhanced_predictor 落盘 argsort(...)[:8] 对齐）。"""
    assert rw.CONTRACT_TOPK == 8


def _run(tmp_path, monkeypatch, arch, tag):
    """每次调用用【独立】状态目录：update_from_archive 会落盘权重，
    若复用同一 STATE_PATH，第二次调用会把第一次的结果当成 cur 起点，
    污染「截断记录是否零影响」的对照。"""
    sp = tmp_path / tag / "regret_weights.json"
    sp.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(rw, "STATE_PATH", sp)
    return rw.update_from_archive(archive_json=arch, shrink=0.0)


def test_truncated_records_have_zero_influence(tmp_path, monkeypatch):
    """【核心】3-候选截断记录必须被完全跳过 —— 权重与「不含这些记录」时完全一致。

    截断记录设为 hit=['mamba','stacking']（真值在候选内 ⇒ 旧逻辑会记满分），
    若守卫失效，mamba/stacking 相对权重必被显著推高 ⇒ 断言失败。
    """
    clean = _make(tmp_path, BASE, "clean")
    dirty = _make(tmp_path, BASE + [dict(EXTRA, cand=3)], "dirty")

    w_clean = _run(tmp_path, monkeypatch, clean, "clean")["weights"]
    w_dirty = _run(tmp_path, monkeypatch, dirty, "dirty")["weights"]

    for m in ALL:
        assert abs(w_clean[m] - w_dirty[m]) < 1e-9, (
            f"{m}: 截断记录仍在影响权重 {w_clean[m]} vs {w_dirty[m]}"
        )


def test_has_teeth(tmp_path, monkeypatch):
    """反证：同等内容的【完整 8 候选】记录必须真能改变权重。

    若本条也通过「零影响」，说明上一条截断测试是空转的 ⇒ 必须失败。
    """
    base = _make(tmp_path, BASE, "tooth_base")
    plus = _make(tmp_path, BASE + [dict(EXTRA, cand=8)], "tooth_plus")

    w_base = _run(tmp_path, monkeypatch, base, "base")["weights"]
    w_plus = _run(tmp_path, monkeypatch, plus, "plus")["weights"]

    diffs = {m: abs(w_base[m] - w_plus[m]) for m in ALL}
    assert max(diffs.values()) > 1e-6, (
        f"完整 8 候选记录竟未改变任何权重 {diffs} ⇒ 上一条截断测试可能是空转的"
    )


def test_all_models_truncated_falls_back_safely(tmp_path, state_path):
    """窗口内全是截断记录 ⇒ 无有效样本 ⇒ 安全回退，绝不崩溃、绝不产出非法分布。"""
    only_bad = _make(tmp_path, [{"n": 10, "cand": 3, "hit": ALL}], "only_bad")
    res = rw.update_from_archive(archive_json=only_bad, shrink=0.0)
    assert res.get("ok") is True
    assert res.get("skipped") is True
    w = res.get("weights")
    if w is not None:  # 尚无历史权重文件时合法返回 None
        assert all(v >= 0 for v in w.values())
        assert abs(sum(w.values()) - 1.0) < 1e-6
