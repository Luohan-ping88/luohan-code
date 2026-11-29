# -*- coding: utf-8 -*-
"""F1 掩码位重建 / 去噪一致性目标（纯 numpy + scikit-learn）。

产出物严格限定为三类，**不产生任何可回灌生产 ``fit()`` 的权重**：
1. ``representation``：标准化 + ``np.linalg.svd`` 截断得到的投影矩阵 z(x)；
2. ``consistency``：clean 与 perturbed 表征余弦；
3. ``aux_stats``：掩码重建损失 / 香农熵 / 分布矩 / sklearn 对照诊断。

⛔ 防伪造注释（必须随代码保留，禁止删除）：
在 i.i.d. 未拒绝的数据上，若模型只学到逐位边际均匀，则
``L_pert ≈ L_clean``、退化幅度 ≈ 0，看起来「很鲁棒」但其实什么都没学。
⇒ 必须用 M3 阳性对照（注入已知漂移能否检出）+ M4 阴性对照（空报率
是否 α 校准）**双向夹逼**；只有「power 曲线达标 **且** FPR 在带内 **且**
样本外双数字齐备」才允许称「适应能力在给定扰动阶梯上达判据」。
任何只看 M1 接近 0 就宣布提升的逻辑都是伪造信号，本模块禁止实现。

绝对重建水平只对标零假设参照（逐位均匀 p=0.1、熵 log2(10)≈3.3219 bits），
不作能力量；合法量是退化幅度 Δ 与 A/B 相对差。
"""
from __future__ import annotations

import hashlib
import math
import warnings
from dataclasses import dataclass, field
from typing import Callable, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression

from .config import SSLContractViolation, SSLStageError
from .data import POSITIONS, PerturbedBatch

__all__ = [
    "RepresentationProjector",
    "LevelResult",
    "SSLObjectiveResult",
    "_ObjectiveBase",
    "F1MaskedDenoiseObjective",
    "RandomProjectionBaseline",
    "make_mask",
]

N_COMPONENTS = 8
SVD_COMPONENTS = 16
MASK_RATE = 0.20
LR_MAX_ITER = 60
LR_C = 0.5
_MISSING = -1


def _design_matrix(x: np.ndarray) -> np.ndarray:
    """把 (N,5) 数字矩阵转为 (N,50) 逐位 one-hot；``-1`` 缺失位全零。"""
    arr = np.asarray(x, dtype=np.int64)
    if arr.ndim != 2 or arr.shape[1] != 5:
        raise SSLStageError(f"设计矩阵输入形状非法：{arr.shape}，期望 (N,5)")
    out = np.zeros((arr.shape[0], 50), dtype=np.float64)
    for j in range(5):
        col = arr[:, j]
        rows = np.flatnonzero((col >= 0) & (col <= 9))
        out[rows, j * 10 + col[rows]] = 1.0
    return out


def _standardizer(design: np.ndarray, fit_rows: int) -> tuple[np.ndarray, np.ndarray]:
    """仅用表观窗拟合标准化参数，避免样本外信息泄漏。"""
    base = design[:fit_rows]
    mean = base.mean(axis=0)
    scale = base.std(axis=0)
    scale = np.where(scale < 1e-9, 1.0, scale)
    return mean, scale


def _marginal_head(
    rows: np.ndarray, degraded_rows: Sequence[np.ndarray] | None = None
) -> np.ndarray:
    """numpy 闭式边际估计（Laplace α=1 平滑），返回 (5,10) 概率矩阵。

    on 臂额外用「清洁 + 可控退化」样本做去噪增广估计（F1 目标的一部分）；
    off 臂仅用清洁样本。两者都只在**表观窗**内拟合，留出窗不参与，
    避免样本外信息泄漏。⛔ 该头只用于离线对照，不回灌生产 fit()。
    """
    blocks: list[np.ndarray] = [np.asarray(rows, dtype=np.int64)]
    if degraded_rows is not None:
        blocks.extend(np.asarray(block, dtype=np.int64) for block in degraded_rows)
    array = np.vstack(blocks)
    prob = np.ones((5, 10), dtype=np.float64)
    for j in range(5):
        col = array[:, j]
        valid = col[(col >= 0) & (col <= 9)]
        prob[j] += np.bincount(valid, minlength=10).astype(np.float64)
    prob /= prob.sum(axis=1, keepdims=True)
    return prob


def _row_recon_loss(
    rows: np.ndarray, mask: np.ndarray, marginals: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """掩码位交叉熵重建损失，返回 (逐行均值损失, 逐行有效掩码位数)。"""
    array = np.asarray(rows, dtype=np.int64)
    bool_mask = np.asarray(mask, dtype=bool)
    loss_sum = np.zeros(array.shape[0], dtype=np.float64)
    count = np.zeros(array.shape[0], dtype=np.float64)
    for j in range(5):
        col = array[:, j]
        valid = bool_mask[:, j] & (col >= 0) & (col <= 9)
        idx = np.flatnonzero(valid)
        if idx.size == 0:
            continue
        prob = marginals[j, col[idx]]
        loss_sum[idx] += -np.log(np.clip(prob, 1e-12, 1.0))
        count[idx] += 1.0
    return loss_sum / np.where(count > 0.0, count, 1.0), count


def _cosine_rows(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """逐行余弦相似度与归一化漂移范数 D_rep。"""
    dot = np.sum(a * b, axis=1)
    norm_a = np.linalg.norm(a, axis=1)
    norm_b = np.linalg.norm(b, axis=1)
    denom = np.maximum(norm_a * norm_b, 1e-12)
    cos = np.clip(dot / denom, -1.0, 1.0)
    drift = np.linalg.norm(a - b, axis=1) / np.maximum(norm_a, 1e-12)
    return cos, drift


def make_mask(clean: np.ndarray, seed: int) -> np.ndarray:
    """生成固定掩码（A/B 两臂、所有批次共用同一掩码，保证同窗同种子）。"""
    arr = np.asarray(clean, dtype=np.int64)
    rng = np.random.default_rng(
        [int(seed), 9001, int(arr.shape[0]), int(arr.shape[1])]
    )
    return rng.random(arr.shape) < MASK_RATE


@dataclass
class RepresentationProjector:
    """表征投影器：标准化 + SVD 截断（on 臂）或固定随机投影（off 臂）。"""

    mean: np.ndarray
    scale: np.ndarray
    projector: np.ndarray
    k: int
    mode: str
    svd_singular_values: np.ndarray

    def transform(self, x: np.ndarray) -> np.ndarray:
        """返回 z(x) = standardize(one_hot(x)) @ projector。"""
        standardized = (_design_matrix(x) - self.mean) / self.scale
        return standardized @ self.projector

    def fit_transform(self, x: np.ndarray) -> np.ndarray:
        """与 ``transform`` 相同；拟合已在构造前完成。"""
        return self.transform(x)

    def export_init_state(self) -> dict:
        """导出「表征初始化」限定物（仅对照报告用，⛔ 不回灌 fit()）。"""
        payload = {
            "mode": self.mode,
            "k": int(self.k),
            "projector_shape": [int(v) for v in self.projector.shape],
            "projector_sha256": hashlib.sha256(
                np.ascontiguousarray(self.projector, dtype=np.float64).tobytes()
            ).hexdigest(),
            "projector": self.projector.tolist(),
            "mean": self.mean.tolist(),
            "scale": self.scale.tolist(),
            "svd_singular_values": self.svd_singular_values.tolist(),
            "note": (
                "限定物：表征初始化权重，仅用于离线 A/B 对照报告；"
                "⛔ 不产生任何可回灌生产 fit() / predict 的权重"
            ),
        }
        return payload


def _fit_f1_projector(
    clean: np.ndarray, batches: Sequence[PerturbedBatch], fit_rows: int
) -> RepresentationProjector:
    """on 臂：去噪一致性 SVD 截断投影。

    把清洁样本与各档退化样本**堆叠**后做 SVD，取前 d 个右奇异向量再截断到 k
    维。退化样本参与拟合即「去噪」；投影矩阵是拟合产物，但不写回生产模型。
    """
    design = _design_matrix(clean)
    mean, scale = _standardizer(design, fit_rows)
    standardized = (design - mean) / scale
    stride = max(1, fit_rows // 2000)
    stack: list[np.ndarray] = [standardized[:fit_rows:stride]]
    for batch in batches:
        if batch.spec.level == 0:
            continue
        degraded = (_design_matrix(batch.perturbed) - mean) / scale
        stack.append(degraded[:fit_rows:stride])
    matrix = np.vstack(stack)
    _, singular, vt = np.linalg.svd(
        matrix - matrix.mean(axis=0), full_matrices=False
    )
    d = min(SVD_COMPONENTS, vt.shape[0])
    reduced = vt[:d].T
    k = min(N_COMPONENTS, d)
    projector = reduced[:, :k]
    return RepresentationProjector(
        mean=mean,
        scale=scale,
        projector=projector,
        k=k,
        mode="f1_masked_denoise_svd_truncated",
        svd_singular_values=singular[:d],
    )


def _fit_random_projector(
    clean: np.ndarray, seed: int, fit_rows: int
) -> RepresentationProjector:
    """off 臂：不预训练的随机投影基线（固定种子、正交化，不拟合数据方向）。"""
    design = _design_matrix(clean)
    mean, scale = _standardizer(design, fit_rows)
    rng = np.random.default_rng([int(seed), 4242])
    candidate = rng.normal(size=(50, N_COMPONENTS))
    orthogonal, _ = np.linalg.qr(candidate)
    return RepresentationProjector(
        mean=mean,
        scale=scale,
        projector=orthogonal,
        k=N_COMPONENTS,
        mode="off_random_projection_no_pretrain",
        svd_singular_values=np.array([], dtype=np.float64),
    )


def _fit_lr_heads(
    clean_train: np.ndarray, max_iter: int
) -> tuple[list[tuple[LogisticRegression, list[int], int]], dict]:
    """用 sklearn 多项式 LogisticRegression 建 5 个掩码位重建头（对照诊断）。

    输入为「其他 4 位」的 40 维 one-hot，输出目标位 0–9；低 max_iter、
    ``n_jobs=1``。该头只作独立对照诊断，**不**替代闭式边际重建损失，
    也**不**写回任何生产模型。
    """
    design = _design_matrix(clean_train)
    heads: list[tuple[LogisticRegression, list[int], int]] = []
    diagnostics: dict = {
        "estimator": "sklearn.linear_model.LogisticRegression",
        "solver": "lbfgs",
        "max_iter": int(max_iter),
        "n_jobs": 1,
        "C": LR_C,
        "train_logloss_per_position": {},
    }
    for j in range(5):
        cols = [i for i in range(50) if not (j * 10 <= i < (j + 1) * 10)]
        target = clean_train[:, j]
        valid = (target >= 0) & (target <= 9)
        x_train = design[valid][:, cols]
        y_train = target[valid]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            estimator = LogisticRegression(
                max_iter=max_iter, n_jobs=1, solver="lbfgs", C=LR_C
            )
            estimator.fit(x_train, y_train)
            proba = estimator.predict_proba(x_train)
        class_index = np.searchsorted(estimator.classes_, y_train)
        logloss = float(
            np.mean(
                -np.log(
                    np.clip(
                        proba[np.arange(y_train.size), class_index], 1e-12, 1.0
                    )
                )
            )
        )
        heads.append((estimator, cols, j))
        diagnostics["train_logloss_per_position"][POSITIONS[j]] = round(logloss, 6)
    return heads, diagnostics


def _lr_logloss(
    head: tuple[LogisticRegression, list[int], int], rows: np.ndarray
) -> float:
    """计算某个 LR 重建头在给定行上的掩码位交叉熵（独立对照）。"""
    estimator, cols, j = head
    design = _design_matrix(rows)[:, cols]
    target = rows[:, j]
    valid = (target >= 0) & (target <= 9)
    if not bool(np.any(valid)):
        raise SSLStageError("LR 重建头诊断输入无有效数字")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        proba = estimator.predict_proba(design[valid])
    class_index = np.searchsorted(estimator.classes_, target[valid])
    return float(
        np.mean(
            -np.log(
                np.clip(
                    proba[np.arange(int(valid.sum())), class_index], 1e-12, 1.0
                )
            )
        )
    )


@dataclass
class LevelResult:
    """单个扰动档在某一臂上的逐行量化结果（供表观 / 样本外切分）。"""

    key: str
    kind: str
    intensity: float
    param_name: str
    param_value: float
    anchor: str
    delta_l_row: np.ndarray
    s_rep_row: np.ndarray
    d_rep_row: np.ndarray
    recon_clean_row: np.ndarray
    recon_pert_row: np.ndarray


@dataclass
class SSLObjectiveResult:
    """F1 目标（或 off 基线）的三类限定物 + 逐档结果。

    ``representation`` / ``consistency`` / ``aux_stats`` 为允许产出的三类物；
    ``init_state`` 仅记录投影矩阵供报告复核；``regularizer`` 为一致性正则量。
    ⛔ 全部产出均不可回灌生产 ``fit()``。
    """

    objective_id: str
    representation: dict
    consistency: dict
    aux_stats: dict
    init_state: dict
    regularizer: float
    levels: list[LevelResult] = field(default_factory=list)


def _evaluate_objective(
    objective_id: str,
    projector: RepresentationProjector,
    marginals: np.ndarray,
    clean: np.ndarray,
    batches: Sequence[PerturbedBatch],
    mask: np.ndarray,
    fit_rows: int,
    lr_heads: list[tuple[LogisticRegression, list[int], int]],
    lr_diag: dict,
) -> tuple[SSLObjectiveResult, np.ndarray, np.ndarray]:
    """计算逐档重建 / 一致性指标，组装 :class:`SSLObjectiveResult`。"""
    clean_array = np.asarray(clean, dtype=np.int64)
    z_clean = projector.transform(clean_array)
    clean_loss_row, _ = _row_recon_loss(clean_array, mask, marginals)
    l_clean = float(np.mean(clean_loss_row[:fit_rows]))
    if not math.isfinite(l_clean) or l_clean <= 0.0:
        raise SSLStageError(
            f"清洁重建损失非法：L_clean={l_clean}；⛔ 禁止以零/NaN 作分母"
        )

    levels: list[LevelResult] = []
    consistency: dict[str, float] = {}
    recon_by_key: dict[str, float] = {}
    z_by_key: dict[str, np.ndarray] = {}
    for batch in batches:
        z_pert = projector.transform(batch.perturbed)
        pert_loss_row, _ = _row_recon_loss(batch.perturbed, mask, marginals)
        delta_row = (pert_loss_row - clean_loss_row) / l_clean
        cos_row, drift_row = _cosine_rows(z_clean, z_pert)
        levels.append(
            LevelResult(
                key=batch.key,
                kind=batch.spec.kind,
                intensity=batch.intensity,
                param_name=batch.spec.param_name,
                param_value=batch.spec.param_value,
                anchor=batch.spec.anchor,
                delta_l_row=delta_row,
                s_rep_row=cos_row,
                d_rep_row=drift_row,
                recon_clean_row=clean_loss_row,
                recon_pert_row=pert_loss_row,
            )
        )
        consistency[batch.key] = float(np.mean(cos_row))
        recon_by_key[batch.key] = float(np.mean(pert_loss_row))
        z_by_key[batch.key] = z_pert

    # sklearn LR 头在「清洁 + 一档退化」上的独立对照诊断（真实计算，非占位）。
    degraded_key = next(
        (b.key for b in batches if b.spec.level == 2), batches[-1].key
    )
    degraded_batch = next(b for b in batches if b.key == degraded_key)
    lr_diag["degraded_logloss_per_position"] = {}
    for head in lr_heads:
        _, _, j = head
        lr_diag["degraded_logloss_per_position"][POSITIONS[j]] = round(
            _lr_logloss(head, degraded_batch.perturbed[:fit_rows]), 6
        )
    lr_diag["degraded_batch_key"] = degraded_key

    entropy = []
    for j in range(5):
        p = marginals[j]
        entropy.append(float(-(p * np.log2(np.clip(p, 1e-12, 1.0))).sum()))
    moments = {
        "mean_per_position": [float(v) for v in clean_array[:fit_rows].mean(axis=0)],
        "variance_per_position": [
            float(v) for v in clean_array[:fit_rows].var(axis=0)
        ],
    }
    aux_stats = {
        "recon_loss_clean": l_clean,
        "recon_loss_by_key": recon_by_key,
        "entropy_bits_per_position": [round(v, 6) for v in entropy],
        "distribution_moments": moments,
        "marginals": marginals.tolist(),
        "mask_rate": MASK_RATE,
        "lr_head": lr_diag,
        "note": (
            "绝对重建水平只对标零假设参照（逐位均匀 p=0.1、熵 log2(10)≈3.3219 bits），"
            "不作能力量；合法量是退化幅度 Δ 与 A/B 相对差。"
            "L_pert≈L_clean 只说明边际均匀，⛔ 不得据此宣布适应能力提升。"
        ),
    }
    regularizer = (
        float(np.mean([1.0 - value for value in consistency.values()]))
        if consistency
        else 0.0
    )
    representation = {
        "mode": projector.mode,
        "k": int(projector.k),
        "z_clean": z_clean,
        "z_by_key": z_by_key,
        "projector_sha256": hashlib.sha256(
            np.ascontiguousarray(projector.projector, dtype=np.float64).tobytes()
        ).hexdigest(),
    }
    result = SSLObjectiveResult(
        objective_id=objective_id,
        representation=representation,
        consistency=consistency,
        aux_stats=aux_stats,
        init_state=projector.export_init_state(),
        regularizer=regularizer,
        levels=levels,
    )
    return result, projector.projector, marginals


class _ObjectiveBase:
    """两臂共用的完整实现（⛔ 无未实现方法、无桩函数）。

    **冻结参数契约**：``n_components`` / ``mask_rate`` 两个构造参数当前
    **不参与计算**——真正生效的是模块常量 ``N_COMPONENTS`` /
    ``MASK_RATE``（``make_mask`` 与 ``_fit_f1_projector`` /
    ``_fit_random_projector`` 直接读常量）。为杜绝「入参可配置但静默无效」的
    可审查性失真，传入值与常量不一致时**显式拒绝**，不做静默接管。
    """

    def __init__(
        self,
        objective_id: str,
        seed: int,
        n_components: int,
        mask_rate: float,
        max_iter: int,
    ) -> None:
        components = int(n_components)
        rate = float(mask_rate)
        if components != N_COMPONENTS:
            raise SSLContractViolation(
                f"{objective_id}: n_components={components} 未接线——该参数当前"
                f"**冻结**为模块常量 N_COMPONENTS={N_COMPONENTS}"
                "（投影器维度未贯通到构造参数）。⛔ 静默接受「可配置但实际无效」"
                "的入参属可审查性失真；参数可配置化属独立专项。"
            )
        if rate != MASK_RATE:
            raise SSLContractViolation(
                f"{objective_id}: mask_rate={rate} 未接线——该参数当前**冻结**为"
                f"模块常量 MASK_RATE={MASK_RATE}"
                "（``make_mask`` 直接读常量，构造函数值不参与计算）。"
                "⛔ 静默接受「可配置但实际无效」的入参属可审查性失真；"
                "参数可配置化属独立专项。"
            )
        self._objective_id = objective_id
        self._seed = int(seed)
        self.n_components = components
        self.mask_rate = rate
        self.max_iter = int(max_iter)
        self._projector: RepresentationProjector | None = None
        self._marginals: np.ndarray | None = None

    def objective_id(self) -> str:
        """返回预注册目标族标识。"""
        return self._objective_id

    def _require_fitted(self) -> RepresentationProjector:
        """返回已拟合投影器；未拟合时显式抛错，⛔ 禁止静默降级。"""
        if self._projector is None or self._marginals is None:
            raise SSLStageError(
                f"{self._objective_id} 尚未调用 fit_transform；⛔ 禁止静默降级"
            )
        return self._projector

    def _common_fit(
        self,
        clean: np.ndarray,
        perturbed_batches: Sequence[PerturbedBatch],
        seed: int,
        fit_rows: int | None,
        mask: np.ndarray | None,
        projector_factory: Callable[..., RepresentationProjector],
        marginal_factory: Callable[..., np.ndarray],
        marginal_source: str,
    ) -> SSLObjectiveResult:
        """两臂共用的拟合 / 评估流程。

        两臂差异仅来自两处：投影矩阵（SVD 截断去噪 vs 随机投影）与
        掩码位重建边际（去噪增广 vs 仅清洁）。两者都只拟合表观窗，
        留出窗独立评估，构成真实可证伪的 A/B 对照。
        """
        array = np.asarray(clean, dtype=np.int64)
        if array.ndim != 2 or array.shape[1] != 5:
            raise SSLStageError(f"目标输入形状非法：{array.shape}，期望 (N,5)")
        if not perturbed_batches:
            raise SSLStageError("扰动批次为空；⛔ 拒绝无对照的实验")
        rows = int(fit_rows) if fit_rows is not None else max(1, int(array.shape[0] * 0.8))
        rows = max(10, min(rows, array.shape[0] - 1))
        bool_mask = make_mask(array, seed) if mask is None else np.asarray(mask, dtype=bool)
        projector = projector_factory(array, perturbed_batches, rows, seed)
        marginals = marginal_factory(array, perturbed_batches, rows)
        lr_heads, lr_diag = _fit_lr_heads(array[:rows], self.max_iter)
        result, _, _ = _evaluate_objective(
            objective_id=self._objective_id,
            projector=projector,
            marginals=marginals,
            clean=array,
            batches=perturbed_batches,
            mask=bool_mask,
            fit_rows=rows,
            lr_heads=lr_heads,
            lr_diag=lr_diag,
        )
        result.aux_stats["marginal_source"] = marginal_source
        self._projector = projector
        self._marginals = marginals
        return result

    def encode(self, x: np.ndarray) -> np.ndarray:
        """返回表征 z(x)。"""
        return self._require_fitted().transform(x)

    def recon_loss(
        self, clean: np.ndarray, degraded: np.ndarray, mask: np.ndarray
    ) -> float:
        """返回退化样本在给定掩码下的平均交叉熵重建损失。"""
        self._require_fitted()
        loss_row, _ = _row_recon_loss(
            np.asarray(degraded, dtype=np.int64),
            np.asarray(mask, dtype=bool),
            self._marginals,
        )
        return float(np.mean(loss_row))

    def consistency(self, clean: np.ndarray, degraded: np.ndarray) -> float:
        """返回 clean 与 degraded 表征的平均余弦一致度。"""
        projector = self._require_fitted()
        z_clean = projector.transform(clean)
        z_degraded = projector.transform(degraded)
        cos_row, _ = _cosine_rows(z_clean, z_degraded)
        return float(np.mean(cos_row))

    def simulate_output(self, rows: np.ndarray, seed: int) -> np.ndarray:
        """从重建边际采样出「推理输出」矩阵 (N,5)。

        本阶段**不向生产 fit()/predict 回灌任何权重**；两臂使用同一组均匀
        随机数、各自仅用表观窗拟合的重建边际，因此输出高度同源但非逐字相同。
        M5 的 TOST 用于验证该边界未被破坏，并另做注入变异自检以证明
        TOST 不是恒真判定。
        """
        self._require_fitted()
        array = np.asarray(rows, dtype=np.int64)
        rng = np.random.default_rng([int(seed), 7777])
        uniforms = rng.random(array.shape)
        cumulative = np.cumsum(self._marginals, axis=1)
        output = np.empty(array.shape, dtype=np.int64)
        for j in range(5):
            output[:, j] = np.searchsorted(cumulative[j], uniforms[:, j], side="right")
        return np.clip(output, 0, 9).astype(np.int64)


class F1MaskedDenoiseObjective(_ObjectiveBase):
    """on 臂：F1 掩码位重建 + 去噪一致性（SVD 截断投影）。"""

    def __init__(
        self,
        seed: int = 20261106,
        n_components: int = N_COMPONENTS,
        mask_rate: float = MASK_RATE,
        max_iter: int = LR_MAX_ITER,
    ) -> None:
        super().__init__(
            objective_id="f1_masked_denoise",
            seed=seed,
            n_components=n_components,
            mask_rate=mask_rate,
            max_iter=max_iter,
        )

    def fit_transform(
        self,
        clean: np.ndarray,
        perturbed_batches: Sequence[PerturbedBatch],
        seed: int,
        fit_rows: int | None = None,
        mask: np.ndarray | None = None,
    ) -> SSLObjectiveResult:
        """拟合 on 臂投影并产出三类限定物。"""

        def factory(
            array: np.ndarray,
            batches: Sequence[PerturbedBatch],
            rows: int,
            unused_seed: int,
        ) -> RepresentationProjector:
            return _fit_f1_projector(array, batches, rows)

        def marginal_factory(
            array: np.ndarray,
            batches: Sequence[PerturbedBatch],
            rows: int,
        ) -> np.ndarray:
            degraded = [
                batch.perturbed[:rows]
                for batch in batches
                if batch.spec.level > 0
            ]
            return _marginal_head(array[:rows], degraded)

        return self._common_fit(
            clean,
            perturbed_batches,
            seed,
            fit_rows,
            mask,
            factory,
            marginal_factory,
            "on: 清洁 + 可控退化去噪增广（仅表观窗拟合）",
        )


class RandomProjectionBaseline(_ObjectiveBase):
    """off 臂：不预训练的随机投影基线（逐字节等价路径的对照臂）。"""

    def __init__(
        self,
        seed: int = 20261106,
        n_components: int = N_COMPONENTS,
        mask_rate: float = MASK_RATE,
        max_iter: int = LR_MAX_ITER,
    ) -> None:
        super().__init__(
            objective_id="off_random_projection",
            seed=seed,
            n_components=n_components,
            mask_rate=mask_rate,
            max_iter=max_iter,
        )

    def fit_transform(
        self,
        clean: np.ndarray,
        perturbed_batches: Sequence[PerturbedBatch],
        seed: int,
        fit_rows: int | None = None,
        mask: np.ndarray | None = None,
    ) -> SSLObjectiveResult:
        """构造 off 臂随机投影并产出同结构的三类限定物。"""

        def factory(
            array: np.ndarray,
            batches: Sequence[PerturbedBatch],
            rows: int,
            seed_value: int,
        ) -> RepresentationProjector:
            return _fit_random_projector(array, seed_value, rows)

        def marginal_factory(
            array: np.ndarray,
            batches: Sequence[PerturbedBatch],
            rows: int,
        ) -> np.ndarray:
            return _marginal_head(array[:rows])

        return self._common_fit(
            clean,
            perturbed_batches,
            seed,
            fit_rows,
            mask,
            factory,
            marginal_factory,
            "off: 仅清洁样本（仅表观窗拟合，无去噪增广）",
        )
