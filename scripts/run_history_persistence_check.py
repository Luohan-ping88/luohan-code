#!/usr/bin/env python3
"""
PL5 历史优化落盘检验 —— 全链路强化巡检（日频合并）

覆盖链路（L0~L8），每项细化子检查并产出证据行（✅ / ❌ / ⚠️ / ⏸ / ⛔ / ℹ️）：
  L0 内存门控          : 已用>85% 拦截（调用 scripts/memory_gate_check.py）
  L1 优化效果落盘       : scheduler/workflow/latest/prod-log 三错误/【回退均匀分布硬失败】/窗口成功
  L2 特征实验落盘       : 重型校验(门控)+配置一致+裁定跳变(历史对比)
  L3 信号门控落盘       : state/ledger 健全+字段齐全+刷新纪律(周期在跑则 defer)
  L4 落盘总检          : latest/verdict/signal/pkl 健全 + 接入 check_feature_contract(契约一致性)
  L5 数据链路          : 原始数据/处理数据新鲜度/期号单调
  L6 配置一致性         : 开关↔裁定 / last_verdict_file 存在 / 契约锁被尊重
  L7 进程纪律          : 无重叠周期 / guard·keepalive 存活 / sentinel 计划任务
  L8 报告链路          : 预测报告产物存在 / 非均匀产出

全程只读（L2 重型校验只写 dated 报告；L3 sweep 在周期在跑时 defer，绝不写生产态）。
退出码：0=无 FAIL，1=存在 FAIL，2=仅在 gate BLOCK 且要求硬失败时（默认仍 0，便于自动化）。
"""
import json
import logging  # noqa: F401  # O-32 保留历史导入
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))            # 允许 unpickle src.* 对象
sys.path.insert(0, str(ROOT / "scripts"))  # 允许 import check_feature_contract

# [Tier-3 2026-09-04] 静默吞异常留痕：本脚本为全链路 L0–L8 体检，
# 任何一步读取失败若被静默吞掉，体检结论会「看似通过」实则未检，故统一留痕到 system.log。
try:
    from src.core.utils.logger import get_logger as _get_logger

    _logger = _get_logger("run_history_persistence_check")
except Exception:  # 日志设施不可用时退化为 stderr，绝不因留痕而阻断体检


    class _FallbackLogger:
        def warning(self, msg, *a, **k):
            print(f"[WARN] {msg}", file=sys.stderr)

        def error(self, msg, *a, **k):
            print(f"[ERROR] {msg}", file=sys.stderr)


    _logger = _FallbackLogger()

LOGS = ROOT / "logs"
MODELS = ROOT / "models"
SRC_MODELS = ROOT / "src" / "models"
RESULTS = ROOT / "results"
CONFIG = ROOT / "config" / "scheduler_config_v8.json"
FV_DIR = MODELS / "feature_versions"
LATEST_JSON = FV_DIR / "latest.json"
SIGNAL_STATE = MODELS / "signal_gate_state.json"
SIGNAL_LEDGER = LOGS / "signal_gate_ledger.jsonl"
HISTORY_FILE = LOGS / "history_optimization_check_history.md"
PREDICTOR_PKL = SRC_MODELS / "pl5_predictor_trained.pkl"

PY = str(ROOT / "venv" / "Scripts" / "python.exe")

# 状态常量
PASS, FAIL, WARN, PEND, SKIP, INFO = "✅", "❌", "⚠️", "⏸", "⛔", "ℹ️"

ROWS = []  # (chain, subid, desc, status, evidence)


def row(chain, subid, desc, status, evidence):
    ROWS.append((chain, subid, desc, status, evidence))


def _load(p):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        return {"_error": str(e)}


def _load_lines(p):
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().splitlines()
    except Exception:
        return []


def _pkl_loadable(p):
    try:
        import pickle
        with open(p, "rb") as f:
            pickle.load(f)
        return True, ""
    except Exception as e:
        return False, str(e)[:120]


def _mtime(p):
    try:
        return datetime.fromtimestamp(os.path.getmtime(p))
    except Exception:
        return None


def _hr(t):
    return t.strftime("%Y-%m-%d %H:%M") if t else "?"


# ----------------------------------------------------------------------------
# L0 内存门控
# ----------------------------------------------------------------------------
def chain_l0_memory_gate():
    used_pct, gate_pass, detail = 100.0, False, ""
    try:
        out = subprocess.run(
            [PY, str(ROOT / "scripts" / "memory_gate_check.py")],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        m = re.search(r'"used_pct"\s*:\s*([\d.]+)', out.stdout + out.stderr)
        if m:
            used_pct = float(m.group(1))
        gate_pass = out.returncode == 0
        detail = out.stdout.strip().splitlines()[-1] if out.stdout.strip() else out.stderr.strip()
    except Exception as e:
        # 兜底内联计算
        try:
            import psutil
            used_pct = float(psutil.virtual_memory().percent)
            gate_pass = used_pct <= 85.0
        except Exception as e2:
            detail = f"门控脚本与 psutil 均失败: {e} / {e2}"
    status = PASS if gate_pass else SKIP
    row("L0", "0a", "内存门控(已用>85%拦截)", status,
        f"used_pct={used_pct:.1f}% -> {'放行' if gate_pass else '拦截(重型步骤跳过)'} | {detail}")
    return gate_pass


# ----------------------------------------------------------------------------
# 周期/进程探测
# ----------------------------------------------------------------------------
def detect_cycle():
    """返回 (running, pid, started_str, overlap_count, guard_alive, keepalive_alive, others)"""
    import psutil
    running = None
    guard = keepalive = False
    overlap = 0
    others = []
    for p in psutil.process_iter(["pid", "ppid", "create_time", "cmdline"]):
        cl = " ".join(p.info["cmdline"] or [])
        if "F:\\PL5" in cl or "F:/PL5" in cl or "pl5_daily" in cl:
            started = _hr(datetime.fromtimestamp(p.info["create_time"]))
            if "schedule" in cl and "pl5_daily" in cl:
                running = (p.info["pid"], started)
                overlap += 1
            elif "guard" in cl.lower():
                guard = True
            elif "keepalive" in cl.lower():
                keepalive = True
            else:
                others.append((p.info["pid"], started, cl[:60]))
    # 权威兜底(2026-08-27 修复)：psutil 在跨会话/完整性级别时经常读不到 pipeline 进程 cmdline
    # (返回 None)，导致上面的 pl5_daily+schedule 匹配静默失败、误判"无周期在跑"，进而 L3 在
    # 周期在跑时误写生产态(signal_gate_state.json)。直接以 workflow_state.workflow_status 为准。
    if running is None:
        try:
            _wf = _load(LOGS / "workflow_state.json")
            if _wf.get("workflow_status") == "running":
                running = (0, "未知(由 workflow_state 推断)")
                overlap += 1
        except Exception as _e:
            _logger.warning(f"[L?] 读取 workflow_state.json 失败，running 状态无法推断(按未知处理): {_e}")
    return running, overlap, guard, keepalive, others


def current_cycle_start(now):
    """23:01 锚点窗口起点"""
    if now.hour < 23:
        base = now.date() - timedelta(days=1)
    else:
        base = now.date()
    return datetime(base.year, base.month, base.day, 23, 1, 0)


# ----------------------------------------------------------------------------
# L1 优化效果落盘核验
# ----------------------------------------------------------------------------
def chain_l1_optimization(cycle_running):
    sch = _load(LOGS / "scheduler_v8_status.json")
    if "_error" in sch:
        row("L1", "1a", "scheduler 状态可读", FAIL, f"不可读: {sch['_error']}")
    else:
        lrs = sch.get("last_run_success")
        row("L1", "1a", "scheduler.last_run_success", PASS if lrs is True else FAIL,
            f"last_run_success={lrs}")
        lft = sch.get("last_failed_tasks") or []
        row("L1", "1b", "scheduler.last_failed_tasks 空", PASS if not lft else FAIL,
            f"last_failed_tasks={lft}")
        lsr = sch.get("last_successful_run")
        if lsr:
            try:
                lsr_t = datetime.fromtimestamp(_parse_ts(lsr))
                cstart = current_cycle_start(datetime.now())
                ok = lsr_t >= cstart
                row("L1", "1g", "窗口内有成功周期", PEND if (not ok and cycle_running) else (PASS if ok else FAIL),
                    f"last_successful_run={lsr} >= 窗口起点{cstart:%Y-%m-%d %H:%M}? {ok} "
                    + ("(周期在跑→待完成)" if (not ok and cycle_running) else ""))
            except Exception as e:
                row("L1", "1g", "窗口内有成功周期", WARN, f"时间解析失败: {e}")

    # workflow_state FAIL 扫描
    wf = _load(LOGS / "workflow_state.json")
    if "_error" in wf:
        row("L1", "1c", "workflow_state 无 FAIL", FAIL, f"不可读: {wf['_error']}")
    else:
        cnt = {"completed": 0, "in_progress": 0, "pending": 0, "fail": 0}
        fails = []

        def walk(o, key=None):
            if isinstance(o, dict):
                st = o.get("status") or o.get("state")
                if st:
                    if st in cnt:
                        cnt[st] += 1
                    if str(st).upper() in ("FAIL", "ERROR", "FAILED"):
                        cnt["fail"] += 1
                        # 优先用节点自身 task/name，其次用父级 dict 的键（如 tasks.training -> "training"），
                        # 避免误报为 '?'
                        fails.append(o.get("task") or o.get("name") or key or "?")
                for k, v in o.items():
                    walk(v, k)
            elif isinstance(o, list):
                for v in o:
                    walk(v, key)

        walk(wf)
        row("L1", "1c", "workflow_state 无 FAIL 任务", PASS if cnt["fail"] == 0 else FAIL,
            f"分布={ {k:v for k,v in cnt.items()} } 失败任务={fails}")

    # latest.json 坍缩破除
    lv = _load(LATEST_JSON)
    if "_error" in lv:
        row("L1", "1d", "latest.json 全位置前缀(坍缩破除)", FAIL, f"不可读: {lv['_error']}")
    else:
        fc = lv.get("feature_count")
        cols = lv.get("feature_cols", [])
        has_all = all(any(c.startswith(p) for c in cols) for p in ["wan", "qian", "bai", "shi", "ge"])
        row("L1", "1d", "latest.json 全位置前缀(坍缩破除)", PASS if (fc and fc > 31 and has_all) else FAIL,
            f"feature_count={fc}, 含 wan/qian/bai/shi/ge 全前缀={has_all}")

    # prod log 三错误 + 回退均匀分布硬失败
    logs = sorted(LOGS.glob("daily_cycle_run_PROD_*.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        row("L1", "1e", "prod log 三错误=0", WARN, "未找到 PROD 日志")
        row("L1", "1f", "回退均匀分布硬失败检测", WARN, "未找到 PROD 日志")
        return
    logp = logs[-1]
    lines = _load_lines(logp)
    txt = "\n".join(lines)
    c_joblib = txt.count("joblib.Parallel执行失败")
    c_os = txt.count("name 'os' is not defined")
    c_fallback = len(re.findall(r"回退到均匀分布", txt))
    c_miss = len(re.findall(r"缺失特征过多", txt))
    row("L1", "1e", "prod log 三错误=0", PASS if (c_joblib == 0 and c_os == 0) else FAIL,
        f"文件={logp.name} | joblib执行失败={c_joblib}, os未定义={c_os}")
    # 1f: 回退均匀分布 / 缺失特征过多 => 契约断裂/预测变废 => 硬失败
    if c_fallback > 0 or c_miss > 0:
        row("L1", "1f", "回退均匀分布硬失败检测", FAIL,
            f"检测到 回退均匀分布×{c_fallback}, 缺失特征过多×{c_miss} → 预测可能变废(契约断裂)")
    else:
        row("L1", "1f", "回退均匀分布硬失败检测", PASS, "未检出回退均匀分布/缺失特征过多")

    # Top-3 准确率 误标同一 score（仅当同一 score 连续出现>=3次才告警，避免偶发重合误报）
    top3 = re.findall(r"Top-3准确率[^\n]*?([\d.]+)", txt)
    if top3:
        consecutive = maxrun = 1
        for i in range(1, len(top3)):
            if top3[i] == top3[i - 1]:
                consecutive += 1
                maxrun = max(maxrun, consecutive)
            else:
                consecutive = 1
        if maxrun >= 3:
            row("L1", "1e2", "Top-3准确率 误标同一score", WARN,
                f"出现 {len(top3)} 次; 同一score连续重复{maxrun}次(疑似误标)")
        else:
            row("L1", "1e2", "Top-3准确率 误标同一score", INFO,
                f"出现 {len(top3)} 次; 无连续重复同值(正常)")
    # AdaptiveLR 状态保存失败（并发写噪声）
    c_lr = txt.count("状态保存失败")
    if c_lr:
        row("L1", "1e3", "AdaptiveLR 状态保存失败(并发写)", WARN,
            f"出现 {c_lr} 次(已忽略但提示并发/残留 .tmp 风险)")


def _parse_ts(s):
    if isinstance(s, (int, float)):
        return s
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).timestamp()
        except Exception:
            _logger.warning(
                '[silent-except] scripts/run_history_persistence_check.py:L304 in _parse_ts: '
                'Exception 异常被静默吞掉，已留痕',
                exc_info=True,
            )
            continue
    return 0


# ----------------------------------------------------------------------------
# L2 特征实验落盘
# ----------------------------------------------------------------------------
def chain_l2_feature_experiment(gate_pass):
    verdicts = sorted(RESULTS.glob("feature_experiment_verdict_*.json"))
    if gate_pass:
        try:
            before = set(RESULTS.glob("feature_experiment_verdict_*.json"))
            rc = subprocess.run([PY, str(ROOT / "scripts" / "validate_feature_experiments.py")],
                                cwd=str(ROOT), capture_output=True, text=True, timeout=900).returncode
            after = set(RESULTS.glob("feature_experiment_verdict_*.json"))
            new = after - before
            v = next(iter(new), None) or (verdicts[-1] if verdicts else None)
            row("L2", "2a", "特征实验重型校验生成裁定", PASS if rc == 0 and v else FAIL,
                f"rc={rc}, 新裁定={Path(v).name if v else None}")
            verdicts = sorted(RESULTS.glob("feature_experiment_verdict_*.json"))
        except Exception as e:
            row("L2", "2a", "特征实验重型校验生成裁定", WARN, f"执行异常(降级): {e}")
    else:
        row("L2", "2a", "特征实验重型校验生成裁定", SKIP, "内存门控拦截，跳过重型校验(仅核验既有裁定)")

    if not verdicts:
        row("L2", "2b", "裁定落盘健全", FAIL, "无任何 feature_experiment_verdict_*.json")
        row("L2", "2c", "裁定与 config 一致", WARN, "无裁定可比对")
        return
    v = _load(verdicts[-1])
    if "_error" in v:
        row("L2", "2b", "裁定落盘健全", FAIL, f"最新裁定不可解析: {v['_error']}")
        return
    row("L2", "2b", "裁定落盘健全", PASS,
        f"{Path(verdicts[-1]).name} 可解析, size={verdicts[-1].stat().st_size}B")

    # 与 config 一致性（裁定结论在顶层 verdict 字典）
    cfg = _load(CONFIG)
    fe = (cfg.get("feature_experiments") or {}) if "_error" not in cfg else {}
    cyc = fe.get("cyclic_enabled")
    dec = fe.get("decorrelate_enabled")
    verdict = v.get("verdict") or {}
    cyc_v = verdict.get("cyclic")
    dec_v = verdict.get("decorrelate")
    ok_cyc = (cyc is None) or (bool(cyc_v) == bool(cyc))
    ok_dec = (dec is None) or (bool(dec_v) == bool(dec))
    row("L2", "2c", "裁定与 config 开关一致", PASS if (ok_cyc and ok_dec) else FAIL,
        f"config(cyclic={cyc},decorrelate={dec}) vs 裁定(cyclic={cyc_v},decorrelate={dec_v})")

    # 历史裁定跳变（区分回归式 pass->fail 与 改善式 fail->pass）
    if len(verdicts) >= 2:
        old = _load(verdicts[0])
        if "_error" not in old:
            ov = old.get("verdict") or {}
            nv = v.get("verdict") or {}
            flips = [(k, ov.get(k), nv.get(k)) for k in ("cyclic", "decorrelate", "both") if ov.get(k) != nv.get(k)]
            if not flips:
                row("L2", "2d", "裁定历史跳变检测", PASS, f"与最早裁定一致({nv})")
            else:
                regress = [(k, a, b) for k, a, b in flips if a is True and b is False]
                if regress:
                    row("L2", "2d", "裁定历史跳变检测", FAIL,
                        f"回归式跳变(已通过→未通过): {regress}")
                else:
                    row("L2", "2d", "裁定历史跳变检测", INFO,
                        f"改善式跳变(未通过→通过, 通常=门控修复预期): {flips}")
        else:
            row("L2", "2d", "裁定历史跳变检测", INFO, "最早裁定不可解析，跳过")


# ----------------------------------------------------------------------------
# L3 信号门控落盘
# ----------------------------------------------------------------------------
def chain_l3_signal_gate(cycle_running, gate_pass):
    st = _load(SIGNAL_STATE)
    if "_error" in st:
        row("L3", "3a", "signal_gate_state.json 健全", FAIL, f"不可读: {st['_error']}")
    else:
        keys = list(st.keys())
        need = ["verdict", "fdr_edge", "perm_passed", "best_threshold", "coverage"]
        missing = [k for k in need if k not in st]
        mt = _mtime(SIGNAL_STATE)
        row("L3", "3a", "signal_gate_state.json 健全", PASS if not missing else FAIL,
            f"keys={keys[:8]} 缺字段={missing} mtime={_hr(mt)}")
    # ledger
    if SIGNAL_LEDGER.exists():
        lines = [ln for ln in _load_lines(SIGNAL_LEDGER) if ln.strip()]
        ok = True
        last_keys = []
        if lines:
            try:
                last = json.loads(lines[-1])
                last_keys = list(last.keys())[:6]
            except Exception:
                ok = False
        mt = _mtime(SIGNAL_LEDGER)
        row("L3", "3b", "signal_gate_ledger.jsonl 健全", PASS if (ok and lines) else FAIL,
            f"行数={len(lines)} mtime={_hr(mt)} 末行keys={last_keys}")
    else:
        row("L3", "3b", "signal_gate_ledger.jsonl 健全", FAIL, "文件不存在")

    # 刷新纪律
    if cycle_running:
        row("L3", "3c", "信号门控刷新(sweep)", PEND,
            "周期在跑→defer 刷新写入(纪律:严禁写生产态), 仅做只读核验")
    elif gate_pass:
        try:
            rc = subprocess.run([PY, str(ROOT / "scripts" / "run_signal_gate_sweep.py")],
                                cwd=str(ROOT), capture_output=True, text=True, timeout=300).returncode
            row("L3", "3c", "信号门控刷新(sweep)", PASS if rc == 0 else WARN, f"rc={rc}")
        except Exception as e:
            row("L3", "3c", "信号门控刷新(sweep)", WARN, f"执行异常: {e}")
    else:
        row("L3", "3c", "信号门控刷新(sweep)", SKIP, "内存门控拦截，跳过刷新")


# ----------------------------------------------------------------------------
# L4 落盘总检 + 契约一致性
# ----------------------------------------------------------------------------
def chain_l4_persistence_and_contract():
    # 4a latest
    lv = _load(LATEST_JSON)
    if "_error" in lv:
        row("L4", "4a", "latest.json 健全", FAIL, f"不可读: {lv['_error']}")
    else:
        row("L4", "4a", "latest.json 健全",
            PASS if (lv.get("feature_count") and lv.get("feature_cols")) else FAIL,
            f"feature_count={lv.get('feature_count')}, cols={len(lv.get('feature_cols', []))}")

    # 4b verdict
    verdicts = sorted(RESULTS.glob("feature_experiment_verdict_*.json"))
    if verdicts and "_error" not in _load(verdicts[-1]):
        row("L4", "4b", "feature verdict 健全", PASS, f"{Path(verdicts[-1]).name}")
    else:
        row("L4", "4b", "feature verdict 健全", FAIL, "缺或不可解析")

    # 4c/d signal
    for label, p in [("4c", SIGNAL_STATE), ("4d", SIGNAL_LEDGER)]:
        if p.exists() and p.stat().st_size > 0:
            row("L4", label, f"{p.name} 存在/非空", PASS, f"size={p.stat().st_size}B mtime={_hr(_mtime(p))}")
        else:
            row("L4", label, f"{p.name} 存在/非空", FAIL, "缺失或空")

    # 4e key pkls
    for m, p in [("hmm_models", SRC_MODELS / "hmm_models.pkl"),
                 ("copula_model", SRC_MODELS / "copula_model.pkl"),
                 ("bsts_models", SRC_MODELS / "bsts_models.pkl")]:
        if not p.exists():
            row("L4", "4e", f"{m}.pkl 健全", FAIL, "文件不存在")
        else:
            ok, err = _pkl_loadable(p)
            row("L4", "4e", f"{m}.pkl 可加载", PASS if ok else FAIL,
                f"size={p.stat().st_size}B mtime={_hr(_mtime(p))} {'可加载' if ok else err}")
    # 主 predictor 仅校验非空(29MB, 内存紧张不加载)
    if PREDICTOR_PKL.exists() and PREDICTOR_PKL.stat().st_size > 1_000_000:
        row("L4", "4e", "pl5_predictor_trained.pkl 非空", PASS,
            f"size={PREDICTOR_PKL.stat().st_size/1e6:.0f}MB mtime={_hr(_mtime(PREDICTOR_PKL))}")
    else:
        row("L4", "4e", "pl5_predictor_trained.pkl 非空", FAIL,
            f"size={PREDICTOR_PKL.stat().st_size if PREDICTOR_PKL.exists() else '缺失'}")

    # 4f 契约一致性（接入 check_feature_contract）
    try:
        import check_feature_contract as cfc
        fails, infos = cfc.check(verbose=False)
        if fails:
            for f in fails:
                row("L4", "4f", "特征契约一致性(check_feature_contract)", FAIL, f)
        else:
            row("L4", "4f", "特征契约一致性(check_feature_contract)", PASS,
                "; ".join(infos) if infos else "OK")
    except Exception as e:
        row("L4", "4f", "特征契约一致性(check_feature_contract)", WARN,
            f"模块不可用(降级): {e}")


# ----------------------------------------------------------------------------
# L5 数据链路
# ----------------------------------------------------------------------------
def chain_l5_data():
    raw = ROOT / "data" / "raw" / "pl5_history.txt"
    if raw.exists() and raw.stat().st_size > 0:
        mt = _mtime(raw)
        age = (datetime.now() - mt).total_seconds() / 3600
        # 末行期号
        last = ""
        try:
            with open(raw, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        last = line
        except Exception as _e:
            _logger.warning(f"读取原始数据末行失败({raw})，末期号判定可能失真: {_e}")
        m = re.search(r"(\d{7,})", last)
        period = m.group(1) if m else "?"
        row("L5", "5a", "原始数据 pl5_history.txt 新鲜", PASS if age < 48 else WARN,
            f"size={raw.stat().st_size}B mtime={_hr(mt)} 年龄={age:.0f}h 末行期号~{period}")
    else:
        row("L5", "5a", "原始数据 pl5_history.txt 新鲜", FAIL, "缺失或空")

    proc = ROOT / "data" / "processed" / "pl5_processed.csv"
    if proc.exists() and proc.stat().st_size > 0:
        mt = _mtime(proc)
        age = (datetime.now() - mt).total_seconds() / 3600
        row("L5", "5b", "处理数据 pl5_processed.csv 新鲜", PASS if age < 48 else WARN,
            f"size={proc.stat().st_size}B mtime={_hr(mt)} 年龄={age:.0f}h")
    else:
        row("L5", "5b", "处理数据 pl5_processed.csv 新鲜", WARN, "缺失或空")


# ----------------------------------------------------------------------------
# L6 配置一致性
# ----------------------------------------------------------------------------
def chain_l6_config():
    cfg = _load(CONFIG)
    if "_error" in cfg:
        row("L6", "6a", "config 可读", FAIL, f"不可读: {cfg['_error']}")
        return
    fe = cfg.get("feature_experiments") or {}
    lv_file = fe.get("last_verdict_file")
    if lv_file:
        p = ROOT / lv_file
        row("L6", "6b", "last_verdict_file 指向存在", PASS if p.exists() else WARN,
            f"{lv_file} 存在={p.exists()} (陈旧? 见 L2)")
    else:
        row("L6", "6b", "last_verdict_file 指向存在", INFO, "未配置该字段")

    # 契约锁被尊重
    lock = _load(FV_DIR / "CONTRACT_LOCK.json")
    if lock.get("locked"):
        lv = _load(LATEST_JSON)
        lc = (lock.get("feature_config") or {})
        lt = (lv.get("feature_config") or {}) if "_error" not in lv else {}
        same = (lc.get("select_top") == lt.get("select_top")
                and lc.get("feature_selection_method") == lt.get("feature_selection_method"))
        row("L6", "6c", "契约锁被尊重(latest==锁)", PASS if same else FAIL,
            f"锁(select_top={lc.get('select_top')},method={lc.get('feature_selection_method')}) "
            f"vs latest(select_top={lt.get('select_top')},method={lt.get('feature_selection_method')})")
    else:
        row("L6", "6c", "契约锁被尊重(latest==锁)", INFO, "未启用契约锁")


# ----------------------------------------------------------------------------
# L7 进程纪律
# ----------------------------------------------------------------------------
def chain_l7_process(cycle_info):
    running, overlap, guard, keepalive, others = cycle_info
    if running:
        _pid_disp = (running[0] if running[0] else "未知")
        row("L7", "7a", "日周期进程唯一(无重叠)", PASS if overlap == 1 else FAIL,
            f"运行 PID={_pid_disp} 始于{running[1]} 重叠计数={overlap}")
    else:
        row("L7", "7a", "日周期进程唯一(无重叠)", INFO, "当前无日周期在跑(空闲窗口)")
    row("L7", "7b", "guard/keepalive 存活", PASS if (guard and keepalive) else WARN,
        f"guard={guard}, keepalive={keepalive}")
    # sentinel 计划任务
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-ScheduledTask -TaskName 'WB_DataCycleSentinel' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty State"],
            capture_output=True, text=True, timeout=30)
        st = (r.stdout or "").strip()
        if st:
            row("L7", "7c", "sentinel 计划任务(WB_DataCycleSentinel)", PASS, f"State={st}")
        else:
            row("L7", "7c", "sentinel 计划任务(WB_DataCycleSentinel)", WARN, "未找到计划任务(或权限受限)")
    except Exception as e:
        row("L7", "7c", "sentinel 计划任务(WB_DataCycleSentinel)", WARN, f"查询失败(降级): {e}")


# ----------------------------------------------------------------------------
# L8 报告链路
# ----------------------------------------------------------------------------
def chain_l8_report(cycle_running):
    reps = sorted(RESULTS.glob("*prediction*.json")) + sorted(RESULTS.glob("*report*.md"))
    recent = [p for p in reps if (datetime.now() - _mtime(p)).total_seconds() < 72 * 3600] if reps else []
    if recent:
        row("L8", "8a", "预测/报告产物存在(近3天)", PASS,
            f"示例: {Path(recent[-1]).name} ({_hr(_mtime(recent[-1]))})")
    else:
        row("L8", "8a", "预测/报告产物存在(近3天)", PEND if cycle_running else WARN,
            "近3天无预测报告产物" + ("(周期在跑→待完成)" if cycle_running else ""))


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------
def main():
    now = datetime.now()
    date_tag = now.strftime("%Y%m%d")
    gate_pass = chain_l0_memory_gate()
    cycle_info = detect_cycle()
    running = cycle_info[0]
    cycle_running = running is not None
    _pid_disp = (running[0] if running and running[0] else "未知")
    row("META", "-", "周期运行状态", PEND if cycle_running else INFO,
        f"日周期{'在跑 PID=' + str(_pid_disp) if running else '空闲'}")

    chain_l1_optimization(cycle_running)
    chain_l2_feature_experiment(gate_pass)
    chain_l3_signal_gate(cycle_running, gate_pass)
    chain_l4_persistence_and_contract()
    chain_l5_data()
    chain_l6_config()
    chain_l7_process(cycle_info)
    chain_l8_report(cycle_running)

    # 汇总
    fails = [r for r in ROWS if r[3] == FAIL]
    warns = [r for r in ROWS if r[3] == WARN]
    overall = "通过" if not fails else "存在FAIL"
    conclusion = f"整体：{'✅ ' if not fails else '❌ '}{overall}（轻量链路全检；重型步骤按门控/周期纪律 defer）"

    # 渲染 markdown
    lines = []
    lines.append(f"# PL5 历史优化落盘检验（全链路强化巡检）— {now:%Y-%m-%d}\n")
    lines.append("> 合并巡检：优化效果 + 特征实验 + 信号门控 + 落盘总检 + 数据/配置/进程/报告链路。全程只读。\n")
    lines.append("## 元信息")
    lines.append(f"- 执行时间：{now:%Y-%m-%d %H:%M} (GMT+8)")
    lines.append(f"- 内存门控（已用>85%拦截）：{'放行' if gate_pass else '拦截(重型步骤跳过)'}")
    lines.append(f"- 周期状态：{'在跑' if cycle_running else '空闲'}{(' PID=' + str(running[0])) if running else ''}")
    lines.append("")
    lines.append("## 总览（✅ / ❌ / ⚠️ / ⏸ / ⛔ / ℹ️）")
    lines.append("| 链路 | 子项 | 结论 | 证据 |")
    lines.append("|---|---|---|---|")
    for chain, sub, desc, status, ev in ROWS:
        lines.append(f"| {chain} | {sub} {desc} | {status} | {ev} |")
    lines.append("")
    lines.append("## 结论")
    lines.append(conclusion)
    if fails:
        lines.append("\n### ❌ FAIL 项（需排查）")
        for chain, sub, desc, status, ev in fails:
            lines.append(f"- [{chain}/{sub}] {desc}: {ev}")
    if warns:
        lines.append("\n### ⚠️ 告警项（跟进）")
        for chain, sub, desc, status, ev in warns:
            lines.append(f"- [{chain}/{sub}] {desc}: {ev}")
    lines.append("\n## 纪律遵守")
    lines.append("- 进程操作精确匹配 F:\\PL5 命令行，未裸 taskkill python.exe、未 kill 任何进程。")
    lines.append("- 全程只读：L2 重型校验仅写 dated 报告；L3 sweep 在周期在跑时 defer，不写生产态。")

    report_path = RESULTS / f"history_optimization_persistence_check_{date_tag}.md"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # 追加历史摘要（一行）
    one_line = (f"{now:%Y-%m-%d} | {overall} | "
                f"FAIL={len(fails)}项[{', '.join(r[1] for r in fails) or '无'}]; "
                f"WARN={len(warns)}项[{', '.join(r[1] for r in warns) or '无'}]; "
                f"门控={'放行' if gate_pass else '拦截'}; 周期={'在跑' if cycle_running else '空闲'}\n")
    try:
        with open(HISTORY_FILE, "a", encoding="utf-8") as f:
            f.write(one_line)
    except Exception as _e:
        _logger.warning(f"体检历史写入失败({HISTORY_FILE})，本次结论无法留档追溯: {_e}")

    print(f"报告已生成: {report_path}")
    print(conclusion)
    print(f"FAIL={len(fails)} WARN={len(warns)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
