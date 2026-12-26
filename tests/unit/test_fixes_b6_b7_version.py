"""
B6 / B7 / B8 / 版本号 / PID 进程识别 回归测试
============================================
覆盖本轮回应的缺陷修复：
  - B6：验证回测改为样本外（无训练集内泄漏）
  - B7：report_info['send_result'] 含 numpy 类型时 json.dump 不再崩溃
  - B8：特征选择 RF 内存安全（n_jobs=1，不再 n_jobs=-1）
  - 版本号统一为 V10.3（src/__init__.py / src/tools/__init__.py / main.py 一致）
  - Part Two #3：进程严格识别，杜绝重启误杀外部进程；PID 文件读写闭环
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import src
import src.tools
from src.app.auto_scheduler_v8 import _json_safe, _out_of_sample_top1
from src.utils.pl5_process_identity import (
    PROJECT_ROOT,
    clear_runtime_pid,
    identify_pl5_process,
    read_runtime_pids,
    write_runtime_pids,
)


# ═══════════════════════════════════════════════════════════════════════
# B6：样本外验证，无数据泄漏
# ═══════════════════════════════════════════════════════════════════════
class _FakeValPredictor:
    """按调用顺序返回各自 i+1 的实际 wan，用于校验 Top-1 统计；并做结构性泄漏断言。"""

    def __init__(self, df, positions, verification_window):
        self.df = df
        self.positions = positions
        self.start = len(df) - verification_window
        self.idx = 0

    def predict(self, test_features, recent_data, top_k=8, feature_names=None):
        i = self.start + self.idx
        self.idx += 1
        # 结构性泄漏断言：历史窗口仅含 [i-10, i)，长度<=10
        hist = recent_data["wan"]
        assert len(hist) <= 10, "recent_data 长度异常，可能泄漏未来数据"
        actual = {pos: int(self.df[pos].iloc[i + 1]) for pos in self.positions}
        # wan/qian 命中实际值；bai/shi/ge 用 (actual+1)%10 保证必不中 -> 精度恒 2/5
        return {
            "wan": {"top_k": [actual["wan"]]},
            "qian": {"top_k": [actual["qian"]]},
            "bai": {"top_k": [(actual["bai"] + 1) % 10]},
            "shi": {"top_k": [(actual["shi"] + 1) % 10]},
            "ge": {"top_k": [(actual["ge"] + 1) % 10]},
        }


class TestB6OutOfSampleValidation:
    @pytest.mark.unit
    def test_top1_accuracy_computed_without_leak(self):
        """验证窗口前向预测返回正确 Top-1，且在预测过程中未泄漏未来数据。"""
        positions = ["wan", "qian", "bai", "shi", "ge"]
        n = 60
        df = pd.DataFrame(
            {
                "period": [f"2026{i:04d}" for i in range(n)],
                "wan": np.random.randint(0, 10, n),
                "qian": np.random.randint(0, 10, n),
                "bai": np.random.randint(0, 10, n),
                "shi": np.random.randint(0, 10, n),
                "ge": np.random.randint(0, 10, n),
            }
        )
        feature_cols = ["f1", "f2"]
        df_features = df.copy()
        for c in feature_cols:
            df_features[c] = np.random.randn(n)

        verification_window = 10
        fake = _FakeValPredictor(df, positions, verification_window)
        acc = _out_of_sample_top1(
            fake,
            df_features,
            feature_cols,
            positions,
            verification_window,
            logger=__import__("logging").getLogger("t"),
        )
        # wan/qian 命中，bai/shi/ge 必不中 -> 2/5 = 0.4（确定性，不受随机巧合影响）
        assert abs(acc - 0.4) < 1e-9, f"Top-1 精度计算错误: {acc}"

    @pytest.mark.unit
    def test_returns_zero_when_window_too_small(self):
        positions = ["wan"]
        df = pd.DataFrame({"wan": [1, 2], "f": [0.1, 0.2]})
        df_features = df.copy()
        assert (
            _out_of_sample_top1(
                None, df_features, ["f"], positions, 1, logger=__import__("logging").getLogger("t")
            )
            == 0.0
        )

    @pytest.mark.unit
    def test_returns_zero_when_predictor_none(self):
        positions = ["wan"]
        df = pd.DataFrame({"wan": [1, 2, 3], "f": [0.1, 0.2, 0.3]})
        df_features = df.copy()
        assert (
            _out_of_sample_top1(
                None, df_features, ["f"], positions, 2, logger=__import__("logging").getLogger("t")
            )
            == 0.0
        )


# ═══════════════════════════════════════════════════════════════════════
# B7：json 序列化安全
# ═══════════════════════════════════════════════════════════════════════
class TestB7JsonSafe:
    @pytest.mark.unit
    def test_json_safe_converts_numpy_scalars(self):
        obj = {
            "a": np.int64(5),
            "b": np.float64(3.14),
            "c": np.bool_(True),
            "d": np.array([1, 2, 3]),
            "e": {"n": np.int32(9)},
            "f": [np.int8(1), "x"],
        }
        safe = _json_safe(obj)
        assert safe["a"] == 5 and isinstance(safe["a"], int)
        assert safe["b"] == 3.14 and isinstance(safe["b"], float)
        assert safe["c"] is True
        assert safe["d"] == [1, 2, 3]
        assert safe["e"]["n"] == 9
        assert safe["f"][0] == 1

    @pytest.mark.unit
    def test_json_dump_with_numpy_does_not_crash(self, tmp_path):
        """修复前：report_info['send_result'] 含 numpy 类型会令 json.dump 崩溃。"""
        result = {
            "status": "ok",
            "accuracy": np.float64(0.1234),
            "count": np.int64(7),
            "detail": {"hit": np.bool_(True), "vec": np.array([0.1, 0.2])},
        }
        report_info = {"send_result": _json_safe(result)}
        out = tmp_path / "report_info.json"
        # 即使 default 也被提供，_json_safe 已提前转换，双保险
        with open(out, "w", encoding="utf-8") as f:
            json.dump(report_info, f, indent=2, ensure_ascii=False, default=_json_safe)
        loaded = json.loads(out.read_text(encoding="utf-8"))
        assert loaded["send_result"]["accuracy"] == 0.1234
        assert loaded["send_result"]["count"] == 7
        assert loaded["send_result"]["detail"]["hit"] is True


# ═══════════════════════════════════════════════════════════════════════
# B8：特征选择内存安全（n_jobs=1）
# ═══════════════════════════════════════════════════════════════════════
class TestB8MemorySafeFeatureSelection:
    @pytest.mark.unit
    def test_engineer_no_n_jobs_minus_one(self):
        """回归守卫：特征选择 RF 不得再用 n_jobs=-1（与内存安全模式冲突）。"""
        engineer_src = (PROJECT_ROOT / "src" / "core" / "features" / "engineer.py").read_text(
            encoding="utf-8"
        )
        # 精确匹配原问题写法（含 JOBLIB_AVAILABLE 分支）；文档/注释中的 n_jobs=-1 描述不计
        assert (
            "n_jobs=-1 if JOBLIB_AVAILABLE else 1" not in engineer_src
        ), "engineer.py 仍含 n_jobs=-1（B8 回归）"

    @pytest.mark.unit
    def test_hpo_search_space_respects_caps(self):
        """HPO 搜索上界不得超过硬上限，确保生产注入受控。"""
        from src.core.training.hyperparam_tuner import (
            _HP_CAPS,
            _STATIC_SEARCH_SPACE,
            _clamp_params,
        )

        assert _HP_CAPS["n_estimators"] == 200
        assert max(_STATIC_SEARCH_SPACE["n_estimators"]) <= _HP_CAPS["n_estimators"]
        clamped = _clamp_params({"n_estimators": 999, "max_depth": 99})
        assert clamped["n_estimators"] == 200
        assert clamped["max_depth"] == 8


# ═══════════════════════════════════════════════════════════════════════
# 版本号统一
# ═══════════════════════════════════════════════════════════════════════
class TestVersionConsistency:
    @pytest.mark.unit
    def test_package_versions_unified(self):
        assert src.__version__ == "10.4.0", f"src.__version__ 应为 10.4.0，实际 {src.__version__}"
        assert (
            src.tools.__version__ == "V10.4"
        ), f"src.tools.__version__ 应为 V10.4，实际 {src.tools.__version__}"

    @pytest.mark.unit
    def test_main_py_declares_v10_4(self):
        main_src = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        assert "PL5 V10.4" in main_src, "main.py 未声明 V10.4（版本基准漂移）"


# ═══════════════════════════════════════════════════════════════════════
# Part Two #3：进程严格识别 + PID 闭环（修复重启误杀外部进程）
# ═══════════════════════════════════════════════════════════════════════
class TestProcessIdentityNoMisKill:
    @pytest.mark.unit
    def test_identify_pl5_script_entrypoint(self):
        # 用本 checkout 的真实根目录，避免绑定 F:\PL5（干净克隆/CI 同样可判定）
        root = str(PROJECT_ROOT)
        cmd = [str(PROJECT_ROOT / "venv" / "Scripts" / "python.exe"),
               str(PROJECT_ROOT / "monitor" / "auto_scheduler_v8.py")]
        assert identify_pl5_process(cmd, "python.exe", root) is True

    @pytest.mark.unit
    def test_identify_pl5_module_entry(self):
        cmd = [str(PROJECT_ROOT / "venv" / "Scripts" / "python.exe"), "-m",
               "src.app.auto_scheduler_v8"]
        assert identify_pl5_process(cmd, "python.exe", str(PROJECT_ROOT)) is True
        # 模块方式但解释器路径与 cwd 均非本项目 -> 不得误判
        # 【2026-12-26】外项目基线按平台构造：POSIX 上的 "C:\\other" 是**相对路径**，
        # 会被解析成 <repo>/C:\other 从而落进 PROJECT_ROOT，属测试自身不可移植。
        if os.name == "nt":
            foreign_root = r"C:\other"
            foreign_py = r"C:\other\venv\python.exe"
        else:
            foreign_root = "/tmp/pl5-foreign-project"
            foreign_py = "/tmp/pl5-foreign-project/venv/bin/python"
        foreign = [foreign_py, "-m", "src.app.auto_scheduler_v8"]
        assert identify_pl5_process(foreign, "python.exe", foreign_root) is False

    @pytest.mark.unit
    def test_reject_foreign_process_with_substring(self):
        """历史误杀根因：auto_scheduler_v8 子串命中（如 pytest 运行同名测试文件）。"""
        cmd = [str(PROJECT_ROOT / "venv" / "Scripts" / "python.exe"),
               str(PROJECT_ROOT / "tests" / "unit" / "test_auto_scheduler_v8.py")]
        assert identify_pl5_process(cmd, "python.exe", str(PROJECT_ROOT)) is False

    @pytest.mark.unit
    def test_reject_external_project_same_basename(self):
        cmd = [r"C:\other\venv\python.exe", r"C:\other\project\auto_scheduler_v8.py"]
        assert identify_pl5_process(cmd, "python.exe", r"C:\other") is False

    @pytest.mark.unit
    def test_reject_non_python_process(self):
        assert identify_pl5_process(["node", "server.js"], "node.exe") is False

    @pytest.mark.unit
    def test_pid_file_roundtrip(self, tmp_path):
        pid_file = tmp_path / "pl5_runtime.pid"
        write_runtime_pids([12345, 67890], pid_file)
        assert read_runtime_pids(pid_file) == [12345, 67890]
        clear_runtime_pid(pid_file)
        assert read_runtime_pids(pid_file) == []
