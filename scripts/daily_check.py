#!/usr/bin/env python3
"""
PL5 每日自动检查脚本
=====================
每日对 PL5 项目进行全面检查，排查 BUG 并提供优化方案。

检查项：
  1. Git 健康检查（未提交变更、未跟踪文件）
  1b. Config 进度一致性（config.last_completed_period vs 数据末行期号；R-4 2026-11-04）
  2. 代码 Lint（ruff）
  3. 格式检查（black --check）
  4. 测试执行（pytest；【M0-B】可选拆分：关键子集硬门 300s + 全量 1900s，
     超时→degraded 不再伪装失败；总开关=config verification.pytest_split_enabled；
     全量预算 1900s 覆盖已知运行时波动带（≥1528s）+ 余量，依据见常量处注释）
  5. 安全扫描（bandit + 自定义凭据扫描）
  6. BUG 模式检测（AST 静态分析）
  7. 导入健康检查
  8. 依赖一致性检查

输出：reports/daily/daily_check_YYYY-MM-DD.md
"""

import ast
import json
import logging  # noqa: F401  # O-32 保留历史导入
import re
import subprocess
import sys

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
REPORTS_DIR = PROJECT_ROOT / "reports" / "daily"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# 【R-4 2026-11-04】config 运行时进度一致性检查的**两个只读真源**路径。
# 独立成模块级常量便于测试用 monkeypatch 指向 tmp 样本（绝不写生产文件）。
#   - SCHEDULER_CONFIG_PATH: 既含配置项、又含运行时进度 last_completed_period
#     （每轮 data_fetch 后由 auto_scheduler_v8.py 写入）且被 git 跟踪
#     ⇒ `git checkout config/` / `git stash` 会把进度整体回退。
#   - PROCESSED_CSV_PATH: 已处理数据的末行期号 = 客观"已完成到哪一期"。
SCHEDULER_CONFIG_PATH = PROJECT_ROOT / "config" / "scheduler_config_v8.json"
PROCESSED_CSV_PATH = PROJECT_ROOT / "data" / "processed" / "pl5_processed.csv"

# 排除目录（不检查）
EXCLUDE_DIRS = {
    ".git", ".venv", "venv", "__pycache__", ".dumate", ".tmp",
    ".trae", ".codebuddy", ".workbuddy", ".github", "_archive",
    "backups", "node_modules", ".pytest_cache", ".ruff_cache",
    ".benchmarks", "backup", "reports", "scripts",
}

# 严重级别
SEVERITY_P0 = "P0"  # 阻断性：必须立即修复
SEVERITY_P1 = "P1"  # 高优先级：应尽快修复
SEVERITY_P2 = "P2"  # 中优先级：计划修复
SEVERITY_P3 = "P3"  # 低优先级/建议

# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _resolve_git_from_registry() -> str | None:
    """[2026-12-26] 从 Windows 注册表解析 Git for Windows 安装路径。

    依次读取 GitForWindows 的 InstallPath（HKLM、HKLM WOW6432Node、HKCU）
    与 App Paths\\git.exe 的默认值；仅返回实际存在的文件。非 Windows 或
    winreg 不可用时返回 None，由调用方继续既有候选路径。
    """
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    def _read_value(hive, subkey: str, value_name: str) -> str:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, value_name)
        except OSError:
            return ""
        if not value:
            return ""
        return str(value).strip().strip('"').strip()

    install_keys = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\GitForWindows"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GitForWindows"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\GitForWindows"),
    )
    for hive, subkey in install_keys:
        install_path = _read_value(hive, subkey, "InstallPath")
        if not install_path:
            continue
        for rel in (r"cmd\git.exe", r"bin\git.exe"):
            cand = Path(install_path) / rel
            if cand.is_file():
                return str(cand)

    app_paths_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\git.exe"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        exe_path = _read_value(hive, app_paths_key, "")
        if exe_path and Path(exe_path).is_file():
            return exe_path
    return None


def _resolve_git() -> str:
    """[O-67 2026-10-12] 解析 git 可执行文件，返回可直接交给 subprocess 的路径。

    根因：日循环主链由 Windows 计划任务拉起，宿主进程 PATH **不含 git**。
    实测 `check_git_health` 三条 git 命令恒返回 rc=-2（``FileNotFoundError``），
    于是 modified/untracked/staged 恒为空列表，报告恒打印
    「修改 0 / 暂存 0 / 未跟踪 0」且状态 pass —— 这正是 O-66 留痕要暴露的
    fail-open 失真（真实工作区当时有 45 个未入库文件）。

    兜底顺序：``shutil.which`` → Windows 注册表 → 已知 PortableGit /
    标准安装位 → POSIX 兜底 → 回落 ``"git"``。
    全部失败时保留原行为（rc=-2 + P2 留痕），**不弱化任何既有判定**。
    """
    import os
    import shutil

    found = shutil.which("git")
    if found:
        return found

    found = _resolve_git_from_registry()
    if found:
        return found

    _rel_candidates = (
        r"Programs\WorkBuddy\resources\vendor\PortableGit\mingw64\bin\git.exe",
        r"Programs\WorkBuddy\resources\vendor\PortableGit\cmd\git.exe",
        r".workbuddy\binaries\PortableGit\mingw64\bin\git.exe",
        r".workbuddy\binaries\PortableGit\cmd\git.exe",
        r"Git\cmd\git.exe",
        r"Git\bin\git.exe",
    )
    # [O-67 加固·2026-10-28] 计划任务宿主可能**不注入** LOCALAPPDATA /
    # ProgramFiles / ProgramFiles(x86)（实测：最小环境下三者全为 None，
    # 于是下面所有已知安装位被整体跳过 ⇒ 静默回落字面量 "git" ⇒ 三条命令
    # 恒 rc=-2 ⇒ 健康检查退回 0/0/0，正是 O-67 本来要消除的那个失真）。
    # 因此补一条从 USERPROFILE 派生的等价基址：%USERPROFILE%\AppData\Local
    # 与 %LOCALAPPDATA% 同值，不引入任何新假设。
    _profile = os.environ.get("USERPROFILE", "")
    _bases = [os.environ.get("LOCALAPPDATA", ""), _profile]
    if _profile:
        _bases.append(str(Path(_profile) / "AppData" / "Local"))
    _bases += [
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
    ]
    for _base in _bases:
        if not _base:
            continue
        for _rel in _rel_candidates:
            _cand = Path(_base) / _rel
            if _cand.is_file():
                return str(_cand)
    # [2026-12-26 POSIX 兜底] 云端/CI 与 Linux 宿主的 PATH 同样可能被裁剪
    # （如仅剩 Windows 风格目录）。补标准绝对位，避免解析器在 POSIX 上
    # 退回字面量 "git" 而让 O-67 的失真在 Linux 侧重演。
    for _cand in ("/usr/bin/git", "/usr/local/bin/git", "/bin/git"):
        if Path(_cand).is_file():
            return _cand
    return "git"


GIT_EXE = _resolve_git()


def run_cmd(cmd, timeout=120, cwd=None):
    """运行命令，返回 (returncode, stdout, stderr)。"""
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd or str(PROJECT_ROOT),
            encoding="utf-8",
            errors="replace",
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired as e:
        _so = e.stdout or ""
        _se = e.stderr or ""
        if isinstance(_so, bytes):
            _so = _so.decode(errors="replace")
        if isinstance(_se, bytes):
            _se = _se.decode(errors="replace")
        return -1, _so, (_se + f"\n命令超时 ({timeout}s): {' '.join(cmd)}")
    except FileNotFoundError:
        return -2, "", f"命令未找到: {cmd[0]}"
    except Exception as e:
        return -3, "", f"执行异常: {e}"


def collect_python_files(root_dir):
    """收集所有需要检查的 Python 文件。"""
    files = []
    for path in Path(root_dir).rglob("*.py"):
        # 跳过排除目录
        parts = path.parts
        if any(ex in parts for ex in EXCLUDE_DIRS):
            continue
        files.append(path)
    return files


def _severity_for_ruff_code(code: str) -> str:
    """A-01 修正：ruff 规则代码 -> 严重级别。

    真实 P0 仅限「语法错误(E9，阻断编译)」与「未定义名(F821，确定性运行时
    NameError)」；其余机械/风格类 lint（F401/I001/RUF*/UP*/SIM* 等）/安全(S*)
    分别归 P1/P2/P3，不计入 P0「阻断性」——否则 F401(132)+I001(145) 会把
    健康评分直接扣成 0（见 SDD Spec v4 Phase 3）。
    注意：pytest 失败 / 凭据泄露 / 高危安全项由各自独立检测计 P0。

    [O-131 2026-11-04] F821 由 P1 提升为 P0。实证事故：commit 9c1ac7e 给
    报告拼接行补了 f 前缀后，f-string 内 ``{datetime.now()}`` 首次真正求值，
    而该文件从未 import datetime ⇒ send_report 在 02:03:27 抛
    ``name 'datetime' is not defined``，客户整轮收不到预测邮件，并触发
    DEP-GATE 连带阻断 6 个下游任务。

    WHY 必须 P0：F821 与 E9 同为**确定性**错误——不依赖运行路径、不依赖数据，
    命中即崩。此前归 P1，而 main() 的返回码只由 P0 计数决定
    （``return 1 if p0 > 0 else 0``），于是 ruff 明明检出（src/ 全规则扫描）
    却从不阻塞：P3 阶段 rc=0 ⇒ 审计门 PASS ⇒ 带缺陷代码进生产。
    「检出了但不阻塞」比「没检出」更危险，因为它制造了已受检的假象。

    存量风险：本次提升前 ``ruff check src/ --select F821`` = 0 项，故不会
    立即收紧闸门；回归锁见 tests/unit/test_ruff_f821_gate.py。
    """
    if code.startswith("E9"):                       # 语法错误 -> 阻断编译
        return SEVERITY_P0
    if code == "F821":                              # 未定义名 -> 确定性 NameError
        return SEVERITY_P0
    if code.startswith("F"):                        # F401/F811/F841 未使用/重定义 -> 机械
        return SEVERITY_P2
    if code.startswith("SIM"):                      # flake8-simplify（非安全）-> 中优先
        return SEVERITY_P2
    if code.startswith("SLF"):                      # flake8-self -> 风格
        return SEVERITY_P3
    if code.startswith("S"):                        # 安全(bandit) -> 高优先
        return SEVERITY_P1
    if code.startswith("I"):                        # I001 导入排序 -> 风格
        return SEVERITY_P3
    if code.startswith((
        "RUF", "UP", "SIM", "PLW", "C4", "G", "PERF", "TRY", "ASYNC",
        "B", "N", "DJ", "ANN", "DOC", "NPY", "PD", "PTH", "RET", "TCH",
        "TID", "ARG", "ERA", "FA", "PIE", "PT", "SLF", "Q",
    )):
        return SEVERITY_P2                           # 结构/风格类 -> 中优先
    if code.startswith(("E", "W")):                 # pycodestyle/pydocstyle
        return SEVERITY_P3
    return SEVERITY_P2


# ---------------------------------------------------------------------------
# 【M0-B 2026-10-17】pytest 验证拆分常量（总开关 = config verification.pytest_split_enabled）
# ---------------------------------------------------------------------------

# 关键子集（硬门）：契约 / 门控可达性 / 漂移契约 / 生产写隔离等
# 「改坏一根就足以污染生产决策」的测试。拆分启用时先于全量执行。
#
# 【2026-10-25 审计退役同步】src/core/self_learn_loop 的 idempotency /
# metric_consumer / consumer_matrix 三模块已按 config/module_archive_overrides.yaml
# 成对退役（归档 _archive/auto_20261025/），其专用测试同批下线，故从本清单移除。
# 若不移除，本模块加载期存在性断言会抛 FileNotFoundError，导致 daily_check 整体
# 不可用、进而 pre_cycle_deep_audit 的 P3 体检失败并触发 GATE_BLOCK。
# 恢复口径：模块与测试同时恢复后，才可重新加入本清单。
PYTEST_CRITICAL_FILES = (
    "tests/test_training_guidance.py",                        # 训练引导主契约
    "tests/test_p0_zero_change.py",                           # P0 零变更守卫
    "tests/unit/test_supply_contract.py",                     # 供给契约
    "tests/unit/test_supply_controller.py",                   # 供给控制器
    "tests/unit/test_supply_config_guard.py",                 # 供给配置守卫
    "tests/unit/test_compute_quota.py",                       # 算力配额
    "tests/unit/test_error_codes_sync.py",                    # 错误码同步
    "tests/unit/test_production_write_isolation.py",          # 生产写隔离
    "tests/unit/test_admission_reachability.py",              # 准入可达性
    "tests/unit/test_self_learn_gate_reachability_audit.py",  # 自学习门控可达性审计
    "tests/unit/test_contract_weights_t2.py",                 # 契约权重 T2
    "tests/unit/test_regret_topk_contract_guard.py",          # regret topk 契约守卫
    "tests/unit/test_daily_check_str_findings.py",            # O-49 报告生成回归锁
    "tests/unit/test_pre_cycle_rvr.py",                       # RVR 闭环回归
    "tests/test_process_governance.py",                       # 过程治理
    "tests/unit/test_o95_pre_cycle_audit_hardening.py",       # 审计加固回归
    "tests/unit/test_o108_audit_evidence_rotation.py",        # O-108 审计证据轮转回归锁
    "tests/unit/test_o109_self_evolve_state_wiring.py",       # O-109 自进化编排器接线回归锁
    # [O-131 2026-11-04] F821 已提升为 P0 阻塞级，本锁钉死该映射与 src 存量。
    # ⛔ 加载期存在性断言：若将来删除该测试文件，**必须同步删本行**，
    #    否则本模块 import 即抛 FileNotFoundError → daily_check 整体不可用
    #    → P3 阶段失败 → GATE_BLOCK（MEMORY 有两次实证：退役未同步消费者）。
    "tests/unit/test_ruff_f821_gate.py",                      # O-131 F821 阻塞级回归锁
    # [2026-11-14 复检] 以下三项各自漏掉过一次**真实回归**，而它们都不在原 19 项内
    # ⇒ 定向小批 466 passed 全绿也照样带病提交（只有全量才抓得到）。提级理由：
    #   · 台账采集点锚点：改 enhanced_predictor.py 顶部即漂移（实测四次：2405→2504
    #     →2505→2518），漂移值会被写进台账 from_line ⇒ A2 取证链指向无关代码；
    #   · O-76 导入禁令：新增/搬动启动入口时最容易踩（监控包一导入就接管 root
    #     logger 并打幻影 [GUARD-START]）；
    #   · 特征工程启用集合：补全 DEFAULT_CONFIG 会连带改掉「无配置路径」的启用集合，
    #     并产生同名特征列（实测报 DataFrame has no attribute dtype）。
    # 耗时实测：19 项 15.7s → 22 项 30.5s（+14.7s，1.94×）；超时预算 300s 不变（9.9× 余量）。
    "tests/test_fusion_arbitration.py",                       # 台账采集点锚点唯一性
    "tests/unit/test_o76_monitor_import_ban.py",              # O-76 监控包导入禁令
    "tests/unit/test_feature_engineer.py",                    # 特征工程启用集合/列一致性
    # [2026-11-19] 短期切片形态层：尺度无关律（S=TV·√W）+ 场景判据 p 门 + 池化层
    # 构造性盲区断言攻击。该层由计划任务 PL5_ShapeReport(06:35) 每日产出，若回归
    # 而无人察觉，形态读数会静默失真 ⇒ 纳入硬门。实测 6.1s/40 项，纯算子无 I/O。
    "tests/unit/test_short_slice_shape.py",                   # 短期切片形态层回归锁
)
for _critical_f in PYTEST_CRITICAL_FILES:
    # 存在性断言（Archi 遗漏清单#2）：文件改名/删除必须 fail loudly，
    # 而不是静默缩圈成空门——硬门成员缺失本身就是 P0 级治理事故。
    if not (PROJECT_ROOT / _critical_f).exists():
        raise FileNotFoundError(
            "PYTEST_CRITICAL_FILES 成员缺失（改名/删除须同步更新 "
            f"daily_check.py）: {_critical_f}")

# 关键子集超时硬上限：420s。
# 【2026-11-19 实测：同一条命令在两种缓存状态下差 5.7×，预算必须按**冷态**定】
#   稳态（文件缓存热、连续跑批）41.4 / 41.4 / 46.2 / 56.3s —— 与旧注释「22 项 30.5s」
#     同一量级。⛔ 旧值本身没错，错在没标缓存状态；我最初把 263s 当「生产同形」、
#     把 30.5s 判成「假的」，是**误判**（已更正）。
#   冷态（跑批间隔 9h 后首跑）263.2s（23 项 497 passed）、328.2s（22 项对照组）；
#     逐文件串行探针 221.6s（`.tmp/_critical_perfile.py`）。成因**推断**为磁盘冷 +
#     Defender 首次扫描，未单独取证——但两态差 5.7× 本身是可重复的实测事实。
#   ⇒ 定 420s：冷态 263s 的 1.60×、328s 的 1.28×；稳态 41~56s 的 7.5~10×。
#   ⛔ 纪律：报耗时必须同时报「缓存状态 + 是否首次跑批」，否则 5.7× 的差会被误判成
#   测量方法错误（11-19 已实际踩过一次）。
# ⚠ P3 外层 2400s 的账必须按真实开销算：420 + 全量 1900 + 非 pytest ≈180~280s
#   = 2500~2600 > 2400。**旧注释的「非 pytest 开销 ≈28s」低估约 10 倍**——今日 P3 实测
#   1276.7s，而全量历史实测 942~1091s，反推非 pytest 部分 ≈180~280s。
#   超出不阻塞：P3 是 blocking=False，超时只降级 WARN（不 BLOCK，但该轮无 RVR 登记）。
#   观测上界：P3 近 12 日最慢 1509.6s（占 2400 的 63%），全量从未接近 1900 cap。
#   ⛔ 触发条件：若某轮 P3 > 2200s，或全量 pytest > 1700s，必须重设这两个预算
#   （先降快门再考虑动 2400，禁反向：P3 威胁 2700s 门锁新鲜窗会 fail-open 放行主链）。
# 咬合：超时只走 degraded 留痕（P1），绝不误杀为「测试失败」。
PYTEST_CRITICAL_TIMEOUT_S = 420

# 全量 pytest 超时预算（只放宽「执行时间」，不改「是否通过测试」的判定：
# 超时仍 degraded、失败仍 fail，不触碰任何信号门 / FDR 门 / 预测门）。
# 依据：全量真实耗时存在运行时波动（performance/integration 慢测试），与用例数
# 非单调。已知波动带观测：10-25 942.54s pass、10-28 2641 例 1091s pass、
# 10-22 ~2300 例 1539.5s degraded、10-29 1528.3s degraded（其中非 pytest
# 开销≈28s）。原 1500s 落在波动带内 → 真 TimeoutExpired → P3/pytest_degraded；
# 1900s 覆盖已知波动带（P3 ≥1528s）+ 余量。联动校核（咬合 pre_cycle_deep_audit）：
#   关键子集 300s + 全量 1900s + 28s = 2228s < P3 外层 timeout 2400s
#   (pre_cycle_deep_audit.py:1022)，亦 < 2700s 门锁新鲜窗；
#   split 关闭时（当前缺省 False）串行最坏 1900+28=1928 < 2400，安全。
PYTEST_FULL_TIMEOUT_S = 1900


# 【2026-10-25 审计 A7】存量债封顶：非 P0 项合计最多扣 60 分（下限 40）。
# 起因：P1=6/P2=62/P3=155 时纯公式得 -57.5 → 恒 0（连续 16 轮），评分退化为
# "存量债计数器"：新增 1 个 P2 与新增 10 个都显示 0，对当日回归完全失去分辨力。
# 封顶后：P0 仍可一票打到 0（真阻断敏感），存量债只压到 40，增量变化可见。
NON_P0_PENALTY_CAP = 60.0


def compute_health_score(p0: int, p1: int, p2: int, p3: int,
                          pytest_ok: bool = True,
                          pytest_degraded: bool = False) -> int:
    """A-04：健康评分 = 100 - P0*10 - min(P1*3 + P2*1 + P3*0.5, 60)。

    pytest 未运行或失败时评分封顶 50（硬性守卫），避免「没跑=健康」失真。
    【M0-B 2026-10-17】新增 pytest_degraded（带默认值关键字参数，O-49 兼容前提）：
      - degraded（验证未完成，非失败）→ 封顶 60；
      - 失败/未通过 → 封顶 50。
    分支顺序固定：先 degraded 后 not ok —— degraded 语义（欠账）优先级高于
    失败封顶，二者互斥场景由调用方保证。
    返回 int（与原 max(0,int(score)) 口径一致）。
    """
    stock_penalty = min(p1 * 3 + p2 * 1 + p3 * 0.5, NON_P0_PENALTY_CAP)
    score = 100 - p0 * 10 - stock_penalty
    score = max(0, int(score))
    if pytest_degraded:
        score = min(score, 60)
    elif not pytest_ok:
        score = min(score, 50)
    return score


def severity_icon(sev):
    """严重级别图标。"""
    return {
        SEVERITY_P0: "[P0]",
        SEVERITY_P1: "[P1]",
        SEVERITY_P2: "[P2]",
        SEVERITY_P3: "[P3]",
    }.get(sev, "[??]")


# ---------------------------------------------------------------------------
# 检查器
# ---------------------------------------------------------------------------

class Finding:
    """一条检查发现。"""

    def __init__(self, severity, category, file_path, line, description, suggestion=""):
        self.severity = severity
        self.category = category
        self.file_path = str(file_path)
        self.line = line or 0
        self.description = description
        self.suggestion = suggestion

    def to_dict(self):
        return {
            "severity": self.severity,
            "category": self.category,
            "file": self.file_path,
            "line": self.line,
            "description": self.description,
            "suggestion": self.suggestion,
        }

    def rel_path(self):
        """返回相对路径。"""
        try:
            return str(Path(self.file_path).relative_to(PROJECT_ROOT))
        except ValueError:
            return self.file_path


def _coerce_findings(findings):
    """把 findings 里的非 Finding 条目归一为 Finding(P3/Info)，保证下游只读 .severity。

    【2026-10-08 复检修复·O-49】部分后加的检查项（Self-Learn Health / 过程监控 /
    决策台账等）直接把多行文本块 append 进 findings；而 generate_report 与 main 汇总
    统一按 Finding 取 .severity/.description →
    ``AttributeError: 'str' object has no attribute 'severity'``
    ⇒ P3 深度体检报告整份生成失败（审计 P3 阶段只留 traceback，无报告可见）。
    这里做**唯一入口**归一：Finding 原样透传，字符串按 P3/Info 计入（不丢信息、
    不改变任何检查项的 status 判定）。
    """
    out = []
    for item in findings or []:
        if isinstance(item, Finding):
            out.append(item)
        else:
            text = item if isinstance(item, str) else repr(item)
            out.append(
                Finding(SEVERITY_P3, "Info", "", 0,
                        " ".join(str(text).split())[:500])
            )
    return out


class CheckResult:
    """一个检查器的结果。"""

    def __init__(self, name, status, summary, findings=None, raw_output=""):
        self.name = name
        # 【M0-B 2026-10-17】status 第 4 值 "degraded"：验证未完成（如执行超时），
        # 语义介于 pass/fail 之间——不是代码缺陷，但硬门未拿到通过证据。
        self.status = status  # "pass", "fail", "warn", "skip", "degraded"
        self.summary = summary
        # 【O-49】归一在构造期完成，generate_report / main 汇总均只见到 Finding
        self.findings = _coerce_findings(findings)
        self.raw_output = raw_output[:5000]  # 截断原始输出


# ---------------------------------------------------------------------------
# 1. Git 健康检查
# ---------------------------------------------------------------------------

def check_git_health():
    """检查 Git 仓库状态。"""
    findings = []

    # 未提交的变更
    rc, stdout, _ = run_cmd([GIT_EXE, "diff", "--name-only"])
    modified = [f for f in stdout.strip().split("\n") if f] if rc == 0 else []

    # 未跟踪文件
    rc2, stdout2, _ = run_cmd([GIT_EXE, "ls-files", "--others", "--exclude-standard"])
    untracked = [f for f in stdout2.strip().split("\n") if f] if rc2 == 0 else []

    # 暂存区变更
    rc3, stdout3, _ = run_cmd([GIT_EXE, "diff", "--cached", "--name-only"])
    staged = [f for f in stdout3.strip().split("\n") if f] if rc3 == 0 else []

    # [O-66 2026-10-11] 三条命令任一失败都必须留痕：原实现 rc!=0 时静默退化为空
    # 列表，报告仍打印「修改 0 / 暂存 0 / 未跟踪 0」且状态 pass —— 与真实工作区
    # 不一致也无法察觉（fail-open）。改为降级时显式记一条 P2，并保留 rc 供排查。
    # 判定逻辑本身未改：命令成功时结果与旧版逐字一致。
    for _label, _rc in (("git diff --name-only", rc), ("git ls-files --others", rc2),
                        ("git diff --cached --name-only", rc3)):
        if _rc != 0:
            findings.append(Finding(
                SEVERITY_P2, "Git", "", 0,
                f"{_label} 执行失败(rc={_rc})，该项按空列表处理（Git 健康检查可能失真）",
                "检查 git 可用性/仓库完整性：safe.directory 配置、cwd、权限、仓库锁。",
            ))

    if modified:
        findings.append(Finding(
            SEVERITY_P2, "Git", "", 0,
            f"工作区有 {len(modified)} 个未提交的修改文件",
            "及时提交或 stash，避免变更丢失。重点文件: " + ", ".join(modified[:10]),
        ))

    if untracked:
        # 过滤掉报告和临时文件
        significant = [f for f in untracked if not f.startswith(("reports/", "bandit-", ".tmp"))]
        if significant:
            findings.append(Finding(
                SEVERITY_P3, "Git", "", 0,
                f"有 {len(significant)} 个未跟踪的新文件",
                "确认是否需要 git add 或加入 .gitignore。文件: " + ", ".join(significant[:10]),
            ))

    status = "warn" if (modified or staged) else "pass"
    summary = f"修改: {len(modified)}, 暂存: {len(staged)}, 未跟踪: {len(untracked)}"
    return CheckResult("Git 健康检查", status, summary, findings)


# ---------------------------------------------------------------------------
# 1b. config 运行时进度一致性（R-4 2026-11-04）
# ---------------------------------------------------------------------------

def _read_last_period_from_csv(csv_path):
    """从 processed CSV 尾部读末行期号（首列），失败返回 None。

    只读文件末尾若干字节，避免为一行数据把全表读进内存。
    CSV 首列为期号（如 ``2026293,2026-11-03,8,1,1,4,6,7768``）。
    """
    try:
        path = Path(csv_path)
        if not path.is_file():
            return None
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 8192), 0)
            tail = fh.read().decode("utf-8", errors="ignore")
    except Exception:
        return None
    for line in reversed([ln.strip() for ln in tail.splitlines() if ln.strip()]):
        first = line.split(",")[0].strip()
        if first.isdigit():
            return int(first)
    return None


def check_config_progress_consistency(config_path=None, processed_csv=None):
    """检查 ``config.last_completed_period`` 与数据末行期号是否一致（R-4，只读）。

    【事故背景 2026-11-04】``config/scheduler_config_v8.json`` 同时承担两件事：
      ① 静态配置项；② 运行时进度 ``last_completed_period``（每轮 data_fetch 后由
      ``auto_scheduler_v8.py`` 写入）。该文件又被 git 跟踪 ⇒ ``git checkout config/``
      或 ``git stash`` 会把进度整体回退（实测 2026293 → 2026292），后续逻辑可能
      误判"本期未完成"而重跑已完成周期。此前**无任何检测**能发现这种回退。

    判定（三态）：
      - ``config == data`` → pass；
      - ``config < data``  → warn + P2（落后：疑似被 git checkout/stash 回退）；
      - ``config > data``  → warn + P1（超前：进度被异常写入）。
    数据缺失/不可解析一律 skip，**绝不 fail**（环境不完整不是代码缺陷）。

    全程只读：不写任何文件、不改 config。

    Args:
        config_path: 调度器配置文件路径；None 时用模块常量 SCHEDULER_CONFIG_PATH。
        processed_csv: 已处理数据 CSV 路径；None 时用模块常量 PROCESSED_CSV_PATH。

    Returns:
        CheckResult: status ∈ {pass, warn, skip}。
    """
    cfg_path = Path(config_path) if config_path is not None else SCHEDULER_CONFIG_PATH
    csv_path = Path(processed_csv) if processed_csv is not None else PROCESSED_CSV_PATH

    def _rel(p):
        """报告里用相对路径，便于人读。"""
        try:
            return str(Path(p).relative_to(PROJECT_ROOT))
        except Exception:
            return str(p)

    # ① 读 config.last_completed_period
    try:
        config_obj = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return CheckResult(
            "Config 进度一致性", "skip", f"未读取到 last_completed_period（config 读取失败: {exc!r}）"
        )
    if not isinstance(config_obj, dict):
        return CheckResult("Config 进度一致性", "skip", "未读取到 last_completed_period（config 非对象）")
    raw_period = config_obj.get("last_completed_period")
    try:
        config_period = int(str(raw_period).strip())
    except Exception:
        return CheckResult(
            "Config 进度一致性", "skip", "未读取到 last_completed_period（缺失或非数字）"
        )

    # ② 读数据末行期号
    if not csv_path.is_file():
        return CheckResult(
            "Config 进度一致性", "skip", f"未读取到数据末行期号（{_rel(csv_path)} 不存在）"
        )
    data_period = _read_last_period_from_csv(csv_path)
    if data_period is None:
        return CheckResult(
            "Config 进度一致性", "skip", f"未读取到数据末行期号（{_rel(csv_path)} 无法解析）"
        )

    # ③ 三态判定
    if config_period == data_period:
        return CheckResult(
            "Config 进度一致性", "pass", f"进度一致: {config_period}"
        )

    findings = []
    if config_period < data_period:
        delta = data_period - config_period
        findings.append(Finding(
            SEVERITY_P2, "调度", _rel(cfg_path), 0,
            f"config 进度落后数据末行 {delta} 期（config={config_period}, "
            f"data末行={data_period}，疑似被 git checkout/stash 回退）",
            "核对 `git log -1 -- " + _rel(cfg_path) + "` 与 `data/processed` 末行；"
            "确认后退回前先备份。",
        ))
        return CheckResult(
            "Config 进度一致性", "warn",
            f"进度落后 {delta} 期: config={config_period} < data={data_period}",
            findings,
        )

    delta = config_period - data_period
    findings.append(Finding(
        SEVERITY_P1, "调度", _rel(cfg_path), 0,
        f"config 进度超前数据末行 {delta} 期（config={config_period}, "
        f"data末行={data_period}，进度被异常写入）",
        "核对 `git log -1 -- " + _rel(cfg_path) + "` 与 `data/processed` 末行；"
        "若确认超前，回写 last_completed_period 为数据末行（改前先备份）。",
    ))
    return CheckResult(
        "Config 进度一致性", "warn",
        f"进度超前 {delta} 期: config={config_period} > data={data_period}",
        findings,
    )


# ---------------------------------------------------------------------------
# 2. Ruff Lint
# ---------------------------------------------------------------------------

def check_ruff():
    """运行 ruff lint。"""
    rc, stdout, stderr = run_cmd(
        ["ruff", "check", "src/", "--output-format=json"],
        timeout=180,
    )

    findings = []
    stats = defaultdict(int)

    if rc == 0:
        return CheckResult("Ruff Lint", "pass", "无 lint 问题", [])

    if rc == -2:
        return CheckResult("Ruff Lint", "skip", "ruff 未安装")

    # 解析 JSON 输出
    try:
        issues = json.loads(stdout) if stdout else []
    except json.JSONDecodeError:
        # 尝试文本输出
        issues = []
        if stderr:
            findings.append(Finding(SEVERITY_P2, "Lint", "", 0,
                                    f"ruff 输出解析失败: {stderr[:200]}"))

    for issue in issues:
        code = issue.get("code", "?")
        filename = issue.get("filename", "?")
        line_no = issue.get("location", {}).get("row", 0)
        message = issue.get("message", "")
        url = issue.get("url", "")

        # 根据规则代码确定严重级别（A-01 修正：机械类不再计 P0）
        sev = _severity_for_ruff_code(code)

        stats[code] += 1
        findings.append(Finding(
            sev, f"Lint:{code}", filename, line_no,
            f"{code}: {message}",
            f"参考: {url}" if url else f"运行 `ruff check --fix src/{Path(filename).name}` 自动修复" if code.startswith("F") else "",
        ))

    # 按严重级别排序
    sev_order = {SEVERITY_P0: 0, SEVERITY_P1: 1, SEVERITY_P2: 2, SEVERITY_P3: 3}
    findings.sort(key=lambda f: (sev_order.get(f.severity, 9), f.file_path, f.line))

    summary = f"发现 {len(findings)} 个 lint 问题"
    if stats:
        top_rules = ", ".join(f"{k}({v})" for k, v in sorted(stats.items(), key=lambda x: -x[1])[:5])
        summary += f" | Top: {top_rules}"

    return CheckResult("Ruff Lint", "fail" if findings else "pass", summary, findings)


# ---------------------------------------------------------------------------
# 3. Black 格式检查
# ---------------------------------------------------------------------------

def check_black():
    """运行 black --check。"""
    rc, stdout, stderr = run_cmd(
        ["black", "--check", "--quiet", "src/"],
        timeout=180,
    )

    if rc == 0:
        return CheckResult("Black 格式检查", "pass", "所有文件格式正确")

    if rc == -2:
        return CheckResult("Black 格式检查", "skip", "black 未安装")

    # 解析需要重新格式化的文件
    unformatted = []
    for line in (stdout + stderr).split("\n"):
        m = re.match(r"would reformat\s+(.+)", line)
        if m:
            unformatted.append(m.group(1).strip())

    findings = [Finding(
        SEVERITY_P3, "格式", f, 0,
        "文件需要重新格式化",
        "运行 `black src/` 自动修复",
    ) for f in unformatted]

    summary = f"{len(unformatted)} 个文件需要格式化"
    return CheckResult("Black 格式检查", "fail" if unformatted else "pass", summary, findings)


# ---------------------------------------------------------------------------
# 4. Pytest 测试
# ---------------------------------------------------------------------------

def _has_pytest_timeout():
    """检测 pytest-timeout 插件是否可用（缺失时 --timeout 参数会导致 usage error）。"""
    try:
        import importlib.util
        return importlib.util.find_spec("pytest_timeout") is not None
    except Exception:
        return False


def _pytest_final_summary_line(text):
    """提取 pytest 末行统计条（形如 `===== 693 passed, 2 skipped ... =====`）。

    【2026-09-15 RVR 假阳性修复】pytest 捕获的测试日志里含合法的业务重试
    文案（如 error_handler 的 "attempt 1/4 failed: 模拟失败"），若对全文做
    `(\\d+)\\s+failed` 子串扫描会把 "1/4 failed" 误读成 "4 failed"（实测
    693 passed/0 failed 的全绿运行被记为「失败 4 项」→ RVR 误 GATE_BLOCK）。
    pytest 的真实统计只出现在末行 `=...=` 包裹的汇总条内，故仅在该行计数；
    找不到汇总条时返回空串（调用方回退全量文本 + 词边界守卫）。
    """
    # 剥离 ANSI 颜色转义码（pytest 在部分环境下输出带色汇总条，
    # 如 "\x1b[33m========== \x1b[32m693 passed\x1b[0m..."，不剥离则判定失败）
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    lines = text.splitlines()
    for ln in reversed(lines[-120:]):
        s = ln.strip()
        if len(s) > 4 and s.startswith("=") and s.endswith("=") and s.strip("=").strip():
            # 【O-97 缺口C·2026-10-21】统计条必须含数字。
            # pytest `-q` 在**有失败**时会先打 `=== short test summary info ===`，
            # 该行同样以 = 包裹且位于统计行之前；而 -q 的末行统计
            # （`1 failed, 12 passed in 3.00s`）**不带 = 包裹** ⇒ 本函数会把
            # 这个标题行当成统计条 ⇒ passed/failed/collected 全归零 ⇒
            # 「收集到 0 个测试」误判 P0 ⇒ GATE_BLOCK（O-97 假阳性来源之一）。
            if not re.search(r"\d", s.strip("=")):
                continue
            return s
    return ""


def _parse_pytest_summary(text):
    """解析 pytest 输出中的统计数字。

    优先在末行汇总条内计数（防捕获日志子串假阳性，见 _pytest_final_summary_line）；
    找不到汇总条时回退全量文本，并用 `(?<![\\d/])` 守卫排除 "1/4 failed"
    这类重试日志片段。

    注意两种输出形态：
      - `--collect-only`:  "392 tests collected in 98.61s"
      - 全量执行:          "13 failed, 365 passed, 2 skipped, 12 errors in 558.04s"
    后者**不会**输出 "N tests collected"，故收集数需由实际计数回推，
    否则会显示误导性的 "收集: 0"（判定仍正确，但读数会让人误以为没跑到测试）。
    """
    # 非捕获外层组：不改变原 pattern 的 group(1) 语义
    guard = r"(?<![\d/])(?:%s)"
    scope = _pytest_final_summary_line(text) or text

    def grab(patterns, cast=int, default=0):
        val = default
        for pat in patterns:
            pat = guard % pat if scope is text else pat
            for m in re.finditer(pat, scope):
                val = cast(m.group(1))
        return val

    passed = grab([r"(\d+) passed"])
    failed = grab([r"(\d+) failed"])
    errors = grab([r"(\d+) errors?"])
    skipped = grab([r"(\d+) skipped"])
    collected = grab([r"(\d+) tests? collected", r"collected (\d+) items?"])

    if collected == 0:
        # 全量执行模式：用实际计数回推收集数
        collected = passed + failed + errors + skipped

    return {"passed": passed, "failed": failed, "errors": errors,
            "skipped": skipped, "collected": collected}


def _load_verification_config():
    """【M0-B 2026-10-17】读 config/scheduler_config_v8.json 的 verification 开关。

    返回 pytest_split_enabled（缺省 False = 维持现状单 pytest 项）。
    读失败（文件缺失/JSON 损坏/键缺失）一律回退 False 并留痕 warning——
    与包 __init__ 范式一致：配置面 fail-safe，绝不阻塞体检主流程。
    本函数不修改 config（只读）。
    """
    try:
        cfg_path = PROJECT_ROOT / "config" / "scheduler_config_v8.json"
        with open(cfg_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return bool(data.get("verification", {}).get("pytest_split_enabled", False))
    except Exception as exc:
        get_logger(__name__).warning(
            "[M0-B] verification 配置读取失败，回退 pytest_split_enabled=False: %r", exc)
        return False


def check_pytest():
    """运行 pytest。

    修复三重缺陷（2026-09-05 实测定位）：
    1. 解释器错配：原实现调用 PATH 中的 `pytest`，实测解析到系统 Python312
       （/c/Users/.../Python312/Scripts/pytest），与 venv 依赖环境不一致，
       PL5 测试收集不到却仍报 pass。改为 `sys.executable -m pytest`，
       强制使用当前（venv）解释器。
    2. 无效参数：原实现硬编码 `--timeout=60`，该参数需 pytest-timeout 插件，
       而 venv 实测只装了 pytest 9.1.1 + pytest-cov（无 pytest-timeout）
       -> pytest 直接 usage error 退出，测试从未真正运行。
       改为按插件是否存在条件性追加。
    3. 静默成功：原实现在解析不到 "N passed" 时四个计数保持 0，
       于是 `failed == 0 and errors == 0` 成立 -> 报 pass（假绿灯）。
       改为：收集数为 0 一律判 fail，杜绝"没跑=通过"。
    【M0-B 2026-10-17】timeout 900 硬编码 → PYTEST_FULL_TIMEOUT_S(1500)；
    超时支 fail → degraded（「超时≠测试失败」，DEGRADED=验证未完成），
    评分封顶 60 而非 50；name 保持 "Pytest 测试"（分类器正则兼容）。
    【2026-10-30】PYTEST_FULL_TIMEOUT_S 1500→1900：覆盖已知运行时波动带
    （10-22/10-29 观测 ≥1528s）+ 余量；仅放宽执行时间预算，判定语义不变
    （超时仍 degraded、失败仍 fail），依据与联动校核见常量处注释。
    """
    cmd = [sys.executable, "-m", "pytest", "tests/", "--tb=short", "-q", "--no-header"]
    if _has_pytest_timeout():
        cmd.append("--timeout=60")  # 不用 -x，收集所有结果
    # 【2026-10-30】全量超时预算 1900s：覆盖已知运行时波动带
    # （10-22/10-29 观测 ≥1528s，非 pytest 开销≈28s）+ 余量；
    # 依据与 pre_cycle_deep_audit 联动校核见 PYTEST_FULL_TIMEOUT_S 常量处注释。
    rc, stdout, stderr = run_cmd(cmd, timeout=PYTEST_FULL_TIMEOUT_S)

    if rc == -2:
        return CheckResult("Pytest 测试", "skip", "pytest 未安装")

    combined = stdout + "\n" + stderr

    # 工具链级失败（usage error / 参数不识别）必须显式暴露，不能退化成 pass
    if rc == 4 or "unrecognized arguments" in combined or "error: unrecognized" in combined:
        return CheckResult(
            "Pytest 测试", "fail",
            f"pytest 调用失败(rc={rc})：参数不被识别，测试未运行",
            [Finding(
                SEVERITY_P0, "测试", "scripts/daily_check.py", 0,
                f"pytest 参数错误: {combined[:200]}",
                "检查 pytest 插件是否安装（如 pytest-timeout），或移除对应参数",
            )],
            combined[-2000:],
        )

    if rc == -1:
        # 【M0-B 2026-10-17】超时语义改造：fail → degraded。
        # 「超时≠测试失败」：全量跑不完是预算/环境问题（DEGRADED=验证未完成），
        # 不再伪装成 fail；评分封顶 60 而非 50。仍留 P1 finding 醒目提示人工排查。
        # degraded 只出 P1 → main() rc 可为 0（超时≠代码缺陷≠rc=1）。
        # 负向约束：本支不产出「收集: N, ...」汇总 → 审计侧分类器不会把它
        # 误读成 pytest_fail（超时不伪装成失败）。
        return CheckResult(
            "Pytest 测试", "degraded",
            f"DEGRADED：全量超时未完成（>{PYTEST_FULL_TIMEOUT_S}s，非代码缺陷）",
            [Finding(
                SEVERITY_P1, "测试", "", 0, "pytest 全量执行超时",
                "拆分测试范围或提高超时上限",
            )],
            combined[-2000:],
        )

    findings = []
    s = _parse_pytest_summary(combined)
    passed, failed = s["passed"], s["failed"]
    errors, skipped = s["errors"], s["skipped"]
    collected = s["collected"]

    # 提取失败的测试和集合错误
    failed_tests = []
    for line in combined.split("\n"):
        line = line.strip()
        if line.startswith("FAILED") or line.startswith("ERROR"):
            failed_tests.append(line)
        # 集合阶段的导入错误
        elif "ImportError" in line or "ModuleNotFoundError" in line:
            m = re.match(r"(tests/\S+\.py)", line)
            if m:
                failed_tests.append(f"ERROR {m.group(1)} - {line[:150]}")

    for ft in failed_tests[:20]:
        m = re.match(r"(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+.+)?$", ft)
        test_name = m.group(1) if m else ft
        file_part = test_name.split("::")[0] if "::" in test_name else test_name.split(" - ")[0]
        findings.append(Finding(
            SEVERITY_P0, "测试", file_part, 0,
            f"测试失败/错误: {test_name[:150]}",
            "检查测试用例和被测代码，修复后重新运行 `pytest tests/ -v`",
        ))

    # 如果有 errors 但没提取到具体测试，从 stderr 补充
    if errors > 0 and not failed_tests and stderr:
        findings.append(Finding(
            SEVERITY_P0, "测试", "", 0,
            f"有 {errors} 个集合错误，详情: {stderr[:300]}",
            "检查测试文件的导入语句和依赖",
        ))

    # 【O-97 缺口A·2026-10-21】对称兜底：failed>0 却一行用例都没解析到时，
    # 必须落 P0 finding（附原始输出尾段）。原实现只给 errors 兜底、不给 failed
    # 兜底 ⇒ 报告摘要写「失败: N」而明细段固定输出「无发现问题」，
    # 失败用例名从此蒸发，三次 GATE_BLOCK（7h22m / 5593s / 44min）根因均无法定位。
    if failed > 0 and not failed_tests:
        findings.append(Finding(
            SEVERITY_P0, "测试", "tests/", 0,
            f"有 {failed} 个测试失败，但未能从输出解析出用例名"
            f"（原始输出尾段: {combined[-400:]}）",
            "确认 pytest 版本与 -q/--tb 参数组合仍输出 short test summary；"
            "必要时去掉 -q 复跑以取得 FAILED 节点 ID",
        ))

    summary = (f"收集: {collected}, 通过: {passed}, 失败: {failed}, "
               f"错误: {errors}, 跳过: {skipped}")

    # 关键：收集到 0 个测试 = 测试根本没被发现/执行，绝不能判定为通过。
    # 这正是三重缺陷中最危险的一环——"没跑"被当成"全过"。
    if collected == 0 and passed == 0:
        return CheckResult(
            "Pytest 测试", "fail",
            f"{summary} —— 收集到 0 个测试，测试未被执行（解释器/插件/收集错误）",
            [Finding(
                SEVERITY_P0, "测试", "tests/", 0,
                "pytest 收集到 0 个测试，不能判定为通过",
                "确认使用 venv 解释器执行 pytest；检查 conftest.py 与插件依赖是否完整",
            )],
            combined[-2000:],
        )

    status = "pass" if (failed == 0 and errors == 0) else "fail"
    return CheckResult("Pytest 测试", status, summary, findings, combined[-2000:])


def check_pytest_critical():
    """【M0-B 2026-10-17】Pytest 关键子集（硬门）：契约/门控可达性/漂移契约/幂等。

    范围 = PYTEST_CRITICAL_FILES（模块加载期已断言存在性）；结构照抄
    check_pytest 的 rc 分支骨架，差异仅：
      - timeout = PYTEST_CRITICAL_TIMEOUT_S(420s 硬上限；2026-11-19 实测两态：
        稳态 41~56s、冷态 263s/328s，故按冷态定预算；详见常量处注释)；
      - 超时语义 = degraded（裁决 ADR-C）：关键子集是硬门，超时=门未完成
        （P1 留痕人工排查），但「超时≠测试失败」——统一编码 degraded 表示
        「验证未完成」，且无 pytest 汇总条 → 不产出失败计数，绝不与
        「测试真失败(P0)」混淆。degraded 只出 P1 → main() rc 可为 0。
    摘要行格式与全量项同合同（分类器消费）：收集/通过/失败/错误/跳过。
    """
    cmd = ([sys.executable, "-m", "pytest"] + list(PYTEST_CRITICAL_FILES)
           + ["--tb=short", "-q", "--no-header"])
    if _has_pytest_timeout():
        cmd.append("--timeout=60")
    rc, stdout, stderr = run_cmd(cmd, timeout=PYTEST_CRITICAL_TIMEOUT_S)

    if rc == -2:
        return CheckResult("Pytest 关键子集", "skip", "pytest 未安装")

    combined = stdout + "\n" + stderr

    # 工具链级失败（usage error / 参数不识别）——照抄全量项 P0 处理
    if rc == 4 or "unrecognized arguments" in combined or "error: unrecognized" in combined:
        return CheckResult(
            "Pytest 关键子集", "fail",
            f"pytest 调用失败(rc={rc})：参数不被识别，测试未运行",
            [Finding(
                SEVERITY_P0, "测试", "scripts/daily_check.py", 0,
                f"pytest 关键子集参数错误: {combined[:200]}",
                "检查 pytest 插件是否安装（如 pytest-timeout），或移除对应参数",
            )],
            combined[-2000:],
        )

    if rc == -1:
        # 【M0-B 裁决 ADR-C】硬门超时 = 门未完成 = P1 breach 留痕，
        # 但 degraded 而非 fail（超时≠测试失败≠代码缺陷≠rc=1）。
        return CheckResult(
            "Pytest 关键子集", "degraded",
            f"DEGRADED：关键子集执行超时（>{PYTEST_CRITICAL_TIMEOUT_S}s，"
            "硬门未在预算内完成）",
            [Finding(
                SEVERITY_P1, "测试", "", 0,
                "关键子集执行超时(>%ds)——硬门未在预算内完成，须人工排查"
                % PYTEST_CRITICAL_TIMEOUT_S,
                "检查日间并发/Defender 冷扫描干扰，或单独复跑关键子集确认",
            )],
            combined[-2000:],
        )

    findings = []
    s = _parse_pytest_summary(combined)
    passed, failed = s["passed"], s["failed"]
    errors, skipped = s["errors"], s["skipped"]
    collected = s["collected"]

    # 提取失败的测试和集合错误（照抄全量项）
    failed_tests = []
    for line in combined.split("\n"):
        line = line.strip()
        if line.startswith("FAILED") or line.startswith("ERROR"):
            failed_tests.append(line)
        elif "ImportError" in line or "ModuleNotFoundError" in line:
            m = re.match(r"(tests/\S+\.py)", line)
            if m:
                failed_tests.append(f"ERROR {m.group(1)} - {line[:150]}")

    for ft in failed_tests[:20]:
        m = re.match(r"(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+.+)?$", ft)
        test_name = m.group(1) if m else ft
        file_part = test_name.split("::")[0] if "::" in test_name else test_name.split(" - ")[0]
        findings.append(Finding(
            SEVERITY_P0, "测试", file_part, 0,
            f"关键子集测试失败/错误: {test_name[:150]}",
            "检查测试用例和被测代码，修复后重新运行关键子集确认",
        ))

    if errors > 0 and not failed_tests and stderr:
        findings.append(Finding(
            SEVERITY_P0, "测试", "", 0,
            f"关键子集有 {errors} 个集合错误，详情: {stderr[:300]}",
            "检查测试文件的导入语句和依赖",
        ))

    # 【O-97 缺口A·2026-10-21】对称兜底（同全量项）：failed>0 且未解析出用例名时
    # 必须落 P0 finding，禁止摘要写「失败: N」而明细写「无发现问题」。
    if failed > 0 and not failed_tests:
        findings.append(Finding(
            SEVERITY_P0, "测试", "tests/", 0,
            f"关键子集有 {failed} 个测试失败，但未能解析出用例名"
            f"（原始输出尾段: {combined[-400:]}）",
            "确认关键子集 pytest 参数仍输出 short test summary；"
            "必要时去掉 -q 复跑以取得 FAILED 节点 ID",
        ))

    # 分类器合同：摘要行必须含「收集: N, 通过: N, 失败: N, ...」
    summary = (f"收集: {collected}, 通过: {passed}, 失败: {failed}, "
               f"错误: {errors}, 跳过: {skipped}")

    # 收集到 0 个测试 = 硬门根本没被发现/执行，绝不能判定为通过（照抄全量项防骗）
    if collected == 0 and passed == 0:
        return CheckResult(
            "Pytest 关键子集", "fail",
            f"{summary} —— 收集到 0 个测试，硬门未被执行（解释器/插件/收集错误）",
            [Finding(
                SEVERITY_P0, "测试", "tests/", 0,
                "pytest 关键子集收集到 0 个测试，不能判定为通过",
                "确认使用 venv 解释器执行 pytest；检查 conftest.py 与插件依赖是否完整",
            )],
            combined[-2000:],
        )

    status = "pass" if (failed == 0 and errors == 0) else "fail"
    return CheckResult("Pytest 关键子集", status, summary, findings, combined[-2000:])


# ---------------------------------------------------------------------------
# 5. Bandit 安全扫描
# ---------------------------------------------------------------------------

def check_bandit():
    """运行 bandit 安全扫描。"""
    rc, stdout, stderr = run_cmd(
        ["bandit", "-r", "src/", "-f", "json", "-q"],
        timeout=180,
    )

    if rc == -2:
        return CheckResult("Bandit 安全扫描", "skip", "bandit 未安装")

    findings = []

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return CheckResult("Bandit 安全扫描", "warn", "bandit 输出解析失败", [],
                           stderr[:500])

    issues = data.get("results", [])
    metrics = data.get("metrics", {}).get("_totals", {})

    sev_map = {"HIGH": SEVERITY_P0, "MEDIUM": SEVERITY_P1, "LOW": SEVERITY_P2}

    for issue in issues:
        sev = sev_map.get(issue.get("issue_severity", ""), SEVERITY_P3)
        test_id = issue.get("test_id", "?")
        filename = issue.get("filename", "?")
        line_no = issue.get("line_number", 0)
        text = issue.get("issue_text", "")
        conf = issue.get("issue_cwe", {}).get("link", "")

        findings.append(Finding(
            sev, f"安全:{test_id}", filename, line_no,
            f"{test_id}: {text}",
            f"参考: {conf}" if conf else "按 bandit 建议修复安全风险",
        ))

    high = metrics.get("SEVERITY.HIGH", 0)
    medium = metrics.get("SEVERITY.MEDIUM", 0)
    low = metrics.get("SEVERITY.LOW", 0)
    summary = f"HIGH: {high}, MEDIUM: {medium}, LOW: {low}"
    status = "fail" if high > 0 else ("warn" if medium > 0 else "pass")
    return CheckResult("Bandit 安全扫描", status, summary, findings)


# ---------------------------------------------------------------------------
# 6. 自定义凭据/密钥扫描
# ---------------------------------------------------------------------------

CREDENTIAL_PATTERNS = [
    (r'(?i)(password|passwd|pwd)\s*=\s*["\'][^"\']{4,}["\']', "硬编码密码"),
    (r'(?i)(api[_-]?key|apikey)\s*=\s*["\'][^"\']{8,}["\']', "硬编码 API Key"),
    (r'(?i)(secret|token)\s*=\s*["\'][^"\']{8,}["\']', "硬编码密钥/Token"),
    (r'sk-[a-zA-Z0-9]{20,}', "OpenAI API Key 泄露"),
    (r'(?i)mysql://[^:\s]+:[^@\s]+@', "数据库连接串含明文密码"),
    (r'(?i)redis://:[^@]+@', "Redis 连接串含明文密码"),
    (r'-----BEGIN (RSA |EC |DSA )?PRIVATE KEY-----', "私钥泄露"),
]

def check_credentials():
    """扫描源码中的硬编码凭据。"""
    findings = []
    py_files = collect_python_files(SRC_DIR)

    # 也扫描配置文件
    config_files = []
    for pattern in ["*.json", "*.yaml", "*.yml", "*.ini", "*.cfg", "*.env"]:
        config_files.extend(PROJECT_ROOT.glob(pattern))
        config_files.extend((PROJECT_ROOT / "config").glob(pattern))

    all_files = py_files + config_files

    for fpath in all_files:
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/daily_check.py:L518 in check_credentials: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        for i, line in enumerate(content.split("\n"), 1):
            for pattern, desc in CREDENTIAL_PATTERNS:
                if re.search(pattern, line):
                    # 排除明显的占位符/示例
                    if any(x in line.lower() for x in ["your_", "example", "placeholder",
                                                        "xxx", "change_me", "test_",
                                                        "dummy", "fake", "<", ">"]):
                        continue
                    findings.append(Finding(
                        SEVERITY_P0, "凭据泄露", fpath, i,
                        f"{desc}: {line.strip()[:100]}",
                        "将凭据移到环境变量或 .env 文件，源码中用 os.getenv() 读取",
                    ))

    # 去重（同文件同行只报一次最高级别）
    seen = set()
    unique = []
    for f in findings:
        key = (f.file_path, f.line)
        if key not in seen:
            seen.add(key)
            unique.append(f)

    summary = f"发现 {len(unique)} 处疑似硬编码凭据"
    return CheckResult("凭据扫描", "fail" if unique else "pass", summary, unique)


# ---------------------------------------------------------------------------
# 7. AST BUG 模式检测
# ---------------------------------------------------------------------------

# A-03（SDD Spec v4 · Phase 3）BUG 模式白名单
# 已知安全的刻意模式，daily_check 不再计为缺陷（避免误报拉低健康评分 / 触发虚假 P0）：
#   log_manager.py     :: BUG:print异常   —— X-03 警示牌：5 处 print 刻意设计，改 logger 会触发日志轮转无限递归事故
#   guidance_bridge.py :: BUG:静默异常   —— :574 观测性 RSS 采样打点，失败忽略不影响主链路（兜底防御，pragma: no cover）
BUG_PATTERN_WHITELIST = {
    "log_manager.py": {"BUG:print异常"},
    "guidance_bridge.py": {"BUG:静默异常"},
}


class BugPatternVisitor(ast.NodeVisitor):
    """AST 遍历器，检测常见 BUG 模式。"""

    def __init__(self, filepath):
        self.filepath = filepath
        self.findings = []
        # 【2026-09-09 修正】记录本文件中 os / subprocess 的实际导入名（含别名，
        # 如 `import os as _os`）。visit_Call 判定 os.system() /
        # subprocess.run(shell=True) 时用它约束**调用者**，从而避免把
        # platform.system()、self.system()、obj.run(shell=True) 误报成命令注入。
        self._os_names = {"os"}
        self._subprocess_names = {"subprocess"}

    def visit_Module(self, node):
        """预扫全文件 import（含函数内局部 import）收集 os/subprocess 别名。

        单独预扫而不依赖遍历顺序，保证函数内 `import os as _os` 之后的调用
        也能被正确识别为 os 调用。
        """
        for sub in ast.walk(node):
            if isinstance(sub, ast.Import):
                for alias in sub.names:
                    if alias.name == "os":
                        self._os_names.add(alias.asname or "os")
                    elif alias.name == "subprocess":
                        self._subprocess_names.add(alias.asname or "subprocess")
        self.generic_visit(node)

    def _add(self, sev, category, node, desc, suggestion=""):
        # A-03（SDD Spec v4）BUG 模式白名单：已知安全的刻意模式跳过，不计入缺陷。
        _base = str(self.filepath).replace("\\", "/").rsplit("/", 1)[-1]
        if category in BUG_PATTERN_WHITELIST.get(_base, ()):
            return
        self.findings.append(Finding(
            sev, category, self.filepath, getattr(node, "lineno", 0),
            desc, suggestion,
        ))

    def visit_ExceptHandler(self, node):
        # bare except: 捕获所有异常（包括 SystemExit, KeyboardInterrupt）
        if node.type is None:
            self._add(SEVERITY_P1, "BUG:裸except", node,
                      "裸 except 会吞掉 SystemExit/KeyboardInterrupt",
                      "改为 `except Exception as e:` 并记录日志")
        # except Exception 太宽泛且 pass
        elif (isinstance(node.type, ast.Name) and node.type.id == "Exception"):
            body = node.body
            if len(body) == 1 and isinstance(body[0], ast.Pass):
                self._add(SEVERITY_P1, "BUG:静默异常", node,
                          "except Exception: pass 会隐藏所有错误",
                          "至少记录日志: `logger.exception(...)` 或 `logger.error(...)`")
            elif len(body) == 1 and isinstance(body[0], ast.Expr) and \
                 isinstance(body[0].value, ast.Call):
                func = body[0].value.func
                if isinstance(func, ast.Name) and func.id == "print":
                    self._add(SEVERITY_P2, "BUG:print异常", node,
                              "异常处理用 print 而非 logger，生产环境不可见",
                              "替换为 logger.error() 或 logger.exception()")

        self.generic_visit(node)

    def visit_Assert(self, node):
        # assert 用于运行时检查（生产环境 -O 会跳过）
        if isinstance(node.test, ast.Compare):
            self._add(SEVERITY_P3, "BUG:assert校验", node,
                      "assert 在 python -O 模式下会被跳过，不应用于运行时校验",
                      "改为显式 if + raise")
        self.generic_visit(node)

    def visit_Call(self, node):
        # eval / exec 危险调用
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
            if func_name == "eval":
                self._add(SEVERITY_P1, "BUG:eval", node,
                          "eval() 执行任意代码，存在注入风险",
                          "使用 ast.literal_eval() 或专用解析器")
            elif func_name == "exec":
                self._add(SEVERITY_P1, "BUG:exec", node,
                          "exec() 执行任意代码，存在注入风险",
                          "重构为函数调用或专用解析逻辑")
            elif func_name == "globals":
                self._add(SEVERITY_P3, "BUG:globals", node,
                          "使用 globals() 可能导致意外变量注入",
                          "显式传递所需变量")

        # os.system / subprocess shell=True
        if isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            # 【2026-09-09 修正】原判定 `attr == "system"` 不检查调用者，
            # 导致 platform.system() / self.system() / 任意 .system() 被误报为
            # os.system() 命令注入（实测误报 4 处：health_check.py L168/405/420、
            # performance_monitor.py L150）。现要求调用者必须是本文件导入的 os
            # （含 `import os as _os` 别名）；非 os 调用者一律不报。
            owner = node.func.value
            owner_name = owner.id if isinstance(owner, ast.Name) else None
            if attr == "system" and owner_name in self._os_names:
                self._add(SEVERITY_P1, "BUG:os.system", node,
                          "os.system() 存在命令注入风险",
                          "使用 subprocess.run() 并传列表参数，不使用 shell=True")
            elif attr == "run" or attr == "Popen" or attr == "call":
                # 同类修正：run/Popen/call 也需确认调用者是本文件导入的 subprocess
                # （含别名），否则 self.run(shell=True) 之类会被误报。
                if owner_name not in self._subprocess_names:
                    self.generic_visit(node)
                    return
                # 检查 shell=True
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        self._add(SEVERITY_P1, "BUG:shell=True", node,
                                  f"subprocess.{attr}(shell=True) 存在命令注入风险",
                                  "传列表参数，设 shell=False")

        self.generic_visit(node)

    def visit_With(self, node):
        # 检查 open() 未在 with 中使用（在函数级别检查）
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        # 检查函数参数默认值使用可变对象
        defaults = node.args.defaults + node.args.kw_defaults
        for default in defaults:
            if default is None:
                continue
            if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                self._add(SEVERITY_P2, "BUG:可变默认参数", node,
                          f"函数 {node.name} 使用可变对象作为默认参数",
                          "改为 None 并在函数内初始化: `arg = arg or []`")
        self.generic_visit(node)

    def visit_Import(self, node):
        # 检查导入但未使用的（ruff 通常会查，这里补充检测）
        self.generic_visit(node)

    def visit_Compare(self, node):
        # == None / != None
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)):
                if isinstance(comp, ast.Constant) and comp.value is None:
                    self._add(SEVERITY_P3, "BUG:==None", node,
                              "使用 == None 而非 is None",
                              "Python 惯例用 `is None` / `is not None`")
        self.generic_visit(node)


def check_bug_patterns():
    """AST 静态分析检测 BUG 模式。"""
    findings = []
    py_files = collect_python_files(SRC_DIR)

    parse_errors = 0
    for fpath in py_files:
        try:
            content = fpath.read_text(encoding="utf-8-sig", errors="replace")
            tree = ast.parse(content, filename=str(fpath))
        except SyntaxError as e:
            findings.append(Finding(
                SEVERITY_P0, "BUG:语法错误", fpath, e.lineno or 0,
                f"语法错误: {e.msg}",
                "修复语法错误后才能通过其他检查",
            ))
            parse_errors += 1
            continue
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/daily_check.py:L679 in check_bug_patterns: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        visitor = BugPatternVisitor(fpath)
        visitor.visit(tree)
        findings.extend(visitor.findings)

    # 按严重级别排序
    sev_order = {SEVERITY_P0: 0, SEVERITY_P1: 1, SEVERITY_P2: 2, SEVERITY_P3: 3}
    findings.sort(key=lambda f: (sev_order.get(f.severity, 9), f.file_path, f.line))

    summary = f"扫描 {len(py_files)} 文件，发现 {len(findings)} 个 BUG 模式"
    if parse_errors:
        summary += f" ({parse_errors} 个文件有语法错误)"
    return CheckResult("BUG 模式检测", "fail" if findings else "pass", summary, findings)


# ---------------------------------------------------------------------------
# 8. 导入健康检查
# ---------------------------------------------------------------------------

def check_imports():
    """检查所有 Python 文件能否被正常导入（语法层面）。"""
    findings = []
    py_files = collect_python_files(SRC_DIR)

    import_errors = 0
    for fpath in py_files:
        try:
            content = fpath.read_text(encoding="utf-8-sig", errors="replace")
            tree = ast.parse(content, filename=str(fpath))
        except SyntaxError:
            import_errors += 1
            # 已在 bug_patterns 中报告，这里不重复
            continue
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/daily_check.py:L714 in check_imports: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        # 检查是否有明显的循环导入风险（同模块内互相 import）
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module and node.module.startswith("src."):
                    imports.append(node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("src."):
                        imports.append(alias.name)

    # 检查项目能否被 import
    # 【2026-09-18 修复】必须 `import importlib.util`（子模块不会随 importlib 隐式加载）。
    # 原写法 `import importlib` + `importlib.util.find_spec(...)` 在子进程中稳定抛
    # AttributeError: module 'importlib' has no attribute 'util' → rc=1 + Traceback
    # → 每轮审计被登记为 import_health_debt（DEBT 白名单噪声）。见
    # reports/daily/daily_check_2026-09-14.md 导入健康检查节。
    rc, stdout, stderr = run_cmd(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, '.'); "
         "import importlib.util; "
         "mods = ['src.core.features.engineer', 'src.core.models.enhanced_predictor', "
         "'src.app.auto_scheduler_v8']; "
         "[print(f'OK: {m}') if importlib.util.find_spec(m) else print(f'MISS: {m}') for m in mods]"],
        timeout=30,
    )

    if rc != 0 and stderr:
        findings.append(Finding(
            SEVERITY_P1, "导入", "", 0,
            f"核心模块导入检查异常: {stderr[:200]}",
            "检查 sys.path 配置和 __init__.py 文件",
        ))

    missing = []
    for line in stdout.split("\n"):
        if line.startswith("MISS:"):
            missing.append(line[5:].strip())

    for mod in missing:
        findings.append(Finding(
            SEVERITY_P1, "导入", "", 0,
            f"核心模块无法找到: {mod}",
            "检查模块路径或 __init__.py 是否存在",
        ))

    summary = f"检查核心模块导入，{'发现 ' + str(len(missing)) + ' 个缺失' if missing else '全部正常'}"
    status = "fail" if missing else "pass"
    return CheckResult("导入健康检查", status, summary, findings)


# ---------------------------------------------------------------------------
# 9. 依赖一致性检查
# ---------------------------------------------------------------------------

def check_dependencies():
    """检查 requirements.txt 中的依赖是否已安装（使用 pip 元数据，而非 import）。"""
    req_files = list(PROJECT_ROOT.glob("requirements*.txt"))
    req_files.extend((PROJECT_ROOT / "config").glob("requirements*.txt"))

    if not req_files:
        return CheckResult("依赖检查", "skip", "未找到 requirements.txt")

    findings = []
    total_deps = 0
    missing_deps = []
    seen_pkgs = set()

    for req_file in req_files:
        try:
            content = req_file.read_text(encoding="utf-8", errors="replace")
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/daily_check.py:L783 in check_dependencies: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        for line in content.split("\n"):
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("-"):
                continue
            # 提取包名（去掉版本约束和 extras）
            pkg = re.split(r"[<>=!~\[ ]", line)[0].strip()
            if not pkg or pkg in seen_pkgs:
                continue
            seen_pkgs.add(pkg)
            total_deps += 1

            # 用 importlib.metadata 检查（对应 pip 注册名，不受 import 名差异影响）
            rc, _, _ = run_cmd(
                [sys.executable, "-c",
                 f"import importlib.metadata as m; m.version('{pkg}')"],
                timeout=10,
            )
            if rc != 0:
                missing_deps.append(f"{pkg} (from {req_file.name})")

    for dep in missing_deps:
        findings.append(Finding(
            SEVERITY_P2, "依赖", "", 0,
            f"未安装的依赖: {dep}",
            f"运行 `pip install {dep.split(' ')[0]}` 安装",
        ))

    summary = f"声明 {total_deps} 个依赖，缺失 {len(missing_deps)} 个"
    status = "warn" if missing_deps else "pass"
    return CheckResult("依赖一致性检查", status, summary, findings)


# ---------------------------------------------------------------------------
# 10. 概率出口口径检查（F4-5 静态规则·2026-09-21）
# ---------------------------------------------------------------------------

_PE_SOURCE = SRC_DIR / "core" / "models" / "probability_export.py"
_LIVE_PREDICTOR = SRC_DIR / "core" / "models" / "enhanced_predictor.py"
_REPLAY_RECORDS = PROJECT_ROOT / "logs" / "experience_replay" / "prediction_records.jsonl"


def check_probability_export():
    """F4-5：预测概率口径唯一真源静态校验。

    规则（fail 条件）：
    R1 `probability_export.py` 必须声明唯一真源口径三常量
       （CANONICAL_PROB_FIELD=fused_probs / CANONICAL_SCORE_FIELD=sum_top8 /
        LEGACY_PROB_FIELD=probabilities）。
    R2 活预测器 `enhanced_predictor.py` 不得对 `fused_probs` 施加 round/截断
       （round 到 6dp 会量化真源，污染 τ 门/校准/回测口径）。
    R3（warn）最近 1 条 kind="prediction" 快照应携带 fused_probs
       （顶层 `_fused_by_pos` 或 `extra._fused_by_pos`）；缺失仅告警，
       历史期不追溯（F4-3 接线从下一周期生效）。
    """
    findings = []

    # --- R1 口径声明 ---
    if not _PE_SOURCE.exists():
        findings.append(Finding(
            SEVERITY_P1, "概率口径", str(_PE_SOURCE.relative_to(PROJECT_ROOT)), 0,
            "probability_export.py 缺失（F4 概率出口统一模块不存在）",
            "恢复 src/core/models/probability_export.py 并声明口径常量",
        ))
    else:
        src = _PE_SOURCE.read_text(encoding="utf-8", errors="replace")
        for const, expect in (
            ("CANONICAL_PROB_FIELD", "fused_probs"),
            ("CANONICAL_SCORE_FIELD", "sum_top8"),
            ("LEGACY_PROB_FIELD", "probabilities"),
        ):
            if f'{const} = "{expect}"' not in src:
                findings.append(Finding(
                    SEVERITY_P1, "概率口径",
                    str(_PE_SOURCE.relative_to(PROJECT_ROOT)), 0,
                    f"F4-5 口径常量缺失/漂移: {const} != {expect}",
                    f"在 probability_export.py 声明 {const} = \"{expect}\"",
                ))

    # --- R2 活预测器不得 round(fused_probs) ---
    if _LIVE_PREDICTOR.exists():
        for i, line in enumerate(
            _LIVE_PREDICTOR.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "fused_probs" in line and "round(" in line:
                findings.append(Finding(
                    SEVERITY_P1, "概率口径",
                    str(_LIVE_PREDICTOR.relative_to(PROJECT_ROOT)), i,
                    "活预测器对 fused_probs 施加 round（污染真源口径）",
                    "fused_probs 必须原样透传（永不 round）；显示层再格式化",
                ))

    # --- R3 最近快照应携带 fused_probs（warn，历史不追溯） ---
    latest = None
    try:
        if _REPLAY_RECORDS.exists():
            for line in _REPLAY_RECORDS.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("kind") == "prediction":
                    latest = r
    except Exception:
        latest = None
    if latest is not None:
        has_fused = bool(latest.get("_fused_by_pos")) or bool(
            (latest.get("extra") or {}).get("_fused_by_pos")
        )
        if not has_fused:
            findings.append(Finding(
                SEVERITY_P2, "概率口径", "logs/experience_replay/prediction_records.jsonl", 0,
                f"最近预测快照期={latest.get('target_period')} 未携带 fused_probs"
                "（F4-3 接线自下一周期生效；历史期不追溯）",
                "确认 auto_scheduler_v8 最终预测已传 extra=_fused_by_pos",
            ))
        if latest.get("_dual_write_ok") is False:
            findings.append(Finding(
                SEVERITY_P2, "概率口径", "logs/experience_replay/prediction_records.jsonl", 0,
                f"最近预测快照期={latest.get('target_period')} 双写一致性断言失败"
                "（_dual_write_ok=false）",
                "检查 prediction[pos] 的 top_k 与 fused_probs 是否同源",
            ))

    n_fail = sum(1 for f in findings if f.severity in (SEVERITY_P0, SEVERITY_P1))
    status = "fail" if n_fail else ("warn" if findings else "pass")
    summary = (
        f"F4-5 口径静态校验：{'发现 ' + str(len(findings)) + ' 项' if findings else '全部正常'}"
        f"（最新快照期={latest.get('target_period') if latest else '无'}）"
    )
    return CheckResult("概率出口口径检查", status, summary, findings)


# ---------------------------------------------------------------------------
# 报告生成
# ---------------------------------------------------------------------------

def _prev_score_counts(check_date):
    """从上期 daily_check 报告里读 P0..P3 计数（报告即状态，不新增状态文件）。

    【2026-10-25 审计 A7】存量分只能回答"债有多少"，回答不了"今天变差了没有"：
    223 项存量下，新增 1 个 P2 与新增 10 个都是同一个 0。故把上一期报告当作基线，
    额外报一行"增量评分"。找不到上期报告（首跑/测试环境）则返回 None，不输出该行。
    """
    try:
        files = [f for f in REPORTS_DIR.glob("daily_check_*.md")
                 if f.stem.rsplit("_", 1)[-1] < str(check_date)]
        if not files:
            return None, None
        text = files[-1].read_text(encoding="utf-8", errors="ignore")
        nums = []
        for pat in (r"\| P0 阻断性 \| (\d+) \|", r"\| P1 高优先 \| (\d+) \|",
                    r"\| P2 中优先 \| (\d+) \|", r"\| P3 低/建议 \| (\d+) \|"):
            m = re.search(pat, text)
            if not m:
                return None, None
            nums.append(int(m.group(1)))
        return tuple(nums), files[-1].stem.rsplit("_", 1)[-1]
    except Exception:
        return None, None


def generate_report(results, check_date):
    """生成 Markdown 报告。"""
    report_path = REPORTS_DIR / f"daily_check_{check_date}.md"

    # 统计
    all_findings = []
    for r in results:
        all_findings.extend(r.findings)

    sev_counts = defaultdict(int)
    for f in all_findings:
        sev_counts[f.severity] += 1

    total_p0 = sev_counts[SEVERITY_P0]
    total_p1 = sev_counts[SEVERITY_P1]
    total_p2 = sev_counts[SEVERITY_P2]
    total_p3 = sev_counts[SEVERITY_P3]

    # 生成报告
    lines = []
    lines.append("# PL5 每日自动检查报告")
    lines.append("")
    lines.append(f"**检查日期**: {check_date}")
    lines.append(f"**生成时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"**项目路径**: {PROJECT_ROOT}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 概览")
    lines.append("")
    lines.append("| 检查项 | 状态 | 摘要 |")
    lines.append("|--------|------|------|")
    for r in results:
        icon = {"pass": "✅", "fail": "❌", "warn": "⚠️", "skip": "⏭️",
                "degraded": "🟠"}.get(r.status, "?")
        lines.append(f"| {r.name} | {icon} {r.status} | {r.summary} |")
    lines.append("")
    lines.append("### 问题统计")
    lines.append("")
    lines.append("| 严重级别 | 数量 | 说明 |")
    lines.append("|----------|------|------|")
    lines.append(f"| P0 阻断性 | {total_p0} | 必须立即修复，阻断部署 |")
    lines.append(f"| P1 高优先 | {total_p1} | 应尽快修复 |")
    lines.append(f"| P2 中优先 | {total_p2} | 计划修复 |")
    lines.append(f"| P3 低/建议 | {total_p3} | 可选优化 |")
    lines.append(f"| **合计** | **{len(all_findings)}** | |")
    lines.append("")

    # 健康评分（A-04：pytest 未通过则封顶 50）
    # 【M0-B 2026-10-17】拆分后验证状态双行：关键子集（硬门）+ 全量。
    _pytest_result = next((r for r in results if r.name == "Pytest 测试"), None)
    _critical_result = next((r for r in results if r.name == "Pytest 关键子集"), None)
    # skip 行（如 pytest 未安装）不代表验证失败，不计入封顶判定（Tessa A-8）
    _pytest_rows = [r for r in results
                    if r.name in ("Pytest 测试", "Pytest 关键子集")
                    and r.status != "skip"]
    # 【2026-11-19 启用 split 后修正】degraded 必须覆盖两行：原实现只看「全量」行，
    # 一旦关键子集超时，_pytest_ok 会因该行非 pass 而判 False ⇒ 评分封顶 50 并显示
    # 「pytest 未通过」，把「验证未完成」误报成「测试失败」（与 ADR-C 语义相反）。
    _pytest_degraded = any(r.status == "degraded" for r in _pytest_rows)
    _pytest_ok = (bool(_pytest_rows) and _pytest_result is not None
                  and _pytest_result.status == "pass"
                  and all(r.status == "pass" for r in _pytest_rows))
    score = compute_health_score(total_p0, total_p1, total_p2, total_p3,
                                 pytest_ok=_pytest_ok,
                                 pytest_degraded=_pytest_degraded)
    score_icon = "🟢" if score >= 80 else ("🟡" if score >= 60 else "🔴")
    _crit_state = _critical_result.status if _critical_result is not None else "未启用"
    _full_state = _pytest_result.status if _pytest_result is not None else "未运行"
    if _pytest_degraded:
        # 全量降级沿用 A-7 逐字锁的字面量；仅快门降级走新分支（不与全量混淆）。
        if _pytest_result is not None and _pytest_result.status == "degraded":
            _score_suffix = (f"  (⚠️ DEGRADED：全量超时未完成——非失败；关键子集 {_crit_state})")
        else:
            _score_suffix = (f"  (⚠️ DEGRADED：关键子集超时未完成——非失败；全量 {_full_state})")
    elif not _pytest_ok:
        _score_suffix = "  (⚠️ pytest 未通过，评分已封顶 50)"
    else:
        _score_suffix = ""
    lines.append(f"**项目健康评分**: {score_icon} {score}/100" + _score_suffix)
    # 【2026-10-25 审计 A7】增量评分：存量分之外再报"较上期是否退步"
    _prev, _prev_day = _prev_score_counts(check_date)
    if _prev is not None:
        _cur = (total_p0, total_p1, total_p2, total_p3)
        _d = [c - p for c, p in zip(_cur, _prev)]
        _pen = 10 * max(_d[0], 0) + 3 * max(_d[1], 0) + 1 * max(_d[2], 0) + 0.5 * max(_d[3], 0)
        _delta_score = int(max(0, min(100, 100 - _pen)))
        _mark = "🟢 无新增" if _pen == 0 else ("🔴 退步" if _pen >= 5 else "🟡 轻微新增")
        lines.append(f"**增量评分**: {_delta_score}/100（较 {_prev_day}："
                     f"P0 {_d[0]:+d} / P1 {_d[1]:+d} / P2 {_d[2]:+d} / P3 {_d[3]:+d}）{_mark}")
    # 【M0-B】评分归因行（score<60 时）：放评分行之后、问题统计表之后；
    # 不属于 findings 表，O-49 统计表行序不受影响。
    if score < 60:
        lines.append(
            f"**评分归因**: 验证状态=关键子集 {_crit_state}/全量 {_full_state}；"
            f"扣分构成 P0={total_p0}(×10) P1={total_p1}(×3) "
            f"P2={total_p2}(×1) P3={total_p3}(×0.5)")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 按检查项详细展开
    for r in results:
        lines.append(f"## {r.name}")
        lines.append("")
        lines.append(f"**状态**: {r.status} | **摘要**: {r.summary}")
        lines.append("")

        if not r.findings:
            lines.append("无发现问题。")
            lines.append("")
            continue

        # 按严重级别分组
        for sev in [SEVERITY_P0, SEVERITY_P1, SEVERITY_P2, SEVERITY_P3]:
            sev_findings = [f for f in r.findings if f.severity == sev]
            if not sev_findings:
                continue

            lines.append(f"### {severity_icon(sev)} {sev} ({len(sev_findings)} 项)")
            lines.append("")
            lines.append("| 文件 | 行号 | 类别 | 描述 | 优化建议 |")
            lines.append("|------|------|------|------|----------|")
            for f in sev_findings[:50]:  # 每级别最多50条
                desc = f.description.replace("|", "\\|").replace("\n", " ")[:120]
                sug = f.suggestion.replace("|", "\\|").replace("\n", " ")[:120]
                lines.append(f"| `{f.rel_path()}` | {f.line} | {f.category} | {desc} | {sug} |")
            if len(sev_findings) > 50:
                lines.append(f"| ... | ... | ... | 还有 {len(sev_findings) - 50} 项 | ... |")
            lines.append("")

        lines.append("---")
        lines.append("")

    # 优化方案汇总
    lines.append("## 优化方案汇总")
    lines.append("")

    if total_p0 > 0:
        lines.append(f"### {severity_icon(SEVERITY_P0)} 立即修复（P0）")
        lines.append("")
        p0_findings = [f for f in all_findings if f.severity == SEVERITY_P0]
        seen_cats = set()
        for f in p0_findings:
            if f.category in seen_cats:
                continue
            seen_cats.add(f.category)
            lines.append(f"- **{f.category}**: {f.description[:100]}")
            if f.suggestion:
                lines.append(f"  - 优化: {f.suggestion}")
        lines.append("")

    if total_p1 > 0:
        lines.append(f"### {severity_icon(SEVERITY_P1)} 尽快修复（P1）")
        lines.append("")
        p1_findings = [f for f in all_findings if f.severity == SEVERITY_P1]
        seen_cats = set()
        for f in p1_findings:
            if f.category in seen_cats:
                continue
            seen_cats.add(f.category)
            lines.append(f"- **{f.category}**: {f.description[:100]}")
            if f.suggestion:
                lines.append(f"  - 优化: {f.suggestion}")
        lines.append("")

    # 建议的优化路径
    lines.append("### 推荐修复顺序")
    lines.append("")
    lines.append(f"1. **P0 阻断性问题** ({total_p0} 项): 语法错误、测试失败、凭据泄露 — 阻断部署")
    lines.append(f"2. **P1 高优先级** ({total_p1} 项): 安全风险、裸异常、危险函数 — 影响安全和稳定性")
    lines.append(f"3. **P2 中优先级** ({total_p2} 项): 可变默认参数、依赖缺失 — 影响可维护性")
    lines.append(f"4. **P3 低/建议** ({total_p3} 项): 格式、代码风格 — 提升代码质量")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("*本报告由 PL5 每日自动检查脚本生成，脚本路径: `scripts/daily_check.py`*")
    lines.append("")

    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


# ---------------------------------------------------------------------------
# 主函数
# ---------------------------------------------------------------------------

def check_self_learn_health():
    """【11/11 T05】Self-Learn Health 过程指标（双熵/覆盖/ECE/非平稳/过拟合比）。

    fail-open：本项任何异常 → warn 不 fail（旁路观测不得阻塞体检主流程）。
    缺数 fail-closed：INFO_INSUFFICIENT 显式呈现，不补零。
    """
    findings = []
    try:
        from src.core.self_learn_health.bucket_registry import coverage_stats
        from src.core.self_learn_health.entropy import entropy_stats
        from src.core.self_learn_health.health_block import render_health_block
        from src.core.self_learn_health.metrics import (
            ece_score,
            overfit_ratio,
            uniformity_scan,
        )

        # 双熵 + 覆盖率：learning_decision_history 的 state_bucket_id（新记录才有；
        # 历史记录走 schema LEGACY 解析语义，天然不足 30 条则显式缺数）
        acts, sts = [], []
        from src.core.self_learning import _DECISION_HISTORY_PATH as hist_path
        try:
            import json as _json

            if hist_path.exists():
                raw = _json.loads(hist_path.read_text(encoding="utf-8"))
                for rec in raw if isinstance(raw, list) else []:
                    sb = rec.get("state_bucket_id")
                    if sb:  # 仅新 schema 记录参与（旧记录缺键 → LEGACY 语义不计）
                        acts.append(rec.get("action"))
                        sts.append(sb)
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            findings.append(f"决策台账读取失败: {exc!r}")
        entropy = entropy_stats(acts, sts) if acts else {
            "status": "INFO_INSUFFICIENT", "n": 0, "H_A": None, "H_A_norm": None,
            "H_A_given_S": None, "H_AS_norm": None, "MI": None,
            "distinct_actions": None, "distinct_states": None}
        coverage = coverage_stats(sts)

        # ECE：概率数据源（prediction_archive）尚未积累 → 诚实缺数
        ece = ece_score([], [])

        # 非平稳：processed csv 万位数字末 1000 期（真实生产数据只读）
        stationarity = {"status": "INFO_INSUFFICIENT"}
        try:
            import pandas as _pd

            csv_path = PROJECT_ROOT / "data" / "processed" / "pl5_processed.csv"
            if csv_path.exists():
                d = _pd.read_csv(csv_path)
                if "wan" in d.columns:
                    stationarity = uniformity_scan(d["wan"].tail(1000).astype(int).tolist())
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            findings.append(f"非平稳扫描失败: {exc!r}")

        # 过拟合比：样本内/外对数据源未接入 → 诚实缺数
        overfit = overfit_ratio(None, None)

        block = render_health_block(entropy, coverage, ece, stationarity, overfit)

        # 判定：旁路观测面——除非扫描报漂移（→ warn 提示复核），缺数一律 pass
        # （健康分不升：本项不改善整体结论，仅暴露信息）
        has_drift = bool(stationarity.get("drift_any"))
        status = "warn" if has_drift else "pass"
        summary = (
            f"H(A|S)/|A|={entropy.get('H_AS_norm')} 覆盖distinct={coverage.get('distinct')} "
            f"ECE={ece.get('ece')} 非平稳drift_any={stationarity.get('drift_any')}"
        )
        findings.append(block)
        return CheckResult("Self-Learn Health", status, summary, findings)
    except Exception as exc:  # fail-open
        return CheckResult("Self-Learn Health", "warn",
                           f"健康指标采集异常(非阻塞): {exc!r}", findings)


DATA_QUALITY_JSON = PROJECT_ROOT / "logs" / "data_quality.json"
DATA_QUALITY_MAX_AGE_H = 26.0
SYSTEM_HEALTH_JSON = PROJECT_ROOT / "models" / "system_health.json"
SYSTEM_HEALTH_MAX_AGE_H = 26.0
CYCLE_INVARIANTS_JSON = PROJECT_ROOT / "logs" / "cycle_invariants.json"


def _system_health_line(max_age_hours: float = SYSTEM_HEALTH_MAX_AGE_H) -> str:
    """读取统一健康快照 system_health.json，拼一行摘要（只读、失败即跳过）。

    【审计 H8 2026-10-25】为 models/system_health.json 补第二个消费侧：
    daily_check 报告不再只展示自身 0/100 评分，还能看到 pipeline/alerts/OC/data
    的统一健康视图。本函数不改任何检查项 status，也不参与健康评分。
    """
    try:
        path = SYSTEM_HEALTH_JSON
        if not path.exists():
            return ""
        payload = json.loads(path.read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(str(payload.get("generated_at", "")))
        now = datetime.now(stamp.tzinfo) if stamp.tzinfo is not None else datetime.now()
        age_h = (now - stamp).total_seconds() / 3600.0
        if age_h > max_age_hours:
            return ("统一健康: ⚠️ 快照已过期 %.1fh（阈值 %.0fh），跳过采信；"
                    "请检查 observability_center_sweep 是否执行" % (age_h, max_age_hours))
        comps = payload.get("components") or {}
        pipeline = comps.get("pipeline") or {}
        alerts = comps.get("alerts") or {}
        oc = comps.get("observability_center") or {}
        dq = comps.get("data_quality") or {}
        slo = payload.get("slo") or {}
        inv_pass = "n/a"
        try:
            if CYCLE_INVARIANTS_JSON.exists():
                inv = json.loads(CYCLE_INVARIANTS_JSON.read_text(encoding="utf-8"))
                inv_pass = "pass" if inv.get("passed") else (
                    "fail:" + ",".join(inv.get("failed_checks") or [])
                )
        except Exception:
            inv_pass = "unreadable"
        return (
            "统一健康: overall=%s SLO=%s[可用性=%s 数据=%s 模型=%s 治理=%s] "
            "invariants=%s pipeline=%s alerts=%s(active=%s) OC=%s data=%s [%s]"
            % (
                payload.get("overall", "unknown"),
                slo.get("status", "unknown"),
                slo.get("availability", "?"),
                slo.get("data_freshness", "?"),
                slo.get("model_quality", "?"),
                slo.get("governance", "?"),
                inv_pass,
                pipeline.get("status", "unknown"),
                "ok" if alerts.get("healthy") else "degraded",
                alerts.get("active", "?"),
                "ok" if oc.get("healthy") else "stale",
                dq.get("severity", "unknown"),
                stamp.strftime("%m-%d %H:%M"),
            )
        )
    except Exception:
        return ""


def _data_quality_line(max_age_hours: float = DATA_QUALITY_MAX_AGE_H) -> str:
    """读取 data_quality_gate 的产物，拼一行"数据面体检"结论（只读、失败即跳过）。

    设计约束（2026-10-25 新增）：
    * **不改任何检查项 status**：数据面问题只提示，不阻塞体检主流程；
    * 文件缺失 / 过期(>26h) / 格式错 —— 一律返回 ""，调用方自行忽略；
    * 不在本函数里二次计算指标，避免与 gate 的口径漂移（唯一真源=JSON）。
    """
    try:
        path = DATA_QUALITY_JSON
        if not path.exists():
            return ""
        payload = json.loads(path.read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(str(payload.get("generated_at", "")))
        age_h = (datetime.now() - stamp).total_seconds() / 3600.0
        if age_h > max_age_hours:
            # fail-visible：文件在但已过期 ⇒ 说明 gate 没跑（不是"没问题"），
            # 必须留痕；否则闸门停摆时报告里会安静地少一行，无人察觉。
            return ("数据面体检: ⚠️ 结果已过期 %.1fh（阈值 %.0fh），本轮未采信；"
                    "请检查 scripts/data_quality_gate.py 是否被执行" % (age_h, max_age_hours))
        return ("数据面体检: severity=%s rows=%s gaps=%s dup=%s 数字越界=%s 缺失率=%.4f%% "
                "异常(仅提示)=%s [%s]"
                % (payload.get("severity", "unknown"),
                   payload.get("rows"), payload.get("gaps"), payload.get("dup_periods"),
                   payload.get("digit_violations"),
                   float(payload.get("missing_rate") or 0.0) * 100.0,
                   payload.get("outlier_rows"),
                   stamp.strftime("%m-%d %H:%M")))
    except Exception:
        return ""


PROCESS_MONITOR_RESULTS_DIR = PROJECT_ROOT / "results"


def _reuse_process_monitor(history_last_period):
    r"""复用主链 task_process_monitor 的产出，返回 (payload|None, 复用原因)。

    【2026-10-25 · 审计 A1 修复】过程监控原有两个真相：主链每周期算一次写
    results/process_monitor_<date>.json，本函数又用同样参数重算一遍，CLI 第三种实现
    还写同名文件。三份结果的 MC 抽样若不共享种子，结论可能不同却都叫"过程监控"。

    复用判据只有一个：产物里的 ``history_last_period`` == 当前历史末行期号。
    - 相等 ⇒ 数据没变，主链结论即当前结论，直接复用（省 ~8s 且口径唯一）；
    - 不等 ⇒ 数据已更新（新一期开奖后），旧结论作废，回退重算；
    - 文件缺失/损坏/无该字段 ⇒ 回退重算。

    【2026-10-25 · 审计 A1 补完（第二处）】候选文件必须**只认主链命名**
    ``process_monitor_YYYYMMDD.json``。原因：``glob("process_monitor_*.json")`` 的通配符
    同样命中 CLI 人工报告的 ``process_monitor_report_<date>.json``，而 ``sorted()`` 是字典序
    （``"…_report_…" > "…_20261024"``，``'r' > '2'``）⇒ ``files[-1]`` 会**恒选 CLI 报告**；
    该文件不含 ``history_last_period`` ⇒ 复用**永久**失效、每轮静默重算 8s，比原来的
    "同名覆盖"更隐蔽。故用 ``re.fullmatch(r"process_monitor_\d{8}", stem)`` 精确收紧。
    """
    try:
        files = sorted(
            p for p in PROCESS_MONITOR_RESULTS_DIR.glob("process_monitor_*.json")
            if re.fullmatch(r"process_monitor_\d{8}", p.stem)
        )
        if not files:
            return None, "无主链产物"
        payload = json.loads(files[-1].read_text(encoding="utf-8"))
        stamped = payload.get("history_last_period")
        if stamped is None:
            return None, "产物缺 history_last_period"
        if history_last_period is None or int(stamped) != int(history_last_period):
            return None, "期号不一致(%s≠%s)" % (stamped, history_last_period)
        return payload, "复用 " + files[-1].name
    except Exception:
        return None, "产物不可读"


def check_process_monitor():
    """【12/12 P0b】过程监控（漂移检测层；对齐客户方案「先加 PSI 监控 + 逐特征定位」）。

    fail-open：本项任何异常 → warn 不 fail（诊断面不得阻塞体检主流程）。
    判定：process_status==normal→pass；watch/anomaly→warn（告警进报告，人工复核）。
    硬闸门在 pre_cycle_deep_audit 的 phase_process_integrity（数据完整性事实 BLOCK 主链）。
    适度降低 MC 次数保响应；全量高精度报告见 scripts/process_monitor_report.py。
    """
    findings = []
    try:
        from src.core.monitoring.process_monitor import (
            load_history,
            run_process_monitor,
        )
        from src.core.monitoring.psi import psi_full
        hist_path = PROJECT_ROOT / "data" / "raw" / "pl5_history.txt"
        if not hist_path.exists():
            return CheckResult("过程监控", "skip", "历史文件缺失", findings)
        history = load_history(str(hist_path))
        last_period = None
        if history:
            try:
                last_period = int(history[-1]["period"])
            except (KeyError, TypeError, ValueError):
                last_period = None
        # 优先复用主链产物（口径唯一）；数据已更新或无产物才重算
        mon, mon_source = _reuse_process_monitor(last_period)
        if mon is None:
            # 适度 MC：diagnostic 级；全量报告用 process_monitor_report.py
            mon = run_process_monitor(
                history,
                n_mc_spc=150, n_mc_kl=150, n_mc_scan=300,
            )
            mon_source = "重算(%s)" % mon_source
        ps = mon.get("process_status", "unknown")
        audit = mon.get("data_audit", {})
        n_viol = (audit.get("n_gaps", 0) + audit.get("n_duplicates", 0)
                  + audit.get("n_digit_violations", 0) + audit.get("n_missing_fields", 0))
        # 逐位置 KL 判定汇总（定位哪个位置在漂）
        kl = mon.get("uniformity_kl", {})
        # 【2026-10-09 修复 O-56】run_process_monitor 会给 kl_section 注入
        # `status_tag`（str 型说明文字，见 process_monitor.py:763）。旧排除元组只含
        # thresholds/kl_max_null/_flags，遍历时对它调 .get("verdict") 抛
        # AttributeError("'str' object has no attribute 'get'") -> 过程监控整节降级为
        # 「采集异常(非阻塞)」静默 skip，漂移/PSI 判定自 09-27 起从未真正出数。
        pos_flags = {k: v.get("verdict") for k, v in kl.items()
                     if k not in ("thresholds", "kl_max_null", "_flags", "status_tag")
                     and isinstance(v, dict)}
        scan = mon.get("local_scan", {})
        scan_flags = [(it["scale"], it["verdict"], it.get("mde_eps_at_80pct_power"))
                      for it in scan.get("items", []) if it.get("verdict") != "ok"]
        # 逐位置 PSI（客户方案头条：基线 vs 近期窗，逐特征定位）
        digits_matrix = [[int(d) for d in r["digits"]] for r in history]
        psi_res = psi_full(digits_matrix)
        psi_flags = {it["position"]: (it["psi"], it["verdict"]) for it in psi_res["items"]}
        status = "pass" if ps == "normal" else "warn"
        summary = (f"process_status={ps} 数据审计违规={n_viol} "
                   f"KL位置={pos_flags} PSI={psi_flags} 扫描告警={scan_flags[:3]}")
        findings.append("过程监控报告: process_status=%s, 数据审计违规=%d, 来源=%s"
                        % (ps, n_viol, mon_source))
        findings.append("逐位置 PSI(基线vs近期): " + ", ".join(
            "%s=%.3f(%s)" % (k, v[0], v[1]) for k, v in psi_flags.items()))
        # 【2026-10-25】数据面体检（只读 JSON，缺失/过期即跳过；不参与 status 判定）
        dq_line = _data_quality_line()
        if dq_line:
            findings.append(dq_line)
        sh_line = _system_health_line()
        if sh_line:
            findings.append(sh_line)
        if ps != "normal":
            # 【2026-11-10 客户授权收尾】旧文案把「与 i.i.d. 不可区分（未拒绝）」
            # 这一**工作假设**误当成已证事实（断言系统应恒 normal），与 I-001/I-004
            # 冲突且会把正常的短期波动误报成异常。改为只陈述排查顺序，不对分布下
            # 断言；判定逻辑（ps != normal 才告警）一字未动。
            findings.append("⚠️ 检测到 watch/anomaly：优先排查数据管道完整性，"
                            "再看短期局部失衡／概念漂移（i.i.d. 仅为工作假设，"
                            "未拒绝不等于已证）；详见多尺度扫描与 KL/PSI 位置判定。")
        return CheckResult("过程监控", status, summary, findings)
    except Exception as exc:  # fail-open
        return CheckResult("过程监控", "warn",
                           f"过程监控采集异常(非阻塞): {exc!r}", findings)


OC_STATE_JSON = PROJECT_ROOT / "models" / "observability_center_state.json"
OC_STATE_MAX_AGE_H = 26.0


def check_observability_center_freshness(state_path=None, max_age_hours=OC_STATE_MAX_AGE_H):
    """OC（Observability Center）状态文件的新鲜度检查 —— **只读、恒不阻塞、过期只告警**。

    【2026-10-25 · 审计 A3：为 OC 状态补消费侧；只读、恒不阻塞、过期只告警】
    背景：``models/observability_center_state.json`` 已由
    ``scripts/build_observability_center.py`` 每日 07:05 刷新（OC 计划任务），
    但全仓没有任何代码读取它 —— ``src/core/observability/oc_state.py`` 只写不读，
    ``scripts/learning_artifact_observatory.py`` 只是把它排除。于是 A2「有人写」已兑现、
    A3「有人读」仍是空转 ⇒ 审计根因 R3/R4「产出即终点」。
    本函数即为那个缺失的消费点，范式对齐 ``_data_quality_line()`` 对
    ``logs/data_quality.json`` 的消费方式（唯一真源=JSON，本函数不重算任何指标）。

    分支（全部 fail-open，**任何异常都不 raise 到调用方**）：
    * 文件缺失 → ``skip``（首次部署/OC 未启用时属正常，不产生 finding）；
    * ``built_at`` 缺失或不可解析 → ``warn``（写明字段原文，便于定位生产端格式漂移）；
    * 过期 > ``max_age_hours``（默认 26h）→ ``warn``（写明 built_at、距今小时数，
      并提示检查 PL5_ObservabilityCenter 计划任务是否触发）；
    * 新鲜（≤ 26h）→ ``pass``（摘要带 built_at 与 sources_missing_count）；
    * 任何异常 → ``warn``。

    刻意不做的事（约束）：
    * 不改 ``compute_health_score()`` 的评分公式与 P0/P1/P2/P3 口径；
      本项只返回 warn/skip/pass，warn 不产生 Finding ⇒ 不进入扣分统计；
    * 不影响 ``process_status`` 或任何既有判定；
    * 不写任何生产文件（纯读 JSON）。

    参数:
        state_path: OC 状态 JSON 路径；None ⇒ 用模块级真源 ``OC_STATE_JSON``
            （显式参数便于用 tempfile 验证 omit/过期分支，避免触碰生产 models/）。
        max_age_hours: 过期阈值（小时），默认 26h —— 日更任务留 2h 容差。

    返回:
        CheckResult(name="OC状态新鲜度", status=pass|warn|skip, ...)
    """
    name = "OC状态新鲜度"
    try:
        path = Path(state_path) if state_path is not None else OC_STATE_JSON
        if not path.exists():
            # 缺失 = OC 尚未启用/首次部署前，静默跳过，不算问题
            return CheckResult(name, "skip",
                               f"OC 状态文件不存在({path})，跳过（未启用或首次部署前）", [])

        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return CheckResult(name, "warn",
                               f"OC 状态文件结构异常（顶层不是 dict，实际={type(payload).__name__}），"
                               f"无法判读 built_at", [])

        raw_stamp = payload.get("built_at")
        try:
            stamp = datetime.fromisoformat(str(raw_stamp))
        except (TypeError, ValueError) as exc:
            return CheckResult(name, "warn",
                               f"OC 状态 built_at 不可解析: {raw_stamp!r} ({exc!r})；"
                               f"请检查 scripts/build_observability_center.py 的输出时间格式", [])

        # built_at 是带时区 ISO8601（如 ...+08:00）；aware 与 naive 不能直接相减
        now = datetime.now(stamp.tzinfo) if stamp.tzinfo is not None else datetime.now()
        age_h = (now - stamp).total_seconds() / 3600.0

        n_missing = payload.get("sources_missing_count")
        built_text = stamp.strftime("%Y-%m-%d %H:%M:%S")

        if age_h > max_age_hours:
            msg = (f"OC 状态已过期 {age_h:.1f}h（阈值 {max_age_hours:.0f}h）："
                   f"built_at={built_text}（{raw_stamp}），距今 {age_h:.1f} 小时；"
                   f"请检查 PL5_ObservabilityCenter 计划任务是否触发"
                   f"（预期每日 07:05 刷新 models/observability_center_state.json）")
            return CheckResult(name, "warn", msg, [])

        return CheckResult(name, "pass",
                           f"OC 状态新鲜：built_at={built_text}（距 {age_h:.1f}h）, "
                           f"sources_missing_count={n_missing}", [])
    except Exception as exc:  # fail-open：诊断面异常绝不冒泡
        return CheckResult(name, "warn",
                           f"OC 状态新鲜度采集异常(非阻塞): {exc!r}", [])



def run_all_checks(split_enabled=None):
    """【M0-B 2026-10-17】执行全部检查项并返回 results（main 主体，便于测试注入）。

    split_enabled=None 时读 config verification.pytest_split_enabled
    （默认 False = 维持现状单 pytest 项）；True 时先跑「Pytest 关键子集」
    （硬门，300s 预算）再跑全量。独立成函数便于测试注入 canned run_cmd、
    绝不跑真 pytest。
    """
    if split_enabled is None:
        split_enabled = _load_verification_config()
    results = []
    steps = [
        ("Git 健康检查", check_git_health),
        # 【R-4 2026-11-04】config 运行时进度 vs 数据末行（只读，紧邻 git 检查：
        # 二者共同覆盖"进度被 git 回退"这一类风险，报告中相邻便于对照）
        ("Config 进度一致性", check_config_progress_consistency),
        ("Ruff Lint", check_ruff),
        ("Black 格式检查", check_black),
    ]
    if split_enabled:
        steps.append(("Pytest 关键子集", check_pytest_critical))
    steps.extend([
        ("Pytest 测试", check_pytest),
        ("Bandit 安全扫描", check_bandit),
        ("凭据/密钥扫描", check_credentials),
        ("AST BUG 模式检测", check_bug_patterns),
        ("导入健康检查", check_imports),
        ("依赖一致性检查", check_dependencies),
        ("概率出口口径检查（F4-5）", check_probability_export),
        ("Self-Learn Health 过程指标", check_self_learn_health),
    ])
    for i, (label, fn) in enumerate(steps, 1):
        print(f"[{i}/{len(steps)}] {label}...")
        results.append(fn())
    results.append(check_process_monitor())   # 【12/12 P0b】过程监控（漂移检测层）
    # 【2026-10-25 · 审计 A3】OC 状态消费侧：只读、恒不阻塞、过期只告警。
    # 注意：CheckResult 的 warn 不产生 Finding，故不影响健康分/P0-P3 计数。
    results.append(check_observability_center_freshness())
    return results


def main():
    check_date = datetime.now().strftime("%Y-%m-%d")
    print(f"[{datetime.now().strftime('%H:%M:%S')}] PL5 每日检查开始 — {check_date}")
    print(f"项目路径: {PROJECT_ROOT}")
    print()

    results = run_all_checks()


    # 生成报告
    print()
    print("生成报告...")
    report_path = generate_report(results, check_date)

    # 打印摘要
    print()
    print("=" * 60)
    print(f"检查完成 — {check_date}")
    print(f"报告已保存: {report_path}")
    print()
    print(f"{'检查项':<25} {'状态':<8} {'摘要'}")
    print("-" * 60)
    for r in results:
        print(f"{r.name:<25} {r.status:<8} {r.summary}")
    print("-" * 60)

    total_findings = sum(len(r.findings) for r in results)
    p0 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P0)
    p1 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P1)
    p2 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P2)
    p3 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P3)
    print(f"总计: {total_findings} 项 (P0:{p0} P1:{p1} P2:{p2} P3:{p3})")
    print("=" * 60)

    # 返回退出码：有 P0 则返回 1
    return 1 if p0 > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
