#!/usr/bin/env python3
"""预测归档 + 对账 + 位置达成率审计

解决痛点: 日循环只保留最新一期预测(固定文件名每日覆盖), 过去预测被覆盖,
导致无法核验客户"最近N期某位置命中率"等说法, 也无法在优化时回看各位置强弱。

设计:
  - save_prediction(): 邮件发送时调用, 把邮件含的全部有效信息(每位置 top_k 候选集 +
    analysis_data + 模型信息)写入【按期号键控】的储存文档:
      * data/archive/prediction_archive.json   (机器可读索引, 键=period)
      * data/archive/reports/prediction_{period}.html  (人类可读, 镜像邮件内容)
      * data/archive/reports/email_{period}.html       (原始邮件 HTML 备份)
  - reconcile_all(csv): 次日 data_fetch 后调用, 按 period 查真实开奖(wan..ge),
    计算每位置 top8/5/3 命中并写回归档与每期 HTML 的"对账"区块。
  - build_audit(window): 读取已对账记录, 生成位置达成率审计:
      对比顺序 = 【Top8 为基数核验】 → Top5 → Top3 (对照 i.i.d. 基线 0.80/0.50/0.30)
      给出最佳/最差位置、根因分析、优化建议(坚持"以实际数据为准")。

所有写操作均防御式：解析/渲染/增强更新失败绝不抛异常影响调用方(邮件/日循环)。
唯一例外是**归档落盘本身**——写入失败或写后读回不一致会抛 ``RuntimeError``，
由调用方防御式捕获并告警（不能把"没保存成功"伪装成成功）。
"""

import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger("PL5.scripts.prediction_archive")
# 【2026-09-30 修复】日志器必须挂在 "PL5.*" 命名空间下，否则 INFO 级日志会被静默丢弃。
# 依据 src/core/utils/logger.py：仅 "PL5" 根日志器挂了 INFO 级 system.log 文件 handler
# (L131-133, propagate=False)；而 Python 根 logger 的 handler 级别被设为 WARNING
# (L147「非 PL5 日志只记录 WARNING 及以上」)。原写法 getLogger(__name__) 得到
# "scripts.prediction_archive"，不在 PL5.* 下 → 走根 handler → INFO 全丢。
# 实测现象(2026-09-29)：历史归档只见 WARNING「regret权重更新失败」，
# 而 22:22:03 更新成功时打的 INFO「[增强] regret权重更新」在 system.log 中查无此行。
# 改为 PL5.* 前缀后，本模块 INFO 与其余主链模块一样正常落盘；
# 未做日志初始化的独立运行场景则维持原行为(不退化)。

# 保证 scripts 可作为命名空间包导入
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
POS_NAMES = {"wan": "万位", "qian": "千位", "bai": "百位", "shi": "十位", "ge": "个位"}
# 【P2-12 第十七轮 2026-12-04】不确定性三分量允许落盘的键白名单
# （defining keys 见 src/core/models/uncertainty_decomposition.decompose）。
# 白名单化避免上游附加字段无界写入归档；纯数值/None，JSON 安全。
UNCERTAINTY_DETAIL_KEYS = (
    "aleatoric",
    "epistemic",
    "boundary_risk",
    "combined",
    "model_agreement",
    "boundary_margin",
    "top_k",
    "n_models",
)

# ─────────────────────────────────────────────
# P0-5 归档附加元数据登记表（第十九轮 2026-12-04）
# ─────────────────────────────────────────────
# 背景：save_prediction 用硬编码字段白名单重建每位置记录。上游（预测器 / 预测任务）
# 新增的附加字段若未在此登记，会被**静默丢弃**——已发生两次（conformal_* 第十六轮、
# uncertainty_detail 第十七/十八轮），各浪费一整轮才发现，且长期跟踪项因样本永远
# 凑不满而无法评估。本登记表把"生产者输出键"显式分类为三类，配合契约单测
# (tests/unit/test_archive_metadata_registry.py) 与运行时告警，从结构上杜绝第三次。
#
# 分类规则（四选一，未登记 ⇒ 运行时 WARNING + 契约单测失败）：
#   1. ARCHIVED_VALUE_KEYS      —— 参与命中评估的预测数值，逐位置写入归档；
#   2. ATTACHED_METADATA_REGISTRY —— 附加元数据，逐位置写入归档（键 ⊆ 本表）；
#   3. UNARCHIVED_DIAGNOSTIC_KEYS —— 生产者会输出但**有意不归档**的诊断键（必须写原因）；
#   4. 其余 —— 视为未登记，禁止静默丢弃。
ARCHIVED_VALUE_KEYS = (
    "top_k",
    "probabilities",
    "uncertainty",
    "weights_used",
    "fused_probs",
    "model_top_k",
)

# 附加元数据登记表：键 -> {"source": 生产者位置, "purpose": 用途}
# 新增此类字段时：先在此登记，再在 save_prediction 的 preds 构建处透传，最后补契约单测。
ATTACHED_METADATA_REGISTRY = {
    "conformal_set": {
        "source": "src/core/models/enhanced_predictor.py::conformal_set_builder",
        "purpose": "保形覆盖集（影子元数据，不参与 top_k 排序）",
    },
    "conformal_coverage": {
        "source": "src/core/models/enhanced_predictor.py::conformal_set_builder",
        "purpose": "保形经验覆盖率（影子）",
    },
    "conformal_source": {
        "source": "src/core/models/enhanced_predictor.py::conformal_set_builder",
        "purpose": "保形校准来源标记（empirical/None）",
    },
    "uncertainty_detail": {
        "source": "src/app/tasks/prediction.py::attach_uncertainty_detail",
        "purpose": "不确定性三分量（aleatoric/epistemic/boundary_risk/combined…，P2-12 长期跟踪）",
    },
}

# 生产者会输出、但**有意不归档**的诊断键：键 -> 不归档原因。
# 新增诊断字段必须在此登记原因，否则契约单测失败。
UNARCHIVED_DIAGNOSTIC_KEYS = {
    "_bayesian_report": "贝叶斯诊断明细，仅供当日报告，归档不消费",
    "_runtime_conclusions": "运行时结论摘要，仅供当日日志",
    "_short_window_break": "短窗突破内部标记，不参与归档评估",
    "_swb_blend": "短窗融合中间量，已在 fused_probs 体现",
    "abstained_models": "弃权模型名单，诊断用",
    "confidence_adjusted": "佐证一致性调整标记（boosted/reduced）",
    "consistency_score": "佐证一致性分值，当日报告用",
    "conviction": "信号置信档位（high/none），派生自 signal_score",
    "ensemble_method": "集成方法名，model_info 已记录",
    "fused_probs_shrunk": "收缩后概率中间量，已在 probabilities 体现",
    "fusion_mode": "融合模式名，权重链路已记录",
    "shrink_alpha": "概率收缩系数，中间量",
    "signal_score": "信号分（派生量），不参与命中评估",
    "strategy_driven": "是否策略驱动标记，model_info 已记录",
    "temperature": "温度参数，中间量",
    "weights_effective": "有效融合权重（weights_used 已归档）",
    "fallback": "未训练/兜底路径标记，生产不应出现",
}

# 归档中每位置实际写出的键（save_prediction 构建 preds 的契约）：
# 预测数值 6 键 + 附加元数据 4 键。
ARCHIVED_PER_POSITION_KEYS = tuple(ARCHIVED_VALUE_KEYS) + tuple(ATTACHED_METADATA_REGISTRY)

# 生产者输出键的已知全集（用于运行时"未登记键"检测）
KNOWN_PRODUCER_KEYS = frozenset(ARCHIVED_VALUE_KEYS) | frozenset(
    ATTACHED_METADATA_REGISTRY
) | frozenset(UNARCHIVED_DIAGNOSTIC_KEYS)


def classify_producer_keys(keys):
    """把生产者某位置字典的键分类，供契约单测断言。

    Returns:
        {"values": [...], "metadata": [...], "diagnostic": [...], "unknown": [...]}
        ``unknown`` 非空 = 上游新增了未登记字段（会被静默丢弃）→ 必须登记。
    """
    ks = set(keys or ())
    return {
        "values": sorted(ks & set(ARCHIVED_VALUE_KEYS)),
        "metadata": sorted(ks & set(ATTACHED_METADATA_REGISTRY)),
        "diagnostic": sorted(ks & set(UNARCHIVED_DIAGNOSTIC_KEYS)),
        "unknown": sorted(ks - KNOWN_PRODUCER_KEYS),
    }


def _warn_unregistered_keys(predictions, period):
    """检出生产者的未登记附加键并 WARNING 留痕（绝不抛错，不影响归档主流程）。

    只告警不写盘：是否透传由人工在 ATTACHED_METADATA_REGISTRY 登记决定，
    避免"未登记字段被无界写入归档"又一类隐患。
    """
    try:
        unknown = set()
        for pos in POSITIONS:
            d = predictions.get(pos)
            if isinstance(d, dict):
                unknown |= set(d) - KNOWN_PRODUCER_KEYS
        if unknown:
            logger.warning(
                "[归档] 第%s期检出未登记的预测附加键 %s —— 若需长期跟踪，请在 "
                "prediction_archive.ATTACHED_METADATA_REGISTRY 登记并在 save_prediction "
                "透传；否则该字段不会进入归档（P0-5 契约）",
                period,
                sorted(unknown),
            )
    except Exception:  # 边界统一捕获：告警失败不得影响归档
        pass


# ── P2-12 第二十一轮（2026-12-06）：归档源为 pre_sale_prediction 的兜底重算 ──
# 实证：归档 2026325 的 source=precomputed_reuse，取自 logs/pre_sale_prediction.json
# （23 键，无 uncertainty_detail），而 final_prediction.json（26 键，有）不是归档源。
# 第十八轮只在 final 路径附加，故归档仍 0 留痕。此处对缺失字段用纯函数
# summary_from_record(fused_probs + model_top_k) 重算，覆盖任何归档来源。
_ENHANCEMENT_CFG_CACHE = None


def _load_prediction_enhancements():
    """读取 config/scheduler_config_v8.json 的 prediction_enhancements（只读，进程内缓存）。"""
    global _ENHANCEMENT_CFG_CACHE
    if _ENHANCEMENT_CFG_CACHE is not None:
        return _ENHANCEMENT_CFG_CACHE
    try:
        cfg_path = Path(__file__).resolve().parents[1] / "config" / "scheduler_config_v8.json"
        with open(cfg_path, "r", encoding="utf-8") as f:
            _ENHANCEMENT_CFG_CACHE = (json.load(f) or {}).get("prediction_enhancements", {}) or {}
    except Exception:
        _ENHANCEMENT_CFG_CACHE = {}
    return _ENHANCEMENT_CFG_CACHE


def _uncertainty_detail_for_position(p):
    """位置级 uncertainty_detail：优先透传；缺失则用纯函数从融合概率重算。

    纯元数据：只读 ``fused_probs`` / ``model_top_k``，绝不改动
    ``top_k`` / ``probabilities`` / ``uncertainty`` / ``weights_used``。
    缺失输入或异常时返回 None（schema 稳定，fail-safe）。
    """
    ud = p.get("uncertainty_detail")
    if not isinstance(ud, dict):
        try:
            from src.core.models.uncertainty_decomposition import summary_from_record

            ud = summary_from_record(_load_prediction_enhancements(), p)
        except Exception:
            ud = None
    if isinstance(ud, dict):
        return {k: _to_jsonable(v) for k, v in ud.items() if k in UNCERTAINTY_DETAIL_KEYS}
    return None

# i.i.d. 检验基线(随机猜即可达到) —— 来自 src/core/feedback_learning.py
HIT_BASELINE = {"top1": 0.10, "top3": 0.30, "top5": 0.50, "top8": 0.80}
# 业务目标阈值(理想目标；与无信息基线并列展示，**不设上限**)
# 【2026-11-03 客户决策】不得以「实际受 i.i.d. 天花板约束」为由降低目标。
TARGET = {"top8": 0.95, "top5": 0.70, "top3": 0.50}

ARCHIVE_DIR = ROOT / "data" / "archive"
ARCHIVE_JSON = ARCHIVE_DIR / "prediction_archive.json"
REPORTS_DIR = ARCHIVE_DIR / "reports"
AUDIT_HTML = ARCHIVE_DIR / "audit_report.html"
AUDIT_JSON = ARCHIVE_DIR / "audit_report.json"
STABILITY_JSON = ARCHIVE_DIR / "stability_report.json"

# 【H-2 2026-11-04】「重跑覆盖」拦截阈值（秒）：显式预测时刻比已归档时刻**晚**超过
# 该时长时，判定为重跑覆盖（新产物时间冒充原始预测时间），保留原值不采纳。
# 取值 600s（10 分钟）的理由：
#   · 同一次日循环内 final_prediction / pre_sale / send_report 多次归档的时间抖动
#     在**秒级**（实测 02:01:45 → 02:02:52，67s），远小于阈值，不会被误拦；
#   · 本次 R-3 事故差值为 4h17m（15428s），运维「重跑整轮」产生的新 final 时间
#     同样会是数小时级差距 —— 均远大于阈值，可稳定拦截；
#   · 若将来出现「预测确实重算且只差几分钟」的合法场景，600s 留出了容忍带，
#     不至于把真实修正一并拦死（审计可通过 archived_at + WARNING 事后复核）。
PREDICTED_AT_REWIND_TOLERANCE_S = 600

# 【H-2-R1 2026-11-04】归档时间比较所用的**固定**本地时区（PL5 全机单时区 +08:00）。
# 刻意不采用 `datetime.now().astimezone()`（依赖宿主机时区，跨机/CI 会变），
# 也不复用 src.core.utils.time_utils._pl5_tz()（可被 PL5_TZ 环境变量覆盖、解析失败
# 回退 UTC ⇒ 非确定）。此处按业务事实硬编码 +08:00，保证跨环境比较结果一致。
ARCHIVE_LOCAL_TZ = timezone(timedelta(hours=8), "UTC+08:00")


# ─────────────────────────────────────────────
# 工具
# ─────────────────────────────────────────────
def _to_jsonable(o):
    """递归把 numpy / 其他非原生类型转成 JSON 可序列化对象。"""
    if isinstance(o, dict):
        return {k: _to_jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_to_jsonable(v) for v in o]
    if isinstance(o, (bool,)):
        return bool(o)
    if isinstance(o, (int,)):
        return int(o)
    if isinstance(o, (float,)):
        return None if (o != o) else round(float(o), 6)  # NaN -> None
    if isinstance(o, str):
        return o
    if o is None:
        return None
    try:
        import numpy as np

        if isinstance(o, np.integer):
            return int(o)
        if isinstance(o, np.floating):
            f = float(o)
            return None if f != f else round(f, 6)
        if isinstance(o, np.ndarray):
            return _to_jsonable(o.tolist())
    except Exception:
        pass
    return str(o)


def _load_archive():
    if not ARCHIVE_JSON.exists():
        return {}
    try:
        with open(ARCHIVE_JSON, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception as e:
        logger.warning(f"[归档] 读取归档失败: {e}")
        return {}


def _save_archive(data):
    """原子写归档 + 写后读回校验；任何一步失败均抛 RuntimeError（绝不静默）。"""
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ARCHIVE_JSON.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    # 写后读回一致性校验（序列化往返后必须逐字段相等；否则视为失败）
    with open(tmp, "r", encoding="utf-8") as f:
        back = json.load(f)
    if back != data:
        raise RuntimeError("[归档] 写后读回校验失败：tmp 内容不一致")
    tmp.replace(ARCHIVE_JSON)
    with open(ARCHIVE_JSON, "r", encoding="utf-8") as f:
        back2 = json.load(f)
    if back2 != data:
        raise RuntimeError("[归档] 写后读回校验失败：正式归档内容不一致")


# ─────────────────────────────────────────────
# 保存
# ─────────────────────────────────────────────
def save_prediction(period, predictions, model_info=None, analysis_data=None, email_html=None,
                    source="send_report", predicted_at=None):
    """保存某期预测（幂等：同期重复保存以最后一次为准，但历史期互不影响）。

    Args:
        period: 期号(可 str/int)，会统一成 str 作键
        predictions: {pos: {"top_k": [...], "probabilities": {...}, "uncertainty": {...}}}
        model_info: 融合器信息/配置摘要（可选）
        analysis_data: 邮件当日报告（可选）
        email_html: 原始邮件 HTML（可选）
        source: 归档来源标记。同一日循环会依次触发 final_prediction / pre_sale_prediction /
            send_report 三次调用；本字段仅用于来源可追溯，不做覆盖拦截（2026-10-19 复核：
            pre_sale 与 send_report 同物同值，重复写为幂等）。
        predicted_at: 显式预测时刻（ISO8601 字符串或 datetime；可选）。
            【H-2 2026-11-04】必须与本批 ``predictions`` 的生成时刻同源。
            仅 ``source == "final_prediction"`` 且调用方显式传入时才采纳；
            ``send_report`` 等调用方传了也忽略（邮件发送时刻 ≠ 预测时刻，防止新的
            发送时刻覆盖旧的真实预测时刻）。缺省时回退为保存当下的本地墙钟时间
            （保持历史行为不变；由此引入的重跑覆盖风险由本函数的
            ``PREDICTED_AT_REWIND_TOLERANCE_S`` 阈值 + WARNING 拦截）。
    Returns:
        bool: 是否成功
    """
    try:
        period = str(period)
        arch = _load_archive()

        prev = arch.get(period) or {}
        prev_archive_at = prev.get("archived_at")

        preds = {}
        for pos in POSITIONS:
            p = predictions.get(pos) or {}
            if not p:
                continue
            top_k = p.get("top_k") or []
            # top_k 若是 list[dict{value,prob}]，取纯数字列表，概率同时存入 probabilities
            digits = []
            probs = {}
            for item in top_k:
                if isinstance(item, dict):
                    v = item.get("value")
                    if v is not None:
                        digits.append(int(v))
                        probs[str(v)] = float(item.get("prob", 0))
                else:
                    try:
                        digits.append(int(item))
                    except Exception:
                        pass
            rec = {
                "top_k": digits,
                "probabilities": _to_jsonable(p.get("probabilities") or probs),
                "uncertainty": _to_jsonable(p.get("uncertainty")),
                "weights_used": _to_jsonable(p.get("weights_used")),
                "fused_probs": _to_jsonable(p.get("fused_probs")),
                "model_top_k": _to_jsonable(p.get("model_top_k")),
                # 【P0-5 第十九轮 2026-12-04】附加元数据按登记表统一透传（此前
                # conformal_* / uncertainty_detail 是散落硬编码，新增字段就漏一次）。
                # uncertainty_detail 走专用函数：缺失时用纯函数兜底重算（第二十一轮）。
                "uncertainty_detail": _uncertainty_detail_for_position(p),
            }
            for _k in ATTACHED_METADATA_REGISTRY:
                if _k == "uncertainty_detail":
                    continue  # 已由上方专用函数处理
                rec[_k] = _to_jsonable(p.get(_k))
            preds[pos] = rec

        # P0-5 运行时契约：未登记键 WARNING 留痕（仅告警，不影响归档）
        _warn_unregistered_keys(predictions, period)

        # 【H-2 2026-11-04】预测时刻采纳规则（不与发送/归档时刻混用）：
        #   1) 仅 final_prediction 来源的显式 predicted_at 才可写入/更新；
        #   2) 显式时刻比已归档时刻**晚**超过 REWIND 容忍带 ⇒ 重跑覆盖，保留原值 + WARNING；
        #   3) 无显式时刻时一律沿用已归档值（缺失才回退当前墙钟）。
        now_local = datetime.now(ARCHIVE_LOCAL_TZ)
        existing_predicted = prev.get("predicted_at") or prev_archive_at

        def _parse_local(s):
            try:
                dt = datetime.fromisoformat(str(s))
                return dt.replace(tzinfo=ARCHIVE_LOCAL_TZ) if dt.tzinfo is None else dt.astimezone(ARCHIVE_LOCAL_TZ)
            except Exception:
                return None

        adopted = existing_predicted
        if source == "final_prediction" and predicted_at is not None:
            if isinstance(predicted_at, datetime):
                cand_dt = predicted_at if predicted_at.tzinfo else predicted_at.replace(tzinfo=ARCHIVE_LOCAL_TZ)
                cand_dt = cand_dt.astimezone(ARCHIVE_LOCAL_TZ)
                cand = cand_dt.isoformat(timespec="seconds")
            else:
                cand_dt = _parse_local(predicted_at)
                cand = cand_dt.isoformat(timespec="seconds") if cand_dt else None
            prev_dt = _parse_local(existing_predicted) if existing_predicted else None
            if cand_dt is not None and prev_dt is not None:
                delta = (cand_dt - prev_dt).total_seconds()
                if delta > PREDICTED_AT_REWIND_TOLERANCE_S:
                    logger.warning(
                        f"[归档] 第{period}期疑似重跑覆盖：显式预测时刻比已归档晚 "
                        f"{delta:.0f}s（>{PREDICTED_AT_REWIND_TOLERANCE_S}s）→ 保留原 "
                        f"predicted_at={existing_predicted}，候选 {cand} 仅记录 WARNING"
                    )
                else:
                    adopted = cand
            elif cand is not None:
                adopted = cand
        if not adopted:
            adopted = now_local.isoformat(timespec="seconds")

        rec = {
            "period": period,
            "predicted_at": adopted,
            # archived_at 记录最近一次归档动作本身（审计用）；不再被 send_report 冒用作预测时刻
            "archived_at": now_local.isoformat(timespec="seconds"),
            "source": source,
            "predictions": preds,
            "model_info": _to_jsonable(model_info or {}),
            "analysis_data": _to_jsonable(analysis_data or {}),
            # 对账字段保留（重存预测时不清空已有对账）
            "actual": prev.get("actual"),
            "reconciled_at": prev.get("reconciled_at"),
            "hits": prev.get("hits"),
        }
        if prev.get("archive_history"):
            rec["archive_history"] = prev["archive_history"]
        if prev_archive_at:
            hist = rec.setdefault("archive_history", [])
            hist.append({"archived_at": prev_archive_at, "source": prev.get("source")})
            rec["archive_history"] = hist[-10:]

        arch[period] = rec
        _save_archive(arch)

        # 渲染每期 HTML
        try:
            REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            html = _render_period_html(rec)
            with open(REPORTS_DIR / f"prediction_{period}.html", "w", encoding="utf-8") as f:
                f.write(html)
            if email_html:
                with open(REPORTS_DIR / f"email_{period}.html", "w", encoding="utf-8") as f:
                    f.write(email_html)
        except Exception as e:
            logger.warning(f"[归档] 写每期 HTML 失败(不影响主流程): {e}")

        logger.info(f"[归档] 已保存第 {period} 期预测 (来源={source}, 位置数={len(preds)})")
        return True
    except Exception as e:
        logger.warning(f"[归档] save_prediction 失败(不影响主流程): {e}")
        return False


# ─────────────────────────────────────────────
# 对账
# ─────────────────────────────────────────────
def _parse_actual_from_row(row):
    """从 CSV 行解析真实开奖。支持两种布局：
    1) 宽表：列 wan/qian/bai/shi/ge 或 万/千/百/十/个
    2) 单值：number/winning_number/code/result 列为 5 位数字字符串
    """
    # 宽表
    for cols in (POSITIONS, ["万", "千", "百", "十", "个"]):
        if all(c in row for c in cols):
            try:
                return {p: int(str(row[c]).strip()) for p, c in zip(POSITIONS, cols)}
            except Exception:
                pass
    # 单值
    for c in ("number", "winning_number", "code", "result", "num", "digits"):
        if c in row:
            s = "".join(ch for ch in str(row[c]) if ch.isdigit())
            if len(s) >= 5:
                s = s[-5:]
                return {p: int(s[i]) for i, p in enumerate(POSITIONS)}
    return None


def reconcile_all(csv_path, history_fetch_fn=None, stability_artifact=None):
    """对账所有未对账记录。

    Args:
        csv_path: 历史 CSV（本地缓存）
        history_fetch_fn: 可选回退函数(period)->dict，CSV 找不到时调用
        stability_artifact: 可选的稳定性报告产物路径。若为 None，则直接通过
            ``src.app.report_artifact_paths`` 的解析结果写入稳定性报告；显式传入时
            写入该路径。两种情形均使用同一构建/告警逻辑。
    Returns:
        {"reconciled": int, "skipped": int, "missing": [period...]}
    """
    import csv

    result = {"reconciled": 0, "skipped": 0, "missing": []}
    try:
        rows_by_period = {}
        p = Path(csv_path)
        if p.exists():
            with open(p, "r", encoding="utf-8-sig", newline="") as f:
                rdr = csv.DictReader(f)
                for row in rdr:
                    per = row.get("period") or row.get("issue") or row.get("qishu") or row.get("expect")
                    if per:
                        rows_by_period[str(per).strip()] = row

        arch = _load_archive()
        changed = False
        for period, rec in arch.items():
            if rec.get("actual") and rec.get("hits"):
                result["skipped"] += 1
                continue
            actual = None
            row = rows_by_period.get(str(period))
            if row:
                actual = _parse_actual_from_row(row)
            if actual is None and history_fetch_fn is not None:
                try:
                    d = history_fetch_fn(period)
                    if isinstance(d, dict):
                        actual = {k: int(d[k]) for k in POSITIONS if k in d}
                        if len(actual) != 5:
                            actual = None
                except Exception:
                    actual = None
            if actual is None:
                result["missing"].append(period)
                continue

            hits = {}
            preds = rec.get("predictions") or {}
            for pos in POSITIONS:
                topk = (preds.get(pos) or {}).get("top_k") or []
                a = actual.get(pos)
                hits[pos] = {
                    "actual": a,
                    "top8_hit": (a in topk[:8]) if a is not None else None,
                    "top5_hit": (a in topk[:5]) if a is not None else None,
                    "top3_hit": (a in topk[:3]) if a is not None else None,
                    "top1_hit": (a in topk[:1]) if a is not None else None,
                    "rank": (topk.index(a) + 1) if (a is not None and a in topk) else None,
                }
            rec["actual"] = actual
            rec["hits"] = hits
            rec["reconciled_at"] = datetime.now().isoformat(timespec="seconds")
            changed = True
            result["reconciled"] += 1

            # 更新每期 HTML 的对账区块
            try:
                html = _render_period_html(rec)
                REPORTS_DIR.mkdir(parents=True, exist_ok=True)
                with open(REPORTS_DIR / f"prediction_{period}.html", "w", encoding="utf-8") as f:
                    f.write(html)
            except Exception as e:
                logger.warning(f"[归档] 更新对账 HTML 失败({period}): {e}")

        if changed:
            _save_archive(arch)

        # 每次对账后自动刷新审计报告（即使本轮无新增，也确保报告与归档一致）
        try:
            build_audit()
        except Exception as e:
            logger.warning(f"[归档] 自动审计失败(不影响对账): {e}")

        # 【2026-12-08】重复候选/底模恒定排名监控：日级对账后自动刷新；
        # 报告写入显式产物路径，告警与数据修改严格隔离，异常不影响对账。
        try:
            stability = build_stability_audit(arch, artifact_path=stability_artifact)
            log_stability_alerts(stability)
        except Exception as e:
            logger.warning(f"[归档] 稳定性审计失败(不影响对账): {e}")
    except Exception as e:
        logger.warning(f"[归档] reconcile_all 失败(不影响主流程): {e}")
    return result


# ─────────────────────────────────────────────
# 预测稳定性 / 重复候选审计（2026-12-08）
# ─────────────────────────────────────────────
STABILITY_MODEL_NAMES = (
    "frequency", "bayesian", "markov", "pattern", "lstm", "transformer", "ensemble",
)
TOP8_SET_REPEAT_ALERT_PERIODS = 3
MODEL_RANK_CONSTANT_ALERT_PERIODS = 10


def _top8_set_key(record):
    """Top8 集合键：仅比较集合，不把纯排序变化当成新候选。"""
    top_k = (record or {}).get("top_k") or []
    if not isinstance(top_k, list):
        return None
    try:
        values = [int(x) for x in top_k[:8]]
    except (TypeError, ValueError):
        return None
    if len(values) != 8:
        return None
    return frozenset(values)


def _model_rank_keys(record):
    """提取各底模完整已归档排名；缺少排名的模型不参与恒定判定。"""
    rankings = (record or {}).get("model_top_k") or {}
    if not isinstance(rankings, dict):
        return {}
    keys = {}
    for model in STABILITY_MODEL_NAMES:
        ranking = rankings.get(model)
        if isinstance(ranking, list) and ranking:
            try:
                keys[model] = tuple(int(x) for x in ranking)
            except (TypeError, ValueError):
                continue
    return keys


def _same_prefix_streak(keys):
    """从最新一期向历史扫描，返回与最新键完全相同的连续长度。"""
    if not keys or keys[-1] is None:
        return 0
    latest = keys[-1]
    streak = 0
    for key in reversed(keys):
        if key != latest:
            break
        streak += 1
    return streak


def _kl_divergence(current, previous):
    """计算离散分布 KL(current || previous)，零概率采用 1e-12 平滑。"""
    if not isinstance(current, (list, tuple)) or not isinstance(previous, (list, tuple)):
        return None
    if not current or len(current) != len(previous):
        return None
    try:
        p = [max(float(x), 0.0) for x in current]
        q = [max(float(x), 0.0) for x in previous]
    except (TypeError, ValueError):
        return None
    sp, sq = sum(p), sum(q)
    if sp <= 0 or sq <= 0:
        return None
    eps = 1e-12
    return round(sum(
        (x / sp) * math.log(max(x / sp, eps) / max(y / sq, eps))
        for x, y in zip(p, q)
    ), 6)


def _fused_probability_list(record):
    """读取融合概率向量；旧归档仅保存概率映射时兼容读取。"""
    record = record or {}
    fused = record.get("fused_probs")
    if isinstance(fused, (list, tuple)):
        return fused
    probabilities = record.get("probabilities")
    if isinstance(probabilities, (list, tuple)):
        return probabilities
    if isinstance(probabilities, dict):
        values = []
        for digit in range(10):
            item = probabilities.get(str(digit), probabilities.get(digit, 0.0))
            if isinstance(item, dict):
                item = item.get("prob", item.get("probability", 0.0))
            values.append(item)
        return values
    return None


def _top8_boundary_margin(record):
    """Top8 入选边界 margin = 第8名概率 - 第9名概率（降序融合概率）。"""
    fused = _fused_probability_list(record)
    if not isinstance(fused, (list, tuple)) or len(fused) < 9:
        return None
    try:
        ordered = sorted((float(x) for x in fused), reverse=True)
    except (TypeError, ValueError):
        return None
    return round(ordered[7] - ordered[8], 6)


def _recent_records(archive, period, limit=10):
    """取截至当前期的近期记录，严格按期号数值排序，不依赖 JSON 插入顺序。"""
    def _period_key(value):
        try:
            return (0, int(value))
        except (TypeError, ValueError):
            return (1, str(value))

    selected = []
    for key in sorted(archive, key=_period_key):
        if _period_key(key) > _period_key(period):
            continue
        rec = archive.get(key)
        if isinstance(rec, dict) and isinstance(rec.get("predictions"), dict):
            selected.append(rec)
    return selected[-limit:]


def build_stability_audit(archive=None, write=True, artifact_path=None):
    """审计逐位置 Top8 重复、底模排名恒定、融合 KL 与 Top8 边界 margin。

    纯检测/可观测性改动：只读归档并写独立 JSON 报告，绝不修改预测数值或候选集。
    仅比较截至最新一期的真实归档序列；不足窗口时不产生假阳性。
    """
    arch = archive if isinstance(archive, dict) else _load_archive()
    if not arch:
        report = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "period": None,
            "positions": {},
            "alerts": [],
            "alert_thresholds": {
                "top8_set_repeat_periods": TOP8_SET_REPEAT_ALERT_PERIODS,
                "model_rank_constant_periods": MODEL_RANK_CONSTANT_ALERT_PERIODS,
            },
        }
        return report

    def _period_key(value):
        try:
            return (0, int(value))
        except (TypeError, ValueError):
            return (1, str(value))

    period = max(arch, key=_period_key)
    recent = _recent_records(arch, period, limit=10)
    latest = recent[-1]
    previous = recent[-2] if len(recent) >= 2 else None
    positions = {}
    alerts = []

    for pos in POSITIONS:
        records = [(r.get("predictions") or {}).get(pos) or {} for r in recent]
        top8_keys = [_top8_set_key(r) for r in records]
        top8_streak = _same_prefix_streak(top8_keys)
        current = records[-1]
        prior = (previous.get("predictions") or {}).get(pos) if previous else None
        model_streaks = {}
        for model in STABILITY_MODEL_NAMES:
            model_keys = [_model_rank_keys(r).get(model) for r in records]
            streak = _same_prefix_streak(model_keys)
            model_streaks[model] = streak
            if streak >= MODEL_RANK_CONSTANT_ALERT_PERIODS:
                alerts.append({
                    "type": "model_rank_constant",
                    "position": pos,
                    "model": model,
                    "streak": streak,
                    "threshold": MODEL_RANK_CONSTANT_ALERT_PERIODS,
                })
        if top8_streak >= TOP8_SET_REPEAT_ALERT_PERIODS:
            alerts.append({
                "type": "top8_set_repeat",
                "position": pos,
                "streak": top8_streak,
                "threshold": TOP8_SET_REPEAT_ALERT_PERIODS,
                "top8": sorted(top8_keys[-1]),
            })
        positions[pos] = {
            "position_name": POS_NAMES[pos],
            "top8": _to_jsonable((current.get("top_k") or [])[:8]),
            "top8_set_streak": top8_streak,
            "model_rank_streaks": model_streaks,
            "kl_vs_previous": _kl_divergence(
                _fused_probability_list(current), _fused_probability_list(prior)
            ),
            "top8_boundary_margin": _top8_boundary_margin(current),
            "samples_compared": len(recent),
        }

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "period": str(period),
        "window": len(recent),
        "alert_thresholds": {
            "top8_set_repeat_periods": TOP8_SET_REPEAT_ALERT_PERIODS,
            "model_rank_constant_periods": MODEL_RANK_CONSTANT_ALERT_PERIODS,
        },
        "positions": positions,
        "alerts": alerts,
    }
    if write:
        try:
            target = Path(artifact_path) if artifact_path else STABILITY_JSON
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"[归档] 写稳定性报告失败(不影响主流程): {e}")
    return report


def log_stability_alerts(report):
    """把稳定性告警写到 PL5 WARNING 日志，供用户可见监控采集。"""
    for alert in (report or {}).get("alerts") or []:
        if alert.get("type") == "top8_set_repeat":
            logger.warning(
                "[稳定性告警] 第%s期 %s Top8 集合已连续 %s 期不变（仅排序变化也算重复）：%s",
                report.get("period"), POS_NAMES.get(alert.get("position"), alert.get("position")),
                alert.get("streak"), alert.get("top8"),
            )
        elif alert.get("type") == "model_rank_constant":
            logger.warning(
                "[稳定性告警] 第%s期 %s 底模 %s 完整排名已连续 %s 期不变，请排查模型/特征/数据供给",
                report.get("period"), POS_NAMES.get(alert.get("position"), alert.get("position")),
                alert.get("model"), alert.get("streak"),
            )


# ─────────────────────────────────────────────
# 审计
# ─────────────────────────────────────────────
def build_audit(window=60, write=True):
    """读取已对账记录，生成位置达成率审计。

    Args:
        window: 取最近 N 期已对账记录
        write: 是否写 AUDIT_HTML / AUDIT_JSON
    Returns:
        dict: 审计结果
    """
    arch = _load_archive()
    done = [(p, r) for p, r in arch.items() if r.get("hits")]
    try:
        done.sort(key=lambda kv: int(kv[0]))
    except Exception:
        done.sort(key=lambda kv: kv[0])
    done = done[-window:]
    n = len(done)

    stats = {pos: {"top8": 0, "top5": 0, "top3": 0, "top1": 0, "n": 0} for pos in POSITIONS}
    for _p, rec in done:
        hits = rec.get("hits") or {}
        for pos in POSITIONS:
            h = hits.get(pos) or {}
            if not h:
                continue
            stats[pos]["n"] += 1
            for k in ("top8", "top5", "top3", "top1"):
                if h.get(f"{k}_hit"):
                    stats[pos][k] += 1

    # 每位置指标 + 排名
    positions = {}
    for pos in POSITIONS:
        s = stats[pos]
        denom = s["n"] or 1
        positions[pos] = {
            "n": s["n"],
            "rates": {k: round(s[k] / denom, 4) for k in ("top8", "top5", "top3", "top1")},
            "counts": {k: s[k] for k in ("top8", "top5", "top3", "top1")},
        }

    # 最佳/最差（按 top8 → top5 → top3 字典序）
    def score(pos):
        r = positions[pos]["rates"]
        return (r["top8"], r["top5"], r["top3"], r["top1"])

    ranked = sorted(POSITIONS, key=score, reverse=True)
    best, worst = ranked[0], ranked[-1]

    # 全位置整体
    total_n = sum(stats[p]["n"] for p in POSITIONS) or 1
    overall = {k: round(sum(stats[p][k] for p in POSITIONS) / total_n, 4)
               for k in ("top8", "top5", "top3", "top1")}

    # 根因分析 & 建议（以实际数据为准）
    findings = []
    advice = []
    if n == 0:
        findings.append("尚无可对账记录：需要次日 data_fetch 后才能计算命中率。")
    else:
        for k in ("top8", "top5", "top3"):
            b, base, tgt = overall[k], HIT_BASELINE[k], TARGET[k]
            gap = round(b - base, 4)
            findings.append(
                f"整体 {k.upper()} 达成率 {b:.1%}（i.i.d. 基线 {base:.0%}，差 {gap:+.1%}；业务目标 {tgt:.0%}）"
            )
        findings.append(f"最佳位置: {POS_NAMES[best]}（top8={positions[best]['rates']['top8']:.1%}）")
        findings.append(f"最差位置: {POS_NAMES[worst]}（top8={positions[worst]['rates']['top8']:.1%}）")
        if overall["top8"] < HIT_BASELINE["top8"]:
            findings.append("整体 Top8 未超过 i.i.d. 基线：当前融合/选择未产生可证实增益。")
            advice.append("优先排查 Top8 基数：回看各位置底模在验证集上的 top8 覆盖率，剔除持续低于 0.80 的底模或重调其权重。")
        if overall["top5"] < HIT_BASELINE["top5"]:
            advice.append("Top5 未过基线：检查概率排序是否被尾部候选挤占，可加强 top 概率校准（Platt/保形）。")
        if overall["top3"] < HIT_BASELINE["top3"]:
            advice.append("Top3 未过基线：建议对头部候选做一致性加权（多底模一致命中的候选提权）。")
        # 位置差异化建议
        weak = [p for p in POSITIONS if positions[p]["rates"]["top8"] < HIT_BASELINE["top8"]]
        if weak:
            advice.append(
                "位置" + "/".join(POS_NAMES[p] for p in weak) +
                " 的 Top8 低于基线，建议对这些位置单独重训或调整特征窗口（按位置定制而非全局参数）。"
            )
        strong = [p for p in POSITIONS if positions[p]["rates"]["top8"] >= TARGET["top8"]]
        if strong:
            advice.append("位置" + "/".join(POS_NAMES[p] for p in strong) + " 已达 Top8 业务目标，可固化其当前配置作为基线。")
    if not advice:
        advice.append("样本不足或全部达标：持续积累对账样本后复检。")

    audit = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": window,
        "n_periods": n,
        "periods": [p for p, _ in done],
        "positions": positions,
        "overall": overall,
        "baseline": HIT_BASELINE,
        "target": TARGET,
        "best_position": best if n else None,
        "worst_position": worst if n else None,
        "ranking": ranked if n else [],
        "findings": findings,
        "advice": advice,
    }
    if write:
        try:
            ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
            with open(AUDIT_JSON, "w", encoding="utf-8") as f:
                json.dump(audit, f, ensure_ascii=False, indent=2)
            with open(AUDIT_HTML, "w", encoding="utf-8") as f:
                f.write(_render_audit_html(audit))
        except Exception as e:
            logger.warning(f"[归档] 写审计报告失败: {e}")
    return audit


# ─────────────────────────────────────────────
# 查询辅助（供邮件调用）
# ─────────────────────────────────────────────
def get_recent_accuracy(window=10):
    """返回最近 N 期已对账的整体/各位置命中率；无数据时返回 None。"""
    try:
        a = build_audit(window=window, write=False)
        if a.get("n_periods", 0) == 0:
            return None
        return a
    except Exception as e:
        logger.warning(f"[归档] get_recent_accuracy 失败: {e}")
        return None


def get_last_period_summary():
    """返回最近一期已保存预测的简要信息（用于邮件标题附言）。"""
    try:
        arch = _load_archive()
        if not arch:
            return None
        k = sorted(arch.keys())[-1]
        r = arch[k]
        return {
            "period": k,
            "predicted_at": r.get("predicted_at"),
            "reconciled": bool(r.get("hits")),
            "hits": r.get("hits"),
        }
    except Exception:
        return None


# ─────────────────────────────────────────────
# HTML 渲染（简单内嵌，不依赖外部模板）
# ─────────────────────────────────────────────
def _fmt_topk(topk, actual=None):
    out = []
    for i, d in enumerate(topk):
        cls = ""
        if actual is not None and d == actual:
            cls = ' style="background:#2ecc71;color:#fff;font-weight:bold"'
        out.append(f"<span{cls}>[{i+1}] {d}</span>")
    return " ".join(out) if out else "—"


def _render_period_html(rec):
    period = rec.get("period")
    actual = rec.get("actual") or {}
    hits = rec.get("hits") or {}
    rows = []
    for pos in POSITIONS:
        p = (rec.get("predictions") or {}).get(pos) or {}
        topk = p.get("top_k") or []
        a = actual.get(pos)
        h = hits.get(pos) or {}
        badge = ""
        if h:
            ok = h.get("top8_hit")
            rank = h.get("rank")
            badge = (f"<b style='color:#27ae60'>命中(第{rank}名)</b>" if ok
                     else "<b style='color:#e74c3c'>未命中Top8</b>")
        unc = p.get("uncertainty")
        unc_s = ""
        if isinstance(unc, dict):
            unc_s = f" H={unc.get('entropy', 0):.3f}" if isinstance(unc.get("entropy"), (int, float)) else ""
        rows.append(
            f"<tr><td><b>{POS_NAMES[pos]}</b></td>"
            f"<td>{_fmt_topk(topk, a)}</td>"
            f"<td>{a if a is not None else '—'}</td>"
            f"<td>{badge}{unc_s}</td></tr>"
        )
    hist = rec.get("archive_history") or []
    hist_s = "<br>".join(f"· {h.get('archived_at')} ({h.get('source')})" for h in hist[-5:])
    return f"""<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8"><title>PL5 第{period}期预测归档</title>
<style>body{{font-family:'Microsoft YaHei',sans-serif;max-width:1000px;margin:20px auto;padding:0 16px;color:#2c3e50}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #dde;padding:8px;text-align:left}}
th{{background:#f4f6f8}}span{{display:inline-block;margin:2px 4px;padding:2px 6px;background:#f0f3f7;border-radius:4px}}
.meta{{color:#7f8c8d;font-size:13px}}</style></head>
<body>
<h2>PL5 第 {period} 期预测归档</h2>
<div class="meta">预测时间：{rec.get('predicted_at','—')} ｜ 归档来源：{rec.get('source','—')}
{f"<br>历史归档：<br>{hist_s}" if hist_s else ""}</div>
<h3>Top-K 候选（8/5/3 命中对照）</h3>
<table><tr><th>位置</th><th>候选(按排名)</th><th>真实</th><th>对账</th></tr>
{''.join(rows)}
</table>
<p class="meta">说明：绿色为真实开奖数字所在候选。Top8 为基数核验 → Top5 → Top3。</p>
</body></html>"""


def _render_audit_html(a):
    rows = []
    for pos in POSITIONS:
        p = a["positions"][pos]
        r = p["rates"]
        def color(k):
            return ("#27ae60" if r[k] >= a["target"].get(k, 1)
                    else "#e67e22" if r[k] >= a["baseline"].get(k, 0)
                    else "#e74c3c")
        rows.append(
            f"<tr><td><b>{POS_NAMES[pos]}</b></td><td>{p['n']}</td>"
            + "".join(
                f"<td style='color:{color(k)}'>{r[k]:.1%} ({p['counts'][k]})</td>"
                for k in ("top8", "top5", "top3", "top1")
            )
            + "</tr>"
        )
    findings = "".join(f"<li>{x}</li>" for x in a["findings"])
    advice = "".join(f"<li>{x}</li>" for x in a["advice"])
    overall = " ｜ ".join(f"{k.upper()} {v:.1%}" for k, v in a["overall"].items())
    return f"""<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8"><title>PL5 位置达成率审计</title>
<style>body{{font-family:'Microsoft YaHei',sans-serif;max-width:1000px;margin:20px auto;padding:0 16px;color:#2c3e50}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #dde;padding:8px}}
th{{background:#f4f6f8}}.meta{{color:#7f8c8d;font-size:13px}}</style></head>
<body>
<h2>PL5 位置达成率审计（最近 {a['n_periods']} 期已对账）</h2>
<div class="meta">生成：{a['generated_at']} ｜ 窗口：{a['window']} ｜ 对照顺序：Top8 基数核验 → Top5 → Top3</div>
<p><b>整体：</b>{overall}</p>
<p class="meta">i.i.d. 基线：Top8=80% / Top5=50% / Top3=30% / Top1=10%；业务目标：Top8=95% / Top5=70% / Top3=50%（不设上限）</p>
<table><tr><th>位置</th><th>样本</th><th>Top8</th><th>Top5</th><th>Top3</th><th>Top1</th></tr>
{''.join(rows)}
</table>
<h3>结论</h3><ul>{findings}</ul>
<h3>优化建议（以实际数据为准）</h3><ul>{advice}</ul>
</body></html>"""


# ─────────────────────────────────────────────
# 日循环增强自动更新（第四阶段 2026-09-28）
# ─────────────────────────────────────────────
def _cfg_is_active(cfg: dict, key: str) -> bool:
    """解析配置开关（默认关）。返回 True=启用且非 shadow。

    影子模式（``shadow``）是**可观测性第三态**：``True`` 表示只跑管线并落盘报告，
    绝不让上游消费它的数值输出。判别约定（2026-11-04 与 regret 门对齐）：
    ``mode == "shadow"`` **或** ``shadow is True`` 均判为影子；缺省 ``mode=active``。
    与历史实现（仅查 ``mode``）的差别只影响「显式 ``shadow:true`` 但忘记写 mode」
    的配置 —— 此前会被当作 active 放行，存在风险；本函数堵上该缺口。
    """
    blk = (cfg or {}).get(key) or {}
    if not (isinstance(blk, dict) and blk.get("enabled")):
        return False
    if str(blk.get("mode", "active")).lower() == "shadow":
        return False
    if blk.get("shadow") is True:
        return False
    return True


def _run_enhancement_updates(archive: dict, latest_period: str) -> dict:
    """按 config/scheduler_config_v8.json 的 prediction_enhancements 开关执行增强。

    所有子更新独立 try/except，失败仅记日志，不影响日循环。
    返回各项执行状态，供调用方记录。
    """
    status = {}
    try:
        cfg_path = Path(__file__).resolve().parents[1] / "config" / "scheduler_config_v8.json"
        if not cfg_path.exists():
            return {"skipped": "no_config"}
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = (json.load(f) or {}).get("prediction_enhancements", {}) or {}
    except Exception as e:
        logger.warning(f"[增强] 读取配置失败: {e}")
        return {"skipped": f"config_error: {e}"}

    if not cfg.get("enabled"):
        return {"skipped": "master_disabled"}

    # ── regret 反馈学习（改权重）──
    if _cfg_is_active(cfg, "regret"):
        try:
            from src.core.regret_feedback import (
                RegretFeedbackConfig, apply_regret_feedback, load_reconciled,
            )
            blk = cfg.get("regret") or {}
            rc = RegretFeedbackConfig.from_dict(blk)
            weights_path = Path(__file__).resolve().parents[1] / "logs" / "regret_weights.json"
            # 直接用已加载的 archive，避免二次 IO；空归档也能跑（会 shrink 回均匀）
            new_w, report = apply_regret_feedback(archive, weights_path, rc)
            status["regret"] = {"ok": True, "n_periods": report.get("n_periods"),
                                "fell_back": report.get("fell_back")}
            logger.info(f"[增强] regret 权重更新: {report.get('n_periods')}期 "
                        f"alpha={report.get('alpha'):.3f} 回退={report.get('fell_back')}")
        except Exception as e:
            status["regret"] = {"ok": False, "error": str(e)}
            logger.warning(f"[增强] regret 权重更新失败(不影响主流程): {e}")
    elif (cfg.get("regret") or {}).get("enabled"):
        status["regret"] = {"shadow": True}

    # ── conformal 覆盖集（只写元数据，不动 top_k）──
    if _cfg_is_active(cfg, "conformal"):
        try:
            from src.core.conformal_calibration import (
                ConformalConfig, build_conformal_set, save_conformal_report,
            )
            blk = cfg.get("conformal") or {}
            cc = ConformalConfig.from_dict(blk)
            # 取归档里最近一条带 fused_probs 的期号构建覆盖集演示
            demo_built = 0
            for period in sorted(archive.keys(), reverse=True)[:1]:
                rec = archive.get(period) or {}
                preds = rec.get("predictions") or {}
                cal = []
                for pos in POSITIONS:
                    r = preds.get(pos) or {}
                    if isinstance(r.get("fused_probs"), list):
                        cal.append(r["fused_probs"])
                if not cal:
                    continue
                for pos in POSITIONS:
                    r = preds.get(pos) or {}
                    fp = r.get("fused_probs")
                    if not isinstance(fp, list):
                        continue
                    cs = build_conformal_set(fp, cal, cc)
                    # 只把覆盖集写到 period 报告的 meta，不改 top_k/probabilities
                    r.setdefault("conformal_set", cs.get("set"))
                    r["conformal_coverage"] = cs.get("empirical_coverage")
                    demo_built += 1
            save_conformal_report({"period": latest_period, "built": demo_built,
                                   "config": blk})
            status["conformal"] = {"ok": True, "built": demo_built}
        except Exception as e:
            status["conformal"] = {"ok": False, "error": str(e)}
            logger.warning(f"[增强] conformal 校准失败(不影响主流程): {e}")
    elif (cfg.get("conformal") or {}).get("enabled"):
        status["conformal"] = {"shadow": True}

    # ── 分布漂移监控（halt 只标记，不硬中断预测）──
    if _cfg_is_active(cfg, "drift"):
        try:
            from src.core.drift_monitor import DriftConfig, assess_drift, save_drift_report
            blk = cfg.get("drift") or {}
            dc = DriftConfig.from_dict(blk)
            # 从 logs/learning_report.json 里读窗口校准指标（若不存在则跳过）
            cal_path = Path(__file__).resolve().parents[1] / "logs" / "learning_report.json"
            rep = None
            if cal_path.exists():
                try:
                    with open(cal_path, "r", encoding="utf-8") as f:
                        lr = json.load(f)
                    eces = [r.get("ece") for r in lr.values()
                            if isinstance(r, dict) and isinstance(r.get("ece"), (int, float))]
                    briers = [r.get("brier") for r in lr.values()
                              if isinstance(r, dict) and isinstance(r.get("brier"), (int, float))]
                    # 顺序未知时退化为对比「前半 vs 后半」
                    half = max(1, len(eces) // 2)
                    if len(eces) >= 2 * half and half > 0:
                        rep = assess_drift(eces[:half], eces[half:],
                                           briers[:half] or None, briers[half:] or None, dc)
                except Exception:
                    rep = None
            if rep is None:
                status["drift"] = {"ok": True, "skipped": "no_calibration_history"}
            else:
                save_drift_report(rep)
                status["drift"] = {"ok": True, "action": rep.get("recommended_action"),
                                    "hard_halt": rep.get("hard_halt")}
                if rep.get("hard_halt"):
                    logger.warning(f"[增强] drift 触发硬熔断标记（仅标记，不阻断）: {rep.get('triggers')}")
        except Exception as e:
            status["drift"] = {"ok": False, "error": str(e)}
            logger.warning(f"[增强] drift 监控失败(不影响主流程): {e}")
    elif (cfg.get("drift") or {}).get("enabled"):
        status["drift"] = {"shadow": True}

    return status


def notify_reconciled():
    """日循环对账后调用：对账 → 审计 → 增强更新。全部防御式。"""
    try:
        audit = build_audit()
        arch = _load_archive()
        latest = max(arch.keys()) if arch else ""
        enh = _run_enhancement_updates(arch, latest)
        return {"audit_periods": audit.get("n_periods"), "enhancements": enh}
    except Exception as e:
        logger.warning(f"[增强] notify_reconciled 失败(不影响主流程): {e}")
        return None
