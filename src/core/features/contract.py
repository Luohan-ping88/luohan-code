"""特征契约单一真源（2026-12-25 工程收口）。

历史问题：训练后保存的「契约列 → 推理前解析/净化/对齐」逻辑在
``src/app/auto_scheduler_v8.py`` 的 ``_get_prediction_feature_setup`` /
``_ensure_feature_consistency`` 与 ``src/app/analyze_and_send.py`` 内联块中各有一份，
契约列口径（基础列顺序、ride-along 净化、缺失 >20% 是否拒绝）任一处漂移都会导致
「训练/预测列数翻转 → 预测回退均匀」类事故。

本模块把该链路收敛为两个纯函数：

* :func:`resolve_contract_feature_cols` —— 特征版本优先、缓存配置兜底，返回净化后的契约；
* :func:`align_features_to_contract` —— 按契约列对齐 DataFrame（向量化，缺失列补 0）。

调用方只做薄封装，不再复制判定规则。默认不读写除版本/缓存配置文件以外的任何路径。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

# 标签/期号等基础列：不参与模型特征，但推理链路需保留给下游报表。
BASE_COLUMNS: tuple[str, ...] = (
    "date",
    "period",
    "full_number",
    "parse_line",
    "wan",
    "qian",
    "bai",
    "shi",
    "ge",
)
POSITION_COLUMNS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")

# 缺失列占比超过该阈值视为契约断裂（特征版本与特征工程分叉）。
DEFAULT_MISSING_RATIO_LIMIT = 0.2


class FeatureContractError(RuntimeError):
    """特征契约断裂：契约列与当前特征工程分叉，拒绝静默 0 填充。"""


@dataclass(frozen=True)
class FeatureContract:
    """解析后的特征契约。"""

    select_top: int | None = None
    feature_selection_method: str | None = "rfe"
    feature_cols: tuple[str, ...] = field(default_factory=tuple)
    use_version: bool = False
    version_id: str | None = None
    removed_ridealong: tuple[str, ...] = field(default_factory=tuple)
    source: str = "none"

    def as_setup_dict(self) -> dict:
        """兼容 ``_get_prediction_feature_setup`` 的历史返回结构。"""
        return {
            "select_top": self.select_top,
            "feature_selection_method": self.feature_selection_method,
            "feature_cols": list(self.feature_cols),
            "use_version": self.use_version,
        }

    @classmethod
    def from_setup_dict(cls, setup: Mapping | None) -> FeatureContract:
        """从历史 ``feat_setup`` 字典重建契约（推理期调用方零改动迁移用）。"""
        data = setup or {}
        return cls(
            select_top=data.get("select_top"),
            feature_selection_method=data.get("feature_selection_method", "rfe"),
            feature_cols=tuple(data.get("feature_cols") or ()),
            use_version=bool(data.get("use_version", False)),
            source="setup_dict",
        )


@dataclass(frozen=True)
class InferenceFrame:
    """推理期特征装配结果：特征表 + 模型特征列 + 生效契约。"""

    frame: object
    feature_cols: list[str]
    contract: FeatureContract


@dataclass(frozen=True)
class TrainingFrame:
    """训练/策略评估期特征装配结果：特征表 + 模型特征列。"""

    frame: object
    feature_cols: list[str]
    use_contract: bool



def _default_version_loader() -> Mapping | None:
    from src.core.features.feature_version_manager import get_feature_version_manager

    return get_feature_version_manager().load_feature_version()


def _purge_ridealong(cols: Sequence[str]) -> tuple[list[str], list[str]]:
    """懒加载净化函数，避免在模块导入阶段拉起重型特征工程依赖。"""
    from src.core.features.engineer import purge_ridealong_from_contract

    return purge_ridealong_from_contract(list(cols))


def resolve_contract_feature_cols(
    *,
    version_loader: Callable[[], Mapping | None] | None = None,
    fallback_config_loader: Callable[[], Mapping | None] | None = None,
    fallback_error_select_top: int | None = 50,
    fallback_method_default: str | None = "rfe",
    log_prefix: str = "[特征契约] ",
) -> FeatureContract:
    """解析推理时应使用的特征契约。

    优先级与历史实现保持一致：

    1. 最新特征版本存在 ``feature_cols`` → 直接使用（``select_top=None``，跳过 RFE）；
       登记内容先经 ride-along 净化，契约外列一律不入模型。
    2. 否则读取缓存配置（``fallback_config_loader``）的 ``select_top`` 走兜底模式。
    3. 兜底读取抛错 → ``fallback_error_select_top``（历史行为：50）。

    Args:
        version_loader: 版本加载器；默认 ``FeatureVersionManager.load_feature_version``。
        fallback_config_loader: 缓存配置加载器；``None`` 表示不做兜底（仅版本模式）。
        fallback_error_select_top: 兜底加载异常时的 select_top。
        fallback_method_default: 缓存配置缺 ``feature_selection_method`` 时的默认值。
        log_prefix: 日志前缀，便于定位调用方。
    """
    loader = version_loader or _default_version_loader

    try:
        latest_version = loader()
    except (OSError, ValueError, TypeError, KeyError) as exc:  # 版本文件损坏/IO 异常：降级到缓存配置
        logger.warning("%s加载特征版本失败: %s", log_prefix, exc)
        latest_version = None

    if latest_version and latest_version.get("feature_cols"):
        raw_cols = list(latest_version["feature_cols"])
        purged, removed = _purge_ridealong(raw_cols)
        version_id = latest_version.get("version_id", "unknown")
        if removed:
            logger.warning(
                "%s特征版本 %s 含 %d 个契约外 ride-along 列，已净化: %d -> %d 列",
                log_prefix,
                version_id,
                len(removed),
                len(raw_cols),
                len(purged),
            )
        method = (latest_version.get("feature_config") or {}).get(
            "feature_selection_method", "rfe"
        )
        logger.info("%s使用特征版本 %s: %d 个特征", log_prefix, version_id, len(purged))
        return FeatureContract(
            select_top=None,
            feature_selection_method=method,
            feature_cols=tuple(purged),
            use_version=True,
            version_id=version_id,
            removed_ridealong=tuple(removed),
            source="feature_version",
        )

    contract = FeatureContract(source="none")
    if fallback_config_loader is None:
        return contract

    try:
        best_config = fallback_config_loader()
    except (OSError, ValueError, TypeError, KeyError) as exc:  # 缓存配置不可读：保留历史兜底值
        logger.warning("%s加载兜底配置失败: %s", log_prefix, exc)
        return FeatureContract(
            select_top=fallback_error_select_top,
            source="fallback_error",
        )

    if best_config and best_config.get("select_top"):
        method = best_config.get("feature_selection_method", fallback_method_default)
        logger.info("%s兜底模式: select_top=%s", log_prefix, best_config["select_top"])
        return FeatureContract(
            select_top=best_config["select_top"],
            feature_selection_method=method,
            source="fallback_config",
        )
    return contract


def align_features_to_contract(
    df_features,
    expected_feature_cols: Sequence[str] | None,
    *,
    base_columns: Sequence[str] = BASE_COLUMNS,
    missing_ratio_limit: float | None = DEFAULT_MISSING_RATIO_LIMIT,
    log_prefix: str = "[特征契约] ",
):
    """按契约列对齐特征表，保证列名/顺序与训练时完全一致。

    Args:
        df_features: 特征工程输出 DataFrame。
        expected_feature_cols: 期望契约列；空/None 时原样返回。
        base_columns: 需要保留的基础列（不参与模型）。
        missing_ratio_limit: 缺失列占比超过该值时抛 :class:`FeatureContractError`；
            ``None`` 表示只告警不拒绝（analyze_and_send 历史语义）。
        log_prefix: 日志前缀。

    Returns:
        对齐后的 DataFrame（基础列 + 契约列，缺失契约列补 0.0）。
    """
    if not expected_feature_cols:
        logger.info("%s无期望特征列，返回所有特征", log_prefix)
        return df_features

    purged, removed = _purge_ridealong(list(expected_feature_cols))
    if removed:
        logger.warning(
            "%s传入期望列含 %d 个契约外 ride-along 列，对齐前已净化: %d -> %d 列",
            log_prefix,
            len(removed),
            len(expected_feature_cols),
            len(purged),
        )

    # 去重但保持顺序：契约列重复会让 reindex 直接报错。
    ordered_cols = list(dict.fromkeys(purged))
    base_present = [c for c in base_columns if c in df_features.columns]
    present = [c for c in ordered_cols if c in df_features.columns]
    missing = [c for c in ordered_cols if c not in df_features.columns]

    # 向量化一次取列（旧实现逐列插入，会触发 DataFrame 碎片化，列数越多越慢）。
    result_df = df_features.reindex(columns=base_present + ordered_cols)
    if missing:
        result_df[missing] = 0.0

    if missing:
        missing_ratio = len(missing) / len(ordered_cols)
        if missing_ratio_limit is not None and missing_ratio > missing_ratio_limit:
            raise FeatureContractError(
                f"特征契约严重不一致: 期望 {len(ordered_cols)} 列, "
                f"缺失 {len(missing)} 列 (占比 {missing_ratio:.0%} > "
                f"{missing_ratio_limit:.0%})。"
                f"特征版本与当前特征工程已分叉, 拒绝 0 填充, 需重新训练生成特征版本。"
            )
        logger.warning(
            "%s缺失 %d 个特征(占比 %.0f%%)，已用0填充 (可用: %d)",
            log_prefix,
            len(missing),
            missing_ratio * 100,
            len(present),
        )

    logger.info(
        "%s特征列对齐完成: 输出特征=%d个 (可用:%d, 填充:%d)",
        log_prefix,
        len(ordered_cols),
        len(present),
        len(missing),
    )
    return result_df


def split_feature_columns(columns: Sequence[str], *, base_columns: Sequence[str] = BASE_COLUMNS) -> list[str]:
    """从列清单中剔除基础列，返回模型特征列（保持原顺序）。"""
    base = set(base_columns)
    return [c for c in columns if c not in base]


def inference_extract_kwargs(
    contract: FeatureContract,
    *,
    enable_scaler: bool = False,
    detect_drift: bool = False,
) -> dict:
    """推理期特征抽取的**唯一调用约定**（select_top / 方法 / 契约开关）。

    历史问题：``select_top`` 在 21 个文件里各自拼装，训练/推理/评估对
    ``honor_contract``、``detect_drift``、``enable_scaler`` 的默认取法不一致，
    列顺序漂移可绕过契约单点。此处把推理期约定固化为一处，调用方只传契约。
    """
    return {
        "select_top": contract.select_top,
        "feature_selection_method": contract.feature_selection_method,
        "honor_contract": True,
        "detect_drift": detect_drift,
        "enable_scaler": enable_scaler,
    }


def prepare_inference_frame(
    df,
    engineer,
    *,
    contract: FeatureContract | None = None,
    version_loader: Callable[[], Mapping | None] | None = None,
    fallback_config_loader: Callable[[], Mapping | None] | None = None,
    fallback_error_select_top: int | None = 50,
    fallback_method_default: str | None = "rfe",
    missing_ratio_limit: float | None = None,
    error_wrapper: Callable[[str], Exception] | None = None,
    log_prefix: str = "[推理特征] ",
    extract_overrides: Mapping | None = None,
) -> InferenceFrame:
    """推理期特征装配单点：解析契约 → 特征工程 → 契约对齐 → 计算特征列。

    行为与历史调用方逐项等价（默认 ``detect_drift=False`` / ``enable_scaler=False`` /
    ``honor_contract=True``）；差异只在「调用约定集中」，不改变任何数值。

    Args:
        df: 原始历史数据。
        engineer: ``FeatureEngineer`` 实例。
        contract: 已解析契约；None 时按版本优先/缓存兜底解析。
        version_loader: 特征版本加载器（None 用默认版本管理器；测试可注入）。
        fallback_config_loader: 契约解析的缓存配置加载器（契约缺省时使用）。
        fallback_error_select_top: 兜底配置读取异常时的 select_top。
        fallback_method_default: 缓存配置缺方法时的默认值。
        missing_ratio_limit: 缺失列占比上限；None 表示只告警（analyze 历史语义）。
        error_wrapper: 契约断裂异常包装器（调用方保留既有异常类型，如 ModelError）。
        log_prefix: 日志前缀。
        extract_overrides: 覆盖 ``inference_extract_kwargs`` 个别键（如关闭漂移检测）。

    Returns:
        :class:`InferenceFrame`：对齐后的特征表、模型特征列、生效契约。
    """
    resolved = contract or resolve_contract_feature_cols(
        version_loader=version_loader,
        fallback_config_loader=fallback_config_loader,
        fallback_error_select_top=fallback_error_select_top,
        fallback_method_default=fallback_method_default,
        log_prefix=log_prefix,
    )
    kwargs = inference_extract_kwargs(resolved)
    if extract_overrides:
        kwargs.update(dict(extract_overrides))

    frame = engineer.extract_all_features(df, **kwargs)
    if resolved.use_version and resolved.feature_cols:
        try:
            frame = align_features_to_contract(
                frame,
                resolved.feature_cols,
                missing_ratio_limit=missing_ratio_limit,
                log_prefix=log_prefix,
            )
        except FeatureContractError as exc:
            if error_wrapper is not None:
                raise error_wrapper(str(exc)) from exc
            raise
    feature_cols = split_feature_columns(frame.columns)
    logger.info("%s特征工程完成: %d 个特征", log_prefix, len(feature_cols))
    return InferenceFrame(frame=frame, feature_cols=feature_cols, contract=resolved)


def training_extract_kwargs(
    *,
    select_top: int | None = None,
    feature_selection_method: str | None = "rfe",
    honor_contract: bool = True,
    detect_drift: bool = False,
    enable_scaler: bool = False,
) -> dict:
    """训练/策略评估期特征抽取的**唯一调用约定**。

    历史问题（阶段 2）：训练链在 ``tasks/training.py``、``auto_scheduler_v8``、
    ``strategy_evaluator``、``dynamic_validator`` 各自拼装 ``extract_all_features``
    的关键字参数，``honor_contract`` / ``detect_drift`` / ``enable_scaler`` 的取法
    不一致，列顺序漂移可绕开契约单点。此处与 :func:`inference_extract_kwargs`
    对称，把训练侧约定固化为一处；参数逐项与迁移前调用一致，不改数值。
    """
    return {
        "select_top": select_top,
        "feature_selection_method": feature_selection_method,
        "honor_contract": honor_contract,
        "detect_drift": detect_drift,
        "enable_scaler": enable_scaler,
    }


def prepare_training_frame(
    df,
    engineer,
    *,
    select_top: int | None = None,
    feature_selection_method: str | None = "rfe",
    honor_contract: bool = True,
    detect_drift: bool = False,
    enable_scaler: bool = False,
    use_contract: bool = False,
    aligner: Callable[[object], object] | None = None,
    feature_cols_resolver: Callable[[object], list[str]] | None = None,
    base_columns: Sequence[str] = BASE_COLUMNS,
    log_prefix: str = "[训练特征] ",
) -> TrainingFrame:
    """训练/策略评估期特征装配单点：特征工程 →（可选）契约对齐 → 计算特征列。

    行为与迁移前的各处直调逐项等价：抽取参数由 :func:`training_extract_kwargs`
    给出；``aligner`` 用于契约模式下调用方既有的「按模型 feature_cols 对齐」；
    ``feature_cols_resolver`` 用于契约模式下直接采用模型登记的列清单。

    Args:
        df: 原始历史数据。
        engineer: ``FeatureEngineer`` 实例。
        select_top: 传给特征工程的 select_top；契约模式传 None（全量后对齐）。
        feature_selection_method: 特征选择方法。
        honor_contract: 是否遵守契约（训练链历史为 True）。
        detect_drift: 是否检测漂移（训练链历史为 False）。
        enable_scaler: 是否启用缩放（训练链历史为 False）。
        use_contract: 迁移前的「契约模式」判定结果，仅用于结果标记与日志。
        aligner: 契约对齐回调（如 ``StrategyEvaluator._align_features_to_model``）。
        feature_cols_resolver: 契约模式下取特征列的回调；None 时按列排除基础列。
        base_columns: 非特征基础列。
        log_prefix: 日志前缀。

    Returns:
        :class:`TrainingFrame`：特征表、模型特征列、契约模式标记。
    """
    kwargs = training_extract_kwargs(
        select_top=select_top,
        feature_selection_method=feature_selection_method,
        honor_contract=honor_contract,
        detect_drift=detect_drift,
        enable_scaler=enable_scaler,
    )
    frame = engineer.extract_all_features(df, **kwargs)
    if use_contract and aligner is not None:
        frame = aligner(frame)
    if feature_cols_resolver is not None and use_contract:
        feature_cols = list(feature_cols_resolver(frame))
    else:
        feature_cols = split_feature_columns(frame.columns, base_columns=base_columns)
    logger.info(
        "%s特征工程完成: %d 行 × %d 特征列 (契约模式=%s, select_top=%s, method=%s)",
        log_prefix,
        len(frame),
        len(feature_cols),
        use_contract,
        select_top,
        feature_selection_method,
    )
    return TrainingFrame(frame=frame, feature_cols=feature_cols, use_contract=use_contract)




def load_cached_feature_config(config_dirs: Sequence) -> dict | None:
    """按目录顺序读取 ``best_feature_config.json``（兼容旧字段结构）。

    仅做文件读取与字段归一，不做契约判定；供 analyze_and_send 等调用方作为
    ``fallback_config_loader`` 注入。
    """
    import json
    from pathlib import Path

    for config_dir in config_dirs:
        config_path = Path(config_dir) / "best_feature_config.json"
        if not config_path.exists():
            continue
        try:
            cfg_data = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("读取 %s 失败: %s", config_path, exc)
            continue
        if "best_config" in cfg_data:
            cfg = cfg_data["best_config"]
            return {
                "select_top": cfg.get("select_top"),
                "feature_selection_method": cfg.get("feature_selection_method"),
            }
        return {
            "select_top": cfg_data.get("select_top"),
            "feature_selection_method": cfg_data.get("feature_selection_method"),
        }
    return None
