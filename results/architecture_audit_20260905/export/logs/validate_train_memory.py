# -*- coding: utf-8 -*-
"""
PL5 训练内存安全验证脚本（小样本）
目的：在禁用并行的环境下，用真实数据小切片跑通训练主路径（特征工程 -> fit），
     监测峰值工作集内存，确认不会 OOM，且代码路径可正常完成。
注意：monkeypatch 了 save_models，避免覆盖线上模型。
"""

import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes

# ===== 内存安全模式：禁用并行 =====
os.environ["LOKY_MAX_CPU_COUNT"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"

sys.path.insert(0, r"F:\PL5")


# ---------- Windows 工作集内存监控 ----------
class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def get_rss():
    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(pmc), ctypes.sizeof(pmc)
    )
    return pmc.WorkingSetSize


peak = {"rss": 0, "done": False}


def _monitor():
    while not peak["done"]:
        try:
            peak["rss"] = max(peak["rss"], get_rss())
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] logs/validate_train_memory.py:L58 in _monitor: Exception 异常被静默吞掉，已留痕', exc_info=True)
            pass
        time.sleep(0.3)


mt = threading.Thread(target=_monitor, daemon=True)
mt.start()

N = 1000  # 小样本切片行数


def mb(x):
    return x / 1024.0 / 1024.0


print("=" * 70)
print(
    f"[validate] 内存安全模式验证 | LOKY_MAX_CPU_COUNT={os.environ['LOKY_MAX_CPU_COUNT']} OMP_NUM_THREADS={os.environ['OMP_NUM_THREADS']}"
)
print(f"[validate] 小样本行数 N={N}")
print(f"[validate] 启动 RSS={mb(get_rss()):.1f} MB")
print("=" * 70)

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
import logging
from src.core.models.enhanced_predictor import EnhancedPL5Predictor

t0 = time.time()
collector = PL5DataCollector()
df_full = collector.update_data()
print(f"[validate] 全量数据 {len(df_full)} 行; 切片使用最后 {N} 行")
df = df_full.tail(N).reset_index(drop=True)


# 关键：不要覆盖线上模型
def safe_save(self, *a, **k):
    print(
        f"[validate] save_models 已跳过（不覆盖线上模型），路径本应写入: {getattr(self, 'model_dir', '?')}"
    )


EnhancedPL5Predictor.save_models = safe_save

t_fe = time.time()
engineer = FeatureEngineer()
df_features = engineer.extract_all_features(df, select_top=None)
print(
    f"[validate] 特征工程完成 耗时={time.time()-t_fe:.1f}s shape={df_features.shape} RSS={mb(get_rss()):.1f}MB"
)
feature_cols = [
    c
    for c in df_features.columns
    if c not in ["date", "period", "full_number", "parse_line", "wan", "qian", "bai", "shi", "ge"]
]

pred = EnhancedPL5Predictor()
try:
    pred.load_models()  # 只读，安全
    print("[validate] 已加载旧模型用于对比（只读）")
except Exception as e:
    print(f"[validate] load_models 提示（忽略）: {e}")

t_fit = time.time()
pred.fit(df_features, feature_cols, parallel=True)
print(f"[validate] FIT 完成 耗时={time.time()-t_fit:.1f}s RSS={mb(get_rss()):.1f}MB")

# 触发（已被 monkeypatch 为 no-op）
try:
    pred.save_models()
except Exception as e:
    print(f"[validate] save 跳过: {e}")

peak["done"] = True
mt.join(timeout=2)
print("=" * 70)
print(f"[validate] 峰值工作集内存 PEAK_RSS = {mb(peak['rss']):.1f} MB")
print(f"[validate] 系统总内存约 7907 MB; 当前可用约 {mb(get_rss())}: 仅供参考")
print(f"[validate] 总耗时 {time.time()-t0:.1f}s")
print("[validate] RESULT: 训练主路径在内存安全模式下完成，无 OOM/被杀")
print("=" * 70)
