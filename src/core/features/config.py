"""
特征工程模块配置
"""

import io
import logging
import sys
from pathlib import Path

# 项目根目录：src/core/features/config.py 上溯 4 级（与 data/config.py 同规范）
# 修复 P1-1：原为 3 级导致 ROOT_DIR=F:/PL5/src，特征配置被分裂到 src/models/
ROOT_DIR = Path(__file__).parent.parent.parent.parent

# 数据目录配置
PROCESSED_DATA_DIR = ROOT_DIR / "data" / "processed"

# 模型目录（统一指向项目根 models/，与 src/core/config.py 一致）
MODELS_DIR = ROOT_DIR / "models"

# 历史 ROOT_DIR 层级错误期间形成的旧目录（feature_config_v9.json /
# feature_importance_v9_*.pkl 曾存于此）。仅用于读取回退，不再向其写入。
# 【2026-09-19 T-2 方案A】feature_importance_v9_*.pkl 全仓无生产消费方，rfe/契约锁
# 路径不产出 importance —— models/ 下空则跳写(b33867c)、58B 空文件已清理(backups/ 留档)；
# 本目录 4 个历史空文件(v8_rfe/v8_model_based/v9_all/v9_model_based)按拍板保留未动，
# v9_lightgbm.pkl(8.9KB, 2026-07-20) 为唯一含真实 importance 的历史产物。
LEGACY_MODELS_DIR = ROOT_DIR / "src" / "models"


def find_model_file(filename: str) -> Path:
    """只读查找：先查规范目录 models/，再查历史目录 src/models/。

    仅供读取路径使用；写路径必须显式使用 MODELS_DIR（规范化落点）。
    两处都不存在时返回规范路径（供报错信息使用）。
    """
    canonical = MODELS_DIR / filename
    if canonical.exists():
        return canonical
    legacy = LEGACY_MODELS_DIR / filename
    if legacy.exists():
        return legacy
    return canonical

# 确保目录存在（仅规范目录；历史目录不再创建）
PROCESSED_DATA_DIR.mkdir(exist_ok=True, parents=True)
MODELS_DIR.mkdir(exist_ok=True, parents=True)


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
