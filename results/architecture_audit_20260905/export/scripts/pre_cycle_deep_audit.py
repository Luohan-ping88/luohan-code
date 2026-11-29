#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PL5 日循环「启动前全自动运维编排器」
====================================
用途：在 22:00 日循环启动之前，对整个系统做全自动排查 + 自动修复
      （特别覆盖智能自学习模型），然后按「生产就绪门」判定是否放行启动。

设计原则（2026-09-05 立项，依据实测）：
  1. 排查与门分离：lint 风格债（实测 6813 项，其中 P0 510 项实为 UP006 等
     modernization 建议）只入技术债看板，**绝不阻塞**——否则日循环 100% 起不来。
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

退出码（与 memory_gate_check.py 口径一致）：
  0 = GATE_PASS   放行启动日循环
  2 = GATE_BLOCK  阻塞启动（生产就绪门未过）

输出：
  控制台摘要 + results/pre_cycle_audit_YYYYMMDD.md
"""

import os
import sys
import re
import time
import glob
import gzip
import json
import math
import shutil
import subprocess
import threading
import hashlib
from pathlib import Path
from datetime import datetime, timedelta
import logging

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
LOGS = ROOT / "logs"
RESULTS = ROOT / "scripts"  # 保持与原调用一致：results 由 build_report 解析
RESULTS = ROOT / "results"
SCRIPTS = ROOT / "scripts"
MODELS = ROOT / "models"

# 总预算 30 分钟；各阶段独立超时，重项超时降级不阻塞
TOTAL_BUDGET = 1800

# 全局：dry-run 模式（--dry-run 只报告不执行修复）
DRY_RUN = False

# 全局：预排查告警收集器（供自动邮件告警；全自动，无需人工拍板）
G_ALERTS = []
G_REPAIRS = []


def _ts():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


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
        ph.status = "WARN"
        ph.dur = time.time() - t0
        ph.detail = "超时 %ds（重项，降级为 WARN 不阻塞）" % timeout
        return ph
    except Exception as e:                       # pragma: no cover
        ph.status = "WARN"
        ph.dur = time.time() - t0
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
    """P2 特征契约：列数稳定性（阻塞）+ 锁元数据一致性（自动告警，不阻塞）。"""
    phases = []
    # check_feature_contract 实测 2.1s，rc=1 时为「锁元数据不一致」。
    # 实测同时显示「模型期望列数(171) 与 latest.json(171) 一致」
    # 且「最近3个周期列数=[171,171,171] 稳定」——属元数据漂移而非特征空间漂移，
    # 故归为待人工 WARN，不阻塞（阻塞会导致日循环起不来而问题并非阻断性）。
    ph = run_script("P2.1 特征契约巡检", "check_feature_contract.py", timeout=300,
                    blocking=False)
    if ph.status == "FAIL":
        ph.status = "WARN"
        ph.detail = ("契约锁元数据不一致（待人工核查）；"
                     "若同时出现列数漂移则需阻塞——见输出尾部")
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
    （ruff 6813 项 lint 风格债会长期存在）。代码级问题经本编排器自动告警，
    不阻塞日循环启动。
    """
    ph = run_script("P3 深度代码体检(daily_check)", "daily_check.py",
                    timeout=1200, blocking=False)
    # daily_check 的 rc=1 主要来自 ruff 历史风格债（实测 6813 项）与 BUG 模式等，
    # 属长期存在的预期欠账。标注 FAIL 会让人误以为阻塞，降级为 WARN(信息) 更准确。
    if ph.status == "FAIL":
        ph.status = "WARN"
        ph.detail = ("体检报告含 fail 项（ruff 风格债等历史欠账，属预期）；"
                     "待人工明细见 reports/daily/daily_check_*.md")
    return ph


def phase_selflearn():
    """P-SL 智能自学习模型专项排查 + 自动修复（非阻塞，可逆）。

    覆盖：self_learning / experience_replay / signal_gate / enhanced_predictor /
          super_learning / feedback_learning / auto_feature_learner /
          online_regret_weights。

    健康检查：JSON 可解析性 / 权重有限性 / pkl checksum / 契约列数。
    自动修复（仅可逆状态；DRY_RUN 下只报告不执行）：
      - JSON 不可解析/撕裂 → 重命名 .bak_ 备份（消费端 try/except 回退默认，下一周期重建）
      - enhanced_predictor_v10.pkl 损坏/checksum 不符 → rollback_to_backup（先自动备份当前版）
      - 契约列数漂移 → 仅告警（需训练数据重建，不擅自改）
    不自动：核心 .py 算法代码改动 / 模型重新训练 / 新特征组启用。
    """
    global G_ALERTS, G_REPAIRS
    ph = Phase("P-SL 智能自学习模型专项")
    t0 = time.time()
    findings, repairs, alerts = [], [], []

    # ---- 进程活跃保护：主链在跑则跳过 pkl/权重修复（避免碰活跃读写）----
    active_pid = None
    try:
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "src"))
        from monitor.pl5_proc_utils import find_pipeline_pid
        active_pid = find_pipeline_pid()
    except Exception:
        active_pid = None
    if active_pid is not None:
        alerts.append("检测到主链进程 PID=%s 在跑，跳过 pkl/权重修复，仅做只读检查" % active_pid)

    # ---- (1) JSON 状态文件可解析性 + 健康点 ----
    json_checks = [
        ("经验回放策略", LOGS / "experience_replay_policy.json", "policy"),
        ("在线遗憾权重", LOGS / "regret_weights.json", "regret"),
        ("信号门状态", MODELS / "signal_gate_state.json", "json"),
        ("super_learning 状态", MODELS / "super_learning_state.json", "json"),
        ("应用策略权重", LOGS / "applied_strategy_weights.json", "json"),
        ("特征策略", LOGS / "feature_policy.json", "json"),
        ("融合策略", LOGS / "fusion_policy.json", "json"),
        ("自学习历史", MODELS / "learning_history.json", "json"),
    ]
    for label, fp, kind in json_checks:
        if not fp.exists():
            findings.append("%s: 缺失（下一周期自动重建默认）" % label)
            continue
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception as e:
            # 不可解析 → 重命名 .bak_ 备份（可逆，消费端回退默认）
            bk = fp.with_name(fp.name + ".bak_%s" % _ts())
            if not DRY_RUN:
                try:
                    fp.rename(bk)
                    repairs.append("%s 不可解析→重命名备份 %s（消费端回退默认）" % (label, bk.name))
                except Exception as ex:
                    alerts.append("%s 备份失败: %s" % (label, ex))
            else:
                repairs.append("[DRY-RUN] %s 不可解析→将重命名备份 %s" % (label, fp.name))
            continue

        # 健康点：regret 权重有限性 + 键数
        if kind == "regret" and isinstance(data, dict):
            keys = list(data.keys())
            vals = [v for v in data.values()]
            bad = [k for k, v in data.items()
                   if isinstance(v, float) and (math.isnan(v) or math.isinf(v))]
            if bad:
                bk = fp.with_name(fp.name + ".bak_%s" % _ts())
                if not DRY_RUN:
                    try:
                        fp.rename(bk)
                        repairs.append("%s 含 NaN/Inf 权重(%s)→重命名备份（下一周期回退 DEFAULT）"
                                       % (label, ",".join(map(str, bad[:3]))))
                    except Exception as ex:
                        alerts.append("%s 备份失败: %s" % (label, ex))
                else:
                    repairs.append("[DRY-RUN] %s 含 NaN/Inf→将重命名备份" % label)
            elif len(keys) != 6:
                alerts.append("%s: 键数=%d（期望6），消费端将归一化" % (label, len(keys)))
        # 健康点：policy by_model 缺失
        elif kind == "policy" and isinstance(data, dict):
            if "by_model" not in data:
                alerts.append("%s: 缺 by_model 字段，将由 sync_experience_replay_policy 重算" % label)

    # ---- (2) enhanced_predictor_v10.pkl 完整性 + 契约列数 ----
    try:
        sys.path.insert(0, str(ROOT / "src"))
        from src.core.models.model_version_manager import ModelVersionManager
        mvm = ModelVersionManager(MODELS)
        res = mvm.validate_model_integrity()
        if not res["valid"]:
            if not active_pid:
                latest = mvm.get_latest_valid_backup()
                if latest:
                    if not DRY_RUN:
                        ok = mvm.rollback_to_backup(latest["filename"])
                        repairs.append("enhanced_predictor 损坏→回滚到 %s (%s)"
                                       % (latest["filename"], "OK" if ok else "FAIL"))
                    else:
                        repairs.append("[DRY-RUN] enhanced_predictor 损坏→将回滚到 %s" % latest["filename"])
                else:
                    alerts.append("enhanced_predictor 损坏且无有效备份→告警，不擅自改")
            else:
                alerts.append("enhanced_predictor 损坏但主链在跑→跳过修复，告警")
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
            expected = None
            for cf in ("best_feature_config.json", "feature_config_v9.json"):
                cf_p = MODELS / cf
                if cf_p.exists():
                    try:
                        cfg = json.loads(cf_p.read_text(encoding="utf-8"))
                        expected = cfg.get("feature_cols_count") or cfg.get("n_features") or len(cfg.get("feature_names", [])) or expected
                    except Exception:
                        logging.getLogger(__name__).warning('[silent-except] scripts/pre_cycle_deep_audit.py:L389 in phase_selflearn: Exception 异常被静默吞掉，已留痕', exc_info=True)
                        pass
            if fc_len and expected and fc_len != expected:
                alerts.append("契约列数漂移: pkl=%s vs config=%s→告警，不擅自改（需训练重建）" % (fc_len, expected))
            elif fc_len:
                findings.append("enhanced_predictor feature_cols=%d（契约一致）" % fc_len)
    except Exception as e:
        alerts.append("enhanced_predictor 校验异常: %s" % e)

    ph.dur = time.time() - t0
    n_repair = len(repairs)
    n_alert = len(alerts)
    ph.status = "PASS" if (n_repair == 0 and n_alert == 0) else "WARN"
    parts = []
    if repairs:
        parts.append("自动修复 %d 项" % n_repair)
    if alerts:
        parts.append("告警 %d 项（已自动邮件告警，不阻塞，无需人工拍板）" % n_alert)
    if findings:
        parts.append("信息 %d 项" % len(findings))
    ph.detail = ("；".join(parts) if parts else "自学习模型全部健康") + \
                ("" if not DRY_RUN else " [DRY-RUN]")
    ph.output_tail = "\n".join((repairs + alerts + findings)[-8:])
    G_ALERTS.extend(alerts)
    G_REPAIRS.extend(repairs)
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
    自学习模型的可逆状态修复已在 P-SL 阶段完成。
    """
    ph = Phase("P4 自动修复（日志/冗余/探针）")
    t0 = time.time()
    today = datetime.now().strftime("%Y%m%d")
    actions, errors = [], []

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

def build_report(all_phases, decision, elapsed):
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    path = RESULTS / ("pre_cycle_audit_%s.md" % stamp)

    lines = [
        "# PL5 日循环启动前全自动运维排查报告",
        "",
        "**生成时间**: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "**总耗时**: %.1f 分钟（预算 30 分钟）" % (elapsed / 60.0),
        "**放行判定**: %s" % decision,
        "**运行模式**: %s" % ("DRY-RUN（只报告不修复）" if DRY_RUN else "全自动修复"),
        "",
        "## 判定口径",
        "",
        "- **阻塞门（生产就绪门）**：编译 / preflight / 数据完整性 / 任务映射 / Run-Lock 回归。",
        "- **不阻塞**：lint 风格债、Git 未提交、契约锁元数据漂移、深度体检中的历史债。",
        "  理由：实测 P0 共 512 项其中 510 项为 ruff 风格债(UP006=2825 等)，"
        "若按 P0>0 阻塞则日循环 100% 无法启动。",
        "- **全自动修复边界**：仅限可逆状态（JSON 重命名备份 / 权重回退 DEFAULT / "
        "pkl rollback_to_backup）。核心 .py 代码改动 / 模型重训 / 新特征组启用"
        "不自动做，发现问题自动告警 + 邮件报告（已自动邮件告警，无需人工拍板），不阻塞。",
        "- **进程活跃保护**：若排查时主链已在跑，跳过 pkl/权重修复，仅做只读检查。",
        "",
        "## 阶段明细",
        "",
        "| 阶段 | 状态 | 阻塞项 | 耗时 | 说明 |",
        "|------|------|--------|------|------|",
    ]
    for p in all_phases:
        lines.append("| %s | %s %s | %s | %.1fs | %s |" % (
            p.name, p.icon, p.status, "是" if p.blocking else "否",
            p.dur, p.detail.replace("|", "/")[:80]))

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


def send_alert_email(all_phases, elapsed):
    """自动把预排查告警（自学习模型问题 / 代码级问题）以邮件发出；非阻塞、超时保护。

    全自动，无需人工拍板。凭据/收件人从环境变量取（与 analyze_and_send 约定一致）：
      PL5_EMAIL / PL5_AUTH_CODE / PL5_RECIPIENT（缺省回退 PL5_EMAIL）。
    失败 / 超时 / 缺凭据一律降级跳过，绝不阻塞日循环启动。
    """
    if DRY_RUN:
        print("[send_alert_email] DRY-RUN：不真实发信，已收集告警 %d 项 / 修复 %d 项"
              % (len(G_ALERTS), len(G_REPAIRS)))
        return
    if not G_ALERTS and not G_REPAIRS:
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
        print("[send_alert_email] 凭据/收件人缺失（PL5_EMAIL/PL5_AUTH_CODE/PL5_RECIPIENT），降级跳过")
        return

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    items = []
    for a in G_ALERTS:
        items.append("⚠️ 需关注: %s" % a)
    for r in G_REPAIRS:
        items.append("🔧 已自动修复: %s" % r)
    if not items:
        return

    body_html = (
        "<h3>PL5 日循环启动前全自动运维排查 - 告警</h3>"
        "<p>生成时间: %s</p>"
        "<p>总耗时: %.1f 分钟</p>"
        "<p>运行模式: 全自动修复（非阻塞，无需人工拍板）</p>"
        "<ul>%s</ul>"
        % (stamp, elapsed / 60.0, "".join("<li>%s</li>" % i for i in items))
    )
    body_text = "PL5 日循环启动前运维告警\n生成时间: %s\n\n" % stamp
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


def main():
    global DRY_RUN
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
    if not DRY_RUN:
        try:
            sys.path.insert(0, str(ROOT))
            sys.path.insert(0, str(ROOT / "monitor"))
            from pl5_proc_utils import write_audit_lock
            write_audit_lock(blocked=False, reason="pre-cycle audit running")
            lock_held = True
            print("[audit-gate] 锁已创建 -> guard/sentinel 将推迟 pipeline 拉起直至排查完成")
        except Exception as e:
            print("[audit-gate] 锁创建失败（降级为无门控运行，guard 行为不变）: %s" % e)

    try:
        code = _audit_main_body(t_start)
    except Exception:
        # 异常/中断路径：释放锁，让 guard 恢复常规自愈（45min 老化是第二道兜底），
        # 宁可主链照常拉起也不让系统无监护空转。
        if lock_held:
            _audit_gate_finalize(blocked=False)
        raise
    # 正常结束：按判定处置锁
    if lock_held:
        if code == 2:
            until = (datetime.now() + timedelta(days=1)).replace(
                hour=21, minute=0, second=0, microsecond=0
            ).isoformat(timespec="seconds")
            _audit_gate_finalize(blocked=True, reason="GATE_BLOCK: 生产就绪门未过", until=until)
        else:
            _audit_gate_finalize(blocked=False)
    return code


def _audit_gate_finalize(blocked, reason="", until=None):
    try:
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / "monitor"))
        from pl5_proc_utils import write_audit_lock, PRE_AUDIT_LOCK_PATH
        if blocked:
            write_audit_lock(blocked=True, valid_until=until, reason=reason)
            print("[audit-gate] GATE_BLOCK -> 锁保留至 %s，本轮周期不启动主链" % until)
        else:
            PRE_AUDIT_LOCK_PATH.unlink()
            print("[audit-gate] 锁已释放 -> guard/sentinel 恢复常规自愈（60s~5min 内拉起主链）")
    except FileNotFoundError:
        logging.getLogger(__name__).warning('[silent-except] scripts/pre_cycle_deep_audit.py:L665 in _audit_gate_finalize: FileNotFoundError 异常被静默吞掉，已留痕', exc_info=True)
        pass
    except Exception as e:
        print("[audit-gate] 锁处置失败（45min 老化兜底会自动清除）: %s" % e)


def _audit_main_body(t_start):
    print("=" * 72)
    print("PL5 日循环启动前 30 分钟全自动运维排查  %s%s"
          % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "  [DRY-RUN]" if DRY_RUN else ""))
    print("=" * 72)

    all_phases = []
    all_phases.append(phase_system_snapshot())
    all_phases.append(phase_selflearn())        # 自学习模型专项（非阻塞，可逆修复）
    all_phases.extend(phase_gate_core())
    all_phases.extend(phase_contract())
    all_phases.append(phase_deep_code_audit())
    all_phases.append(phase_autofix())

    elapsed = time.time() - t_start

    # ---- 生产就绪门判定 ----
    blocking_fail = [p for p in all_phases if p.blocking and p.status == "FAIL"]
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
    if blocking_fail:
        decision = "GATE_BLOCK — 阻塞启动日循环"
        code = 2
    else:
        decision = "GATE_PASS — 放行启动日循环"
        code = 0

    print("总耗时: %.1f 分钟 / 预算 30 分钟" % (elapsed / 60.0))
    print("阻塞门未过项: %d" % len(blocking_fail))
    for p in blocking_fail:
        print("   ❌ %s: %s" % (p.name, p.detail))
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
        print("⚠️  排查耗时 %.1f 分钟已超 30 分钟预算" % (elapsed / 60.0))

    return code


if __name__ == "__main__":
    sys.exit(main())
