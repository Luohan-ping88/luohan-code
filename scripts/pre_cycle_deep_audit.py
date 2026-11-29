#!/usr/bin/env python3
"""
PL5 日循环「启动前全自动运维编排器」
====================================
用途：在 23:01 日循环启动之前，对整个系统做全自动排查 + 自动修复
      （特别覆盖智能自学习模型），然后按「生产就绪门」判定是否放行启动。

设计原则（2026-09-05 立项，依据实测）：
  1. 排查与门分离：lint 风格债与检测器口径项只入技术债看板，**绝不阻塞**
     ——若把风格类告警当作阻断项，日循环将被常态阻塞。
  2. 生产就绪门只由「快速且可靠」的项组成：编译 / preflight / 数据完整性 /
     任务映射 / 契约列数稳定性 / 核心模块导入。
  3. 重项（pytest 全量实测 9m20s、validate_contract_lock >5min）一律
     **超时降级为 WARN**，排查本身不得拖垮启动窗口。
  4. **全自动修复边界（客户要求：完全自动化，不介入）**：
     - 自动修复：仅限「可逆状态」——JSON 不可解析→重命名 .bak_ 备份（消费端
       try/except 自动回退默认，下一周期重建）；权重 NaN/越界→回退 DEFAULT；
       enhanced_predictor_v10.pkl 损坏→model_version_manager.rollback_to_backup
       （回滚前自动备份当前版，备份目录 models/model_backups/，MAX_BACKUP_COUNT=5）。
     - 不自动：核心 .py 算法代码改动 / 模型重新训练 / 新特征组启用。
       这类若发现问题 → 自动生成告警并由 send_alert_email 真实邮件发送（无需人工拍板），不阻塞。
  5. **进程活跃保护**：若排查时主链进程已在跑（pkl/权重正在被读写），
     跳过 pkl/权重修复，仅做只读检查，避免碰活跃读写。
  6. **dry-run 安全网**：`--dry-run` 只报告不执行任何修复，供首次验证。
  7. **RVR 修复-复检闭环（2026-09-15 客户要求）**：排查出的问题必须先修复并
     复检通过才放行启动（全绿才 GATE_PASS）；修不了 → GATE_BLOCK（推迟
     30-60 分钟可接受，预算已批 90 分钟）。唯一例外是 DEBT 白名单
     （已登记技术债，如 lint 风格债，不阻塞）。

退出码（与 memory_gate_check.py 口径一致）：
  0 = GATE_PASS   放行启动日循环
  2 = GATE_BLOCK  阻塞启动（生产就绪门未过，或 RVR 存在 BLOCK 项）

输出：
  控制台摘要 + results/pre_cycle_audit_YYYYMMDD.md
"""

import ast
import glob
import gzip
import hashlib
import json
import logging  # O-32 保留历史导入
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
LOGS = ROOT / "logs"
RESULTS = ROOT / "scripts"  # 保持与原调用一致：results 由 build_report 解析
RESULTS = ROOT / "results"
SCRIPTS = ROOT / "scripts"
MODELS = ROOT / "models"

# 【2026-11-14】同目录脚本互导入（validate_feature_config）用的显式路径兜底：
# 经 `python scripts/pre_cycle_deep_audit.py` 启动时 sys.path[0] 已是 scripts/，
# 但若被 `python -m scripts.pre_cycle_deep_audit` 之类方式调用则不可达，
# 会让结构校验静默降级成「校验器异常」。显式插入一次，两种入口都成立。
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

# 总预算 90 分钟（2026-09-15 RVR 闭环：修复+复检需要额外窗口，客户已批）；
# 各阶段独立超时，重项超时降级不阻塞
TOTAL_BUDGET = 5400

# 全局：dry-run 模式（--dry-run 只报告不执行修复）
DRY_RUN = False

_GATE_LOCK_OWNED = False  # [⑨] 本轮是否由本审计持有门锁（决定是否刷新 mtime）

# 全局：预排查告警收集器（供自动邮件告警；全自动，无需人工拍板）
G_ALERTS = []
G_REPAIRS = []
# 全局：RVR 排查问题登记表（Issue 列表；修复-复检闭环的输入）
G_ISSUES = []


def _ts():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _parse_iso_naive(ts):
    """tz-safe ISO 时间解析（纯函数，便于回归测试）。

    【2026-09-15 fix】写出端时间戳可能带 "+08:00"（aware），而 datetime.now()
    是 naive，直接相减抛 TypeError。统一转 naive 本地墙钟再比较
    （与 monitor/pl5_proc_utils.py:220 既有模式一致）。
    不可解析返回 None。
    """
    try:
        dt = datetime.fromisoformat(str(ts))
    except Exception:
        return None
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    return dt


# ---------------------------------------------------------------------------
# RVR 修复-复检闭环（2026-09-15 客户要求：先修复并复检，全绿才放行）
# ---------------------------------------------------------------------------

class Issue:
    """排查问题登记项（RVR 闭环最小单元）。

    category: "PROBLEM"（必须修复+复检）/ "DEBT"（已登记技术债，不阻塞）
    repair:   callable() -> str  执行修复，返回说明；None=无自动修复器
              （若同时提供 recheck，则为「复检式 PROBLEM」：靠复检确认问题
               是否真实存在，通过则放行，不通过即 BLOCK）
    recheck:  callable() -> (bool, str)  复检，(通过?, 说明)；只读
    """

    def __init__(self, key, source, desc, category, repair=None, recheck=None):
        self.key, self.source, self.desc = key, source, desc
        self.category, self.repair, self.recheck = category, repair, recheck
        self.status = "OPEN"      # OPEN / FIXED_VERIFIED / DEBT / BLOCK
        self.attempts = 0
        self.notes = []


def run_rvr_loop(issues, max_rounds=2, dry_run=False):
    """修复-复检闭环（可注入纯逻辑，不碰真实文件）。

    每轮：对 OPEN 的 PROBLEM 项执行 repair（无 repair 器：
      - 有 recheck → 复检式 PROBLEM：直接复检，通过→FIXED_VERIFIED，
        不过→BLOCK（flaky/自愈类问题用复检确认，其余不带病放行）；
      - 无 recheck → 直接 BLOCK），
    然后 recheck；通过 → FIXED_VERIFIED；不过且轮次未尽 → 留 OPEN 下轮再修；
    轮尽仍不过 → BLOCK。DEBT 项直接落 DEBT。
    dry_run=True 时不执行 repair（记 [DRY-RUN] note），recheck 照常跑（只读）。

    返回 (fixed, debts, blocked) 三个 Issue 列表。
    """
    fixed, debts, blocked = [], [], []

    # DEBT 白名单：直接落账，不进闭环
    for it in issues:
        if it.category == "DEBT":
            it.status = "DEBT"
            it.notes.append("已登记技术债（DEBT 白名单，不阻塞）")

    for rnd in range(1, max_rounds + 1):
        # [F-B 2026-10-17] 本循环内含最长 2×1500s 的 pytest 复检（M0-B：与
        # daily_check.PYTEST_FULL_TIMEOUT_S 对齐），必须在其间刷新门锁 mtime，否则超出 guard 45min 新鲜窗 → guard 会在审计未结束前
        # 放行主链（门控 fail-open）。未持锁（测试/非审计进程）时首行即 return，
        # 不碰任何文件，故「可注入纯逻辑」语义不受影响。
        _refresh_gate_lock_mtime()
        progressed = False
        for it in issues:
            if it.category != "PROBLEM" or it.status != "OPEN":
                continue
            progressed = True

            if it.repair is None:
                if it.recheck is not None:
                    # 复检式 PROBLEM（无修复器，靠复检确认是否真实存在）
                    try:
                        ok, msg, verdict = _norm_recheck(it.recheck())
                    except Exception as e:            # 复检器自身异常按不通过处理
                        ok, msg, verdict = False, "复检异常: %s" % e, "FAIL"
                    it.notes.append("verify-only recheck[%s]: %s"
                                    % (verdict, str(msg)[:140]))
                    it.status = _verdict_to_status(ok, verdict)
                else:
                    it.status = "BLOCK"
                    it.notes.append("无自动修复器 → BLOCK（不带病放行）")
                continue

            if dry_run:
                it.notes.append("[DRY-RUN] 第%d轮 跳过 repair" % rnd)
            else:
                it.attempts += 1
                try:
                    msg = it.repair() or "done"
                except Exception as e:                # 修复器异常不中断闭环
                    msg = "repair 异常: %s" % e
                it.notes.append("第%d轮 repair: %s" % (rnd, str(msg)[:120]))

            # recheck 只读，照常执行（含 DRY-RUN）
            if it.recheck is None:
                ok, msg, verdict = False, "无复检器，无法确认修复", "FAIL"
            else:
                try:
                    ok, msg, verdict = _norm_recheck(it.recheck())
                except Exception as e:
                    ok, msg, verdict = False, "复检异常: %s" % e, "FAIL"
            it.notes.append("第%d轮 recheck[%s]: %s"
                            % (rnd, verdict, "PASS" if ok else str(msg)[:140]))

            if ok:
                it.status = "FIXED_VERIFIED"
            elif verdict == "INCONCLUSIVE" and _inconclusive_nonblock():
                # 复检压根没跑起来（环境/路径），且已授权非阻塞：立刻定态，
                # 不再空转下一轮——重跑同一环境不会有不同结果。
                it.status = "INCONCLUSIVE"
                it.notes.append("复检未执行 → INCONCLUSIVE（非阻塞，须人工确认审计环境）")
            elif rnd == max_rounds:
                it.status = "BLOCK"
                it.notes.append("轮尽仍未复检通过 → BLOCK")
        if not progressed:
            break

    for it in issues:
        if it.status == "FIXED_VERIFIED":
            fixed.append(it)
        elif it.status == "BLOCK":
            blocked.append(it)
        elif it.status == "DEBT":
            debts.append(it)
        elif it.status == "INCONCLUSIVE":
            # 复检未执行：不阻塞，但必须留痕并计入 debts 台账（人工确认审计环境）
            it.notes.append("INCONCLUSIVE 计入 DEBT 台账（不阻塞，须人工确认）")
            debts.append(it)
        elif it.status == "OPEN":                     # 兜底：理论不可达
            it.status = "BLOCK"
            it.notes.append("闭环结束仍 OPEN → BLOCK（兜底）")
            blocked.append(it)
    return fixed, debts, blocked


def _add_issue(issue):
    """登记 Issue（按 key 去重）。"""
    if any(x.key == issue.key for x in G_ISSUES):
        return None
    G_ISSUES.append(issue)
    return issue


def _norm_recheck(result):
    """把复检返回值统一成 `(ok, msg, verdict)`；兼容既有 2 元闭包。

    O-97 引入 INCONCLUSIVE（复检未执行）后，部分闭包（JSON/ruff/bug-print）
    仍只返回 2 元，这里做兼容，避免逐个改写既有闭包带来的回归面。
    """
    if isinstance(result, tuple) and len(result) == 3:
        ok, msg, verdict = result
        return bool(ok), str(msg), (str(verdict) if verdict else
                                    ("PASS" if ok else "FAIL"))
    ok, msg = result
    return bool(ok), str(msg), ("PASS" if ok else "FAIL")


def _verdict_to_status(ok, verdict):
    """复检结论 → Issue 状态。INCONCLUSIVE 默认仍 BLOCK（不改变既有门限语义）。"""
    if ok:
        return "FIXED_VERIFIED"
    if verdict == "INCONCLUSIVE" and _inconclusive_nonblock():
        return "INCONCLUSIVE"
    return "BLOCK"


# ---- P-SL Issue 工厂（repair/recheck 闭包；检测在 phase_selflearn）----

def _make_json_rename_issue(label, fp, desc):
    """JSON 不可解析 / 权重 NaN / 键数≠6 等 → 重命名 .bak（现有逻辑搬进 repair）。"""

    def repair():
        bk = fp.with_name(fp.name + ".bak_%s" % _ts())
        fp.rename(bk)
        return "重命名备份 %s（消费端回退默认，下一周期重建）" % bk.name

    def recheck():
        if not fp.exists():
            return True, "原路径已移除（等待下周期重建）"
        try:
            json.loads(fp.read_text(encoding="utf-8"))
            return True, "现文件可解析"
        except Exception as e:
            return False, "仍不可解析: %s" % e

    return Issue(key="P-SL/json:%s" % fp.name, source="P-SL", desc=desc,
                 category="PROBLEM", repair=repair, recheck=recheck)


def _make_policy_fresh_issue(label, fp, desc, guard=None):
    """policy updated_at 过期(>48h)或缺失 → sync_experience_replay_policy 重算覆写。"""

    def repair():
        if guard:
            return guard()
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "src"))
        from src.core.learning.experience_replay import sync_experience_replay_policy
        ok = sync_experience_replay_policy()
        return "sync_experience_replay_policy -> %s" % ok

    def recheck():
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception as e:
            return False, "重读 %s 失败: %s" % (fp.name, e)
        dt = _parse_iso_naive(data.get("updated_at"))
        if dt is None:
            return False, "updated_at 缺失/不可解析: %s" % data.get("updated_at")
        age_min = max(0.0, (datetime.now() - dt).total_seconds() / 60.0)
        if age_min <= 10.0:
            return True, "updated_at 距今 %.1f 分钟（新鲜）" % age_min
        return False, "updated_at 距今 %.1f 分钟（>10 分钟，修复未生效）" % age_min

    return Issue(key="P-SL/policy-fresh:%s" % fp.name, source="P-SL", desc=desc,
                 category="PROBLEM", repair=repair, recheck=recheck)


def _make_pkl_issue(desc, guard=None):
    """enhanced_predictor pkl 损坏 → rollback_to_backup；recheck=完整性校验。"""

    def repair():
        if guard:
            return guard()
        sys.path.insert(0, str(ROOT / "src"))
        from src.core.models.model_version_manager import ModelVersionManager
        mvm = ModelVersionManager(MODELS)
        latest = mvm.get_latest_valid_backup()
        if not latest:
            return "无有效备份可回滚（recheck 将判 BLOCK）"
        ok = mvm.rollback_to_backup(latest["filename"])
        return "rollback_to_backup(%s) -> %s" % (latest["filename"], "OK" if ok else "FAIL")

    def recheck():
        try:
            sys.path.insert(0, str(ROOT / "src"))
            from src.core.models.model_version_manager import ModelVersionManager
            res = ModelVersionManager(MODELS).validate_model_integrity()
            ok = bool(res.get("valid"))
            return ok, "validate_model_integrity valid=%s" % res.get("valid")
        except Exception as e:
            return False, "完整性复检异常: %s" % e

    return Issue(key="P-SL/pkl:enhanced_predictor", source="P-SL", desc=desc,
                 category="PROBLEM", repair=repair, recheck=recheck)


# ---- P3 daily_check 报告解析与分类（纯文本，便于回归测试）----

def _classify_daily_check(md_text):
    """解析 daily_check_*.md 报告，返回问题描述符列表（纯函数，不碰文件系统）。

    描述符 = (kind, category, desc, meta dict)，kind ∈：
      pytest_fail / pytest_degraded / ruf100 / ruff_debt / bug_print /
      bandit_low / bandit_high / import_health_debt / bug_syntax
      - BUG:语法错误(P0)      → PROBLEM（复检式 PROBLEM：utf-8-sig 只读复核；
        误报 → FIXED_VERIFIED 留痕不阻塞，真语法错误 → BLOCK）
    分类依据（2026-09-15 RVR 设计）：
      - pytest fail            → PROBLEM（verify-only：复检=重跑全量 pytest 过滤 flaky）
      - pytest degraded        → DEBT（【M0-B】全量超时未完成：降级是欠账绝不 PROBLEM）
      - RUF100                 → PROBLEM（ruff --fix 可自动修）
      - Ruff 其余风格债        → DEBT
      - BUG:print异常          → PROBLEM（机械替换 print→logger）
      - Bandit LOW             → DEBT；MEDIUM/HIGH → PROBLEM/BLOCK
      - 导入健康 P1「检查异常」 → DEBT（daily_check 导入探针子进程自身异常，
        非生产代码问题——实测 AttributeError: module 'importlib'，见
        reports/daily/daily_check_2026-09-14.md 导入健康检查节）
    """
    out = []

    # 1) pytest 概览行
    m = re.search(r"\|\s*Pytest 测试\s*\|[^|]*\|\s*收集:\s*(\d+),\s*通过:\s*(\d+),"
                  r"\s*失败:\s*(\d+)", md_text)
    if m and int(m.group(3)) > 0:
        out.append(("pytest_fail", "PROBLEM",
                    "pytest 失败 %s 项（收集 %s，通过 %s）"
                    % (m.group(3), m.group(1), m.group(2)),
                    {"failed": int(m.group(3))}))

    # 1b) 【M0-B 2026-10-17】关键子集行（拆分模式新增的硬门行，摘要格式与全量行
    #     同合同）。失败>0 → 与全量 pytest_fail 同 kind（复检=重跑全量）但
    #     desc 注明「关键子集」、meta.scope=critical（登记侧用独立 key 去重）。
    m = re.search(r"\|\s*Pytest 关键子集\s*\|[^|]*\|\s*收集:\s*(\d+),\s*通过:\s*(\d+),"
                  r"\s*失败:\s*(\d+)", md_text)
    if m and int(m.group(3)) > 0:
        out.append(("pytest_fail", "PROBLEM",
                    "pytest 关键子集失败 %s 项（收集 %s，通过 %s）"
                    % (m.group(3), m.group(1), m.group(2)),
                    {"failed": int(m.group(3)), "scope": "critical"}))

    # 1c) 【M0-B 2026-10-17】全量行 degraded（执行超时未完成）：DEBT 绝不 PROBLEM
    #     —— 降级是欠账不是失败（ADR-C）。负向约束：degraded 行的 summary 是
    #     "DEGRADED：全量超时未完成…" 文本、无「收集:」计数，天然不会命中上方
    #     pytest_fail 正则（超时不伪装成失败）。
    m = re.search(r"\|\s*Pytest 测试\s*\|[^|]*\|[^|]*DEGRADED", md_text)
    if m:
        out.append(("pytest_degraded", "DEBT",
                    "pytest 全量执行超时（DEGRADED：验证未完成，非代码缺陷）"
                    "——须人工复跑确认",
                    {}))

    # 1d) 【2026-11-19 启用 split 后新增】关键子集行 degraded（快门超时未完成）。
    #     启用 split 后新增的降级源：无本分支时快门超时在审计侧**完全静默**——
    #     既不阻塞也不登记（日报只能靠人眼看评分归因）。语义与全量降级一致=DEBT。
    m = re.search(r"\|\s*Pytest 关键子集\s*\|[^|]*\|[^|]*DEGRADED", md_text)
    if m:
        out.append(("pytest_degraded", "DEBT",
                    "pytest 关键子集执行超时（DEGRADED：硬门未在预算内完成，"
                    "非代码缺陷）——须人工复跑确认",
                    {"scope": "critical"}))

    # 2) 明细表格行（Ruff / BUG 模式）
    ruf100_rows, print_rows, syntax_rows, ruff_other = [], [], [], 0
    for mm in re.finditer(
            r"^\|\s*`([^`]*)`\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|",
            md_text, re.M):
        fpath, lineno, cat, desc = mm.group(1), int(mm.group(2)), mm.group(3), mm.group(4)
        if cat.startswith("Lint:RUF100"):
            ruf100_rows.append((fpath, lineno))
        elif cat.startswith("Lint:"):
            ruff_other += 1
        elif cat.startswith("BUG:print异常"):
            print_rows.append((fpath, lineno))
        elif cat.startswith("BUG:语法错误"):
            syntax_rows.append((fpath, lineno))
        elif cat.startswith("安全:"):
            pass  # Bandit 严重度由概览行驱动（明细行不带级别）
        elif cat.startswith("导入"):
            if "核心模块导入检查异常" in desc:
                out.append(("import_health_debt", "DEBT",
                            "导入健康检查器自身异常（非生产代码问题）: %s" % desc[:120],
                            {}))

    if syntax_rows:
        out.append(("bug_syntax", "PROBLEM",
                    "BUG:语法错误 %d 项（%s 等）"
                    % (len(syntax_rows), "; ".join("%s:%s" % r for r in syntax_rows[:3])),
                    {"rows": syntax_rows}))
    if ruf100_rows:
        out.append(("ruf100", "PROBLEM",
                    "RUF100 unused noqa ×%d（%s 等）"
                    % (len(ruf100_rows), "; ".join("%s:%s" % r for r in ruf100_rows[:3])),
                    {"rows": ruf100_rows}))
    if ruff_other:
        out.append(("ruff_debt", "DEBT", "Ruff 其余风格债 %d 项（历史欠账）" % ruff_other, {}))
    for fpath, lineno in print_rows:
        out.append(("bug_print", "PROBLEM",
                    "BUG:print异常 %s L%d（异常处理用 print 而非 logger）" % (fpath, lineno),
                    {"file": fpath, "line": lineno}))

    # 3) bandit 概览行
    mb = re.search(r"\|\s*Bandit 安全扫描\s*\|[^|]*\|\s*HIGH:\s*(\d+),\s*MEDIUM:\s*(\d+),"
                   r"\s*LOW:\s*(\d+)", md_text)
    if mb:
        high, med, low = int(mb.group(1)), int(mb.group(2)), int(mb.group(3))
        if high + med > 0:
            out.append(("bandit_high", "PROBLEM",
                        "Bandit HIGH=%d MEDIUM=%d（无自动修复器 → BLOCK）" % (high, med),
                        {"high": high, "medium": med}))
        if low > 0:
            out.append(("bandit_low", "DEBT", "Bandit LOW %d 项（历史欠账）" % low, {}))

    return out


def _repair_ruf100():
    """ruff --fix 自动修 RUF100（unused noqa，纯注释删除，安全可逆）。"""
    try:
        r = subprocess.run([PY, "-m", "ruff", "check", "--fix", "--select", "RUF100",
                            "src", "scripts"],
                           capture_output=True, text=True, cwd=str(ROOT),
                           encoding="utf-8", errors="replace", timeout=120)
        return "ruff --fix RUF100 rc=%s %s" % (r.returncode, (r.stdout or "")[:100])
    except Exception as e:
        return "ruff --fix 异常: %s" % e


def _recheck_ruf100():
    try:
        r = subprocess.run([PY, "-m", "ruff", "check", "--select", "RUF100",
                            "src", "scripts"],
                           capture_output=True, text=True, cwd=str(ROOT),
                           encoding="utf-8", errors="replace", timeout=120)
        if r.returncode == 0:
            return True, "RUF100 已清零"
        return False, "仍有 RUF100: %s" % ((r.stdout or r.stderr or "")[:200])
    except Exception as e:
        return False, "ruff 复检异常: %s" % e


def _repair_bug_print(rel_path, lineno):
    """机械替换单行 print-in-except -> logging（仅 BUG:print异常 类）。

    安全边界（越界即放弃 → BLOCK）：
      - 目标文件必须已 import logging（否则不擅自加 import）；
      - 仅替换「except 体内唯一语句且为单行 print(...)」的 AST 精确匹配。
    """
    fp = ROOT / rel_path
    if not fp.exists():
        return "文件不存在，无法替换: %s" % rel_path
    text = open(fp, "r", encoding="utf-8-sig", newline="").read()
    if not re.search(r"^\s*import logging\b", text, re.M):
        return "目标文件未 import logging，无法安全机械替换 → BLOCK"
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return "语法解析失败，无法安全替换: %s" % e
    target = None
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ExceptHandler) and node.lineno <= lineno):
            continue
        if len(node.body) != 1:
            continue
        st = node.body[0]
        if (isinstance(st, ast.Expr) and isinstance(st.value, ast.Call)
                and isinstance(st.value.func, ast.Name)
                and st.value.func.id == "print"
                and st.lineno == st.end_lineno):
            target = st
            break
    if target is None:
        return "L%d 不是「except 内单行 print」模式，无法安全机械替换 → BLOCK" % lineno
    lines = text.splitlines(keepends=True)
    line = lines[target.lineno - 1]
    indent = line[:len(line) - len(line.lstrip())]
    eol = chr(13) + chr(10) if line.endswith(chr(13) + chr(10)) else chr(10)
    lines[target.lineno - 1] = (
        indent + "get_logger(__name__).error("
        "'[RVR bugfix] print-in-except 已机械替换为 logging（原 %s L%d）')"
        % (rel_path, lineno)) + eol
    fp.write_text("".join(lines), encoding=("utf-8-sig" if fp.read_bytes()[:3] == bytes([239,187,191]) else "utf-8"), newline="")
    return "已机械替换 %s L%d: print -> logging" % (rel_path, lineno)


def _recheck_bug_syntax(rows):
    """复检式 PROBLEM：只读确认 P0「BUG:语法错误」是否为真缺陷。

    读源码统一用 utf-8-sig（剥离合法 UTF-8 BOM，规避 daily_check 裸
    utf-8 的 U+FEFF 误报），再 ast.parse：
      - 全部可解析 ⇒ 误报，PASS ⇒ RVR 记 FIXED_VERIFIED 并留痕，不阻塞；
      - 任一真语法错误 ⇒ FAIL ⇒ RVR 记 BLOCK（收紧门控）。
    """
    bad = []
    for rel, lineno in rows:
        fp = ROOT / rel
        try:
            ast.parse(fp.read_text(encoding="utf-8-sig"))
        except Exception as e:
            bad.append("%s:%s %s" % (rel, lineno, str(e)[:80]))
    if bad:
        return False, "真语法错误 %d 项: %s" % (len(bad), "; ".join(bad[:3])), "FAIL"
    return True, "复检 %d 文件（utf-8-sig）全部可解析，P0 为检测器误报" % len(rows), "PASS"


def _recheck_bug_print(rel_path):
    fp = ROOT / rel_path
    if not fp.exists():
        return False, "复检目标不存在: %s" % rel_path
    try:
        tree = ast.parse(fp.read_text(encoding="utf-8-sig"))
    except Exception as e:
        return False, "复检解析失败: %s" % e
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and len(node.body) == 1:
            st = node.body[0]
            if (isinstance(st, ast.Expr) and isinstance(st.value, ast.Call)
                    and isinstance(st.value.func, ast.Name)
                    and st.value.func.id == "print"):
                return False, "仍存在 print-in-except（%s L%d）" % (rel_path, st.lineno)
    return True, "重扫通过：无 print-in-except"


def _pytest_final_summary_line(text):
    """提取 pytest 末行统计条（形如 `===== 693 passed, 2 skipped ... =====`）。

    【2026-09-15 RVR 假阳性修复】测试捕获日志含 error_handler 重试文案
    "attempt 1/4 failed: 模拟失败"，对全文做 `(\\d+)\\s+failed` 子串扫描会
    把 "1/4 failed" 误读成 "4 failed"，693 passed 全绿运行被记为失败 4 项
    → RVR 误 GATE_BLOCK（2026-09-15 21:56 轮实测）。pytest 真实统计只在
    末行 `=...=` 包裹的汇总条内，仅在该行计数；找不到返回空串。
    """
    # 剥离 ANSI 颜色转义码（pytest 带色汇总条不剥离则判定失败）
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    lines = text.splitlines()
    for ln in reversed(lines[-120:]):
        s = ln.strip()
        if len(s) > 4 and s.startswith("=") and s.endswith("=") and s.strip("=").strip():
            # 【O-97 缺口C·2026-10-21】统计条必须含数字：`-q` 在有失败时会先打
            # `=== short test summary info ===`（同样以 = 包裹），而 -q 的末行
            # 统计不带 = 包裹 ⇒ 旧实现会把标题行当统计条 ⇒ 计数全归零 ⇒
            # 误判「收集错误」→ BLOCK。与 daily_check 同名函数同款修复。
            if not re.search(r"\d", s.strip("=")):
                continue
            return s
    return ""


def _pytest_failed_nodeids(out, limit=12):
    """从 pytest 输出里提取 FAILED/ERROR 节点 ID（去重保序）。纯解析，无副作用。"""
    ids = []
    for line in (out or "").split("\n"):
        s = line.strip()
        if not (s.startswith("FAILED") or s.startswith("ERROR ")):
            continue
        m = re.match(r"(?:FAILED|ERROR)\s+(\S+)", s)
        if not m:
            continue
        nid = re.sub(r"\x1b\[[0-9;]*m", "", m.group(1))
        if nid not in ids:
            ids.append(nid)
        if len(ids) >= limit:
            break
    return ids


def _pytest_summary_excerpt(out, limit=600):
    """从 pytest 输出提取汇总段原文（单行化），供「解析不到节点 ID」时兜底取证。

    【O-97 缺口A·2026-10-22】此前解析不到 FAILED 行时只写「未能解析出用例名」，
    而原始输出会被下一轮复检覆盖 ⇒ GATE_BLOCK 的失败用例不可追溯
    （10-21 夜实测：Run1 真实 3 failed 的证据被 Run2 复检覆盖后彻底丢失）。
    这里直接回吐原文尾段，保证审计报告/告警邮件里能看到失败用例行。
    """
    lines = [ln.strip() for ln in (out or "").split("\n") if ln.strip()]
    if not lines:
        return ""
    idx = None
    for i, ln in enumerate(lines):
        if "short test summary info" in ln:
            idx = i + 1
    seg = lines[idx:] if idx is not None else lines[-12:]
    txt = " ; ".join(seg)
    return txt[-limit:]


def _dump_pytest_diag(rc, stdout, stderr):
    """落盘 pytest 原始输出（含节点 ID），供定位 GATE_BLOCK 具体用例。纯诊断。

    【2026-10-22】除稳定路径外再落一份**按秒时间戳的副本**：
    同一夜多轮审计（Run1 BLOCK → 会话修复 → Run2 复检）会互相覆盖稳定路径，
    导致上一轮的失败证据不可追溯。副本只增不改，纯诊断，无行为影响。
    """
    try:
        _diag_path = ROOT / "logs" / "audit_recheck_pytest_stdout.log"
        _diag_path.parent.mkdir(parents=True, exist_ok=True)
        _payload = ("exit_rc=%s\n=== STDOUT ===\n%s\n=== STDERR ===\n%s\n"
                    % (rc, stdout or "", stderr or ""))
        _diag_path.write_text(_payload, encoding="utf-8", errors="replace")
        _ts_path = (_diag_path.parent
                    / ("audit_recheck_pytest_%s.log" % datetime.now().strftime("%Y%m%d_%H%M%S")))
        _ts_path.write_text(_payload, encoding="utf-8", errors="replace")
    except Exception as _e:
        print("[_dump_pytest_diag] diag dump failed: %r" % (_e,), file=sys.stderr)


def _inconclusive_nonblock():
    """INCONCLUSIVE（复检未执行）是否按非阻塞处理。

    【2026-10-21 客户拍板：默认开启】默认 "1" = 「复检压根没跑起来」不再判
    BLOCK，改为 INCONCLUSIVE 记 DEBT 台账 + 强制告警（`_alert_inconclusive`）。

    为什么敢放宽：GATE_BLOCK 的爆炸半径是**整周期**（`valid_until` 归整到次日
    22:01 ≈23h），而历史三次触发（10-17 7h22m / 10-19 5593s / 10-21 44min）
    里，「复检没跑起来」（ROOT 解析错误 / rc=4 用法错误）与「测试真失败」
    被混为一谈 —— 前者是审计环境问题，拿整轮日循环去惩罚它代价严重错配。

    ⛔ 零放宽的部分：`verdict == "FAIL"`（真失败）**恒 BLOCK**，不受本开关影响；
    INCONCLUSIVE 必须进 G_ALERTS（复用告警邮件链路），绝不静默放行。
    置 `PL5_AUDIT_INCONCLUSIVE_NONBLOCK=0` 可退回旧的「一律 BLOCK」语义。
    """
    return os.environ.get("PL5_AUDIT_INCONCLUSIVE_NONBLOCK", "1").strip().lower() not in (
        "0", "false", "no", "off")


def _alert_inconclusive():
    """INCONCLUSIVE 项进告警台账（非阻塞，但绝不静默）。

    `send_alert_email` 只扫 G_ALERTS/G_ISSUES；若只把状态改成 INCONCLUSIVE
    而不登记告警，就等于「验证没做却零通知」——与 O-70 fail-open 同族。
    """
    inc = [it for it in G_ISSUES if it.status == "INCONCLUSIVE"]
    if not inc:
        return
    G_ALERTS.append(
        "⛔ 审计复检未执行(INCONCLUSIVE) %d 项: %s —— 已按非阻塞处理，"
        "须人工确认审计环境（这是「复检没跑起来」，不是「测试失败」）"
        % (len(inc), ", ".join(it.key for it in inc)))


def _recheck_pytest_full(timeout=1900):
    """P3 pytest PROBLEM 的复检：重跑全量 pytest --tb=no -q（超时 1900s）。

    作用是过滤 flaky / 已被其他修复顺带解决的问题：失败集为空 → 放行；
    非空 → 保持 OPEN/BLOCK。
    统计只从末行汇总条提取（防捕获日志子串假阳性，见
    _pytest_final_summary_line）；无汇总条时回退 rc 语义
    （pytest rc=0 ⇔ 全部通过；rc!=0 且无汇总条 = 收集错误/异常退出）。
    【M0-B 2026-10-17】timeout 1200→1500：全量实测 1034s，1200 仅 1.16×。
    【2026-10-30 根治 P3/pytest_degraded】timeout 1500→1900：全量真实耗时
    存在运行时波动，10-22/10-29 观测 ≥1528s（非 pytest 开销≈28s），原 1500s
    会触发 TimeoutExpired → degraded；1900s 覆盖已知波动带 + 余量，与
    daily_check.PYTEST_FULL_TIMEOUT_S=1900 对齐。联动校核（2026-11-19 重算）：
    快门 420 + 1900 + 非 pytest ≈280 = 2600 > 2400（P3 外层 timeout）——P3 非阻塞，
    超时仅 WARN；详见 P3 阶段处注释。禁靠调大 2400 解决（威胁 2700s 门锁新鲜窗）。

    【O-97·2026-10-21】返回改为三元 `(ok, msg, verdict)`：
      verdict = "PASS" / "FAIL"（测试真有失败）/ "INCONCLUSIVE"（复检未执行）。
    实测 `logs/audit_recheck_pytest_stdout.log` 曾出现
      `exit_rc=2 / ERROR: file or directory not found: tests`
    —— 脚本被复制到仓库外运行时 ROOT 解析到别处，复检根本没跑起来，
    却被当成「测试失败」→ GATE_BLOCK 整周期（10-17 冻结 7h22m）。
    现显式判 INCONCLUSIVE 并在消息里写明原因；是否非阻塞由
    `_inconclusive_nonblock()` 决定：**2026-10-21 客户拍板默认非阻塞**
    （INCONCLUSIVE 记 DEBT + 强制告警；真失败 FAIL 仍恒 BLOCK；
    置 `PL5_AUDIT_INCONCLUSIVE_NONBLOCK=0` 可退回旧的一律 BLOCK）。
    """
    # ── 前置断言：ROOT 下必须有 tests 目录，否则复检必然 rc=2 ──
    if not (ROOT / "tests").is_dir():
        _msg = ("复检未执行(INCONCLUSIVE)：仓库根 %s 下不存在 tests 目录"
                "（脚本可能被复制到仓库外执行）" % ROOT)
        _dump_pytest_diag(-1, "", _msg)
        return False, _msg, "INCONCLUSIVE"

    try:
        r = subprocess.run([PY, "-m", "pytest", "tests", "--tb=no", "-q"],
                           capture_output=True, text=True, cwd=str(ROOT),
                           encoding="utf-8", errors="replace", timeout=timeout)
        out = (r.stdout or "") + "\n" + (r.stderr or "")
        # [DIAG 2026-10-18] 落盘完整 pytest 输出（含 FAILED 测试节点 ID），
        # 便于定位 GATE_BLOCK 的具体失败用例；纯追加诊断，不改任何既有判定逻辑。
        _dump_pytest_diag(r.returncode, r.stdout, r.stderr)
        # ── 用法/路径级错误：复检没真正执行，不是测试失败 ──
        if r.returncode == 4 or "file or directory not found" in out:
            return (False,
                    "复检未执行(INCONCLUSIVE)：pytest 用法/路径错误 rc=%s: %s"
                    % (r.returncode, out.strip()[:200]),
                    "INCONCLUSIVE")
        summary = _pytest_final_summary_line(out)
        # 【2026-09-27 RVR 判据统一】与 daily_check._parse_pytest_summary 同款防骗
        # 双保险：剥 ANSI 转义码 + (?<![\d/]) 守卫（禁 "1/4 failed" 子串假阳性家族）。
        if summary:
            summary = re.sub(r"\x1b\[[0-9;]*m", "", summary)
        m = re.search(r"(?<![\d/])(\d+)\s+failed", summary) if summary else None
        if m:
            failed = int(m.group(1))
            if failed == 0:
                return True, "pytest 复检全绿（0 failed）", "PASS"
            # 【O-97 缺口A配套】把失败节点 ID 写进消息，落进 Issue.notes，
            # 使审计报告/exit.json 都能看到「到底哪几个用例挂了」。
            ids = _pytest_failed_nodeids(out)
            if ids:
                _tail = "；用例: " + ", ".join(ids)
            else:
                # 【O-97 缺口A·2026-10-22】解析不到节点 ID 时附原文尾段，禁只留一句「未能解析」
                _raw = _pytest_summary_excerpt(out)
                _tail = (("；未能解析节点 ID，原文尾段: " + _raw) if _raw
                         else "（未能解析出用例名，见 audit_recheck_pytest_stdout.log）")
            return (False,
                    "pytest 复检仍有失败 %d（rc=%s）%s" % (failed, r.returncode, _tail),
                    "FAIL")
        if r.returncode == 0:
            return True, "pytest 复检 rc=0（无汇总条，按退出码放行）", "PASS"
        return (False,
                "pytest 复检未通过（rc=%s，无失败汇总条，可能收集错误）: %s"
                % (r.returncode, out[-200:]),
                "FAIL")
    except Exception as e:
        return False, "pytest 复检异常: %s" % e, "INCONCLUSIVE"


def _latest_daily_check_report():
    """取当日（缺失则最新一份）daily_check 报告。"""
    d = ROOT / "reports" / "daily"
    fps = sorted(d.glob("daily_check_*.md"))
    if not fps:
        return None
    today = datetime.now().strftime("%Y-%m-%d")
    for fp in reversed(fps):
        if today in fp.name:
            return fp
    return fps[-1]


def _register_daily_check_issues(md_text):
    """按分类描述符登记 P3 Issue（附加 repair/recheck 闭包）。返回登记数。"""
    n = 0
    for kind, cat, desc, meta in _classify_daily_check(md_text):
        if kind == "pytest_fail":
            # 【M0-B 2026-10-17】关键子集失败用独立 key（scope=critical），
            # 避免与全量 pytest_fail 撞 key 被 _add_issue 去重吞掉。
            _key = ("P3/pytest-critical" if meta.get("scope") == "critical"
                    else "P3/pytest")
            it = Issue(key=_key, source="P3", desc=desc, category=cat,
                       repair=None, recheck=_recheck_pytest_full)
        elif kind == "ruf100":
            it = Issue(key="P3/ruf100", source="P3", desc=desc, category=cat,
                       repair=_repair_ruf100, recheck=_recheck_ruf100)
        elif kind == "bug_print":
            rel, ln = meta["file"], meta["line"]
            it = Issue(key="P3/bug-print:%s:%d" % (rel, ln), source="P3",
                       desc=desc, category=cat,
                       repair=(lambda r=rel, n=ln: _repair_bug_print(r, n)),
                       recheck=(lambda r=rel: _recheck_bug_print(r)))
        elif kind == "bug_syntax":
            rows = meta["rows"]
            it = Issue(key="P3/bug-syntax", source="P3", desc=desc, category=cat,
                       repair=None, recheck=(lambda r=rows: _recheck_bug_syntax(r)))
        else:
            # ruff_debt / bandit_low / bandit_high / import_health_debt / pytest_degraded
            # 【2026-11-19】pytest_degraded 现有两个作用域（全量 / 关键子集），
            # scope=critical 必须用独立 key，否则与全量项撞 key 被 _add_issue 去重吞掉。
            _key = ("P3/pytest-degraded-critical"
                    if kind == "pytest_degraded" and meta.get("scope") == "critical"
                    else "P3/%s" % kind)
            it = Issue(key=_key, source="P3", desc=desc, category=cat)
        if _add_issue(it) is not None:
            n += 1
    return n


# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------

class Phase:
    """一个排查阶段的结果。"""

    def __init__(self, name, blocking=False):
        self.name = name
        self.blocking = blocking          # 是否属于生产就绪门
        self.rc = None
        self.dur = 0.0
        self.timed_out = False
        self.status = "PENDING"           # PASS / FAIL / WARN / SKIP
        self.detail = ""
        self.output_tail = ""

    @property
    def icon(self):
        return {"PASS": "✅", "FAIL": "❌", "WARN": "⚠️", "SKIP": "⏭️",
                "PENDING": "…"}.get(self.status, "?")


def run_script(name, relpath, timeout, blocking=False,
               pass_patterns=None, fail_patterns=None, args=None,
               fail_count_regex=None):
    """执行一个检查脚本并按模式判定 PASS/FAIL。

    pass_patterns / fail_patterns: 在合并输出中搜索的子串列表。
      两者都给出时优先匹配 fail_patterns。
      都未给出时退化为按 rc==0 判定。

    fail_count_regex: 正则（须含一个捕获组）提取「失败计数」后按数值判定。
      ⚠️ 这是子串匹配的**必要补充**：preflight 正常输出为
      "结论: FAIL=0  WARN=0  可以启动日循环"，用子串 "结论: FAIL=" 匹配会
      在 FAIL=0（健康）时也命中，导致误判 FAIL 并错误阻塞日循环。
      故必须用正则提取数字后与 0 比较。
    """
    ph = Phase(name, blocking)
    script = SCRIPTS / relpath
    cmd = [PY, str(script)] + (args or [])
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           cwd=str(ROOT), encoding="utf-8",
                           errors="replace", timeout=timeout)
        ph.rc = r.returncode
        out = (r.stdout or "") + "\n" + (r.stderr or "")
    except subprocess.TimeoutExpired:
        ph.timed_out = True
        ph.dur = time.time() - t0
        # [E-1 2026-10-17] 阻塞门超时 = 「无通过证据」，必须 fail-closed 按 FAIL。
        # 与下方 L645「既未命中成功标记也未命中失败模式」按失败处理同一哲学：
        # 生产就绪门必须有正向通过证据。原实现无条件降级 WARN，而 blocking_fail
        # 只筛 status=="FAIL"，故阻塞门超时会**静默 fail-open**（放行启动）。
        if blocking:
            ph.status = "FAIL"
            ph.detail = "超时 %ds（阻塞门无通过证据 → 按 FAIL 处理，阻塞启动）" % timeout
        else:
            ph.status = "WARN"
            ph.detail = "超时 %ds（非阻塞项，降级 WARN 不阻塞）" % timeout
        return ph
    except Exception as e:                       # pragma: no cover
        ph.dur = time.time() - t0
        # [E-1 同上] 阻塞门执行异常同样 fail-closed 按 FAIL；非阻塞项保持 WARN。
        if blocking:
            ph.status = "FAIL"
            ph.detail = "执行异常（阻塞门无通过证据 → 按 FAIL 处理，阻塞启动）: %s" % e
        else:
            ph.status = "WARN"
            ph.detail = "执行异常: %s" % e
        return ph

    ph.dur = time.time() - t0
    ph.output_tail = "\n".join(out.strip().splitlines()[-6:])

    # 优先用正则提取失败计数（避免 "FAIL=0" 被子串匹配误判为失败）
    if fail_count_regex:
        m = re.search(fail_count_regex, out)
        if m:
            try:
                cnt = int(m.group(1))
            except (TypeError, ValueError):
                cnt = -1
            ph.status = "FAIL" if cnt > 0 else "PASS"
            ph.detail = "失败计数=%d（正则提取）" % cnt
            return ph
        # 提取不到计数 = 脚本没跑到结论行，而非「检查发现失败」。
        # 实测根因：preflight 清理自身编译临时文件时触发执行环境的
        # safe-delete 批量删除保护（count=54 > threshold=50, scope=turn），
        # 进程被中断因而无结论行。
        # 阻塞日循环后果严重，必须有明确失败证据，故降级 WARN 不阻塞。
        ph.status = "WARN"
        ph.detail = ("未能提取失败计数——preflight 未跑到结论行"
                     "(执行环境 safe-delete 批量删除拦截或异常中断)；"
                     "降级 WARN 不阻塞，建议人工单独复跑确认")
        # [E-1 2026-10-17] 保留 WARN（成因已文档化：safe-delete 杀掉 preflight
        # 清理），但补一条醒目 Trace：P1.2 等阻塞门「未跑到结论行」= 无通过证据，
        # 降级 WARN 属残留 gap——让其出现在报告 + 告警邮件，而非静默放行。
        G_ALERTS.append(
            "P1.2 类阻塞门未跑到结论行（无通过证据，降级 WARN 不阻塞）：%s" % name)
        return ph

    if fail_patterns and any(p in out for p in fail_patterns):
        ph.status = "FAIL"
        ph.detail = "命中失败模式"
    elif pass_patterns and any(p in out for p in pass_patterns):
        ph.status = "PASS"
        ph.detail = "命中成功标记"
    elif fail_patterns or pass_patterns:
        ph.status = "FAIL"
        ph.detail = "既未命中成功标记也未命中失败模式（按失败处理）"
    else:
        ph.status = "PASS" if ph.rc == 0 else "FAIL"
        ph.detail = "按退出码判定 rc=%s" % ph.rc
    return ph


# ---------------------------------------------------------------------------
# 阶段定义
# ---------------------------------------------------------------------------

def _scan_process_monitor_alerts(window_hours=24):
    """【M0-B 2026-10-17】扫 logs/process_monitor_alerts.jsonl 近期降级告警（只读不删）。

    行格式（v8 调度器 task_process_monitor 异常分支写入）：
      {"ts": ISO, "cycle": ..., "error": str}
    文件不存在 = 无告警 = 正常（v8 侧 M0-A 可能尚未上线）。
    ts 解析复用 _parse_iso_naive（tz-safe）；坏行/缺 ts/窗口外静默跳过；
    命中 → G_ALERTS（复用现成告警邮件链路，send_alert_email 只扫 G_ALERTS）。
    """
    fp = LOGS / "process_monitor_alerts.jsonl"
    if not fp.exists():
        return
    try:
        raw = fp.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return
    now = datetime.now()
    for line in raw:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
            ts = _parse_iso_naive(rec.get("ts"))
        except Exception:
            continue
        if ts is None or (now - ts).total_seconds() > window_hours * 3600:
            continue
        err = str(rec.get("error", ""))[:120]
        G_ALERTS.append("process_monitor 降级告警(近24h): %s" % err)


def phase_system_snapshot():
    """P0 系统快照：进程 / 内存 / 磁盘 / 残留（信息性，不阻塞）。"""
    ph = Phase("P0 系统快照")
    t0 = time.time()
    try:
        import psutil
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "src"))
        from monitor.pl5_proc_utils import find_pipeline_pid

        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("F:\\")
        pid = find_pipeline_pid()
        info = ("内存 已用%.1f%%/可用%.0fMB | 磁盘 可用%.0fGB | 在跑pipeline: %s"
                % (mem.percent, mem.available / 1024 / 1024,
                   disk.free / 1024 ** 3, pid if pid else "无"))
        ph.status = "PASS"
        ph.detail = info
    except Exception as e:
        ph.status = "WARN"
        ph.detail = "快照采集异常: %s" % e
    # 【M0-B 2026-10-17】process_monitor 降级告警扫描（近24h，只读不删）：
    # 命中 → G_ALERTS 复用告警邮件链路；快照面 fail-open，扫描异常不阻塞。
    try:
        _scan_process_monitor_alerts()
    except Exception as _e:
        ph.detail += "；process_monitor 告警扫描异常: %s" % _e
    ph.dur = time.time() - t0
    return ph


def phase_gate_core():
    """P1 生产就绪门（阻塞项）：编译 / preflight / 数据完整性 / 任务映射。"""
    phases = [
        # 全量语法编译：任何语法错误都必须阻断启动
        run_script("P1.1 全量语法编译", "_audit_compile_sweep.py", timeout=300,
                   blocking=True, pass_patterns=["ALL_COMPILE_OK"]),
        # 主体检：结论行形如 "结论: FAIL=0  WARN=0  可以启动日循环"。
        # 必须用正则提取数字——子串 "结论: FAIL=" 在健康(FAIL=0)时同样命中，
        # 实测曾因此误判 FAIL 并错误触发 GATE_BLOCK。
        run_script("P1.2 主体检 preflight", "preflight_check.py", timeout=300,
                   blocking=True, fail_count_regex=r"结论:\s*FAIL=(\d+)"),
        # 数据完整性（前导零）
        run_script("P1.3 数据完整性/前导零", "verify_no_lost_zero.py", timeout=300,
                   blocking=True, pass_patterns=["校验全部通过"]),
        # 任务映射自检（防误删主链 def）
        run_script("P1.4 任务映射自检", "_test_taskmap_selfcheck.py", timeout=180,
                   blocking=True, pass_patterns=["ALL_SELFCHECK_PASS"]),
        # Run-Lock 加固回归（防日循环起不来）
        run_script("P1.5 Run-Lock 回归", "test_run_lock_hardening.py", timeout=300,
                   blocking=True, pass_patterns=["PASS"]),
    ]
    return phases


def phase_contract():
    """P2 特征契约：列数稳定性（阻塞）+ 锁元数据一致性（自动告警，不阻塞）。

    【2026-09-15 RVR】P2.1 FAIL 细分处置：
      - 输出含列数漂移标记（"严重不一致"/"近期列数不稳定"）→ PROBLEM
        （无自动修复器 → RVR BLOCK，不带病放行）；
      - 否则为锁元数据漂移 → DEBT（非阻断性元数据漂移，沿用原判定注释）。
    """
    phases = []
    # check_feature_contract 实测 2.1s，rc=1 时为「锁元数据不一致」。
    ph = run_script("P2.1 特征契约巡检", "check_feature_contract.py", timeout=300,
                    blocking=False)
    if ph.status == "FAIL":
        drift = ("严重不一致" in ph.output_tail) or ("近期列数不稳定" in ph.output_tail)
        if drift:
            ph.detail = "契约列数漂移（PROBLEM，无自动修复器 → RVR BLOCK）"
            _add_issue(Issue(key="P2.1/contract-drift", source="P2.1",
                             desc="契约列数漂移（特征空间漂移，需训练数据重建）",
                             category="PROBLEM", repair=None, recheck=None))
            # 保持 FAIL 以便报告可见；P2.1 非 blocking 门，阻塞由 BLOCK issue 驱动
        else:
            ph.status = "WARN"
            ph.detail = "契约锁元数据不一致（非阻断性元数据漂移，RVR 登记技术债）"
            _add_issue(Issue(key="P2.1/lock-metadata", source="P2.1",
                             desc="契约锁元数据不一致（列数稳定，元数据漂移）",
                             category="DEBT"))
    phases.append(ph)

    # validate_contract_lock 实测 >300s，重项，超时降级
    phases.append(
        run_script("P2.2 契约锁严格校验", "validate_contract_lock.py", timeout=600,
                   blocking=False)
    )
    return phases


def phase_deep_code_audit():
    """P3 深度代码体检（daily_check 九项，含真实 pytest ~9m20s）。

    仅作信息采集与待人工项提取；其 fail 不作为阻塞依据
    （lint 风格债等历史欠账会长期存在）。
    【2026-09-15 RVR】解析当日（缺失则最新）daily_check 报告，把可处置项
    登记为 Issue 进入修复-复检闭环（pytest/RUF100/BUG:print → PROBLEM；
    风格债/LOW/导入探针自身异常 → DEBT 白名单）。
    """
    # 【M0-B 2026-10-17】timeout 1200→2400：daily_check 拆分后最坏 =
    # 【2026-11-19 重算】非 pytest 开销不是 28s 而是 ≈180~280s（今日 P3 实测 1276.7s，
    #   全量历史实测 942~1091s 反推）⇒ 420(快门) + 1900(全量) + 280 = 2600 > 2400。
    #   该项**非阻塞**（blocking=False）：超时只降级 WARN、不 BLOCK，代价是该轮 P3
    #   无 RVR 登记。观测上界 1509.6s（近 12 日最慢，占 63%），全量从未接近 1900 cap。
    #   ⛔ 禁为此调大 2400：那会威胁 2700s 门锁新鲜窗 → guard 提前放行主链（fail-open）。
    #   正确的解法顺序是「先降快门预算/缩小快门集合」，再谈全量 cap。
    ph = run_script("P3 深度代码体检(daily_check)", "daily_check.py",
                    timeout=2400, blocking=False)
    # daily_check 的非零 rc 主要来自 lint 风格债与 BUG 模式等历史欠账，
    # 属长期存在的预期欠账。标注 FAIL 会让人误以为阻塞，降级为 WARN(信息) 更准确。
    if ph.status == "FAIL":
        ph.status = "WARN"
        ph.detail = ("体检报告含 fail 项（历史欠账与检测器口径项，属预期）；"
                     "待人工明细见 reports/daily/daily_check_*.md")
    fp = _latest_daily_check_report()
    if fp is None:
        # [C-3 2026-10-17] 无报告 = 深度体检根本没跑，可见性缺失。原实现仅静默
        # 不登记 → 审计看似干净（趋 GATE_PASS）而体检缺失无人知。登记 DEBT
        # （可见于报告 + 告警邮件技术债节，非阻塞）。
        _add_issue(Issue(key="P3/report-missing", source="P3",
                         desc="未找到任何 reports/daily/daily_check_*.md（深度体检未运行，可见性缺失）",
                         category="DEBT"))
        ph.detail += "；未找到 daily_check 报告（已登记 DEBT，深度体检可见性缺失）"
        return ph
    try:
        md = fp.read_text(encoding="utf-8", errors="replace")
        n = _register_daily_check_issues(md)
        if n:
            ph.detail += "；RVR 登记 %d 项（%s）" % (n, fp.name)
    except Exception as e:
        # [C-3 2026-10-17] 解析失败 = 所有体检项都登记不上，可见性受损。原实现仅
        # 附加 detail 不登记 → 审计看似干净。登记 DEBT 使失败显式可见（非阻塞）。
        _add_issue(Issue(key="P3/report-parse-failed", source="P3",
                         desc="daily_check 报告解析失败（未能登记体检项，可见性受损）: %s" % e,
                         category="DEBT"))
        ph.detail += "；RVR 解析 daily_check 报告失败（已登记 DEBT）: %s" % e
    return ph


def check_regret_weights(fp, data, label, alerts, repairs, findings):
    """regret 权重健康点（纯函数，便于回归测试）。

    【2026-09-09 修正】原实现用 list(data.keys()) 取「顶层键」（含 updated_at/rates/
    best_rate/n_records/eta/floor 等元数据），故「键数=7 期望6」为恒定假告警；且
    isinstance(v, float) 遍历顶层值（dict/str/int）永远命中不到权重数值，导致 NaN/Inf
    安全网实际失效。现下钻到 data["weights"] 判键数与有限性。
    【2026-09-15 RVR】不再原地 rename 备份——检测与修复分离，NaN/键数异常由
    phase_selflearn 登记 Issue（repair=重命名 .bak）进入修复-复检闭环；
    repairs 参数保留仅为兼容旧签名，本函数不再写入。
    """
    w = data.get("weights") if isinstance(data, dict) else None
    if not isinstance(w, dict) or not w:
        alerts.append("%s: weights 缺失/为空/非对象，消费端将回退 DEFAULT" % label)
        return
    bad = [k for k, v in w.items()
           if isinstance(v, float) and (math.isnan(v) or math.isinf(v))]
    if bad:
        alerts.append("%s 含 NaN/Inf 权重(%s) → RVR 登记修复（重命名备份）"
                      % (label, ",".join(map(str, bad[:3]))))
        return
    bad_type = [k for k, v in w.items()
                if isinstance(v, bool) or not isinstance(v, (int, float))]
    if bad_type:
        alerts.append("%s: 权重含非数值(%s)，消费端归一化可能异常"
                      % (label, ",".join(map(str, bad_type[:3]))))
    elif len(w) != 6:
        alerts.append("%s: weights 键数=%d（期望6），消费端将归一化" % (label, len(w)))
    else:
        findings.append("%s: 6 模型权重有限且键数正常" % label)


def check_policy_file(data, label, alerts, findings, stale_hours=48.0):
    """经验回放策略文件健康点（纯函数，便于回归测试）。

    【2026-09-09 修正】原判据 "by_model" not in data 是恒定假告警：
    sync_experience_replay_policy(experience_replay.py L497-507) 写出的文件设计上只含
    decisions/updated_at/generated_by/min_deployments/baseline，从不含 by_model。
    改为校验 decisions 结构 + updated_at 重算新鲜度。
    【2026-09-15 fix】tz-safe 解析：updated_at 带 "+08:00"（aware）时先转 naive
    （_parse_iso_naive），修复 aware-naive 相减抛 TypeError 导致的假告警
    （2026-09-14 实测 results/pre_cycle_audit_20260914.md P-SL 尾部）。
    """
    dec = data.get("decisions")
    if not isinstance(dec, list):
        alerts.append("%s: decisions 非列表（实际 %s），消费端将忽略"
                      % (label, type(dec).__name__))
    ts = data.get("updated_at")
    age_h = None
    if ts:
        dt = _parse_iso_naive(ts)
        if dt is not None:
            age_h = (datetime.now() - dt).total_seconds() / 3600.0
    if age_h is None:
        alerts.append("%s: updated_at 缺失或不可解析（%s）" % (label, ts))
    elif age_h > stale_hours:
        alerts.append("%s: 已 %.1fh 未重算（updated_at=%s），sync_experience_replay_policy 可能未执行"
                      % (label, age_h, ts))
    else:
        findings.append("%s: %d 条决策，updated_at=%s（%.1fh 前，新鲜）"
                        % (label, len(dec) if isinstance(dec, list) else 0, ts, age_h))


def _consume_param_alerts(window_hours=48):
    """【O-4 2026-09-17】消费参数固化告警台账（R4：每个告警必须有消费者）。

    读 logs/self_learning_param_changes.jsonl（P-7 写入侧：
    self_learning._verify_param_persisted 落 ALERT_PARAM_NOT_PERSISTED 条目
    + logger.warning），本函数补齐下游消费：统计时间窗内告警条数，
    供 phase_selflearn 登记 DEBT 入 RVR 报告（根因=tuner 重置/锁链，
    非自动可修，故 DEBT 不阻塞；持续出现即为人工专项信号）。
    返回 (n_alert, last_desc)；文件缺失/损坏行跳过/任何异常不抛。
    """
    fp = LOGS / "self_learning_param_changes.jsonl"
    cutoff = datetime.now() - timedelta(hours=window_hours)
    n = 0
    last_desc = ""
    try:
        if not fp.exists():
            return 0, "台账缺失（写入侧从未触发）"
        with open(fp, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue  # 损坏行跳过（只增台账允许尾行截断）
                if (not isinstance(rec, dict)
                        or rec.get("action") != "ALERT_PARAM_NOT_PERSISTED"):
                    continue
                ts = _parse_iso_naive(rec.get("timestamp"))
                if ts is None or ts < cutoff:
                    continue
                n += 1
                last_desc = "key=%s expected=%r disk=%r at=%s" % (
                    rec.get("param_key"), rec.get("expected"),
                    rec.get("on_disk"), rec.get("timestamp"))
        return n, last_desc
    except Exception as e:
        get_logger(__name__).warning(
            "[O-4] 参数固化告警台账读取失败(留痕, 按无告警处理): %s", e, exc_info=True)
        return 0, "台账读取异常: %s" % e


def resolve_contract_expected(mods_dir):
    """解析「期望契约列数」与其来源，供 phase_selflearn 的冗余契约校验使用。

    【2026-11-14 修复】旧实现只读 ``feature_cols_count`` / ``n_features`` /
    ``len(feature_names)``，但生产两份配置的真实结构是：
      - ``models/best_feature_config.json`` = ``{"best_config": {"select_top": 171,
        "feature_selection_method": "rfe"}, "last_updated": ...}``
      - ``models/feature_config_v9.json`` = 21 个特征组开关（无任何列数键）
    ⇒ ``expected`` 恒为 None，比对分支``fc_len != expected``永不触发；
    更糟的是 ``elif fc_len:`` 会无条件打印「契约一致」——**没比对就宣称一致**。
    本次改为：优先取 ``best_config.select_top``（生产 RFE 锁定值，与 171 列同源），
    再退历史键；两处都取不到时返回 ``(None, "")``，由调用方登记 DEBT
    （「不可判定」必须显式可见，禁止静默假绿）。

    返回 ``(expected:int|None, source:str)``；只读，不写任何文件。
    """
    for cf in ("best_feature_config.json", "feature_config_v9.json"):
        cf_p = mods_dir / cf
        if not cf_p.exists():
            continue
        try:
            # 编码契约：配置可能带 BOM，统一 utf-8-sig 读取（utf-8 会因 BOM 解析失败）
            cfg = json.loads(cf_p.read_text(encoding="utf-8-sig"))
        except Exception as e:  # 解析失败不改变判级，交给上层的 JSON 可解析性检查
            get_logger(__name__).warning(
                "[contract] %s 解析失败，跳过期望列数解析: %s", cf, e)
            continue
        if not isinstance(cfg, dict):
            continue
        best = cfg.get("best_config")
        cand = None
        src = ""
        if isinstance(best, dict):
            cand, src = best.get("select_top"), "%s:best_config.select_top" % cf
        if not cand:
            cand = (cfg.get("feature_cols_count") or cfg.get("n_features")
                    or cfg.get("select_top"))
            src = cf if cand else ""
        if not cand and isinstance(cfg.get("feature_names"), list):
            cand, src = len(cfg["feature_names"]), "%s:feature_names" % cf
        try:
            cand_i = int(cand) if cand else 0
        except (TypeError, ValueError):
            cand_i = 0
        if cand_i > 0:
            return cand_i, src
    return None, ""


def phase_selflearn():
    """P-SL 智能自学习模型专项排查 + RVR 登记（非阻塞检测，修复走闭环）。

    覆盖：self_learning / experience_replay / signal_gate / enhanced_predictor /
          super_learning / feedback_learning / auto_feature_learner /
          online_regret_weights。

    健康检查：JSON 可解析性 / 权重有限性 / pkl checksum / 契约列数。
    【2026-09-15 RVR】检测到的问题不再原地修复，登记为 Issue 进入
    run_rvr_loop（修复→复检→全绿才放行）：
      - JSON 不可解析/权重 NaN/键数≠6 → repair=重命名 .bak（可逆）
      - policy updated_at 过期/缺失 → repair=sync_experience_replay_policy
      - pkl 损坏 → repair=rollback_to_backup（先自动备份当前版）
      - 契约列数漂移 → PROBLEM 无修复器 → BLOCK（需训练重建，不擅自改）
    进程活跃保护：主链在跑时 pkl/权重类 repair 拒绝执行 → 复检不过 → BLOCK。
    不自动：核心 .py 算法代码改动 / 模型重新训练 / 新特征组启用。
    """
    ph = Phase("P-SL 智能自学习模型专项")
    t0 = time.time()
    findings, alerts = [], []

    # ---- 进程活跃保护：主链在跑则 pkl/权重类修复拒绝执行（避免碰活跃读写）----
    active_pid = None
    try:
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "src"))
        from monitor.pl5_proc_utils import find_pipeline_pid
        active_pid = find_pipeline_pid()
    except Exception:
        active_pid = None
    if active_pid is not None:
        alerts.append("检测到主链进程 PID=%s 在跑，pkl/权重修复将拒绝执行（RVR 将 BLOCK）"
                      % active_pid)

        def guard():
            return "主链进程 PID=%s 活跃，跳过修复（复检不过 → BLOCK）" % active_pid
    else:
        guard = None

    # ---- (1) JSON 状态文件可解析性 + 健康点 ----
    json_checks = [
        ("经验回放策略", LOGS / "experience_replay_policy.json", "policy"),
        ("在线遗憾权重", LOGS / "regret_weights.json", "regret"),
        ("信号门状态", MODELS / "signal_gate_state.json", "json"),
        ("super_learning 状态", MODELS / "super_learning_state.json", "json"),
        ("应用策略权重", LOGS / "applied_strategy_weights.json", "json"),
        # 【2026-10-21 修正·客户指出】特征策略真源是 models/feature_config_v9.json：
        # engineer.FeatureConfig.load_config()(:864-882) 加载它，get_enabled_features()(:889)
        # 决定启用哪些特征组 → 直接决定训练/推理特征集与 171 列契约；缺失时回退
        # DEFAULT_CONFIG(21 组) 并告警「可能与契约失配」。
        # 旧检查项 logs/feature_policy.json 只是「自学习 feature_action 的增量落地通道」，
        # 且 engineer 从不读取（self_learning.py:4803 注释承诺未实现），不是策略本体。
        ("特征策略", MODELS / "feature_config_v9.json", "feature_cfg"),
        ("自学习特征动作通道", LOGS / "feature_policy.json", "conditional"),
        ("融合策略", LOGS / "fusion_policy.json", "json"),
        ("自学习历史", MODELS / "learning_history.json", "json"),
    ]
    for label, fp, kind in json_checks:
        if not fp.exists():
            if kind == "feature_cfg":
                # 生产只读配置缺失 = engineer 回退默认 21 组，可能与契约 171 列失配。
                # ⛔ 禁止自动重建/重命名：任何自动写入都会覆盖人工确认过的特征开关。
                desc = ("%s 缺失 → engineer 回退 DEFAULT_CONFIG(21组)，可能与契约 171 列失配"
                        "（不自动重建，需人工恢复）" % label)
                alerts.append(desc)
                # ⛔ 判级=DEBT 不阻塞：①engineer 自身已回退 DEFAULT_CONFIG 并告警（有自我保护）
                # ②自动重建会覆盖人工确认过的特征开关，自动修不了
                # ③GATE_BLOCK 爆炸半径≈23h，而该故障需人工恢复，阻塞不产生额外收益
                _add_issue(Issue(key="P-SL/json:%s" % fp.name, source="P-SL",
                                 desc=desc, category="DEBT"))
            elif kind == "conditional":
                findings.append(
                    "%s: 未生成（条件型产物，属预期）— 需 auto_feature_discovery=true 且新特征"
                    "过三门(FDR-BH/置换/OOS) 后由 self_learning.apply_suggestion 写入" % label)
            else:
                findings.append("%s: 缺失（下一周期自动重建默认）" % label)
            continue
        try:
            # 【2026-11-14】编码契约：统一 utf-8-sig。带 BOM 的 JSON 用裸 utf-8 读会
            # JSONDecodeError 并被误判成「不可解析 → 需人工修复」，属检测器缺陷。
            data = json.loads(fp.read_text(encoding="utf-8-sig"))
        except Exception:
            if kind == "feature_cfg":
                # ⛔ 生产只读配置：rename 修复会销毁特征策略（不可再生），只告警不自动修
                desc = ("%s JSON 不可解析 → 仅告警，禁止自动重命名"
                        "（生产只读配置，需人工修复）" % label)
                alerts.append(desc)
                # 判级=DEBT：同缺失分支（engineer 有回退保护、自动修不了、阻塞无额外收益）
                _add_issue(Issue(key="P-SL/json:%s" % fp.name, source="P-SL",
                                 desc=desc, category="DEBT"))
                continue
            # 不可解析 → RVR 登记（repair=重命名 .bak，可逆，消费端回退默认）
            desc = "%s JSON 不可解析 → RVR 修复（重命名 .bak）" % label
            alerts.append(desc)
            _add_issue(_make_json_rename_issue(label, fp, desc))
            continue

        # 健康点：regret 权重有限性 + 键数（下钻 data["weights"]，2026-09-09 修正）
        n0 = len(alerts)
        if kind == "regret" and isinstance(data, dict):
            check_regret_weights(fp, data, label, alerts, [], findings)
        # 健康点：policy decisions 结构 + updated_at 新鲜度（2026-09-09 修正）
        elif kind == "policy" and isinstance(data, dict):
            check_policy_file(data, label, alerts, findings)
        elif kind == "feature_cfg" and isinstance(data, dict):
            # 健康点：启用组数（0 = 训练/推理无特征可生成）。
            # ⛔ 此处刻意不写 alerts：否则会被下方 1069 分派落到
            # _make_json_rename_issue → 重命名生产特征配置（不可再生）。
            _n_all = len(data)
            _n_on = sum(1 for v in data.values()
                        if isinstance(v, dict) and v.get("enabled", True))
            findings.append("特征策略: %d 组（启用 %d / 停用 %d）— 决定训练/推理特征集"
                            % (_n_all, _n_on, _n_all - _n_on))
            # 【2026-11-10 客户授权收尾·口径订正】本文件是**冻结锚点**：人工确认过的
            # 特征开关集合，决定训练/推理特征集与 171 列契约。上方 :1225 已明确
            # 「⛔ 禁止自动重建/重命名：任何自动写入都会覆盖人工确认过的特征开关」。
            # 旧注释误称「随开奖数据动态优组、长期不刷新 = 链路未驱动」，与本文件的
            # 冻结性质自相矛盾，且把 64 天未刷误导向缺陷 ⇒ 订正为只报 mtime 供追溯，
            # 不作新鲜度判定、不暗示应刷新。**判据与 JSON 内容一字未动**。
            try:
                _mt = fp.stat().st_mtime
                findings.append("特征策略(冻结锚点)最后人工确认: %s（%.0f 天前）"
                                "— 仅供追溯；无自动写者，不刷新属设计态"
                                % (time.strftime("%Y-%m-%d %H:%M", time.localtime(_mt)),
                                   (time.time() - _mt) / 86400.0))
            except Exception:
                pass
            if _n_on == 0:
                _add_issue(Issue(key="P-SL/json:%s" % fp.name, source="P-SL",
                                 desc="特征策略启用组数为 0（训练/推理将无特征可生成）",
                                 category="PROBLEM"))
            # 【2026-11-14】把「新鲜度」换成可判定的「结构不变量」：锚点不谈年龄，
            # 只谈键集是否与代码默认集一致 / enabled 是否显式 / TF 组是否仍关闭 /
            # 窗口列表是否合法。校验器与审计共用同一实现（scripts/validate_feature_config.py），
            # 避免第二套判据漂移。⛔ 同样禁止 alerts.append（会被下方分派重命名配置）。
            try:
                from validate_feature_config import validate_feature_config_data
                _verr, _vwarn, _vinfo = validate_feature_config_data(data)
            except Exception as _ve:  # 校验器自身异常不得吞掉审计
                _verr, _vwarn, _vinfo = (["校验器异常: %s" % _ve], [], [])
            if _verr:
                desc = "特征策略结构校验未通过: %s" % "；".join(_verr[:3])
                findings.append(desc)
                _add_issue(Issue(key="P-SL/feature-cfg-invalid", source="P-SL",
                                 desc=desc, category="DEBT"))
            else:
                findings.append("特征策略结构已校验：%s" % "；".join(_vinfo[:2]))
                if _vwarn:
                    findings.append("特征策略结构提示（非功能缺陷）: %s"
                                    % "；".join(_vwarn[:3]))

        # 告警字符串 → Issue 登记（2026-09-15 RVR）
        for a in alerts[n0:]:
            if "updated_at" in a:
                _add_issue(_make_policy_fresh_issue(label, fp, a, guard))
            elif "weights 缺失/为空/非对象" in a:
                # 消费端自动回退 DEFAULT 且下一周期重建 → 技术债，不阻塞
                _add_issue(Issue(key="P-SL/json:%s" % fp.name, source="P-SL",
                                 desc=a, category="DEBT"))
            else:
                # 权重 NaN/键数≠6/非数值 → repair=重命名 .bak（可逆）
                _add_issue(_make_json_rename_issue(label, fp, a))

    # ---- (1b) 参数固化告警台账消费（O-4/R4：告警必须有消费者，2026-09-17）----
    # P-7 写入侧已有 logger.warning + jsonl 台账，此处补齐下游：
    # 近 48h 有 ALERT_PARAM_NOT_PERSISTED → DEBT 入 RVR 报告（根因=tuner
    # 重置/锁链，非自动可修，不阻塞；持续出现即人工专项信号）。
    try:
        n_palert, palert_desc = _consume_param_alerts()
    except Exception as e:  # 消费自身绝不阻断审计
        get_logger(__name__).warning(
            "[O-4] 参数固化告警消费异常(留痕): %s", e, exc_info=True)
        n_palert, palert_desc = 0, "消费异常: %s" % e
    if n_palert > 0:
        desc = ("参数固化告警近 48h %d 条（P-7 ALERT_PARAM_NOT_PERSISTED；"
                "根因=tuner 重置/锁链，非自动可修 → DEBT）最近: %s"
                % (n_palert, palert_desc))
        alerts.append(desc)
        _add_issue(Issue(key="P-SL/param-alert", source="P-SL",
                         desc=desc, category="DEBT"))
    else:
        findings.append("参数固化告警台账已消费: 近 48h 0 条（%s）" % palert_desc)

    # ---- (2) enhanced_predictor_v10.pkl 完整性 + 契约列数 ----
    try:
        sys.path.insert(0, str(ROOT / "src"))
        from src.core.models.model_version_manager import ModelVersionManager
        mvm = ModelVersionManager(MODELS)
        res = mvm.validate_model_integrity()
        if not res["valid"]:
            desc = "enhanced_predictor 损坏（integrity invalid）→ RVR 修复（rollback_to_backup）"
            alerts.append(desc)
            _add_issue(_make_pkl_issue(desc, guard))
        else:
            # 契约列数检查：pkl 内 feature_cols 长度 vs best_feature_config.json
            fc_len = None
            try:
                with open(MODELS / "enhanced_predictor_v10.pkl", "rb") as f:
                    st = __import__("pickle").load(f)
                fc = st.get("feature_cols") or (st.get("metadata", {}) or {}).get("feature_cols")
                fc_len = len(fc) if fc else None
            except Exception:
                fc_len = None
            expected, exp_src = resolve_contract_expected(MODELS)
            if fc_len and expected and fc_len != expected:
                desc = ("契约列数漂移: pkl=%s vs config=%s（源 %s）→ PROBLEM"
                        "（无自动修复器，需训练数据重建 → RVR BLOCK）"
                        % (fc_len, expected, exp_src))
                alerts.append(desc)
                _add_issue(Issue(key="P-SL/contract-drift", source="P-SL",
                                 desc=desc, category="PROBLEM",
                                 repair=None, recheck=None))
            elif fc_len and expected:
                findings.append("enhanced_predictor feature_cols=%d 与契约基准 %d 一致（源 %s）"
                                % (fc_len, expected, exp_src))
            elif fc_len:
                # 【2026-11-14】原此处直接打印「契约一致」——expected 恒 None 时等于
                # 未比对就宣称一致（假绿）。改为显式登记 DEBT：契约基准缺失必须可见。
                desc = ("契约基准不可判定: pkl feature_cols=%d，但 best_feature_config.json "
                        "无 select_top、feature_config_v9.json 无列数键 → 本项未比对（DEBT）"
                        % fc_len)
                alerts.append(desc)
                _add_issue(Issue(key="P-SL/contract-baseline-missing", source="P-SL",
                                 desc=desc, category="DEBT"))
    except Exception as e:
        alerts.append("enhanced_predictor 校验异常: %s" % e)

    ph.dur = time.time() - t0
    n_alert = len(alerts)
    ph.status = "PASS" if n_alert == 0 else "WARN"
    parts = []
    if alerts:
        parts.append("告警/登记 %d 项（进入 RVR 修复-复检闭环）" % n_alert)
    if findings:
        parts.append("信息 %d 项" % len(findings))
    ph.detail = ("；".join(parts) if parts else "自学习模型全部健康") + \
                ("" if not DRY_RUN else " [DRY-RUN]")
    ph.output_tail = "\n".join((alerts + findings)[-8:])
    G_ALERTS.extend(alerts)
    return ph


def _sha256_file(fp):
    h = hashlib.sha256()
    with open(fp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _gzip_decompressed_sha256(gzfp):
    h = hashlib.sha256()
    with gzip.open(gzfp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def phase_autofix():
    """P4 自动修复：历史日志压缩 + .log/.gz 冗余去重 + 临时探针清理。

    严守「SHA-256 双向校验后才删原件」，校验失败一律保留原件。
    自学习模型的可逆状态修复已改由 RVR 闭环（P5）执行。
    """
    ph = Phase("P4 自动修复（日志/冗余/探针）")
    t0 = time.time()
    today = datetime.now().strftime("%Y%m%d")
    actions, errors = [], []

    # [O-94 2026-10-17] DRY-RUN 必须真的是只读：本阶段会 os.remove 压缩后的
    # 周期日志与临时探针。2026-10-16 门控未及、审计退化为 DRY-RUN 时，P4 仍
    # 真实删除了 daily_cycle_run_PROD_20261015.log（报告却宣称「只读排查」）
    # —— 「只读」名不副实，且与审计降级告警语义冲突。此处显式跳过删除动作。
    if DRY_RUN:
        ph.dur = time.time() - t0
        ph.status = "SKIP"
        ph.detail = "DRY-RUN：只读排查，跳过日志压缩/去重/探针清理（不执行任何删除）"
        ph.output_tail = "[DRY-RUN] 未执行删除"
        return ph

    # (1) 压缩非今日的周期运行日志
    for fp in sorted(glob.glob(str(LOGS / "daily_cycle_run_PROD_*.log"))):
        base = os.path.basename(fp)
        if today in base:
            continue                       # 今日活跃日志绝不触碰
        gz = fp + ".gz"
        try:
            orig_sha = _sha256_file(fp)
            if os.path.exists(gz):
                # .log 与 .gz 并存：校验后删冗余 .log
                if _gzip_decompressed_sha256(gz) == orig_sha:
                    os.remove(fp)
                    actions.append("去重删冗余 %s" % base)
                else:
                    errors.append("%s 与已存 .gz 不一致，两者均保留" % base)
                continue
            with open(fp, "rb") as fi, gzip.open(gz, "wb", compresslevel=9) as fo:
                while True:
                    chunk = fi.read(1 << 20)
                    if not chunk:
                        break
                    fo.write(chunk)
            if _gzip_decompressed_sha256(gz) == orig_sha:
                os.remove(fp)
                actions.append("压缩 %s -> .gz" % base)
            else:
                os.remove(gz)
                errors.append("%s 压缩校验失败，保留原件" % base)
        except Exception as e:
            errors.append("%s 处理异常: %s" % (base, e))

    # (2) 清理本工具自身/历史遗留的临时探针（仅 _probe_ 前缀）
    for fp in glob.glob(str(SCRIPTS / "_probe_*.py")):
        try:
            os.remove(fp)
            actions.append("清理临时探针 %s" % os.path.basename(fp))
        except Exception as e:
            errors.append("探针清理失败 %s: %s" % (os.path.basename(fp), e))

    ph.dur = time.time() - t0
    ph.detail = "执行 %d 项；异常 %d 项" % (len(actions), len(errors))
    ph.output_tail = "\n".join((actions + errors)[-8:])
    ph.status = "PASS" if not errors else "WARN"
    return ph


# ---------------------------------------------------------------------------
# 报告与判定
# ---------------------------------------------------------------------------

def _disposition_for(phase_name):
    """按 issue.source 前缀汇总某阶段的 RVR 处置（供报告「处置」列）。"""
    rel = [it for it in G_ISSUES if phase_name.startswith(it.source)]
    if not rel:
        return "—"
    n_fix = sum(1 for it in rel if it.status == "FIXED_VERIFIED")
    n_debt = sum(1 for it in rel if it.status == "DEBT")
    n_blk = sum(1 for it in rel if it.status == "BLOCK")
    parts = []
    if n_fix:
        parts.append("修复%d" % n_fix)
    if n_debt:
        parts.append("债%d" % n_debt)
    if n_blk:
        parts.append("堵%d" % n_blk)
    return "/".join(parts) if parts else "…"


# 【O-108】GATE_BLOCK 归因台账（append-only）：同日多轮审计会覆盖
# results/pre_cycle_audit_<date>.md 与 logs/pre_cycle_audit_run_<date>.log，
# 首轮「哪道门 FAIL」随之丢失（10-25 实证）。本台账按次追加，永久留痕。
# 路径在 _append_blockers_ledger 内由 LOGS 现算（便于测试重定向 LOGS）。
_MAX_PREV_REPORT_COPIES = 4


def _rotate_prev_report(path: Path) -> Path | None:
    """落盘前把既有同日报告另存 _pass<N> 副本（旁路，失败一律吞掉）。"""
    try:
        if not path.exists() or path.stat().st_size == 0:
            return None
        stem, suffix = path.stem, path.suffix
        pattern = "%s_pass*%s" % (stem, suffix)
        n = len(list(path.parent.glob(pattern))) + 1
        dst = path.parent / ("%s_pass%d%s" % (stem, n, suffix))
        shutil.copy2(path, dst)
        for old in sorted(path.parent.glob(pattern))[:-_MAX_PREV_REPORT_COPIES]:
            try:
                old.unlink()
            except OSError:
                pass
        print("  [O-108] 已有同日审计报告，另存副本: %s" % dst.name)
        return dst
    except Exception:
        return None


def _append_blockers_ledger(blocking_fail, blocked_issues) -> None:
    """GATE_BLOCK 时追加一行根因台账（纯旁路，绝不影响放行判定与退出码）。"""
    try:
        rec = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "date": datetime.now().strftime("%Y%m%d"),
            "blocking_fail": [
                {"name": p.name, "detail": str(p.detail)[:300]} for p in blocking_fail
            ],
            "blocked_issues": [
                {"key": it.key, "desc": str(it.desc)[:300]} for it in blocked_issues
            ],
        }
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(LOGS / "pre_cycle_audit_blockers.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def build_report(all_phases, decision, elapsed):
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    path = RESULTS / ("pre_cycle_audit_%s.md" % stamp)
    # 【O-108】同日重跑会覆盖上一轮报告（首轮 GATE_BLOCK 明细随之丢失）
    _rotate_prev_report(path)

    lines = [
        "# PL5 日循环启动前全自动运维排查报告",
        "",
        "**生成时间**: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "**总耗时**: %.1f 分钟（预算 90 分钟）" % (elapsed / 60.0),
        "**放行判定**: %s" % decision,
        "**运行模式**: %s" % ("DRY-RUN（只报告不修复）" if DRY_RUN else "RVR 修复-复检闭环"),
        "",
        "## 判定口径",
        "",
        "- **阻塞门（生产就绪门）**：编译 / preflight / 数据完整性 / 任务映射 / Run-Lock 回归。",
        "- **RVR 闭环（2026-09-15 客户要求）**：排查出的问题必须先修复并复检通过才放行；"
        "修不了 → GATE_BLOCK（推迟 30-60 分钟可接受）。DEBT 白名单（已登记技术债）不阻塞。",
        "- **不阻塞**：lint 风格债、Git 未提交、契约锁元数据漂移、深度体检中的历史债。",
        "  理由：深度体检 P0 计数含 lint 风格债与检测器口径项，若按 P0>0 一律阻塞则"
        "日循环 100% 无法启动；阻塞门以五项实测结论为准。",
        "- **全自动修复边界**：仅限可逆状态（JSON 重命名备份 / 权重回退 DEFAULT / "
        "pkl rollback_to_backup）。核心 .py 代码改动 / 模型重训 / 新特征组启用"
        "不自动做，发现问题自动告警 + 邮件报告（已自动邮件告警，无需人工拍板）。",
        "- **进程活跃保护**：若排查时主链已在跑，跳过 pkl/权重修复（复检不过 → BLOCK）。",
        "",
        "## 阶段明细",
        "",
        "| 阶段 | 状态 | 阻塞项 | 耗时 | 处置 | 说明 |",
        "|------|------|--------|------|------|------|",
    ]
    for p in all_phases:
        lines.append("| %s | %s %s | %s | %.1fs | %s | %s |" % (
            p.name, p.icon, p.status, "是" if p.blocking else "否",
            p.dur, _disposition_for(p.name), p.detail.replace("|", "/")[:80]))

    lines += ["", "## RVR 修复-复检闭环明细", ""]
    if G_ISSUES:
        lines += [
            "| key | 来源 | 类别 | 处置 | 描述 | 备注 |",
            "|-----|------|------|------|------|------|",
        ]
        for it in G_ISSUES:
            lines.append("| %s | %s | %s | %s | %s | %s |" % (
                it.key, it.source, it.category, it.status,
                it.desc.replace("|", "/")[:60],
                "；".join(n.replace("|", "/") for n in it.notes)[:120]))
    else:
        lines.append("无登记问题（全部健康）。")
    lines.append("")

    lines += ["", "## 关键输出尾部", ""]
    for p in all_phases:
        if p.output_tail.strip():
            lines.append("### %s" % p.name)
            lines.append("```")
            lines.append(p.output_tail.strip())
            lines.append("```")
            lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _alert_blocking_fail(blocking_fail):
    """[F-A 2026-10-17] 阻塞门 FAIL 必须进告警邮件。

    blocking_fail 由 Phase.status 直驱 code=2，与 RVR Issue 无关联，故
    send_alert_email 只扫 G_ALERTS/G_ISSUES 时会整条漏掉 —— 「门没过却零通知」。
    与 RVR blocked_issues 行重复属可接受（阶段级 vs Issue 级视角不同）。
    """
    for p in blocking_fail:
        G_ALERTS.append("🚫 阻塞门未过（GATE_BLOCK 根因，本轮可能整周期不放行）: %s — %s"
                        % (p.name, p.detail[:120]))


def send_alert_email(all_phases, elapsed):
    """自动把预排查告警（自学习模型问题 / 代码级问题 / RVR 处置结果）以邮件发出。

    全自动，无需人工拍板。凭据/收件人从环境变量取（与 analyze_and_send 约定一致）：
      PL5_EMAIL / PL5_AUTH_CODE / PL5_RECIPIENT（缺省回退 PL5_EMAIL）。
    失败 / 超时 / 缺凭据一律降级跳过，绝不阻塞日循环启动。
    """
    if DRY_RUN:
        print("[send_alert_email] DRY-RUN：不真实发信，已收集告警 %d 项 / 修复 %d 项 / RVR 登记 %d 项"
              % (len(G_ALERTS), len(G_REPAIRS), len(G_ISSUES)))
        return
    if not (G_ALERTS or G_REPAIRS or G_ISSUES):
        return

    try:
        # 注意：email_sender 内部 `from src.core.utils.logger import logger`，
        # 需要 F:\PL5（src 命名空间根）在 sys.path；同时加 F:\PL5\src 以支持顶层 app。
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "src"))
        from src.app.email_sender import EmailSender
    except Exception as e:
        print("[send_alert_email] 导入发信模块失败，降级跳过: %s" % e)
        return

    sender_email = os.environ.get("PL5_EMAIL", "")
    auth_code = os.environ.get("PL5_AUTH_CODE", "")
    recipient = os.environ.get("PL5_RECIPIENT", "") or sender_email
    if not (sender_email and auth_code and recipient):
        # 保持原 stdout 文案不变（既有 grep/人工阅读习惯不受影响）
        print("[send_alert_email] 凭据/收件人缺失（PL5_EMAIL/PL5_AUTH_CODE/PL5_RECIPIENT），降级跳过")
        # [O-88 2026-10-16] 补一条 **logger WARNING**：原实现只 print() 后 return，
        # 审计侧 grep 只扫 logger 记录时会整条漏掉 ⇒「有 GATE_BLOCK 想通知、
        # 却一条都发不出去」长期静默（审计 wrapper 进程无 env 凭据，恒定降级）。
        # 本处**只补留痕**：仍 return，退出码与放行语义完全不变
        # （是否升级为 GATE_BLOCK 属放行语义变更，须单独立项决策）。
        try:
            from src.core.utils.logger import logger as _audit_logger

            _audit_logger.warning(
                "[O-88][ALERT-CHANNEL-DOWN] 审计告警邮件不可用：本进程缺 "
                "PL5_EMAIL/PL5_AUTH_CODE/PL5_RECIPIENT，本轮告警仅本地留痕、无外部通知"
            )
        except Exception:
            # 留痕器自身异常不得影响审计流程（审计仍在跑，不能因告警失败而中断）
            pass
        return

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    items = []
    blocked_issues = [it for it in G_ISSUES if it.status == "BLOCK"]
    fixed_issues = [it for it in G_ISSUES if it.status == "FIXED_VERIFIED"]
    debt_issues = [it for it in G_ISSUES if it.status == "DEBT"]
    for a in G_ALERTS:
        items.append("⚠️ 需关注: %s" % a)
    for r in G_REPAIRS:
        items.append("🔧 已自动修复: %s" % r)
    for it in fixed_issues:
        items.append("✅ RVR 已修复并复检: %s — %s" % (it.key, it.desc))
    for it in blocked_issues:
        items.append("🚫 RVR 阻塞（GATE_BLOCK 根因）: %s — %s" % (it.key, it.desc))
    for it in debt_issues:
        items.append("🗂️ RVR 技术债（白名单，不阻塞）: %s — %s" % (it.key, it.desc))
    if not items:
        return

    body_html = (
        "<h3>PL5 日循环启动前全自动运维排查 - 告警</h3>"
        "<p>生成时间: %s</p>"
        "<p>总耗时: %.1f 分钟</p>"
        "<p>运行模式: RVR 修复-复检闭环——先修复并复检，全绿才放行；DEBT 白名单除外</p>"
        "<ul>%s</ul>"
        % (stamp, elapsed / 60.0, "".join("<li>%s</li>" % i for i in items))
    )
    body_text = ("PL5 日循环启动前运维告警\n生成时间: %s\n"
                 "运行模式: RVR 修复-复检闭环（先修复并复检，全绿才放行）\n\n" % stamp)
    for i in items:
        body_text += "- %s\n" % i
    subject = "[PL5 运维] 日循环启动前自动排查告警 (%d 项)" % len(items)

    def _send():
        try:
            sender = EmailSender(sender_email, auth_code)
            sender.send_report(recipient, subject, body_html, body_text)
            print("[send_alert_email] 已发送告警邮件 -> %s（%d 项）" % (recipient, len(items)))
        except Exception as e:
            print("[send_alert_email] 发送失败，降级跳过: %s" % e)

    # daemon 线程 + join(30s) 超时保护：绝不因发信卡住阻塞日循环
    t = threading.Thread(target=_send, daemon=True)
    t.start()
    t.join(timeout=30)
    if t.is_alive():
        print("[send_alert_email] 发信超过 30s 未返回，超时放弃（不阻塞日循环）")


def _refresh_gate_lock_mtime():
    """[⑨ 2026-10-17] 阶段边界刷新门锁 mtime，防「审计耗时长于 45min 新鲜窗」→
    guard 提前放行主链（门控 fail-open）。

    只在「本轮由本审计持有门锁」时刷新；审计进程死亡后无人刷新 → 锁仍按 45min
    老化（保留崩溃兜底），刻意不引入心跳线程以免「僵活进程 → 永锁」。
    """
    if not _GATE_LOCK_OWNED:
        return
    try:
        from pl5_proc_utils import PRE_AUDIT_LOCK_PATH
        if PRE_AUDIT_LOCK_PATH.exists():
            os.utime(str(PRE_AUDIT_LOCK_PATH), None)
    except Exception:
        pass  # 刷新失败不影响审计（45min 老化兜底仍在）


def _unexpired_gate_block():
    """只读判定：当前门锁是否为**未过期**的 GATE_BLOCK。

    [O-93·R1 2026-10-17] 审计启动时的 write_audit_lock(blocked=False) 是第三个
    建锁入口，早前两处已加保护，此处若无条件写回会把上一轮 GATE_BLOCK 降级成
    「排查中」锁 —— 一旦审计中途被杀，BLOCK 永久丢失。故继承而非覆盖：
    放行裁决权仍归收口（code==0 才 release，code==2 重写 blocked + 新 valid_until）。
    """
    try:
        import json as _j
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "monitor"))
        from pl5_proc_utils import PRE_AUDIT_LOCK_PATH
        data = _j.loads(PRE_AUDIT_LOCK_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except Exception as e:
        print("[audit-gate] ⚠️ 旧锁读取失败（按无 BLOCK 处理）: %s" % e)
        return False
    if not (isinstance(data, dict) and data.get("blocked")):
        return False
    vu = data.get("valid_until")
    if not vu:
        return False
    try:
        return datetime.now() < datetime.fromisoformat(str(vu))
    except Exception as e:
        print("[audit-gate] ⚠️ valid_until 解析失败（按已过期处理）: %s" % e)
        return False


def main():
    global DRY_RUN, _GATE_LOCK_OWNED
    if "--dry-run" in sys.argv:
        DRY_RUN = True
    t_start = time.time()

    # ---- 审计门锁（2026-09-05「先修复后启动」）----
    # 排查期间持锁 -> guard/sentinel 推迟 pipeline 拉起；结束后按判定处置：
    #   GATE_PASS -> release（guard 60s~5min 内拉起主链）
    #   GATE_BLOCK -> blocked 锁保留至次日 21:00（本轮周期不启动）
    #   异常/中断 -> finally release（宁可使 guard 恢复常规自愈，不留死锁）
    # DRY-RUN 不碰锁（不影响在线 guard 行为）。
    lock_held = False
    inherited_block = False
    if not DRY_RUN:
        try:
            sys.path.insert(0, str(ROOT))
            sys.path.insert(0, str(ROOT / "monitor"))
            from pl5_proc_utils import write_audit_lock
            inherited_block = _unexpired_gate_block()
            if inherited_block:
                print("[audit-gate] 继承未过期 GATE_BLOCK（不降级为排查锁）；"
                      "仅当本轮 GATE_PASS 才由收口 release")
            else:
                write_audit_lock(blocked=False, reason="pre-cycle audit running")
            lock_held = True
            # [⑨ 2026-10-17] 仅当非 DRY_RUN 且锁已建/已继承时置真 → 后续
            # 阶段边界才刷新 mtime（DRY_RUN 不碰锁，保持只读语义）。
            _GATE_LOCK_OWNED = True
            print("[audit-gate] 锁已就位 -> guard/sentinel 将推迟 pipeline 拉起直至排查完成")
        except Exception as e:
            print("[audit-gate] 锁创建失败（降级为无门控运行，guard 行为不变）: %s" % e)

    try:
        code = _audit_main_body(t_start)
    except Exception:
        # 异常/中断路径：释放锁，让 guard 恢复常规自愈（45min 老化是第二道兜底），
        # 宁可主链照常拉起也不让系统无监护空转。
        # ⛔ 继承来的 GATE_BLOCK 绝不在异常路径释放：那等于「排查没跑完就放行」，
        #    正是 GATE_BLOCK 要防的「带病启动」。
        if lock_held and not inherited_block:
            _audit_gate_finalize(blocked=False)
        elif inherited_block:
            print("[audit-gate] 异常中断但继承的 GATE_BLOCK 保持有效（不放行）")
        raise
    # 正常结束：按判定处置锁
    if lock_held:
        if code == 2:
            until = (datetime.now() + timedelta(days=1)).replace(
                hour=22, minute=1, second=0, microsecond=0
            ).isoformat(timespec="seconds")
            _audit_gate_finalize(blocked=True, reason="GATE_BLOCK: 生产就绪门未过", until=until)
        else:
            _audit_gate_finalize(blocked=False)
    return code


def _audit_gate_finalize(blocked, reason="", until=None):
    try:
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "monitor"))
        from pl5_proc_utils import PRE_AUDIT_LOCK_PATH, write_audit_lock
        if blocked:
            write_audit_lock(blocked=True, valid_until=until, reason=reason)
            print("[audit-gate] GATE_BLOCK -> 锁保留至 %s，本轮周期不启动主链" % until)
        else:
            PRE_AUDIT_LOCK_PATH.unlink()
            print("[audit-gate] 锁已释放 -> guard/sentinel 恢复常规自愈（60s~5min 内拉起主链）")
    except FileNotFoundError:
        # [F-C 2026-10-17] 原文案硬编码 "...:L665 in ..."，行号早已漂移且会持续
        # 漂移；改为不依赖行号的表述（保留 exc_info 以便需要时定位）。
        get_logger(__name__).warning(
            '[silent-except] _audit_gate_finalize: 锁文件已不存在（FileNotFoundError），按已释放处理',
            exc_info=True)
    except Exception as e:
        print("[audit-gate] 锁处置失败（45min 老化兜底会自动清除）: %s" % e)
        # [C-2 2026-10-17] 本函数在无人值守的计划任务上下文中运行，仅 print()
        # 极易被漏看（45min mtime 老化是唯一兜底）。补 logger WARNING 留痕。
        try:
            get_logger(__name__).warning(
                "[C-2][audit-gate] 门锁处置失败，依赖 45min 老化兜底自动清除: %r", e)
        except Exception:
            pass


def family_wise_drift(scan_results: list[dict[str, object]], alpha: float = 0.05,
                      n_scales: int = 5) -> dict[str, object]:
    """跨位置×尺度的全族系 Bonferroni 漂移判定（纯函数，无 I/O）。

    ``uniformity_scan`` 只做单位置族内校正（α/K）；调用方对 P 个位置各调一次，
    实际检验数是 P×K。若直接采用各单位置的 ``drift_any``，整体 FWER 会被放大到
    1-(1-α/K)^(P×K)（P=5、K=5 时约 22%），在 i.i.d. 工作假设下周期性误报。
    本函数按全族系门限 α/(P×K) 重查原始 p 值：收紧误报但不取消告警，
    也不修改 ``uniformity_scan`` 的任何行为。

    Args:
        scan_results: 每个位置的 uniformity_scan 返回值（含 scales 字典）。
        alpha: 全族系显著性上限，由调用方从 metrics.ALPHA 注入。
        n_scales: 单位置参与判定的尺度数（默认 5）。

    Returns:
        dict: ``drift_any``(bool) / ``alpha_family``(float) / ``n_tests``(int) /
        ``hits``(list)。缺数（INFO_INSUFFICIENT 或 p 非数值）跳过，不补零、不触发。
    """
    n_positions = len(scan_results)
    n_tests = max(1, n_positions * max(1, n_scales))
    alpha_family = float(alpha) / n_tests
    hits: list[dict[str, object]] = []
    for position, res in enumerate(scan_results):
        if not isinstance(res, dict):
            continue
        scales_map = res.get("scales")
        if not isinstance(scales_map, dict):
            continue
        for scale, rec in scales_map.items():
            if not isinstance(rec, dict) or rec.get("status") == "INFO_INSUFFICIENT":
                continue
            p = rec.get("p")
            # 缺数 fail-closed 到「不触发」：None/INFO_INSUFFICIENT/非数值一律跳过
            if isinstance(p, bool) or not isinstance(p, (int, float)):
                continue
            if float(p) < alpha_family:
                hits.append({"position": position, "scale": str(scale), "p": float(p)})
    return {"drift_any": bool(hits), "alpha_family": alpha_family,
            "n_tests": n_tests, "hits": hits}


def phase_process_integrity():
    """P0a：过程完整性硬闸门（数据质量守门 + 事前漂移嗅探）。

    设计铁律（对齐客户方案「重训触发加数据质量守门」+ i.i.d. 现实）：
    - **数据审计硬事实**（缺口/重复期/数字越界/缺字段）→ 确定性 BLOCK 主链。
      load_history 对期号非严格递增直接抛 ValueError，缺口/重复即触发；
      越界/缺字段亦由 audit_input_data 兜底。绝不在损坏数据上训练。
    - **多尺度均匀性扫描**（解析卡方，无 MC，快）→ 仅 WARN 告警。i.i.d. 系统下
      判定族合成零分布残余误报率 ~13%（watch）/ ~1%（anomaly），若据此 BLOCK 会
      误杀 24/7 自愈周期 → 告警进报告+邮件，不阻塞。
    - 全量统计监控（run_process_monitor MC 标定、逐特征定位漂移来源）在
      daily_check 第 12 项（非阻塞报告级）执行，肉眼可追微小偏差根源。
    - 检测层自身异常 → fail-open（WARN），绝不因监控故障阻塞生产。
    """
    ph = Phase("过程完整性闸门(数据质量)", blocking=True)
    t0 = time.time()
    try:
        sys.path.insert(0, str(ROOT))
        import numpy as np
        from src.core.monitoring.process_monitor import (
            POSITION_KEYS as MON_POS,
            load_history,
            audit_input_data,
        )
        from src.core.self_learn_health.metrics import ALPHA, uniformity_scan
    except Exception as e:
        ph.status = "WARN"
        ph.detail = "过程完整性检查导入失败(fail-open): %s" % str(e)[:120]
        ph.dur = time.time() - t0
        return ph
    try:
        hist_path = ROOT / "data" / "raw" / "pl5_history.txt"
        if not hist_path.exists():
            ph.status = "WARN"
            ph.detail = "历史文件缺失，跳过过程完整性检查"
            ph.dur = time.time() - t0
            return ph
        try:
            records = load_history(str(hist_path))
        except ValueError as e:
            # 期号非严格递增/字段非法 → 数据完整性破坏 → 必须 BLOCK
            ph.status = "FAIL"
            ph.detail = "历史文件校验失败(数据完整性破坏)→BLOCK: %s" % str(e)[:110]
            ph.dur = time.time() - t0
            return ph
        audit = audit_input_data(records)
        n_viol = (audit["n_gaps"] + audit["n_duplicates"]
                  + audit["n_digit_violations"] + audit["n_missing_fields"])
        if n_viol > 0:
            ph.status = "FAIL"
            ph.detail = ("数据审计硬违规 %d 项(缺口%d/重复%d/越界%d/缺字段%d)→BLOCK 主链"
                         % (n_viol, audit["n_gaps"], audit["n_duplicates"],
                            audit["n_digit_violations"], audit["n_missing_fields"]))
            ph.dur = time.time() - t0
            return ph
        # 解析多尺度均匀性扫描（每位置），仅 WARN 级
        # 【C67 口径收紧】uniformity_scan 内部只做族内 Bonferroni（α/5）；
        # 调用方跨 5 位置各调一次 = 25 检验，必须把跨位置纳入同一族系，
        # 否则 i.i.d. 工作假设下 FWER≈22%，45 轮反复出现伪 WARN。
        dm = np.asarray([r["digits"] for r in records], dtype=int)
        scales = (50, 100, 200, 500, 1000)
        scan_results = [uniformity_scan(list(dm[:, j]), scales=scales)
                        for j in range(dm.shape[1])]
        gate = family_wise_drift(scan_results, alpha=ALPHA, n_scales=len(scales))
        if gate["drift_any"]:
            hits = "; ".join(
                "位置%s/%s(p=%.5g)" % (h["position"], h["scale"], h["p"])
                for h in gate["hits"][:5]
            )
            ph.status = "WARN"
            ph.detail = (
                "数据审计通过；均匀性扫描 watch(全族系 α_fam=%.5f, %d位置×%d尺度, "
                "命中: %s)；i.i.d. 仅为工作假设,越界项需人工复核,非阻塞"
                % (gate["alpha_family"], len(scan_results), len(scales), hits)
            )
        else:
            ph.status = "PASS"
            ph.detail = (
                "数据审计 0 违规；均匀性扫描正常(n=%d, 全族系 α_fam=%.5f, "
                "%d位置×%d尺度未越界；i.i.d. 仅为工作假设,未拒绝≠证明)"
                % (len(records), gate["alpha_family"], len(scan_results), len(scales))
            )
    except Exception as e:
        ph.status = "WARN"  # fail-open
        ph.detail = "过程完整性检查异常(fail-open): %s" % str(e)[:120]
    ph.dur = time.time() - t0
    return ph


def _audit_main_body(t_start):
    print("=" * 72)
    print("PL5 日循环启动前 90 分钟全自动运维排查（RVR 修复-复检闭环）  %s%s"
          % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "  [DRY-RUN]" if DRY_RUN else ""))
    print("=" * 72)

    del G_ISSUES[:]                     # 幂等：每次运行重建登记表
    all_phases = []
    # [⑨ 2026-10-17] 阶段边界刷新门锁 mtime：审计预算 90min 远大于 guard 的
    # 45min 新鲜窗（PRE_AUDIT_LOCK_FRESH_SEC=2700s），不刷新则超 45min 时 guard
    # 会提前放行主链（门控 fail-open）。每次刷新把「无刷新间隔」限制在单阶段内
    # （【M0-B】最大 P3 daily_check 2400s < 2700s 窗口：拆分后最坏 =
    # 关键子集 300s + 全量 1500s + ruff/bandit 等历史开销 200-300s）。DRY_RUN /
    # 未持锁时为 no-op。
    _refresh_gate_lock_mtime()
    all_phases.append(phase_system_snapshot())
    _refresh_gate_lock_mtime()
    all_phases.append(phase_selflearn())        # 自学习模型专项（检测→RVR 登记）
    _refresh_gate_lock_mtime()
    all_phases.extend(phase_gate_core())
    _refresh_gate_lock_mtime()
    all_phases.extend(phase_contract())
    _refresh_gate_lock_mtime()
    all_phases.append(phase_deep_code_audit())
    _refresh_gate_lock_mtime()
    all_phases.append(phase_autofix())
    _refresh_gate_lock_mtime()
    all_phases.append(phase_process_integrity())   # P0a 过程完整性硬闸门（数据质量守门）

    # ---- RVR 修复-复检闭环（2026-09-15 客户要求：先修复并复检，全绿才放行）----
    _refresh_gate_lock_mtime()
    fixed, debts, blocked_issues = run_rvr_loop(G_ISSUES, max_rounds=2, dry_run=DRY_RUN)
    for it in fixed:
        G_REPAIRS.append("RVR 已修复并复检: %s — %s" % (it.key, it.desc))
    # 【2026-10-21】INCONCLUSIVE 非阻塞，但必须进告警邮件（不得静默放行）
    _alert_inconclusive()

    rvr_ph = Phase("P5 RVR 修复-复检闭环")
    rvr_ph.status = "WARN" if (fixed or debts or blocked_issues) else "PASS"
    rvr_ph.detail = ("修复并复检 %d / 技术债 %d / 阻塞 %d"
                     % (len(fixed), len(debts), len(blocked_issues))) + \
                    (" [DRY-RUN]" if DRY_RUN else "")
    rvr_ph.output_tail = "\n".join(
        "%s [%s/%s] %s" % (it.key, it.category, it.status,
                           (it.notes[-1] if it.notes else it.desc))
        for it in G_ISSUES)
    all_phases.append(rvr_ph)

    elapsed = time.time() - t_start

    # ---- 生产就绪门判定（含 RVR BLOCK 项）----
    blocking_fail = [p for p in all_phases if p.blocking and p.status == "FAIL"]
    # [F-A 2026-10-17] 阻塞门 FAIL 直驱 code=2，与 RVR Issue 无关；若不显式登记，
    # send_alert_email 只扫 G_ALERTS/G_ISSUES 会整条漏掉（门没过却零邮件通知）。
    _alert_blocking_fail(blocking_fail)
    warn_items = [p for p in all_phases if p.status == "WARN"]

    print()
    print("-" * 72)
    print("%-34s %-6s %6s  %s" % ("阶段", "状态", "耗时", "说明"))
    print("-" * 72)
    for p in all_phases:
        print("%-34s %s %-5s %5.1fs  %s" % (
            p.name, p.icon, p.status, p.dur, p.detail[:46]))

    print()
    print("-" * 72)
    # [F-D 2026-10-17] 记录 GATE_BLOCK 的真实爆炸半径（仅注释，不改行为）：
    #   阻塞门 FAIL ⇒ code=2 ⇒ main() 写 blocked 锁且 valid_until 归整到**次日
    #   22:01**（见 main 的 until= 构造）⇒ guard/sentinel 本周期**整天不放行**
    #   （≈23h，即整整跳过一轮日循环），**并非模块 docstring 所称「推迟 30-60
    #   分钟」**。恢复途径：人工 scripts/audit_gate_lock.py 覆写/释放，或等次晚
    #   审计重新裁决。实测阻塞门余量 ≥20×（最紧的 P1.2 为 13.2s/300s），故误触发
    #   概率低，但代价必须知情。
    if blocking_fail or blocked_issues:
        decision = "GATE_BLOCK — 阻塞启动日循环（先修复并复检，全绿才放行）"
        code = 2
        # 【O-108】留一份不随报告覆盖而消失的根因台账
        _append_blockers_ledger(blocking_fail, blocked_issues)
    else:
        decision = "GATE_PASS — 放行启动日循环"
        code = 0

    print("总耗时: %.1f 分钟 / 预算 90 分钟" % (elapsed / 60.0))
    print("阻塞门未过项: %d" % len(blocking_fail))
    for p in blocking_fail:
        print("   ❌ %s: %s" % (p.name, p.detail))
    print("RVR 已修复并复检 %d 项: %s"
          % (len(fixed), ", ".join(it.key for it in fixed) if fixed else "无"))
    print("RVR 登记技术债 %d 项（白名单，不阻塞）" % len(debts))
    print("RVR 阻塞 %d 项（根因）:" % len(blocked_issues))
    for it in blocked_issues:
        print("   ❌ %s: %s" % (it.key, it.desc))
    print("自动告警/降级项: %d" % len(warn_items))
    for p in warn_items:
        print("   ⚠️  %s: %s" % (p.name, p.detail[:60]))
    print()
    print("判定: %s" % decision)
    print("-" * 72)

    rp = build_report(all_phases, decision, elapsed)
    print("报告: %s" % rp)

    # 自动邮件告警（全自动，无需人工拍板；非阻塞，超时 30s 保护）
    send_alert_email(all_phases, elapsed)

    if elapsed > TOTAL_BUDGET:
        print("⚠️  排查耗时 %.1f 分钟已超 90 分钟预算" % (elapsed / 60.0))

    return code


if __name__ == "__main__":
    sys.exit(main())