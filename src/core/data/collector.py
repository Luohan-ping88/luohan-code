"""
数据采集模块 V8.0 - 增强错误处理和容错机制
增强: 统一错误分类、结构化日志、指数退避重试、数据恢复
"""
import hashlib
import json
import os
import time
from datetime import date, datetime
from functools import wraps
from pathlib import Path

import pandas as pd
import requests

from monitor.pl5_proc_utils import current_cycle_start
from src.core.config import LOGS_DIR
from src.core.monitoring.performance_monitor import track_performance
from src.core.utils.errors import (
    DataError,
    DataLoadError,
    DataParseError,
    ErrorSeverity,
    NetworkConnectionError,
    NetworkError,
    NetworkHTTPError,
    NetworkTimeoutError,
    StructuredLogger,
    structured_logger,
)
from src.core.utils.time_utils import now_utc8

from .config import (
    DATA_SOURCES,
    MODELS_DIR,
    PL5_CONFIG,
    PROCESSED_DATA_DIR,
    RAW_DATA_DIR,
    setup_logging,
)

logger = setup_logging(__name__)

# 本周期 data_fetch 状态锚点（**只读**：判据只读取，不写回 workflow_state.json）。
# 路径常量以 _PATH 结尾并落在生产 logs/ 下，测试隔离夹具会自动重定向到沙盒。
WORKFLOW_STATE_PATH = LOGS_DIR / "workflow_state.json"


# ═══════════════════════════════════════════════════════════════
# 装饰器 - 重试机制
# ═══════════════════════════════════════════════════════════════


def retry_on_failure(max_retries=3, delay=1, backoff=2, exceptions=(Exception,)):
    """重试装饰器 - 增强版，支持结构化日志和错误分类"""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            retry_count = 0
            current_delay = delay

            while retry_count < max_retries:
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    # 永久性错误（403 禁止访问 / 404 资源不存在）重试无意义，立即上抛，
                    # 避免浪费退避时间；瞬时错误（429 限流 / 5xx 服务端）继续走重试。
                    if getattr(e, "status_code", None) in (403, 404):
                        logger.error(
                            f"{func.__name__} 遇到永久性 HTTP 错误 "
                            f"{getattr(e, 'status_code', None)}，不重试: {e!s}"
                        )
                        raise
                    retry_count += 1
                    if retry_count >= max_retries:
                        error = (
                            NetworkError(
                                f"{func.__name__} failed after {max_retries} attempts: {e!s}",
                                original_error=e,
                                severity=ErrorSeverity.ERROR_SEVERITY_HIGH,
                            )
                            if isinstance(e, (requests.RequestException, TimeoutError))
                            else DataLoadError(
                                f"{func.__name__} failed after {max_retries} attempts: {e!s}",
                                original_error=e,
                            )
                        )
                        logger.error(f"{func.__name__} 在 {max_retries} 次尝试后失败: {e!s}")
                        structured_logger.log_operation_failure(func.__name__, error, 0)
                        raise error

                    structured_logger.log_recovery_attempt(
                        func.__name__, retry_count, max_retries, "retry_with_backoff"
                    )
                    logger.warning(
                        f"{func.__name__} 第 {retry_count} 次尝试失败，{current_delay}秒后重试: {e!s}"
                    )
                    time.sleep(current_delay)
                    current_delay *= backoff

            return None

        return wrapper

    return decorator


# ═══════════════════════════════════════════════════════════════
# 数据验证器
# ═══════════════════════════════════════════════════════════════


class DataValidator:
    """数据验证器 - 验证数据格式和完整性"""

    @staticmethod
    def validate_period(period: str) -> bool:
        """验证期号格式"""
        if not period or not isinstance(period, str):
            return False
        # 支持格式: 2026076 或 26076
        return period.isdigit() and len(period) in [5, 7]

    @staticmethod
    def validate_digit(digit: str | int) -> bool:
        """验证数字是否在0-9范围内"""
        try:
            d = int(digit)
            return 0 <= d <= 9
        except (ValueError, TypeError):
            return False

    @staticmethod
    def validate_record(record: dict) -> tuple[bool, str]:
        """验证单条记录"""
        required_fields = ["period", "wan", "qian", "bai", "shi", "ge"]

        # 检查必需字段
        for field in required_fields:
            if field not in record:
                return False, f"缺少字段: {field}"

        # 验证期号
        if not DataValidator.validate_period(str(record["period"])):
            return False, f"无效的期号: {record['period']}"

        # 验证数字
        for pos in ["wan", "qian", "bai", "shi", "ge"]:
            if not DataValidator.validate_digit(record[pos]):
                return False, f"无效的数字: {pos}={record[pos]}"

        return True, "验证通过"


# ═══════════════════════════════════════════════════════════════
# 数据版本管理
# ═══════════════════════════════════════════════════════════════


class DataVersionManager:
    """数据版本管理器"""

    def __init__(self):
        self.version_file = MODELS_DIR / "data_version.json"
        self.backup_dir = RAW_DATA_DIR / "backups"
        # 确保父目录存在
        RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    def get_current_version(self) -> dict:
        """获取当前数据版本信息"""
        if self.version_file.exists():
            with open(self.version_file, "r", encoding="utf-8") as f:
                return json.load(f)
        return {
            "version": "0.0.0",
            "last_update": None,
            "record_count": 0,
            "latest_period": None,
            "data_hash": None,
        }

    def calculate_data_hash(self, df: pd.DataFrame) -> str:
        """计算数据哈希值"""
        # 使用期号和号码计算哈希
        hash_content = "".join(df["period"].astype(str).tolist())
        return hashlib.md5(hash_content.encode(), usedforsecurity=False).hexdigest()[:16]

    def save_version(self, df: pd.DataFrame, source: str = "unknown"):
        """保存数据版本信息"""
        version_info = {
            "version": now_utc8().strftime("%Y%m%d.%H%M%S"),
            "last_update": now_utc8().isoformat(),
            "record_count": len(df),
            "latest_period": str(df["period"].iloc[-1]) if not df.empty else None,
            "data_hash": self.calculate_data_hash(df),
            "source": source,
            "columns": df.columns.tolist(),
        }

        with open(self.version_file, "w", encoding="utf-8") as f:
            json.dump(version_info, f, ensure_ascii=False, indent=2)

        logger.info(
            f"数据版本已保存: {version_info['version']}, 记录数: {version_info['record_count']}"
        )

    def create_backup(self, df: pd.DataFrame) -> Path:
        """创建数据备份（在现有备份上更新，不生成新文件）"""
        # 使用固定的备份文件名，每次更新时覆盖
        backup_path = self.backup_dir / "pl5_backup.csv"
        # 备份与 processed CSV 保持同构：不持久化派生合并列 full_number
        df.drop(columns=["full_number"], errors="ignore").to_csv(
            backup_path, index=False, encoding="utf-8"
        )
        logger.info(f"数据备份已更新: {backup_path}")
        return backup_path

    def list_backups(self) -> list[Path]:
        """列出所有备份"""
        # 先检查固定备份文件
        backup_path = self.backup_dir / "pl5_backup.csv"
        if backup_path.exists():
            return [backup_path]
        # 兼容旧的备份文件格式
        old_backups = sorted(self.backup_dir.glob("pl5_backup_*.csv"), reverse=True)
        return old_backups

    def restore_backup(self, backup_path: Path) -> pd.DataFrame | None:
        """从备份恢复数据"""
        try:
            df = pd.read_csv(backup_path, encoding="utf-8")
            logger.info(f"已从备份恢复数据: {backup_path}, 记录数: {len(df)}")
            return df
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"恢复备份失败: {e!s}")
            return None


# ═══════════════════════════════════════════════════════════════
# 增强版数据采集器 V8.0
# ═══════════════════════════════════════════════════════════════


def find_period_gaps(periods) -> list[dict]:
    """【R6 期号连续性】年内相邻期号差应恒为 1；跨年重置（YYYY358→次年001）豁免。

    排列五期号 = 年份 + 年内序号（每年重置为 YYYY001），故跨年跳变是正常 rollover；
    真断档 = 同一年内序号跳号（抓取缺失/源缺行；休市只产生日期空洞不产生期号空洞）。
    返回真断档/异常跨年明细 [{"after", "next", "missing", "kind"}]；干净返回 []。
      kind="intra_year_gap"  同年内序号跳号（需人工核对官方公告）
      kind="bad_rollover"    跨年但次年序号≠001 或年份跳档（结构性异常）
    不可解析期号（NaN）跳过不比对（行级合法性由 validate_period 兜底）。
    """
    pn = pd.to_numeric(pd.Series(list(periods)), errors="coerce").dropna()
    if pn.empty:
        return []
    pn = pn.astype("int64").sort_values().drop_duplicates().reset_index(drop=True)
    if len(pn) < 2:
        return []
    gaps: list[dict] = []
    diffs = pn.diff()
    for idx in diffs[diffs != 1].index:
        if idx <= 0:
            continue
        prev_i = int(pn.iloc[idx - 1])
        cur_i = int(pn.iloc[idx])
        prev_year, prev_seq = divmod(prev_i, 1000)  # 期号=YYYY+3位年内序号
        cur_year, cur_seq = divmod(cur_i, 1000)
        if cur_year == prev_year + 1 and cur_seq == 1:
            continue  # 正常跨年 rollover（如 2025358 → 2026001）
        kind = "intra_year_gap" if cur_year == prev_year else "bad_rollover"
        gaps.append(
            {
                "after": prev_i,
                "next": cur_i,
                "missing": max(0, cur_i - prev_i - 1),
                "kind": kind,
            }
        )
    return gaps


def _offline_mode() -> bool:
    """是否处于显式离线模式（``PL5_OFFLINE=1/true/yes/on``）。

    离线模式只跳过网络数据源，仍走「本地历史 → 备份」回退链，并把来源如实标注为
    ``local_offline``；用于无网/受限网络环境的可复现日循环与演练，不改变联网路径。
    """
    return os.environ.get("PL5_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on")


class PL5DataCollectorV8:
    """排列五数据采集器 V8.0 - 增强错误处理和容错机制"""

    def __init__(self):
        self.raw_data_path = RAW_DATA_DIR / "pl5_history.txt"
        self.processed_data_path = PROCESSED_DATA_DIR / "pl5_processed.csv"
        self.positions = PL5_CONFIG["positions"]
        self.validator = DataValidator()
        self.version_manager = DataVersionManager()

        # 多数据源配置
        self.data_sources = {
            "lecai": {
                "url": DATA_SOURCES.get("lecai", "https://data.17500.cn/pl5_asc.txt"),
                "enabled": True,
                "priority": 1,
            },
            "local": {"path": self.raw_data_path, "enabled": True, "priority": 2},
        }
        # 【data_fetch 去重改造】原 update_data 实例缓存（cache/cache_expiry/cache_ttl）
        # 已整体移除：16 步任务各自新建 collector 实例，缓存从不命中；
        # 跨任务的复用改由 get_data_for_cycle() 的周期判据 + 落盘数据承担。

    @track_performance
    # 修复(2026-08-02): NetworkHTTPError/NetworkTimeoutError/NetworkConnectionError 均继承自
    # PL5BaseError 而非 requests.RequestException，此前不在重试范围内 —— 导致瞬时 HTTP 429
    # 限流/5xx 直接失败并静默回退到本地陈旧数据。必须显式纳入重试异常元组。
    @retry_on_failure(
        max_retries=3,
        delay=2,
        backoff=2,
        exceptions=(
            requests.RequestException,
            TimeoutError,
            NetworkTimeoutError,
            NetworkConnectionError,
            NetworkHTTPError,
        ),
    )
    def fetch_from_network(self, source_name: str = "lecai") -> str | None:
        """从网络获取数据（带重试机制和增强错误分类）"""
        source = self.data_sources.get(source_name)
        if not source or not source.get("enabled"):
            # 健壮性修复: 未知/未启用的数据源应 fail-loud, 而非静默返回 None,
            # 以便上层(如 task_fetch_data)能正确记录错误并回退到本地/备份数据。
            logger.warning(f"数据源 {source_name} 未启用或不存在")
            raise DataLoadError(
                f"数据源 '{source_name}' 未启用或不存在，无法获取网络数据",
                data_source=source_name,
                record_count=0,
            )

        url = source.get("url")
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_DATA_FETCH, {"source": source_name, "url": url}
        )
        start_time = time.time()

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Connection": "keep-alive",
        }

        try:
            response = requests.get(url, headers=headers, timeout=(10, 30), allow_redirects=True)
            response.encoding = "utf-8"

            if response.status_code == 200:
                if len(response.text) < 100:
                    structured_logger.log_operation_warning(
                        StructuredLogger.OPERATION_DATA_FETCH,
                        "Data content too short",
                        {"content_length": len(response.text)},
                    )
                    logger.warning("获取的数据内容过少，可能无效")
                    return None

                with open(self.raw_data_path, "w", encoding="utf-8") as f:
                    f.write(response.text)

                duration_ms = (time.time() - start_time) * 1000
                structured_logger.log_operation_success(
                    StructuredLogger.OPERATION_DATA_FETCH,
                    duration_ms,
                    {"content_length": len(response.text), "source": source_name},
                )
                logger.info(f"数据获取成功，大小: {len(response.text)} 字符")
                return response.text

            elif response.status_code == 403:
                raise NetworkHTTPError(
                    "Access forbidden (403), may need to change User-Agent or IP",
                    url=url,
                    status_code=403,
                    original_error=requests.RequestException("HTTP 403 Forbidden"),
                    severity=ErrorSeverity.ERROR_SEVERITY_HIGH,
                )
            elif response.status_code == 404:
                raise NetworkHTTPError(
                    "Data not found (404), URL may have changed",
                    url=url,
                    status_code=404,
                    original_error=requests.RequestException("HTTP 404 Not Found"),
                    severity=ErrorSeverity.ERROR_SEVERITY_HIGH,
                )
            elif response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "60")
                raise NetworkHTTPError(
                    f"Too many requests (429), please wait {retry_after} seconds before retrying",
                    url=url,
                    status_code=429,
                    original_error=requests.RequestException("HTTP 429 Too Many Requests"),
                    severity=ErrorSeverity.ERROR_SEVERITY_MEDIUM,
                )
            elif response.status_code >= 500:
                raise NetworkHTTPError(
                    f"Server error ({response.status_code}), retry later",
                    url=url,
                    status_code=response.status_code,
                    original_error=requests.RequestException(f"HTTP {response.status_code}"),
                )
            else:
                raise NetworkHTTPError(
                    f"HTTP error: {response.status_code}", url=url, status_code=response.status_code
                )

        except requests.Timeout as e:
            raise NetworkTimeoutError(f"Request timeout for {url}", url=url, original_error=e)
        except requests.ConnectionError as e:
            raise NetworkConnectionError(
                "Connection error, please check network", url=url, original_error=e
            )
        except NetworkError:
            raise
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            raise NetworkError(f"Unexpected request error: {e!s}", url=url, original_error=e)

    @track_performance
    def parse_raw_data(self, raw_text: str) -> pd.DataFrame:
        """解析原始数据文本（增强版，带详细错误处理和分类）"""
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_DATA_PARSE,
            {"input_length": len(raw_text) if raw_text else 0},
        )
        start_time = time.time()

        if not raw_text or not isinstance(raw_text, str):
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_DATA_PARSE,
                DataParseError("Raw data is empty or invalid format"),
                0,
            )
            logger.error("原始数据为空或格式错误")
            return pd.DataFrame()

        records = []
        error_count = 0
        success_count = 0
        validation_errors = []

        lines = raw_text.strip().split("\n")
        logger.info(f"开始解析 {len(lines)} 行数据...")

        for line_num, line in enumerate(lines, 1):
            line = line.strip()
            if not line:
                continue

            try:
                parts = line.split()

                if len(parts) < 8:
                    logger.debug(f"第 {line_num} 行字段不足，跳过: {line[:50]}")
                    error_count += 1
                    continue

                period = parts[0].strip()
                date = parts[1].strip()

                if not self.validator.validate_period(period):
                    validation_errors.append(f"Line {line_num}: invalid period '{period}'")
                    logger.debug(f"第 {line_num} 行期号格式无效: {period}")
                    error_count += 1
                    continue

                try:
                    wan = int(parts[2])
                    qian = int(parts[3])
                    bai = int(parts[4])
                    shi = int(parts[5])
                    ge = int(parts[6])
                except (ValueError, IndexError) as e:
                    validation_errors.append(f"Line {line_num}: digit parse error - {e}")
                    logger.debug(f"第 {line_num} 行数字解析失败: {e!s}")
                    error_count += 1
                    continue

                digits = [wan, qian, bai, shi, ge]
                if not all(self.validator.validate_digit(d) for d in digits):
                    validation_errors.append(f"Line {line_num}: out-of-range digits")
                    logger.debug(f"第 {line_num} 行数字超出范围")
                    error_count += 1
                    continue

                record = {
                    "period": period,
                    "date": date,
                    "wan": wan,
                    "qian": qian,
                    "bai": bai,
                    "shi": shi,
                    "ge": ge,
                    "full_number": f"{wan}{qian}{bai}{shi}{ge}",
                    "parse_line": line_num,
                }

                is_valid, msg = self.validator.validate_record(record)
                if not is_valid:
                    validation_errors.append(f"Line {line_num}: {msg}")
                    logger.debug(f"第 {line_num} 行验证失败: {msg}")
                    error_count += 1
                    continue

                records.append(record)
                success_count += 1

            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"第 {line_num} 行解析异常: {e!s}")
                error_count += 1
                continue

        df = pd.DataFrame(records)

        if not df.empty:
            # 【M-34】period 以字符串形式存在时，`sort_values` 走字典序；
            # 一旦位数不一致（如旧 5 位 '99999' 与现行 7 位 '2026001'），
            # 时序会被排错，进而使"最新期号""增量训练起点"全部算错。
            # 显式按数值排序，保证任意 dtype 下时序正确。
            if pd.api.types.is_numeric_dtype(df["period"]):
                df = df.sort_values("period").reset_index(drop=True)
            else:
                df = (
                    df.assign(_period_num=pd.to_numeric(df["period"], errors="coerce"))
                    .sort_values("_period_num")
                    .drop(columns=["_period_num"])
                    .reset_index(drop=True)
                )

            duplicates = df[df.duplicated(subset=["period"], keep=False)]
            if not duplicates.empty:
                logger.warning(f"发现 {len(duplicates)} 条重复期号记录，保留最后一条")
                df = df.drop_duplicates(subset=["period"], keep="last")

            # 【R6 期号连续性断言】断档仅告警不阻断（人工补官方公告）。
            try:
                _gaps = find_period_gaps(df["period"])
                if _gaps:
                    _head = "; ".join(
                        f"{g['after']}→{g['next']}(缺{g['missing']}期)" for g in _gaps[:5]
                    )
                    logger.warning(
                        f"[R6] 期号断档 {len(_gaps)} 处: {_head}{' ...' if len(_gaps) > 5 else ''}"
                        " —— 疑似抓取缺失或源数据缺行，请人工核对官方公告补齐"
                    )
            except Exception as _pg_e:  # 检查失败不影响解析主流程
                logger.warning(f"[R6] 期号连续性检查失败(非阻断): {_pg_e!r}")

            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_DATA_PARSE,
                duration_ms,
                {
                    "success_count": success_count,
                    "error_count": error_count,
                    "final_records": len(df),
                    "validation_error_rate": (
                        f"{error_count/(success_count+error_count)*100:.1f}%"
                        if (success_count + error_count) > 0
                        else "N/A"
                    ),
                },
            )
            logger.info(
                f"解析完成: 成功 {success_count} 条, 失败 {error_count} 条, 最终 {len(df)} 条"
            )
        else:
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_DATA_PARSE,
                DataParseError("No valid records parsed from input data", record_count=0),
                duration_ms,
            )
            if validation_errors:
                logger.warning(f"验证错误摘要 (前5条): {validation_errors[:5]}")
            logger.error("没有成功解析任何记录")

        return df

    def load_local_data(self) -> pd.DataFrame | None:
        """加载本地数据（增强版）"""
        try:
            if not self.raw_data_path.exists():
                logger.warning(f"本地数据文件不存在: {self.raw_data_path}")
                return None

            # 检查文件大小
            file_size = self.raw_data_path.stat().st_size
            if file_size == 0:
                logger.error("本地数据文件为空")
                return None

            if file_size < 1000:
                logger.warning(f"本地数据文件过小 ({file_size} bytes)，可能不完整")

            with open(self.raw_data_path, "r", encoding="utf-8") as f:
                raw_text = f.read()

            df = self.parse_raw_data(raw_text)

            if df.empty:
                logger.error("本地数据解析失败")
                return None

            return df

        except UnicodeDecodeError:
            logger.error("文件编码错误，尝试使用其他编码")
            try:
                with open(self.raw_data_path, "r", encoding="gbk") as f:
                    raw_text = f.read()
                return self.parse_raw_data(raw_text)
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"使用GBK编码读取失败: {e!s}")
                return None
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"加载本地数据失败: {e!s}")
            return None

    def load_processed_data(self) -> pd.DataFrame | None:
        """加载处理后的数据（兼容旧版）"""
        try:
            from .config import PROCESSED_DATA_DIR

            processed_file = PROCESSED_DATA_DIR / "pl5_processed.csv"

            if not processed_file.exists():
                logger.warning(f"处理后的数据文件不存在: {processed_file}")
                # 尝试从原始数据重新处理
                return self.load_local_data()

            df = pd.read_csv(processed_file, encoding="utf-8")
            logger.info(f"成功加载处理后的数据: {len(df)} 条记录")
            return df

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"加载处理后数据失败: {e!s}")
            return None

    def is_fresh_data_for_cycle(self) -> bool:
        """本周期 data_fetch 是否已成功联网取数（fail-safe：宁可重拉，不可读旧）。

        三条判据必须**同时**成立：
          1. logs/workflow_state.json 的 cycle_date == 当前周期锚点的日期；
          2. tasks 为 dict 且 tasks["data_fetch"] 的 status == "completed"、
             error 为 None（字段必须存在）；
          3. models/data_version.json 的 source == "lecai" 且 latest_period 非空
             （排除 local/backup 兜底产物）。

        任何异常、字段缺失或 JSON 损坏一律返回 False，触发下游回退重拉。
        本方法**只读**：不写 workflow_state.json / data_version.json / 任何数据文件。
        """
        try:
            with open(WORKFLOW_STATE_PATH, "r", encoding="utf-8") as f:
                workflow_state = json.load(f)
            if not isinstance(workflow_state, dict):
                logger.warning("[data_fetch判据] workflow_state.json 顶层非 dict → 不新鲜")
                return False

            # 判据 1：周期日期必须等于当前锚点（用 date 比较，避免时刻/时区口径漂移）。
            if "cycle_date" not in workflow_state:
                logger.warning("[data_fetch判据] 缺少 cycle_date → 不新鲜")
                return False
            cycle_date_raw = workflow_state["cycle_date"]
            if isinstance(cycle_date_raw, datetime):
                cycle_date = cycle_date_raw.date()
            elif isinstance(cycle_date_raw, date):
                cycle_date = cycle_date_raw
            elif isinstance(cycle_date_raw, str):
                cycle_date = date.fromisoformat(cycle_date_raw)
            else:
                logger.warning("[data_fetch判据] cycle_date 类型非法 → 不新鲜")
                return False
            anchor_date = current_cycle_start().date()
            if cycle_date != anchor_date:
                logger.warning(
                    f"[data_fetch判据] cycle_date={cycle_date} != 当前锚点 {anchor_date} → 不新鲜"
                )
                return False

            # 判据 2：data_fetch 任务必须本周期已完成且无错误（字段缺一不可）。
            tasks = workflow_state.get("tasks")
            if not isinstance(tasks, dict) or "data_fetch" not in tasks:
                logger.warning("[data_fetch判据] tasks 非 dict 或缺少 data_fetch → 不新鲜")
                return False
            fetch_task = tasks["data_fetch"]
            if not isinstance(fetch_task, dict):
                logger.warning("[data_fetch判据] data_fetch 任务项非 dict → 不新鲜")
                return False
            if fetch_task.get("status") != "completed":
                logger.warning(
                    f"[data_fetch判据] data_fetch.status={fetch_task.get('status')!r} "
                    "≠ completed → 不新鲜"
                )
                return False
            if "error" not in fetch_task or fetch_task["error"] is not None:
                logger.warning("[data_fetch判据] data_fetch.error 缺失或非空 → 不新鲜")
                return False

            # 判据 3：版本来源必须是 lecai，且最新期号非空（冻结锚点只读）。
            version_file = self.version_manager.version_file
            with open(version_file, "r", encoding="utf-8") as f:
                version_info = json.load(f)
            if not isinstance(version_info, dict):
                logger.warning("[data_fetch判据] data_version.json 顶层非 dict → 不新鲜")
                return False
            if version_info.get("source") != "lecai" and not (
                _offline_mode() and version_info.get("source") == "local_offline"
            ):
                logger.warning(
                    f"[data_fetch判据] data_version.source={version_info.get('source')!r} "
                    "≠ lecai → 不新鲜"
                )
                return False
            latest_period = version_info.get("latest_period")
            if latest_period is None or not str(latest_period).strip():
                logger.warning("[data_fetch判据] data_version.latest_period 为空 → 不新鲜")
                return False

            logger.info(
                f"[data_fetch判据] 本周期 {cycle_date} data_fetch 完成且来源联网 "
                f"(latest_period={latest_period}) → 可复用落盘数据"
            )
            return True
        except Exception as e:  # 字段缺失 / JSON 损坏 / 文件不在 → 一律 fail-safe
            logger.warning(f"[data_fetch判据] 读取判据异常（按不新鲜处理）: {e!r}")
            return False

    def get_data_for_cycle(self, force: bool = False) -> pd.DataFrame | None:
        """按周期取数：链首强制联网重拉，下游先判据读盘、不满足才回退重拉。

        Args:
            force: True —— data_fetch 链首专用，无条件 ``update_data()``（保持原语义，
                含全量写盘 / 备份 / 版本信息更新）；False —— 下游任务专用，判据命中
                则复用 processed 落盘数据，否则回退 ``update_data()``（fail-safe）。
        """
        if force:
            logger.info("[data_fetch去重] force=True → 无条件 update_data() 重拉")
            return self.update_data()

        if self.is_fresh_data_for_cycle():
            logger.info("[data_fetch去重] 判据命中 → load_processed_data() 复用落盘数据")
            return self.load_processed_data()

        logger.warning("[data_fetch去重] 判据不满足（不新鲜/字段异常）→ 回退 update_data() 重拉")
        return self.update_data()

    @track_performance
    def update_data(self) -> pd.DataFrame:
        """更新数据（增强版，带完整错误处理、版本管理和恢复机制）"""
        logger.info("=" * 60)
        logger.info("开始更新数据 V8.0 (增强错误处理)")
        logger.info("=" * 60)

        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_DATA_FETCH, {"operation": "full_update_pipeline"}
        )
        start_time = time.time()

        df = None
        source = None
        errors_encountered = []

        if _offline_mode():
            # 【2026-12-29 离线模式】显式 PL5_OFFLINE=1 时跳过联网，直接用本地/备份历史，
            # 并在 data_version.source 标注 local_offline（如实标注数据来源，不冒充联网）。
            logger.warning("[OFFLINE] PL5_OFFLINE=1 → 跳过网络数据源，改用本地历史/备份")
            errors_encountered.append(("offline_mode", "PL5_OFFLINE=1: network skipped by design"))
        else:
            try:
                raw_text = self.fetch_from_network("lecai")
                if raw_text:
                    df = self.parse_raw_data(raw_text)
                    if not df.empty:
                        source = "lecai"
                        logger.info(f"从网络获取数据成功: {len(df)} 条记录")
                    else:
                        errors_encountered.append(
                            ("network_parse", "Network data parsed to empty DataFrame")
                        )
            except NetworkError as e:
                errors_encountered.append(("network", str(e)))
                logger.error(f"从网络获取数据失败: {e.to_dict()}")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                errors_encountered.append(("network_unknown", str(e)))
                logger.error(f"从网络获取数据失败: {e!s}")

        if df is None or df.empty:
            logger.info("尝试加载本地数据...")
            try:
                df = self.load_local_data()
                if df is not None and not df.empty:
                    source = "local_offline" if _offline_mode() else "local"
                    logger.info(f"从本地加载数据成功: {len(df)} 条记录")
                else:
                    errors_encountered.append(("local_load", "Local data is None or empty"))
            except DataError as e:
                errors_encountered.append(("local_data", str(e)))
                logger.error(f"本地数据加载失败: {e.to_dict()}")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                errors_encountered.append(("local_unknown", str(e)))
                logger.error(f"本地数据加载异常: {e!s}")
                from src.core.utils.degrade import record_degraded

                record_degraded("data.load_local", e, reason="local_source_unavailable")

        if df is None or df.empty:
            logger.warning("尝试从备份恢复...")
            try:
                backups = self.version_manager.list_backups()
                if backups:
                    df = self.version_manager.restore_backup(backups[0])
                    if df is not None and not df.empty:
                        source = "backup"
                        structured_logger.log_fallback_used(
                            StructuredLogger.OPERATION_DATA_FETCH,
                            "backup_restore",
                            f"Using backup from {backups[0].name}",
                        )
                        logger.info(f"从备份恢复数据成功: {backups[0].name}, 记录数: {len(df)}")
                    else:
                        errors_encountered.append(
                            ("backup_restore", "Backup restore returned empty")
                        )
                else:
                    errors_encountered.append(("no_backup", "No backups available"))
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                errors_encountered.append(("backup_error", str(e)))
                logger.error(f"备份恢复失败: {e!s}")

        if df is None or df.empty:
            duration_ms = (time.time() - start_time) * 1000
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_DATA_FETCH,
                DataLoadError(
                    "无法获取数据: 网络、本地和备份都失败",
                    data_source="all",
                    record_count=0,
                    context={"errors": errors_encountered},
                ),
                duration_ms,

            )
            raise DataLoadError(
                "无法获取数据: 网络、本地和备份都失败",
                data_source="all",
                record_count=0,
                context={"errors": errors_encountered},
            )

        # 【R1 数据源交叉校验】落盘前与本地 processed 存量（人工对账验证过的权威）
        # 逐期比对：mismatch 期默认以本地版为准（防网络污染）+ 入待核实队列。
        # 模式 PL5_CROSS_VALIDATION: enforce(默认)/report/off。非阻断（异常仅告警）。
        try:
            from src.core.data.cross_validator import cross_validate_update

            df = cross_validate_update(self, df)
        except Exception as _cv_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[R1] 交叉校验执行失败(非阻断，沿用原数据): {_cv_e!r}")

        # 保存到 processed 目录
        try:
            # 【2026-10-14 修复】必须走实例属性 self.processed_data_path（构造期统一派生，
            #   并且是 O-8 测试隔离的重定向锚点）：原先用模块常量 PROCESSED_DATA_DIR 现拼
            #   路径，绕过实例级隔离 ⇒ 全量 pytest 真实改写生产 data/processed/pl5_processed.csv。
            #   实例属性缺失（异常构造）时才回退模块常量，保持原有降级行为。
            processed_file = (
                getattr(self, "processed_data_path", None)
                or (PROCESSED_DATA_DIR / "pl5_processed.csv")
            )
            processed_file.parent.mkdir(parents=True, exist_ok=True)
            # 【安全】合并列 full_number 为纯派生列(由 5 个分位列字符串拼接而成)，
            # 不落盘，避免被表格软件当作数值显示时吞掉前导零(如 07509→7509)。
            # 内存 df 仍保留该列；engineer 在特征工程时也会按需用分位列重新合成，
            # 且合成采用字符串拼接(非 int)，前导零永不丢失。
            df.drop(columns=["full_number"], errors="ignore").to_csv(processed_file, index=False)
            logger.info(
                f"数据已保存到 processed 目录(已剔除派生合并列 full_number): {processed_file}"
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"保存 processed 数据失败（非致命）: {e!s}")

        try:
            self.version_manager.create_backup(df)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"创建备份失败（非致命）: {e!s}")
            structured_logger.log_operation_warning(
                StructuredLogger.OPERATION_DATA_FETCH,
                "Backup creation failed (non-fatal)",
                {"error": str(e)},
            )

        try:
            self.version_manager.save_version(df, source)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"保存版本信息失败（非致命）: {e!s}")

        duration_ms = (time.time() - start_time) * 1000
        structured_logger.log_operation_success(
            StructuredLogger.OPERATION_DATA_FETCH,
            duration_ms,
            {
                "source": source,
                "record_count": len(df),
                "errors_count": len(errors_encountered),
                "fallback_used": source != "lecai",
            },
        )

        logger.info("=" * 60)
        logger.info(f"数据更新完成: 来源={source}, 记录数={len(df)}")
        logger.info("=" * 60)

        return df

    def get_latest_period(self) -> str | None:
        """获取最新期号"""
        try:
            # 1. 首先尝试从版本管理器获取
            version_info = self.version_manager.get_current_version()
            latest_period = version_info.get("latest_period")
            if latest_period:
                logger.info(f"从版本管理器获取最新期号: {latest_period}")
                return str(latest_period)

            # 2. 尝试从处理后的数据获取
            df = self.load_processed_data()
            if df is not None and not df.empty:
                latest_period = str(df["period"].iloc[-1])
                logger.info(f"从数据文件获取最新期号: {latest_period}")
                return latest_period

            # 3. 尝试从原始数据获取
            df = self.load_local_data()
            if df is not None and not df.empty:
                latest_period = str(df["period"].iloc[-1])
                logger.info(f"从原始数据获取最新期号: {latest_period}")
                return latest_period

            logger.warning("无法获取最新期号")
            return None

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"获取最新期号失败: {e!s}")
            return None


# 保持向后兼容
PL5DataCollector = PL5DataCollectorV8
