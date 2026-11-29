"""
数据模块配置
"""

import io
import logging
import sys
from pathlib import Path
from typing import Any

# 项目根目录：src/core/data/config.py 上溯 4 级
ROOT_DIR = Path(__file__).parent.parent.parent.parent

# 数据目录配置
RAW_DATA_DIR = ROOT_DIR / "data" / "raw"
PROCESSED_DATA_DIR = ROOT_DIR / "data" / "processed"

# 模型目录
MODELS_DIR = ROOT_DIR / "models"

# 确保目录存在
RAW_DATA_DIR.mkdir(exist_ok=True, parents=True)
PROCESSED_DATA_DIR.mkdir(exist_ok=True, parents=True)
MODELS_DIR.mkdir(exist_ok=True, parents=True)

# 数据源配置
DATA_SOURCES: dict[str, str] = {
    "lecai": "https://data.17500.cn/pl5_asc.txt",
    "local": str(RAW_DATA_DIR / "pl5_history.txt"),
    # 【R1 交叉校验·可选第二网络源】配置真实 URL 后即启用"网络双源"交叉
    # （新期亦可比对；当前副源=本地 processed 存量，新期无对照不冻结）。
    # 留空 = 不启用第二网络源（行为=与本地存量交叉）。
    "cross_check": "",
}

# PL5 配置
PL5_CONFIG: dict[str, Any] = {
    "positions": ["wan", "qian", "bai", "shi", "ge"],
    "history_length": 1000,  # 历史数据长度
    "feature_window": 30,  # 特征窗口大小
    "prediction_window": 5,  # 预测窗口大小
}


def setup_logging(name: str) -> logging.Logger:
    """设置日志"""
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)

    # 如果已有处理器，不再添加
    if not logger.handlers:
        # 控制台处理器
        # [O-16 方案B] 裸 StreamHandler() 默认绑定 sys.stderr，在 Windows 上走 cp936，
        # 与 launcher 以 utf-8 重定向的 daily_cycle_run_*.log 混编码共存 → 显式包装 UTF-8。
        # 仅影响 handler 绑定的流；不改 logger 名 / propagate / formatter / level / handler 数量。
        _stream = sys.stderr
        if hasattr(sys.stderr, "buffer"):
            _stream = io.TextIOWrapper(
                sys.stderr.buffer,
                encoding="utf-8",
                errors="replace",
                line_buffering=True,
            )
        console_handler = logging.StreamHandler(_stream)
        console_handler.setLevel(logging.INFO)

        # 格式化器
        formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
        console_handler.setFormatter(formatter)

        logger.addHandler(console_handler)

    return logger
