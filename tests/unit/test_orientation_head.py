# -*- coding: utf-8 -*-
"""T04: Δ-head 取向特征影子模块单元测试（S1/S2/收缩 sanity/零生产写入）。

覆盖 src/core/adaptive/orientation_head.py：
- ① 前缀不变性（S1 特征因果性）：任意期截断重算，此前各期特征逐值相等；
- ② 影子输出 schema 校验（S2）：schema/orientation_head_shadow.v1 全字段；
- ③ 合成 i.i.d. 数据 500 期后 max|Δ| < 0.05（shrink=0.30 收缩 sanity）；
- ④ tmp_path 内零生产写入（conftest ISOLATION_TARGET_MODULES 登记验证）；
- 附加守卫：enabled=false 零开销（不读 CSV）、is_enabled 配置损坏 fail-closed。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest

from src.core.adaptive import orientation_head as oh


# ── 公共夹具辅助 ────────────────────────────────────────────────────────────
def _make_history(tmp_path: Path, n: int = 300, seed: int = 7):
    """生成合成历史 CSV（表头与生产 pl5_processed.csv 一致）。

    Returns:
        (csv_path, periods, digits)
    """
    rng = np.random.default_rng(seed)
    digits = rng.integers(0, 10, size=(n, 5))
    periods = [str(2026000 + i + 1) for i in range(n)]
    lines = ["period,date,wan,qian,bai,shi,ge,parse_line"]
    for p, row in zip(periods, digits):
        lines.append(
            f"{p},2026-01-01," + ",".join(str(int(x)) for x in row) + ",1"
        )
    csv_path = tmp_path / "pl5_processed.csv"
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return csv_path, periods, digits


def _enable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **over) -> Path:
    """写临时配置并 monkeypatch _CONFIG_PATH 指向它（enabled 可覆盖）。"""
    section = {
        "enabled": True,
        "mode": "shadow",
        "scales": list(oh.SCALES),
        "stats": list(oh.STATS),
        "eta": 0.10,
        "shrink": 0.30,
        "baseline_mode": "mean",
        "min_hist": 60,
        "temp": 1.0,
        "ledger_dir": "logs/shadow/orientation_head",
        "observation_family": "orientation_head_shadow",
    }
    section.update(over)
    cfg = tmp_path / "oh_config.json"
    cfg.write_text(
        json.dumps({"orientation_head": section}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(oh, "_CONFIG_PATH", cfg)
    return cfg


# ── ① 前缀不变性（S1）───────────────────────────────────────────────────────
class TestPrefixInvariance:
    def test_truncation_recompute_identical(self):
        """任意期截断数据集重算，此前各期特征逐值相等（NaN 位置也一致）。"""
        rng = np.random.default_rng(2026)
        digits = rng.integers(0, 10, size=(600, 5))
        for t in (80, 300, 599):
            full_flat, full_nested = oh.OrientationFeatures.extract(digits, t)
            # 用截断数据集（只保留前 t 行）重算同一期
            trunc_flat, trunc_nested = oh.OrientationFeatures.extract(
                digits[:t], t
            )
            known = ~np.isnan(full_flat)
            assert int(known.sum()) > 0, "截断重算不应全为 NaN"
            np.testing.assert_array_equal(full_flat[known], trunc_flat[known])
            assert np.array_equal(np.isnan(full_flat), np.isnan(trunc_flat))
            assert full_nested == trunc_nested

    def test_future_periods_do_not_leak(self):
        """未来期数据追加不改变历史期特征（因果性直接验证）。"""
        rng = np.random.default_rng(42)
        digits = rng.integers(0, 10, size=(400, 5))
        f_before, nested_before = oh.OrientationFeatures.extract(digits, 250)
        # 在尾部追加 150 期新数据后再算同一期（T 仍为 250）
        extra = rng.integers(0, 10, size=(150, 5))
        f_after, nested_after = oh.OrientationFeatures.extract(
            np.vstack([digits, extra]), 250
        )
        np.testing.assert_array_equal(f_before, f_after)
        assert nested_before == nested_after

    def test_current_period_excluded(self):
        """当期开奖绝不进入特征：篡改第 T 期（及以后）不影响 extract(counts, T)。"""
        rng = np.random.default_rng(43)
        digits = rng.integers(0, 10, size=(200, 5))
        f1, _ = oh.OrientationFeatures.extract(digits, 150)
        tampered = digits.copy()
        tampered[150:] = (tampered[150:] + 5) % 10  # 只改第 150 期及以后
        f2, _ = oh.OrientationFeatures.extract(tampered, 150)
        np.testing.assert_array_equal(f1, f2)


# ── ② 影子输出 schema（S2）──────────────────────────────────────────────────
class TestShadowRecordSchema:
    def test_full_record_schema(self, tmp_path, monkeypatch):
        csv_path, periods, _digits = _make_history(tmp_path, n=300)
        _enable(tmp_path, monkeypatch)
        monkeypatch.setattr(oh, "_CSV_PATH", csv_path)
        shadow_dir = tmp_path / "shadow_out"
        monkeypatch.setattr(oh, "_SHADOW_DIR", shadow_dir)
        monkeypatch.setattr(oh, "_STATE_PATH", shadow_dir / "state.json")

        next_period = str(int(periods[-1]) + 1)
        rec = oh.run_shadow(next_period)
        assert rec is not None, "enabled=true 且历史充足时必须产出观察记录"
        # 观察记录外层（_log_observation 消费 schema）
        assert set(rec) >= {"ts", "period", "category", "payload"}
        assert rec["category"] == "orientation_head_shadow"
        assert rec["period"] == next_period
        payload = rec["payload"]
        # 影子记录 schema v1 全字段
        required = {
            "schema", "period", "ts", "n_hist", "features", "features_flat",
            "p_base", "delta", "delta_top8", "prev_period_result", "applied",
            "insufficient", "config", "degraded", "degrade_reason",
        }
        assert required <= set(payload)
        assert payload["schema"] == "orientation_head_shadow.v1"
        assert payload["period"] == next_period
        assert payload["applied"] is False  # C2 验收锚点
        assert payload["degraded"] is False
        assert payload["n_hist"] == 300
        # 特征：5 位置 × 8 窗口 × 3 统计量；flat 共 120 个（null=insufficient）
        assert len(payload["features_flat"]) == 120
        assert set(payload["features"]) == set(oh.POSITIONS)
        for pos in oh.POSITIONS:
            assert set(payload["features"][pos]) == {str(s) for s in oh.SCALES}
            for s in oh.SCALES:
                cell = payload["features"][pos][str(s)]
                assert set(cell) == {"share", "z", "top2_hot"}
        # 基线：每位置 10 个数、和为 1
        for pos in oh.POSITIONS:
            row = payload["p_base"][pos]
            assert len(row) == 10
            assert abs(sum(row) - 1.0) < 1e-3
            assert len(payload["delta"][pos]) == 10
            # Top-8：8 个互不重复的 0-9 数字
            top8 = payload["delta_top8"][pos]
            assert len(top8) == 8
            assert len(set(top8)) == 8
            assert all(0 <= d <= 9 for d in top8)
        # 上一期对账回填（学习闭环证据）
        prev = payload["prev_period_result"]
        assert prev is not None
        assert prev["period"] == periods[-1]
        assert set(prev["hit_top8"]) == set(oh.POSITIONS)
        assert all(isinstance(v, bool) for v in prev["hit_top8"].values())
        assert payload["config"]["scales"] == list(oh.SCALES)
        # 落盘：影子目录内 1 个 jsonl、1 行、与 payload 一致（applied=false）
        files = list(shadow_dir.glob("orientation_head_*.jsonl"))
        assert len(files) == 1
        lines = files[0].read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        on_disk = json.loads(lines[0])
        assert on_disk == payload
        assert on_disk["applied"] is False
        # 状态文件在影子目录内（不污染生产 models/）
        assert (shadow_dir / "state.json").exists()


# ── ③ i.i.d. 收缩 sanity ────────────────────────────────────────────────────
class TestIIDContractionSanity:
    def test_iid_500_periods_delta_below_threshold(self):
        """合成 i.i.d. 数据 500 期后 max|Δ| < 0.05（shrink=0.30 收缩平衡点）。"""
        rng = np.random.default_rng(11)
        digits = rng.integers(0, 10, size=(560, 5))  # 61..560 共 500 次更新
        learner = oh.OrientationHeadLearner()  # 默认 eta=0.10/shrink=0.30/temp=1.0
        assert learner.eta == 0.10 and learner.shrink == 0.30
        for t in range(61, 561):
            f, _ = oh.OrientationFeatures.extract(digits, t)
            pb = learner.p_base(digits, t)
            delta, top8 = learner.predict(np.nan_to_num(f, nan=0.0), pb)
            # 预测自检：每位置概率归一 + Top-8 合法
            assert top8 and all(len(t8) == 8 for t8 in top8)
            learner.update(np.nan_to_num(f, nan=0.0), digits[t - 1])
        # 最终状态（W 已含 500 次更新 + 逐期收缩）
        f_final, _ = oh.OrientationFeatures.extract(digits, 560)
        delta_final, _ = learner.predict(np.nan_to_num(f_final, nan=0.0),
                                         learner.p_base(digits, 560))
        max_abs = float(np.max(np.abs(delta_final)))
        assert max_abs < 0.05, f"i.i.d. 500 期后 max|Δ|={max_abs:.4f} 应 < 0.05"

    def test_shrink_pulls_w_toward_zero(self):
        """收缩把 W 拉回锚点 0：i.i.d. 下 ‖W‖ 有界且远小于无收缩情形的量级。"""
        rng = np.random.default_rng(12)
        digits = rng.integers(0, 10, size=(300, 5))
        learner = oh.OrientationHeadLearner()
        for t in range(61, 301):
            f, _ = oh.OrientationFeatures.extract(digits, t)
            learner.update(np.nan_to_num(f, nan=0.0), digits[t - 1])
        assert float(np.max(np.abs(learner.W))) < 1.0


# ── ④ 零生产写入（conftest 隔离验证）───────────────────────────────────────
class TestZeroProductionWrites:
    def _snapshot(self, root: Path) -> dict[str, tuple[int, int]] | None:
        if not root.exists():
            return None
        return {
            str(f): (f.stat().st_size, f.stat().st_mtime_ns)
            for f in root.rglob("*")
            if f.is_file()
        }

    def test_shadow_writes_confined_to_sandbox(self, tmp_path, monkeypatch):
        """conftest 已登记本模块：_SHADOW_DIR/_STATE_PATH 重定向进沙盒，
        生产 logs/shadow/orientation_head/ 零新增写入。"""
        # conftest autouse 夹具把 _PATH/_DIR 常量重定向到 tmp_path 沙盒
        sandbox_root = tmp_path / "selflearn_ledger_sandbox"
        assert str(oh._SHADOW_DIR).startswith(str(sandbox_root)), (
            "conftest ISOLATION_TARGET_MODULES 应重定向 _SHADOW_DIR 到沙盒"
        )
        assert str(oh._STATE_PATH).startswith(str(sandbox_root))
        prod_shadow_root = oh.ROOT_DIR / "logs" / "shadow"
        before = self._snapshot(prod_shadow_root)

        hist_dir = tmp_path / "hist"
        hist_dir.mkdir(parents=True, exist_ok=True)
        csv_path, periods, _digits = _make_history(hist_dir, n=300)
        _enable(tmp_path, monkeypatch)
        monkeypatch.setattr(oh, "_CSV_PATH", csv_path)  # 历史也走沙盒 CSV
        next_period = str(int(periods[-1]) + 1)

        rec = oh.run_shadow(next_period)
        assert rec is not None
        # 影子产物落在沙盒、生产零新增
        produced = list(Path(oh._SHADOW_DIR).glob("orientation_head_*.jsonl"))
        assert len(produced) == 1
        after = self._snapshot(prod_shadow_root)
        assert before == after, "生产 logs/shadow/ 目录被测试写入（越界）"

    def test_disabled_is_zero_cost(self, tmp_path, monkeypatch):
        """enabled=false：run_shadow 直接返回 None 且不读 CSV（C4 零开销）。"""
        _enable(tmp_path, monkeypatch, enabled=False)
        calls: list[str] = []

        def _spy_load_history():
            calls.append("load_history")
            raise AssertionError("enabled=false 时绝不允许读历史 CSV")

        monkeypatch.setattr(oh.OrientationFeatures, "load_history",
                            staticmethod(_spy_load_history))
        assert oh.run_shadow("2026999") is None
        assert calls == []
        assert oh.is_enabled() is False

    def test_corrupt_config_fails_closed(self, tmp_path, monkeypatch):
        """配置损坏（非法 JSON）时 is_enabled 返回 False（fail-closed）。"""
        bad = tmp_path / "bad_config.json"
        bad.write_text("{not-valid-json", encoding="utf-8")
        monkeypatch.setattr(oh, "_CONFIG_PATH", bad)
        assert oh.is_enabled() is False


# ── ⑤ apply 真接入（apply_correction 六项验收）──────────────────────────────
def _apply_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, apply_weight: float = 0.10
):
    """apply 测试公共夹具：沙盒 CSV/配置/状态路径。

    Returns:
        (periods, digits)：300 期合成历史（seed=7，与影子测试同源）。
    """
    _enable(tmp_path, monkeypatch, apply_weight=apply_weight)
    hist_dir = tmp_path / "hist"
    hist_dir.mkdir(parents=True, exist_ok=True)
    csv_path, periods, digits = _make_history(hist_dir, n=300, seed=7)
    monkeypatch.setattr(oh, "_CSV_PATH", csv_path)
    monkeypatch.setattr(oh, "_SHADOW_DIR", tmp_path / "shadow_out")
    monkeypatch.setattr(
        oh, "_STATE_PATH", tmp_path / "shadow_out" / "state.json"
    )
    return periods, digits


def _make_prediction() -> dict:
    """构造合法生产预测字典（fused_probs/top_k/probabilities 三件套对齐）。"""
    rng = np.random.default_rng(99)
    pred: dict = {}
    for pos in oh.POSITIONS:
        if pos == "wan":
            # 固定 fp：数字 8（0.07）在 top8 之外、数字 7（0.088）在 top8 之内，
            # 间隙足够小使得 Δ=±3、apply_weight=0.1（exp(±0.3)）可完成超越。
            fp = np.array(
                [0.13, 0.12, 0.11, 0.105, 0.10, 0.095, 0.09, 0.088, 0.07, 0.068]
            )
        else:
            fp = rng.dirichlet(np.ones(10))
        top8 = np.argsort(-fp)[:8].astype(int).tolist()
        p8 = fp[top8] / float(fp[top8].sum())
        pred[pos] = {
            "fused_probs": [float(x) for x in fp],
            "top_k": top8,
            "probabilities": [float(x) for x in p8],
        }
    return pred


def _craft_state(digits: np.ndarray, n: int, target: float = 3.0) -> None:
    """写沙盒 state.json：wan 位置数字 8 的 Δ=+target、数字 7 的 Δ=−target，
    其余权重全零（其余位置/数字 Δ≡0 → 恒等）。"""
    learner = oh.OrientationHeadLearner()
    f_flat, _ = oh.OrientationFeatures.extract(digits, n)
    f_p = learner._prepare_features(np.nan_to_num(f_flat, nan=0.0))
    j = int(np.argmax(np.abs(f_p[0])))
    assert float(f_p[0][j]) != 0.0, "wan 位置应存在非零特征（n≥60）"
    learner.W[0, 8, j] = target / float(f_p[0][j])  # Δ[0,8] = +target
    learner.W[0, 7, j] = -target / float(f_p[0][j])  # Δ[0,7] = −target
    assert learner.save_state(), "沙盒 state.json 写入失败"


class TestApplyCorrection:
    def test_apply_conserves_fused_probs_sum(self, tmp_path, monkeypatch):
        """守恒：Σ(fp_new) == Σ(fp 原)（逐位置，含被 Δ 修改的 wan）。"""
        periods, digits = _apply_setup(tmp_path, monkeypatch, apply_weight=0.10)
        _craft_state(digits, n=300, target=3.0)
        pred = _make_prediction()
        sums_before = {
            pos: sum(pred[pos]["fused_probs"]) for pos in oh.POSITIONS
        }
        next_period = str(int(periods[-1]) + 1)
        result = oh.apply_correction(pred, period=next_period)
        assert result is not None and result["applied"] is True
        assert result["weight"] == pytest.approx(0.10)
        for pos in oh.POSITIONS:
            pd_ = pred[pos]
            assert pd_["orientation_applied"] is True
            assert pd_["orientation_weight"] == pytest.approx(0.10)
            assert abs(sum(pd_["fused_probs"]) - sums_before[pos]) < 1e-12
            assert isinstance(pd_["orientation_top_k_changed"], bool)

    def test_apply_probabilities_sum_one_aligned_with_top_k(
        self, tmp_path, monkeypatch
    ):
        """probabilities Σ=1 且与 top_k 逐位对齐；top_k == argsort(-fused_probs)[:8]。"""
        periods, digits = _apply_setup(tmp_path, monkeypatch, apply_weight=0.10)
        _craft_state(digits, n=300, target=3.0)
        pred = _make_prediction()
        next_period = str(int(periods[-1]) + 1)
        assert oh.apply_correction(pred, period=next_period) is not None
        for pos in oh.POSITIONS:
            pd_ = pred[pos]
            probs = pd_["probabilities"]
            top_k = pd_["top_k"]
            assert len(probs) == len(top_k) == 8
            assert abs(sum(probs) - 1.0) < 1e-12
            fp = pd_["fused_probs"]
            expect_top8 = np.argsort(-np.asarray(fp))[:8].astype(int).tolist()
            assert top_k == expect_top8
            s8 = sum(fp[d] for d in top_k)
            for i, d in enumerate(top_k):
                assert probs[i] == pytest.approx(fp[d] / s8, rel=1e-9)

    def test_apply_weight_zero_identity(self, tmp_path, monkeypatch):
        """apply_weight=0（熔断）→ 返回 None 且 prediction 逐位不变（含无审计键）。"""
        _apply_setup(tmp_path, monkeypatch, apply_weight=0.0)
        assert oh.get_apply_weight() == 0.0
        pred = _make_prediction()
        snapshot = copy.deepcopy(pred)
        assert oh.apply_correction(pred, period="2026301") is None
        assert pred == snapshot, "熔断态 prediction 必须逐位不变"

    def test_apply_out_of_top8_overtakes(self, tmp_path, monkeypatch):
        """构造 Δ 使界外数字（8）超越界内数字（7）→ top_k_changed=True 且三件套一致。"""
        periods, digits = _apply_setup(tmp_path, monkeypatch, apply_weight=0.10)
        _craft_state(digits, n=300, target=3.0)
        pred = _make_prediction()
        old_top = {pos: list(pred[pos]["top_k"]) for pos in oh.POSITIONS}
        next_period = str(int(periods[-1]) + 1)
        result = oh.apply_correction(pred, period=next_period)
        assert result is not None
        assert result["top_k_changed"]["wan"] is True
        assert result["changed_positions"] == ["wan"]
        wan = pred["wan"]
        assert 8 in wan["top_k"] and 7 not in wan["top_k"]
        # 三件套一致：top_k == argsort(-fused_probs)[:8]，概率与数字逐位对齐
        fp = wan["fused_probs"]
        assert wan["top_k"] == np.argsort(-np.asarray(fp))[:8].astype(int).tolist()
        s8 = sum(fp[d] for d in wan["top_k"])
        for i, d in enumerate(wan["top_k"]):
            assert wan["probabilities"][i] == pytest.approx(fp[d] / s8, rel=1e-9)
        assert abs(sum(wan["probabilities"]) - 1.0) < 1e-9
        assert wan["orientation_top_k_changed"] is True
        # 其余位置 Δ≡0 → top_k 不变、changed=false
        for pos in ("qian", "bai", "shi", "ge"):
            assert pred[pos]["top_k"] == old_top[pos]
            assert result["top_k_changed"][pos] is False

    def test_apply_fail_open_on_corrupt_state_or_nan(self, tmp_path, monkeypatch):
        """state 损坏（非法 JSON / W 含 NaN）/ fp 长度≠10 → None 且 prediction 原样。"""
        periods, _digits = _apply_setup(tmp_path, monkeypatch, apply_weight=0.10)
        state_path = oh._STATE_PATH
        state_path.parent.mkdir(parents=True, exist_ok=True)
        next_period = str(int(periods[-1]) + 1)
        # (a) 非法 JSON 状态文件
        pred = _make_prediction()
        snapshot = copy.deepcopy(pred)
        state_path.write_text("{not-valid-json", encoding="utf-8")
        assert oh.apply_correction(pred, period=next_period) is None
        assert pred == snapshot
        # (b) W 含 NaN
        learner = oh.OrientationHeadLearner()
        learner.W[0, 0, 0] = float("nan")
        assert learner.save_state()
        assert oh.apply_correction(pred, period=next_period) is None
        assert pred == snapshot
        # (c) fp 长度≠10（状态正常回零态，但 fp 非法仍 fail-open）
        state_path.unlink()
        bad_pred = _make_prediction()
        bad_pred["wan"]["fused_probs"] = [0.1] * 9
        snap2 = copy.deepcopy(bad_pred)
        assert oh.apply_correction(bad_pred, period=next_period) is None
        assert bad_pred == snap2

    def test_apply_feature_prefix_invariance(self, tmp_path, monkeypatch):
        """apply 特征前缀不变性：目标期之后追加未来数据，同一期校正结果逐值不变。"""
        periods, digits = _apply_setup(tmp_path, monkeypatch, apply_weight=0.10)
        _craft_state(digits, n=300, target=3.0)
        next_period = str(int(periods[-1]) + 1)
        pred1 = _make_prediction()
        r1 = oh.apply_correction(pred1, period=next_period)
        assert r1 is not None
        # 同 seed 扩到 350 期（前 300 行逐值相同，301..350 为「未来期」）
        hist_dir2 = tmp_path / "hist2"
        hist_dir2.mkdir(parents=True, exist_ok=True)
        csv_path2, _, _ = _make_history(hist_dir2, n=350, seed=7)
        monkeypatch.setattr(oh, "_CSV_PATH", csv_path2)
        pred2 = _make_prediction()
        r2 = oh.apply_correction(pred2, period=next_period)
        assert r2 is not None
        for pos in oh.POSITIONS:
            assert pred2[pos]["fused_probs"] == pred1[pos]["fused_probs"]
            assert pred2[pos]["top_k"] == pred1[pos]["top_k"]
            assert pred2[pos]["probabilities"] == pred1[pos]["probabilities"]

    def test_learning_idempotent_same_period(self, tmp_path, monkeypatch):
        """幂等保护（2026-10-01 复查修复）：主链补跑/重跑同一天时，同一期重复
        update 必须被跳过（W 不变、n_updates 不增），防止重复 shrink 收敛坍缩。"""
        periods, digits = _apply_setup(tmp_path, monkeypatch, apply_weight=0.10)
        learner = oh.OrientationHeadLearner()
        f, _ = oh.OrientationFeatures.extract(digits, 300)
        f_learn = np.nan_to_num(f, nan=0.0)
        actual = digits[299]
        r1 = learner.update(f_learn, actual, learned_period=str(periods[299]))
        assert r1["skipped"] is False
        w_after_first = learner.W.copy()
        n_after_first = learner.n_updates
        # 同一期重复学习（主链重跑场景）→ 跳过
        r2 = learner.update(f_learn, actual, learned_period=str(periods[299]))
        assert r2["skipped"] is True
        assert learner.n_updates == n_after_first
        assert np.array_equal(learner.W, w_after_first)
        # 新的一期 → 正常更新
        r3 = learner.update(f_learn, actual, learned_period=str(periods[298]))
        assert r3["skipped"] is False
        assert learner.n_updates == n_after_first + 1
        # 不传 learned_period（兼容旧调用）→ 永不跳过
        r4 = learner.update(f_learn, actual)
        assert r4["skipped"] is False
        # state 持久化含 last_learned_period（重启后幂等仍成立）
        assert learner.save_state()
        learner2 = oh.OrientationHeadLearner()
        learner2.load_state()
        assert learner2.last_learned_period is None  # 旧调用未登记 → 不拦截
        r5 = learner2.update(f_learn, actual, learned_period=str(periods[299]))
        assert r5["skipped"] is False
