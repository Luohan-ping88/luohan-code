"""特征选择结果的持久化缓存（P1 落地项：压缩 RFE 热点，2026-12-29 eve）。

背景
----
``FeatureImportanceAnalyzer.rfe_feature_selection`` 每次对 1668+ 候选列做
``VarianceThreshold → RFE(RandomForest 30×depth8)``，单次实测 **约 140 s**
（5 位置串行，见 ``deliverables/eve_20261229/metrics/bench_rfe_before.json``）。
``FeatureEngineer.cache`` 是**进程内** LRU：日循环里 train / predict / 样本外验证
是不同进程，各自要重新付这 140 s；同一进程内只有第一次调用命中。

本模块把「(数据指纹, 位置, 目标列数, 方法, 估计器参数) → 选中列名列表」落盘，
跨进程复用，**命中时返回与重算逐字相同的列表**（纯函数依赖，无随机性外溢：
RFE 内部固定 random_state=42）。

缓存键与失效
------------
键 = md5( period/full_number 内容指纹 | 列名集指纹 | 行数 | 目标列(位置) |
          n_features | 方法 | 估计器参数 | 缓存格式版本 )

- ``period``/``full_number`` 内容指纹沿用 ``FeatureCacheManager.get_key`` 既有口径
  （``_compute_data_hash``）：上游数据是**追加式**时间序列，末行相同即前缀相同。
- 若发生**同 period 的原地订正**（历史修正），需手动失效：删
  ``data/cache/feature_selection/`` 或设 ``PL5_SELECTION_CACHE=0``。
- 命中时会校验缓存列名仍全部存在于当前候选集，否则按未命中处理（防列集漂移）。

开关
----
``PL5_SELECTION_CACHE=0`` 关闭（默认开启）；``PL5_SELECTION_CACHE_DIR`` 覆盖目录。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from src.core.features._feature_utils import _compute_data_hash
from src.core.features.config import ROOT_DIR, setup_logging

logger = setup_logging(__name__)

CACHE_DIR_ENV = "PL5_SELECTION_CACHE_DIR"
CACHE_ENABLE_ENV = "PL5_SELECTION_CACHE"
#: 缓存格式版本：选择逻辑/键结构变更时递增，旧条目自然失效
FORMAT_VERSION = 1

#: RFE 选择器实际使用的估计器参数（``feature_support.rfe_feature_selection``）。
#: 这些值参与缓存键：任何一个变了，历史选中列即不可复用。
RFE_PARAMS: dict[str, float] = {
    "n_estimators": 30,
    "max_depth": 8,
    "random_state": 42,
    "rfe_step": 20,
    "var_threshold": 0.01,
    "variance_prefilter_over": 200,
}


def _cache_root() -> Path:
    override = os.environ.get(CACHE_DIR_ENV, "").strip()
    if override:
        return Path(override)
    return ROOT_DIR / "data" / "cache" / "feature_selection"


def cache_enabled() -> bool:
    return os.environ.get(CACHE_ENABLE_ENV, "1").strip().lower() not in ("0", "false", "no", "off")


def _value_fingerprint(df: pd.DataFrame) -> str:
    """对特征**取值**做指纹（不只是期号），使特征计算逻辑/取值变化自动失效缓存。

    实测 7823×1683 float64 约 0.2 s，相对 RFE 的 ~140 s 可忽略（0.15%）。
    非数值列（如 date 字符串）不进特征矩阵，按列名+长度参与即可。
    """
    import hashlib

    h = hashlib.md5(usedforsecurity=False)
    try:
        block = df.select_dtypes(include=["number"])
        arr = np.ascontiguousarray(block.to_numpy(dtype=np.float64, copy=False))
        h.update(str(arr.shape).encode())
        h.update(arr.tobytes())
        h.update("|".join(map(str, block.columns)).encode())
    except (TypeError, ValueError) as exc:  # 极端 dtype 退化：回退到期号指纹
        logger.debug("[SEL-CACHE] 取值指纹回退: %s", exc)
        return _compute_data_hash(df, ["period", "full_number"])
    return h.hexdigest()


class SelectionCache:
    """特征选择结果（选中列名列表）的磁盘缓存。"""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else _cache_root()
        self._lock = threading.Lock()
        self._stats = {"hit": 0, "miss": 0, "put": 0, "invalidated": 0, "save_sec": 0.0}

    # ---- 键 ----
    def key_for(
        self,
        df: pd.DataFrame,
        target: str,
        n_features: int,
        method: str,
        params: dict | None = None,
    ) -> str:
        import hashlib

        cols_sig = hashlib.md5(
            "|".join(map(str, df.columns)).encode("utf-8"), usedforsecurity=False
        ).hexdigest()[:12]
        data_sig = _value_fingerprint(df)
        payload = "|".join(
            [
                f"v{FORMAT_VERSION}",
                data_sig,
                cols_sig,
                f"rows={len(df)}",
                f"cols={len(df.columns)}",
                f"target={target}",
                f"n={n_features}",
                f"method={method}",
                json.dumps(params or {}, sort_keys=True, ensure_ascii=False),
            ]
        )
        return hashlib.md5(payload.encode("utf-8"), usedforsecurity=False).hexdigest()

    # ---- 读写 ----
    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str, valid_names: set[str] | None = None) -> list[str] | None:
        if not cache_enabled():
            return None
        path = self._path(key)
        try:
            raw = path.read_text(encoding="utf-8")
            payload = json.loads(raw)
        except (OSError, ValueError):
            with self._lock:
                self._stats["miss"] += 1
            return None
        selected = payload.get("selected")
        if payload.get("format") != FORMAT_VERSION or not isinstance(selected, list):
            with self._lock:
                self._stats["miss"] += 1
            return None
        if valid_names is not None:
            missing = [c for c in selected if c not in valid_names]
            if missing:
                logger.warning(
                    "[SEL-CACHE] 键 %s 命中但 %d 个列名已不存在（如 %s），按未命中重算",
                    key[:10],
                    len(missing),
                    missing[:3],
                )
                with self._lock:
                    self._stats["invalidated"] += 1
                    self._stats["miss"] += 1
                return None
        with self._lock:
            self._stats["hit"] += 1
            self._stats["save_sec"] += float(payload.get("cost_sec") or 0.0)
        logger.info(
            "[SEL-CACHE] 命中 %s（选中 %d 列，原计算耗时 %.1fs 已省）",
            key[:10],
            len(selected),
            float(payload.get("cost_sec") or 0.0),
        )
        return list(selected)

    def put(
        self,
        key: str,
        selected: list[str],
        *,
        target: str,
        n_features: int,
        method: str,
        cost_sec: float,
    ) -> None:
        if not cache_enabled():
            return
        payload = {
            "format": FORMAT_VERSION,
            "key": key,
            "target": target,
            "n_features": n_features,
            "method": method,
            "n_selected": len(selected),
            "cost_sec": round(float(cost_sec), 3),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "selected": list(selected),
        }
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            # 原子落盘：tmp + os.replace（进程被杀不会留下半截 JSON）
            fd, tmp = tempfile.mkstemp(dir=str(self.root), prefix=".tmp_", suffix=".json")
            done = False
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
                os.replace(tmp, self._path(key))
                done = True
            finally:
                if not done:
                    Path(tmp).unlink(missing_ok=True)
            with self._lock:
                self._stats["put"] += 1
        except OSError as exc:  # 缓存写失败绝不影响选择结果
            logger.warning("[SEL-CACHE] 写入失败（忽略）: %s", exc)

    @property
    def stats(self) -> dict:
        with self._lock:
            s = dict(self._stats)
        s["hit_rate"] = s["hit"] / max(1, s["hit"] + s["miss"])
        s["root"] = str(self.root)
        s["enabled"] = cache_enabled()
        return s

    def clear(self) -> int:
        if not self.root.is_dir():
            return 0
        n = 0
        for p in self.root.glob("*.json"):
            p.unlink(missing_ok=True)
            n += 1
        logger.info("[SEL-CACHE] 已清理 %d 条缓存（%s）", n, self.root)
        return n


_SHARED: SelectionCache | None = None


def get_selection_cache() -> SelectionCache:
    global _SHARED
    if _SHARED is None:
        _SHARED = SelectionCache()
    return _SHARED
