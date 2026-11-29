#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""PL5 数据处理自动化管道（通用版）。

功能概览
--------
1. 多源读取：CSV / JSON / Excel(xlsx) / SQLite；
2. 清洗管道：去重、缺失值处理、类型转换、异常值检测（IQR / Z-Score / MAD）；
3. 转换聚合：分组统计、透视表、时间序列重采样；
4. HTML 质量报告：统计摘要、缺失热力、分布直方图、分类 Top-N、内联 SVG 图表；
5. 命令行：argparse 子命令（run / profile / init-config）；
6. 日志与错误：分级日志（文件 + 控制台轮转）、分层异常类型；
7. 配置模型：dataclasses 定义、JSON 可序列化、CLI 可覆盖。

依赖：Python 标准库 + pandas + openpyxl（仅读取/写出 Excel 时需要）。

典型用法
--------
    python data_pipeline.py init-config --out pipeline.json
    python data_pipeline.py run --config pipeline.json
    python data_pipeline.py run --source data/raw.csv --out out/
    python data_pipeline.py profile --source data/raw.xlsx

作者：工程保障团队  |  版本：1.0.0  |  许可：内部使用
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import logging.handlers
import math
import sqlite3
import sys
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import pandas as pd

__version__ = "1.0.0"

LOGGER_NAME = "pl5.pipeline"


# ============================================================================
# 一、异常体系（分层：配置 / 数据源 / 清洗 / 转换 / 报告）
# ============================================================================
class PipelineError(Exception):
    """管道异常基类：所有可预期错误都应继承本类，便于 CLI 统一收口。"""

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def __str__(self) -> str:  # pragma: no cover - 仅日志展示用
        return f"{self.message}｜{self.detail}" if self.detail else self.message


class ConfigError(PipelineError):
    """配置缺字段、类型不符、路径不存在等。"""


class SourceError(PipelineError):
    """数据源读取失败（文件缺失、编码错误、SQL 异常、表不存在）。"""


class CleaningError(PipelineError):
    """清洗步骤失败（列不存在、策略不支持）。"""


class TransformError(PipelineError):
    """聚合 / 透视 / 重采样失败。"""


# ============================================================================
# 二、配置模型（dataclasses）
# ============================================================================
@dataclass
class SourceSpec:
    """数据源定义。

    Attributes:
        kind: 源类型，支持 ``csv`` / ``json`` / ``excel`` / ``sqlite``。
        path: 源文件绝对或相对路径。
        table: Excel 的 sheet 名，或 SQLite 的表名（二选一，``query`` 优先）。
        query: SQLite 自定义查询语句，给定时忽略 ``table``。
        options: 透传给 pandas 的额外参数（如 ``encoding`` / ``sep``）。
    """

    kind: str
    path: str
    table: str | None = None
    query: str | None = None
    options: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        """校验必填项与文件存在性，失败即抛 :class:`ConfigError`。"""
        if self.kind not in READERS:
            raise ConfigError(
                f"不支持的数据源类型：{self.kind}",
                detail=f"可选值={sorted(READERS)}",
            )
        if not self.path:
            raise ConfigError("数据源缺少 path")
        if self.kind != "sqlite" and not Path(self.path).exists():
            raise ConfigError(f"数据源文件不存在：{self.path}")
        if self.kind == "sqlite" and not (self.table or self.query):
            raise ConfigError("sqlite 源必须提供 table 或 query")


@dataclass
class CleaningSpec:
    """清洗策略。

    Attributes:
        drop_duplicates: 是否按 ``dedupe_subset`` 去重。
        dedupe_subset: 去重依据列；为空表示整行去重。
        keep: 保留策略，``first`` / ``last`` / ``False``（删除全部重复）。
        missing_strategy: ``keep`` 保留、``drop`` 删行、``fill`` 填充。
        fill_numeric: 数值列填充方式，``mean`` / ``median`` / ``mode`` / ``constant``。
        fill_categorical: 类别列填充方式，``mode`` / ``constant`` / ``unknown``。
        fill_constant: ``constant`` 策略使用的常量。
        type_map: 显式类型转换，如 ``{"amount": "float", "stat_date": "datetime"}``。
        outlier_method: ``iqr`` / ``zscore`` / ``mad`` / ``none``。
        outlier_threshold: IQR 用倍数（默认 1.5），Z-Score 用标准差倍数（默认 3.0）。
        outlier_action: ``flag`` 仅标记、``clip`` 截断、``remove`` 删行。
    """

    drop_duplicates: bool = True
    dedupe_subset: list[str] | None = None
    keep: str | bool = "first"
    missing_strategy: str = "fill"
    fill_numeric: str = "median"
    fill_categorical: str = "mode"
    fill_constant: Any = None
    type_map: dict[str, str] = field(default_factory=dict)
    outlier_method: str = "iqr"
    outlier_threshold: float = 1.5
    outlier_action: str = "flag"


@dataclass
class AggregationSpec:
    """转换与聚合定义。

    Attributes:
        group_by: 分组列；为空则跳过分组统计。
        metrics: ``{输出列名: (源列, 聚合函数)}`` 或 ``{输出列名: 源列}``（默认 sum）。
        pivot: 透视表定义 ``{"index": [...], "columns": [...], "values": [...], "aggfunc": "sum"}``。
        resample: 重采样定义 ``{"time_col": "dt", "freq": "D", "agg": {"amount": "sum"}}``。
    """

    group_by: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    pivot: dict[str, Any] | None = None
    resample: dict[str, Any] | None = None


@dataclass
class ReportSpec:
    """HTML 报告配置。

    Attributes:
        title: 报告标题。
        output: 报告文件名（相对 ``out_dir``）。
        top_n: 分类分布图展示的前 N 项。
        max_numeric_charts: 最多为多少个数值列生成直方图。
        embed_rows: 聚合结果表最多展示的行数。
    """

    title: str = "数据质量报告"
    output: str = "data_quality_report.html"
    top_n: int = 12
    max_numeric_charts: int = 6
    embed_rows: int = 60


@dataclass
class PipelineConfig:
    """管道总配置：唯一入口对象，支持 JSON 往返。"""

    source: SourceSpec
    cleaning: CleaningSpec = field(default_factory=CleaningSpec)
    aggregation: AggregationSpec | None = None
    report: ReportSpec = field(default_factory=ReportSpec)
    out_dir: str = "."

    # ---- 序列化 -----------------------------------------------------------
    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PipelineConfig":
        """从字典构建配置，字段缺失时使用默认值。"""
        try:
            source = SourceSpec(**dict(data["source"]))
        except KeyError as exc:
            raise ConfigError("配置缺少 source 段", detail=str(exc)) from exc
        except TypeError as exc:
            raise ConfigError("source 段字段不合法", detail=str(exc)) from exc

        agg_raw = data.get("aggregation")
        return cls(
            source=source,
            cleaning=CleaningSpec(**dict(data.get("cleaning") or {})),
            aggregation=AggregationSpec(**dict(agg_raw)) if agg_raw else None,
            report=ReportSpec(**dict(data.get("report") or {})),
            out_dir=str(data.get("out_dir") or "."),
        )

    @classmethod
    def from_json(cls, path: str | Path) -> "PipelineConfig":
        """从 JSON 文件加载配置。"""
        p = Path(path)
        if not p.exists():
            raise ConfigError(f"配置文件不存在：{p}")
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"配置文件不是合法 JSON：{p}", detail=str(exc)) from exc
        return cls.from_dict(payload)

    def to_dict(self) -> dict[str, Any]:
        """导出为可 JSON 序列化的字典。"""
        return asdict(self)

    def validate(self) -> None:
        """整体校验，失败即抛 :class:`ConfigError`。"""
        self.source.validate()
        if self.cleaning.missing_strategy not in {"keep", "drop", "fill"}:
            raise ConfigError(f"missing_strategy 不支持：{self.cleaning.missing_strategy}")
        if self.cleaning.outlier_method not in {"iqr", "zscore", "mad", "none"}:
            raise ConfigError(f"outlier_method 不支持：{self.cleaning.outlier_method}")
        if self.cleaning.outlier_action not in {"flag", "clip", "remove"}:
            raise ConfigError(f"outlier_action 不支持：{self.cleaning.outlier_action}")


def default_config(source_path: str, out_dir: str = ".") -> PipelineConfig:
    """给单个文件生成一份"开箱即用"的默认配置（按扩展名推断源类型）。"""
    suffix = Path(source_path).suffix.lower()
    kind = {
        ".csv": "csv",
        ".tsv": "csv",
        ".json": "json",
        ".jsonl": "json",
        ".xlsx": "excel",
        ".xls": "excel",
        ".db": "sqlite",
        ".sqlite": "sqlite",
        ".sqlite3": "sqlite",
    }.get(suffix)
    if kind is None:
        raise ConfigError(f"无法从扩展名推断数据源类型：{source_path}")
    options: dict[str, Any] = {}
    if suffix == ".tsv":
        options["sep"] = "\t"
    return PipelineConfig(
        source=SourceSpec(kind=kind, path=source_path, options=options),
        out_dir=out_dir,
    )


# ============================================================================
# 三、数据源读取
# ============================================================================
def _read_csv(spec: SourceSpec) -> pd.DataFrame:
    """读取 CSV / TSV，自动尝试 utf-8 与 gbk。"""
    opts = {"low_memory": False, **spec.options}
    try:
        return pd.read_csv(spec.path, encoding=opts.pop("encoding", "utf-8"), **opts)
    except UnicodeDecodeError:
        LOGGER.warning("CSV 以 utf-8 解码失败，回退 gbk：%s", spec.path)
        return pd.read_csv(spec.path, encoding="gbk", **opts)


def _read_json(spec: SourceSpec) -> pd.DataFrame:
    """读取 JSON：数组 / 对象（取第一个数组值）/ JSON Lines。"""
    text = Path(spec.path).read_text(encoding=spec.options.get("encoding", "utf-8"))
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        LOGGER.info("JSON 整体解析失败，按 JSON Lines 重试：%s", spec.path)
        return pd.read_json(spec.path, lines=True, **spec.options)

    if isinstance(payload, list):
        return pd.json_normalize(payload)
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, list):
                return pd.json_normalize(value)
        return pd.json_normalize([payload])
    raise SourceError(f"JSON 顶层结构不支持：{type(payload).__name__}")


def _read_excel(spec: SourceSpec) -> pd.DataFrame:
    """读取 Excel 指定 sheet（默认首个）。"""
    try:
        import openpyxl  # noqa: F401  仅用于显式报错提示
    except ImportError as exc:  # pragma: no cover
        raise SourceError("读取 Excel 需要 openpyxl，请先安装：pip install openpyxl") from exc
    sheet = spec.table if spec.table is not None else 0
    return pd.read_excel(spec.path, sheet_name=sheet, engine="openpyxl", **spec.options)


def _read_sqlite(spec: SourceSpec) -> pd.DataFrame:
    """读取 SQLite：优先自定义 SQL，其次整表。"""
    if not Path(spec.path).exists():
        raise SourceError(f"SQLite 文件不存在：{spec.path}")
    sql = spec.query or f'SELECT * FROM "{spec.table}"'
    try:
        with sqlite3.connect(spec.path) as conn:
            return pd.read_sql_query(sql, conn)
    except (sqlite3.Error, pd.errors.DatabaseError) as exc:
        raise SourceError("SQLite 查询失败", detail=f"{sql} -> {exc}") from exc


READERS: dict[str, Callable[[SourceSpec], pd.DataFrame]] = {
    "csv": _read_csv,
    "json": _read_json,
    "excel": _read_excel,
    "sqlite": _read_sqlite,
}


def read_source(spec: SourceSpec) -> pd.DataFrame:
    """按 ``spec.kind`` 分派读取，统一包装异常。"""
    reader = READERS.get(spec.kind)
    if reader is None:
        raise SourceError(f"未注册的读取器：{spec.kind}")
    started = time.perf_counter()
    try:
        df = reader(spec)
    except PipelineError:
        raise
    except FileNotFoundError as exc:
        raise SourceError(f"文件不存在：{spec.path}") from exc
    except Exception as exc:  # 读取阶段的兜底，保留原始上下文
        raise SourceError(
            f"读取 {spec.kind} 失败：{spec.path}", detail=f"{type(exc).__name__}: {exc}"
        ) from exc
    LOGGER.info(
        "读取完成 kind=%s rows=%d cols=%d 用时=%.2fs",
        spec.kind, len(df), df.shape[1], time.perf_counter() - started,
    )
    return df


# ============================================================================
# 四、清洗管道
# ============================================================================
def _ensure_columns(df: pd.DataFrame, columns: Iterable[str], step: str) -> None:
    """校验列存在，缺失时抛 :class:`CleaningError`。"""
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise CleaningError(f"{step} 引用了不存在的列", detail=f"缺失={missing}")


def drop_duplicates(df: pd.DataFrame, spec: CleaningSpec) -> tuple[pd.DataFrame, int]:
    """去重，返回 ``(新表, 删除行数)``。"""
    if not spec.drop_duplicates:
        return df, 0
    if spec.dedupe_subset:
        _ensure_columns(df, spec.dedupe_subset, "去重")
    keep: Any = spec.keep
    if isinstance(keep, str) and keep.lower() in {"false", "none", ""}:
        keep = False
    before = len(df)
    out = df.drop_duplicates(subset=spec.dedupe_subset, keep=keep).reset_index(drop=True)
    return out, before - len(out)


def convert_types(df: pd.DataFrame, spec: CleaningSpec) -> tuple[pd.DataFrame, dict[str, str]]:
    """按 ``type_map`` 做显式类型转换，返回 ``(新表, 转换摘要)``。"""
    if not spec.type_map:
        return df, {}
    _ensure_columns(df, spec.type_map, "类型转换")
    out = df.copy()
    summary: dict[str, str] = {}
    for col, target in spec.type_map.items():
        target = str(target).lower()
        try:
            if target in {"int", "int64", "integer"}:
                out[col] = pd.to_numeric(out[col], errors="coerce").round().astype("Int64")
            elif target in {"float", "double", "number"}:
                out[col] = pd.to_numeric(out[col], errors="coerce")
            elif target in {"datetime", "date", "timestamp"}:
                out[col] = pd.to_datetime(out[col], errors="coerce")
            elif target in {"str", "string", "text"}:
                out[col] = out[col].astype("string")
            elif target in {"category", "cat"}:
                out[col] = out[col].astype("category")
            elif target in {"bool", "boolean"}:
                out[col] = out[col].astype("boolean")
            else:
                raise CleaningError(f"不支持的目标类型：{target}", detail=f"列={col}")
        except (ValueError, TypeError) as exc:
            raise CleaningError(f"列 {col} 转换为 {target} 失败", detail=str(exc)) from exc
        summary[col] = target
    return out, summary


def handle_missing(df: pd.DataFrame, spec: CleaningSpec) -> tuple[pd.DataFrame, dict[str, Any]]:
    """缺失值处理，返回 ``(新表, 统计)``。"""
    missing_before = {c: int(n) for c, n in df.isna().sum().items() if n > 0}
    stats: dict[str, Any] = {"strategy": spec.missing_strategy, "before": missing_before}
    if spec.missing_strategy == "keep":
        stats["after"] = missing_before
        return df, stats

    out = df.copy()
    if spec.missing_strategy == "drop":
        out = out.dropna().reset_index(drop=True)
        stats["dropped_rows"] = len(df) - len(out)
    else:  # fill
        numeric_cols = out.select_dtypes(include="number").columns
        other_cols = [c for c in out.columns if c not in numeric_cols]
        for col in numeric_cols:
            if out[col].isna().any():
                out[col] = _fill_numeric(out[col], spec)
        for col in other_cols:
            if out[col].isna().any():
                out[col] = _fill_categorical(out[col], spec)
    stats["after"] = {c: int(n) for c, n in out.isna().sum().items() if n > 0}
    return out, stats


def _fill_numeric(series: pd.Series, spec: CleaningSpec) -> pd.Series:
    """数值列填充：mean / median / mode / constant。"""
    if spec.fill_numeric == "constant":
        return series.fillna(spec.fill_constant)
    if spec.fill_numeric == "mean":
        return series.fillna(series.mean())
    if spec.fill_numeric == "mode":
        mode = series.mode(dropna=True)
        return series.fillna(mode.iloc[0] if not mode.empty else 0)
    return series.fillna(series.median())  # 默认 median，抗异常值


def _fill_categorical(series: pd.Series, spec: CleaningSpec) -> pd.Series:
    """类别列填充：mode / constant / unknown。"""
    if spec.fill_categorical == "constant":
        return series.fillna(spec.fill_constant)
    if spec.fill_categorical == "unknown":
        return series.fillna("未知")
    mode = series.mode(dropna=True)
    if mode.empty:
        return series.fillna("未知")
    filled = series.fillna(mode.iloc[0])
    if isinstance(filled.dtype, pd.CategoricalDtype):
        filled = filled.cat.add_categories(["未知"]) if "未知" not in filled.cat.categories else filled
    return filled


def _outlier_bounds(series: pd.Series, method: str, threshold: float) -> tuple[float, float]:
    """计算异常值上下界（不含 NaN）。"""
    s = series.dropna()
    if s.empty:
        return (math.nan, math.nan)
    if method == "iqr":
        q1, q3 = s.quantile(0.25), s.quantile(0.75)
        iqr = q3 - q1
        return (q1 - threshold * iqr, q3 + threshold * iqr)
    if method == "zscore":
        mean, std = s.mean(), s.std(ddof=0)
        return (mean - threshold * std, mean + threshold * std)
    if method == "mad":
        median = s.median()
        mad = (s - median).abs().median()
        scale = mad * 1.4826 if mad else 0.0
        return (median - threshold * scale, median + threshold * scale)
    raise CleaningError(f"未知异常值方法：{method}")


def detect_outliers(df: pd.DataFrame, spec: CleaningSpec) -> tuple[pd.DataFrame, dict[str, Any]]:
    """异常值检测与处置，返回 ``(新表, 统计)``。"""
    stats: dict[str, Any] = {"method": spec.outlier_method, "action": spec.outlier_action, "columns": {}}
    if spec.outlier_method == "none":
        return df, stats

    out = df.copy()
    mask_total = pd.Series(False, index=out.index)
    for col in out.select_dtypes(include="number").columns:
        series = out[col]
        low, high = _outlier_bounds(series, spec.outlier_method, spec.outlier_threshold)
        if math.isnan(low) or math.isnan(high):
            continue
        mask = (series < low) | (series > high)
        count = int(mask.sum())
        if count == 0:
            continue
        stats["columns"][col] = {"count": count, "low": round(float(low), 6), "high": round(float(high), 6)}
        if spec.outlier_action == "flag":
            out[f"__outlier_{col}"] = mask.astype(bool)
        elif spec.outlier_action == "clip":
            out[col] = series.clip(lower=low, upper=high)
        else:  # remove
            mask_total |= mask
    if spec.outlier_action == "remove" and mask_total.any():
        removed = int(mask_total.sum())
        out = out.loc[~mask_total].reset_index(drop=True)
        stats["removed_rows"] = removed
    stats["total_flagged"] = int(sum(v["count"] for v in stats["columns"].values()))
    return out, stats


def clean(df: pd.DataFrame, spec: CleaningSpec) -> tuple[pd.DataFrame, dict[str, Any]]:
    """串联清洗步骤并汇总统计（报告数据来源）。"""
    original_rows = len(df)
    report: dict[str, Any] = {"original_rows": original_rows, "original_cols": int(df.shape[1])}

    df, summary = convert_types(df, spec)
    report["type_conversion"] = summary

    df, dup_removed = drop_duplicates(df, spec)
    report["duplicates_removed"] = dup_removed

    df, missing_stats = handle_missing(df, spec)
    report["missing"] = missing_stats

    df, outlier_stats = detect_outliers(df, spec)
    report["outliers"] = outlier_stats

    report["final_rows"] = len(df)
    report["final_cols"] = int(df.shape[1])
    LOGGER.info(
        "清洗完成 %d->%d 行，去重 %d，异常标记 %d",
        original_rows, len(df), dup_removed, outlier_stats.get("total_flagged", 0),
    )
    return df, report


# ============================================================================
# 五、转换与聚合
# ============================================================================
AGG_FUNCS = {"sum", "mean", "median", "min", "max", "count", "std", "nunique"}


def _normalize_metrics(metrics: Mapping[str, Any],
                       columns: Iterable[str] | None = None) -> dict[str, tuple[str, str]]:
    """把三种简写统一成 ``{输出名: (源列, 聚合函数)}``。

    支持：
    1. ``{"销售额": ("amount", "sum")}`` —— 显式二元组；
    2. ``{"amount": "sum"}`` —— 源列 → 聚合函数（值为已知函数名且列存在）；
    3. ``{"销售额": "amount"}`` —— 输出名 → 源列（默认 sum）。
    """
    known = set(columns) if columns is not None else None
    normalized: dict[str, tuple[str, str]] = {}
    for alias, value in metrics.items():
        if isinstance(value, (list, tuple)) and len(value) == 2:
            normalized[alias] = (str(value[0]), str(value[1]))
        elif isinstance(value, str) and value.lower() in AGG_FUNCS and (
            known is None or alias in known
        ):
            normalized[alias] = (alias, value.lower())
        else:
            normalized[alias] = (str(value), "sum")
    return normalized


def group_aggregate(df: pd.DataFrame, spec: AggregationSpec) -> pd.DataFrame | None:
    """分组统计：``group_by`` + 多指标聚合。"""
    if not spec.group_by or not spec.metrics:
        return None
    _ensure_columns(df, spec.group_by, "分组统计")
    metrics = _normalize_metrics(spec.metrics, df.columns)
    _ensure_columns(df, [src for src, _ in metrics.values()], "分组统计")
    named: dict[str, Any] = {}
    for alias, (src, func) in metrics.items():
        if func not in {"sum", "mean", "median", "min", "max", "count", "std", "nunique"}:
            raise TransformError(f"不支持的聚合函数：{func}", detail=f"指标={alias}")
        named[alias] = pd.NamedAgg(column=src, aggfunc=func)
    try:
        out = df.groupby(spec.group_by, dropna=False, observed=True).agg(**named).reset_index()
    except Exception as exc:
        raise TransformError("分组聚合失败", detail=f"{type(exc).__name__}: {exc}") from exc
    LOGGER.info("分组统计完成 rows=%d groups=%d", len(out), len(out))
    return out


def pivot_table(df: pd.DataFrame, spec: AggregationSpec) -> pd.DataFrame | None:
    """透视表：index × columns，值为多指标聚合。"""
    if not spec.pivot:
        return None
    cfg = spec.pivot
    index = cfg.get("index") or []
    columns = cfg.get("columns") or []
    values = cfg.get("values") or []
    aggfunc = cfg.get("aggfunc", "sum")
    _ensure_columns(df, list(index) + list(columns) + list(values), "透视表")
    try:
        out = pd.pivot_table(
            df, index=index, columns=columns, values=values,
            aggfunc=aggfunc, fill_value=0, margins=bool(cfg.get("margins", True)),
            margins_name=cfg.get("margins_name", "合计"), observed=True,
        )
        out = out.reset_index()
    except Exception as exc:
        raise TransformError("透视表构建失败", detail=f"{type(exc).__name__}: {exc}") from exc
    LOGGER.info("透视表完成 shape=%s", out.shape)
    return out


def resample_series(df: pd.DataFrame, spec: AggregationSpec) -> pd.DataFrame | None:
    """时间序列重采样：把 ``time_col`` 设为索引后按 ``freq`` 聚合。"""
    if not spec.resample:
        return None
    cfg = spec.resample
    time_col = cfg.get("time_col")
    freq = cfg.get("freq", "D")
    agg = cfg.get("agg") or {}
    if not time_col:
        raise TransformError("resample 缺少 time_col")
    _ensure_columns(df, [time_col], "重采样")
    metrics = _normalize_metrics(agg, df.columns)
    _ensure_columns(df, [src for src, _ in metrics.values()], "重采样")

    work = df.copy()
    work[time_col] = pd.to_datetime(work[time_col], errors="coerce")
    work = work.dropna(subset=[time_col]).set_index(time_col)
    named = {alias: pd.NamedAgg(column=src, aggfunc=func) for alias, (src, func) in metrics.items()}
    try:
        out = work.resample(freq).agg(**named).reset_index()
    except Exception as exc:
        raise TransformError("重采样失败", detail=f"{type(exc).__name__}: {exc}") from exc
    LOGGER.info("重采样完成 freq=%s rows=%d", freq, len(out))
    return out


def transform(df: pd.DataFrame, spec: AggregationSpec | None) -> dict[str, pd.DataFrame]:
    """执行全部转换，返回 ``{name: DataFrame}``，只含有结果的部分。"""
    results: dict[str, pd.DataFrame] = {}
    if spec is None:
        return results
    grouped = group_aggregate(df, spec)
    if grouped is not None:
        results["分组统计"] = grouped
    pivoted = pivot_table(df, spec)
    if pivoted is not None:
        results["透视表"] = pivoted
    resampled = resample_series(df, spec)
    if resampled is not None:
        results["时间重采样"] = resampled
    return results


# ============================================================================
# 六、HTML 报告（纯标准库 + 内联 SVG，无前端依赖）
# ============================================================================
CSS = """
:root{--ink:#1f2933;--muted:#6b7785;--line:#e3e8ee;--bg:#f7f9fb;--card:#fff;
--accent:#2f5597;--good:#0f7b3f;--warn:#a15c00;--bad:#a41f1f}
*{box-sizing:border-box}
body{margin:0;padding:32px;background:var(--bg);color:var(--ink);
font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:16px;margin:32px 0 12px;padding-left:10px;border-left:4px solid var(--accent)}
.sub{color:var(--muted);font-size:12px;margin-bottom:24px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px}
.card .k{color:var(--muted);font-size:12px}
.card .v{font-size:24px;font-weight:600;margin-top:4px}
table{border-collapse:collapse;width:100%;background:var(--card);font-size:13px}
th,td{border:1px solid var(--line);padding:7px 10px;text-align:left}
th{background:#eef2f8;font-weight:600}
tbody tr:nth-child(even){background:#fafcff}
.chart{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:16px}
.hint{color:var(--muted);font-size:12px}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px}
.ok{background:#e6f4ea;color:var(--good)}.wn{background:#fff4e5;color:var(--warn)}
.bd{background:#fdeaea;color:var(--bad)}
footer{margin-top:40px;color:var(--muted);font-size:12px}
"""


def _fmt(value: Any, digits: int = 4) -> str:
    """安全格式化：None / NaN 显示为短横线。"""
    if value is None:
        return "-"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return "-"
        return f"{value:,.{digits}f}"
    return html.escape(str(value))


def _svg_bar(labels: Sequence[str], values: Sequence[float], *, width: int = 640,
             height: int = 220, color: str = "#2f5597", title: str = "") -> str:
    """生成横向条形图 SVG（纯字符串拼接，不依赖绘图库）。"""
    if not labels:
        return '<p class="hint">无数据</p>'
    vmax = max(values) or 1.0
    row_h = max(18, min(34, int((height - 40) / max(len(labels), 1))))
    bar_h = int(row_h * 0.62)
    top = 26
    parts = [f'<svg viewBox="0 0 {width} {top + row_h * len(labels) + 10}" width="100%" '
             f'role="img" aria-label="{html.escape(title)}">',
             f'<text x="0" y="16" font-size="12" fill="#6b7785">{html.escape(title)}</text>']
    label_w = 132
    for i, (label, value) in enumerate(zip(labels, values)):
        y = top + i * row_h
        bar_w = int((width - label_w - 70) * (value / vmax)) if vmax else 0
        parts.append(
            f'<text x="0" y="{y + bar_h}" font-size="12" fill="#1f2933">'
            f'{html.escape(str(label)[:16])}</text>'
            f'<rect x="{label_w}" y="{y}" width="{max(bar_w, 1)}" height="{bar_h}" '
            f'rx="3" fill="{color}" opacity="0.88"/>'
            f'<text x="{label_w + max(bar_w, 1) + 6}" y="{y + bar_h}" font-size="12" '
            f'fill="#6b7785">{_fmt(float(value))}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _svg_hist(series: pd.Series, *, bins: int = 20, width: int = 640,
              height: int = 200, title: str = "") -> str:
    """生成直方图 SVG。"""
    data = series.dropna().astype(float)
    if data.empty:
        return '<p class="hint">无有效数值</p>'
    counts = pd.cut(data, bins=bins).value_counts().sort_index()
    labels = [f"{iv.left:.4g}" for iv in counts.index]
    values = counts.tolist()
    vmax = max(values) or 1
    pad_l, pad_b, pad_t = 44, 26, 22
    plot_w = width - pad_l - 12
    plot_h = height - pad_b - pad_t
    bar_w = plot_w / max(len(values), 1)
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
             f'aria-label="{html.escape(title)}">',
             f'<text x="0" y="14" font-size="12" fill="#6b7785">{html.escape(title)}</text>']
    for i, v in enumerate(values):
        h = plot_h * (v / vmax)
        x = pad_l + i * bar_w
        parts.append(f'<rect x="{x + 1:.1f}" y="{pad_t + plot_h - h:.1f}" width="{max(bar_w - 2, 1):.1f}" '
                     f'height="{h:.1f}" fill="#2f5597" opacity="0.8"/>')
    parts.append(f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - 12}" '
                 f'y2="{pad_t + plot_h}" stroke="#c9d2dd"/>')
    parts.append(f'<text x="0" y="{pad_t + plot_h + 16}" font-size="11" fill="#6b7785">'
                 f'{_fmt(labels[0], 2)}</text>')
    parts.append(f'<text x="{width - 60}" y="{pad_t + plot_h + 16}" font-size="11" '
                 f'fill="#6b7785">{_fmt(labels[-1], 2)}</text>')
    parts.append(f'<text x="0" y="{pad_t + 8}" font-size="11" fill="#6b7785">{vmax}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _table(df: pd.DataFrame, max_rows: int = 60) -> str:
    """DataFrame 转 HTML 表格（带转义与截断提示）。"""
    if df.empty:
        return '<p class="hint">无数据</p>'
    view = df.head(max_rows)
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in view.columns)
    body = []
    for _, row in view.iterrows():
        cells = "".join(f"<td>{_fmt(row[c]) if not isinstance(row[c], str) else html.escape(row[c])}</td>"
                        for c in view.columns)
        body.append(f"<tr>{cells}</tr>")
    more = (f'<p class="hint">仅展示前 {max_rows} 行，共 {len(df)} 行</p>'
            if len(df) > max_rows else "")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>{more}"


def _quality_verdict(clean_report: Mapping[str, Any], df: pd.DataFrame) -> tuple[str, str]:
    """依据缺失率与异常率给出总体质量评级（good / warn / bad）。"""
    total_cells = max(len(df) * max(df.shape[1], 1), 1)
    missing = int(df.isna().sum().sum())
    missing_rate = missing / total_cells
    outlier_rate = clean_report.get("outliers", {}).get("total_flagged", 0) / max(len(df), 1)
    if missing_rate > 0.3 or outlier_rate > 0.1:
        return "bad", "质量较差"
    if missing_rate > 0.05 or outlier_rate > 0.02:
        return "warn", "质量一般"
    return "ok", "质量良好"


def build_report(df: pd.DataFrame, clean_report: Mapping[str, Any],
                 results: Mapping[str, pd.DataFrame], spec: ReportSpec,
                 source_desc: str) -> str:
    """渲染 HTML 报告并返回字符串。"""
    verdict_cls, verdict_text = _quality_verdict(clean_report, df)
    cards = [
        ("原始行数", clean_report.get("original_rows", 0)),
        ("清洗后行数", clean_report.get("final_rows", len(df))),
        ("列数", clean_report.get("final_cols", df.shape[1])),
        ("删除重复", clean_report.get("duplicates_removed", 0)),
        ("异常标记", clean_report.get("outliers", {}).get("total_flagged", 0)),
        ("剩余缺失单元格", int(df.isna().sum().sum())),
    ]
    card_html = "".join(
        f'<div class="card"><div class="k">{html.escape(k)}</div>'
        f'<div class="v">{_fmt(float(v), 0) if isinstance(v, (int, float)) else html.escape(str(v))}</div></div>'
        for k, v in cards
    )

    numeric = df.select_dtypes(include="number")
    describe = numeric.describe().T.reset_index().rename(columns={"index": "字段"}) if not numeric.empty else pd.DataFrame()

    missing = df.isna().sum()
    missing = missing[missing > 0].sort_values(ascending=False)
    missing_rate = (missing / max(len(df), 1) * 100).round(2)
    missing_tbl = pd.DataFrame({"字段": missing.index, "缺失数": missing.values, "缺失率(%)": missing_rate.values}) \
        if not missing.empty else pd.DataFrame()
    missing_chart = _svg_bar(list(missing.index), missing_rate.tolist(),
                             title="缺失率 Top（%）", color="#a15c00") if not missing.empty else ""

    numeric_charts = []
    for col in list(numeric.columns)[: spec.max_numeric_charts]:
        numeric_charts.append(f'<div class="chart">{_svg_hist(numeric[col], title=f"{col} 分布")}</div>')

    cat_charts = []
    for col in df.select_dtypes(include=["object", "category", "string"]).columns[:3]:
        vc = df[col].astype(str).value_counts().head(spec.top_n)
        cat_charts.append(f'<div class="chart">{_svg_bar(list(vc.index), vc.tolist(), title=f"{col} 取值 Top{spec.top_n}")}</div>')

    agg_sections = []
    for name, table in results.items():
        agg_sections.append(f"<h2>{html.escape(name)}</h2>{_table(table, spec.embed_rows)}")
    if not agg_sections:
        agg_sections.append('<h2>转换与聚合</h2><p class="hint">未配置分组/透视/重采样，已跳过。</p>')

    schema = pd.DataFrame({
        "字段": df.columns,
        "类型": [str(t) for t in df.dtypes],
        "非空数": [int(df[c].notna().sum()) for c in df.columns],
        "唯一值": [int(df[c].nunique(dropna=True)) for c in df.columns],
        "样例": [str(df[c].dropna().iloc[0])[:40] if df[c].notna().any() else "" for c in df.columns],
    })

    outlier_cols = clean_report.get("outliers", {}).get("columns", {})
    outlier_tbl = pd.DataFrame(
        [{"字段": k, "异常数": v["count"], "下界": v["low"], "上界": v["high"]} for k, v in outlier_cols.items()]
    )

    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(spec.title)}</title><style>{CSS}</style></head>
<body>
<h1>{html.escape(spec.title)}</h1>
<div class="sub">数据源：{html.escape(source_desc)}　|　生成时间：{generated}　|　管道版本：v{__version__}</div>
<div class="cards">{card_html}
<div class="card"><div class="k">总体质量</div>
<div class="v"><span class="tag {verdict_cls}">{verdict_text}</span></div></div></div>

<h2>1. 统计摘要</h2>
{_table(describe) if not describe.empty else '<p class="hint">无数值列</p>'}

<h2>2. 缺失概览</h2>
{missing_chart if missing_chart else '<p class="hint">无缺失值</p>'}
{_table(missing_tbl) if not missing_tbl.empty else ''}

<h2>3. 异常值检测</h2>
<p class="hint">方法：{html.escape(str(clean_report.get('outliers', {}).get('method')))}　
处置：{html.escape(str(clean_report.get('outliers', {}).get('action')))}　
阈值：{_fmt(float(clean_report.get('outliers', {}).get('threshold', 0) or 0), 2)}</p>
{_table(outlier_tbl) if not outlier_tbl.empty else '<p class="hint">本轮未检出异常值</p>'}

<h2>4. 数值分布</h2>
{''.join(numeric_charts) if numeric_charts else '<p class="hint">无数值列</p>'}

<h2>5. 分类分布</h2>
{''.join(cat_charts) if cat_charts else '<p class="hint">无分类列</p>'}

<h2>6. 清洗流水</h2>
{_table(pd.DataFrame([
    {"步骤": "类型转换", "结果": json.dumps(clean_report.get('type_conversion', {}), ensure_ascii=False)},
    {"步骤": "去重", "结果": f"删除 {clean_report.get('duplicates_removed', 0)} 行"},
    {"步骤": "缺失值", "结果": f"策略 {clean_report.get('missing', {}).get('strategy')}"},
    {"步骤": "异常值", "结果": f"标记 {clean_report.get('outliers', {}).get('total_flagged', 0)} 个"},
]))}

<h2>7. 数据字典</h2>
{_table(schema, 80)}

{''.join(agg_sections)}

<footer>本报告由 data_pipeline.py 自动生成，所有图表为内联 SVG，无外部依赖。</footer>
</body></html>"""


def write_report(content: str, out_dir: Path, filename: str) -> Path:
    """写出 HTML 报告并返回路径。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / filename
    path.write_text(content, encoding="utf-8")
    LOGGER.info("报告已写出：%s（%.1f KB）", path, path.stat().st_size / 1024)
    return path


# ============================================================================
# 七、日志
# ============================================================================
LOGGER = logging.getLogger(LOGGER_NAME)


def setup_logging(level: str = "INFO", log_dir: Path | None = None) -> logging.Logger:
    """配置控制台 + 文件（5MB × 3 轮转）双通道日志。"""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
                            datefmt="%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    logger.addHandler(console)
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_dir / "data_pipeline.log", maxBytes=5 * 1024 * 1024,
            backupCount=3, encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    logger.propagate = False
    return logger


# ============================================================================
# 八、编排与 CLI
# ============================================================================
def run_pipeline(config: PipelineConfig, *, dry_run: bool = False) -> dict[str, Any]:
    """执行完整管道，返回运行结果摘要（供调用方/测试断言）。"""
    config.validate()
    out_dir = Path(config.out_dir)
    started = time.perf_counter()

    raw = read_source(config.source)
    cleaned, clean_report = clean(raw, config.cleaning)
    results = transform(cleaned, config.aggregation)

    if dry_run:
        LOGGER.info("dry-run 模式：跳过落盘。行数 %d，产出表 %s", len(cleaned), list(results))
        return {"rows": len(cleaned), "tables": list(results), "report": None}

    out_dir.mkdir(parents=True, exist_ok=True)
    cleaned_path = out_dir / "cleaned.csv"
    cleaned.to_csv(cleaned_path, index=False, encoding="utf-8-sig")
    LOGGER.info("清洗结果已写出：%s", cleaned_path)

    for name, table in results.items():
        path = out_dir / f"{name}.csv"
        table.to_csv(path, index=False, encoding="utf-8-sig")
        LOGGER.info("聚合结果已写出：%s", path)

    report_html = build_report(
        cleaned, clean_report, results, config.report,
        source_desc=f"{config.source.kind}://{config.source.path}",
    )
    report_path = write_report(report_html, out_dir, config.report.output)

    elapsed = time.perf_counter() - started
    summary = {
        "rows": len(cleaned),
        "tables": list(results),
        "report": str(report_path),
        "elapsed_sec": round(elapsed, 2),
    }
    LOGGER.info("管道完成：%s", json.dumps(summary, ensure_ascii=False))
    return summary


def cmd_run(args: argparse.Namespace) -> int:
    """``run`` 子命令：按配置或单源执行管道。"""
    if args.config:
        config = PipelineConfig.from_json(args.config)
    elif args.source:
        config = default_config(args.source, args.out)
    else:
        raise ConfigError("必须提供 --config 或 --source")

    # CLI 参数优先级高于配置文件
    if args.out:
        config.out_dir = args.out
    if args.source:
        config.source.path = args.source
    if args.title:
        config.report.title = args.title
    if args.method:
        config.cleaning.outlier_method = args.method
    if args.action:
        config.cleaning.outlier_action = args.action

    summary = run_pipeline(config, dry_run=args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    """``profile`` 子命令：只做读取与画像，不落盘清洗结果。"""
    spec = SourceSpec(kind=args.kind, path=args.source, table=args.table, options={})
    if not args.kind:
        spec = default_config(args.source).source
    df = read_source(spec)
    lines = [
        f"行数: {len(df)}",
        f"列数: {df.shape[1]}",
        f"内存占用: {df.memory_usage(deep=True).sum() / 1024 / 1024:.2f} MB",
        f"重复行: {int(df.duplicated().sum())}",
        f"缺失单元格: {int(df.isna().sum().sum())}",
    ]
    for col in df.columns:
        lines.append(f"  - {col}: {df[col].dtype} 非空={int(df[col].notna().sum())}")
    print("\n".join(lines))
    return 0


def cmd_init_config(args: argparse.Namespace) -> int:
    """``init-config`` 子命令：生成可直接运行的配置模板。"""
    config = default_config(args.source, args.out_dir)
    payload = config.to_dict()
    payload["cleaning"] = {
        "drop_duplicates": True,
        "dedupe_subset": None,
        "missing_strategy": "fill",
        "fill_numeric": "median",
        "fill_categorical": "mode",
        "type_map": {},
        "outlier_method": "iqr",
        "outlier_threshold": 1.5,
        "outlier_action": "flag",
    }
    payload["aggregation"] = {
        "group_by": [],
        "metrics": {},
        "pivot": None,
        "resample": None,
    }
    out = Path(args.out)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"配置模板已生成：{out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """构建 argparse 命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="data_pipeline",
        description="PL5 数据处理自动化管道：读取 → 清洗 → 聚合 → HTML 质量报告",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"data_pipeline {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="执行完整管道")
    p_run.add_argument("--config", help="JSON 配置文件路径")
    p_run.add_argument("--source", help="数据源路径（省略 --config 时按扩展名推断类型）")
    p_run.add_argument("--out", default=None, help="输出目录（省略则用配置文件 out_dir）")
    p_run.add_argument("--title", help="报告标题")
    p_run.add_argument("--method", choices=["iqr", "zscore", "mad", "none"], help="异常值检测方法")
    p_run.add_argument("--action", choices=["flag", "clip", "remove"], help="异常值处置动作")
    p_run.add_argument("--dry-run", action="store_true", help="只跑通不落盘")
    p_run.add_argument("--log-level", default="INFO", help="日志级别")
    p_run.set_defaults(func=cmd_run)

    p_prof = sub.add_parser("profile", help="只做数据画像")
    p_prof.add_argument("--source", required=True, help="数据源路径")
    p_prof.add_argument("--kind", choices=sorted(READERS), help="源类型（省略则按扩展名推断）")
    p_prof.add_argument("--table", help="Excel sheet / SQLite 表名")
    p_prof.add_argument("--log-level", default="INFO")
    p_prof.set_defaults(func=cmd_profile)

    p_init = sub.add_parser("init-config", help="生成配置模板")
    p_init.add_argument("--source", required=True, help="示例数据源路径")
    p_init.add_argument("--out", default="pipeline.json", help="配置文件输出路径")
    p_init.add_argument("--out-dir", default=".", help="报告与结果目录")
    p_init.set_defaults(func=cmd_init_config)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：统一捕获异常并映射退出码（0 成功 / 2 配置或数据错误 / 1 未知）。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    log_target = getattr(args, "out", None) or "."
    setup_logging(getattr(args, "log_level", "INFO"), Path(log_target) / "logs")
    try:
        return int(args.func(args))
    except ConfigError as exc:
        LOGGER.error("配置错误：%s", exc)
        return 2
    except (SourceError, CleaningError, TransformError) as exc:
        LOGGER.error("管道步骤失败：%s", exc)
        return 2
    except KeyboardInterrupt:
        LOGGER.warning("用户中断")
        return 130
    except Exception as exc:  # 未预期异常：打印堆栈便于定位
        LOGGER.error("未预期异常：%s\n%s", exc, traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
