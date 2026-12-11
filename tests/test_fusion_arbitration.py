"""融合仲裁层回归（P0-1/P0-2 · T01–T05）。

这批断言的存在意义：T02 是「把四选一 if/elif 换成单点收敛口」的重构，唯一可接受的
验收标准是**浮点逐位等价**（A3）；而 T03/T04 的验收标准是**「叙述必须由真源派生」**。
两者都不能靠"看起来对"判断，必须逐位/逐条断言。故固化为常驻测试，由 22:45
审计门的 pytest 每轮强制复验。

铁律遵守：
  * 不写任何生产文件 —— 台账目录一律指向 ``tmp_path``；
  * 不 import guard / keepalive；
  * 不构造 ``EnhancedPL5Predictor()`` 全量实例（会加载 pkl），用
    ``object.__new__`` + 最小属性注入，零 IO。
"""
from __future__ import annotations

import ast
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from src.core.fusion.artifact_registry import build_registry
from src.core.fusion.ledger import (
    MUTATION_APPLIED_LOG,
    MUTATION_SOURCE_FILE,
    ArbitrationLedger,
    MutationAnchorError,
    flush_all_ledgers,
    reset_ledgers,
    resolve_mutation_source_lines,
)
from src.core.fusion.weight_arbiter import (
    CANDIDATE_SOURCES,
    MODULE_SCOPE,
    ORDER,
    ArbitrationConfig,
    FusionCandidate,
    FusionContext,
    FusionWeightArbiter,
)
from src.core.models.enhanced_predictor import EnhancedPL5Predictor

# 10-27 生产实测 strategy 权重（final_prediction.json 五位置 weights_used 同值）
ANCHOR = np.array([0.2933, 0.08, 0.08, 0.1533, 0.1867, 0.2067], dtype=float)
UNIFORM6 = [np.full(10, 0.1) for _ in range(6)]
FEATURES = np.zeros((1, 171), dtype=float)


@pytest.fixture(autouse=True)
def _isolate_ledger():
    """每个测试前后清空进程内台账单例，避免跨用例串行污染。"""
    reset_ledgers()
    yield
    reset_ledgers()


def _cfg(tmp_path: Path, *, enabled: bool = True, mode: str = "strategy_override") -> ArbitrationConfig:
    c = ArbitrationConfig.default()
    c.enabled = enabled
    c.mode = mode
    c.collect_dynamic_shadow = False
    c.weight_set_apply = False
    c.ledger_dir = str(tmp_path)
    c.ledger_enabled = True
    return c


def _fake_predictor(strategy_weights=None) -> EnhancedPL5Predictor:
    p = object.__new__(EnhancedPL5Predictor)
    p._strategy_weights = strategy_weights
    p.rl_optimizer = None
    p._prev_weights = None
    p.weights = {k: 0.25 for k in ORDER}
    return p


def _resolve(p, cfg, model_weights=None, use_rl=True, pos="wan", period=2026287):
    p._fusion_cfg_cache = cfg
    return p._resolve_fusion_weights(
        model_weights, FEATURES, *UNIFORM6, use_rl, pos=pos, period=period
    )


def _legacy(p, model_weights=None, use_rl=True):
    return p._legacy_resolve_fusion_weights(model_weights, FEATURES, *UNIFORM6, use_rl)


# --------------------------------------------------------------------- T01 常量与纯函数


def test_t01_order_and_candidate_sources_fixed():
    assert ORDER == ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
    assert len(CANDIDATE_SOURCES) == 7
    assert len(set(CANDIDATE_SOURCES)) == 7


def test_t01_code_default_is_fail_closed():
    """代码内建兜底必须 enabled=False（L3 fail-closed），与 config 文件的 true 无关。"""
    d = ArbitrationConfig.default()
    assert d.enabled is False
    assert d.mode == "strategy_override"
    assert d.collect_dynamic_shadow is False
    assert d.weight_set_apply is False


def test_t01_gate_weight_set_shadow_when_apply_off(tmp_path):
    rec = {
        "period": "2026286",
        "scheme": "drop_itransformer",
        "selection": {"q_value": 0.001, "perm_p": 0.001, "stable_windows": 3},
    }
    gate = FusionWeightArbiter.gate_weight_set(rec, rec, _cfg(tmp_path))
    assert str(gate["verdict"]).upper() == "SHADOW"
    assert "apply_switch" in gate["failed_gates"]


def test_t01_rebuild_weight_set_zeroes_itransformer():
    ws = FusionWeightArbiter.rebuild_weight_set({"weights": dict(zip(ORDER, ANCHOR))}, "drop_itransformer")
    assert ws is not None
    assert ws["itransformer"] == 0.0
    assert abs(sum(v for k, v in ws.items() if k != "itransformer") - 1.0) < 1e-9


# --------------------------------------------------------------------- T02 逐位等价（A3）


def test_t02_strategy_anchor_bit_identical_to_legacy(tmp_path):
    """strategy 锚（10-27 生产实际路径）：legacy 与 arb 必须逐位相同。

    ⛔ 用 ``np.array_equal``，**禁止 allclose** —— 1e-13 的漂移正是本测试要防的缺陷。
    """
    p = _fake_predictor(ANCHOR.copy())
    w_leg = _legacy(p)
    w_arb = _resolve(p, _cfg(tmp_path))
    assert np.array_equal(w_leg, w_arb)
    assert np.array_equal(w_arb, ANCHOR)


def test_t02_explicit_anchor_bit_identical_to_legacy(tmp_path):
    """显式权重锚：legacy 先做 ``/(sum+1e-12)``，仲裁器必须在候选构造端复现。

    历史缺陷：采集端未复现该归一 ⇒ 0.3 变 0.2999999999997（差 1e-13）。
    """
    expl = [0.30, 0.10, 0.05, 0.15, 0.20, 0.20]
    p = _fake_predictor(ANCHOR.copy())
    w_leg = _legacy(p, model_weights=expl)
    w_arb = _resolve(p, _cfg(tmp_path), model_weights=expl)
    assert np.array_equal(w_leg, w_arb)


def test_t02_dynamic_anchor_bit_identical_to_legacy(tmp_path):
    """dynamic 锚：legacy 做 ``/sum``（无 eps），采集端必须复现。

    ⚠ 故意用 sum≠1 的向量 —— sum==1 时 ``/sum`` 恰好是恒等，会让缺陷漏测。
    """
    p = _fake_predictor(None)
    p._get_dynamic_weights = lambda *a, **k: np.array([0.60, 0.40, 0.30, 0.30, 0.20, 0.20])
    w_leg = _legacy(p)
    w_arb = _resolve(p, _cfg(tmp_path))
    assert np.array_equal(w_leg, w_arb)
    assert np.array_equal(w_arb, np.array([0.3, 0.2, 0.15, 0.15, 0.1, 0.1]))


def test_t02_disabled_falls_back_to_legacy(tmp_path):
    """enabled=false ⇒ 直接 legacy（A9 档 1 代码级回滚），结果逐位一致。"""
    p = _fake_predictor(ANCHOR.copy())
    w_off = _resolve(p, _cfg(tmp_path, enabled=False))
    assert np.array_equal(w_off, ANCHOR)


def test_t02_exception_fails_closed(tmp_path, monkeypatch):
    """Core 抛异常 ⇒ fail-closed 回退 legacy，**绝不上抛**（R3）。"""
    import src.core.fusion.weight_arbiter as mod

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(mod, "resolve_fusion_weights", _boom)
    p = _fake_predictor(ANCHOR.copy())
    w = _resolve(p, _cfg(tmp_path))
    assert np.array_equal(w, ANCHOR)


def test_t02_strategy_override_has_no_side_effects(tmp_path):
    """strategy_override 下不得触碰 self.weights / _prev_weights / _get_dynamic_weights。"""
    p = _fake_predictor(ANCHOR.copy())
    before = dict(p.weights)
    calls = {"n": 0}

    def _tripwire(*a, **k):
        calls["n"] += 1
        return np.array([0.2] * 6)

    p._get_dynamic_weights = _tripwire
    _resolve(p, _cfg(tmp_path))
    assert p.weights == before
    assert p._prev_weights is None
    assert calls["n"] == 0


def test_t02_ledger_five_positions_seven_candidates(tmp_path):
    """台账 5 位置 × 1 条，每条 candidates 恒 7 条（A1：缺失也占位）。"""
    p = _fake_predictor(ANCHOR.copy())
    cfg = _cfg(tmp_path)
    pos = ["wan", "qian", "bai", "shi", "ge"]
    for _p in pos:
        _resolve(p, cfg, pos=_p)

    flush_all_ledgers()  # P0-2 批量化：读盘前先收口缓冲
    files = list(tmp_path.glob("fusion_weight_arbitration_*.jsonl"))
    assert len(files) == 1
    recs = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(recs) == 5
    assert sorted(r["position"] for r in recs) == sorted(pos)
    assert {len(r["candidates"]) for r in recs} == {7}
    assert {r["anchor_source"] for r in recs} == {"strategy_weights"}
    assert all(r["bit_identical_to_anchor"] is True for r in recs)


def test_t02_ledger_dedups_identical_decisions(tmp_path):
    """同一 (cycle, period, position, 决策) 重复 predict 只落一行。

    背景：predict() 单周期实测被调用上百次，每次 append 都 fsync（p50≈16.7ms），
    不去重会把台账刷成噪声并增加约 12s/周期。
    """
    p = _fake_predictor(ANCHOR.copy())
    cfg = _cfg(tmp_path)
    for _ in range(6):
        _resolve(p, cfg, pos="wan", period=2026287)

    flush_all_ledgers()  # P0-2 批量化：读盘前先收口缓冲
    files = list(tmp_path.glob("fusion_weight_arbitration_*.jsonl"))
    recs = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(recs) == 1

    # 决策变化（不同 period）⇒ 必须新增一行
    _resolve(p, cfg, pos="wan", period=2026288)
    flush_all_ledgers()  # P0-2 批量化：读盘前先收口缓冲
    recs = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(recs) == 2


def test_t02_ledger_flush_failure_requeues_buffer(tmp_path, monkeypatch):
    """P0-2 批量化：落盘失败必须回填缓冲，恢复后不得丢行。

    回归背景：``flush()`` 在 try 之前就把 ``lines`` 从 ``_buf`` 取出；若
    ``_rotate_if_needed`` / ``open`` 抛异常且 except 只打 warning，该批数据
    永久丢失，与 ``append`` docstring 的失败保障不符。
    """
    led = ArbitrationLedger(
        cycle="2026-11-08", ledger_dir=str(tmp_path), enabled=True, fsync=False
    )
    led.append({"position": "wan"})

    def _boom(*_a, **_k):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(led, "_rotate_if_needed", _boom)
    led.flush()
    assert len(led._buf) == 1, "落盘失败后该批必须回填缓冲（否则永久丢失）"

    monkeypatch.undo()
    led.flush()
    recs = [json.loads(x) for x in led.path.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(recs) == 1, f"恢复后应恰好落 1 行，实际 {len(recs)}"
    assert recs[0]["position"] == "wan"


def test_t02_competing_weight_source_is_collected_not_fabricated():
    """D8：``evaluation_feedback_weights`` 必须作为**独立候选**入册并注明「落败」。

    反面（缺陷形态）：不适配器注入 ⇒ 台账记成 ``available=False``，把"存在但没赢"
    误读成"候选源不存在"，使静默丢弃的判读反向失真。
    """
    cfg = ArbitrationConfig.default()
    cfg.enabled = True
    EF = {"stacking": 0.24, "hmm": 0.08, "copula": 0.08, "bsts": 0.18, "mamba": 0.22,
          "itransformer": 0.20}
    ctx = FusionContext(
        position="wan",
        strategy_weights=ANCHOR,
        evaluation_feedback_weights=EF,
        applied_strategy_weights=None,
        ab_active=False,
        cycle="2026-10-28",
        target_period=2026287,
    )
    arb = FusionWeightArbiter(cfg)
    cands = arb.collect_candidates(ctx)
    dec = arb.arbitrate(cands)

    by = {c.source: c for c in cands}
    ef = by["evaluation_feedback_weights"]
    assert ef.available is True, ef.unavailable_reason
    assert np.array_equal(np.asarray(ef.weights, dtype=float), np.array([EF[k] for k in ORDER]))
    assert ef.adopted is False
    assert ef.reject_reason == "COMPETING_SOURCE_LOSE_TO_STRATEGY"
    assert dec.anchor_source == "strategy_weights"
    assert dec.bit_identical_to_anchor is True


def test_t01_config_file_only_deviates_from_default_on_enabled():
    """出厂配置必须「只在 enabled 上偏离 fail-closed 默认」。

    意义：``mode`` 一旦被改成 ``learned_delta`` / ``arbitrated``，融合权重就不再与
    10-27 基线逐位一致。本测试把「默认许可是位等价」这条锁死，避免有人改配置
    顺手把模式一起改了却没人发现。
    """
    from src.core.fusion.weight_arbiter import load_config

    c = load_config()
    d = ArbitrationConfig.default()
    assert c.enabled is True, "出厂应开启（影子/位等价），否则整条链不产出台账"
    assert c.mode == "strategy_override"
    assert c.collect_dynamic_shadow is False, "影子采集会触发 _get_dynamic_weights 副作用"
    assert c.weight_set_apply is False, "影子一律不得改 p_final（R3）"
    for k in (
        "mode",
        "collect_dynamic_shadow",
        "weight_set_apply",
        "ledger_enabled",
        "ledger_dir",
        "w_min_floor",
        "max_abs_delta",
        "max_linf_delta",
        "q_threshold",
        "perm_threshold",
        "stable_windows_required",
        "freshness_limit_hours",
    ):
        assert getattr(c, k) == getattr(d, k), f"{k} 偏离默认: {getattr(c, k)!r} != {getattr(d, k)!r}"
    assert all(c.candidate_sources.values()), c.candidate_sources


def test_t01_env_ledger_dir_override_keeps_writes_out_of_logs(tmp_path, monkeypatch):
    """``PL5_FUSION_LEDGER_DIR`` 必须能把台账挡在 logs/ 之外。

    这条防线不是洁癖：本仓 20+ 处用例真实调用 ``predict()``，一旦台账落到
    ``logs/`` 就成了「新增生产文件」⇒ O-8 哨兵 hard 项 ⇒ pytest 非 0 退出
    ⇒ 22:45 审计门 GATE_BLOCK（爆炸半径 ≈23h）。同时本用例走**真实配置链路**
    （不注入 cfg），顺带验证 config/fusion_arbitration.json 能被正确加载。
    """
    monkeypatch.setenv("PL5_FUSION_LEDGER_DIR", str(tmp_path))
    repo_logs = Path(__file__).resolve().parents[1] / "logs"

    def _snap():
        out = {}
        for p in repo_logs.glob("fusion_weight_arbitration_*.jsonl"):
            st = p.stat()
            out[p.name] = (st.st_mtime_ns, st.st_size)
        return out

    # 【2026-10-30】判据从"生产 logs/ 目录里无同名 jsonl"改为"本次调用前后快照
    # 一致"。历史日循环写入的 fusion_weight_arbitration_*.jsonl 会长期滞留 logs/，
    # 旧判据（目录是否有文件）自 10-28 首个生产台账诞生起即注定失败；改判据后
    # 历史文件在 before/after 都在且未变即通过，只有本次真写 logs/（新增文件或
    # append 改动当天文件的 mtime/size）才失败，牙齿保留。
    # 边界：若测试窗口内恰有外部生产/并发进程新写同名 jsonl，差集可能假阳性；
    # 当前主链已停、fusion 台账仅 predict 链写入，故安全。不收窄判据以保留对
    # 当天文件 append 改动的检测能力。
    before = _snap()
    p = _fake_predictor(ANCHOR.copy())
    w = p._resolve_fusion_weights(None, FEATURES, *UNIFORM6, True, pos="wan", period=2026287)
    assert np.array_equal(w, ANCHOR)

    flush_all_ledgers()  # P0-2 批量化：读盘前先收口缓冲
    assert list(tmp_path.glob("fusion_weight_arbitration_*.jsonl")), "台账未落到沙箱目录"
    after = _snap()
    assert after == before, (
        f"台账泄漏到生产 logs/: 新增={sorted(set(after) - set(before))} "
        f"改动={sorted(k for k in after.keys() & before.keys() if after[k] != before[k])}"
    )


_FUSED_MODELS = ["p_stacking", "p_hmm", "p_copula", "p_bsts", "p_mamba", "p_itransformer"]


def _flatten_add(node):
    """把 ``a + b + c`` 的 BinOp 链摊平成叶子列表（保持左结合顺序）。"""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _flatten_add(node.left) + _flatten_add(node.right)
    return [node]


def test_t02_p_fused_block_unchanged():
    """``p_fused`` 装配必须仍是「六分量加权和 + 固定分量顺序」（语义级锁）。

    [O-131 2026-11-03] 原实现是逐字 ``block in src``，把变量名一起锁死。
    2026-11-03 的 F2 改动（客户拍板：弃权模型不占权重）把 ``weights`` 换成
    弃权剔除后重归一化的 ``_weff``，融合式语义、分量顺序、维度全部未变，
    仅字面量变了 ⇒ 原断言变过严假红（22:45 审计门 P3 因此 BLOCK）。
    改为 AST 语义断言（比字面量更强）：
      1. 存在 6 项相加，每项形如 ``<w>[i] * <p_model>``，i 为 0..5 且顺序固定；
      2. 六项权重必须来自**同一个**权重变量（禁混源）；
      3. 该权重变量必须由 ``weights`` 派生（禁凭空造权重、禁换真源）。
    逐字锁不再保留：它只能证明「文本没变」，不能证明「语义没变」。
    """
    src = (Path(__file__).resolve().parents[1] / "src" / "core" / "models" / "enhanced_predictor.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(src)

    blocks = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "p_fused" for t in node.targets):
            continue
        if not isinstance(node.value, ast.BinOp):
            continue
        terms = _flatten_add(node.value)
        if len(terms) != len(_FUSED_MODELS):
            continue
        pairs, ok = [], True
        for i, term in enumerate(terms):
            if not (isinstance(term, ast.BinOp) and isinstance(term.op, ast.Mult)):
                ok = False
                break
            left, right = term.left, term.right
            if isinstance(left, ast.Subscript) and isinstance(right, ast.Name):
                w_node, m_node = left, right
            elif isinstance(right, ast.Subscript) and isinstance(left, ast.Name):
                w_node, m_node = right, left
            else:
                ok = False
                break
            if not isinstance(w_node.value, ast.Name):
                ok = False
                break
            idx = w_node.slice
            if not (isinstance(idx, ast.Constant) and idx.value == i):
                ok = False
                break
            pairs.append((w_node.value.id, m_node.id))
        if ok and [p[1] for p in pairs] == _FUSED_MODELS:
            blocks.append(pairs)

    assert blocks, (
        "未找到 p_fused 的六分量加权和装配块（结构被改或已删除）："
        "期望 6 项形如 <w>[0]*p_stacking ... <w>[5]*p_itransformer"
    )

    for pairs in blocks:
        wvars = {p[0] for p in pairs}
        assert len(wvars) == 1, "p_fused 六项权重来自多个变量，结构异常: %s" % (pairs,)
        wvar = wvars.pop()
        derived = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == wvar for t in node.targets
            ):
                if any(isinstance(s, ast.Name) and s.id == "weights" for s in ast.walk(node.value)):
                    derived = True
                    break
        assert derived, (
            "%s 未由 weights 派生（权重真源被替换或凭空构造），p_fused 装配链非法" % wvar
        )

    # 原四选一分支只允许存在于 _legacy_ 方法中
    # 【大文件拆分 2026-11-30】_resolve_fusion_weights 已迁至权重 Mixin，
    # 合并扫描两份真源，避免拆分导致断言假红。
    mixin = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "core"
        / "models"
        / "_predictor_weight_mixin.py"
    ).read_text(encoding="utf-8")
    assert (src + mixin).count("elif self._strategy_weights is not None:") == 1


# --------------------------------------------------------------------- T03 OC 叙述 × 真源


def test_t03_source_mismatch_zero(tmp_path):
    """OC 的 verdict 必须由配置真源派生；硬编码「default OFF」与 config 矛盾即失败。

    【2026-11-30】改用 tmp_path 构造完整真源（config + 五份 logs 证据），
    不再依赖干净克隆里不存在的生产 ``logs/applied_strategy_weights.json``。
    """
    from src.core.observability.oc_control import collect_learning_actuators

    class _Bus:
        def __init__(self):
            self.events = []

        def emit(self, **kw):
            self.events.append(kw)

    class _Builder:
        def __init__(self):
            self.gates = {}

    root = tmp_path
    (root / "config").mkdir()
    (root / "config" / "scheduler_config_v8.json").write_text(
        json.dumps(
            {
                "prediction_enhancements": {"regret_apply": True, "regime_apply": True},
                "orientation_head": {"enabled": False, "apply_weight": 0},
            }
        ),
        encoding="utf-8",
    )
    logs = root / "logs"
    logs.mkdir()
    for name in (
        "experience_replay_policy.json",
        "regret_weights.json",
        "regime_state.json",
        "applied_strategy_weights.json",
    ):
        (logs / name).write_text("{}", encoding="utf-8")
    (logs / "phase2_ab_experiment.json").write_text(
        json.dumps({"status": "running"}), encoding="utf-8"
    )

    f = collect_learning_actuators(_Bus(), _Builder(), root)
    cons = f["source_consistency"]
    assert cons["mismatch_count"] == 0, cons["mismatches"]
    assert cons["checks"] == 4

    pe = json.loads((root / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8"))[
        "prediction_enhancements"
    ]
    for name, key in (("regret", "regret_apply"), ("regime", "regime_apply")):
        v = f[name]["verdict"].upper()
        if pe[key]:
            assert "OFF" not in v and "REAL" in v
        else:
            assert "REAL" not in v


def test_t03_regime_path_is_production_path():
    """regime 必须读生产真源 logs/regime_state.json，而非 models/regime_exploiter_state.json。"""
    from src.core.observability.oc_control import collect_learning_actuators

    class _B:
        gates: dict = {}

        def emit(self, **kw):
            pass

    root = Path(__file__).resolve().parents[1]
    f = collect_learning_actuators(_B(), _B(), root)
    assert f["regime"]["path"].replace("\\", "/").endswith("logs/regime_state.json")


# --------------------------------------------------------------------- T04 产物消费台账


def test_t04_registry_invariant_no_declared_mismatch():
    """声明与实测读取点必须同向：声明 none ⟺ 实测 0 个读取点。"""
    reg = build_registry(Path(__file__).resolve().parents[1])
    assert reg["summary"]["declared_mismatch"] == [], reg["summary"]["declared_mismatch"]
    assert reg["summary"]["n"] == len(reg["artifacts"])


def test_t04_known_no_reader_artifacts_are_registered():
    """E-4/E-5 两个「零读取点」产物必须被登记，不得被静默当作已消费。"""
    reg = build_registry(Path(__file__).resolve().parents[1])
    by = {i["artifact"]: i for i in reg["artifacts"]}
    for name in ("feature_policy", "auto_feature_discoveries"):
        assert by[name]["reader_count"] == 0, name
        assert by[name]["breakpoint"] == "no_reader", name


# --------------------------------------------------------------------- T05 weight_set 影子


def test_t05_weight_set_shadow_does_not_change_weights(tmp_path):
    """weight_set 候选须真实入册，但 apply=false ⇒ 只留痕、不改最终权重（R3）。"""
    p = _fake_predictor(ANCHOR.copy())
    cfg = _cfg(tmp_path)
    w = _resolve(p, cfg)
    assert np.array_equal(w, ANCHOR)

    flush_all_ledgers()  # P0-2 批量化：读盘前先收口缓冲
    files = list(tmp_path.glob("fusion_weight_arbitration_*.jsonl"))
    recs = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines() if x.strip()]
    cands = {c["source"]: c for c in recs[-1]["candidates"]}
    ws = cands["weight_set_recommendation"]
    # 文件存在时必 available；不存在时占位但必须给出原因（不得静默）
    assert ws["available"] is True or ws.get("unavailable_reason")
    if ws["available"]:
        assert ws["reject_reason"] == "SHADOW_MODE_DEFAULT"


# --------------------------------------------------------------------- 台账基础行为


def test_ledger_note_mutation_dedups_and_snapshots(tmp_path):
    led = ArbitrationLedger(cycle="2026-10-28", ledger_dir=str(tmp_path))
    led.note_weight_mutation("regret", dict(zip(ORDER, [0.2] * 6)), dict(zip(ORDER, [0.25] * 6)))
    snap = led.snapshot_mutations()
    assert len(snap) == 1
    assert snap[0]["source"] == "regret"
    # 行号锚点由 test_mutation_anchors_resolve_uniquely 守；此处只验
    # 「台账落的就是解析器给的值」——避免测试里出现第二份行号来源
    # （2026-11-13 曾写死 :2504；2026-11-14 起连硬编码表都不存在了）。
    assert snap[0]["from_line"] == resolve_mutation_source_lines()["regret"]
    # snapshot 非破坏性：再取一次仍为 1 条
    assert len(led.snapshot_mutations()) == 1
    # drain 清空
    assert len(led.drain_mutations()) == 1
    assert led.snapshot_mutations() == []


# --------------------------------------- 台账采集点锚点唯一性（2026-11-08 立，11-14 改判据）
def test_mutation_anchors_resolve_uniquely():
    """四条 mutation 日志锚点必须在宿主文件内**各自唯一**命中。

    【判据变更 2026-11-14】原用例逐条校验「硬编码行号 → 该行确含日志原文」，
    行号一漂就红，于是每次改 ``enhanced_predictor.py`` 顶部都得手工重校准
    （实测漂移四次：2405 → 2504 → 2505 → 2518）。现已改为**按日志原文解析**
    （:func:`resolve_mutation_source_lines`）：行号是派生值，不再是被维护的状态。

    本用例因此改为守**解析前提**，而不是守某个具体行号：
      ① 每条 needle 在宿主文件内恰好命中 1 行
         （0 命中=文案被改写；多命中=锚点失去区分度）；
      ② 解析出的 ``path:line`` 反查该行，确实是含该 needle 的那一行（自洽）；
      ③ 解析表键集 == ``MUTATION_APPLIED_LOG`` 键集（不许漏项）；
      ④ 生产模块里**不存在** ``MUTATION_SOURCE_LINES`` 硬编码表（防回退）。

    ⇒ 只要这条绿，改被采集文件的任意行数都不需要任何同步动作。
    """
    # ④ 防回退：硬编码表不得复活
    import src.core.fusion.ledger as _ledger_module

    assert not hasattr(_ledger_module, "MUTATION_SOURCE_LINES"), (
        "硬编码行号表 MUTATION_SOURCE_LINES 已于 2026-11-14 删除 —— 行号会漂移"
        "（实测四次：2405→2504→2505→2518），漂移值会被当成有效证据写进台账。"
        "请用 resolve_mutation_source_lines()；不要为了「注释里看得见行号」加回来。"
    )

    # ①② strict=True：任一条 0 命中或多命中即抛，错误串已含全部失败详情
    try:
        resolved = resolve_mutation_source_lines(strict=True)
    except MutationAnchorError as exc:  # pragma: no cover - 失败路径
        pytest.fail(f"mutation 采集点无法唯一定位：\n{exc}")

    # ③ 键集完整（不许漏项；多出未知键同样说明表被改坏）
    missing = set(MUTATION_APPLIED_LOG) - set(resolved)
    assert not missing, f"解析结果缺项: {sorted(missing)}"

    # ② 反查自洽：解析出的那一行，确实含对应 needle
    repo_root = Path(__file__).resolve().parents[1]
    lines = (repo_root / MUTATION_SOURCE_FILE).read_text(encoding="utf-8").splitlines()
    for source, ref in resolved.items():
        path_s, _, line_s = ref.rpartition(":")
        assert path_s == MUTATION_SOURCE_FILE, f"[{source}] 解析到意外文件: {ref!r}"
        assert line_s.isdigit(), f"[{source}] 行号非数字: {ref!r}"
        lineno = int(line_s)
        assert 1 <= lineno <= len(lines), (
            f"[{source}] 行号越界: {ref}（文件共 {len(lines)} 行）"
        )
        actual = lines[lineno - 1]
        needle = MUTATION_APPLIED_LOG[source]
        assert needle in actual, (
            f"[{source}] {ref} 不含 needle={needle!r}\n  该行实际: {actual.strip()!r}"
        )


def test_resolution_follows_source_shift(monkeypatch, tmp_path):
    """解析器必须**跟随**源码行位移：在 needle 之前插 N 行，行号应整体 +N。

    这是「行号不再需要手工维护」的**机制级证据**——不断言任何具体数字，
    只断言「位移前后之差 == 插入行数」。被 replace 掉的那份硬编码表正是在这里
    失效的：它给出的是快照，源码一移位就静默指向无关代码。

    做法：把宿源码整体前置 7 行填充（等价于「顶部新增 import / 注释块」这个
    历史上四次漂移的真实来源），monkeypatch ``_repo_root`` 指向临时仓库。
    """
    import src.core.fusion.ledger as ledger_module

    src_lines = (Path(__file__).resolve().parents[1] / MUTATION_SOURCE_FILE).read_text(
        encoding="utf-8"
    ).splitlines()
    baseline = resolve_mutation_source_lines(strict=True)
    assert baseline, "基线解析不得为空"

    shift = 7
    target = tmp_path / MUTATION_SOURCE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "\n".join(["# shift-probe filler"] * shift + src_lines) + "\n", encoding="utf-8"
    )

    monkeypatch.setattr(ledger_module, "_repo_root", lambda: tmp_path)
    ledger_module.reset_mutation_source_lines_cache()
    try:
        after = resolve_mutation_source_lines(strict=True)
    finally:
        ledger_module.reset_mutation_source_lines_cache()

    for source, ref in baseline.items():
        before_line = int(ref.rpartition(":")[2])
        after_line = int(after[source].rpartition(":")[2])
        assert after_line == before_line + shift, (
            f"[{source}] 位移未跟随：{before_line} → {after_line}（应 +{shift}）"
        )


# ------------------------- 生产证据链符号锚点自校验（2026-11-14 立）
# 背景：``_c_applied_strategy`` / ``_c_evaluation_feedback`` 的 evidence 会写进融合仲裁
# 台账（``fusion_weight_arbitration_*.jsonl``），用途就是"事后取证时指回代码"。2026-11-14
# 之前那里写的是硬编码行号（``:2443`` / ``:2450`` / ``4934-4936``），实测三处**全部漂到
# 无关代码**（:2443 成了概率裁剪的 ``continue``；4934-4936 成了 O-101 影子臂退化检测），
# 且全仓零消费者、零测试锁 ⇒ 可以烂很多轮而无人发现。现改为 ``path::func::symbol``
# 三段式：符号比行号稳定。但"符号还在不在、还在不在那个函数里"必须有测试锁，
# 否则只是把"行号漂移"换成了"符号漂移"。

_REPO_ROOT = Path(__file__).resolve().parents[1]

#: 三条证据锚点的期望键名。键名带 ``_site`` 后缀是为了与已废除的 ``*_line``（行号快照）区分。
_EXPECTED_SITE_KEYS = frozenset({"guard_site", "freshness_site", "reader_site"})


def _site_ref_parts(ref: str) -> tuple[str, str, str]:
    """把 ``path::func[::symbol]`` 拆成三段（只到函数级时 symbol 为空串）。

    【2026-11-14 F4 修复】原实现对 3 段形态**不校验第三段是否为空**：
    ``"a.py::f::"`` ⇒ ``parts = ["a.py", "f", ""]`` ⇒ 被当成"设计上只到函数级"而通过校验。
    漏写最后一段的错拼锚点因此静默变宽松 —— 这是"拼错反而更容易过"，与校验方向相反。
    现规则：
      * 2 段（``path::func``）⇒ 函数级，合法；
      * 3 段（``path::func::symbol``）⇒ 第三段**必须非空**，否则报错；
      * 4 段及以上 ⇒ 报错。

    Args:
        ref: 锚点字符串，形如 ``a/b.py::func`` 或 ``a/b.py::func::symbol``。

    Returns:
        ``(path, func, symbol)``；只到函数级时 symbol 为空串。

    Raises:
        AssertionError: 段数不是 2 或 3、path/func 段为空、或 3 段形态的 symbol 段为空。
    """
    parts = str(ref).split("::")
    if len(parts) not in (2, 3):
        raise AssertionError(
            f"锚点格式非法（应为 path::func 或 path::func::symbol）: {ref!r}"
        )
    path_s, func_s = parts[0], parts[1]
    if not path_s.strip() or not func_s.strip():
        raise AssertionError(f"锚点缺少 path 或 func 段: {ref!r}")
    if len(parts) == 2:
        return path_s.strip(), func_s.strip(), ""
    symbol_s = parts[2]
    if not symbol_s.strip():
        raise AssertionError(
            f"锚点第三段为空: {ref!r} —— 3 段形态必须给出 symbol 段"
            "（只想定位到函数级请写 2 段 path::func；写成 path::func:: 属错拼锚点）"
        )
    return path_s.strip(), func_s.strip(), symbol_s.strip()


def _module_level_names(tree: ast.Module) -> set[str]:
    """收集模块体**直接子节点**里定义的名字（赋值目标 / 函数名 / 类名）。

    只认 ``tree.body`` 的直接子节点：函数体里的局部赋值不属于"模块级定义"，
    否则 ``<module>::X`` 会被任意函数里的同名局部变量蒙混过关。
    """
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name):
                        names.add(sub.id)
        elif isinstance(node, ast.AnnAssign):
            for sub in ast.walk(node.target):
                if isinstance(sub, ast.Name):
                    names.add(sub.id)
    return names


def _used_names(node: ast.AST) -> set[str]:
    """收集某个 AST 子树里**被引用**的名字与属性名（``Name.id`` / ``Attribute.attr``）。"""
    used: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            used.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            used.add(sub.attr)
    return used


def _assert_site_ref_resolves(ref: str, repo_root: Path = _REPO_ROOT, *, label: str = "") -> None:
    """校验三段式锚点真实可解析：路径存在 → 作用域存在 → symbol 在该作用域内被使用。

    为什么用 AST 而不是"在源码文本里 grep 符号"：纯文本 grep 会把注释/字符串里的提及
    也算命中 —— 符号被搬走、注释还留着，用例就会假绿。AST 只认 ``Name`` / ``Attribute``
    节点，等价于"该符号确实在这个作用域里被取值或调用"。这比"文件里存在该符号"强一档：
    后者挡不住"符号被搬到别的函数/别的类去"。

    第二段（作用域）支持三种形态：
      * ``func``            —— 模块内唯一函数 / 方法；
      * ``Class.method``    —— 先按 ``ClassDef`` 找类，再在**该类体内**找方法。
        必须支持这一形态的原因：``EnhancedPL5Predictor.__init__`` 在
        ``enhanced_predictor.py`` 里**不是唯一的** ``__init__``（``StackingEnsemble``
        也有一个），只写 ``__init__`` 会命中 2 次而失去唯一性；
      * ``<module>``        —— 模块体（用 :data:`MODULE_SCOPE`），用于钉住模块级常量
        的定义处（如 ``weight_set_evaluator.RECOMMENDATION_PATH``）。

    Args:
        ref: ``path::func[::symbol]`` 形式的锚点。
        repo_root: 解析相对路径用的仓库根。
        label: 报错前缀（哪个 evidence 键），便于直接读出失败位置。

    Raises:
        AssertionError: 任一段校验失败，错误串内含 path / func / symbol / 失败原因。
    """
    path_s, func_s, symbol_s = _site_ref_parts(ref)
    target = Path(repo_root) / path_s
    assert target.is_file(), f"[{label}] {ref!r}: 路径不存在 -> {target}"

    try:
        tree = ast.parse(target.read_text(encoding="utf-8"), filename=str(target))
    except SyntaxError as exc:  # pragma: no cover - 宿主文件语法坏了，pytest 本身也起不来
        raise AssertionError(f"[{label}] {ref!r}: 宿主文件无法解析: {exc}") from exc

    # ---- 形态三：模块体（模块级常量定义处）----
    if func_s == MODULE_SCOPE:
        if not symbol_s:
            return
        defined = _module_level_names(tree)
        assert symbol_s in defined, (
            f"[{label}] {ref!r}: {symbol_s!r} 未在 {path_s} 的模块级被定义"
            f"（模块级名字共 {len(defined)} 个）"
        )
        return

    # ---- 形态二：Class.method ----
    if "." in func_s:
        cls_name, _, meth_name = func_s.rpartition(".")
        classes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name == cls_name
        ]
        assert classes, f"[{label}] {ref!r}: {path_s} 中不存在类 {cls_name!r}"
        assert len(classes) == 1, (
            f"[{label}] {ref!r}: 类名 {cls_name!r} 在 {path_s} 中出现 {len(classes)} 次，"
            f"锚点失去唯一性"
        )
        hits = [
            node
            for node in classes[0].body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == meth_name
        ]
        assert hits, f"[{label}] {ref!r}: 类 {cls_name} 中不存在方法 {meth_name!r}"
        assert len(hits) == 1, (
            f"[{label}] {ref!r}: 方法 {cls_name}.{meth_name} 在类体内出现 {len(hits)} 次，"
            f"锚点失去唯一性"
        )
        func_node: ast.AST = hits[0]
    # ---- 形态一：模块内唯一函数名 ----
    else:
        hits = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_s
        ]
        assert hits, f"[{label}] {ref!r}: {path_s} 中不存在函数 {func_s!r}"
        assert len(hits) == 1, (
            f"[{label}] {ref!r}: 函数名 {func_s!r} 在 {path_s} 中出现 {len(hits)} 次，"
            f"锚点失去唯一性（无法判定指向哪一个；请改用 Class.method 形态）"
        )
        func_node = hits[0]

    if not symbol_s:
        # 只到函数级（reader_site）：函数存在即可 —— 真实读取点是该函数体里的一次
        # ``_read("evaluation_feedback")`` 调用，函数名已足够定位。
        return

    used = _used_names(func_node)
    assert symbol_s in used, (
        f"[{label}] {ref!r}: 符号 {symbol_s!r} 未在 {path_s}::{func_s} 作用域内被使用"
        f"（该作用域实际引用的名字/属性共 {len(used)} 个）"
    )


def _real_evidence_sites() -> dict[str, str]:
    """从生产代码的**真实构造路径**取 ``*_site`` 值（不在测试里手抄字符串）。

    手抄字符串等于再造一份真源 —— 生产侧改了锚点，测试仍对着旧值断言，红/绿都无意义。
    这里直接调用生产方法，取 ``FusionCandidate.evidence`` 里的真实值。
    """
    arb = FusionWeightArbiter(ArbitrationConfig.default())
    sites: dict[str, str] = {}
    deadlock_cand = arb._c_applied_strategy(FusionContext())
    for key, val in deadlock_cand.evidence.items():
        if key.endswith("_site"):
            sites[key] = val
    fb_cand = arb._c_evaluation_feedback(
        FusionContext(evaluation_feedback_weights=dict(zip(ORDER, ANCHOR)))
    )
    for key, val in fb_cand.evidence.items():
        if key.endswith("_site"):
            sites[key] = val
    return sites


def test_evidence_sites_are_symbol_refs_and_resolve():
    """三条证据锚点必须是 ``path::func[::symbol]`` 且真实可解析（阳性对照）。"""
    sites = _real_evidence_sites()
    assert set(sites) == _EXPECTED_SITE_KEYS, (
        f"证据锚点键集发生变化：实际 {sorted(sites)}，期望 {sorted(_EXPECTED_SITE_KEYS)}"
        "（键名应为 *_site；若回退成 *_line，说明行号锚点被加回来了）"
    )
    for key in sorted(sites):
        _assert_site_ref_resolves(sites[key], label=key)


# ------------------------- 【F5 修复·2026-11-14】按「值」判定的反回退
# 上一版判据为什么没用：它只检查**键名**以 ``_line`` 结尾。而实际带行号的键名是
# ``call_site`` / ``set_at`` / ``read_point`` / ``define_at`` / ``guard`` / ``reader``
# —— 一个都不以 ``_line`` 结尾 ⇒ 全部逃过。QA 实测某轮台账 185 条记录里这些键值都
# 还带着 ``.py:4569`` 之类的行号快照，而反回退用例是绿的。
# **判据按错了维度**：键名会换（改名即可绕过），值不会。故改为遍历值域。

_LINE_ANCHOR_RE = re.compile(r"\.py[:：]\d")
#: 裸行号写法（"…原 :3006 分支…"）。要求「空白 + 冒号 + 3 位以上数字」，
#: 这样不会误伤时间戳（``2026-11-14T22:00:00+08:00`` 的冒号前无空白）与 ``sum=1``。
_BARE_LINE_ANCHOR_RE = re.compile(r"\s[:：]\d{3,}")

#: ``weight_set_recommendation`` 可用分支所需的最小载荷。``equal`` 方案由
#: ``weight_set_evaluator.default_schemes()`` 提供（纯函数，无 IO）。
_WS_REC: dict = {
    "generated_at": "2026-11-14T00:00:00+08:00",
    "n_records": 10,
    "candidates": [{"scheme": "equal", "bh_q": 0.01, "stable_windows": 3}],
    "recommendation": {"best_by_nll": "equal"},
}


def _walk_strings(obj) -> object:
    """递归产出对象里的全部字符串（含 dict 键），用于值域断言。"""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for key, val in obj.items():
            yield str(key)
            yield from _walk_strings(val)
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            yield from _walk_strings(item)


def _candidate_variants() -> list[tuple[str, FusionCandidate]]:
    """构造全部 7 个候选源、且每个源的「available=True / False」两支候选。

    Returns:
        ``[(分支标签, FusionCandidate), ...]``；分支标签用于报错时定位。

    覆盖说明（不假装全覆盖）：
      * 7 个 ``_c_*`` 方法全部**直接调用**，每个都取两支 —— 两支的 ``evidence``
        字典不同（例如 ``_c_rl`` 的 available 支只有 ``reader``，不可用支只有
        ``guard``），只测一支必漏；
      * ``weight_set_recommendation`` 的 available 支依赖
        ``src.core.evaluation.weight_set_evaluator`` 可导入（含 pandas 依赖）。若该导入
        不可用，``rebuild_weight_set`` 返回 ``None`` ⇒ 落到 SCHEME_UNRECOGNIZED 支，
        此时 ``rebuilt_by`` 键**不会出现**。该情形由
        ``test_evidence_scan_covers_all_sources`` 显式提示，不静默当全覆盖；
      * 未覆盖：``_collect_one`` 的未知源分支（会抛 ArbitrationError）与
        ``collect_candidates`` 的 fail-open 分支（``evidence={"error": ...}``，
        其值来自 ``repr(exc)``，不属于取证链锚点）。
    """
    arb = FusionWeightArbiter(ArbitrationConfig.default())
    w = dict(zip(ORDER, ANCHOR))
    return [
        ("explicit/absent", arb._c_explicit(FusionContext())),
        ("explicit/present", arb._c_explicit(FusionContext(explicit_weights=w))),
        ("strategy/absent", arb._c_strategy(FusionContext())),
        ("strategy/present", arb._c_strategy(FusionContext(strategy_weights=ANCHOR))),
        ("rl/absent", arb._c_rl(FusionContext())),
        ("rl/present", arb._c_rl(FusionContext(rl_available=True, rl_getter=lambda: ANCHOR))),
        ("dynamic/not_collected", arb._c_dynamic(FusionContext(dynamic_getter=lambda: ANCHOR))),
        ("dynamic/injected", arb._c_dynamic(FusionContext(dynamic_weights=ANCHOR))),
        ("weight_set/absent", arb._c_weight_set(FusionContext())),
        (
            "weight_set/present",
            arb._c_weight_set(
                FusionContext(strategy_weights=ANCHOR, weight_set_recommendation=dict(_WS_REC))
            ),
        ),
        ("applied/deadlock", arb._c_applied_strategy(FusionContext())),
        (
            "applied/ab_paused",
            arb._c_applied_strategy(
                FusionContext(applied_strategy_weights=w, ab_active=False)
            ),
        ),
        (
            "applied/present",
            arb._c_applied_strategy(FusionContext(applied_strategy_weights=w, ab_active=True)),
        ),
        ("evaluation_feedback/absent", arb._c_evaluation_feedback(FusionContext())),
        (
            "evaluation_feedback/present",
            arb._c_evaluation_feedback(FusionContext(evaluation_feedback_weights=w)),
        ),
    ]


def test_evidence_contains_no_line_number_anchors():
    """【F5 核心·值域判据】任何候选的 ``evidence`` 值与 ``notes`` 都不得含行号锚点。

    三条断言，全部按**值**判定（不按键名 —— 键名会换，值不会）：
      ① evidence/notes 里没有 ``.py:数字`` 形态；
      ② 也没有「空白 + 冒号 + 3 位以上数字」的裸行号写法（历史写法"原 :3006 分支"）；
      ③ ``notes`` 与 ``evidence`` 同权 —— 两者都会写进
         ``fusion_weight_arbitration_*.jsonl``，都是取证链产出物。

    次要断言（保留上一版的维度，作为**补充**而非主判据）：evidence 键名不得回退成
    ``*_line`` 行号快照命名。两者并存的原因：键名维度只能防"命名回退"，防不住"值里
    塞行号"，而后者才是真实发生的缺陷形态。
    """
    problems: list[str] = []
    stale_keys: list[str] = []
    for label, cand in _candidate_variants():
        stale_keys.extend(
            f"[{label}] {cand.source}: {key}" for key in cand.evidence if key.endswith("_line")
        )
        texts = list(_walk_strings(cand.evidence))
        if cand.notes:
            texts.append(cand.notes)
        for text in texts:
            if _LINE_ANCHOR_RE.search(text):
                problems.append(f"[{label}] 含 .py:行号形态 -> {text!r}")
            elif _BARE_LINE_ANCHOR_RE.search(text):
                problems.append(f"[{label}] 含裸行号形态 -> {text!r}")

    assert not stale_keys, (
        "evidence 键名回退成行号快照命名（行号会随重构漂移）: " + "、".join(sorted(stale_keys))
    )
    assert not problems, (
        "evidence/notes 里出现行号锚点 —— 这些值会被写进融合仲裁台账，用途是事后取证；"
        "行号指向无关代码时取证链静默失真：\n  " + "\n  ".join(problems)
    )


def test_evidence_scan_covers_all_sources():
    """防空转：值域扫描必须真的覆盖 7 个源、并拿到足够多的锚点键。

    没有这条，``_candidate_variants`` 某天被改成只返回 1 个候选，上面那条用例依然全绿。
    """
    variants = _candidate_variants()
    sources = {cand.source for _label, cand in variants}
    assert sources == set(CANDIDATE_SOURCES), (
        f"候选源覆盖不全：实际 {sorted(sources)}，期望 {sorted(CANDIDATE_SOURCES)}"
    )

    keys: set[str] = set()
    for _label, cand in variants:
        keys |= set(cand.evidence)
    required = {
        "call_site",
        "set_at",
        "guard",
        "reader",
        "read_point",
        "define_at",
        "producer",
        "guard_site",
        "freshness_site",
        "reader_site",
    }
    missing = sorted(required - keys)
    assert not missing, f"以下 evidence 键未被任何候选分支产出（覆盖缺口）: {missing}"

    ws = dict(variants)["weight_set/present"]
    if ws.available:
        assert "rebuilt_by" in ws.evidence, (
            "weight_set 可用分支缺少 rebuilt_by 键（scheme 重建失败？）"
        )


def test_every_python_source_anchor_resolves():
    """凡是指向 ``.py`` 源码的 evidence 值，都必须是可解析的符号锚点。

    判据同样是**值驱动**：只要值里出现 ``.py``（说明它声称"代码在这里"），
    就必须写成 ``path::func[::symbol]``（或 ``path::<module>::CONST``）并能被 AST 解析。
    这条把"格式统一"落成机器校验 —— 否则自由文本与符号引用混在一起，谁也验不了。
    """
    problems: list[str] = []
    for label, cand in _candidate_variants():
        for text in _walk_strings(cand.evidence):
            if ".py" not in text:
                continue
            try:
                _assert_site_ref_resolves(text, label=f"{label}/{cand.source}")
            except AssertionError as exc:
                problems.append(str(exc))
    assert not problems, "以下 evidence 锚点无法解析：\n  " + "\n  ".join(problems)


def test_site_ref_parts_rejects_empty_third_segment():
    """【F4】``path::func::`` 尾随空段必须报错，不得被当成"设计上只到函数级"。

    缺陷形态：``symbol=""`` 时旧实现直接 return（当作函数级合法） ⇒ 漏写最后一段的
    错拼锚点静默通过。方向是反的：拼错应当更容易红，而不是更容易绿。
    """
    with pytest.raises(AssertionError) as excinfo:
        _site_ref_parts("src/core/models/enhanced_predictor.py::_classify::")
    assert "第三段为空" in str(excinfo.value)

    # 合法的 2 段式（reader_site 就是这个形态）不受影响
    assert _site_ref_parts("src/app/auto_scheduler_v8.py::task_learning_contract") == (
        "src/app/auto_scheduler_v8.py",
        "task_learning_contract",
        "",
    )

    # 4 段以上仍然非法
    with pytest.raises(AssertionError):
        _site_ref_parts("a.py::f::g::h")

    # 端到端：校验器也必须拒绝（不能只有解析器拒）
    with pytest.raises(AssertionError):
        _assert_site_ref_resolves("a.py::f::", label="negative-control")


@pytest.mark.parametrize(
    "bad_ref",
    [
        # 符号不存在（第三段伪造）
        "src/core/models/enhanced_predictor.py::_apply_dynamic_weights_if_enabled::_not_a_real_symbol",
        # 符号存在，但不在该函数里（搬到别处的典型症状）
        "src/core/models/enhanced_predictor.py::_apply_dynamic_weights_if_enabled::_classify",
        # 函数不存在
        "src/core/models/enhanced_predictor.py::_no_such_function_xyz::_phase2_ab_active",
        # 文件不存在
        "src/core/models/no_such_module_xyz.py::_phase2_ab_active",
        # 段数不足（退回 "path:line" 老形态）
        "src/core/models/enhanced_predictor.py:2443",
        # 【F4】3 段形态但第三段为空（错拼锚点被静默放行的原始缺陷）
        "src/core/models/enhanced_predictor.py::_classify::",
        # 【F4】4 段
        "src/core/models/enhanced_predictor.py::_classify::a::b",
        # 【Class.method 形态】类不存在
        "src/core/models/enhanced_predictor.py::NoSuchClass.__init__::weights",
        # 【Class.method 形态】方法不存在
        "src/core/models/enhanced_predictor.py::EnhancedPL5Predictor.__no_such_method__::weights",
        # 【Class.method 形态】方法存在但符号不在其中
        "src/core/models/enhanced_predictor.py::EnhancedPL5Predictor.__init__::_not_a_real_symbol",
        # 【Class.method 形态】类名正确、方法名对应到别的类（唯一性/归属校验）
        "src/core/models/enhanced_predictor.py::StackingEnsemble.__init__::_strategy_weights",
        # 【<module> 形态】模块级常量不存在
        "src/core/evaluation/weight_set_evaluator.py::<module>::NO_SUCH_CONST_XYZ",
        # 【<module> 形态】名字只存在于函数内（局部变量冒充模块级）
        "src/core/evaluation/weight_set_evaluator.py::<module>::_f",
    ],
)
def test_evidence_site_checker_has_teeth(bad_ref):
    """阴性对照：伪造 / 残缺的锚点必须被判无效 —— 证明上面的校验器不是恒真。

    没有这条，``_assert_site_ref_resolves`` 哪怕恒不抛异常，上面的阳性用例也会是绿的。
    """
    with pytest.raises(AssertionError) as excinfo:
        _assert_site_ref_resolves(bad_ref, label="negative-control")
    # 失败信息必须能直接读懂：至少含被校验的原始锚点
    assert bad_ref in str(excinfo.value)


# --------------------------------------------------- 2026-12-12 R-N4 identity 豁免


def _decision(final, mode="strategy_override"):
    """最小 duck-typed 决策（只喂 ``_apply_contracts`` 用到的字段）。"""
    return SimpleNamespace(
        final_weights=np.asarray(final, dtype=float),
        mode=mode,
        anchor_source="explicit_model_weights",
        normalization={},
        bit_identical_to_anchor=True,
        notes="",
        contract_failures=[],
    )


def test_identity_anchor_with_zero_weight_skips_floor(tmp_path, caplog):
    """identity 透传时，锚自带的 0 权重不得触发 min-floor 失败（否则是无效告警）。

    对应 2026-12-11 04:34:56 生产日志：五位置各 1 条「fail-closed 回退锚
    explicit_model_weights」，但回退目标就是当前值 ⇒ 失败判定无意义。
    """
    arb = FusionWeightArbiter(_cfg(tmp_path))
    w = np.array([0.40, 0.10, 0.10, 0.15, 0.25, 0.00])
    anchor = FusionCandidate(
        source="explicit_model_weights", available=True, weights=w.copy(), adopted=True
    )
    dec = _decision(w.copy())

    with caplog.at_level(logging.WARNING, logger="src.core.fusion.weight_arbiter"):
        arb._apply_contracts(dec, [anchor], anchor)

    assert dec.contract_failures == []
    assert "CONTRACT_FAIL" not in dec.notes
    assert "硬契约校验失败" not in caplog.text
    assert np.array_equal(dec.final_weights, w), "identity 透传必须逐位不变"


def test_non_identity_subfloor_still_fails(tmp_path):
    """阴性对照：真实采纳（final ≠ anchor）且含 sub-floor 权重时，仍必须 fail-closed。"""
    arb = FusionWeightArbiter(_cfg(tmp_path))
    base = np.array([0.30, 0.10, 0.10, 0.15, 0.20, 0.15])
    final = np.array([0.50, 0.10, 0.10, 0.10, 0.19, 0.01])
    anchor = FusionCandidate(
        source="explicit_model_weights", available=True, weights=base.copy(), adopted=True
    )
    dec = _decision(final, mode="learned_delta")

    arb._apply_contracts(dec, [anchor], anchor)

    assert "VIOLATES_MIN_WEIGHT_FLOOR" in dec.contract_failures
    assert np.array_equal(dec.final_weights, base), "失败必须回退锚"

