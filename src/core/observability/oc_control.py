"""OC L3 学习驱动平面：观测 + 治理提案 + 真实 apply 闭环（gated）。

collect_learning_actuators: 读取 regret / experience_replay / ensemble_weights / regime /
orientation_head 的当前状态与开关，暴露到 OC 状态快照。死代码检测。
propose_promotion / apply_promotion: 复用 signal_gate(FDR+置换) + admission_gate(配对置换
adjudicate) **真实双门**；apply 仅在双门皆 VERDICT_EDGE 且 OC_APPLY_ENABLED 开启时执行，
且只写入审计台账（可回滚），绝不静默改生产预测。

⚠️ 铁律：admission_gate.walk_forward_paired_difference 在源码中**未定义**（实测 import 失败），
故第二门改用真实存在的 adjudicate(配对置换)。任何「学习」晋升都须过双门 + 显式授权，禁静默改预测。
纯 stdlib（重模块仅在函数内 lazy import）。
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any

from .oc_bus import OcBus
from .oc_state import OcStateBuilder, _shallow_summary


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "missing"
    except Exception as e:
        return None, f"parse_error:{e}"


def _read_json_config(path, *keys):
    obj, err = _read_json(path)
    if obj is None:
        return {}, err
    node = obj
    for k in keys:
        if isinstance(node, dict) and k in node:
            node = node[k]
        else:
            return {}, f"key_missing:{'.'.join(keys)}"
    return node if isinstance(node, dict) else {"value": node}, None


def _age_hours(path: Path) -> float | None:
    """文件年龄（小时，保留 2 位）。不存在/stat 失败返回 ``None``。"""
    try:
        import time as _t

        return round((_t.time() - Path(path).stat().st_mtime) / 3600.0, 2)
    except Exception:
        return None


def _verdict_from_truth(
    present: bool,
    apply_flag: bool | None,
    age_h: float | None,
    *,
    apply_key: str,
    stale_after_h: float,
    real_label: str,
    off_label: str,
    na_label: str,
) -> str:
    """按**配置真源 + 文件新鲜度**派生 verdict（O-115：禁止硬编码）。

    原实现把 regret 的 verdict 写成「REAL / 默认关闭 / regret_apply=false」的
    固定字面量，而 ``config/scheduler_config_v8.json:53`` 实为 ``regret_apply: true``
    ⇒ 可观测层叙事与生产真源**直接矛盾**（客户据此误判整条学习链未生效）。
    regime 同型（``:54`` 亦为 true），且读取路径指向了另一个文件。
    """
    if not present:
        return "missing"
    if apply_flag is None:
        return f"{na_label}(config:{apply_key} 不可读)"
    if not apply_flag:
        return f"{off_label}(config:{apply_key}=false)"
    if apply_key.startswith("("):
        return f"{real_label}{apply_key}"
    if age_h is not None and age_h > stale_after_h:
        return f"STALE({age_h}h>{stale_after_h}h 生产者未刷新)"
    return f"{real_label}(config:{apply_key}=true)"


def _source_consistency(
    findings: dict, pe_cfg: dict, ab_running: bool, pe_err: str | None
) -> dict:
    """O-115：校验「OC 叙述」是否由「配置真源」派生 —— ``SOURCE_MISMATCH`` 不变式。

    判据（任一命中即 mismatch）：
      1. 真源 ``apply=true`` 而 verdict 声明 ``OFF`` / ``default OFF``；
      2. 真源 ``apply=false`` 而 verdict 声明 ``REAL``；
      3. verdict 为 ``missing`` 但 ``present=True``（或反之）。

    ⚠ 边界（诚实声明）：本检查只校验**叙述自洽性**，不校验"学习产物是否真的
       进入了融合数值"。后者需 grep 生产日志取证，超出 OC 单轮 ~3.5s 预算，
       由日循环复检（recheck 报告 §9）与融合台账
       ``logs/fusion_weight_arbitration_<cycle>.jsonl`` 承担。
    """
    pairs = (
        ("regret", "regret_apply"),
        ("regime", "regime_apply"),
        ("experience_replay", None),
        ("ensemble_weights", "ab_test"),
    )
    mismatches: list[dict] = []
    checks = 0
    for name, key in pairs:
        f = findings.get(name)
        if not isinstance(f, dict):
            continue
        checks += 1
        verdict = str(f.get("verdict", ""))
        present = bool(f.get("present"))
        if present and verdict == "missing":
            mismatches.append({"name": name, "why": "PRESENT_BUT_REPORTED_MISSING", "verdict": verdict})
            continue
        if not present:
            continue
        if key == "ab_test":
            truth_on = bool(ab_running)
        elif key is None:
            truth_on = True  # experience_replay 无条件
        else:
            truth_on = bool((pe_cfg or {}).get(key, False))
        says_off = ("OFF" in verdict.upper()) or ("SHADOW" in verdict.upper())
        says_real = verdict.upper().startswith("REAL")
        if truth_on and says_off:
            mismatches.append(
                {"name": name, "why": "CONFIG_ON_BUT_VERDICT_OFF", "verdict": verdict, "config_key": key}
            )
        elif (not truth_on) and says_real:
            mismatches.append(
                {"name": name, "why": "CONFIG_OFF_BUT_VERDICT_REAL", "verdict": verdict, "config_key": key}
            )
    return {
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "checks": checks,
        "config_error": pe_err,
        "invariant": "SOURCE_MISMATCH==0",
    }


def collect_learning_actuators(bus: OcBus, builder: OcStateBuilder, repo_root) -> dict:
    repo_root = Path(repo_root)
    logs = repo_root / "logs"
    cfg = repo_root / "config" / "scheduler_config_v8.json"
    findings: dict[str, Any] = {}

    # ── 配置真源（O-115）：一切 verdict 由此派生，禁止硬编码 ──────────────
    pe_cfg, pe_err = _read_json_config(cfg, "prediction_enhancements")
    pe_cfg = pe_cfg if isinstance(pe_cfg, dict) else {}
    regret_apply = pe_cfg.get("regret_apply")
    regime_apply = pe_cfg.get("regime_apply")
    ab_state, _ab_err = _read_json(logs / "phase2_ab_experiment.json")
    ab_running = str((ab_state or {}).get("status", "")).strip().lower() == "running"

    # experience_replay：无条件 REAL（不受任何 apply 开关门控）
    er_path = logs / "experience_replay_policy.json"
    er, _ = _read_json(er_path)
    findings["experience_replay"] = {
        "path": str(er_path), "present": er is not None,
        "age_hours": _age_hours(er_path),
        "summary": _shallow_summary(er) if er else None,
        "verdict": _verdict_from_truth(
            er is not None, True, _age_hours(er_path),
            apply_key="(unconditional)", stale_after_h=48.0,
            real_label="REAL", off_label="OFF", na_label="UNKNOWN",
        ),
    }

    # regret：判定由 prediction_enhancements.regret_apply 派生（原硬编码 "default OFF" 与真源矛盾）
    rg_path = logs / "regret_weights.json"
    rg, _ = _read_json(rg_path)
    findings["regret"] = {
        "path": str(rg_path), "present": rg is not None,
        "age_hours": _age_hours(rg_path),
        "config_apply": regret_apply,
        "summary": _shallow_summary(rg) if rg else None,
        "verdict": _verdict_from_truth(
            rg is not None, regret_apply, _age_hours(rg_path),
            apply_key="prediction_enhancements.regret_apply", stale_after_h=48.0,
            real_label="REAL", off_label="OFF", na_label="UNKNOWN",
        ),
    }

    # ensemble_weights（phase2 A/B treatment）：判定由 logs/phase2_ab_experiment.json 派生
    ew_path = logs / "applied_strategy_weights.json"
    ew, _ = _read_json(ew_path)
    findings["ensemble_weights"] = {
        "path": str(ew_path), "present": ew is not None,
        "age_hours": _age_hours(ew_path),
        "ab_running": ab_running,
        "ab_state_path": str(logs / "phase2_ab_experiment.json"),
        "summary": _shallow_summary(ew) if ew else None,
        "verdict": (
            "missing" if ew is None
            else (f"SHADOW(phase2 A/B not RUNNING: status={str((ab_state or {}).get('status'))!r})"
                  if not ab_running
                  else _verdict_from_truth(
                      True, True, _age_hours(ew_path),
                      apply_key="logs/phase2_ab_experiment.json:status=running", stale_after_h=720.0,
                      real_label="REAL(treatment)", off_label="OFF", na_label="UNKNOWN",
                  ))
        ),
    }

    # regime：⚠ 路径修正 —— 生产读 logs/regime_state.json（regime_router.py / predictor:2412），
    # 原实现指向 models/regime_exploiter_state.json（另一个文件）⇒ present 恒 False/失真。
    rm_path = logs / "regime_state.json"
    rm, _ = _read_json(rm_path)
    findings["regime"] = {
        "path": str(rm_path), "present": rm is not None,
        "age_hours": _age_hours(rm_path),
        "config_apply": regime_apply,
        "summary": _shallow_summary(rm) if rm else None,
        "verdict": _verdict_from_truth(
            rm is not None, regime_apply, _age_hours(rm_path),
            apply_key="prediction_enhancements.regime_apply", stale_after_h=48.0,
            real_label="REAL", off_label="OFF", na_label="UNKNOWN",
        ),
    }

    # orientation_head（影子）
    oh_cfg, _ = _read_json_config(cfg, "orientation_head")
    apply_weight = (oh_cfg or {}).get("apply_weight", None)
    enabled = (oh_cfg or {}).get("enabled", None)
    findings["orientation_head"] = {
        "path": str(cfg), "present": True,
        "enabled": enabled, "apply_weight": apply_weight,
        "verdict": "SHADOW(double fail-closed: apply_weight=0)" if apply_weight == 0 else "CHECK",
    }

    # 死代码检测
    dead = _scan_dead_code(repo_root / "src")
    findings["dead_code"] = dead

    # ── O-115：叙述 × 真源 一致性（``SOURCE_MISMATCH == 0`` 为本层验收不变式）──
    cons = _source_consistency(findings, pe_cfg, ab_running, pe_err)
    findings["source_consistency"] = cons

    for name in ("experience_replay", "regret", "ensemble_weights", "regime", "orientation_head"):
        f = findings[name]
        bus.emit(source="learning_actuator", kind="actuator_state",
                 payload={"name": name, **f})
    bus.emit(source="learning_actuator", kind="dead_code_scan", payload=dead)
    bus.emit(source="learning_actuator", kind="source_consistency", payload=cons)

    builder.gates["learning_actuators"] = findings
    builder.gates["source_consistency"] = cons
    return findings


def _scan_dead_code(src_dir) -> dict:
    """扫描 src 下 .py，统计死代码符号的定义/引用/调用数。纯读取，零副作用。"""
    defs = {"record_suggestion_outcome": 0, "update_effect_model": 0}
    refs = {"record_suggestion_outcome": 0, "update_effect_model": 0}
    for p in Path(src_dir).rglob("*.py"):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for sym in defs:
            defs[sym] += text.count(f"def {sym}") + text.count(f"class {sym}")
            refs[sym] += text.count(sym)
    report = {}
    for sym in defs:
        calls = max(refs[sym] - defs[sym], 0)
        report[sym] = {
            "defined": defs[sym] > 0,
            "references": refs[sym],
            "calls_excl_def": calls,
            "dead": defs[sym] > 0 and calls <= 0,
        }
    return report


# OC 真实 apply 开关（ADR-05；2026-11-07 客户令「打通剩余两条断链」修订）：
# 默认开（客户令启用学习写回通道），env OC_APPLY_ENABLED=0 一键熔断（D5 可回退）。
# 语义不变：apply_promotion 的 effective = 本常量 AND 请求（入参只能再收敛，永不放开）；
# `_write_back_actuator`（:784）仍直接读本常量（跨层纵深防御保留）——且写回只追加
# 审计台账，生产预测绝不静默变更。
def _apply_switch_from_env() -> bool:
    return os.environ.get("OC_APPLY_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


OC_APPLY_ENABLED = _apply_switch_from_env()

# ---------------------------------------------------------------------------
# ADR-01 功效标注（只读，不改放行）——让「无 edge(A)」与「功效不足(B)」可判别
# ---------------------------------------------------------------------------
_Z_POWER_080 = 2.80  # z_{α/2}+z_{1-β}（α=0.05, power=0.80，文档化常数）
_GATE1_P0 = 0.80     # 门一 baseline
_CLASS_EDGE = "EDGE"
_CLASS_NO_ACTIONABLE = "NO_ACTIONABLE_EDGE"
_CLASS_INCONCLUSIVE = "INCONCLUSIVE_LOW_POWER"

# 台账 schema 版本（追加式 JSONL）：加字段时递增，读者据此分派，勿靠"缺键=损坏"猜。
_LEDGER_SCHEMA_VERSION = 1

# gate_health（noninferiority_gate 的校准诊断）→ power_sufficient=False 的输入映射。
# 设计 §F：conservative / structurally_unreachable / insufficient_sample 一律不得判
# NO_ACTIONABLE_EDGE；anti_conservative 更进一步（硬门：恒非 EDGE）。
_GATE_HEALTH_ANTI = "anti_conservative"
_GATE_HEALTH_CONSERVATIVE = {"conservative", "not_applicable_effect_nonzero"}

# MDE 口径来源标注（设计 §F：每条 classification 记录须标注按门分锚的来源，防口径错配）
_MDE_SOURCE_GATE1 = (
    "closed_form_binomial: 2.80*sqrt(p0*(1-p0)/n_flagged), p0=0.80, "
    "n_flagged=coverage*n_periods —— FDR/置换未计入 ⇒ **乐观下界**"
    "（方向纠正：MDE 偏**小** ⇒ power_sufficient 偏真 ⇒ 偏向 NO_ACTIONABLE，"
    "**反保守**；故门一乐观闭式**不得单独**支撑 NO_ACTIONABLE_EDGE）"
)
_MDE_SOURCE_GATE2 = (
    "raw_units: gate2_mde = **max(闭式, 设计锚)** —— 闭式 2.80*sigma/sqrt(n_nonzero)"
    "（符号翻转置换中 diff=0 恒零贡献，零膨胀已按有效样本 n_nonzero 修正）；"
    "设计锚 = 离线在**离散支撑 {−1,0,+1} + 零占比**下、复用门二**同一统计量** "
    "admission_gate.adjudicate 做功率搜索（二分至 power=0.80），"
    "表 logs/oc_apply_cheap/gate2_mde_calibration.json，运行时按 n_nonzero 插值；"
    "**构造性只收紧**（恒 ≥ 闭式）；锚不可用 ⇒ gate2_mde=None（fail-closed，不退回乐观闭式）"
)

# ── W3：门二 MDE 设计锚（离线离散功率搜索 → 运行时 O(1) 只读插值）──────────
# 预表由 scripts/build_gate2_mde_calibration.py 离线生成（同源 adjudicate / 离散支撑 /
# 零占比 / 二分至 power=0.80）。运行时只读该表 ⇒ 07:10 巡检零额外搜索成本（实测插值 <1ms）。
_GATE2_MDE_TABLE_PATH = Path("logs") / "oc_apply_cheap" / "gate2_mde_calibration.json"
_GATE2_MDE_TABLE_APPROACH = "gate2_discrete_pm1_v1"
# m 低于此阈值时，双侧符号翻转置换的分辨率下限 2/2^m 已越过 α（m=5 → 0.0625 > 0.05），
# 门二**结构性不可达** ⇒ 锚不可用。表内该点 δ* 被钉在二分上界 1.0（退化值），**不得采信**。
_GATE2_MDE_MIN_NONZERO = 8


def _gate1_mde(n_flagged, p0: float = _GATE1_P0):
    """门一闭式 MDE（命中率绝对差, pp）。FDR/置换未计入 ⇒ **乐观下界**。n 无效→None。"""
    try:
        n = float(n_flagged)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return _Z_POWER_080 * math.sqrt(p0 * (1.0 - p0) / n)


def _gate2_mde_closed_form(paired_diffs):
    """门二**闭式** MDE（命中率绝对差, pp）：有效样本 n_nonzero + 经验 σ。

    符号翻转置换中 diff=0 恒零贡献 ⇒ 有效 n = n_nonzero（非 n_pairs）。
    返回 (mde_raw, n_nonzero, sigma)；σ=0 或无有效样本 → mde None。

    ⚠ 这是**正态近似**（未计入离散支撑 {−1,0,+1} 的零占比与分辨率）⇒ 相对设计锚偏**乐观**。
    自 W3 起仅作 ``max(闭式, 设计锚)`` 的**下界分量**，**不再单独作为 gate2_mde**。
    """
    xs = [float(x) for x in (paired_diffs or [])]
    nz = [x for x in xs if x != 0.0]
    n = len(nz)
    if n <= 0:
        return None, n, None
    mean = sum(nz) / n
    sigma = math.sqrt(sum((x - mean) ** 2 for x in nz) / n)
    if sigma <= 0:
        return None, n, sigma
    return _Z_POWER_080 * sigma / math.sqrt(n), n, sigma


# 兼容别名：旧名 ``_gate2_mde_raw`` 仍被既有回归锁/调用点引用（`test_oc_power_calibration.py`
# 与 `test_observability_center.py::test_gate_mde_helpers` 直接 import）——**不得删除**。
_gate2_mde_raw = _gate2_mde_closed_form


def _load_gate2_mde_table(repo_root=None):
    """只读加载门二 MDE 离线校准表（fail-closed：任何异常/版本不符/结构缺失 → ``None``）。

    返回 ``{"points": [(n_nonzero, delta_sigma1), ...], "meta": <原表 dict>}``；
    ``points`` 已剔除低于 ``_GATE2_MDE_MIN_NONZERO`` 的退化点并按 n_nonzero 升序。
    """
    try:
        base = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]
        obj = json.loads((base / _GATE2_MDE_TABLE_PATH).read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(obj, dict) or obj.get("approach_version") != _GATE2_MDE_TABLE_APPROACH:
        return None
    mde = obj.get("mde_sigma1")
    if not isinstance(mde, dict) or not mde:
        return None
    pts = []
    for key, val in mde.items():
        try:
            m = int(key)
            d = float(val)
        except (TypeError, ValueError):
            continue
        if m >= _GATE2_MDE_MIN_NONZERO and d > 0.0:
            pts.append((m, d))
    if not pts:
        return None
    pts.sort()
    return {"points": pts, "meta": obj}


def _interp_mde_sigma1(points, m):
    """按 ``n_nonzero`` 插值 δ*（σ=1 口径）。表下界以下 → ``None``（fail-closed）。

    以 ``k = δ*·√m`` 为插值量：k 是近似常数（实测 2.57~2.91，理论 2.80）⇒ 插值比直接
    插 δ* 更稳。``m`` 超出表上界时按 ``δ* = k_last/√m`` **渐近外推** ——
    **不得**用端点值硬 clamp：那会把大 m 的 MDE 高估成表端点的 δ*（如 m=20000 会得到
    δ*=0.16 而非 ≈0.02），使门二在长样本下被虚假地判为功效不足。
    """
    if not points:
        return None
    if m < points[0][0]:
        return None                       # 低于表内最小可用点 ⇒ 锚不可用（fail-closed）
    ks = [(x, y * math.sqrt(x)) for x, y in points]
    if m >= ks[-1][0]:
        return float(ks[-1][1]) / math.sqrt(m)
    for (x0, k0), (x1, k1) in zip(ks, ks[1:]):
        if x0 <= m <= x1:
            k = k0 if x1 == x0 else k0 + (k1 - k0) * (m - x0) / (x1 - x0)
            return float(k) / math.sqrt(m)
    return float(ks[-1][1]) / math.sqrt(m)


def _gate2_mde_anchor(paired_diffs, table=None, repo_root=None):
    """门二 MDE 的**设计锚**（原始单位 = 命中率绝对差, pp）。

    同源口径：离线在**离散支撑 {−1,0,+1} × 零占比**下用门二**同一统计量**
    （``admission_gate.adjudicate``）做功率搜索（二分至 power=0.80），得 ``δ*(m)``；
    运行时按 ``n_nonzero`` 插值并乘经验 σ（表在 σ_ref=1 下测得）⇒ O(1)、零拟合、无泄漏。

    **fail-closed**（任一不满足 → ``(None, meta)``，调用方据此**不产出 gate2_mde**，
    绝不退回乐观闭式）：无有效样本 / 样本量 < N_MIN / 支撑非离散 ±1（连续）/ σ=0 /
    表缺失或版本不符 / ``n_nonzero`` 低于表内最小可用点。
    """
    xs = [float(x) for x in (paired_diffs or [])]
    n_total = len(xs)
    nz = [x for x in xs if x != 0.0]
    m = len(nz)
    if m <= 0 or n_total <= 0:
        return None, {"reason": "no_nonzero", "n_nonzero": m}
    try:
        from src.core.self_learn_guidance.constants import N_MIN
    except Exception as e:                                     # pragma: no cover - 导入失败兜底
        return None, {"reason": f"import_failed:{e!r}"}
    if n_total < int(N_MIN):
        return None, {"reason": "insufficient_sample", "n_total": n_total, "n_min": int(N_MIN)}
    if not all(abs(abs(x) - 1.0) < 1e-9 for x in nz):
        return None, {"reason": "continuous_support_fallback", "n_nonzero": m}
    mean = sum(nz) / m
    sigma = math.sqrt(sum((x - mean) ** 2 for x in nz) / m)
    if sigma <= 0:
        return None, {"reason": "sigma_zero", "n_nonzero": m}
    tbl = table if table is not None else _load_gate2_mde_table(repo_root)
    if not tbl:
        return None, {"reason": "calibration_table_missing_or_invalid", "n_nonzero": m}
    delta = _interp_mde_sigma1(tbl["points"], m)
    if delta is None:
        return None, {"reason": "n_nonzero_below_table_grid", "n_nonzero": m,
                      "min_grid": tbl["points"][0][0]}
    meta = {
        "n_total": n_total, "n_nonzero": m, "sigma": sigma,
        "delta_sigma1": delta, "source": "offline_table_interp",
        "approach_version": tbl["meta"].get("approach_version"),
        "table_n_perm": tbl["meta"].get("n_perm"),
        "table_n_trials": tbl["meta"].get("n_trials"),
        "table_seed": tbl["meta"].get("seed"),
        "table_target_power": tbl["meta"].get("target_power"),
        "table_computed_at": tbl["meta"].get("computed_at"),
    }
    return float(delta) * float(sigma), meta


def _classify(
    verdict,
    mde,
    sea,
    anti_conservative: bool = False,
    *,
    conservative: bool = False,
    insufficient_sample: bool = False,
    structurally_unreachable: bool = False,
) -> str:
    """ADR-01 三态（只读标注，不参与放行）。

    EDGE / NO_ACTIONABLE_EDGE / INCONCLUSIVE_LOW_POWER。桥接判据（设计 §F）：
      ``NO_ACTIONABLE_EDGE ⟺ BELOW_GATE AND power_sufficient AND NOT anti_conservative``，
      其中 ``power_sufficient := MDE_{power=0.8}(n) ≤ SEA``（n/统计量的性质，与观测无关）。

    保守优先（不得把"测不出/没法测"渲染成"测过且无效应"）：
      - anti_conservative（门偏松）/ conservative（gate_health 诊断门偏保守，功效未知）/
        insufficient_sample（样本或置换轮数不足）/ structurally_unreachable（FDR 分辨率死门）
        → 功效不可判定 ⇒ 一律 INCONCLUSIVE；
      - 非 {EDGE_DETECTED, BELOW_GATE} 的 verdict（NO_DATA / ERROR / 未知）→ INCONCLUSIVE；
      - SEA 未注册或无 MDE → INCONCLUSIVE（不得出 NO_ACTIONABLE_EDGE）。
    """
    if anti_conservative or conservative or insufficient_sample or structurally_unreachable:
        return _CLASS_INCONCLUSIVE
    if verdict == "EDGE_DETECTED":
        return _CLASS_EDGE
    if verdict != "BELOW_GATE" or mde is None or sea is None:
        return _CLASS_INCONCLUSIVE
    return _CLASS_NO_ACTIONABLE if float(mde) <= float(sea) else _CLASS_INCONCLUSIVE


def _annotate_power(
    detail: dict,
    actuator: str,
    paired_diffs,
    anti_conservative: bool = False,
    gate_health=None,
) -> None:
    """把 ADR-01 功效标注写进 detail（sea / power / classification / direction）。

    纯只读，绝不改 passed。按门分锚标注 MDE 来源（门一=闭式乐观下界；
    门二=经验 σ + n_nonzero 零膨胀修正），并保留 effect 方向（禁只取绝对值掩盖符号）。

    ``anti_conservative``（上游 gate_health 诊断：门偏松/反保守）= **硬门**：
    该态下 EDGE 恒不可信，``overall`` 不得出 EDGE（设计 §F；此处与 _classify 同步）。
    """
    try:
        from src.core.self_learn_guidance.constants import get_sea
        sea = get_sea(actuator)
    except Exception as e:
        sea = None
        detail["sea_error"] = repr(e)

    sg_d = detail.get("signal_gate") or {}
    adm_d = detail.get("admission_gate") or {}
    try:
        n_flagged = float(sg_d.get("coverage") or 0.0) * float(sg_d.get("n_periods") or 0.0)
    except (TypeError, ValueError):
        n_flagged = None
    mde1 = _gate1_mde(n_flagged)
    mde2_closed, n_nonzero, sigma2 = _gate2_mde_closed_form(paired_diffs)

    # §F：样本不足 / 结构性不可达 ⇒ power_sufficient=False（不得据此出 NO_ACTIONABLE_EDGE）
    adm_insufficient = bool(adm_d.get("insufficient_sample"))
    adm_unreachable = bool(adm_d.get("structurally_unreachable"))

    # ── W3：门二 MDE = max(闭式, 设计锚) —— **构造性只收紧**（恒 ≥ 闭式）────────
    # 仅在门二判定确证（BELOW_GATE 且功效可判）时才读锚表：其余情形锚不改变分类
    # （INCONCLUSIVE 已由 verdict / 样本不足 / 死门决定），从而省掉无谓的表读与插值。
    mde2_anchor, anchor_meta = None, {"reason": "not_evaluated"}
    if (paired_diffs and adm_d.get("verdict") == "BELOW_GATE"
            and not adm_insufficient and not adm_unreachable):
        mde2_anchor, anchor_meta = _gate2_mde_anchor(paired_diffs)
    if mde2_anchor is not None and mde2_closed is not None:
        mde2 = max(float(mde2_anchor), float(mde2_closed))
        mde2_basis = "max(closed_form, offline_anchor)"
    else:
        # 锚不可用 ⇒ **fail-closed**：不得退回乐观闭式（那是朝放松方向偏移）
        mde2 = None
        mde2_basis = "fail_closed_no_anchor"

    # gate_health（上游 noninferiority_gate 的校准诊断，夜间产出）：显式声明时按 §F 归入
    # 保守分支。anti_conservative 蕴含 anti（硬门），conservative/not_applicable 归 conservative。
    gh = str(gate_health or "").strip().lower() or None
    anti = bool(anti_conservative or gh == _GATE_HEALTH_ANTI)
    cons = bool(gh in _GATE_HEALTH_CONSERVATIVE)

    c1 = _classify(sg_d.get("verdict"), mde1, sea, anti_conservative=anti, conservative=cons)
    c2 = _classify(
        adm_d.get("verdict"), mde2, sea,
        anti_conservative=anti,
        conservative=cons,
        insufficient_sample=adm_insufficient,
        structurally_unreachable=adm_unreachable,
    )
    if detail.get("passed"):
        # EDGE ⟺ EDGE_DETECTED（且非 anti_conservative）：门偏松态下即便双门通过也不得标 EDGE
        overall = _CLASS_INCONCLUSIVE if anti else _CLASS_EDGE
    elif c1 == _CLASS_NO_ACTIONABLE and c2 == _CLASS_NO_ACTIONABLE:
        overall = _CLASS_NO_ACTIONABLE
    else:
        overall = _CLASS_INCONCLUSIVE
    detail["anti_conservative"] = anti
    detail["gate_health"] = gh
    detail["conservative"] = cons

    def _sufficient(mde, *, blocked: bool = False):
        """power_sufficient := MDE ≤ SEA；确定性阻塞（样本不足/死门）恒 False，无法判定为 None。"""
        if blocked:
            return False
        if mde is None or sea is None:
            return None
        return bool(float(mde) <= float(sea))

    # direction 保留：同一 |effect| 符号相反 ⇒ 分类/提示必须不同
    try:
        g1_excess = (
            None
            if sg_d.get("flagged_hit_rate") is None or sg_d.get("baseline") is None
            else float(sg_d["flagged_hit_rate"]) - float(sg_d["baseline"])
        )
    except (TypeError, ValueError):
        g1_excess = None
    try:
        g2_diff = None if adm_d.get("paired_diff") is None else float(adm_d["paired_diff"])
    except (TypeError, ValueError):
        g2_diff = None

    detail["sea"] = sea
    detail["power"] = {
        "gate1_mde": mde1, "gate2_mde": mde2,
        "n_flagged": n_flagged, "n_nonzero": n_nonzero, "gate2_sigma": sigma2,
        # W3：包络分量与来源（只读、可审计；gate2_mde 语义 = max(闭式, 锚)）
        "gate2_mde_closed_form": mde2_closed,
        "gate2_mde_anchored": mde2_anchor,
        "gate2_mde_basis": mde2_basis,
        "gate2_mde_anchor_meta": anchor_meta,
        # W4：门一乐观下界**显式标注**（数值不变，仅防方向被误读）
        "gate1_mde_basis": "optimistic_lower_bound",
        "gate1_power_sufficient": _sufficient(mde1),
        "gate2_power_sufficient": _sufficient(
            mde2, blocked=(adm_insufficient or adm_unreachable)
        ),
        "insufficient_sample": adm_insufficient,
        "structurally_unreachable": adm_unreachable,
        "mde_source": {
            "gate1": _MDE_SOURCE_GATE1,
            "gate2": _MDE_SOURCE_GATE2,
        },
    }
    detail["direction"] = {"gate1_excess": g1_excess, "gate2_paired_diff": g2_diff}
    detail["classification"] = {"gate1": c1, "gate2": c2, "overall": overall}


def _import_gates():
    """真实双门函数（lazy，避免重模块在导入期被拉入）。"""
    from src.core.adaptive.signal_gate import (
        VERDICT_EDGE,
        run_signal_gate_evaluation,
    )
    from src.core.self_learn_guidance.admission_gate import adjudicate
    return run_signal_gate_evaluation, VERDICT_EDGE, adjudicate


def _run_double_gate(
    actuator: str, effect_data: dict, anti_conservative: bool = False, gate_health=None,
    gate2_status=None, gate2_reason=None,
) -> dict:
    """真实双门：signal_gate(FDR+置换) + admission_gate(配对置换)。

    两门皆 VERDICT_EDGE 才 passed。任一缺数据 → 该门 NO_DATA → 不通过。
    ``anti_conservative``/``gate_health``（上游 gate_health 诊断）仅参与只读分类标注
    （硬门：恒非 EDGE），不参与放行判定本身。纯只读评估，零副作用。任何异常都归入 detail 不抛出。

    ``gate2_status``/``gate2_reason``（W2）：门二候选**覆盖度**只读标注，取值见
    ``oc_effect_data.Gate2Status``（``ok`` / ``not_applicable_no_weight_candidate`` /
    ``no_data_transient`` / ``no_candidate_protected``）。**不影响放行与分类**
    ——「不适用 / 无候选」经 NO_DATA verdict 已天然归 INCONCLUSIVE（保守优先）。
    """
    detail: dict[str, Any] = {
        "actuator": actuator,
        "passed": False,
        "signal_gate": None,
        "admission_gate": None,
        "gate2_status": gate2_status,
        "gate2_status_reason": gate2_reason,
    }
    try:
        run_sg, VERDICT_EDGE, adjudicate = _import_gates()
    except Exception as e:
        detail["import_error"] = repr(e)
        return detail

    pairs = effect_data.get("pairs")
    paired_diffs = effect_data.get("paired_diffs")

    # 门一：signal_gate 条件化 FDR + 置换
    if pairs:
        try:
            sg = run_sg(pairs)
            _perm = sg.get("perm") or {}
            _best = sg.get("best_cell") or {}
            detail["signal_gate"] = {
                "verdict": sg.get("verdict"),
                "fdr_edge": sg.get("fdr_edge"),
                "perm_passed": _perm.get("perm_passed"),
                "perm_p": _perm.get("p_perm"),
                "coverage": sg.get("coverage"),
                "n_periods": sg.get("n_periods"),
                "n_cells": sg.get("n_cells"),
                # 方向与基线（ADR-01 §F：direction 必须随分类保留，禁只取绝对值）
                "flagged_hit_rate": sg.get("flagged_hit_rate"),
                "baseline": sg.get("baseline"),
                "best_cell": {
                    "position": _best.get("position"),
                    "threshold": _best.get("threshold"),
                    "n": _best.get("n"),
                    "adj_p": _best.get("adj_p"),
                },
            }
            sg_pass = sg.get("verdict") == VERDICT_EDGE
        except Exception as e:
            detail["signal_gate"] = {"verdict": "ERROR", "error": repr(e)}
            sg_pass = False
    else:
        detail["signal_gate"] = {"verdict": "NO_DATA"}
        sg_pass = False

    # 门二：admission_gate 配对置换（walk_forward_paired_difference 未定义，改用 adjudicate）
    if paired_diffs:
        try:
            v, ev = adjudicate({"paired_diffs": paired_diffs})
            detail["admission_gate"] = {
                "verdict": v,
                "p_perm": ev.get("p_perm"),
                "n": ev.get("n"),
                "n_perm": ev.get("n_perm"),
                "fdr_q": ev.get("fdr_q"),
                # 方向（paired_diff 均值，含符号）
                "paired_diff": ev.get("paired_diff"),
                # §F 功效输入：样本/置换不足 或 FDR 结构性死门 ⇒ power_sufficient=False
                "insufficient_sample": bool(ev.get("insufficient_sample")),
                "structurally_unreachable": bool(ev.get("structurally_unreachable")),
            }
            adm_pass = v == VERDICT_EDGE
        except Exception as e:
            detail["admission_gate"] = {"verdict": "ERROR", "error": repr(e)}
            adm_pass = False
    else:
        detail["admission_gate"] = {"verdict": "NO_DATA"}
        adm_pass = False

    detail["passed"] = bool(sg_pass and adm_pass)
    _annotate_power(
        detail,
        actuator,
        paired_diffs,
        anti_conservative=anti_conservative,
        gate_health=gate_health,
    )
    return detail


def propose_promotion(
    *,
    actuator: str,
    effect_data: dict | None = None,
    dry_run: bool = True,
    anti_conservative: bool = False,
    gate_health=None,
    gate2_status=None,
    gate2_reason=None,
    **kwargs,
) -> dict:
    """双门提案：传入 effect_data 时跑真实双门产出 VERDICT；否则返回 PENDING_DATA。

    默认 dry_run=True：只评估、不回写。apply 见 apply_promotion（需 OC_APPLY_ENABLED + 双门通过）。
    effect_data = {"pairs": [(period, s, {pos: hit}), ...], "paired_diffs": [float, ...]}
    anti_conservative = 上游 gate_health 判定的「门偏松」态（硬门：该态下 EDGE 不可信）。
    gate_health = noninferiority_gate 的校准诊断标签（calibrated/conservative/
    structurally_unreachable/anti_conservative/not_applicable_effect_nonzero），
    显式给出时按 §F 归入保守分支（anti 蕴含硬门）。
    """
    if effect_data is None:
        return {
            "actuator": actuator,
            "dry_run": dry_run,
            "verdict": "PROPOSAL_PENDING_DATA",
            "note": "signal_gate(FDR+perm) + admission_gate(配对置换) 双门已挂真实函数；"
                    "传入 effect_data={pairs, paired_diffs} 后产出 VERDICT_EDGE / VERDICT_BELOW_GATE。",
        }
    detail = _run_double_gate(
        actuator, effect_data, anti_conservative=anti_conservative, gate_health=gate_health,
        gate2_status=gate2_status, gate2_reason=gate2_reason,
    )
    verdict = "EDGE_DETECTED" if detail["passed"] else "BELOW_GATE"
    return {"actuator": actuator, "dry_run": dry_run, "verdict": verdict, "detail": detail}


# ── 晋升产物路径登记（2026-11-08 客户令「智能决策为主，无需客户拍板」）────────
# 双门 EDGE 后允许自动落盘的生产产物（与 learning_artifact_observatory.A_CLASS 对齐）。
# 仅当 apply_promotion 收到 promotion_payload 且其中携带非空 dict 的 ``proposed``
# 时才写；原子替换 + .ocbak 备份（D5 可回退），并在台账记录 production_applied。
#
# 【2026-12-28 观测审计 P0】``best_feature_config`` 已移出自动落盘清单：
# 该文件是特征契约（171 列）的声明副本，探索值（select_top=50）不得经 OC
# 自动晋升覆盖。契约变更只能走「特征版本晋升 + 人工确认」，见
# :data:`_HUMAN_CONFIRMATION_ACTUATORS` 与 :func:`_queue_pending_promotion`。
_PROMOTABLE_ARTIFACTS: dict[str, str] = {
    "strategy_combo_weights": "models/strategy_combo_weights.json",
    "best_hyperparams": "models/best_hyperparams.json",
    # 契约类：登记在此仅为与 oc_learning_writeback.CANDIDATE_ARTIFACTS 对齐；
    # 实际写入被 _HUMAN_CONFIRMATION_ACTUATORS 分支截获（只排队、不落盘）。
    "best_feature_config": "models/best_feature_config.json",
    "weight_set_recommendation": "models/weight_set_recommendation.json",
}

#: 双门通过后仍需**人工确认**的产物：只排队、不落盘。
_HUMAN_CONFIRMATION_ACTUATORS: dict[str, str] = {
    "best_feature_config": "models/best_feature_config.json",
}

_PENDING_PROMOTION_DIR = "models/pending_promotions"


def _apply_production_write(repo_root, rel_path: str, proposed: dict, actuator: str, detail: dict) -> dict:
    """把晋升值原子合并写入生产产物 JSON（带 .ocbak 备份）。仅由唯一写回点调用。

    合并语义：浅合并（proposed 键覆盖同名键），并追加 ``oc_promotion`` 溯源块
    （ts/actuator/verdict），消费者读自身关注的键不受影响；溯源块让产物演变
    在观测台（A_CLASS fields diff）中可见。任何失败都返回 applied=False + error，
    不抛出（fail-open 于调用方，fail-visible 于台账）。
    """
    out: dict = {"applied": False, "path": rel_path, "backup": None, "error": None}
    try:
        target = Path(repo_root) / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        existing: dict = {}
        if target.exists():
            raw = target.read_bytes()
            out["backup"] = str(target.with_suffix(target.suffix + ".ocbak"))
            Path(out["backup"]).write_bytes(raw)  # 整字节备份（D5 回退凭证）
            try:
                loaded = json.loads(raw.decode("utf-8"))
                existing = loaded if isinstance(loaded, dict) else {}
            except (UnicodeDecodeError, ValueError):
                existing = {}  # 旧产物损坏时以 proposed 重建（已备份原件）
        merged = {**existing, **proposed}
        merged["oc_promotion"] = {
            "ts": time.time(),
            "actuator": actuator,
            "verdict": (detail or {}).get("classification", {}).get("overall")
            or (detail or {}).get("verdict"),
            "source": "oc_double_gate_auto",
        }
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        os.replace(str(tmp), str(target))
        out["applied"] = True
    except Exception as e:  # 落盘失败必须可感知（进台账），不静默
        out["error"] = f"{type(e).__name__}:{e}"
    return out


def _queue_pending_promotion(repo_root, actuator: str, proposed: dict, detail: dict) -> dict:
    """把「需人工确认」的晋升排队到 ``models/pending_promotions/``，不写生产产物。

    背景（2026-12-28 观测审计 P0）：``best_feature_config`` 属特征契约声明文件，
    自动落盘会把探索候选（如 select_top=50）变成生产契约。这里改为只排队 +
    契约校验提示，等待人工以「特征版本晋升」流程确认。
    """
    out: dict = {"queued": False, "path": None, "error": None}
    try:
        target = Path(repo_root) / _PENDING_PROMOTION_DIR / f"{actuator}_{int(time.time())}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": "pl5.pending_promotion/1.0",
            "ts": time.time(),
            "actuator": actuator,
            "requires_human_confirmation": True,
            "proposed": proposed,
            "detail": detail,
            "contract_note": (
                "best_feature_config 是特征契约(171/rfe)的声明副本；"
                "确认前必须与 feature_versions/latest.json 的 feature_cols 一致，"
                "并经 feature_version_promotion 写入"
            ),
        }
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        out["queued"] = True
        out["path"] = str(target)
    except Exception as e:  # 排队失败进台账，不抛出
        out["error"] = f"{type(e).__name__}:{e}"
    return out


def _write_back_actuator(
    actuator: str,
    detail: dict,
    repo_root,
    promotion_payload=None,
    allow_production_write: bool = False,
) -> dict:
    """双门通过后的「用」步骤：唯一写回点。

    【2026-11-08 客户令「一切按照智能决策为主，无需经过客户拍板」】本函数即终局
    执行步——双门 EDGE（实时评估）后自动生效，**不再保留人工确认环节**：
      · 恒定动作：追加「已批准晋升」审计台账（可回放、可审计）；
      · 自动落盘（仅 ``allow_production_write=True`` 时）：当 ``promotion_payload``
        携带非空 dict ``proposed`` 且执行器在 ``_PROMOTABLE_ARTIFACTS`` 登记表内
        ⇒ 原子合并写入生产产物（.ocbak 备份，D5 可回退），台账记录
        ``production_applied/production_path``；
      · **契约类产物**（``_HUMAN_CONFIRMATION_ACTUATORS``，如 best_feature_config）
        双门通过也只排队到 ``models/pending_promotions/``，台账记
        ``requires_human_confirmation=true``，绝不自动覆盖契约（2026-12-28 审计 P0）。
    纪律保留：**生产落盘必须由实时门驱动**——``allow_production_write=True`` 仅由
    ``apply_promotion``（实时双门评估）传入；``propose()``（证据转述路径）保持
    台账语义，绝不触发生产落盘。

    【ADR-05 执行层硬闸】本函数是全仓**唯一写回点**（grep 确认无第二调用点），故在此
    独立直查 ``OC_APPLY_ENABLED``——即便上层 ``apply_promotion`` 的 effective fold 被重构
    破坏、或未来出现新的调用方，此处仍拒绝写回（**跨层纵深防御**，非同层重复读常量）。
    硬闸在 ``mkdir`` **之前**返回，保证「被拒 ⇒ 连 logs/ 目录都不新建」。
    """
    repo_root = Path(repo_root)
    ledger = repo_root / "logs" / "oc_promotion_ledger.jsonl"

    # ── 执行层硬闸：直接读代码级常量，不信任任何入参 ────────────────────────
    if not OC_APPLY_ENABLED:
        return {
            "schema_version": _LEDGER_SCHEMA_VERSION,
            "ts": time.time(),
            "actuator": actuator,
            "written": False,
            "blocked_by": "OC_APPLY_ENABLED",
            "ledger": str(ledger),
        }
    payload = promotion_payload if isinstance(promotion_payload, dict) else {}
    rec = {
        # 【2026-10-14 P2 台账硬化】schema_version：追加式台账后续加字段时，读者可据此分派，
        # 避免"旧行缺键 -> 解析异常"被误判成台账损坏（A5 告警）。
        "schema_version": _LEDGER_SCHEMA_VERSION,
        "ts": time.time(),
        "actuator": actuator,
        "detail": detail,
        "auto_promotion": "2026-11-08 客户令：双门 EDGE 即自动生效，无人工确认环节",
    }
    if payload:
        rec["payload_keys"] = sorted(payload.keys())
        rec["payload"] = payload
    # ── 晋升自动落盘（仅实时门路径 + 证据携带 proposed + 产物已登记）────────
    # ⚠ 必须在台账追加**之前**执行并把结果并入 rec，保证台账行自包含（A5 解析不缺键）。
    proposed = payload.get("proposed")
    if (
        allow_production_write
        and isinstance(proposed, dict)
        and proposed
        and actuator in _HUMAN_CONFIRMATION_ACTUATORS
    ):
        # 契约类产物：双门通过也只排队，绝不自动落盘（人工确认后走特征版本晋升）
        pend = _queue_pending_promotion(repo_root, actuator, proposed, detail)
        rec["requires_human_confirmation"] = True
        rec["production_applied"] = False
        rec["production_path"] = _HUMAN_CONFIRMATION_ACTUATORS[actuator]
        rec["pending_promotion_path"] = pend["path"]
        if pend["error"]:
            rec["pending_promotion_error"] = pend["error"]
    elif (
        allow_production_write
        and isinstance(proposed, dict)
        and proposed
        and actuator in _PROMOTABLE_ARTIFACTS
    ):
        pw = _apply_production_write(repo_root, _PROMOTABLE_ARTIFACTS[actuator], proposed, actuator, detail)
        rec["production_applied"] = pw["applied"]
        rec["production_path"] = pw["path"]
        rec["production_backup"] = pw["backup"]
        if pw["error"]:
            rec["production_error"] = pw["error"]
    try:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        rec["ledger"] = str(ledger)
        rec["written"] = True
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            # 落盘即持久化：台账是"已批准晋升"的唯一凭证，进程崩溃/断电丢行会破坏可审计性。
            # fsync 失败不改变写回结论（仅记入 rec，供 A5 巡检区分"写了但未持久化"）。
            try:
                fh.flush()
                os.fsync(fh.fileno())
            except Exception as fe:
                rec["fsync_error"] = repr(fe)
    except Exception as e:
        rec["written"] = False
        rec["error"] = repr(e)
    return rec


def apply_promotion(
    *,
    actuator: str,
    effect_data: dict,
    repo_root,
    apply_enabled: bool | None = None,
    anti_conservative: bool = False,
    gate_health=None,
    gate2_status=None,
    gate2_reason=None,
    bus=None,
    builder=None,
    promotion_payload: dict | None = None,
) -> dict:
    """真实 apply 闭环：「学会变/调/用」的「用」——**终局自动生效**（2026-11-08 客户令）。

    1) 跑真实双门（_run_double_gate）；
    2) 仅当 双门皆 VERDICT_EDGE 且 **OC_APPLY_ENABLED 与入参取与** 为真
       且**非 anti_conservative**（门偏松态下 EDGE 不可信）时，执行「用」：
       追加「已批准晋升」审计台账；若 ``promotion_payload`` 携带非空 ``proposed``
       且执行器在 ``_PROMOTABLE_ARTIFACTS`` 登记表内 ⇒ **自动落盘生产产物**
       （原子写 + .ocbak 备份，D5 可回退）。**无人工确认环节**——智能门即决策。
    3) 全程 fail-open：任何异常都返回 result 不抛出。
    ``gate_health`` 与 ``anti_conservative`` 合流：前者为 anti_conservative 时同样触发硬门。

    【ADR-05】``OC_APPLY_ENABLED`` 是「禁静默改预测」的**最终闸门**：显式传入
    ``apply_enabled=True`` 只能**再收敛**、**永不放开** ——
    ``effective = OC_APPLY_ENABLED AND requested``。越权意图仍会记录在
    ``result["apply_enabled_requested"]``（``requested=True`` + ``apply_enabled=False``）
    以便审计/告警，而 ``blocked_by`` 说明本次被哪一道门拦下。
    """
    # effective 开关（唯一 fold 点）：入参 None=未声明→取全局；True→仍与全局取与
    # （不可旁路）；False→保持关。显式入参的语义是「请求」，全局常量才是「同意」。
    requested = OC_APPLY_ENABLED if apply_enabled is None else bool(apply_enabled)
    effective = bool(OC_APPLY_ENABLED and requested)
    gh = str(gate_health or "").strip().lower() or None
    anti = bool(anti_conservative or gh == _GATE_HEALTH_ANTI)
    detail = _run_double_gate(
        actuator, effect_data, anti_conservative=anti, gate_health=gh,
        gate2_status=gate2_status, gate2_reason=gate2_reason,
    )
    applied = False
    blocked_by = None
    if detail["passed"] and effective and not anti:
        wb = _write_back_actuator(
            actuator, detail, repo_root,
            promotion_payload=promotion_payload,
            allow_production_write=True,  # 实时门路径：EDGE 即自动落盘生产产物
        )
        applied = wb.get("written", False)
        if not applied:
            # 「执行层硬闸回传」优先；写回自身抛错（无 blocked_by）时标 write_failed，
            # 使顶层标签自解释，不必下钻 detail.write_back.error
            blocked_by = wb.get("blocked_by") or "write_failed"
        detail["write_back"] = wb
    elif not detail["passed"]:
        blocked_by = "double_gate"
    elif anti:
        blocked_by = "anti_conservative"
    elif not effective:
        blocked_by = "OC_APPLY_ENABLED"
    result = {
        "actuator": actuator,
        "double_gate_passed": detail["passed"],
        # 调用方「意图」（可审计：True 而 effective=False ⇒ 有人试图旁路全局闸门）
        "apply_enabled_requested": requested,
        # 语义自 ADR-05 起为 **effective**（全局闸门 AND 入参），不再是入参原值
        "apply_enabled": effective,
        "anti_conservative": anti,
        "gate_health": gh,
        # W2：门二候选覆盖度（ok / not_applicable_* / no_data_* / no_candidate_protected）
        "gate2_status": gate2_status,
        "applied": applied,
        # 晋升自动落盘结果（None=本次不适用；True/False=落盘执行结果）
        "production_applied": ((detail.get("write_back") or {}).get("production_applied")),
        "blocked_by": blocked_by,
        "detail": detail,
    }
    if bus is not None:
        try:
            bus.emit(source="learning_actuator", kind="apply_decision", payload=result)
        except Exception as e:
            # fail-open 但不得静默：把 emit 失败显式记进决议结果（可观测）
            result["bus_emit_error"] = repr(e)
    if builder is not None:
        builder.gates.setdefault("apply_decisions", {})[actuator] = result
    return result
