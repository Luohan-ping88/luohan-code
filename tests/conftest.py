"""
PL5系统测试配置和共享夹具
提供测试数据生成、mock对象和通用测试工具
"""

import importlib
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import warnings
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

# 添加项目根目录到Python路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# 测试数据目录
TEST_DATA_DIR = project_root / "tests" / "fixtures"
TEST_DATA_DIR.mkdir(exist_ok=True)

# ═══════════════════════════════════════════════════════════════
# 【2026-10-28 T02】融合仲裁台账会话级重定向（收集期即生效，早于一切 fixture）。
#
# 背景：`enhanced_predictor._resolve_fusion_weights`（P0-1）在有可用锚时会写
#   `logs/fusion_weight_arbitration_<cycle>.jsonl`。本仓有 20+ 处用例真实调用
#   `predict()`（tests/e2e/test_full_pipeline.py:143/223/354/433/495、
#   tests/integration/test_*.py 等），其中带 `model_weights=` 的调用会命中显式锚
#   ⇒ 新增一个生产文件 ⇒ O-8「生产零写入」哨兵计入 hard 项
#   （conftest.py:1057 `session.testsfailed += len(hard)`）⇒ pytest 退出码非 0
#   ⇒ 22:45 审计门 P3 失败 ⇒ GATE_BLOCK（爆炸半径 ≈23 小时一轮）。
#
# 处置：会话级把台账目录指向临时目录（绝对路径；`ArbitrationLedger.path` 用
#   `Path` 拼接，绝对路径直接取胜）。**保留仲裁层开启**（不设 PL5_FUSION_ARB=0），
#   以便真实 predict 路径也被覆盖；`tests/test_fusion_arbitration.py` 另用
#   tmp_path 显式注入 cfg，两处互补。
# ═══════════════════════════════════════════════════════════════
_FUSION_LEDGER_SANDBOX = tempfile.mkdtemp(prefix="pl5_fusion_ledger_")
os.environ.setdefault("PL5_FUSION_LEDGER_DIR", _FUSION_LEDGER_SANDBOX)

# 【M1-06 2026-11-13】生产配置已开启逐模型概率台账；测试强设关闭并重定向（⛔ 不用
# setdefault：外部预设 =1 或 DIR 指向生产路径会使沙箱失效，触发 O-8 哨兵）。
_MODEL_PROBS_LEDGER_SANDBOX = tempfile.mkdtemp(prefix="pl5_model_probs_ledger_")
os.environ["PL5_MODEL_PROBS_LEDGER"] = "0"
os.environ["PL5_MODEL_PROBS_LEDGER_DIR"] = _MODEL_PROBS_LEDGER_SANDBOX

# ═══════════════════════════════════════════════════════════════
# 【2026-10-14 修复 / 2026-11-30 收口】收集期生产写入：
# tests/test_feature_engineering.py 不是测试文件，而是无断言的遗留独立脚本
# （顶层直接执行 collector.update_data()），pytest 收集阶段导入它时早于所有 fixture，
# O-8 隔离够不着，会真实改写 data/、models/、health/ 6 个文件。
# 2026-11-30 已迁至 scripts/smoke_feature_engineering.py（需显式
# PL5_ALLOW_PRODUCTION_WRITE=1），tests/ 下不再存在任何收集期写生产的脚本，
# 因此无需 collect_ignore（显式传入旧路径也不会再污染）。

# 忽略警告
warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", category=FutureWarning)


# ═══════════════════════════════════════════════════════════════
# 测试数据生成器
# ═══════════════════════════════════════════════════════════════


class TestDataGenerator:
    """测试数据生成器 - 提供各种测试数据集"""

    POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

    @staticmethod
    def generate_pl5_sequence(
        n_records: int = 100, start_period: int = 2026001, add_noise: bool = False, seed: int = 42
    ) -> pd.DataFrame:
        """生成PL5序列数据"""
        np.random.seed(seed)
        periods = [str(start_period + i) for i in range(n_records)]

        data = {
            "period": periods,
            "wan": np.random.randint(0, 10, n_records),
            "qian": np.random.randint(0, 10, n_records),
            "bai": np.random.randint(0, 10, n_records),
            "shi": np.random.randint(0, 10, n_records),
            "ge": np.random.randint(0, 10, n_records),
        }

        df = pd.DataFrame(data)
        df["full_number"] = (
            df["wan"].astype(str)
            + df["qian"].astype(str)
            + df["bai"].astype(str)
            + df["shi"].astype(str)
            + df["ge"].astype(str)
        )

        if add_noise:
            # 添加一些模式
            for i in range(1, n_records):
                if np.random.random() < 0.3:  # 30%概率延续趋势
                    for pos in TestDataGenerator.POSITIONS:
                        df.loc[i, pos] = (df.loc[i - 1, pos] + np.random.randint(-1, 2)) % 10

        return df

    @staticmethod
    def generate_features(
        n_samples: int = 100, n_features: int = 50, seed: int = 42
    ) -> pd.DataFrame:
        """生成特征数据"""
        np.random.seed(seed)

        features = pd.DataFrame(
            np.random.randn(n_samples, n_features),
            columns=[f"feature_{i}" for i in range(n_features)],
        )

        # 添加目标变量
        for pos in TestDataGenerator.POSITIONS:
            features[pos] = np.random.randint(0, 10, n_samples)

        return features

    @staticmethod
    def generate_raw_text_data(n_records: int = 50) -> str:
        """生成原始文本格式的PL5数据"""
        lines = []
        start_period = 2026001

        for i in range(n_records):
            period = start_period + i
            date = f"2026-{((i % 12) + 1):02d}-{(i % 28) + 1:02d}"
            wan = np.random.randint(0, 10)
            qian = np.random.randint(0, 10)
            bai = np.random.randint(0, 10)
            shi = np.random.randint(0, 10)
            ge = np.random.randint(0, 10)

            line = f"{period} {date} {wan} {qian} {bai} {shi} {ge} {wan}{qian}{bai}{shi}{ge}"
            lines.append(line)

        return "\n".join(lines)

    @staticmethod
    def generate_invalid_data(invalid_type: str = "mixed") -> pd.DataFrame:
        """生成包含各种问题的无效数据"""
        np.random.seed(42)
        n = 20

        # 【修复】使用原生 list 而非 numpy 数组：numpy 定长数组无法原地赋 None/混合类型，
        # 旧实现 data["wan"][5] = None 会抛 TypeError。改为 list 允许插入缺失/越界值。
        data = {
            "period": [f"2026{i:03d}" for i in range(n)],
            "wan": np.random.randint(0, 10, n).tolist(),
            "qian": np.random.randint(0, 10, n).tolist(),
            "bai": np.random.randint(0, 10, n).tolist(),
            "shi": np.random.randint(0, 10, n).tolist(),
            "ge": np.random.randint(0, 10, n).tolist(),
        }

        if invalid_type in ("missing", "mixed"):
            # 添加缺失值
            data["wan"][5] = None
            data["qian"][10] = np.nan

        if invalid_type in ("out_of_range", "mixed"):
            # 添加超出范围的值
            data["bai"][3] = 15
            data["shi"][7] = -1

        if invalid_type in ("invalid_period", "mixed"):
            # 添加无效期号
            data["period"][2] = "invalid"
            data["period"][8] = ""

        if invalid_type in ("duplicates", "mixed"):
            # 添加重复期号
            data["period"][15] = data["period"][14]

        return pd.DataFrame(data)


# ═══════════════════════════════════════════════════════════════
# Pytest Fixtures
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def sample_pl5_data():
    """创建样本PL5数据"""
    return TestDataGenerator.generate_pl5_sequence(n_records=50)


@pytest.fixture
def sample_large_dataset():
    """创建较大的样本数据集"""
    return TestDataGenerator.generate_pl5_sequence(n_records=500)


@pytest.fixture
def sample_invalid_data():
    """创建包含问题的样本数据"""
    return TestDataGenerator.generate_invalid_data(invalid_type="mixed")


@pytest.fixture
def sample_duplicate_data():
    """创建包含重复数据的样本"""
    df = TestDataGenerator.generate_pl5_sequence(n_records=20)
    # 添加重复行
    duplicate = df.iloc[5:8].copy()
    return pd.concat([df, duplicate], ignore_index=True)


@pytest.fixture
def sample_feature_data():
    """创建样本特征数据"""
    return TestDataGenerator.generate_features(n_samples=100, n_features=50)


@pytest.fixture
def sample_raw_text():
    """创建样本原始文本数据"""
    return TestDataGenerator.generate_raw_text_data(n_records=30)


@pytest.fixture
def test_config():
    """测试配置"""
    return {
        "test_mode": True,
        "use_mock_data": True,
        "max_test_records": 100,
        "validation_level": "standard",
        "model_params": {"n_estimators": 10, "max_depth": 3, "random_state": 42},
    }


@pytest.fixture(scope="session")
def test_logger():
    """测试日志器"""
    import logging

    logger = logging.getLogger("test")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        # [O-16 方案B·2026-09-25] UTF-8 包装，避免 Windows cp936 控制台/重定向混编码；
        # pytest 捕获模式下 sys.stderr 可能无 .buffer，此时沿用原流。
        _stream = sys.stderr
        if hasattr(sys.stderr, "buffer"):
            _stream = io.TextIOWrapper(
                sys.stderr.buffer, encoding="utf-8", errors="replace", line_buffering=True
            )
        handler = logging.StreamHandler(_stream)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        logger.addHandler(handler)
    return logger


@pytest.fixture
def temp_directory():
    """创建临时目录"""
    temp_dir = tempfile.mkdtemp()
    yield Path(temp_dir)
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture
def mock_data_collector():
    """创建Mock数据采集器"""
    collector = Mock()
    collector.fetch_from_network.return_value = TestDataGenerator.generate_raw_text_data(20)
    collector.load_local_data.return_value = TestDataGenerator.generate_pl5_sequence(20)
    collector.update_data.return_value = TestDataGenerator.generate_pl5_sequence(20)
    return collector


@pytest.fixture
def mock_feature_engineer():
    """创建Mock特征工程器"""
    engineer = Mock()
    engineer.extract_all_features.return_value = TestDataGenerator.generate_features(50, 30)
    return engineer


@pytest.fixture
def mock_predictor():
    """创建Mock预测器"""
    predictor = Mock()
    predictor.predict.return_value = {
        "wan": {"top_k": [1, 2, 3, 4, 5], "probabilities": [0.2, 0.15, 0.12, 0.1, 0.08]},
        "qian": {"top_k": [2, 3, 4, 5, 6], "probabilities": [0.18, 0.16, 0.14, 0.12, 0.1]},
        "bai": {"top_k": [3, 4, 5, 6, 7], "probabilities": [0.22, 0.18, 0.15, 0.12, 0.1]},
        "shi": {"top_k": [4, 5, 6, 7, 8], "probabilities": [0.2, 0.17, 0.15, 0.13, 0.11]},
        "ge": {"top_k": [5, 6, 7, 8, 9], "probabilities": [0.19, 0.17, 0.16, 0.14, 0.12]},
    }
    return predictor


# ═══════════════════════════════════════════════════════════════
# 测试标记
# ═══════════════════════════════════════════════════════════════


def pytest_configure(config):
    """配置pytest标记"""
    config.addinivalue_line("markers", "slow: 慢速测试（需要较长时间）")
    config.addinivalue_line("markers", "integration: 集成测试")
    config.addinivalue_line("markers", "performance: 性能测试")
    config.addinivalue_line("markers", "unit: 单元测试")
    config.addinivalue_line("markers", "data: 数据相关测试")
    config.addinivalue_line("markers", "model: 模型相关测试")
    config.addinivalue_line("markers", "validation: 验证测试")
    config.addinivalue_line("markers", "e2e: 端到端测试")


# ═══════════════════════════════════════════════════════════════
# 【O-8 台账清源】生产写路径全局隔离 + 防回归哨兵
#   2026-09-14 初版；2026-09-27 台账污染事故后重写。
#   事故留档：backups/20260927_pollution/
# ═══════════════════════════════════════════════════════════════

_LOGGER = logging.getLogger("tests.conftest")

# ---------------------------------------------------------------------------
# 隔离目标模块清单（显式登记，不依赖反射猜度）
# ---------------------------------------------------------------------------
# 选取标准：模块内存在 **写** 向生产根目录（logs/ models/ data/ health/）的路径常量。
# 写/读角色按调用语境静态判定（出现 open( / write_text / atomic_write_json / to_csv
# 等写调用即判为写路径）；凡判为「读生产记录作为输入」的常量，一律走下方
# ISOLATION_EXEMPT_CONSTANTS 显式豁免，不得默默跳过。
#
# 刻意 **不** 登记 src.core.config / config_v8 / data.config / features.config：
# 它们定义的是生产根目录本身（MODELS_DIR / LOGS_DIR / DATA_DIR …），重定向这些
# 别名会把整个进程的文件系统视图扭向沙盒，属过度隔离。
ISOLATION_TARGET_MODULES: tuple[str, ...] = (
    # —— 自学习 / 指导 / 健康观测（2026-09-14 既有）
    "src.core.self_learning",
    "src.core.self_learn_guidance.guidance_bridge",
    "src.core.self_learn_guidance.process_governance",
    "src.core.learning.experience_replay",
    "src.core.self_learn_health",
    "src.core.self_learn_health.paths",
    # —— 2026-09-27 污染事故补录（逐条对应当日实测被写文件）
    # card_ledger：方向卡台账的真正写入者（与桥同名的 _LEDGER_DIR 是另一份常量，
    #   漏登记它 -> logs/direction_cards/* 被 20 张 DC-20260927-* 合成卡覆写）
    "src.core.self_learn_guidance.card_ledger",
    # analysis 族：状态/台账写盘（00:16 批次实测被写）
    "src.core.analysis.polarization_state",
    "src.core.analysis.direction_arbiter",
    "src.core.analysis.regime_exploiter",
    "src.core.analysis.structural_break_monitor",
    "src.core.analysis.changepoint_ledger",
    "src.core.analysis.iid_breakout_monitor",
    "src.core.analysis.local_state_kinetics",
    # 【2026-10-25 审计退役同步】src.core.analysis.structural_dynamics 已按
    # config/module_archive_overrides.yaml 退役（归档 _archive/auto_20261025/，
    # 依据「无任何 exact import」）。此处若继续登记，L1 清单完整性断言
    # （test_isolation_target_module_importable）会在导入期 ModuleNotFoundError，
    # 而该测试本身属于 PYTEST_CRITICAL_FILES 硬门 -> 22:45 审计必红。
    # 恢复口径：模块恢复后再登记回本清单。
    # adaptive 族：00:32 批次实测被写（adaptive_lr / drift_* / super_learning /
    #   self_evolution_log / strategy_adaptor* / strategy_combo_weights）
    "src.core.adaptive.adaptive_lr",
    "src.core.adaptive.drift_detector",
    "src.core.adaptive.super_learning",
    "src.core.adaptive.engine",
    "src.core.adaptive.strategy_adaptor",
    "src.core.adaptive.regime_router",
    "src.core.adaptive.signal_gate",
    "src.core.adaptive.orientation_head",
    # features / feedback / models：掩码锁、消融输出、反馈历史、校准态
    "src.core.features.decorrelate",
    "src.core.features.feature_version_manager",
    "src.core.features.group_ablation",
    "src.core.feedback_learning",
    "src.core.models.conformal_set_builder",
    "src.core.models.online_regret_weights",
    # 平台层：实例属性型写路径（见 _isolate_instance_attributes，反射够不到的那半）
    "src.core.data.collector",
    "src.core.utils.error_handler",
    # —— 2026-10-14 补录：OC 运行期埋点（oc_runtime）默认写 logs/oc_bus_runtime.jsonl。
    #   事故实证：test_o77 经 execute_with_retry 触发 _oc_emit_span ⇒ 6 条 span 落生产；
    #   该模块常量原名 _RUNTIME_BUS/_RUNTIME_DEGRADED_LOG 不匹配 _PATH/_DIR/_FILE 反射
    #   后缀 ⇒ 漏网。已改名 _RUNTIME_BUS_PATH/_RUNTIME_DEGRADED_LOG_PATH 并登记本清单。
    "src.core.observability.oc_runtime",
    # —— 2026-10-14 全量实测 11 项生产写入的收口（逐条对应当日 HARD 清单）：
    #   交叉校验报告 data/quality/cross_validation_report.json（REPORT_PATH 写）
    "src.core.data.cross_validator",
    #   熵漂移状态/历史 logs/entropy_drift_{state.json,history.jsonl}
    "src.core.monitor.entropy_drift_monitor",
    #   滚动窗知识库 logs/review_kb/rolling_window.json（_OUT→_OUT_PATH 改名 + 默认值解绑）
    "src.research.rolling_window_monitor",
    #   用户库 data/users.db（DATABASE_PATH 建表即写）
    "src.ai.users",
    # —— 2026-10-17 补录：LBSC M1 供给层双账本（logs/lbsc_supply_ledger.jsonl /
    #   logs/lbsc_quota_ledger.jsonl）。两模块的路径常量均已按 _PATH 后缀命名，
    #   登记后哨兵反射可隔离；测试侧仍一律显式注入 tmp 路径（双保险）。
    "src.core.self_learn_guidance.supply_contract",
    "src.core.self_learn_guidance.compute_quota",
    "src.core.self_learn_guidance.supply_controller",
    # —— 2026-10-19 补录：OC Decision Core（A1/A2）+ 大范围探索引擎（A4）。
    #   oc_decision 写 logs/oc_decisions/<date>.jsonl + models/observability_center_decisions.json
    #   + hypotheses.json；oc_exploration 写 logs/oc_decisions/genomes.json。
    #   两模块路径常量均已按 _PATH 后缀命名；测试侧仍显式注入 tmp 路径（双保险）。
    "src.core.observability.oc_decision",
    "src.core.observability.oc_exploration",
    # —— 2026-10-19 补录：影子赛道注册表（A3 越狱层启用 observe 后首次暴露）。
    #   事故实证：config/shadow_gate_config.json 启用 observe 后，
    #   tests/unit -k signal_gate 触发 shadow_propose ⇒ 真实写生产
    #   models/shadow_tracks.json（该模块 _DEFAULT_PATH 未登记，反射够不到）。
    #   observe 启用前 is_shadow_enabled 恒 False 故从不触发，属「启用才暴露」型漏网。
    "src.core.analysis.shadow_track_registry",
    # —— 2026-10-19 补录：shadow→hypothesis 桥 + genome 离线回放器（深审缺口②③）。
    #   oc_shadow_to_hypothesis 读 models/shadow_tracks.json（只读，但登记后哨兵
    #   连读路径一并重定向，测试彻底零生产接触）；oc_genome_replay 读
    #   logs/oc_bus_runtime.jsonl + 写 logs/oc_decisions/genomes.json。
    #   两模块路径常量均已按 _PATH 后缀命名；测试侧仍显式注入 tmp 路径（双保险）。
    "src.core.observability.oc_shadow_to_hypothesis",
    "src.core.observability.oc_genome_replay",
    # —— 2026-10-19 补录：super_learning（侧供消费端测试触发「启用才暴露」型漏网）。
    #   事故实证：test_oc_side_channel 调 evaluate() ⇒ _save_state 真实写生产
    #   models/super_learning_state.json（15:05 mtime，history 被追加 cycle=unknown
    #   测试条目）。_STATE_PATH 全大写 + _PATH 后缀满足反射规则，登记后隔离。
    "src.core.adaptive.super_learning",
    # —— 2026-10-27 补录：统一告警中心（O-112 事故实证，**测试直写生产台账**）。
    #   事故链：tests/unit/test_restart_cap.py:138/158 真实调用
    #   `guard._maybe_restart("unit-test")` 走「配额耗尽」分支
    #   ⇒ pl5_guard.py:434-443 `raise_alert("critical","pl5_guard",
    #      "restart cap (6) reached today; pipeline not restarted", dedup_key="restart_cap")`
    #   ⇒ 直写生产 models/alert_state.json。实测 2026-10-27T08:07:25 首现，
    #   15:00:28 跑该用例时**再次现形**（count 从 0 回到 1）。
    #   后果不是"多一条日志"：该条 critical 经 health_aggregator 计入
    #   `by_sev['critical']` ⇒ critical_reasons=['critical_alerts=1'] ⇒
    #   overall=critical ⇒ cycle_invariants 的 `no_active_critical_alert` /
    #   `system_health_not_critical` 双红，且每跑一次 P3 pytest（含 22:45 审计）
    #   就重置一次，**人工清理无效**。
    #   隔离可行的前提是 AlertCenter 的默认参数已改掉（O-112：原
    #   `path: Path = STATE_PATH` 在定义期绑死，patch 常量对实例无效），
    #   且 get_alert_center() 在路径变化时重建单例 —— 两处均已修。
    "src.core.monitoring.alert_center",
    # —— 2026-10-27 补录：模型退化登记（U7）。
    #   本模块只**读** prediction_history/processed CSV，写只有一个入口
    #   `write_report()` → logs/model_degeneracy.json。目前无用例调用它，
    #   但按 O-8 纵深防御，把 `HISTORY_PATH`/`REPORT_PATH` 一并重定向到沙箱，
    #   避免将来有人在用例里直接调 write_report() 又污染生产。
    "src.core.monitoring.model_degeneracy",
    # —— 2026-11-13 M1-06 实验框架补录（⚠ 有效度实测：6 条里仅 1 条真被重定向）。
    #   isolate_module_paths() 只 patch「名字以 _PATH/_DIR/_FILE 结尾 **且** 解析值落在
    #   production_roots()=(logs, models, data, health) 下」的大写常量。逐模块实况：
    #     · model_probs_ledger.DEFAULT_DIR → logs/... 命中双条件 ⇒ **真重定向**（唯一有效项）；
    #     · lockbox.DEFAULT_LOCKBOX_DIR → 命中 _DIR，但 experiments/ 不在 production_roots
    #       ⇒ 不 patch；且本模块只有只读函数（load_*/lockbox_periods/is_locked/assert_unlocked），
    #       当前无写面，登记以备将来；
    #     · experiment_registry.DEFAULT_REGISTRY → 名尾 _REGISTRY 不命中后缀，**且** config/
    #       不在 production_roots ⇒ 双重挡死。⛔ 遗留：config/ 属 SENTINEL_WATCH_ROOTS 却不可
    #       重定向，将来若有用例不带 path= 调 append_experiment() 即写生产 config/ 触发 O-8 硬
    #       失败。当前零暴露（全部调用点显式传 path）。登记见 oplock 台账 §7.3 P1；
    #       ⛔⛔ 第三层（决定性，2026-11-13 11:0x 实测）：即便上面两道门都放开也**依然无效** ——
    #       `load_registry` / `append_experiment` 的 path 默认值在 **def 期绑定**
    #       （`__defaults__[0] is DEFAULT_REGISTRY` 恒成立；改模块属性后默认值仍指生产路径）。
    #       ⇒ 本文件内无解，须「模块改调用期解析（path=None → path or DEFAULT_REGISTRY）」
    #       **加**「门禁侧定点放行」两点同改，属专项（台账 §7.3 P1-R）。⛔ 勿在此加一条
    #       ISOLATION_TARGET_MODULES 就以为修好了。
    #     · exclusion_metrics / archive_dataset / probability_calibration → 无路径常量，登记以备将来。
    "src.core.evaluation.lockbox",
    "src.core.evaluation.experiment_registry",
    "src.core.evaluation.exclusion_metrics",
    "src.core.evaluation.archive_dataset",
    "src.core.models.model_probs_ledger",
    "src.core.models.probability_calibration",
    # —— 2026-11-30 补录：配置/运行态分离层。
    #   调度器 save_config() 不再回写 config/，改写入 data/runtime/*.overrides.json；
    #   DEFAULT_RUNTIME_DIR 以 _DIR 结尾且落在 data/ 下，登记后哨兵反射可重定向，
    #   保证实例化 AutoSchedulerV8 的测试仍零生产写入。
    "src.core.runtime_config",
    # —— 2026-12-22 补录：阶段预算与心跳（P2-1）。
    #   stage_budget.STATE_PATH → models/stage_budget_state.json，名尾 _PATH 且落在 models/
    #   ⇒ 命中双条件会被反射重定向；登记是为了「登记并校验存在性」的可读性，
    #   同时防止将来 STATE_PATH 改名后静默失去隔离。
    "src.core.utils.stage_budget",
)

# ---------------------------------------------------------------------------
# 反射规则
# ---------------------------------------------------------------------------
# 事故前规则为 ``startswith("_") and endswith(("_PATH", "_DIR"))``，两处漏：
#   1) 漏 ``_FILE`` 后缀 -> merit_ledger.json 等蹈袭；
#   2) 强制下划线前缀 -> 无前缀的 ``EXPERIENCE_REPLAY_POLICY_PATH`` / ``MASK_PATH``
#      / ``STRATEGIC_*_PATH`` 一类一律漏。
# 现规则：任意大小写常量名以 ``_PATH`` / ``_DIR`` / ``_FILE`` 结尾，且其解析值落在
# 生产根目录下 -> 重定向。不再要求下划线前缀。
ISOLATION_PATH_SUFFIXES: tuple[str, ...] = ("_PATH", "_DIR", "_FILE")

# ---------------------------------------------------------------------------
# 只读角色豁免（每个豁免必须写清理由，防回归测试会逐个校验 key 的存在性）
# ---------------------------------------------------------------------------
ISOLATION_EXEMPT_CONSTANTS: dict[str, str] = {
    # 经验回放的「输入」记录：既有测试以真实 prediction_records / training_records
    # 作为 merit / counterfactual 归账的输入数据源。重定向它们会抽空既有回放样本
    # 集（空样本 -> 统计口径与断言语义双双变化），故保留生产只读身份；其对应的写
    # 产物 _MERIT_FILE / counterfactual 台账仍被隔离。
    "src.core.learning.experience_replay._TRAINING_FILE": (
        "读角色豁免：training_records.jsonl 在既有用例中是被读取的输入样本源，"
        "重定向会让回放样本数归零、改变既有断言语义。"
    ),
    "src.core.learning.experience_replay._PREDICTION_FILE": (
        "读角色豁免：prediction_records.jsonl 是 merit_ledger 的唯一真实输入，"
        "既有长窗统计用例依赖其完整历史；一旦隔离，派生台账会从 370 行退化为 0 行。"
    ),
    # 自学习健康包的配置指针：load_config 只「读」生产 scheduler_config_v8.json
    # （config/ 不属生产台账/模型状态，无测试可写状态），重定向会让配置加载
    # 失败或语义漂移。反射按 _PATH 后缀命中它属误伤，此处显式豁免。
    "src.core.self_learn_health._CONFIG_PATH": (
        "读角色豁免：self_learn_health.load_config 只读生产 scheduler_config_v8.json，"
        "config/ 非台账目录、无写入方；隔离它只会破坏配置加载语义。"
    ),
    # 【2026-10-14 撤销豁免·豁免腐烂】原豁免理由为"读角色/测试自行重定向"，实测为误判：
    #   experience_replay.py:803 ``_path = Path(path) if path else EXPERIENCE_REPLAY_POLICY_PATH``
    #   是**写**路径（默认值时写生产 logs/experience_replay_policy.json，全量 HARD 实测命中）。
    #   显式传 path= 的用例不受影响（形参优先），故撤销豁免交给反射隔离。
    # d2 重估策略：只读 structural_break_state 作为能否重估的裁决输入，自身不落盘。
    "src.core.analysis.d2_reeval_policy.STRUCTURAL_BREAK_STATE_PATH": (
        "读角色豁免：本模块只读取该状态文件作为重估裁决输入，不写。"
    ),
}


def production_roots() -> tuple[Path, ...]:
    """生产根目录清单（隔离 / 哨兵的判定基准）。"""
    try:
        from src.core.config import DATA_DIR, LOGS_DIR, MODELS_DIR, ROOT_DIR

        return (LOGS_DIR, MODELS_DIR, DATA_DIR, ROOT_DIR / "health")
    except Exception:  # 边界统一捕获异常并按项目根相对推导（兜底，非生产链路）
        root = Path(__file__).parent.parent
        return (root / "logs", root / "models", root / "data", root / "health")


def _is_write_path_attr(name: str) -> bool:
    """常量名是否符合「写路径」命名。"""
    upper = name.upper()
    return name == upper and upper.endswith(ISOLATION_PATH_SUFFIXES)


def _resolves_under_production(value: Any) -> bool:
    """常量值是否落在生产根目录内（相对路径按项目根解析）。"""
    if not isinstance(value, (str, Path)):
        return False
    raw = str(value).strip()
    if not raw:
        return False
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = project_root / candidate
    try:
        resolved = candidate.resolve()
    except Exception:  # 边界统一捕获异常并按“非生产路径”处理（兜底）
        return False
    for root in production_roots():
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        return True
    return False


_ATTR_CACHE: dict[str, tuple[str, ...]] = {}


def _patchable_attrs(modname: str, mod: Any) -> tuple[str, ...]:
    """列出某模块应被重定向的常量名（带缓存，避免每用例重复反射）。"""
    cached = _ATTR_CACHE.get(modname)
    if cached is not None:
        return cached
    found: list[str] = []
    for attr in dir(mod):
        if not _is_write_path_attr(attr):
            continue
        if f"{modname}.{attr}" in ISOLATION_EXEMPT_CONSTANTS:
            continue
        try:
            current = getattr(mod, attr)
        except Exception:  # 属性访问出错（惰性/moduleproperty）-> 跳过
            continue
        if _resolves_under_production(current):
            found.append(attr)
    _ATTR_CACHE[modname] = tuple(found)
    return _ATTR_CACHE[modname]


def isolate_module_paths(sandbox: Path, monkeypatch: Any) -> dict[str, tuple[str, ...]]:
    """把清单内模块的写路径常量重定向到沙盒，返回实际重定向的 {模块: (常量,)}。"""
    import importlib

    applied: dict[str, tuple[str, ...]] = {}
    for modname in ISOLATION_TARGET_MODULES:
        try:
            mod = importlib.import_module(modname)
        except Exception as exc:  # 模块缺依赖等场景静默跳过，不影响其他测试
            _LOGGER.debug("[O-8] 隔离跳过模块 %s: %s", modname, exc)
            continue
        attrs = _patchable_attrs(modname, mod)
        for attr in attrs:
            monkeypatch.setattr(mod, attr, sandbox / attr, raising=False)
        if attrs:
            applied[modname] = attrs
    return applied


def isolate_instance_attributes(sandbox: Path, monkeypatch: Any) -> list[str]:
    """处理「实例属性型」写路径 —— 反射打不到的那半根因。

    事故实证：`DataVersionManager.version_file`（由 MODELS_DIR 派生，写在 __init__
    里）与 `ErrorLogger.log_dir`（单例实例属性）都不是模块级常量，把反射规则扩到
    ``_FILE`` 也救不回来，只能逐个兜底：

      1. ``ErrorLogger`` 是单例且 import 期已构造完成，后续 ``ErrorLogger()`` 复用
         同一实例 -> 补丁实例属性即可覆盖全部使用方。
      2. ``DataVersionManager`` / ``DataCollector`` 每实例重新派生路径 -> 包装
         ``__init__`` 在构造后原地重定向，既不改生产代码，也保留原有读路径语义
         （数据文件以真实内容做一次性种子复制，读行为不变，写落沙盒）。
    """
    applied: list[str] = []

    def _apply() -> None:
        """重放器：构造期与 importlib.reload 之后都能把「实例属性型」写路径按回沙盒。

        幂等性：单例/实例属性补丁重复设置无害；类 `__init__` 包装以 ``_o8_instance_isolation``
        标记去重（reload 会重建类对象 -> 标记随旧类消失 -> 新类重新包装）。
        """
        try:
            from src.core.utils.error_handler import error_logger

            err_dir = sandbox / "errors"
            err_dir.mkdir(parents=True, exist_ok=True)
            monkeypatch.setattr(error_logger, "log_dir", err_dir, raising=False)
            if "ErrorLogger.log_dir" not in applied:
                applied.append("ErrorLogger.log_dir")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            _LOGGER.debug("[O-8] ErrorLogger 隔离失败(跳过): %s", exc)

        # DataVersionManager：version_file / backup_dir 由 MODELS_DIR / RAW_DATA_DIR 在
        # __init__ 内派生 -> 包一层 __init__ 于构造后就地重定向。
        try:
            from src.core.data.collector import DataVersionManager

            if not getattr(DataVersionManager, "_o8_instance_isolation", False):
                original_dvm_init = DataVersionManager.__init__

                def _dvm_init(self: Any, *args: Any, **kwargs: Any) -> None:
                    original_dvm_init(self, *args, **kwargs)
                    self.version_file = sandbox / "data_files" / "data_version.json"
                    self.backup_dir = sandbox / "data_files" / "backups"
                    self.version_file.parent.mkdir(parents=True, exist_ok=True)
                    self.backup_dir.mkdir(parents=True, exist_ok=True)

                monkeypatch.setattr(DataVersionManager, "__init__", _dvm_init)
                monkeypatch.setattr(
                    DataVersionManager, "_o8_instance_isolation", True, raising=False
                )
                applied.append("DataVersionManager.version_file/backup_dir")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            _LOGGER.debug("[O-8] DataVersionManager 隔离失败(跳过): %s", exc)

        # PL5DataCollectorV8：raw_data_path / processed_data_path 同理，且身兼读写二重角色
        # -> 用真实数据做种子复制，保证「读」的语义不变、「写」落沙盒。
        try:
            from src.core.data.collector import PL5DataCollectorV8

            if not getattr(PL5DataCollectorV8, "_o8_instance_isolation", False):
                data_dir = sandbox / "data_files"
                data_dir.mkdir(parents=True, exist_ok=True)
                original_dc_init = PL5DataCollectorV8.__init__

                def _dc_init(self: Any, *args: Any, **kwargs: Any) -> None:
                    original_dc_init(self, *args, **kwargs)
                    self.raw_data_path = data_dir / "pl5_history.txt"
                    self.processed_data_path = data_dir / "pl5_processed.csv"
                    _seed_from_production(RAW_HISTORY_REL, Path(str(self.raw_data_path)))
                    _seed_from_production(PROCESSED_CSV_REL, Path(str(self.processed_data_path)))

                monkeypatch.setattr(PL5DataCollectorV8, "__init__", _dc_init)
                monkeypatch.setattr(
                    PL5DataCollectorV8, "_o8_instance_isolation", True, raising=False
                )
                applied.append("PL5DataCollectorV8.raw_data_path/processed_data_path")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            _LOGGER.debug("[O-8] PL5DataCollectorV8 隔离失败(跳过): %s", exc)

        # decorrelate：C6 健康台账现走模块常量 COND_HEALTH_PATH（已被反射重定向）；
        # 模块级 ROOT 作为二道兜底继续重定向（历史遗留的"函数内直接拼 ROOT"用法）。
        try:
            import src.core.features.decorrelate as decorrelate_mod

            monkeypatch.setattr(
                decorrelate_mod, "ROOT", sandbox / "decorrelate_root", raising=False
            )
            if "decorrelate.ROOT" not in applied:
                applied.append("decorrelate.ROOT")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            _LOGGER.debug("[O-8] decorrelate.ROOT 隔离失败(跳过): %s", exc)

    _apply()

    # ── 【2026-10-14 补·reload 韧性】────────────────────────────────────────
    # `importlib.reload(collector)` 会重建类对象，令上面的 __init__ 包装失效（新类不再被包）
    # ⇒ 生产路径复活。全量实测的三项 HARD（models/data_version.json、
    # data/raw/pl5_history.txt、data/raw/backups/pl5_backup.csv）均出自
    # tests/unit/test_data_collector.py::test_get_latest_period_no_data 的 reload。
    # 这里把 reload 包一层：重载清单内模块后立即重放隔离（`from importlib import reload`
    # 的调用点会在运行期取到本包装，无需改测试）。
    import importlib as _importlib

    _real_reload = _importlib.reload

    def _reload_with_rewrap(module: Any, *args: Any, **kwargs: Any) -> Any:
        result = _real_reload(module, *args, **kwargs)
        if getattr(module, "__name__", "") in ISOLATION_TARGET_MODULES:
            try:
                _apply()
            except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
                _LOGGER.debug("[O-8] reload 后重放隔离失败: %s", exc)
        return result

    monkeypatch.setattr(_importlib, "reload", _reload_with_rewrap)

    return applied


RAW_HISTORY_REL = "data/raw/pl5_history.txt"
PROCESSED_CSV_REL = "data/processed/pl5_processed.csv"


def _seed_from_production(rel_path: str, target: Path) -> None:
    """把生产数据文件复制一份到沙盒作种子（读行为等价，写不入生产）。"""
    try:
        source = project_root / rel_path
        if source.exists() and not target.exists():
            shutil.copy2(source, target)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.debug("[O-8] 数据种子复制失败(退化为空文件): %s", exc)


def isolate_logging_sink(session_dir: Path) -> list[str]:
    """把 PL5 根日志器的文件 sink 从生产 ``logs/system.log`` 挪到会话临时目录。

    【真正生效的手段是下面那个 ``_rebind()``，不是 ``SYSTEM_LOG`` 常量替换】
    机制差异必须分清（也是本函数历史上「看起来隔离了、实际没隔离」的根因）：

      * ``_rebind()``（主力）：遍历已存在的 logger，把**任何**落在生产根目录下的
        ``FileHandler`` 换成指向 ``session_dir`` 的沙盒等价 handler。它管的是
        **此刻已经挂上去**的 handler —— 也就是绝大多数情况下的真实来源。
      * ``SYSTEM_LOG`` 常量重定向（仅辅助）：``src.core.utils.logger`` 模块在
        ``_get_root_logger()`` **首次调用**时用模块常量 ``SYSTEM_LOG`` 现开
        ``SafeRotatingFileHandler``，之后**缓存进 ``_ROOT_LOGGER`` 且不再重读该常量**。
        所以常量重定向只对「此后再新建的 handler」有效，**对已缓存的
        ``_ROOT_LOGGER`` 完全无效**。历史实现之所以是死代码，还因为取模块的写法错了
        （见下方行内注释）；现已修正，但仍然只是辅助手段，不可当作主手段叙述。

    为什么必须在 **conftest 导入期**就动手：很多 src 模块在模块级就执行
    ``logger = get_logger(__name__)``，等到 autouse 夹具运行已经晚了 —— 那时生产
    ``system.log`` 早被打开。

    事故实证：2026-09-27 全量 pytest 期间 ``logs/system.log`` 被追加了
    ``test_operation`` / ``函数失败`` 等合成行，正是这条通道。

    Args:
        session_dir: 会话级临时目录（沙盒 sink 的落地处）。

    Returns:
        实际执行成功的重定向动作列表（供日志/断言核对）。
        ⚠ 只登记**校验通过**的动作：本列表是「隔离到底做了没有」的取证依据，
        报一个没真正发生的动作比不报更坏。
    """
    applied: list[str] = []
    target = session_dir / "system.log"
    try:
        # ⚠ 必须用 ``importlib.import_module`` 拿**模块对象**：
        # ``src/core/utils/__init__.py`` 里有 ``from .logger import logger``，包属性
        # ``src.core.utils.logger`` 已被遮蔽成 **Logger 对象** ⇒ 原先的
        # ``from src.core.utils import logger as pl5_logger`` 拿到的是 Logger，
        # ``pl5_logger.SYSTEM_LOG = target`` 只是往 Logger 上挂了个无关属性，
        # 模块常量分毫未变（实测仍为 ``logs\\system.log``），属**死代码**。
        pl5_logger = importlib.import_module("src.core.utils.logger")
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.debug("[O-8] 日志模块导入失败，跳过 sink 重定向: %s", exc)
        return applied

    try:
        pl5_logger.SYSTEM_LOG = target
        # 让 applied 不说谎：赋值后回读校验，真生效才登记（见 docstring Args/Returns）
        actual = getattr(pl5_logger, "SYSTEM_LOG", None)
        if actual == target:
            applied.append("logger.SYSTEM_LOG")
        else:
            _LOGGER.debug(
                "[O-8] SYSTEM_LOG 常量替换未生效，不登记动作（实际值=%r，期望=%r）",
                actual,
                target,
            )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.debug("[O-8] SYSTEM_LOG 常量替换失败: %s", exc)

    from logging.handlers import RotatingFileHandler

    def _rebind(bucket: logging.Logger) -> None:
        """把某个 logger 上任何指向生产根目录的文件 handler 换成沙盒等价 handler。

        匹配范围刻意放宽到「任何落在 logs/ models/ data/ health/ 下的文件 handler」，
        而不是只认 system.log：事故实测里新建 handler 的时机分散（有些模块在 import
        期、有些在用例体内惰性 import），逐个文件名去认是不稳定的。
        """
        for handler in list(bucket.handlers):
            base = getattr(handler, "baseFilename", None)
            if not base or not isinstance(handler, logging.FileHandler):
                continue
            candidate = Path(str(base))
            if not _resolves_under_production(candidate):
                continue
            replacement = RotatingFileHandler(
                session_dir / Path(str(base)).name,
                maxBytes=10 * 1024 * 1024,
                backupCount=1,
                encoding="utf-8",
            )
            replacement.setLevel(handler.level)
            replacement.setFormatter(handler.formatter)
            bucket.removeHandler(handler)
            bucket.addHandler(replacement)
            applied.append(f"rebind:{bucket.name or 'root'}->{candidate.name}")
            try:
                handler.close()
            except Exception:  # 边界统一捕获异常并忽略（句柄关闭失败不影响隔离）
                pass

    seen: set[str] = set()
    buckets: list[logging.Logger] = [
        getattr(pl5_logger, "_ROOT_LOGGER", None),
        logging.getLogger("PL5"),
        logging.getLogger(),
    ]
    # 事故实测：有些 logger（如 'src.core.data.collector'）会被业务代码挂上**自有**
    # handler，不挂在 PL5 / root 上；只扫这两个会漏。故把 loggerDict 全量纳入。
    for name, obj in logging.Logger.manager.loggerDict.items():
        if isinstance(obj, logging.Logger) and name not in seen:
            seen.add(name)
            buckets.append(obj)
    for bucket in buckets:
        if bucket is None:
            continue
        try:
            _rebind(bucket)
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            _LOGGER.debug("[O-8] 日志 handler 重定向失败: %s", exc)
    return applied


def _session_isolation_dir() -> Path:
    """会话级临时目录（放不能被 tmp_path 逐用例回收的共享 sink）。"""
    global _SESSION_DIR
    if _SESSION_DIR is None:
        _SESSION_DIR = Path(tempfile.mkdtemp(prefix="pl5_test_session_"))
        _LOGGER.debug("[O-8] 会话 sink 目录: %s", _SESSION_DIR)
    return _SESSION_DIR


_SESSION_DIR: Path | None = None

# conftest 的导入早于任何测试模块 —— 必须在此占位，否则 src 模块在 import 期
# 调用 get_logger() 时已经把生产 system.log 打开了。
isolate_logging_sink(_session_isolation_dir())


def pytest_runtest_call(item: Any) -> None:
    """每个用例体执行前再清扫一次日志 handler。

    为什么不只靠 autouse 夹具：夹具在 setup 阶段跑，而某些模块在**上一个用例体内**
    惰性 import 时才新建 handler；清扫时机放在用例体入口，能覆盖夹具跑完之后才出现
    的 handler（代价：一次 Dict 遍历，实测可忽略）。
    """
    try:
        isolate_logging_sink(_session_isolation_dir())
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.debug("[O-8] 用例级日志清扫失败: %s", exc)


@pytest.fixture(autouse=True)
def _isolate_selflearn_ledgers(tmp_path, monkeypatch):
    """【O-8】把自学习/指导/经验回放等模块的全部落盘路径重定向到临时目录。

    背景（可达性深查报告 §10 O-8 台账清源 + 2026-09-27 污染事故复盘）：
    测试写生产台账会造成两类污染 ——
      1) self_learning_param_changes.jsonl / learning_history.json 被 SUG-TEST 行
         污染、guidance 台账被测试假卡污染 -> 生产观测失真、报告判定被带偏；
      2) P-7 _verify_param_persisted 在测试里 fresh 读【生产】model_config.yaml
         -> 必然触发假 ALERT_PARAM_NOT_PERSISTED。
    2026-09-27 实测：隔离清单不含 card_ledger、且两个写入点是实例属性
    （ErrorLogger.log_dir / DataVersionManager.version_file），导致全量 pytest
    一次运行污染了 logs/ + models/ + data/ 三处、含 models/data_version.json
    被写成 ``source:"test", record_count:3, latest_period:"2026003"``。

    本 fixture 三层防守：
      A. 反射重定向（``_PATH``/``_DIR``/``_FILE`` 后缀 + 落在生产根目录 + 非豁免）；
      B. 实例属性兜底（反射够不到的 __init__ 派生路径）；
      C. 会话哨兵（见 ``pytest_sessionfinish``）—— A/B 都漏了也会被抓住。

    测试内如需再覆盖（显式 monkeypatch 同名常量到自己的 tmp 子路径），
    后执行者生效，与本 fixture 无冲突。模块导入失败时静默跳过。
    """
    sandbox = tmp_path / "selflearn_ledger_sandbox"
    sandbox.mkdir(parents=True, exist_ok=True)

    isolate_module_paths(sandbox, monkeypatch)
    isolate_instance_attributes(sandbox, monkeypatch)
    # 某些模块可能在本夹具之前才首次 get_logger()（延迟 import），这里幂等补一次。
    isolate_logging_sink(_session_isolation_dir())
    # 【U5·2026-10-27】前缀特征行缓存已从「实例级」提升为「模块级」（跨
    # StrategyEvaluator 实例/跨调度任务共享，见 strategy_evaluator._PREFIX_ROW_CACHE）。
    # 不逐用例清空 ⇒ 统计 extract_all_features 次数的用例会随执行顺序随机命中缓存，
    # 产生 flaky（同一 target_idx 不同用例撞 key）。生产侧无需清理：键含数据指纹，
    # 数据一变自然失效；此处仅服务于测试确定性。前后各清一次，兼容用例直接在
    # setup 期取数、或在 teardown 期残留。
    try:
        from src.core.strategy_evaluator import reset_prefix_row_cache, reset_retrain_cache
    except Exception:  # 模块导入失败不阻塞用例
        reset_prefix_row_cache = None
        reset_retrain_cache = None
    if reset_prefix_row_cache is not None:
        reset_prefix_row_cache()
    if reset_retrain_cache is not None:
        reset_retrain_cache()
    yield
    if reset_prefix_row_cache is not None:
        reset_prefix_row_cache()
    if reset_retrain_cache is not None:
        reset_retrain_cache()


# ---------------------------------------------------------------------------
# 防回归总闸·哨兵：整个会话期间「生产根目录零写入」
# ---------------------------------------------------------------------------
# 快照记 (size, mtime_ns) 而非内容哈希：受监视文件 4 万+，算哈希得不偿失；
# 而幂等重写（内容相同、mtime 变）本身也是一次越界写，必须被抓住。
SENTINEL_WATCH_ROOTS: tuple[str, ...] = ("logs", "models", "data", "health", "config")
SENTINEL_WALK_EXCLUDES: frozenset[str] = frozenset(
    {"__pycache__", ".pytest_cache", ".ruff_cache", ".git", ".benchmarks", ".vscode", ".tmp"}
)
# 常驻基础设施（guard / keepalive / cycle_sentinel）与用例共享的写入槽：
# 无法按文件粒度区分「测试写的」还是「活进程写的」，故不参与硬失败，改走标记检测。
SENTINEL_LIVE_SINKS: frozenset[str] = frozenset(
    {
        "logs/pl5_guard.log",
        "logs/pl5_keepalive.log",
        "logs/pl5_keepalive_boot.log",
        "logs/cycle_sentinel.log",
        "logs/system.log",
        "logs/system.log.1",
        "logs/system.log.2",
        "logs/system.json.log",
        "logs/pre_cycle_audit.lock",
        "logs/watchdog.log",
    }
)
SENTINEL_LIVE_PREFIXES: tuple[str, ...] = ("logs/sentinel/", "logs/_pytest_tmp")
# 强探测：追加内容里出现明确来自测试夹具的字样 -> 无论文件是否共享，都判失败。
SENTINEL_POLLUTION_MARKERS: tuple[str, ...] = (
    "test_operation",
    "test_component",
    "测试错误",
    "模拟错误",
    "数据错误 ",
    "模型错误 ",
    "函数失败",
    '"source": "test"',
    '"source":"test"',
)

_SENTINEL_STATE: dict[str, dict[str, tuple[int, int]]] = {}


# ═══════════════════════════════════════════════════════════════
# 【O-8b 2026-10-28】按「写入方 pid」判归属，而不是只看文件被改过。
#
# 事故：2026-10-28 全量回归（19m36s）在最后打印
#   【O-8 生产零写入哨兵】硬失败项 1 / [HARD] models/alert_state.json size 22909->22909
# 但现场取证表明**不是测试写的**：该条告警的 `provenance` 为
#   {'pid': 20364, 'argv0': 'cycle_sentinel.py', 'caller': 'alert_center.py:317'}
# 即生产守护进程 `WB_DataCycleSentinel`（每 5 分钟）在 tick 时 raise 了
# `system_health/overall` 告警（count 134→135），与本次 pytest 进程无关。
#
# 结构性原因：`models/alert_state.json` **同时**是
#   ① 生产守护进程的合法写入目标（guard / cycle_sentinel / 主链都会 raise/resolve）；
#   ② 测试绝不允许越界写的生产台账（O-112 事故就是测试写了它）。
# 而 O-8 只比较 (size, mtime_ns)，无法区分二者 ⇒ **任何超过 5 分钟的 pytest 会话
# 都会红**。而 22:45 审计门跑的正是全量（≈19 分钟）⇒ 假失败 ⇒ P3 失败
# ⇒ GATE_BLOCK（爆炸半径 ≈23 小时一轮）。这是一个「判据比缺陷更容易触发」的典型。
#
# 判据：`AlertCenter._save()` 现在每次落盘都写 `_last_writer`（pid/argv0/caller）。
#   * 写入方 pid == 本进程 ⇒ **必究**（就是测试越界写，O-112 那类）；
#   * 写入方 pid != 本进程 ⇒ 归入 'live'（活进程并发写，与日志共享写槽同性质）；
#   * 无指纹（旧格式/读取失败）⇒ **保守判 hard**，绝不因为读不到就放过。
#
# 残余风险（明写，不靠猜）：若「测试先写、守护进程随后也写」，`_last_writer`
# 会指向守护进程 ⇒ 该次测试污染被误判为 live。真实防线仍是 O-112 的
# `ISOLATION_TARGET_MODULES` 路径重定向，本判据只负责**消除假失败**，
# 不承担「发现污染」的职责。故未引入任何放宽：无指纹时依然 hard。
SENTINEL_WRITER_GATED: frozenset[str] = frozenset({"models/alert_state.json"})


def sentinel_writer_tier(rel: str) -> str | None:
    """按最后写入者判定归属：'live' / 'hard' / None(不适用或无法判定)。"""
    if rel not in SENTINEL_WRITER_GATED:
        return None
    try:
        data = json.loads((project_root / rel).read_text(encoding="utf-8"))
    except Exception:  # 读不到/解析失败 -> 交给默认分级（hard），不放过
        return None
    writer = (data or {}).get("_last_writer") or {}
    pid = writer.get("pid")
    if not isinstance(pid, int):
        return None
    return "live" if pid != os.getpid() else "hard"


def sentinel_snapshot() -> dict[str, tuple[int, int]]:
    """对受监视根目录取 ``{相对路径: (size, mtime_ns)}`` 快照。"""
    snapshot: dict[str, tuple[int, int]] = {}
    for rel_root in SENTINEL_WATCH_ROOTS:
        base = project_root / rel_root
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SENTINEL_WALK_EXCLUDES]
            for filename in filenames:
                full = Path(dirpath) / filename
                try:
                    rel = str(full.relative_to(project_root)).replace("\\", "/")
                    stat = full.stat()
                except Exception:  # 边界统一捕获异常并跳过（文件被并发删除等）
                    continue
                snapshot[rel] = (int(stat.st_size), int(stat.st_mtime_ns))
    return snapshot


def sentinel_classify(rel: str) -> str:
    """判定变更项归属：'live'（共享写槽）/ 'hard'（必究生产台账）/ 'warn'（观察）。"""
    if rel in SENTINEL_LIVE_SINKS or rel.startswith(SENTINEL_LIVE_PREFIXES):
        return "live"
    if rel.startswith("models/cache/"):
        return "warn"
    return "hard"


def sentinel_scan_markers(rel: str, old_size: int) -> list[str]:
    """对共享写槽的**新增字节**做合成数据标记扫描（只读取追加段，开销可控）。"""
    hits: list[str] = []
    path = project_root / rel
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, old_size))
            chunk = handle.read(4 * 1024 * 1024)
        text = chunk.decode("utf-8", errors="replace")
    except Exception:  # 边界统一捕获异常并按无命中处理（兜底）
        return hits
    for marker in SENTINEL_POLLUTION_MARKERS:
        if marker in text:
            hits.append(marker)
    return hits


def sentinel_diff(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> dict[str, list[str]]:
    """比对两份快照，返回 ``{tier: [变更描述]}``。"""
    changes: dict[str, list[str]] = {"hard": [], "warn": [], "live": []}
    keys = set(before) | set(after)
    for rel in sorted(keys):
        old = before.get(rel)
        new = after.get(rel)
        tier = sentinel_classify(rel)
        # 【O-8b】有写入方指纹的台账按 pid 覆盖分级（详见 SENTINEL_WRITER_GATED 上方说明）
        _writer_tier = sentinel_writer_tier(rel)
        if _writer_tier is not None:
            tier = _writer_tier
        if old is None and new is not None:
            changes[tier].append(f"新增文件 {rel} ({new[0]}B)")
            continue
        if old is not None and new is None:
            changes[tier].append(f"文件消失 {rel}")
            continue
        if old == new:
            continue
        detail = f"{rel} size {old[0]}->{new[0]}"
        if tier == "live" and new[0] > old[0]:
            markers = sentinel_scan_markers(rel, old[0])
            if markers:
                changes["hard"].append(f"共享写槽检出合成数据 {rel} 标记={markers}")
                continue
        changes[tier].append(detail)
    return changes


# ═══════════════════════════════════════════════════════════════
# 【2026-10-14】caplog ↔ PL5 日志桥：让以 caplog 为判据的回归锁真正生效
#   生产 logger（src/core/utils/logger.py:150）刻意设 ``PL5.propagate = False``
#   （否则每条记录会被 PL5 handler 与 python-root handler 各写一次）；而 pytest 的
#   caplog 只把捕获 handler 挂在 python root ⇒ 所有 ``PL5.*`` 记录
#   （guard / sentinel / scheduler / probe …）对 caplog 不可见：
#      · 断言"必须出现 WARNING"的锁恒红（test_o22 / test_o55_o57 /
#        test_strategy_gate_memoization 共 5 例，2026-10-14 全量实测）；
#      · 断言"不得出现"的锁则恒绿 —— 静默失真，比红更危险。
#   本夹具把同一个捕获 handler 也挂到 PL5 根：只读捕获（StringIO），
#   不改 propagate、不改 level、不新增任何文件写入（文件 sink 已由
#   isolate_logging_sink 重定向到会话临时目录）。
# ═══════════════════════════════════════════════════════════════
@pytest.fixture(autouse=True)
def _bridge_pl5_logs_to_caplog(caplog):
    pl5_logger = logging.getLogger("PL5")
    handler = caplog.handler
    pl5_logger.addHandler(handler)
    try:
        yield
    finally:
        pl5_logger.removeHandler(handler)


def pytest_sessionstart(session: Any) -> None:
    """会话开始：为防回归哨兵取生产目录基线快照。"""
    _SENTINEL_STATE.clear()
    try:
        _SENTINEL_STATE["before"] = sentinel_snapshot()
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("[O-8 哨兵] 基线快照失败，本次不做零写入校验: %s", exc)


def pytest_sessionfinish(session: Any, exitstatus: Any) -> None:
    """会话结束：比对快照，任何生产写入都要在终端看得见，硬失败一律拉红。"""
    before = _SENTINEL_STATE.get("before")
    if before is None:
        return
    try:
        after = sentinel_snapshot()
        changes = sentinel_diff(before, after)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("[O-8 哨兵] 终局快照失败: %s", exc)
        return

    hard = changes["hard"]
    live = changes["live"]
    warn = changes["warn"]

    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    lines: list[str] = [
        "",
        "【O-8 生产零写入哨兵】硬失败项 %d / 共享写槽追加 %d / 观察 %d"
        % (len(hard), len(live), len(warn)),
    ]
    for item in hard[:40]:
        lines.append("  [HARD] " + item)
    if len(hard) > 40:
        lines.append(f"  [HARD] ... 其余 {len(hard) - 40} 项省略")
    for item in warn[:20]:
        lines.append("  [warn] " + item)
    if len(warn) > 20:
        lines.append(f"  [warn] ... 其余 {len(warn) - 20} 项省略")
    for item in live[:5]:
        lines.append("  [live] " + item)

    if reporter is not None:
        for line in lines:
            reporter.write_line(line)
    else:  # 无 terminal reporter（如 -p no:terminal）时退化为 logger，绝不静默
        for line in lines:
            _LOGGER.warning(line)

    if hard:
        # 拉高失败计数 -> 退出码非 0，CI/人工都不会把污染跑成“绿”。
        session.testsfailed += len(hard)
        if reporter is not None:
            reporter.write_line(
                "【O-8 生产零写入哨兵】检测到 %d 项生产写入，请修复后再重跑。" % len(hard)
            )


# ═══════════════════════════════════════════════════════════════
# 测试辅助函数
# ═══════════════════════════════════════════════════════════════


def assert_dataframe_structure(df: pd.DataFrame, required_columns: list[str]):
    """断言DataFrame包含必需的列"""
    missing = [col for col in required_columns if col not in df.columns]
    assert not missing, f"缺少必需列: {missing}"


def assert_pl5_data_validity(df: pd.DataFrame):
    """断言PL5数据的有效性"""
    positions = ["wan", "qian", "bai", "shi", "ge"]

    # 检查必需列
    assert_dataframe_structure(df, ["period"] + positions)

    # 检查数值范围
    for pos in positions:
        assert df[pos].between(0, 9).all(), f"{pos} 包含超出0-9范围的值"

    # 检查期号格式
    assert df["period"].astype(str).str.match(r"^\d{5,7}$").all(), "期号格式无效"


def create_mock_response(status_code: int = 200, content: str = "", json_data: dict = None):
    """创建Mock响应对象"""
    mock_response = Mock()
    mock_response.status_code = status_code
    mock_response.text = content
    mock_response.json.return_value = json_data or {}
    mock_response.headers = {"Content-Type": "text/plain"}
    return mock_response
