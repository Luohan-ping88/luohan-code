"""特征去相关 / 降冗余模块（稳定性优化，不抬高准确率上限）。

背景：特征多样性诊断（results/feature_diversity_20260805.json）发现生产特征
  - 200 个特征的**有效秩仅 14.4/200 = 7.2%**
  - 相关矩阵条件数 **2.7e19**（灾难性共线）
  - **冗余度 92.8%**

本模块提供两类去相关手段（均默认关闭，须过 OOS 增益门才可启用）：
  1. prune（相关性剪枝，保留可解释命名特征）：
     贪心移除"高互相关对"中更冗余的一方，输出保留列名列表。
  2. whiten_pca（PCA 白化，丢解释性换正交性）：
     保留解释方差≥keep_var 的主成分并白化，输出投影矩阵。

二者都会显著降低条件数、缓解病态，从而提升训练数值稳定性、
降低过拟合方差。是否进入生产，由多窗口 OOS 增益门决定。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from src.core.utils.time_utils import now_utc8

ROOT = Path(__file__).resolve().parent.parent.parent.parent
MASK_PATH = ROOT / "logs" / "feature_decorrelate_mask.json"
# 【2026-10-14 修复】C6 条件数趋势门落盘路径提为模块级常量：原为 _write_cond_health 内
# 局部变量（hp = ROOT/"health"/...），绕过 O-8 生产写路径隔离 ⇒ 全量 pytest 改写生产
# health/decorrelate_cond.json。常量名带 _PATH 后缀即可被 conftest 反射重定向。
COND_HEALTH_PATH = ROOT / "health" / "decorrelate_cond.json"

_LOGGER = logging.getLogger("PL5.src.core.features.decorrelate")

# 基础列永不被剪枝（去相关只作用于特征列）
BASIC_COLS = ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]

# 【C2 确定性缓存】掩码进程内 memo：按 (schema, protect_sig, corr_thresh) 复用，
# 消除每周期 200+ 次的磁盘 JSON 读（磁盘掩码 v2 本身已有，memo 仅省 I/O）。
# 同输入必同掩码——纯缓存、无行为变更；PL5_DECORRELATE_CACHE_OFF=1 可停用。
_MASK_MEMO: dict[tuple[str, str, float], dict] = {}
# 【C6 可观测】每 schema 每进程仅首应用打 INFO，其余降 DEBUG；cond 阈值告警去重
_LOGGED_SCHEMA_KEYS: set[tuple[str, str, float]] = set()
_COND_WARNED: set[str] = set()


def usable_mask(X: np.ndarray) -> np.ndarray:
    """可参与相关性/条件数分析的列掩码：全有限 且 非零方差。

    生产特征矩阵（select_top=None 时 947 列）实测含 NaN 元素与零方差列，
    直接送入 LAPACK 会触发 ``SVD did not converge`` / ``Eigenvalues did not converge``。
    这些列不参与数值分析，但**不会被剪枝移除**（去相关的职责是去冗余，不是做数据清洗）。
    """
    X = np.asarray(X, dtype=float)
    if X.ndim != 2 or X.shape[1] == 0:
        return np.zeros(0, dtype=bool)
    with np.errstate(all="ignore"):
        finite = np.isfinite(X).all(axis=0)
        std = np.where(finite, X.std(axis=0), 0.0)
    return finite & (std > 1e-12)


def _condition_number(X: np.ndarray) -> float:
    """标准化后的条件数（2-范数），衡量共线严重程度。

    **契约：本函数永不抛异常** —— 条件数仅是诊断报告字段，
    任何数值失败都必须降级为 NaN，绝不能阻断剪枝主流程。
    （历史缺陷：此处 SVD 抛错会一路冒泡出 apply_decorrelate，
      导致掩码永远存不下来、去相关每次调用都重算并失败，实际从未生效。）

    数值策略：先剔除非有限/零方差列，再依次尝试
    gesdd → gesvd → 相关矩阵 eigvalsh，任一成功即返回。
    """
    try:
        X = np.asarray(X, dtype=float)
        if X.ndim != 2 or X.shape[0] < 2 or X.shape[1] < 2:
            return float("nan")
        keep = usable_mask(X)
        if keep.sum() < 2:
            return float("nan")
        Xu = X[:, keep]
        Xs = (Xu - Xu.mean(0)) / (Xu.std(0) + 1e-12)
        if not np.isfinite(Xs).all():
            return float("nan")

        # 1) LAPACK gesdd（最快，绝大多数情况可用）
        try:
            s = np.linalg.svd(Xs, compute_uv=False)
        except Exception:  # 边界统一捕获全部异常（兜底）
            s = None
        # 2) LAPACK gesvd（QR 迭代，对病态矩阵更稳健）
        if s is None:
            try:
                from scipy.linalg import svd as _sp_svd

                s = _sp_svd(Xs, compute_uv=False, lapack_driver="gesvd")
            except Exception:  # 边界统一捕获全部异常（兜底）
                s = None
        # 3) 相关矩阵特征值兜底（p×p 对称阵，代价 O(p³) 且几乎不会失败）
        if s is None:
            try:
                G = (Xs.T @ Xs) / max(Xs.shape[0] - 1, 1)
                ev = np.linalg.eigvalsh(G)              # 升序特征值
                sv = np.sqrt(np.clip(ev, 0.0, None))    # 升序奇异值
                # 相对容差（见下方 SVD 分支注释）：按矩阵尺度归一化，消除 1e-12 悬崖
                tol = float(sv[-1]) * max(Xs.shape) * float(np.finfo(float).eps)
                sv = sv[sv > tol]
                if sv.size == 0:
                    return float("inf")
                return float(sv[-1] / sv[0])
            except Exception:  # 边界统一捕获全部异常（兜底）
                return float("nan")

        s = np.asarray(s, dtype=float)
        # 【2026-09-03 修复·条件数悬崖】原用**绝对**阈值 ``s > 1e-12``：
        # 对秩亏矩阵，"数值零"奇异值（相对量级 ~1e-14）落在阈值哪一侧纯属浮点噪声，
        # 却能让条件数在数个量级间跳变 —— 实测 1918 列生产矩阵读得
        # cond_before=6.62e13（最小保留奇异值≈9.8e-12，正落在 (1e-12,1e-8] 敏感带内），
        # 而列数相当的等价矩阵前一日读得 5.61e9。该抖动经由稳定性门直接传导为
        # decorrelate 裁定漂移（0902=通过 / 0903=不通过），而脚本自身证据两日完全相同。
        # 改为**相对**容差（与 numpy.linalg.matrix_rank 默认 tol 同口径，按 max(m,n)·eps
        # 归一化），数值零被一致剔除，条件数成为稳定可比指标。
        # 安全性：谱干净(无 sv 落在敏感带)的矩阵，新旧口径结果完全一致（已实测验证）。
        tol = float(s[0]) * max(Xs.shape) * float(np.finfo(float).eps)
        s = s[s > tol]
        if s.size == 0:
            return float("inf")
        return float(s[0] / s[-1])
    except Exception:  # 边界统一捕获全部异常（兜底）
        return float("nan")


def prune_correlated(
    X: pd.DataFrame,
    corr_thresh: float = 0.95,
    verbose: bool = False,
    protect: set[str] | None = None,
) -> tuple[list[str], dict]:
    """相关性剪枝：移除高互相关对中的冗余列，保留可解释命名特征。

    Args:
        protect: 永不被剪枝的列名集合（训练期特征版本钉住的列）。

    Returns:
        (kept_columns, report)
        report 含 condition_before/after、n_removed、redundancy_before/after。
    """
    cols = list(X.columns)
    Xv = X.astype(float).values
    n = len(cols)
    cond_before = _condition_number(Xv)

    protect = set(protect or ())
    # 仅在"全有限且非零方差"的列上做相关性分析：
    # 含 NaN / 零方差的列相关系数无意义，且会污染 LAPACK。它们一律保留。
    ana = usable_mask(Xv)
    ana_idx = np.flatnonzero(ana)
    n_dirty = int(n - ana_idx.size)

    removed: set[int] = set()
    if ana_idx.size >= 2:
        with np.errstate(all="ignore"):
            corr = np.corrcoef(Xv[:, ana_idx], rowvar=False)
        corr = np.nan_to_num(corr, nan=0.0, posinf=0.0, neginf=0.0)
        abs_corr = np.abs(corr)
        mean_abs = abs_corr.mean(axis=1)

        m = ana_idx.size
        # 逐对处理：若 |corr| 超阈值，移除"平均相关性更高"的那一列
        for a in range(m):
            gi = int(ana_idx[a])
            if gi in removed:
                continue
            for b in range(a + 1, m):
                gj = int(ana_idx[b])
                if gj in removed:
                    continue
                if abs_corr[a, b] > corr_thresh:
                    drop_a = mean_abs[a] >= mean_abs[b]
                    cand = gi if drop_a else gj
                    other = gj if drop_a else gi
                    # 受保护列（训练期特征版本钉住的列）永不剪：
                    # 一旦剪掉，下游 _ensure_feature_consistency 会静默填 0，
                    # 模型将拿到全 0 废特征而不报错 —— 比不剪枝危害更大。
                    if cols[cand] in protect:
                        if cols[other] in protect:
                            continue  # 两列都受保护 → 都留
                        cand = other
                    removed.add(cand)

    # 用位置索引而非 cols.index()，避免重复列名时索引错位
    kept_idx = [i for i in range(n) if i not in removed]
    kept = [cols[i] for i in kept_idx]
    cond_after = _condition_number(Xv[:, kept_idx])

    # 冗余度 = 高互相关对( |corr|>thresh )占所有非对角对的比例（0=无冗余, 1=全冗余）
    # 只统计可分析列，避免 NaN 列被 nan_to_num 记成"0 相关"从而低估冗余度。
    def _redundancy(mat):
        try:
            if mat.ndim != 2 or mat.shape[1] < 2:
                return 0.0
            k = usable_mask(mat)
            if k.sum() < 2:
                return 0.0
            with np.errstate(all="ignore"):
                c = np.abs(np.corrcoef(mat[:, k], rowvar=False))
            c = np.nan_to_num(c, nan=0.0, posinf=0.0, neginf=0.0)
            off = c[np.triu_indices(c.shape[0], k=1)]
            return float(np.mean(off > corr_thresh)) if off.size else 0.0
        except Exception:  # 边界统一捕获全部异常（兜底）
            return float("nan")

    report = {
        "method": "prune_correlated",
        "corr_thresh": corr_thresh,
        "n_total": n,
        "n_removed": len(removed),
        "n_kept": len(kept),
        "n_analyzable": int(ana_idx.size),
        "n_skipped_dirty": n_dirty,
        "n_protected": len(protect & set(cols)),
        "condition_before": cond_before,
        "condition_after": cond_after,
        "redundancy_before": _redundancy(Xv),
        "redundancy_after": _redundancy(Xv[:, kept_idx]),
    }
    if verbose:
        print(
            f"[decorrelate] 剪枝: {n} -> {len(kept)} 列, 条件数 {cond_before:.2e} -> {cond_after:.2e}"
        )
    return kept, report


def whiten_pca(
    X: pd.DataFrame,
    keep_var: float = 0.95,
    verbose: bool = False,
) -> tuple[np.ndarray, dict]:
    """PCA 白化：保留解释方差≥keep_var 的主成分并白化（输出投影后的矩阵）。

    Returns:
        (X_white, report)
    """
    Xv = X.astype(float).values
    cond_before = _condition_number(Xv)
    mu = Xv.mean(0)
    Xc = Xv - mu
    U, S, Vt = np.linalg.svd(Xc, full_matrices=False)
    evr = (S**2) / (S**2).sum()
    cum = np.cumsum(evr)
    k = int(np.searchsorted(cum, keep_var) + 1)
    k = min(k, len(S))
    # 白化：Z = Xc @ Vt[:k].T @ diag(1/S[:k])
    components = Vt[:k].T
    white = Xc @ components / (S[:k] + 1e-8)
    cond_after = _condition_number(white)
    report = {
        "method": "whiten_pca",
        "keep_var": keep_var,
        "n_components": k,
        "explained_var": float(cum[k - 1]),
        "condition_before": cond_before,
        "condition_after": cond_after,
    }
    if verbose:
        print(
            f"[decorrelate] PCA白化: {Xv.shape[1]} -> {k} 成分(解释{cum[k-1]:.1%}), 条件数 {cond_before:.2e} -> {cond_after:.2e}"
        )
    return white, report


# ----------------------------------------------------------------------
# 生产接入：持久化剪枝掩码 + 无调用点改动的 apply 函数
# ----------------------------------------------------------------------
def _schema_hash(cols) -> str:
    """特征列集合的稳定指纹（与顺序无关），用于判断掩码是否仍有效。"""
    h = hashlib.sha256()
    for c in sorted(cols):
        h.update(str(c).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def active_version_cols() -> set[str]:
    """当前生效的特征版本所钉住的特征列（永不被剪枝）。

    训练期保存的特征版本决定了模型的输入契约；预测期
    ``_ensure_feature_consistency`` 对缺失列会**静默填 0**。
    因此这些列必须对去相关免疫，否则模型会拿到全 0 废特征而不报错。
    读取失败时返回空集（降级为不保护，不阻断）。
    """
    try:
        from src.core.features.feature_version_manager import (
            get_feature_version_manager,
        )

        v = get_feature_version_manager().load_feature_version()
        if v:
            return set(v.get("feature_cols") or [])
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("[decorrelate.py:L287] 静默异常已留痕: %r", e)
    return set()


def compute_decorrelate_mask(
    feature_df: pd.DataFrame, corr_thresh: float = 0.95, protect: set[str] | None = None
) -> dict:
    """在特征子矩阵上计算剪枝掩码（持久化用）。

    Args:
        feature_df: 仅含特征列的 DataFrame（不含 basic 列）
    Returns:
        {
          'schema_hash': str, 'kept': [col...], 'n_total': int,
          'report': {condition_before, condition_after, n_removed, ...}
        }
    """
    cols = list(feature_df.columns)
    kept, report = prune_correlated(feature_df, corr_thresh=corr_thresh, protect=protect)

    def _jsonable(v):
        if isinstance(v, float):
            return float(v) if np.isfinite(v) else None
        return v

    return {
        "schema_hash": _schema_hash(cols),
        "kept": kept,
        "n_total": len(cols),
        "report": {k: _jsonable(v) for k, v in report.items()},
    }


# 掩码存储 v2：按 schema_hash 多条并存。
# v1 为单条扁平结构，不同调用点（select_top=100 的 RFE 路径 与 select_top=None 的
# 特征版本路径）schema 不同会互相覆盖，导致每次都重算。v2 消除该抖动。
_MASK_STORE_VERSION = 2
_MASK_STORE_CAP = 12


def _load_mask_store() -> dict:
    try:
        if not MASK_PATH.exists():
            return {"version": _MASK_STORE_VERSION, "masks": {}}
        raw = json.loads(MASK_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("masks"), dict):
            return raw
        # v1 扁平结构 → 迁移
        if isinstance(raw, dict) and raw.get("schema_hash"):
            return {"version": _MASK_STORE_VERSION, "masks": {raw["schema_hash"]: raw}}
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("[decorrelate.py:L338] 静默异常已留痕: %r", e)
    return {"version": _MASK_STORE_VERSION, "masks": {}}


def load_decorrelate_mask(schema_hash: str | None = None) -> dict | None:
    """取指定 schema 的掩码；不传则返回最近写入的一条（兼容旧调用）。"""
    store = _load_mask_store()
    masks = store.get("masks", {})
    if schema_hash is not None:
        return masks.get(schema_hash)
    if not masks:
        return None
    return max(masks.values(), key=lambda m: m.get("updated_at", ""))


def save_decorrelate_mask(mask: dict) -> None:
    try:

        sh = mask.get("schema_hash")
        if not sh:
            return
        mask = dict(mask)
        mask["updated_at"] = now_utc8().isoformat(timespec="seconds")
        store = _load_mask_store()
        masks = store.setdefault("masks", {})
        masks[sh] = mask
        # 超量时淘汰最旧条目，防止文件无界增长
        if len(masks) > _MASK_STORE_CAP:
            for k in sorted(masks, key=lambda k: masks[k].get("updated_at", ""))[
                : len(masks) - _MASK_STORE_CAP
            ]:
                masks.pop(k, None)
        store["version"] = _MASK_STORE_VERSION
        MASK_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = MASK_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(MASK_PATH)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("[decorrelate.py:L377] 静默异常已留痕: %r", e)


def apply_decorrelate(
    df: pd.DataFrame, corr_thresh: float = 0.95, protect: set[str] | None = None
) -> tuple[pd.DataFrame, dict]:
    """对 ``extract_all_features`` 的输出应用去相关剪枝（生产接入点）。

    - 仅剪枝特征列，basic 列（期号/数码等）永不动。
    - 掩码按特征 schema 指纹持久化：schema 未变则复用，变了则重算。
    - 同一种掩码被训练与预测共用 → 特征契约一致，不会维度错位。

    Returns:
        (df_pruned, report)
    """
    feature_cols = [c for c in df.columns if c not in BASIC_COLS]
    feat_df = df[feature_cols]
    schema = _schema_hash(feature_cols)

    if protect is None:
        protect = active_version_cols()
    protect = set(protect)

    mask = load_decorrelate_mask(schema)
    # 保护集变化（换了特征版本）也必须重算，否则会沿用可能剪掉钉住列的旧掩码
    protect_sig = _schema_hash(protect & set(feature_cols)) if protect else ""
    # 【C2 确定性缓存】先查进程内 memo，再查磁盘；命中即复用（同输入同掩码）
    memo_key = (schema, protect_sig, float(corr_thresh))
    _cache_off = os.environ.get("PL5_DECORRELATE_CACHE_OFF", "0") == "1"
    source = "computed"
    mask = None
    if not _cache_off:
        mask = _MASK_MEMO.get(memo_key)
        if mask is not None:
            source = "memo"
    if mask is None:
        mask = load_decorrelate_mask(schema)
        if mask is not None:
            source = "disk"
    if (
        mask is None
        or mask.get("schema_hash") != schema
        or mask.get("protect_sig", "") != protect_sig
    ):
        mask = compute_decorrelate_mask(feat_df, corr_thresh=corr_thresh, protect=protect)
        mask["protect_sig"] = protect_sig
        save_decorrelate_mask(mask)
        source = "computed"
    if not _cache_off:
        _MASK_MEMO[memo_key] = mask

    kept = [c for c in mask.get("kept", feature_cols) if c in df.columns]
    # 终局兜底：无论掩码来自何处，受保护列一律回补，杜绝下游静默填 0
    missing_protected = [c for c in feature_cols if c in protect and c not in kept]
    if missing_protected:
        kept = kept + missing_protected
    keep_set = set(BASIC_COLS) | set(kept)
    pruned = df[[c for c in df.columns if c in keep_set]].copy()

    # 掩码落盘时非有限数值被写成 null；回传前还原为 nan，
    # 否则调用点用 f"{...:.2e}" 格式化 None 会抛 TypeError，
    # 又被外层 except 吞成"应用失败"——与本次修复的原缺陷同型。
    _mask_report = {
        k: (float("nan") if v is None and k.startswith(("condition", "redundancy")) else v)
        for k, v in (mask.get("report") or {}).items()
    }

    report = {
        "applied": True,
        "corr_thresh": corr_thresh,
        "feature_cols_before": len(feature_cols),
        "feature_cols_after": len(kept),
        "removed": len(feature_cols) - len(kept),
        "protected": len(protect & set(feature_cols)),
        "protected_restored": len(missing_protected),
        "mask_schema_hash": schema,
        "mask_report": _mask_report,
        # 【C2/C6】掩码来源(computed/disk/memo) + 是否本 schema 本进程首次应用
        # （调用点据此后缀化日志级别：首次 INFO，其余 DEBUG，消除 200+/周期 的重复行）
        "mask_source": source,
        "first_apply_for_schema": memo_key not in _LOGGED_SCHEMA_KEYS,
    }
    _LOGGED_SCHEMA_KEYS.add(memo_key)
    _write_cond_health(schema, mask, source)
    return pruned, report


def _write_cond_health(schema: str, mask: dict, source: str) -> None:
    """【C6 条件数趋势门】把 cond_before/after 追加到 health/decorrelate_cond.json。

    - 保留最近 30 条环形历史供趋势观察；非有限值写 null（保证 JSON 合法）。
    - cond_after > 1e4 时 stderr 提示一次/schema/进程 —— 仅观察，不阻断。
    - 任何失败仅 stderr 留痕，绝不影响主流程。
    """
    try:
        rep = mask.get("report") or {}

        def _finite(v):
            return v if (isinstance(v, (int, float)) and v == v) else None

        entry = {
            "updated_at": now_utc8().isoformat(timespec="seconds"),
            "schema": schema[:12],
            "condition_before": _finite(rep.get("condition_before")),
            "condition_after": _finite(rep.get("condition_after")),
            "kept": len(mask.get("kept") or []),
            "source": source,
        }
        hp = COND_HEALTH_PATH
        hp.parent.mkdir(parents=True, exist_ok=True)
        hist = []
        if hp.exists():
            try:
                hist = json.loads(hp.read_text(encoding="utf-8")).get("history") or []
            except Exception:  # 边界统一捕获异常并记录（含异常对象）
                hist = []
        hist.append(entry)
        hist = hist[-30:]
        hp.write_text(
            json.dumps(
                {"updated_at": entry["updated_at"], "history": hist},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        ca = entry.get("condition_after")
        if isinstance(ca, (int, float)) and ca > 1e4:
            sk = schema[:12]
            if sk not in _COND_WARNED:
                _COND_WARNED.add(sk)
                print(
                    f"[C6 条件数] cond_after={ca:.3e} > 1e4 (schema={sk}) "
                    f"—— 共线水平偏高，建议关注（仅提示，不阻断）",
                    file=sys.stderr,
                )
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("[decorrelate.py health] 静默异常已留痕: %r", e)


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(ROOT))
    d = pd.read_csv(ROOT / "data/processed/pl5_processed.csv")
    fe = __import__("src.core.features.engineer", fromlist=["FeatureEngineerV9"])
    eng = fe.FeatureEngineerV9()
    fx = eng.extract_all_features(d)
    kept, rep = prune_correlated(fx, verbose=True)
    print("report:", {k: (f"{v:.3e}" if isinstance(v, float) else v) for k, v in rep.items()})
