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
import os
import sys
import uuid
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

# 【2026350】校准层归档留痕白名单：无技能期必须能追溯 λ 拟合值与生效值，
# 否则「01234567 是否来自精确均匀」只能靠日志猜测。
CALIBRATION_META_KEYS = (
    "applied",
    "skill",
    "no_skill",
    "lambda_fit",
    "lambda_effective",
    "lambda",
    "temperature",
    "label",
    "period",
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
    "no_signal_gate": {
        "source": "src/core/models/no_signal_gate.py::apply_gate",
        "purpose": "8 码集合无信号门控留痕（verdict/λ/ΔNLL/t/被排除数字/门控前模型分布）",
    },
    "calibration": {
        "source": "src/core/models/calibration_layer.py::apply_to_prediction",
        "purpose": "校准层留痕（no_skill/lambda_fit/lambda_effective/T，2026350 排序口径）",
    },
    "sum_tail_constraint": {
        "source": "src/core/adaptive/sum_tail_constraint.py::apply_to_prediction",
        "purpose": "客户策略·和尾约束留痕（applied/skill/tail_top1/tail_top3/tail_top5，逐位候选按和尾分布重加权）",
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

# 归档写入方自己产生的字段（非上游生产者输出）：键 -> {"source","purpose"}。
# 2026-12-28 观测审计 P0：写时由 fused_probs 修复 top_k 的留痕字段。
ARCHIVE_WRITER_KEYS = {
    "top_k_delivered": {
        "source": "scripts/prediction_archive.py::save_prediction",
        "purpose": "被 fused_probs 修复前的交付 top_k（None=未改写；区分交付口径/概率口径）",
    },
    "field_consistency": {
        "source": "scripts/prediction_archive.py::save_prediction",
        "purpose": "写时字段一致性状态（ok/repaired/unavailable），下游只消费 ok 或显式接受 repaired",
    },
}

# 归档中每位置实际写出的键（save_prediction 构建 preds 的契约）：
# 预测数值 6 键 + 附加元数据 + 归档写入方留痕键。
ARCHIVED_PER_POSITION_KEYS = (
    tuple(ARCHIVED_VALUE_KEYS)
    + tuple(ATTACHED_METADATA_REGISTRY)
    + tuple(ARCHIVE_WRITER_KEYS)
)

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


def _calibration_meta_for_position(p):
    """位置级校准层留痕：白名单透传，缺失/异常写 None（schema 稳定）。

    纯元数据：不改 top_k / probabilities / fused_probs。
    """
    cal = p.get("calibration")
    if not isinstance(cal, dict):
        return None
    return {k: _to_jsonable(v) for k, v in cal.items() if k in CALIBRATION_META_KEYS}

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
            v = float(o)
            return None if (v != v) else round(v, 6)
        if isinstance(o, np.ndarray):
            return _to_jsonable(o.tolist())
    except Exception as e:
        logger.warning(f"[prediction_archive.py:L80] 静默异常已留痕: {e!r}")
    try:
        return str(o)
    except Exception as _e:
        logger.warning(f"[prediction_archive] 对象序列化失败(降级为 None): {_e}")
        return None


def _load_archive():
    if ARCHIVE_JSON.exists():
        try:
            return json.loads(ARCHIVE_JSON.read_text(encoding="utf-8"))
        except Exception as _e:
            logger.warning(f"[prediction_archive] 归档读取失败(降级为 {{}}): {_e}")
            return {}
    return {}


def _read_archive_text(path):
    """读回归档文件文本（独立函数便于单测注入读回不一致）。"""
    return Path(path).read_text(encoding="utf-8")


def _save_archive(arch):
    """原子写归档，并做**写后读回校验**。

    Returns:
        True —— 仅当磁盘内容与本次写入**逐字节一致**。

    Raises:
        RuntimeError: 写入失败或读回内容与写入不一致。

    背景（2026-12-06 客户令）：云端 2026320–2026324 五期预测未进入归档，而系统
    从未告警/对账 —— 归档是命中评估的唯一事实源，「写盘成功但实际没落」绝不能
    静默通过。原实现 write→replace 后不再确认，故在此强制读回比对。
    """
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(arch, indent=2, ensure_ascii=False)
    # 原子写：先写临时文件再 rename，避免进程崩溃/并发写导致 canonical JSON 损坏。
    # 客户原则要求"每期预测结果保存"是决策依据 → 归档数据完整性优先。
    # 【并发加固】临时文件名必须**进程唯一**：归档有多个写入入口（预测前置归档 /
    # 邮件落盘 / 对账 reconcile / 手工 repair CLI，后者可在日循环中执行）。原实现
    # 共用固定 prediction_archive.tmp，两个进程各持 fd 交错写入后经 os.replace 会把
    # 半截 JSON 发布成正式归档；读回校验在替换之后才失败，无法回滚 ⇒ 整库命中统计
    # 永久损坏。与 scripts/data_quality_gate.py::_atomic_write 同款（pid+随机后缀）。
    _tmp = ARCHIVE_JSON.with_name(
        f"{ARCHIVE_JSON.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    )
    try:
        _tmp.write_text(payload, encoding="utf-8")
        _tmp.replace(ARCHIVE_JSON)  # os.replace：同文件系统内原子替换
    except Exception:
        # 兜底：仍尝试直接写，保证不丢数据；两者都失败才上抛。
        try:
            ARCHIVE_JSON.write_text(payload, encoding="utf-8")
        except Exception as e:
            logger.error(f"[归档] 写入失败(原子写与直写均失败): {e!r}")
            raise
    finally:
        # 唯一 tmp 收尾：replace 成功后已不存在；失败时清理，避免残留堆积。
        try:
            if _tmp.exists():
                _tmp.unlink()
        except OSError:
            pass

    # 写后读回校验：任何读取失败或内容不一致都必须显式失败。
    try:
        on_disk = _read_archive_text(ARCHIVE_JSON)
    except Exception as e:
        logger.error(f"[归档] 写后读回失败: {e!r}")
        raise RuntimeError(f"归档写后读回失败: {e!r}") from e
    if on_disk != payload:
        logger.error(
            "[归档] 写后读回校验失败：磁盘内容与本次写入不一致 "
            "(disk=%d bytes, expected=%d bytes)",
            len(on_disk),
            len(payload),
        )
        raise RuntimeError("归档写后读回校验失败：磁盘内容与本次写入不一致")
    return True


# ─────────────────────────────────────────────
# 1. 保存预测(邮件发送时调用)
# ─────────────────────────────────────────────
MODELS_DIR = ROOT / "models"
_PARAM_SRC_FILES = {
    "hyperparams": MODELS_DIR / "best_hyperparams.json",
    "lr_state": MODELS_DIR / "adaptive_lr_state.json",
    "eval_feedback": MODELS_DIR / "evaluation_feedback.json",
    "self_evolution": MODELS_DIR / "self_evolution_log.json",
}


def _safe_json(p):
    """只读 JSON；任何异常返回 None（参数快照属旁路，禁止影响归档主流程）。"""
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None


def _parse_iso_datetime(value):
    """把归档里的 ISO 时间串解析为 datetime；失败返回 None（防御式，绝不抛）。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except Exception:
        return None


def _seconds_between(later_dt, earlier_dt):
    """返回 ``later_dt - earlier_dt`` 的**真实时刻**差（秒，浮点）；无法比较返回 None。

    【H-2-R1 2026-11-04 修复】原实现遇到「一侧 naive、一侧 aware」时**双侧剥掉
    tzinfo** 再相减，等于把 +08:00 的墙钟当 UTC 用 ⇒ 同一真实时刻会被算成 −28800s
    （漏拦/误拦，取决于哪一侧带时区，方向不对称）。实测三例：
      · 归档 naive 本地 + 显式 ``+00:00``（同一真实时刻）→ −28800s ⇒ 漏拦；
      · 归档 naive 本地 + 显式 ``+00:00``（真实晚 1200s）→ −27600s ⇒ 漏拦（守卫静默失效）；
      · 归档 naive(UTC 渲染) + 显式 ``+08:00``（真实差 195s）→ +28995s ⇒ 误拦。
    正确语义：**naive 一侧按既定本地时区补齐**（PL5 全机单时区 = 固定 +08:00，
    见 :data:`ARCHIVE_LOCAL_TZ`），补齐后两侧都是 aware，差值即真实时刻差。
    任一步异常 → None（调用方沿用「不拦截」的宽容行为，绝不让归档主流程降级）。
    """
    try:
        if later_dt is None or earlier_dt is None:
            return None
        if later_dt.tzinfo is None:
            later_dt = later_dt.replace(tzinfo=ARCHIVE_LOCAL_TZ)
        if earlier_dt.tzinfo is None:
            earlier_dt = earlier_dt.replace(tzinfo=ARCHIVE_LOCAL_TZ)
        return (later_dt - earlier_dt).total_seconds()
    except Exception:
        return None


def _age_hours(p, now):
    """文件距 now 的小时数；用于判断该参数源本轮是否刷新过。"""
    try:
        return round((now - datetime.fromtimestamp(Path(p).stat().st_mtime)).total_seconds() / 3600.0, 2)
    except Exception:
        return None


# ─────────────────────────────────────────────
# 【对账有效性 2026-11-07】盘前预测 vs 回溯补录的单一判据
# ─────────────────────────────────────────────
# 背景：归档同时承载两类记录 —— ①真实盘前预测（`predicted_at` 早于该期开奖）；
# ②回溯补录（开奖已知后用"看过开奖的模型"生成的回放，如 2026070–2026189 共 120 期
# `predicted_at` 全为 2026-07-19，晚于各自开奖 22–2878h）。两者在同一文件里都带
# `reconciled/actual/hits`，**下游消费者只看 `reconciled` 无法区分**。
# 实测污染（2026-11-07）：补录期 Top-8 命中率恰为 0.8000（120 期），有效盘前期仅
# 0.7608（102 期）；conformal window=150 内混入 42 个补录期把校准覆盖抬高。
# 因此把「`predicted_at` 是否严格早于该期开奖 21:25」固化为单一判据，
# 在对账时打标到 `rec["reconciliation"]`，消费者按 `valid` 过滤（无标记默认有效，
# 向后兼容历史记录——回填脚本会为全部历史记录补标）。
DRAW_HOUR = 21
DRAW_MINUTE = 25
RECONCILIATION_BASIS = "predicted_at_strictly_before_draw_2125"


def period_draw_datetime(period):
    """期号 → 该期开奖时刻（本地 naive，``DRAW_HOUR:DRAW_MINUTE``）；无法推导返回 None。

    期号语义 = ``YYYYNNN``，``NNN`` 为该期内第几个开奖日（1 起）。
    用 ``src.core.adaptive.period_calendar.is_draw_day`` 逐日逆推，与
    ``scripts/accuracy_reconciliation.py::_seq_to_date`` 同一真源。
    """
    try:
        text = str(period).strip()
        if len(text) != 7 or not text.isdigit():
            return None
        year, seq = int(text[:4]), int(text[4:])
        if seq <= 0:
            return None
        from datetime import date as _date

        from src.core.adaptive.period_calendar import is_draw_day

        day = _date(year, 1, 1)
        end = _date(year, 12, 31)
        count = 0
        while day <= end:
            if is_draw_day(day):
                count += 1
                if count == seq:
                    return datetime(day.year, day.month, day.day, DRAW_HOUR, DRAW_MINUTE)
            day += timedelta(days=1)
        return None
    except Exception:
        return None


def reconciliation_validity(rec):
    """对单条归档记录判定「对账有效性」（纯函数，绝不抛异常）。

    Returns:
        dict::

            {
              "valid": bool,          # predicted_at 严格早于该期开奖 21:25
              "lead_hours": float|None,  # 预测提前于开奖的小时数（负 = 晚于，即回溯）
              "basis": str,           # 判据标识（RECONCILIATION_BASIS）
              "reason": str,          # 人类可读原因
            }

    缺 `predicted_at` / 期号无法推导开奖日时 **不猜测**：`valid=False` 且 reason
    写明缺失项 —— 宁可把无法证明盘前的记录剔除，也不让回溯记录混进校准输入。
    """
    out = {"valid": False, "lead_hours": None, "basis": RECONCILIATION_BASIS, "reason": ""}
    try:
        predicted_dt = _parse_iso_datetime(rec.get("predicted_at"))
        if predicted_dt is None:
            out["reason"] = "predicted_at 缺失或不可解析，无法证明盘前"
            return out
        draw_dt = period_draw_datetime(rec.get("period"))
        if draw_dt is None:
            out["reason"] = f"期号 {rec.get('period')!r} 无法推导开奖日"
            return out
        seconds = _seconds_between(draw_dt, predicted_dt)  # >0 = 预测早于开奖
        if seconds is None:
            out["reason"] = "时间比较不可用"
            return out
        out["lead_hours"] = round(seconds / 3600.0, 2)
        if seconds > 0:
            out["valid"] = True
            out["reason"] = f"盘前预测（提前 {out['lead_hours']:.1f}h）"
        else:
            out["reason"] = f"预测晚于开奖 {abs(out['lead_hours']):.1f}h（回溯补录/回放）"
        return out
    except Exception as e:  # 判定失败绝不阻断对账主链
        out["reason"] = f"有效性判定异常: {e!r}"
        return out


def collect_param_snapshot(now=None):
    """采集「训推参数指标」快照（只读、逐源降级、绝不抛异常）。

    【2026-11-03 A1】在此之前的归档只有 6 个元数据字段
    （model_version / training_time / feature_count / data_count / latest_period /
    training_status），**0/218 期** 含超参或 CV 分 ⇒ 开奖后无法做「参数 vs 命中」
    归因，客户的「步骤③ 参数合理性」因此无从落地。本函数把训练侧真实参数
    钉到每期归档记录上。

    诚实标注：这些是**归档时刻**读到的值，不是训练时刻的内存快照 ⇒
    ``snapshot_kind="at_archive_time"``，并附各源 ``staleness_hours``：
    该值 <2h 可视为本周期产出；更大说明该源本轮未刷新，**不可当作当期参数**。
    """
    now = now or datetime.now()
    snap = {
        "snapshot_kind": "at_archive_time",
        "captured_at": now.isoformat(timespec="seconds"),
        "sources": {},
    }

    hp = _safe_json(_PARAM_SRC_FILES["hyperparams"])
    if isinstance(hp, dict):
        bc = ((hp.get("best_config") or {}).get("stacking") or {}).get("base_config") or {}
        snap["hyperparams"] = {
            k: bc.get(k)
            for k in (
                "n_estimators", "max_depth", "learning_rate", "reg_alpha",
                "reg_lambda", "min_child_weight", "subsample",
                "colsample_bytree", "num_leaves",
            )
        }
        snap["best_cv_score"] = hp.get("best_cv_score")
        snap["hyperparams_updated_at"] = hp.get("last_updated")
        snap["hyperparams_applied"] = hp.get("applied")
        snap["sources"]["hyperparams"] = _age_hours(_PARAM_SRC_FILES["hyperparams"], now)

    lr = _safe_json(_PARAM_SRC_FILES["lr_state"])
    if isinstance(lr, dict):
        fh = [x for x in (lr.get("feedback_history") or []) if isinstance(x, dict)]

        def _cyc_key(rec):
            try:
                return int(str(rec.get("cycle")))
            except Exception:
                return -1

        # 列表非严格时序（历史 append/截断），取 cycle 最大的一条而非盲取 [-1]
        last = max(fh, key=_cyc_key) if fh else None
        if isinstance(last, dict):
            snap["lr"] = {
                k: last.get(k)
                for k in (
                    "cycle", "base_lr", "schedule_type", "n_estimators",
                    "oof_val_score", "train_val_gap", "overfit",
                )
            }
        snap["sources"]["lr_state"] = _age_hours(_PARAM_SRC_FILES["lr_state"], now)

    ev = _safe_json(_PARAM_SRC_FILES["eval_feedback"])
    if isinstance(ev, dict):
        snap["ensemble"] = {
            "strategy": ev.get("best_strategy_name"),
            "method": ev.get("ensemble_method"),
            "feature_selection": ev.get("feature_selection"),
            "model_weights": ev.get("model_weights"),
            "top8_accuracy": ev.get("top8_accuracy"),
            # 【口径标注 2026-11-07】evaluation_feedback.top8_accuracy 来自
            # StrategyEvaluator.evaluate_all_strategies(test_window=30)，是
            # **30 期策略回测**，不是实盘对账（实盘口径见 scripts/accuracy_reconciliation.py，
            # 2026-11-07 实测两者差 4.6pp：0.8067 vs 0.7604）。无此标注时下游会把
            # 回测数当实盘数引用（2026-11-07 客户对账时即被此误导）。
            "top8_accuracy_kind": "strategy_backtest_30p",
            "top5_accuracy": ev.get("top5_accuracy"),
            "timestamp": ev.get("timestamp"),
        }
        snap["sources"]["eval_feedback"] = _age_hours(_PARAM_SRC_FILES["eval_feedback"], now)

    se = _safe_json(_PARAM_SRC_FILES["self_evolution"])
    if isinstance(se, list) and se and isinstance(se[-1], dict):
        last = se[-1]
        lrrec = last.get("lr_recommendation") or {}
        snap["evolution"] = {
            "cycle": last.get("cycle"),
            "strategy": last.get("strategy"),
            "learning_mode": last.get("learning_mode"),
            "drift_level": last.get("drift_level"),
            "lr_explored": lrrec.get("explored"),
            "rationale": lrrec.get("rationale"),
        }
        snap["sources"]["self_evolution"] = _age_hours(_PARAM_SRC_FILES["self_evolution"], now)

    return snap


def _with_param_snapshot(training_info):
    """把参数快照并入 training_info（保持原有字段不变，仅新增 param_snapshot）。"""
    base = _to_jsonable(training_info or {})
    if not isinstance(base, dict):
        base = {"_raw": base}
    try:
        base["param_snapshot"] = collect_param_snapshot()
    except Exception as e:  # 快照失败绝不阻断归档
        base["param_snapshot"] = {"error": repr(e)}
    return base


# ── 2026-12-28 观测审计 P0：归档字段写时一致性（fused_probs 为事实源）──────
# 事故：生产 2026347/ge 的 top_k=[3,7,2,4,6,1,9,8] 与 fused_probs 的 argsort
# [3,7,2,4,6,1,9,5] 不一致（实际开奖 5），按旧 top_k 对账会把命中记成 miss。
# 根因：save_prediction 原样复制 top_k 与 probabilities，无写时校验；
# precomputed_reuse 又只校验期号新鲜度。此处统一改为「写时由 fused_probs 派生」，
# 交付原值保留在 top_k_delivered，状态写入 field_consistency。


ARCHIVE_TIE_EPS = 1e-9


def stable_top8_from_fused(fused_probs):
    """由 10 维完整分布派生 top-8（并列按数字升序稳定排序）。非法输入返回 None。"""
    if not isinstance(fused_probs, (list, tuple)) or len(fused_probs) != 10:
        return None
    try:
        vals = [float(v) for v in fused_probs]
    except (TypeError, ValueError):
        return None
    if any(v != v or v in (float("inf"), float("-inf")) for v in vals):
        return None
    return sorted(range(10), key=lambda i: (-vals[i], i))[:8]


def top8_matches_fused(fused, top_k, eps: float = ARCHIVE_TIE_EPS) -> bool:
    """``top_k`` 是否为 ``fused`` 的合法 Top-8（与 O-59 单测判据逐条一致）。

    判据（2026-12-28 统一，审计/修复/写时共用）：
    ① 长度 8、互不重复、取值 0–9；
    ② **成员集合**必须等于 ``argsort(-fused)[:8]``（并列只放宽次序，不放宽成员）；
    ③ 按 fused 概率非增（并列容差 ``eps``）；
    ④ 集合外最大概率 − 集合内最小概率 ≤ ``eps``（边界并列）。
    """
    want = stable_top8_from_fused(fused)
    if want is None or not isinstance(top_k, (list, tuple)):
        return False
    if len(top_k) != 8 or len(set(top_k)) != 8:
        return False
    try:
        tk = [int(d) for d in top_k]
    except (TypeError, ValueError):
        return False
    if any(not 0 <= d <= 9 for d in tk):
        return False
    fv = [float(v) for v in fused]
    if set(tk) != set(want):  # ② 成员集合必须一致（并列不放宽成员）
        return False
    if min(fv[tk[i]] - fv[tk[i + 1]] for i in range(7)) < -eps:  # ③ 非增
        return False
    outside = [j for j in range(10) if j not in set(tk)]
    if outside and max(fv[j] for j in outside) - min(fv[d] for d in tk) > eps:  # ④ 边界
        return False
    return True


# 兼容旧名：写时校验与测试引用
is_valid_top8_selection = top8_matches_fused


def derive_archive_fields(top_k, probabilities, fused_probs):
    """按事实源派生归档字段。

    Returns:
        ``(top_k, probabilities, top_k_delivered, field_consistency)``

        - ``field_consistency``：``ok``（一致）/ ``repaired``（已由 fused 修复）/
          ``unavailable``（无 10 维 fused，保留交付值，无法校验）。
        - ``top_k_delivered``：仅当 top_k 被改写时保留原始交付值，否则 ``None``。

    并列语义：全并列时任何 8 个数字都是合法选择（O-59 容差），此时保留交付值；
    只有非并列失配（2026347/ge 类）才改写。
    """
    tk = [int(x) for x in (top_k or [])[:8]]
    derived = stable_top8_from_fused(fused_probs)
    if derived is None:
        return tk, probabilities, None, "unavailable"
    fv = [float(v) for v in fused_probs]
    probs = [round(round(fv[i], 5), 4) for i in tk] if is_valid_top8_selection(fv, tk) else None
    if probs is not None:
        return tk, probs, None, "ok"
    if set(tk) == set(derived):
        # 成员一致仅顺序不同：按派生顺序重排（保持非增），交付原序留痕
        new_probs = [round(round(fv[i], 5), 4) for i in derived]
        return derived, new_probs, tk, "repaired"
    new_probs = [round(round(fv[i], 5), 4) for i in derived]
    return derived, new_probs, tk, "repaired"


def save_prediction(
    period,
    predictions,
    analysis_data=None,
    email_html=None,
    model_info=None,
    training_info=None,
    source="email",
    strategy=None,
    predicted_at=None,
):
    """把一期预测写入按期号键控的归档 + 每期 HTML 储存文档。

    Args:
        period: 被预测的期号(字符串或int, 即 next_period)
        predictions: EnhancedPL5Predictor.predict() 的返回值 {pos:{top_k,probabilities,uncertainty,weights_used}}
        analysis_data: 邮件里的深度分析数据(copula/hmm/形态)
        email_html: 邮件 HTML(原始备份)
        model_info / training_info: 模型版本/超参/训练状态等
        predicted_at: 【R-3 2026-11-04】预测**实际产生**时刻的 ISO 字符串
            ("YYYY-MM-DDTHH:MM:SS"，允许带时区偏移)。仅当调用方能提供原始
            预测时间(如日循环 final_prediction.json 的 prediction_time)时才传；
            不传/传空一律按下面的三档语义推导。默认 None = 未提供。
            **非 ISO 无法解析的值会被拒绝**（等同未传，见 H-2-R3）。

    Returns:
        rec 字典(落盘后的记录)

    【R-3 时间戳语义修正 2026-11-04】
    事故：02:03 send_report 因 `datetime` 未定义崩溃 → 06:18 补发邮件后，
    2026294 期归档的 ``predicted_at`` 从真实的 02:01 被改写成 06:18，历史
    预测时间被"重跑"篡改（客户核对"何时出的号"时事实失真）。
    原实现在此无条件 ``datetime.now()`` 覆盖，正是根因。

    现语义严格区分两个时刻，杜绝重复归档改写历史：
      1. ``predicted_at``  = 预测**产生**时刻 —— 三档推导（见下），重复归档**保留原值**；
      2. ``archived_at``   = 本次**落盘**时刻 —— 每次调用都更新（"这份记录何时被写"
         仍可审计，且不污染历史预测时间）。
    三档推导优先级（显式 > 保留 > 兜底）：
      ① 调用方显式传了非空且**可解析**的 ``predicted_at`` → 以其为准（真实预测时刻
         的最强证据）；
      ② 该期已有归档记录且其 ``predicted_at`` 非空 → **保留原值**
         （补发/重跑/二次归档不得改写原始预测时间，这是本修复的核心）；
      ③ 首次归档且未传（或显式值被拒）→ 用当前时刻兜底（旧行为，向后兼容）。

    【H-2 2026-11-04 补充·重跑覆盖拦截】上述 ① 与 ② 之间再加一道**时间合理性校验**
    （阈值 :data:`PREDICTED_AT_REWIND_TOLERANCE_S` = 600s）：
      · 显式值比已归档值**晚**超过 600s → 判定为"重跑覆盖"（例如运维重跑整个日循环
        后 ``logs/final_prediction.json`` 的 ``prediction_time`` 变成重跑时刻，被 ① 采信
        后又会把历史预测时间往后推）⇒ **保留原值**，WARNING 留痕；
      · 显式值**更早**、或与已归档值相差 ≤600s（同一次运行内的正常抖动）→ 采信显式值；
      · 时间比较不可用（如已归档值本身是历史垃圾串）→ 沿用旧行为（显式优先），DEBUG 留痕。
    该校验**只在 ``predicted_at`` 显式传入时生效**：③ 与"未传值的 ②"完全不受影响。
    ``archived_at`` 在以上任何分支下都照常更新（"本次确实又写了一次"仍可审计）。

    【H-2-R3 2026-11-04·不可解析值必须拒绝】显式值 ``fromisoformat`` 失败时**不写入**
    ``predicted_at``（回落到 ②/③），并记 WARNING。原因：一旦把垃圾串写进归档，该期
    ``_prev_dt`` 将永远为 None ⇒ H-2 重跑覆盖守卫对该期**永久失效**（污染后的下一次
    重跑会被直接采纳且无 WARNING）。**不做"清洗后写入"**——截断/猜测都可能写错时间。
    【H-2-R1 2026-11-04·时区】时间比较统一把 naive 侧按固定 +08:00
    (:data:`ARCHIVE_LOCAL_TZ`) 补齐后比较真实时刻，见 :func:`_seconds_between`。
    """
    period = int(period)
    arch = _load_archive()

    # 【P0-5 第十九轮 2026-12-04】未登记键告警：生产者新增附加字段但登记表未覆盖时，
    # 不得静默丢弃（已两次浪费整轮才发现）。只告警不写盘，契约由单测锁定。
    _warn_unregistered_keys(predictions, period)

    preds = {}
    for pos in POSITIONS:
        p = predictions.get(pos, {})
        tk = [int(x) for x in p.get("top_k", [])[:8]]
        _fp = [round(float(x), 5) for x in (p.get("fused_probs") or [])[:10]]
        # 【2026-12-28 P0】写时一致性：top_k/probabilities 由 fused_probs 派生；
        # 交付原值（若被改写）保留在 top_k_delivered，供报告区分口径。
        tk, _probs, _tk_delivered, _field_status = derive_archive_fields(
            tk, p.get("probabilities", [])[:8], _fp
        )
        if _field_status == "repaired":
            logger.error(
                "[归档] 第%s期 %s 的 top_k 与 fused_probs 不一致，已按事实源修复: "
                "delivered=%s -> derived=%s（原值保留在 top_k_delivered）",
                period,
                pos,
                _tk_delivered,
                tk,
            )
        preds[pos] = {
            "top_k": tk,
            # [O-59/C-3 2026-10-11 修补] 原实现 probabilities 由原始浮点直接 round 4 位，
            # 而 fused_probs 先 round 6 位 —— 复检恒等式对已舍到 6 位的值再舍 4 位，
            # 在第五位恰为 5 的边界会掉 1 个末位 => 构造性 ≤1e-4 残差，
            # 实测已触发 10 期（含 2026267/2026268）。改为双次舍入对齐：
            # 先舍到与 fused_probs 同为 5 位，再舍到 4 位 => 恒等式残差恒为 0。
            # 【2026-12-28】有 fused 时统一由派生 top_k 重算，口径与 top_k 同源。
            "probabilities": (
                _probs
                if _field_status != "unavailable"
                else [round(round(float(x), 5), 4) for x in p.get("probabilities", [])[:8]]
            ),
            # 【2026-12-28 P0】字段一致性留痕：ok / repaired / unavailable
            "top_k_delivered": _tk_delivered,
            "field_consistency": _field_status,
            "uncertainty": (
                round(float(p["uncertainty"]), 4)
                if isinstance(p.get("uncertainty"), (int, float))
                else None
            ),
            "weights_used": _to_jsonable(p.get("weights_used")),
            # 【A/C 增强】融合概率向量 + 逐模型Top-k，供保形校准与在线regret权重更新
            # [O-59/C-3 2026-10-11 修补] 精度 6 位 -> 5 位：第五位为 5 的边界概率
            # 降至 1/10。仍是保形校准/regret 所需的充分精度（模型原始概率分辨率
            # 远粗于 1e-5）。与上面 probabilities 的双次舍入同批改动。
            "fused_probs": [round(float(x), 5) for x in p.get("fused_probs", [])[:10]],
            # 【F4 口径统一 2026-09-20】逐模型候选统一 clamp 8 位：历史批次
            # （如 2026222 前后）曾落盘 top3，导致 by_model 口径与其余期不一致
            # （docs/audit/计算精度排查_20260920.md §7.4）。数字来源不变、仅截齐位数。
            "model_top_k": _to_jsonable({
                _mk: (list(_mv) if isinstance(_mv, (list, tuple)) else [])[:8]
                for _mk, _mv in (p.get("model_top_k") or {}).items()
            }),
            # 【P2-11 第十六轮 2026-12-03】保形覆盖集元数据透传：生产预测器
            # (enhanced_predictor) 已按 config 08-05 接线计算 conformal_set/coverage/
            # source（只写元数据不改 top_k/概率），但本写入方此前显式挑选字段时把
            # 这三个键丢弃 —— 影子观察 0 条留痕（实测 110 条归档 0 元数据，经验
            # 100026032"看似接线实际链路断"模式）。纯透传，来源缺失时写 None
            # 保持 schema 稳定；不改变任何预测行为。
            "conformal_set": _to_jsonable(p.get("conformal_set")),
            "conformal_coverage": (
                round(float(p["conformal_coverage"]), 4)
                if isinstance(p.get("conformal_coverage"), (int, float))
                else None
            ),
            "conformal_source": p.get("conformal_source"),
            # 【P2-12 第十七/二十一轮】三分量：优先透传 uncertainty_detail；
            # 归档源为 pre_sale_prediction（不含该字段）时，由纯函数从
            # fused_probs + model_top_k 重算，保证队列项 14 有样本。
            # 纯元数据，不改任何预测数值；缺失/异常写 None 保持 schema 稳定。
            "uncertainty_detail": _uncertainty_detail_for_position(p),
            # 【2026-12-20】无信号门控留痕：verdict/λ/ΔNLL/t + 门控前模型分布(p_model)。
            # 纯透传，不改任何既有字段；p_model 保证证据链不被门自身输出污染。
            "no_signal_gate": _to_jsonable(p.get("no_signal_gate")),
            # 【2026350】校准层留痕：no_skill / lambda_fit / lambda_effective 等。
            # 无技能期 λ_effective 上限 0.95，排序不再退化为数字升序（01234567）。
            "calibration": _calibration_meta_for_position(p),
            # 【2027-01-01 客户策略·和尾约束】逐位候选按和尾分布重加权的留痕：
            # applied / skill / tail_top1 / tail_top3 / tail_top5。纯透传，元数据登记表已登记。
            "sum_tail_constraint": _to_jsonable(p.get("sum_tail_constraint")),
        }

    # 【2026-10-06·防两份预测加固】同期覆盖前保留对账事实：send_report 若异常
    # 延迟到开奖后重跑，二次归档覆盖不得抹掉已写入的 reconciled/actual/hits
    # （对账字段是命中评估唯一事实源，覆盖即失真）。
    _old = arch.get(str(period))

    # 【R-3 2026-11-04】predicted_at / archived_at 双字段（语义见 docstring）：
    #   显式传入 > 保留本期既有值 > 当前时刻兜底。任一步异常都不得影响归档主流程。
    _now = datetime.now()
    _prev_predicted_at = None
    if isinstance(_old, dict):
        _prev = _old.get("predicted_at")
        if isinstance(_prev, str) and _prev.strip():
            _prev_predicted_at = _prev.strip()
    _explicit_raw = predicted_at.strip() if isinstance(predicted_at, str) else None
    # 【H-2-R3 2026-11-04】不可解析的显式值一律**拒绝**（等同未传），绝不写入
    # predicted_at。根因：tier① 一旦把 "not-a-time" 之类写进归档，该期此后的
    # `_prev_dt` 永远为 None ⇒ H-2 重跑覆盖守卫对该期**永久失效**（实测：污染后
    # 一次 06:18:53 重跑被直接采纳且无 WARNING）。也**不做"清洗后写入"**（截断取
    # 前 19 位等任何猜测都可能写错时间）—— 宁可不用，让流程回落到 tier②/tier③。
    _explicit_predicted_at = None
    if _explicit_raw:
        if _parse_iso_datetime(_explicit_raw) is not None:
            _explicit_predicted_at = _explicit_raw
        else:
            logger.warning(
                "[归档] 第%d期显式预测时刻 %r 不可解析(非 ISO) → 拒绝采用，"
                "未写入 predicted_at（回落「保留原值 / 当前时刻」）",
                period,
                _explicit_raw,
            )
    if _explicit_predicted_at:
        _predicted_at = _explicit_predicted_at
        # 【H-2 2026-11-04】重跑覆盖拦截：显式值比已归档值**晚**超过阈值 ⇒ 判定为重跑
        # 覆盖（新产物时间冒充原始预测时间），保留原值。只有"显式 + 已有原值"才校验，
        # tier③（首次归档）与纯 tier②（未传值）完全不受影响。
        # 不采纳的分支一律 WARNING 留痕；时间比较不可用则沿用旧行为（显式优先）。
        if _prev_predicted_at:
            _explicit_dt = _parse_iso_datetime(_explicit_predicted_at)
            _prev_dt = _parse_iso_datetime(_prev_predicted_at)
            _delta_s = (
                _seconds_between(_explicit_dt, _prev_dt)
                if (_explicit_dt is not None and _prev_dt is not None)
                else None
            )
            if _delta_s is None:
                logger.debug(
                    "[归档] 第%d期 predicted_at 时间比较不可用(显式=%s, 已归档=%s) → 沿用显式值",
                    period,
                    _explicit_predicted_at,
                    _prev_predicted_at,
                )
            elif _delta_s > PREDICTED_AT_REWIND_TOLERANCE_S:
                logger.warning(
                    "[归档] 第%d期显式预测时刻 %s 晚于已归档 %s 达 %.1f 分钟(>阈值 %ds) "
                    "→ 判定为重跑覆盖，保留原值",
                    period,
                    _explicit_predicted_at,
                    _prev_predicted_at,
                    _delta_s / 60.0,
                    PREDICTED_AT_REWIND_TOLERANCE_S,
                )
                _predicted_at = _prev_predicted_at
    elif _prev_predicted_at:
        _predicted_at = _prev_predicted_at
        logger.info(
            "[归档] 第%d期重复归档，保留原始 predicted_at=%s（仅更新 archived_at）",
            period,
            _prev_predicted_at,
        )
    else:
        _predicted_at = _now.isoformat(timespec="seconds")

    rec = {
        "period": period,
        "predicted_at": _predicted_at,
        # 本次落盘时刻：永远更新，用于区分"预测时间"与"归档时间"
        "archived_at": _now.isoformat(timespec="seconds"),
        "source": source,
        "strategy": strategy,  # 真实逐期策略(预测时适配器选定的最优策略);None=未记录
        "predictions": preds,
        "analysis_data": _to_jsonable(analysis_data),
        "model_info": _to_jsonable(model_info or {}),
        "training_info": _with_param_snapshot(training_info),
        "reconciled": False,
        "actual": None,
        "hits": None,
        "reconciled_at": None,
    }
    if _old is not None and _old.get("reconciled"):
        rec["reconciled"] = _old.get("reconciled")
        rec["actual"] = _old.get("actual")
        rec["hits"] = _old.get("hits")
        rec["reconciled_at"] = _old.get("reconciled_at")
        logger.warning(
            "[归档] 第%d期已对账，二次归档(来源=%s)覆盖预测内容但保留对账字段",
            period,
            source,
        )

    arch[str(period)] = rec
    _saved = _save_archive(arch)
    if _saved is not True:
        # 落盘未通过读回校验 → 必须可见（调用方防御式捕获并告警）：
        # 静默丢期正是 2026320–2026324 缺口长期未被发现的根因。
        logger.error("[归档] 第%d期写入未通过读回校验(返回 %r)", period, _saved)
        raise RuntimeError(f"第{period}期归档写入未通过读回校验: {_saved!r}")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    html = render_prediction_doc(rec)
    (REPORTS_DIR / f"prediction_{period}.html").write_text(html, encoding="utf-8")
    if email_html:
        (REPORTS_DIR / f"email_{period}.html").write_text(email_html, encoding="utf-8")
    return rec


# ─────────────────────────────────────────────
# 1b. 幂等归档入口（O-25 P1 2026-09-28）
# ─────────────────────────────────────────────
def archive_prediction_if_absent(
    period,
    predictions,
    analysis_data=None,
    email_html=None,
    model_info=None,
    training_info=None,
    source="email",
    strategy=None,
    predicted_at=None,
):
    """幂等归档：该期已在台账中则跳过（DEBUG 留痕），否则委托 save_prediction 落盘。

    背景（O-25 根因 2026-09-28）：唯一归档点原在 send_report 内，周期在
    final_prediction 之后、send_report 之前中断时，预测永不入库 → 目标期号被
    下一周期按「最新已开奖期+1」推进而永久跳过 → 台账断号。本入口供
    final_prediction 产出后提前调用；send_report 原位置的 save_prediction
    调用保留（用完整邮件信息覆盖同一条记录，语义不变），本入口的
    「已存在即跳过」使二次调用无害。

    Returns:
        {"action": "archived"|"skipped", "rec": rec|None}
        绝不抛异常（写盘失败降级为 {"action": "failed", "error": ...}）。
    """
    try:
        period = int(period)
        arch = _load_archive()
        if str(period) in arch:
            logger.debug(
                f"[归档] 第{period}期已存在台账，跳过重复归档（幂等保护）"
            )
            return {"action": "skipped", "rec": None}
        rec = save_prediction(
            period=period,
            predictions=predictions,
            analysis_data=analysis_data,
            email_html=email_html,
            model_info=model_info,
            training_info=training_info,
            source=source,
            strategy=strategy,
            # 【R-3 2026-11-04】透传原始预测时刻（不传则沿用 save_prediction 的三档推导）
            predicted_at=predicted_at,
        )
        return {"action": "archived", "rec": rec}
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象），绝不影响调用方
        logger.warning(f"[归档] 幂等归档失败(不影响调用方): {e!r}")
        return {"action": "failed", "rec": None, "error": repr(e)}


# ─────────────────────────────────────────────
# 2. 对账(次日 data_fetch 后调用)
# ─────────────────────────────────────────────
# 【2026-12-08】已解释/待查的历史内部空洞基线。低于归档最大期的空洞若在此集合内：
# 仅 INFO 计数；不在集合内的"新增空洞"才 WARNING 告警——避免固定历史空洞每天刷屏、
# 淹没真正的新缺口。清理或确认合法后必须从本集合删除（队列项 23）；禁止把新空洞
# 直接加进来"消音"（加基线需在分析文档记录原因与日期）。
_KNOWN_ARCHIVE_HOLES = frozenset({
    2026190, 2026202, 2026203, 2026224, 2026233,  # 历史空洞，待查（队列项 23）
    2026320, 2026321, 2026322, 2026323, 2026324,  # 2026-12-04 git restore 回滚永久丢失
})


def _draw_days_in_year(year: int) -> int:
    """该年按开奖日历的开奖日总数（跨年枚举用）；日历不可用时返回 0。"""
    try:
        from datetime import date as _date

        from src.core.adaptive.period_calendar import seq_within_year

        return int(seq_within_year(_date(int(year), 12, 31)))
    except Exception:
        return 0


def iter_canonical_periods(lo: int, hi: int, present=()):
    """枚举 [lo, hi] 内**按 YYYYNNN 规则可能存在的期号**（跨年不连续）。

    【跨年重置 2026-12-31】期号年内序号跨年归零（2026351 → 2027001），旧实现
    直接 ``range(lo, hi+1)`` 会在跨年处臆造 2026352…2027000 共 649 个不存在的
    "空洞"，令归档断号闸门在每年首期误报 649 个新增内部断号并 fail 对账任务。
    规则：逐年枚举；跨年后从 001 起；中间年份上限取「已观测最大序号」与
    「开奖日历年内开奖日总数」的较大者；末年份到 hi 的序号止，绝不臆造。
    """
    try:
        lo_i, hi_i = int(lo), int(hi)
    except (TypeError, ValueError):
        return
    if hi_i < lo_i:
        return
    max_seq: dict[int, int] = {}
    for p in present or ():
        try:
            y, s = divmod(int(p), 1000)
        except (TypeError, ValueError):
            continue
        if s > max_seq.get(y, 0):
            max_seq[y] = s
    y_lo, s_lo = divmod(lo_i, 1000)
    y_hi, s_hi = divmod(hi_i, 1000)
    for y in range(y_lo, y_hi + 1):
        start_s = s_lo if y == y_lo else 1
        if y == y_hi:
            end_s = s_hi
        else:
            end_s = max(max_seq.get(y, 0), _draw_days_in_year(y))
        if end_s < start_s:
            continue
        for s in range(start_s, end_s + 1):
            yield y * 1000 + s


def check_archive_gap(arch, latest_prediction_period=None, processed_max_period=None):
    """校验归档未断号：**最新预测期号 − 归档最大期号 ≤ 1**，且最新预测期在档。

    Args:
        arch: 归档字典（键=期号字符串）。
        latest_prediction_period: 日循环最近一次产出的预测目标期号（int/str/None）。
            为 None 时无法校验，返回 ``ok=True`` 并注明 reason（不静默，可审计）。
        processed_max_period: 【2026-12-28 观测审计 P0】已开奖数据上界
            （``data/processed`` 末行期号）。当 ``latest_prediction_period`` 为 None
            （冷启动首轮、预测产物缺失）时用它做上界：归档应至少覆盖到已开奖期，
            否则 ``ok=False``。旧实现无此参数 ⇒ 冷启动必漏检 28 期断号。

    Returns:
        dict::
            {
              "ok": bool,
              "latest_prediction_period": int|None,
              "archive_max_period": int|None,
              "gap": int|None,           # latest − archive_max
              "missing": [int, ...],     # 尾部缺口期号（已排序，最多 1000 条）
              "internal_missing": [int, ...],  # 低于最大期的内部空洞（只报告不 fail）
              "new_internal_missing": [int, ...],  # 不在已知基线内的新增空洞（WARNING）
              "reason": str,
            }

    背景（2026-12-06 客户令）：云端 AI 自产 2026323/2026324 预测未入归档，系统
    从未发现。本函数是"每轮对账"的断号闸门：最新预测期若领先归档最大期超过 1，
    或最新预测期本身缺失，则 ``ok=False``，由调用方 fail 任务（不得静默跳过）。
    """
    result = {
        "ok": True,
        "latest_prediction_period": None,
        "archive_max_period": None,
        "gap": None,
        "missing": [],
        "internal_missing": [],
        "new_internal_missing": [],
        "reason": "",
    }
    try:
        periods = sorted({int(k) for k in (arch or {}) if str(k).isdigit()})
        if not periods:
            result["ok"] = False
            result["reason"] = "归档为空"
            return result
        archive_max = periods[-1]
        result["archive_max_period"] = archive_max
        if latest_prediction_period is None:
            if processed_max_period is None:
                result["reason"] = "未提供最新预测期号，跳过断号校验"
                return result
            # 【2026-12-28 冷启动兜底】用已开奖数据上界做断号检查：归档最大期
            # 落后于已开奖期即缺预测（2026320–2026347 类尾部断号可在首轮发现）。
            latest = int(processed_max_period)
            result["latest_prediction_period"] = latest
            result["upper_bound_source"] = "processed"
            result["gap"] = latest - archive_max
            _pset = set(periods)
            missing = [
                p
                for p in iter_canonical_periods(archive_max + 1, latest, _pset)
                if p not in _pset
            ]
            result["missing"] = missing[:1000]
            if missing:
                result["ok"] = False
                result["reason"] = (
                    f"冷启动断号检查：已开奖至 {latest}，归档最大期 {archive_max}，"
                    f"缺 {len(missing)} 期预测"
                )
            else:
                result["reason"] = (
                    f"冷启动断号检查通过：归档最大期 {archive_max} ≥ 已开奖上界 {latest}"
                )
            return result

        latest = int(latest_prediction_period)
        result["latest_prediction_period"] = latest
        result["gap"] = latest - archive_max
        present = set(periods)
        # 【2026-12-07】内部断号：低于归档最大期的空洞。原闸门只看尾部，
        # 2026320–2026324 这类"被更晚期次掩盖"的缺口会漏检（实测当前归档有 10 个
        # 内部空洞仍返回 ok=True）。这里只报告不 fail：历史已存在若干待查空洞，
        # 直接 fail 会阻断日循环；由调用方 WARNING 留痕，待清理后再评估是否升级。
        result["internal_missing"] = [
            p
            for p in iter_canonical_periods(periods[0], archive_max - 1, present)
            if p not in present
        ][:1000]
        # 【2026-12-08】已知历史基线之外的"新增空洞"才告警，避免固定 10 个历史空洞
        # 每天刷 WARNING、淹没真正的新缺口（如未来再出现 2026330 这类遗漏）。
        result["new_internal_missing"] = [
            p for p in result["internal_missing"] if p not in _KNOWN_ARCHIVE_HOLES
        ]

        if latest - archive_max > 1:
            result["ok"] = False
            # 上限 1000，避免异常期号导致超大列表
            missing = [
                p
                for p in iter_canonical_periods(archive_max + 1, latest, present)
                if p not in present
            ]
            result["missing"] = missing[:1000]
            result["reason"] = (
                f"最新预测期 {latest} 领先归档最大期 {archive_max} 达 {latest - archive_max} 期"
            )
        elif latest - archive_max < 0 and latest not in present:
            # 归档最大期已超过最新预测期，但最新预测期本身缺失（内部断号）
            result["ok"] = False
            result["missing"] = [latest]
            result["reason"] = f"最新预测期 {latest} 不在归档中"
    except Exception as e:  # 校验失败必须显式失败，不得静默放行
        result["ok"] = False
        result["reason"] = f"断号校验异常: {e!r}"
    return result


def audit_archive_continuity(processed_csv=None, latest_prediction_period=None, out_path=None):
    """归档连续性只读体检：以已开奖数据上界兜底，产出 JSON（供预测后立即调用）。

    【2026-12-28 观测审计 P0】原对账在预测之前（23:14 vs 03:20），新一期归档
    之后本轮不再检查 ⇒ 尾部 28 期断号无人发现。本函数在预测落盘后立即跑一次，
    结果写 ``logs/archive_continuity.json``；失败只返回 not ok，不抛错。
    """
    result = {"ok": False, "checked_at": datetime.now().isoformat(timespec="seconds")}
    try:
        arch = _load_archive()
        processed_max = None
        if processed_csv is not None:
            import pandas as pd

            df = pd.read_csv(processed_csv, usecols=["period"])
            if len(df):
                processed_max = int(df["period"].max())
        gap = check_archive_gap(
            arch,
            latest_prediction_period,
            processed_max_period=processed_max,
        )
        result.update(gap)
        result["processed_max_period"] = processed_max
        result["archive_entries"] = len(arch)
    except Exception as e:  # 体检失败必须可见，但不阻断主链
        result["reason"] = f"连续性体检异常: {e!r}"
    if out_path is not None:
        try:
            _p = Path(out_path)
            _p.parent.mkdir(parents=True, exist_ok=True)
            _p.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as e:
            logger.warning("[归档] 连续性体检结果落盘失败: %s", e)
    return result


# ─────────────────────────────────────────────
# 2a. 预测稳定性审计（2026-12-08 客户令：自主补齐检测机制）
# ─────────────────────────────────────────────
# 背景：十位 Top8 曾连续 4 期使用同一集合（仅顺序变化），十位 BSTS 排名连续 58 期
# 不变；既有退化守卫只看 KL 近均匀，没有检查"用户直接看到的候选集合是否长期不变"。
# 本审计把这类结果合理性异常变成每日可观测信号：只报告/告警，不改预测、不阻断对账。
STABILITY_MODEL_NAMES = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
TOP8_SET_STREAK_ALERT = 3       # 同一 Top8 集合连续 >=3 期：告警
MODEL_RANK_STREAK_ALERT = 10    # 同一底模完整排名连续 >=10 期：告警


def _terminal_repeat_streak(values):
    """返回序列末尾与最新值连续相同的期数（最新值缺失时返回 0）。"""
    if not values:
        return 0
    latest = values[-1]
    if latest is None or latest == () or latest == []:
        return 0
    streak = 1
    for i in range(len(values) - 1, 0, -1):
        prev = values[i - 1]
        if prev is None or prev == () or prev == [] or values[i] != prev:
            break
        streak += 1
    return streak


def _distribution_stats(fused_probs):
    """返回 (KL vs 均匀分布, Top8 边界 margin)；输入非 10 维有效概率时返回 (None, None)。"""
    import math

    try:
        p = [float(v) for v in fused_probs]
    except (TypeError, ValueError):
        return None, None
    if len(p) != 10 or any(not math.isfinite(v) for v in p):
        return None, None
    total = sum(p)
    if total <= 0:
        return None, None
    p = [max(v, 1e-12) / total for v in p]
    kl = sum(v * math.log(v / 0.1) for v in p)
    ordered = sorted(p, reverse=True)
    return kl, ordered[7] - ordered[8]


def build_stability_audit(arch=None, write=True):
    """审计 Top8 集合重复、底模排名恒定与融合概率退化。

    Args:
        arch: 归档字典；None 时读取 ``ARCHIVE_JSON``。
        write: 是否写 ``data/archive/stability_report.json``（单测可关闭）。

    Returns:
        dict: 每位置 streak/KL/边界 margin + alerts。告警阈值只用于提示，
        不改变预测数值，也不应被当作命中率证据。
    """
    arch = _load_archive() if arch is None else arch
    periods = sorted((int(k) for k in arch if str(k).isdigit()))
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "n_periods": len(periods),
        "latest_period": periods[-1] if periods else None,
        "thresholds": {
            "top8_set_streak": TOP8_SET_STREAK_ALERT,
            "model_rank_streak": MODEL_RANK_STREAK_ALERT,
        },
        "positions": {},
        "alerts": [],
        "summary": {},
    }
    for pos in POSITIONS:
        records = [arch[str(p)].get("predictions", {}).get(pos) or {} for p in periods]
        top8_sets = [tuple(sorted((r.get("top_k") or [])[:8])) for r in records]
        set_streak = _terminal_repeat_streak(top8_sets)
        kl, margin = _distribution_stats(records[-1].get("fused_probs")) if records else (None, None)
        pos_info = {
            "latest_top8": list((records[-1].get("top_k") or [])[:8]) if records else [],
            "latest_set": list(top8_sets[-1]) if top8_sets else [],
            "top8_set_streak": set_streak,
            "kl_uniform": kl,
            "near_uniform": kl is not None and kl < 0.01,
            "top8_boundary_margin": margin,
            "models": {},
        }
        if set_streak >= TOP8_SET_STREAK_ALERT:
            report["alerts"].append({
                "type": "top8_set_repeat",
                "position": pos,
                "streak": set_streak,
                "set": list(top8_sets[-1]),
                "message": f"{POS_NAMES[pos]} Top8 集合已连续 {set_streak} 期不变（仅排序变化）",
            })
        for model in STABILITY_MODEL_NAMES:
            rankings = [
                tuple((r.get("model_top_k") or {}).get(model) or []) for r in records
            ]
            streak = _terminal_repeat_streak(rankings)
            pos_info["models"][model] = {
                "same_rank_streak": streak,
                "constant_alert": streak >= MODEL_RANK_STREAK_ALERT,
            }
            if streak >= MODEL_RANK_STREAK_ALERT:
                report["alerts"].append({
                    "type": "model_rank_constant",
                    "position": pos,
                    "model": model,
                    "streak": streak,
                    "message": f"{POS_NAMES[pos]} {model} 排名已连续 {streak} 期完全不变",
                })
        report["positions"][pos] = pos_info

    report["summary"] = {
        "alert_count": len(report["alerts"]),
        "top8_repeat_positions": [
            a["position"] for a in report["alerts"] if a["type"] == "top8_set_repeat"
        ],
        "constant_model_rankings": [
            f"{a['position']}:{a['model']}"
            for a in report["alerts"] if a["type"] == "model_rank_constant"
        ],
    }
    if write:
        try:
            ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
            STABILITY_JSON.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as e:  # 旁路报告失败不得影响对账主链
            logger.warning(f"[稳定性审计] 报告写盘失败(不影响主链): {e!r}")
    return report


def should_fail_reconcile(summary):
    """对账完成后是否应判定为失败。

    失败条件：① 尾部断号（``gap_ok=False``）；② 出现**新增**内部断号
    （``new_internal_gaps`` 非空，不在 ``_KNOWN_ARCHIVE_HOLES`` 基线内）。
    已知历史空洞不触发失败——2026-12-10 已核实 10 个空洞全部存在于原始历史，
    均为真实永久丢失，故登记为基线；新增空洞必须显式失败，不得只 WARNING。
    """
    if not isinstance(summary, dict):
        return False
    if not summary.get("gap_ok", True):
        return True
    return bool(summary.get("new_internal_gaps"))


def reconcile_all(processed_csv, latest_prediction_period=None, processed_max_period=None):
    """按计划号查真实开奖, 对已归档但未对账的预测计算每位置 top8/5/3 命中。

    Args:
        processed_csv: 已处理数据 CSV（含 period/wan/qian/bai/shi/ge）。
        latest_prediction_period: 日循环最近一次产出的预测目标期号；用于断号校验
            （见 :func:`check_archive_gap`）。None 时跳过该项校验。
        processed_max_period: 未显式给出时自动从 ``processed_csv`` 末行期号取得，
            供冷启动（无预测产物）场景做断号兜底（2026-12-28 观测审计 P0）。

    Returns: {"reconciled":n, "pending":n, "total":n, "gap_ok":bool, "gap":{...}}
    """
    import pandas as pd

    df = pd.read_csv(processed_csv)
    df["period"] = df["period"].astype(int)
    actual_map = {
        int(r["period"]): {pos: int(r[pos]) for pos in POSITIONS} for _, r in df.iterrows()
    }
    if processed_max_period is None and len(df):
        processed_max_period = int(df["period"].max())

    arch = _load_archive()
    reconciled = 0
    pending = 0
    for key, rec in arch.items():
        if rec.get("reconciled"):
            continue
        per = rec.get("period")
        if per in actual_map:
            actual = actual_map[per]
            preds = rec.get("predictions", {})
            hits = {}
            for pos in POSITIONS:
                tk = preds.get(pos, {}).get("top_k", [])
                av = actual[pos]
                hits[pos] = {
                    "top8": int(av in tk[:8]),
                    "top5": int(av in tk[:5]),
                    "top3": int(av in tk[:3]),
                }
            rec["actual"] = actual
            rec["hits"] = hits
            rec["reconciled"] = True
            rec["reconciled_at"] = datetime.now().isoformat(timespec="seconds")
            # 【对账有效性 2026-11-07】盘前/回溯补录单一判据，消费者按 valid 过滤。
            rec["reconciliation"] = reconciliation_validity(rec)
            reconciled += 1
            html = render_prediction_doc(rec)
            (REPORTS_DIR / f"prediction_{per}.html").write_text(html, encoding="utf-8")
        else:
            pending += 1

    _save_archive(arch)

    # 【A/C/E 增强】对账完成后防御式更新保形校准 / regret权重 / 漂移熔断评估
    # 任何异常仅告警，绝不影响归档主链。仅当配置开启对应开关时才执行。
    try:
        from src.core.models.prediction_enhancements_config import load_cfg as _enh

        _cfg = _enh()
        if (
            _cfg.get("conformal_enabled")
            or _cfg.get("regret_enabled")
            or _cfg.get("drift_enabled")
            or _cfg.get("feature_discovery_enabled")
        ):
            _run_enhancement_updates(ARCHIVE_JSON, _cfg)
    except Exception as _ue:
        logger.warning(f"[归档] 增强更新失败(不影响主链): {_ue}")

    # 【2026-12-06 客户令】断号闸门：最新预测期 − 归档最大期 ≤ 1，否则显式失败信号。
    # 只计算并返回，由调用方（task_reconcile_archive）决定 fail；不得静默跳过。
    gap = check_archive_gap(
        arch,
        latest_prediction_period,
        processed_max_period=processed_max_period,
    )
    if not gap["ok"]:
        logger.error(
            "[对账归档] 归档断号: %s (missing=%s)",
            gap["reason"],
            gap["missing"][:20],
        )
    if gap.get("new_internal_missing"):
        logger.warning(
            "[对账归档] 新增归档内部断号 %d 期（不在已知基线，需登记/回补）: %s",
            len(gap["new_internal_missing"]),
            gap["new_internal_missing"][:20],
        )
    elif gap.get("internal_missing"):
        # 全部为已登记的历史空洞：仅 INFO，不刷 WARNING。
        logger.info(
            "[对账归档] 归档内部断号 %d 期均为已知基线（见 _KNOWN_ARCHIVE_HOLES）",
            len(gap["internal_missing"]),
        )

    # 【2026-12-08】结果合理性检测：候选集合/底模排名长期不变必须可见。
    # 只告警、不 fail：稳定性异常是模型改进信号，不应阻断开奖对账与交付。
    try:
        stability = build_stability_audit(arch)
        for alert in stability["alerts"][:20]:
            logger.warning("[稳定性审计] %s", alert["message"])
        if stability["summary"]["alert_count"] > 20:
            logger.warning(
                "[稳定性审计] 其余 %d 条告警见 %s",
                stability["summary"]["alert_count"] - 20,
                STABILITY_JSON,
            )
    except Exception as _se:  # 检测失败不得影响对账主链，但必须留痕
        logger.warning(f"[稳定性审计] 执行失败(不影响主链): {_se!r}")
        stability = {"error": repr(_se), "alerts": [], "summary": {"alert_count": None}}

    return {
        "reconciled": reconciled,
        "pending": pending,
        "total": len(arch),
        "gap_ok": gap["ok"],
        "gap": gap,
        "gaps": gap["missing"],
        "internal_gaps": gap.get("internal_missing", []),
        "new_internal_gaps": gap.get("new_internal_missing", []),
        "stability": stability,
    }


# ─────────────────────────────────────────────
# 2b. 增强更新（A 保形 / C 在线regret权重 / E 漂移熔断）
# ─────────────────────────────────────────────
def _run_enhancement_updates(archive_json, cfg):
    """对账后按配置防御式触发三项增强更新。"""
    from src.core.models.prediction_enhancements_config import load_cfg as _enh

    cfg = cfg or _enh()

    if cfg.get("conformal_enabled"):
        try:
            from src.core.models.conformal_set_builder import (
                update_calibration_from_archive,
            )

            _r = update_calibration_from_archive(
                archive_json,
                window=int(cfg.get("conformal_cal_window", 150)),
                target_coverage=float(cfg.get("conformal_target_coverage", 0.85)),
            )
            logger.info(f"[增强] 保形校准更新: {_r}")
        except Exception as _e:
            logger.warning(f"[增强] 保形校准更新失败: {_e}")

    if cfg.get("regret_enabled"):
        try:
            from src.core.models.online_regret_weights import update_from_archive

            _r = update_from_archive(
                archive_json,
                window=int(cfg.get("regret_window", 60)),
                eta=float(cfg.get("regret_eta", 0.10)),
                floor=float(cfg.get("regret_floor", 0.05)),
                forgetting=float(cfg.get("regret_forgetting", 0.95)),
                min_periods=int(cfg.get("regret_min_periods", 10)),
            )
            logger.info(f"[增强] regret权重更新: {_r}")
        except Exception as _e:
            logger.warning(f"[增强] regret权重更新失败: {_e}")

    if cfg.get("drift_enabled"):
        try:
            from src.core.monitor.calibration_drift_guard import evaluate as _eval_drift

            _conf_state = None
            try:
                from src.core.models.conformal_set_builder import load_state as _cs

                _conf_state = _cs()
            except Exception:
                _conf_state = None
            _r = _eval_drift(
                archive_json,
                window=int(cfg.get("drift_window", 60)),
                expected_coverage=float(cfg.get("drift_expected_coverage", 0.80)),
                coverage_tolerance=float(cfg.get("drift_coverage_tolerance", 0.10)),
                ece_threshold=float(cfg.get("drift_ece_threshold", 0.05)),
                min_periods=int(cfg.get("drift_min_periods", 15)),
                conformal_state=_conf_state,
                warn_ece=float(cfg["drift_warn_ece"]) if cfg.get("drift_warn_ece") is not None else None,
                warn_coverage_floor=(
                    float(cfg["drift_warn_coverage_floor"])
                    if cfg.get("drift_warn_coverage_floor") is not None
                    else None
                ),
            )
            logger.info(
                f"[增强] 漂移熔断评估: halt={_r.get('halt')} warning={_r.get('warning')} "
                f"reasons={_r.get('reasons')} warnings={_r.get('warnings')}"
            )
        except Exception as _e:
            logger.warning(f"[增强] 漂移熔断评估失败: {_e}")

    # 【F 周级自动特征发现】默认关闭；开启后每周跑一次，结果仅落盘审阅，不自动接入预测。
    if cfg.get("feature_discovery_enabled"):
        try:
            _run_weekly_feature_discovery(cfg)
        except Exception as _e:
            logger.warning(f"[增强] 周级特征发现失败(不影响主链): {_e}")


# ─────────────────────────────────────────────
# 2c. 周级自动特征发现（低频，默认关闭；第九轮 2026-12-03 接入主链）
# ─────────────────────────────────────────────
_FEATURE_DISCOVERY_LOCK = "feature_discovery_last_run.json"


def _fd_last_run_path() -> Path:
    return ROOT / "logs" / _FEATURE_DISCOVERY_LOCK


def _fd_should_run(interval_days: int) -> bool:
    """距上次成功运行不足 interval_days 则跳过；缺锁/损坏视为应运行。"""
    p = _fd_last_run_path()
    if not p.exists():
        return True
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
        ts = float(rec.get("ts", 0))
        now = datetime.now(timezone.utc).timestamp()
        return (now - ts) >= interval_days * 86400
    except Exception:
        return True


def _fd_mark_run(period: str) -> None:
    p = _fd_last_run_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps({"period": str(period), "ts": datetime.now(timezone.utc).timestamp()}),
            encoding="utf-8",
        )
    except Exception as _we:
        logger.warning(f"[增强] 特征发现去重锁写入失败(非阻断): {_we}")


def _run_weekly_feature_discovery(cfg):
    """低频触发自动特征发现：周期去重 + 历史量门槛 + 候选上限控预算。

    结果仅通过 auto_feature_learner 落盘（mask_discovery/invalid_features state），
    不自动接入生产预测——需人工审阅三门结果后再决定启用，避免伪信号上线。
    """
    interval = int(cfg.get("feature_discovery_week_interval_days", 7))
    if not _fd_should_run(interval):
        logger.info(f"[增强] 特征发现距上次运行不足 {interval} 天，跳过")
        return

    import pandas as pd

    from src.core.adaptive.pl5_morphology_features import _load_history
    from src.core.features.auto_feature_learner import run_auto_feature_discovery

    history = _load_history()
    periods = sorted(history)
    min_hist = int(cfg.get("feature_discovery_min_history", 800))
    if len(periods) < min_hist:
        logger.info(f"[增强] 特征发现历史不足 {len(periods)}<{min_hist}，跳过")
        return

    df = pd.DataFrame([{"period": p, **history[p]} for p in periods])
    base_feature_cols = list(POSITIONS)
    y_by_pos = {pos: df[pos].astype(int) for pos in POSITIONS}

    max_cand = int(cfg.get("feature_discovery_max_candidates", 200))
    # 【P2-10 第十三轮 2026-12-03 契约修复】run_auto_feature_discovery 签名只接受
    # df / y_by_pos / base_feature_cols / write_discoveries / max_candidates；旧调用点
    # 传入的 positions= / target_top_k= 是函数从未实现的参数——开启
    # feature_discovery_enabled 后会抛 TypeError 并被外层 try/except 吞掉，
    # 特征发现静默永不落盘证据（经验 100026032：信号不触发先查契约一致性）。删除非法 kwargs。
    results = run_auto_feature_discovery(
        df,
        y_by_pos,
        base_feature_cols,
        max_candidates=max_cand,
    )
    n_total = len(results)
    n_passed = sum(1 for r in results if getattr(r, "passed", False))
    logger.info(
        f"[增强] 周级特征发现完成: 候选 {n_total} 通过 {n_passed}（结果已落盘, 不自动接入预测）"
    )
    _fd_mark_run(str(periods[-1]))


# ─────────────────────────────────────────────
# 3. 审计(优化时调用)
# ─────────────────────────────────────────────
def analyze_root_cause(pos, d):
    """对单位置给出根因 + 优化建议。d={n,top8,top5,top3}。"""
    t8, t5, t3 = d["top8"], d["top5"], d["top3"]

    if t8 is None:
        return {
            "level": "未知",
            "causes": ["样本不足"],
            "suggestions": ["积累更多已对账期数(≥20期)后再判定"],
        }

    # ① Top8 = 基数核验门
    if t8 < HIT_BASELINE["top8"] - 0.05:
        level = "严重"
        notes = [
            f"Top8命中率 {t8:.1%} 显著低于 i.i.d. 基线 {HIT_BASELINE['top8']:.0%}："
            f"模型连'覆盖正确数字'都未达标, 疑似该位置特征工程或集成权重系统性失效。"
        ]
        suggestions = [
            "检查该位置特征(奇偶/大小/冷热/跨位置转移)",
            "复核该位置集成模型权重(stacking/hmm/copula/mamba/itransformer)",
            "考虑位置专属正则化或定向重训练",
        ]
    elif t8 < HIT_BASELINE["top8"]:
        level = "轻度"
        notes = [
            f"Top8命中率 {t8:.1%} 略低于 i.i.d. 基线 {HIT_BASELINE['top8']:.0%}, "
            f"落在随机波动范围内, 暂不构成问题。"
        ]
        suggestions = ["持续观察, 待 ≥30 期后再判定是否系统性偏低"]
    else:
        # ② Top8 达标 -> 看排序能力(Top5/Top3)
        if (t5 or 0) < HIT_BASELINE["top5"] - 0.05 or (t3 or 0) < HIT_BASELINE["top3"] - 0.05:
            level = "中等(排序技能弱)"
            notes = [
                f"Top8 达标({t8:.1%}), 但 Top5 {t5:.1%} / Top3 {t3:.1%} 明显偏低: "
                f"模型能'覆盖'正确数字, 却无法把它排到前列 → 概率校准/排序能力不足。"
            ]
            suggestions = [
                "做概率校准(Platt/等温/Bayesian Quantification)",
                "重新平衡 6 模型融合权重",
                "启用置信度门控投注以降成本(纯 i.i.d. 下仅省成本, 需奖池赔率才显增益)",
            ]
        else:
            level = "健康"
            notes = ["Top8/5/3 均达/超 i.i.d. 基线, 该位置预测健康。"]
            suggestions = [
                "维持现状; 各位置已达/超无信息基线, 但**不等于已到顶**: "
                "精度提升仍可沿 参数/融合口径/特征子集 三个方向继续验证"
            ]

    return {"level": level, "causes": notes, "suggestions": suggestions}


def build_audit(window=None, min_periods=5):
    """生成位置达成率审计。对比顺序: Top8(基数) → Top5 → Top3。

    Returns: report 字典
    """
    arch = _load_archive()
    recs = [r for r in arch.values() if r.get("reconciled") and r.get("hits")]
    recs.sort(key=lambda r: r["period"])
    if window:
        recs = recs[-window:]
    n = len(recs)

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": window,
        "n_reconciled": n,
        "hit_baseline": HIT_BASELINE,
        "target": TARGET,
        "positions": {},
        "best_position": None,
        "worst_position": None,
        "root_causes": {},
        "verdict": None,
        "recent_records": [],
    }

    per_pos = {}
    for pos in POSITIONS:
        t8 = t5 = t3 = 0
        for r in recs:
            h = r["hits"][pos]
            t8 += h["top8"]
            t5 += h["top5"]
            t3 += h["top3"]
        per_pos[pos] = {
            "n": n,
            "top8": round(t8 / n, 4) if n else None,
            "top5": round(t5 / n, 4) if n else None,
            "top3": round(t3 / n, 4) if n else None,
        }
    report["positions"] = per_pos

    if n >= 1:

        def score(p):
            d = per_pos[p]
            return (d["top8"] or 0, d["top5"] or 0, d["top3"] or 0)

        ordered = sorted(POSITIONS, key=score, reverse=True)
        report["best_position"] = ordered[0]
        report["worst_position"] = ordered[-1]
        for pos in POSITIONS:
            report["root_causes"][pos] = analyze_root_cause(pos, per_pos[pos])
        report["verdict"] = _build_verdict(per_pos, n, min_periods)

    # 最近已对账记录(用于趋势表)
    for r in recs[-30:]:
        report["recent_records"].append(
            {
                "period": r["period"],
                "actual": r.get("actual"),
                "hits": r.get("hits"),
            }
        )

    # 落盘
    html = render_audit_report(report)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    AUDIT_HTML.write_text(html, encoding="utf-8")
    AUDIT_JSON.write_text(
        json.dumps(_to_jsonable(report), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report


def _build_verdict(per_pos, n, min_periods):
    if n < min_periods:
        return (
            f"已对账 {n} 期, 样本不足(建议≥{min_periods}期)暂不下结论; "
            f"系统已从本期起自动归档每日预测, 积累后即可稳定审计。"
        )
    lines = []
    worst = min(
        POSITIONS,
        key=lambda p: (per_pos[p]["top8"] or 0, per_pos[p]["top5"] or 0, per_pos[p]["top3"] or 0),
    )
    best = max(
        POSITIONS,
        key=lambda p: (per_pos[p]["top8"] or 0, per_pos[p]["top5"] or 0, per_pos[p]["top3"] or 0),
    )
    lines.append(
        f"共 {n} 期已对账。以 Top8 为基数核验: "
        f"最强={POS_NAMES[best]}(Top8 {per_pos[best]['top8']:.1%}), "
        f"最弱={POS_NAMES[worst]}(Top8 {per_pos[worst]['top8']:.1%})。"
    )
    # 是否整体触顶
    all_ok = all((per_pos[p]["top8"] or 0) >= HIT_BASELINE["top8"] - 0.02 for p in POSITIONS)
    if all_ok:
        lines.append(
            "各位置 Top8 均达/近 i.i.d. 基线 0.80, 整体已触随机基线; "
            "精度层面无系统性短板, 优化重心应转向【成本/奖金结构】(门控投注/覆盖优化)。"
        )
    else:
        lines.append("存在 Top8 低于基线的位置, 属可优化短板, 见下方根因与建议。")
    return " ".join(lines)


# ─────────────────────────────────────────────
# 渲染
# ─────────────────────────────────────────────
CSS = """
* { box-sizing: border-box; }
body { font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
       margin: 0; padding: 24px; color: #1f2937; background: #f7f8fa; }
.card { background: #fff; border-radius: 10px; padding: 20px 24px; margin-bottom: 18px;
        box-shadow: 0 1px 3px rgba(0,0,0,.08); }
h1 { font-size: 22px; margin: 0 0 4px; color: #0f766e; }
h2 { font-size: 17px; margin: 18px 0 10px; color: #111827; border-left: 4px solid #0d9488; padding-left: 10px; }
.meta { color: #6b7280; font-size: 13px; }
table { border-collapse: collapse; width: 100%; font-size: 14px; }
th, td { border: 1px solid #e5e7eb; padding: 8px 10px; text-align: center; }
th { background: #f1f5f9; color: #334155; }
td.pos { text-align: left; font-weight: 600; }
.hit { background: #dcfce7; color: #166534; font-weight: 700; }
.miss { background: #fee2e2; color: #991b1b; }
.base { background: #fffbeb; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }
.b-ok { background: #dcfce7; color: #166534; }
.b-warn { background: #fef9c3; color: #854d0e; }
.b-bad { background: #fee2e2; color: #991b1b; }
.note { background: #ecfeff; border-left: 4px solid #06b6d4; padding: 10px 14px;
        border-radius: 6px; font-size: 13px; color: #155e75; margin: 10px 0; }
.cols { display: flex; gap: 16px; flex-wrap: wrap; }
.col { flex: 1; min-width: 220px; }
ul { margin: 6px 0 6px 18px; padding: 0; }
li { margin: 3px 0; }
.code { font-family: ui-monospace, Menlo, Consolas, monospace; background: #f1f5f9;
        padding: 1px 5px; border-radius: 4px; }
"""


def render_prediction_doc(rec):
    per = rec["period"]
    preds = rec["predictions"]
    reconciled = rec.get("reconciled")

    rows = ""
    for pos in POSITIONS:
        p = preds.get(pos, {})
        tk = p.get("top_k", [])
        t8 = tk[:8]
        t5 = tk[:5]
        t3 = tk[:3]
        prob = p.get("probabilities", [])
        prob_s = " / ".join(f"{x:.1%}" for x in prob) if prob else "-"
        rows += (
            f"<tr><td class='pos'>{POS_NAMES[pos]}</td>"
            f"<td class='base'>{_fmt(t8)}</td><td>{_fmt(t5)}</td><td>{_fmt(t3)}</td>"
            f"<td>{prob_s}</td></tr>"
        )

    # 【2026350】校准层标注：无技能期 top8 仅由模型微弱偏离排序，仅供参考。
    calib_rows = []
    for pos in POSITIONS:
        cal = (preds.get(pos) or {}).get("calibration")
        if isinstance(cal, dict) and (
            cal.get("no_skill") or cal.get("skill") == "NO_SKILL"
        ):
            calib_rows.append(
                f"{POS_NAMES[pos]}: lambda_fit={cal.get('lambda_fit')} → "
                f"lambda_effective={cal.get('lambda_effective')}"
            )
    calib_html = (
        "<div class='note'><b>无信号、排序仅供参考</b>（no_skill=true；"
        "lambda_effective 上限 0.95，保留少量模型偏离用于排序，不再退化为"
        "精确均匀的数字升序 01234567）<br>" + "<br>".join(calib_rows) + "</div>"
        if calib_rows
        else ""
    )

    # 对账区块
    if reconciled and rec.get("actual") and rec.get("hits"):
        act = rec["actual"]
        hits = rec["hits"]
        arows = ""
        for pos in POSITIONS:
            h = hits[pos]
            arows += (
                f"<tr><td class='pos'>{POS_NAMES[pos]}</td>"
                f"<td><b>{act[pos]}</b></td>"
                f"<td class='{'hit' if h['top8'] else 'miss'}'>{'命中' if h['top8'] else '未中'}</td>"
                f"<td class='{'hit' if h['top5'] else 'miss'}'>{'命中' if h['top5'] else '未中'}</td>"
                f"<td class='{'hit' if h['top3'] else 'miss'}'>{'命中' if h['top3'] else '未中'}</td></tr>"
            )
        recon_html = f"""
        <h2>✅ 开奖对账 (第{per}期)</h2>
        <table>
          <tr><th>位置</th><th>真实开奖</th><th>Top8</th><th>Top5</th><th>Top3</th></tr>
          {arows}
        </table>
        <div class='note'>核验顺序: <b>Top8 为基数</b> → Top5 → Top3。
        万位/各位置 Top8 随机基线 = 0.80(10选8), 故短窗口出现 100% 属 1/6 偶然, 不证明技能。</div>
        """
    else:
        recon_html = (
            f"<div class='note'>⏳ 第{per}期尚未开奖, 待次日 data_fetch 后由"
            f"<span class='code'>reconcile_archive</span> 自动对账并回填本区块。</div>"
        )

    # 分析数据(简化展示)
    ad = rec.get("analysis_data") or {}
    ad_html = ""
    if ad:
        form = ad.get("form_analysis", {})
        if form:
            frows = ""
            for pos in POSITIONS:
                f = form.get(pos, {})
                frows += (
                    f"<tr><td class='pos'>{POS_NAMES[pos]}</td>"
                    f"<td>{f.get('hot_numbers','-')}</td><td>{f.get('cold_numbers','-')}</td>"
                    f"<td>{f.get('odd_ratio','-')}</td><td>{f.get('big_ratio','-')}</td>"
                    f"<td>{f.get('trend','-')}</td></tr>"
                )
            ad_html = f"""
            <h2>深度分析(邮件内含)</h2>
            <table>
              <tr><th>位置</th><th>热号</th><th>冷号</th><th>奇偶比</th><th>大小比</th><th>趋势</th></tr>
              {frows}
            </table>
            """

    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>预测储存文档 第{per}期</title><style>{CSS}</style></head>
<body>
<div class="card">
  <h1>排列五预测储存文档 · 第{per}期</h1>
  <div class="meta">预测时间: {rec.get('predicted_at','-')} ｜ 归档时间: {rec.get('archived_at','-')}
  ｜ 来源: {rec.get('source','-')}
  ｜ 对账: {'已对账' if reconciled else '待对账'}</div>
</div>
<div class="card">
  <h2>推荐号码(邮件有效信息)</h2>
  {calib_html}
  <table>
    <tr><th>位置</th><th>Top8(基数)</th><th>Top5</th><th>Top3</th><th>概率(降序)</th></tr>
    {rows}
  </table>
  {recon_html}
</div>
{ad_html}
<div class="card">
  <div class="meta">本文件由 <span class="code">scripts/prediction_archive.py</span> 自动生成,
  与邮件同步存档。模型需优化时, 运行 <span class="code">python scripts/prediction_archive.py audit</span>
  即可查看各位置 Top8→Top5→Top3 达成率与根因。</div>
</div>
</body></html>"""


def render_audit_report(report):
    n = report["n_reconciled"]
    pos = report["positions"]
    iid = report["hit_baseline"]
    worst = report.get("worst_position")
    best = report.get("best_position")

    # 位置达成率表(以 Top8 为基数)
    prows = ""
    for p in POSITIONS:
        d = pos.get(p, {})
        t8 = d.get("top8")
        t5 = d.get("top5")
        t3 = d.get("top3")
        # 评级(以 top8 为基数)
        if t8 is None:
            lvl, cls = "未知", "b-warn"
        elif t8 < iid["top8"] - 0.05:
            lvl, cls = "严重", "b-bad"
        elif t8 < iid["top8"]:
            lvl, cls = "轻度", "b-warn"
        elif (t5 or 0) < iid["top5"] - 0.05 or (t3 or 0) < iid["top3"] - 0.05:
            lvl, cls = "排序弱", "b-warn"
        else:
            lvl, cls = "健康", "b-ok"
        tag = " ←最弱" if p == worst else (" ←最强" if p == best else "")
        prows += (
            f"<tr><td class='pos'>{POS_NAMES[p]}{tag}</td>"
            f"<td class='base'><b>{_pct(t8)}</b></td>"
            f"<td>{_pct(t5)}</td><td>{_pct(t3)}</td>"
            f"<td>{_pct(iid['top8'])} / {_pct(iid['top5'])} / {_pct(iid['top3'])}</td>"
            f"<td><span class='badge {cls}'>{lvl}</span></td></tr>"
        )

    # 根因
    rcards = ""
    for p in POSITIONS:
        rc = report.get("root_causes", {}).get(p, {})
        if not rc:
            continue
        causes = "".join(f"<li>{c}</li>" for c in rc.get("causes", []))
        sugg = "".join(f"<li>{s}</li>" for s in rc.get("suggestions", []))
        rcards += f"""
        <div class="col">
          <h3 style="margin:6px 0;color:#0f766e;">{POS_NAMES[p]}
            <span class="badge {'b-ok' if rc['level']=='健康' else ('b-bad' if rc['level']=='严重' else 'b-warn')}">{rc['level']}</span></h3>
          <b>根因:</b><ul>{causes}</ul>
          <b>优化建议:</b><ul>{sugg}</ul>
        </div>"""

    # 近期逐期命中(趋势)
    recs = report.get("recent_records", [])
    trend = ""
    if recs:
        trows = ""
        for r in recs:
            cells = ""
            for p in POSITIONS:
                h = r["hits"][p]
                cells += (
                    f"<td class='{'hit' if h['top8'] else 'miss'}'>{r['actual'][p]}"
                    f"{'✓' if h['top8'] else '✗'}</td>"
                )
            trows += f"<tr><td>{r['period']}</td>{cells}</tr>"
        trend = f"""
        <h2>近期逐期 Top8 命中(✓=中 ✗=未中)</h2>
        <table>
          <tr><th>期号</th><th>万位</th><th>千位</th><th>百位</th><th>十位</th><th>个位</th></tr>
          {trows}
        </table>"""

    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>位置达成率审计</title><style>{CSS}</style></head>
<body>
<div class="card">
  <h1>位置达成率审计 (优化决策依据)</h1>
  <div class="meta">生成时间: {report.get('generated_at','-')} ｜ 已对账期数: {n}
  ｜ 窗口: {report.get('window') or '全部'}</div>
  <div class="note"><b>核验顺序(用户要求):</b> 先以 <b>Top8 为基数</b> 核验(随机基线 0.80),
  再考虑 Top5(基线 0.50)、Top3(基线 0.30)。位置评级与"最弱位置"均以 Top8→Top5→Top3 复合排序。</div>
</div>
<div class="card">
  <h2>各位置达成率对照</h2>
  <table>
    <tr><th>位置</th><th>Top8(基数)</th><th>Top5</th><th>Top3</th>
        <th>无信息基线 8/5/3</th><th>评级</th></tr>
    {prows}
  </table>
  <div class="meta">最强位置: {POS_NAMES.get(best,'-')} ｜ 最弱位置: {POS_NAMES.get(worst,'-')}</div>
</div>
<div class="card">
  <h2>诊断结论</h2>
  <div style="font-size:14px;line-height:1.7;">{report.get('verdict') or '样本不足, 暂无结论。'}</div>
</div>
<div class="card">
  <h2>根因与优化建议(按位置)</h2>
  <div class="cols">{rcards}</div>
</div>
{trend}
<div class="card">
  <div class="meta">本审计由 <span class="code">scripts/prediction_archive.py build_audit</span>
  自动生成。原则: 以实际数据为准, 不强行依赖主观设想, 但在 i.i.d. 现实下仍压榨【数据支持】的合法优化。</div>
</div>
</body></html>"""


def _fmt(lst):
    return " ".join(str(x) for x in lst) if lst else "-"


def _pct(v):
    return f"{v:.1%}" if isinstance(v, (int, float)) else "-"


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="预测归档 / 对账 / 审计")
    sub = ap.add_subparsers(dest="cmd")

    pr = sub.add_parser("reconcile", help="按 pl5_processed.csv 对账所有未对账记录")
    pa = sub.add_parser("audit", help="生成位置达成率审计")
    pa.add_argument("--window", type=int, default=None, help="仅统计最近N期已对账记录")

    args = ap.parse_args()
    if args.cmd == "reconcile":
        try:
            from src.core.config import PROCESSED_DATA_DIR
        except Exception:
            PROCESSED_DATA_DIR = ROOT / "data" / "processed"
        csv = PROCESSED_DATA_DIR / "pl5_processed.csv"
        print("reconcile:", json.dumps(reconcile_all(str(csv)), ensure_ascii=False))
    elif args.cmd == "audit":
        rep = build_audit(window=args.window)
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    else:
        ap.print_help()
