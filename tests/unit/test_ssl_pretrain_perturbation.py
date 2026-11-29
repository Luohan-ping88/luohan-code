# -*- coding: utf-8 -*-
"""回归锁：四类可控扰动的形状 / 值域 / 可复现性 / 非模式标注。

覆盖：4 类 × 4 档共 16 批次的形状与取值范围、同 seed 逐字节可复现、
不生成新标签也不增广新样本行、22 跳空锚与 280 重复行的「非模式」标注、
只读快照与扰动批次的 sha256 稳定性。

⛔ O-8：数据全部由 numpy 合成；唯一落盘是 ``tmp_path`` 下的合成 CSV 副本；
不读写生产 CSV，不写 logs/ models/ data/ config/。
"""
from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.ssl_pretrain.config import SSLStageError  # noqa: E402
from src.core.ssl_pretrain.data import (  # noqa: E402
    DUPLICATE_NOTE,
    PerturbationBuilder,
    load_snapshot,
)

N_ROWS = 600
N_GAPS = 22
N_DUP_EXTRA = 280
SEED = 20261107


def _synthetic_digits() -> np.ndarray:
    """600 行互不相同的 5 位组合，再植入 280 行完全重复的额外副本。"""
    idx = np.arange(N_ROWS, dtype=np.int64)
    digits = np.stack(
        [(idx // (10**p)) % 10 for p in (4, 3, 2, 1, 0)], axis=1
    ).astype(np.int64)
    digits[N_DUP_EXTRA : 2 * N_DUP_EXTRA] = digits[:N_DUP_EXTRA]
    return digits


def _synthetic_periods() -> np.ndarray:
    """构造恰好 22 处 ``period.diff()!=1`` 的跳空序列。"""
    gaps = 1 + np.arange(N_GAPS, dtype=np.int64) * 20
    offsets = np.searchsorted(
        gaps, np.arange(N_ROWS, dtype=np.int64), side="right"
    )
    return 2004001 + np.arange(N_ROWS, dtype=np.int64) + offsets


def _write_synthetic_csv(path: Path, digits: np.ndarray, periods: np.ndarray) -> None:
    """把合成矩阵写成最小 CSV（只落 tmp_path，非生产路径）。"""
    lines = ["period,wan,qian,bai,shi,ge"]
    for period, row in zip(periods, digits):
        cells = ",".join(str(int(v)) for v in row)
        lines.append(f"{int(period)},{cells}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def bundle(tmp_path):
    """合成快照 + 16 个扰动批次（每用例独立，互不污染）。"""
    digits = _synthetic_digits()
    periods = _synthetic_periods()
    csv_path = tmp_path / "synthetic_snapshot.csv"
    _write_synthetic_csv(csv_path, digits, periods)
    snapshot = load_snapshot(str(csv_path))
    builder = PerturbationBuilder(
        clean=snapshot.digits,
        gap_indices=snapshot.gap_indices,
        seed=SEED,
    )
    return snapshot, csv_path, builder, builder.build()


def _batches_for(snapshot, seed):
    return PerturbationBuilder(
        clean=snapshot.digits,
        gap_indices=snapshot.gap_indices,
        seed=seed,
    ).build()


def _batch_digest(batches) -> str:
    """全部退化矩阵按固定顺序拼接后的 sha256（可复现性指纹）。"""
    blob = b"".join(
        np.ascontiguousarray(b.perturbed, dtype=np.int64).tobytes()
        for b in batches
    )
    return hashlib.sha256(blob).hexdigest()


class TestSnapshotReadOnly:
    """只读快照：22 跳空锚、280 重复行非模式标注、sha256 稳定。"""

    def test_gap_and_duplicate_annotations(self, bundle):
        snapshot, _, _, _ = bundle
        assert snapshot.n_rows == N_ROWS
        assert snapshot.gap_indices.size == N_GAPS
        assert snapshot.duplicate_extra_rows == N_DUP_EXTRA
        assert "非模式" in snapshot.duplicate_note
        assert "不喂给预训练目标" in snapshot.duplicate_note
        assert "非模式" in DUPLICATE_NOTE

    def test_sha256_matches_bytes_and_is_stable(self, bundle):
        snapshot, csv_path, _, _ = bundle
        raw = csv_path.read_bytes()
        assert snapshot.sha256 == hashlib.sha256(raw).hexdigest()
        assert load_snapshot(str(csv_path)).sha256 == snapshot.sha256
        assert snapshot.train_slice() == slice(0, snapshot.split_index)
        assert snapshot.holdout_slice() == slice(snapshot.split_index, N_ROWS)

    def test_missing_snapshot_raises_explicit_error(self, tmp_path):
        with pytest.raises(SSLStageError, match="拒绝伪造数据"):
            load_snapshot(str(tmp_path / "__missing__.csv"))


class TestFourPerturbationKinds:
    """4 类 × 4 档的形状、值域、清洁对照档与标注。"""

    def test_build_produces_four_kinds_by_four_levels(self, bundle):
        _, _, _, batches = bundle
        assert len(batches) == 16
        kinds = {b.spec.kind for b in batches}
        assert kinds == {"distribution", "pattern", "noise", "incomplete"}
        for kind in kinds:
            levels = sorted(b.spec.level for b in batches if b.spec.kind == kind)
            assert levels == [0, 1, 2, 3]

    @pytest.mark.parametrize(
        "kind", ["distribution", "pattern", "noise", "incomplete"]
    )
    def test_each_level_shape_value_range_and_no_new_labels(self, bundle, kind):
        snapshot, _, _, batches = bundle
        selected = [b for b in batches if b.spec.kind == kind]
        assert len(selected) == 4
        low = -1 if kind == "incomplete" else 0
        for batch in selected:
            assert batch.clean.shape == batch.perturbed.shape == (N_ROWS, 5)
            assert batch.perturbed.dtype == np.int64
            assert int(batch.perturbed.min()) >= low
            assert int(batch.perturbed.max()) <= 9
            # 不生成新标签：清洁矩阵逐字节不动、行数不增广
            assert np.array_equal(batch.clean, snapshot.digits)
            assert batch.perturbed.shape[0] == snapshot.n_rows
            assert batch.intensity == pytest.approx(batch.spec.level / 3.0)

    def test_level_zero_is_clean_control(self, bundle):
        _, _, _, batches = bundle
        for batch in batches:
            if batch.spec.level == 0:
                assert np.array_equal(batch.perturbed, batch.clean)

    def test_incomplete_uses_real_gap_anchor_and_non_pattern_note(self, bundle):
        snapshot, _, _, batches = bundle
        assert snapshot.gap_indices.size == 22
        selected = [b for b in batches if b.spec.kind == "incomplete"]
        assert len(selected) == 4
        assert all("22 跳空" in b.spec.anchor for b in selected)
        assert all("不判为可利用模式" in b.spec.note for b in selected)
        assert any(
            int(b.perturbed.min()) == -1 for b in selected if b.spec.level > 0
        )

    def test_notes_forbid_new_labels_and_pattern_claims(self, bundle):
        _, _, _, batches = bundle
        notes = " ".join(b.spec.note for b in batches)
        assert "不生成新标签" in notes
        assert "不把 280 重复行当模式" in notes
        assert "不判为可利用模式" in notes

    def test_no_synthetic_label_generation_imports(self):
        source = (ROOT / "src/core/ssl_pretrain/data.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        assert not ({"imblearn", "torch", "tensorflow"} & imported)


class TestReproducibility:
    """同 seed 逐字节一致；换 seed 指纹变化；快照 sha256 稳定。"""

    def test_same_seed_same_result(self, bundle):
        snapshot, _, _, batches = bundle
        again = _batches_for(snapshot, SEED)
        assert [b.spec.key for b in batches] == [b.spec.key for b in again]
        assert all(
            np.array_equal(a.perturbed, b.perturbed)
            for a, b in zip(batches, again)
        )

    def test_batch_snapshot_sha256_is_stable_and_seed_sensitive(self, bundle):
        snapshot, _, _, batches = bundle
        first = _batch_digest(batches)
        assert _batch_digest(_batches_for(snapshot, SEED)) == first
        assert _batch_digest(_batches_for(snapshot, SEED + 1)) != first
