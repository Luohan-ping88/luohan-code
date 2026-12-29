"""训练帧的唯一真源：特征选择口径与契约净化（2026-12-29 落地项 P0-1/P0-2）。

背景
----
修复前存在两套口径：
  * ``main.py cmd_train/cmd_predict``：``extract_all_features(..., select_top=None)``，
    再自行按「全部非标签列」取列 —— 会漏掉 ``date``（字符串）导致 sklearn 报
    ``could not convert string to float``，且产出 1669+ 列而非契约列数；
  * ``src/app/tasks/training.py run_train``：``select_top=best_config + RFE + honor_contract``。

本模块把「标签定义 → 特征提取 → 契约净化 → 契约缺失策略」收敛为单一实现，两条入口共用。

P0-2 策略
---------
契约快照（``models/feature_versions/latest.json``）缺失时，``select_top`` 非空的训练请求
**默认 fail-loud**（抛 :class:`ContractMissingError`），避免「守卫期望值为 0 而静默放行
1669 列模型」。确需在无契约环境中训练（云端演练/离线复现）时，显式传
``allow_no_contract=True`` 或设 ``PL5_ALLOW_NO_CONTRACT=1``，并在返回的 ``meta`` 中留痕。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from src.core.utils.errors import ConfigError
from src.core.utils.logger import setup_logging

logger = setup_logging(__name__)

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
#: 永不进入特征矩阵的列（含字符串列 ``date``：修复前被当作特征导致训练崩溃）
NON_FEATURE_COLUMNS: frozenset[str] = frozenset(
    {"period", "date", "full_number", "parse_line", *POSITIONS}
)

ALLOW_NO_CONTRACT_ENV = "PL5_ALLOW_NO_CONTRACT"


class ContractMissingError(ConfigError):
    """契约快照缺失，但调用方要求按契约口径训练。"""


@dataclass
class TrainingFrameMeta:
    select_top: int | None
    feature_selection_method: str
    honor_contract: bool
    contract_used: bool
    contract_feature_count: int
    fallback_used: bool
    ridealong_dropped: list[str] = field(default_factory=list)
    filled_missing_contract_cols: list[str] = field(default_factory=list)
    allow_no_contract: bool = False

    def to_dict(self) -> dict:
        return {
            "select_top": self.select_top,
            "feature_selection_method": self.feature_selection_method,
            "honor_contract": self.honor_contract,
            "contract_used": self.contract_used,
            "contract_feature_count": self.contract_feature_count,
            "fallback_used": self.fallback_used,
            "ridealong_dropped": list(self.ridealong_dropped),
            "filled_missing_contract_cols": list(self.filled_missing_contract_cols),
            "allow_no_contract": self.allow_no_contract,
        }


def allow_no_contract_flag(explicit: bool | None = None) -> bool:
    """契约缺失时的放行开关：显式参数优先，其次读环境变量。"""
    if explicit is not None:
        return bool(explicit)
    return os.environ.get(ALLOW_NO_CONTRACT_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def feature_labels() -> list[str]:
    """永不作为特征的列（含 date/parse_line）。"""
    return sorted(NON_FEATURE_COLUMNS)


def load_contract_snapshot() -> dict:
    from src.core.features.feature_version_manager import get_feature_version_manager

    return get_feature_version_manager().load_feature_version() or {}


def resolve_contract_feature_cols(
    df_features,
    positions: list[str] | tuple[str, ...] = POSITIONS,
    *,
    allow_no_contract: bool | None = None,
) -> tuple[list[str], TrainingFrameMeta]:
    """按契约快照解析特征列；无快照时按策略回退或 fail-loud。"""
    from src.core.features.engineer import purge_ridealong_from_contract

    latest = load_contract_snapshot()
    contract = list(latest.get("feature_cols") or [])
    labels = {"period", "date", "full_number", "parse_line", *positions}
    meta = TrainingFrameMeta(
        select_top=None,
        feature_selection_method="",
        honor_contract=True,
        contract_used=bool(contract),
        contract_feature_count=len(contract),
        fallback_used=not bool(contract),
        allow_no_contract=allow_no_contract_flag(allow_no_contract),
    )

    if contract:
        missing = [c for c in contract if c not in df_features.columns]
        for col in missing:
            df_features[col] = 0.0
        dropped = [c for c in df_features.columns if c not in contract and c not in labels]
        if missing:
            logger.warning("[CONTRACT] 补齐缺失契约列 %d 个（置 0）", len(missing))
        if dropped:
            logger.warning("[CONTRACT] 丢弃契约外列 %d 个: %s", len(dropped), dropped[:10])
        meta.filled_missing_contract_cols = missing
        return contract, meta

    if not meta.allow_no_contract:
        raise ContractMissingError(
            "契约快照缺失（models/feature_versions/latest.json 无 feature_cols），"
            "拒绝以「全部非标签列」口径训练/预测。若确需在该环境继续，请显式传 "
            f"allow_no_contract=True 或设置 {ALLOW_NO_CONTRACT_ENV}=1（会在 meta 中留痕）。"
        )

    cols = [c for c in df_features.columns if c not in labels]
    cols, ridealong = purge_ridealong_from_contract(cols)
    logger.warning(
        "[CONTRACT] 无契约快照且已显式放行：回退到非标签列 + 剔除 %d 个 ride-along 列，"
        "共 %d 列（模型与生产契约不可互换）",
        len(ridealong),
        len(cols),
    )
    meta.ridealong_dropped = ridealong
    return cols, meta


def build_training_frame(
    df,
    *,
    engineer=None,
    select_top: int | None = None,
    feature_selection_method: str = "rfe",
    honor_contract: bool = True,
    allow_no_contract: bool | None = None,
    positions: list[str] | tuple[str, ...] = POSITIONS,
):
    """提取特征并返回 ``(df_features, feature_cols, meta)``。

    ``select_top`` 为 ``None`` 时按生产默认（``models/best_feature_config.json``）取值，
    保证 ``main.py`` 与 ``task_train`` 共用同一口径（P0-1）。
    """
    from src.core.features.engineer import FeatureEngineer

    if select_top is None:
        select_top = best_select_top()

    # 契约缺失时先失败，避免白跑一次分钟级特征工程（P0-2：fail-fast）
    if not load_contract_snapshot().get("feature_cols") and not allow_no_contract_flag(
        allow_no_contract
    ):
        raise ContractMissingError(
            "契约快照缺失（models/feature_versions/latest.json 无 feature_cols）："
            "训练/预测在取出特征前即失败，避免产出与生产契约不可互换的模型。"
            f"确需继续请传 allow_no_contract=True 或设置 {ALLOW_NO_CONTRACT_ENV}=1。"
        )

    eng = engineer or FeatureEngineer()
    df_features = eng.extract_all_features(
        df,
        select_top=select_top,
        feature_selection_method=feature_selection_method,
        honor_contract=honor_contract,
    )
    cols, meta = resolve_contract_feature_cols(
        df_features, positions, allow_no_contract=allow_no_contract
    )
    meta.select_top = select_top
    meta.feature_selection_method = feature_selection_method
    meta.honor_contract = honor_contract
    return df_features, cols, meta


def best_select_top(default: int = 171) -> int:
    """读取生产特征选择配置（缺失时用 171，与 R8 契约一致）。"""
    import json

    from src.core.config import MODELS_DIR

    path = MODELS_DIR / "best_feature_config.json"
    try:
        cfg = json.loads(path.read_text(encoding="utf-8")).get("best_config", {})
        return int(cfg.get("select_top", default))
    except (OSError, ValueError, TypeError):
        return default
