"""
核心配置模块 V8.0
兼容旧版本的配置导入
"""

import io
import logging
import sys
from pathlib import Path
from typing import Any

# 项目根目录：src/core/config_v8.py 上溯 3 级 = F:/PL5（同为 src/core/ 下的 config.py 同规范）
# 【P1-修复】原为 2 级导致 ROOT_DIR=F:/PL5/src，MODELS_DIR 误落 src/models，
# 与训练/预测主链路（根 models/）形成目录分裂。
# 注意：本文件与 src/core/config.py 同目录，层级数与 data/features 子目录不同（那些为 4 级）。
ROOT_DIR = Path(__file__).parent.parent.parent

# 数据目录配置（统一指向根 data/，与 src/core/data/config.py 一致）
RAW_DATA_DIR = ROOT_DIR / "data" / "raw"
PROCESSED_DATA_DIR = ROOT_DIR / "data" / "processed"

# 模型目录
MODELS_DIR = ROOT_DIR / "models"

# 结果目录
RESULTS_DIR = ROOT_DIR / "results"

# 确保目录存在
RAW_DATA_DIR.mkdir(exist_ok=True, parents=True)
PROCESSED_DATA_DIR.mkdir(exist_ok=True, parents=True)
MODELS_DIR.mkdir(exist_ok=True, parents=True)
RESULTS_DIR.mkdir(exist_ok=True, parents=True)

# 数据源配置
DATA_SOURCES: dict[str, str] = {
    "lecai": "https://data.17500.cn/pl5_asc.txt",
    "local": str(RAW_DATA_DIR / "pl5_history.txt"),
}

# PL5 配置
PL5_CONFIG: dict[str, Any] = {
    "positions": ["wan", "qian", "bai", "shi", "ge"],
    "history_length": 1000,  # 历史数据长度
    "feature_window": 30,  # 特征窗口大小
    "prediction_window": 5,  # 预测窗口大小
}

# 模型配置
MODEL_CONFIG: dict[str, Any] = {
    "hmm": {"n_states": 4, "n_iter": 100},
    "copula": {"family": "gaussian"},
    "bsts": {"n_iter": 1000, "burn": 100},
    "evm": {"threshold": 9.0},
}

# 训练配置
TRAINING_CONFIG: dict[str, Any] = {"test_size": 0.2, "random_state": 42, "n_splits": 5}

# 特征配置
FEATURE_CONFIG: dict[str, Any] = {
    "volatility_range": True,
    "markov": True,
    "fourier": True,
    "extreme": True,
    "pattern": True,
    "momentum": True,
}


def setup_logging(name: str) -> logging.Logger:
    """设置日志"""
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)

    # 如果已有处理器，不再添加
    if not logger.handlers:
        # 控制台处理器
        # [O-16 方案B·2026-09-25] 裸 StreamHandler() 默认绑定 sys.stderr，在 Windows 上
        # 走 cp936，与 launcher 以 utf-8 重定向的 daily_cycle_run_*.log 混编码共存 →
        # 显式包装 UTF-8（与 src/core/features/config.py 修复完全同款）。
        # 仅影响 handler 绑定的流；不改 logger 名 / propagate / formatter / level。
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
