"""
推理研究分析并自动发送报告到邮箱
V10.0: Stacking+HMM+Copula+BSTS+Mamba+iTransformer + 贝叶斯不确定性量化
"""
import os
import smtplib
import socket
import ssl

import numpy as np

from src.core.features.contract import (
    load_cached_feature_config,
    prepare_inference_frame,
)
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import logger
from src.core.utils.time_utils import now_utc8

from .email_sender import EmailSender, generate_html_report


def _send_report_deadline_hm() -> tuple[int, int]:
    """邮件发送**名义时刻** (H, M)：唯一真源 = `config/scheduler_config_v8.json:send_report_time`。

    【2026-10-14 修复·随 23:01 锚点平移】完成打点原先硬编码 20:15（旧时间表的发送时刻），
    时间表整体平移后名义时刻为 21:16 —— 若不同步，正常在 21:16 送达的邮件会被误判成
    "超过 20:15"（假告警）。比较语义本身不变：仍是**完成时刻所在日**的该名义时刻
    （见调用处注释：凌晨收尾尚未到名义时刻 ⇒ 判 ✓ 正确）。
    配置缺失/格式异常一律回退缺省 (21, 16)，绝不阻断主链。
    """
    try:
        import json as _json
        import logging as _logging
        from pathlib import Path as _Path

        cfg = _Path(__file__).resolve().parents[2] / "config" / "scheduler_config_v8.json"
        obj = _json.loads(cfg.read_text(encoding="utf-8"))
        raw = ""
        for _k in ("email_send_time", "send_report_time"):
            raw = str(obj.get(_k) or "")
            if raw:
                break
        hh, mm = raw.split(":")
        hh, mm = int(hh), int(mm)
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    except (OSError, ValueError, KeyError, TypeError) as _e:
        # [O-84 2026-10-16] 原为 `except Exception: pass` —— 配置缺失/格式异常
        # 静默回退 (21, 16) 会掩盖配置错误，与 O-74「静默成功零容忍」同源。
        # 本处**只补留痕**：控制流与回退值 (21, 16) 保持原样，绝不阻断主链。
        # 命名空间用**字面量**（与模块路径一致），避免渲染标签漂移
        # （锁 tests/unit/test_o37_logger_namespace.py::test_no_drift）
        _logging.getLogger("src.app.analyze_and_send").warning(
            "[O-84] 邮件 deadline 解析失败，回退缺省 (21, 16): %s", _e
        )
    return 21, 16


def _format_full_ranking(pred_entry: dict) -> str | None:
    """【2026-09-01·客户诉求】从 fused_probs 生成完整 10 数字稳定排序文本。

    客户要求: 每个窗口都排出十个数字的概率, 窗口数字显示不被漏掉。
    fused_probs(10维, 和=1) 早已随每轮预测落盘, 此前报告只显示 top_k 截断列表
    (前两轮仅8个) —— 本函数补齐完整排序。排序确定性: 概率降序, 平概率按数字升序。
    """
    fp = pred_entry.get('fused_probs') if isinstance(pred_entry, dict) else None
    if not isinstance(fp, list) or len(fp) != 10:
        return None
    try:
        vals = [float(x) for x in fp]
    except (TypeError, ValueError):
        return None
    total = sum(vals)
    if total <= 0:
        return None
    order = sorted(range(10), key=lambda i: (-vals[i], i))
    return " ".join(f"{i}({vals[i] / total * 100:.1f}%)" for i in order)


def _format_calibration_note(predictions: dict) -> str:
    """【2026350】校准层状态纯文本标注。

    无技能（NO_SKILL）期 λ_effective 上限 0.95，top8 排序来自模型微弱偏离，
    必须显式写明「无信号、排序仅供参考」，避免把精确均匀后的数字升序
    （01234567）误读为模型偏好。
    """
    names = {'wan': '万位', 'qian': '千位', 'bai': '百位', 'shi': '十位', 'ge': '个位'}
    rows = []
    for pos in ('wan', 'qian', 'bai', 'shi', 'ge'):
        entry = predictions.get(pos) if isinstance(predictions, dict) else None
        cal = entry.get('calibration') if isinstance(entry, dict) else None
        if not isinstance(cal, dict):
            continue
        no_skill = bool(cal.get('no_skill', cal.get('skill') == 'NO_SKILL'))
        if not no_skill:
            continue
        lam_eff = cal.get('lambda_effective', cal.get('lambda'))
        rows.append(
            f"  {names[pos]}: lambda_fit={cal.get('lambda_fit')} → "
            f"lambda_effective={lam_eff}（temperature={cal.get('temperature')}）"
        )
    if not rows:
        return ""
    head = (
        "【校准层状态】no_skill=true（NO_SKILL）— 无信号、排序仅供参考；\n"
        "  lambda_effective 上限 0.95（保留少量模型偏离用于排序，"
        "不再退化为精确均匀的数字升序 01234567）"
    )
    return "\n".join([head, *rows])


def _format_verification_report(verification_results: dict) -> str:
    """【V2修复】将佐证链验证结果格式化为文本段落

    【2026-09-01·客户诉求升级】每个窗口每位置显示完整 10 数字概率排序
    (从 fused_probs 排序, 稳定确定), 不再只显示被 top_k 截断的号码列表——
    消除"窗口数字被漏掉"; fused_probs 缺失时回退 top_k 并如实标注截断。
    """
    if not verification_results:
        return "  （佐证链结果尚未生成，任务可能尚未执行）"

    lines = []
    round_labels = {
        'first_verification': '首次佐证',
        'second_verification': '二次佐证',
        'third_verification': '三次佐证',
        'final_verification': '最终预测验证',
        'deep_strategy': '深度策略优化',
    }
    pos_names = {'wan': '万', 'qian': '千', 'bai': '百', 'shi': '十', 'ge': '个'}

    for key, label in round_labels.items():
        if key in verification_results:
            vr = verification_results[key]
            ts = vr.get('verification_time', vr.get('optimization_time', '未知'))
            next_p = vr.get('next_period', '未知')

            if key == 'deep_strategy':
                best_strat = vr.get('best_strategy', '未知')
                best_score = vr.get('best_score', 0)
                lines.append(f"  [{label}] 时间: {ts}")
                lines.append(f"    最佳策略: {best_strat}, 得分: {best_score:.4f}")
            else:
                predictions = vr.get('predictions', vr.get('verification_predictions', {}))
                lines.append(f"  [{label}] 时间: {ts}, 预测期号: {next_p}")
                for pos in ['wan', 'qian', 'bai', 'shi', 'ge']:
                    if pos not in predictions:
                        continue
                    pred_entry = predictions[pos]
                    if not isinstance(pred_entry, dict):
                        continue
                    full_ranking = _format_full_ranking(pred_entry)
                    if full_ranking:
                        top_k = pred_entry.get('top_k', [])
                        lines.append(
                            f"    {pos_names.get(pos, pos)}位 完整10数字排序(概率降序): {full_ranking}"
                        )
                        if isinstance(top_k, list) and 0 < len(top_k) < 10:
                            lines.append(
                                f"      └ 注: 该窗口 Top-{len(top_k)} 裁剪推荐 = {top_k}"
                                f"（完整排序如上, 无遗漏）"
                            )
                    elif 'top_k' in pred_entry:
                        lines.append(
                            f"    {pos_names.get(pos, pos)}位: {pred_entry['top_k']}"
                            f"（截断显示; 本窗口未落盘完整概率, 属历史旧产物）"
                        )

    return "\n".join(lines) if lines else "  （无有效佐证结果）"


def _format_consensus_section(consensus: dict) -> tuple:
    """【2026-09-02 优化】将三轮佐证共识 JSON 渲染为 (text_block, html_block)。

    供报告正文(纯文本)与 HTML 报告复用。consensus 缺字段时返回 ("", "")，
    由调用方决定是否跳过。字段语义见 auto_scheduler_v8._compute_verification_consensus。
    """
    if not isinstance(consensus, dict):
        return "", ""
    text_lines = []
    gen = consensus.get("generated_at", "")
    if gen:
        text_lines.append(f"共识生成时间: {gen}")
    oa = consensus.get("overall_agreement", "")
    if oa:
        text_lines.append(f"整体一致性: {oa}")
    verdict = consensus.get("verdict", "")
    if verdict:
        text_lines.append(f"  {verdict}")
    cp = consensus.get("consensus_prediction") or {}
    if cp:
        text_lines.append("逐位共识 8 码（按稳健性排序，可谨慎参考）:")
        pos_names = {"wan": "万位", "qian": "千位", "bai": "百位",
                     "shi": "十位", "ge": "个位"}
        pos_info = consensus.get("positions") or {}
        # [O-103] majority_top8 是「≥⌈n/2⌉ 轮 top-8 出现过」的数字集合，基数 8~10；
        # 旧口径 len(majority_top8)/8 会给出 >100% 的「覆盖率」（实测 112%）。
        # 改为按「10 码空间」计数展示，数学上恒落 [0,100%]，且不损失信息。
        maj_sizes = []
        for pos in ["wan", "qian", "bai", "shi", "ge"]:
            digits = cp.get(pos)
            if not digits:
                continue
            pi = pos_info.get(pos, {})
            lvl = pi.get("agreement_level")
            t1 = pi.get("top1_agreement")
            robust = pi.get("robust_digits") or []
            maj = pi.get("majority_top8") or []
            maj_sizes.append(len(maj))
            tail = ""
            if lvl:
                tail += f"  一致性={lvl}"
            if maj:
                tail += f"  共识数字={len(maj)}个（占10码{len(maj) * 10}%）"
            if t1 is not None:
                tail += f"  头名一致={'是' if t1 else '否'}"
            if robust:
                tail += f"  稳健数字={robust}"
            text_lines.append(
                f"  {pos_names.get(pos, pos)}: "
                f"{' '.join(str(d) for d in digits)}{tail}"
            )
            if maj:
                text_lines.append(
                    f"      多数共识(top-8 命中≥2/3轮): {maj}"
                )
        mc = consensus.get("mean_consensus_coverage")
        if mc is not None:
            # [O-103] 与逐位口径保持一致：均值改为「每位共识数字个数 / 10 码」。
            if maj_sizes:
                avg_maj = sum(maj_sizes) / len(maj_sizes)
                text_lines.append(
                    f"平均共识数字: {avg_maj:.1f} 个/位（占 10 码 {avg_maj * 10:.0f}%）"
                )
            else:
                text_lines.append(f"平均共识覆盖率: {min(mc, 1.0) * 100:.0f}%")
    if not text_lines:
        return "", ""
    text_block = "\n".join(text_lines)
    safe = text_block.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    html_block = (
        f"<section style='margin-top:16px;border-top:1px solid #ddd;padding-top:12px'>"
        f"<h2 style='font-size:15px;margin:0 0 8px'>三轮佐证共识（排名稳健性）</h2>"
        f"<pre style='white-space:pre-wrap;font-family:monospace;font-size:12px'>{safe}</pre>"
        f"</section>"
    )
    return text_block, html_block


def _inject_section_before_close(html: str, fragment: str) -> str:
    """把追加章节插到文档闭合标签之前，而不是追加到 </html> 之后。

    N-4 修复（2026-09-22）：``generate_html_report()`` 返回的是**已闭合**的完整
    HTML 文档（含 ``</body></html>``）。原实现直接 ``html_report += "<section>…"``，
    会把「科研平台摘要 / 智能体知识简报 / 三轮佐证共识」三个章节追加到
    ``</html>`` **之后** —— 属无效 HTML，邮件客户端按 ``</html>`` 截断后这三个
    章节实际不可见。

    这里是纯呈现层改动：只改变片段在文档中的插入位置，不触碰任何预测数值、
    特征契约或任务流程。
    """
    if not fragment:
        return html
    if "</body>" in html:
        return html.replace("</body>", fragment + "</body>", 1)
    if "</html>" in html:
        return html.replace("</html>", fragment + "</html>", 1)
    return html + fragment


def _archive_fields_self_consistent(raw_predictions) -> bool:
    """校验预计算预测的 top_k 是否与 fused_probs 自洽（O-59 语义，并列容差）。

    【2026-12-28 观测审计 P0】``load_fresh_precomputed_prediction`` 原先只校验
    期号新鲜度，字段错配（2026347/ge: top_k 含 8 不含 5，实际开奖 5）会穿透到
    归档。此处按 fused_probs 事实源做写前拦截：无 10 维 fused 的旧产物视为不可
    校验（放行，保持向后兼容）；有 fused 但 top_k 非法 ⇒ 拒绝复用，回退即时推理。
    """
    if not isinstance(raw_predictions, dict):
        return True
    from scripts.prediction_archive import stable_top8_from_fused

    for pos in ("wan", "qian", "bai", "shi", "ge"):
        x = raw_predictions.get(pos)
        if not isinstance(x, dict):
            continue
        fused = x.get("fused_probs")
        if not isinstance(fused, (list, tuple)) or len(fused) != 10:
            continue
        derived = stable_top8_from_fused(fused)
        tk = x.get("top_k")
        if derived is None or not isinstance(tk, (list, tuple)) or len(tk) != 8:
            logger.error(
                "[预计算预测·字段一致性] %s top_k/fused_probs 结构非法 → 拒绝复用", pos
            )
            return False
        try:
            tk_i = [int(v) for v in tk]
        except (TypeError, ValueError):
            logger.error("[预计算预测·字段一致性] %s top_k 非整数 → 拒绝复用", pos)
            return False
        if set(tk_i) != set(derived):
            logger.error(
                "[预计算预测·字段一致性] %s top_k=%s 与 fused_probs top-8=%s 不一致"
                " → 拒绝复用，改走即时推理（防 2026347/ge 类字段错配穿透）",
                pos,
                tk_i,
                derived,
            )
            return False
    return True


def load_fresh_precomputed_prediction(logs_dir, history_path=None):
    """读取日循环预计算预测，并校验目标期号「新鲜度」后返回。

    【即时推理兜底触发语义（客户指令 2026-10-06 固化）】
    即时推理只允许在「主链本周期预测结果无法正常产出」时触发，包括但不限于：
    预测任务失败未产出、产物遗留上周期（陈旧）、产物特征污染（特征对齐失败
    实证：10-06 00:21 登记的 186 维含 R8 ride-along）、产物文件损坏。反之，
    主链任一产物（pre_sale 优先、final 次之）期号新鲜且可用时必须复用、
    零推理动作（防两份候选）。判定以产物文件本身为准，不读 orchestrator
    任务状态（任务状态可能被占位/回填污染——10-06 04:47 实证）。

    【2026-10-06 事故修复】预测链失败时 logs/pre_sale_prediction.json /
    final_prediction.json 会遗留上周期产物（10-05 夜实证：04:47 send_report
    误用 10-05 04:52 产出、目标期 2026264 已开奖的陈旧预测冒充本期）。
    本 helper 强制校验文件内 next_period == 现算目标期号（数据末行+1，
    compute_next_period 带开奖日历），不一致或无法校验一律拒绝（保守走
    即时推理），并 WARNING 留痕。

    Args:
        logs_dir: 日志目录 Path（预测文件所在，其父目录为仓库根）。
        history_path: 可选，pl5_history.txt 路径（默认 <root>/data/raw/pl5_history.txt）。

    Returns:
        (raw_predictions, source_name)；无新鲜可用文件时 (None, None)。
    """
    import json
    from pathlib import Path

    root = Path(logs_dir).parent
    hist = Path(history_path) if history_path else root / "data" / "raw" / "pl5_history.txt"

    # 1) 现算本轮目标期号（禁复制上轮值——期号两字段现算铁律）
    expected = None
    _last_period = None  # 数据末行期号(纯文本解析, 不依赖开奖日历), 供次级保守校验
    try:
        import time as _time_mod

        from src.core.adaptive.period_calendar import compute_next_period

        last_line = ""
        with open(hist, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    last_line = line.strip()
        parts = last_line.split()
        if len(parts) >= 2:
            _last_period = int(parts[0])
            expected = str(compute_next_period(int(parts[0]), parts[1]))
    except (OSError, ValueError, KeyError, TypeError, IndexError, ImportError, RuntimeError) as pe:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[预计算预测·新鲜度] 现算目标期号失败(%s)，降级次级保守校验", pe)

    # 【2026-10-06·防两份预测加固】现算失败时不再一律 return None：那会迫使
    # analyze_and_send 走即时推理独立产出第二份候选（与台账冻结候选漂移——
    # F3 历史根因）。降级规则：file_period ∈ (末行期号, 末行期号+3]（开奖日历
    # 最大间隔）且产物 24h 内 → 视为新鲜允许复用；其余仍拒绝。污染守卫(缺口①)
    # 独立生效不受影响。
    _degraded = expected is None

    if expected is None and _last_period is None:
        return None, None

    # 2) 逐文件校验 next_period
    for pf in ("pre_sale_prediction.json", "final_prediction.json"):
        pp = Path(logs_dir) / pf
        if not pp.exists():
            continue
        try:
            with open(pp, encoding="utf-8") as f:
                pd_doc = json.load(f)
            raw = pd_doc.get("pre_sale_predictions", pd_doc.get("predictions"))
            if not raw:
                continue
            # 【2026-10-06·缺口①】特征维度守卫：文件特征列含契约外 ride-along 列
            # （R8 遗漏池，如 wan_omission_*）→ 判定为污染产物拒绝复用。实证：10-06
            # 00:21 旧代码进程(12908)重训登记 186 维特征版本，04:47 send_report 复用
            # 其"期号新鲜"产物发报——期号校验挡陈旧，此守卫挡「新鲜但污染」。
            _fc = list((pd_doc.get("feature_config") or {}).get("feature_cols") or [])
            if _fc:
                from src.core.features.engineer import purge_ridealong_from_contract

                _purged, _removed = purge_ridealong_from_contract(_fc)
                if _removed:
                    logger.warning(
                        "[预计算预测·新鲜度] %s 特征列含 %s 个契约外 ride-along 列"
                        "(维度 %s → 净化后 %s) → 判定污染产物，拒绝复用改走即时推理",
                        pf,
                        len(_removed),
                        len(_fc),
                        len(_purged),
                    )
                    continue
            file_period = pd_doc.get("next_period")
            if file_period is None:
                logger.warning(
                    "[预计算预测·新鲜度] %s 缺少 next_period 字段，无法校验 → 拒绝复用",
                    pf,
                )
                continue
            if _degraded:
                import time as _time_mod

                _age_h = (_time_mod.time() - pp.stat().st_mtime) / 3600.0
                _fresh_ok = (
                    _last_period is not None
                    and _last_period < int(file_period) <= _last_period + 3
                    and _age_h <= 24.0
                )
                if not _fresh_ok:
                    logger.warning(
                        "[预计算预测·新鲜度] %s 次级保守校验失败(期号 %s vs 末行 %s, "
                        "时龄 %.1fh) → 拒绝复用",
                        pf,
                        file_period,
                        _last_period,
                        _age_h,
                    )
                    continue
                logger.warning(
                    "[预计算预测·新鲜度] %s 现算期号不可用，次级保守校验通过"
                    "(期号 %s, 时龄 %.1fh) → 允许复用（防即时推理产出第二份候选）",
                    pf,
                    file_period,
                    _age_h,
                )
                if not _archive_fields_self_consistent(raw):
                    continue
                return raw, pf
            elif str(file_period) != expected:
                logger.warning(
                    "[预计算预测·新鲜度] %s 目标期号 %s ≠ 本轮目标期号 %s "
                    "(预测链失败遗留的上周期产物) → 拒绝复用，改走即时推理",
                    pf,
                    file_period,
                    expected,
                )
                continue
            logger.info("[预计算预测·新鲜度] %s 目标期号 %s == 本轮目标期号，允许复用", pf, expected)
            if not _archive_fields_self_consistent(raw):
                continue
            return raw, pf
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as pe2:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[预计算预测·新鲜度] 读取 %s 失败: %s", pf, pe2)
    return None, None


# 【R-3 2026-11-04】归档时间戳语义修正：优先采信的「预测产生时刻」字段名
# （按可信度/出现频率排序；来源见 logs/final_prediction.json 与 pre_sale_prediction.json）
_PREDICTED_AT_KEYS = ("prediction_time", "pre_sale_time", "verification_time", "preview_time")


def _normalize_predicted_at(value):
    """把候选时间值归一化为 ``YYYY-MM-DDTHH:MM:SS`` 字符串（无法解析则 None）。

    规则：
      - datetime 对象 → ``isoformat(timespec="seconds")``；
      - int/float 时间戳 → 本地时区 ``fromtimestamp`` 后同上；
      - 字符串 → 尝试 ``fromisoformat``：
          * 带时区偏移（如 ``+08:00``）→ **原样保留**（不强转，避免时区语义漂移）；
          * 无时区 → 归一化为秒级 ISO；
          * 无法解析 → None（宁可不写，也不把垃圾串写进 predicted_at）。

    Args:
        value: 任意候选时间值。

    Returns:
        str | None: 归一化后的 ISO 字符串，或 None。
    """
    try:
        from datetime import datetime as _dt

        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, _dt):
            return value.isoformat(timespec="seconds")
        if isinstance(value, (int, float)):
            return _dt.fromtimestamp(float(value)).isoformat(timespec="seconds")
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                parsed = _dt.fromisoformat(text.replace("Z", "+00:00"))
            except (ValueError, TypeError):  # 步骤1：先补留痕（下一步再收窄类型）
                logger.debug("[归档] predicted_at 时间串解析失败(按不可用处理): %r", text)
                return None
            if parsed.tzinfo is not None:
                return text  # 带时区：保留原始字符串
            return parsed.isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):  # 步骤1：任何异常都不得影响归档/邮件主链，先补留痕
        logger.debug("[归档] predicted_at 归一化异常(忽略): %r", value)
        return None
    return None


def _extract_predicted_at(pred_payload):
    """尽力从「预计算预测产物」中提取**原始预测产生时刻**（R-3）。

    背景：``save_prediction()`` 的 ``predicted_at`` 语义是"预测何时产生"。旧实现
    每次归档都用 ``datetime.now()`` 覆盖 ⇒ 02:03 send_report 崩溃、06:18 补发邮件
    后，2026294 期归档时间被改写成 06:18（真实 02:01）。本函数把产物里记录的
    原始时间挖出来交给归档层，形成"显式传入"这一最强证据。

    优先级（严格按序，命中即返回）：
        ``prediction_time`` → ``pre_sale_time`` → ``verification_time`` → ``preview_time``

    查找范围（防御式，深浅两层，不递归无界下探）：
        ① payload 顶层（调用方可能直接传整份产物文档）；
        ② 常见容器键的一层子字典（``meta`` / ``predictions`` /
           ``pre_sale_predictions`` / ``verification_results``）。

    Args:
        pred_payload: 预计算预测载荷（通常为 {pos: {...}} 的位置字典）。

    Returns:
        str | None: 归一化后的时间字符串；取不到返回 None（由归档层走
        「保留原值 / 当前时刻兜底」语义）。
    """
    if not isinstance(pred_payload, dict):
        return None
    for key in _PREDICTED_AT_KEYS:
        normalized = _normalize_predicted_at(pred_payload.get(key))
        if normalized:
            return normalized
    for container_key in ("meta", "predictions", "pre_sale_predictions", "verification_results"):
        container = pred_payload.get(container_key)
        if not isinstance(container, dict):
            continue
        for key in _PREDICTED_AT_KEYS:
            normalized = _normalize_predicted_at(container.get(key))
            if normalized:
                return normalized
    return None


def _read_predicted_at_from_logs(logs_dir, period, prediction_source):
    """从日循环落盘的预测产物里回读「原始预测时刻」（R-3 兜底②）。

    【为什么要这一层】``precomputed_predictions`` 在现行调用链里是**位置字典**
    （``{wan: {...}, ...}``），时间字段 ``prediction_time`` / ``pre_sale_time``
    位于产物**文件顶层**，故 ``_extract_predicted_at(precomputed_predictions)``
    实跑恒为 None。当"final_prediction 前置归档也没成功、直到 send_report 才首次
    入库"时，仅有文件里的原始时刻可用 —— 否则 predicted_at 又会退化成归档时刻
    （与 R-3 事故同一形态：归档时刻冒充预测时刻）。

    触发条件（三者同时满足才读盘，任一不满足直接返回 None）：
      ① ``prediction_source == "precomputed_reuse"``：只有复用预测的路径才存在
         "更早产出的原始预测"；``instant_inference`` 是当场推理，本身没有更早时刻。
      ② ``period`` 可转 int。
      ③ 按序尝试 ``logs/final_prediction.json`` → ``logs/pre_sale_prediction.json``。

    每个文件的采信条件（**全部满足**才采信，任一不满足换下一个文件）：
      · 文件存在且 JSON 顶层为 dict；
      · ``str(doc["next_period"]) == str(period)`` —— **关键防陈旧**：期号不匹配一律
        弃用（绝不"尽力而为"取一个上周期的时间来冒充本期）；
      · 从 ``prediction_time`` → ``pre_sale_time`` → ``verification_time`` →
        ``preview_time`` 取第一个非空值；
      · 经 :func:`_normalize_predicted_at` 归一化非 None。

    与 ``load_fresh_precomputed_prediction()`` 的关系：本函数**只读时间戳元数据**，
    不做新鲜度判定、不改变候选来源，因此与那边的期号/污染校验**不重复也不冲突**
    （那边决定"用哪个文件的候选"，这边只回答"本期预测最可能是何时产生的"）。
    文件遍历顺序按运维口径以 ``final_prediction.json`` 为主真源。

    任何异常一律返回 None 并 **DEBUG** 留痕（兜底路径不是错误路径，不应污染 WARNING）。

    Args:
        logs_dir: 日志目录（``src.core.config.LOGS_DIR``）。
        period: 本轮目标期号（int 或数字字符串）。
        prediction_source: ``"precomputed_reuse"`` / ``"instant_inference"``。

    Returns:
        str | None: 归一化后的预测时刻；不满足任何采信条件时 None。
    """
    try:
        if prediction_source != "precomputed_reuse":
            return None
        try:
            period_int = int(period)
        except (TypeError, ValueError):  # 步骤1：先补留痕（下一步再收窄类型）
            logger.debug("[归档] period 非数字(忽略回读): %r", period)
            return None

        import json as _json
        from pathlib import Path as _Path

        logs_path = _Path(logs_dir)
        for filename in ("final_prediction.json", "pre_sale_prediction.json"):
            file_path = logs_path / filename
            try:
                if not file_path.is_file():
                    continue
                doc = _json.loads(file_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as read_err:
                logger.debug("[归档] 回读 %s 失败(忽略，继续下一个): %r", filename, read_err)
                continue
            if not isinstance(doc, dict):
                continue
            if str(doc.get("next_period")) != str(period_int):
                logger.debug(
                    "[归档] %s 期号 %s ≠ 本轮目标 %s → 弃用(防陈旧)",
                    filename,
                    doc.get("next_period"),
                    period_int,
                )
                continue
            for key in _PREDICTED_AT_KEYS:
                normalized = _normalize_predicted_at(doc.get(key))
                if normalized:
                    logger.debug("[归档] 从 %s 回读到原始预测时刻 %s", filename, normalized)
                    return normalized
        return None
    except (TypeError, ValueError, AttributeError, OSError) as fallback_err:  # 兜底路径绝不影响邮件/归档主链
        logger.debug("[归档] 回读预测时刻异常(忽略): %r", fallback_err)
        return None


def _build_inference_features(df, engineer, *, log_prefix: str = "  "):
    """即时推理的唯一特征装配入口（薄封装）。

    契约解析/特征抽取/对齐全部收敛到 ``prepare_inference_frame``，与日循环共用同一
    调用约定；缺失列只告警不拒绝（analyze 历史语义），硬拒绝由训练/预测侧负责。
    """
    from src.core.config import LOGS_DIR, MODELS_DIR

    prepared = prepare_inference_frame(
        df,
        engineer,
        fallback_config_loader=lambda: load_cached_feature_config([LOGS_DIR, MODELS_DIR]),
        fallback_method_default=None,
        missing_ratio_limit=None,
        log_prefix=log_prefix,
    )
    return prepared.frame, prepared.feature_cols, prepared.contract


def analyze_and_send(verification_results=None, precomputed_predictions=None, send_email: bool = True, research_summary: str | None = None):  # 需人工确认（隐式 Optional）
    """完成推理研究分析并发送邮件 — 使用已训练的 EnhancedPL5Predictor 模型

    Args:
        verification_results: 可选的佐证链验证结果字典。
            如果为 None，函数会尝试从 logs 目录读取。
        precomputed_predictions: 可选的日循环预计算预测结果（由 task_send_report 传入）。
            如果提供，跳过模型加载+推理，直接使用该预测结果。
            来源：logs/pre_sale_prediction.json 或 logs/final_prediction.json。
    """

    import time
    start_time = time.time()

    logger.info("=" * 80)
    logger.info("排列五高阶数理分析预测系统 V10.4")
    logger.info("推理研究分析 & 邮件发送")
    logger.info("=" * 80)
    logger.info(f"开始时间: {time.strftime('%H:%M:%S')}")

    positions = ['wan', 'qian', 'bai', 'shi', 'ge']
    position_names = {
        'wan': '万位', 'qian': '千位', 'bai': '百位',
        'shi': '十位', 'ge': '个位'
    }

    # ─────────────────────────────────────────
    # 1. 加载数据 + 特征工程（始终需要，用于生成分析数据）
    # ─────────────────────────────────────────
    logger.info("\n[1] 加载历史数据并执行特征工程...")
    from src.core.data.collector import PL5DataCollector
    from src.core.features.engineer import FeatureEngineer
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    collector = PL5DataCollector()
    # 下游任务：判据命中复用本周期 data_fetch 的落盘数据，否则回退重拉。
    df = collector.get_data_for_cycle()
    if df is None or len(df) == 0:
        logger.error("无法加载数据，终止分析")
        return None
    logger.info(f"  成功加载 {len(df)} 条历史记录 (最新期号: {df['period'].iloc[-1]})")

    engineer = FeatureEngineer()

    # 【修复】读取与训练一致的特征配置，优先从 logs 目录读取
    import json

    from src.core.config import LOGS_DIR

    # 【2026-12-25 单点化】特征契约解析/净化/对齐统一走 core.features.contract。
    # 历史 2026-10-06 缺口⑤ 的 186 列污染正是本内联副本与训练侧漂移所致；
    # 现本函数只做调用，不再复制判定规则。
    df_features, feature_cols, _contract = _build_inference_features(df, engineer)
    # 下游归档/台账字段沿用原变量名（语义来自同一份 FeatureContract）。
    feature_selection_method = _contract.feature_selection_method
    use_feature_version = _contract.use_version

    # 【策略驱动·防重复】独立 analyze 调用（无预计算）时，若日循环已产出预计算预测，
    # 优先复用，避免重新推理出与日常循环 send_report 不一致的另一套号码
    # （这正是 2026-08-15 同刻收到两套不同预测的根因）。
    # 【2026-10-06 事故修复】复用前强制校验目标期号新鲜度（load_fresh_precomputed_prediction），
    # 拒绝预测链失败遗留的上周期产物（10-05 夜 04:47 误用 2026264 陈旧预测实证）。
    if precomputed_predictions is None:
        from src.core.config import LOGS_DIR as _LOGS_DIR

        precomputed_predictions, _pf_used = load_fresh_precomputed_prediction(_LOGS_DIR)
        if precomputed_predictions is not None:
            logger.info(f"[策略驱动·防重复] 复用日循环预计算预测({_pf_used})，跳过重复推理")

    # ─────────────────────────────────────────
    # 2. 模型推理 — 优先使用日循环预计算结果
    # ─────────────────────────────────────────
    # 【2026-10-06·防两份预测加固】预测来源标记：正常完成(复用)路径绝无模型推理
    # 动作，归档来源如实区分，杜绝"同一期两份候选来源不可辨"。
    if precomputed_predictions is not None:
        prediction_source = "precomputed_reuse"
        predictions = precomputed_predictions
        logger.info("\n[2] 使用日循环预计算预测结果 (跳过模型推理)")
        for pos in positions:
            top3 = predictions.get(pos, {}).get('top_k', [])[:3]
            logger.info(f"  {position_names[pos]}: Top-3 = {top3}")
        logger.info("  [防两份] 复用路径不执行任何模型推理；predictor 仅加载用于 HMM/Copula 展示分析")
        # 仍然加载 predictor 用于 HMM/Copula 分析（只读加载，绝不 predict/fit）
        predictor = EnhancedPL5Predictor()
        predictor.load_models()
    else:
        prediction_source = "instant_inference"
        # 【触发语义固化·客户指令 2026-10-06】此处到达 = load_fresh 全部拒绝 =
        # 主链本周期预测结果无法正常产出（任务失败未产出 / 遗留上周期陈旧 /
        # 产物特征污染 / 文件损坏）。即时推理兜底合法触发，ERROR 级留痕供值班
        # 排查主链失败根因；主链任一产物新鲜时绝不走到这里（排他性由
        # load_fresh 单点判定保证）。
        logger.error(
            "[即时推理兜底触发] 主链本周期预测结果未能正常产出"
            "（缺失/陈旧/污染/损坏），执行即时推理兜底（来源=instant_inference）——"
            "请值班排查 final_prediction / pre_sale_prediction 任务失败根因"
        )
        logger.info("\n[2] 使用 EnhancedPL5Predictor 模型推理...")
        # 【F3·防重复审计】独立推理=未复用日循环预计算预测 → 本次候选可能与调度冻结
        # 候选不同（台账-归档候选漂移的历史根因，见 docs/audit/计算精度排查_20260920.md）。
        # 留痕以便追溯"该期命中源与冻结候选是否同源"，不影响推理本身。
        logger.warning("[防重复·审计] 独立推理（未复用日循环预计算预测）——候选可能与台账冻结不一致")

        predictor = EnhancedPL5Predictor()
        model_loaded = predictor.load_models()

        old_feature_count = 0
        need_retrain = False
        if model_loaded and hasattr(predictor, 'feature_cols') and predictor.feature_cols:
            old_feature_count = len(predictor.feature_cols)
            new_feature_count = len(feature_cols)
            if old_feature_count != new_feature_count:
                logger.warning(f"  特征维度不匹配: 旧模型{old_feature_count}维，新数据{new_feature_count}维，需要重新训练")
                need_retrain = True

        v10_complete = (
            model_loaded and
            getattr(predictor, 'mamba_predictor', None) is not None and
            getattr(predictor, 'itransformer_predictor', None) is not None and
            getattr(predictor, 'bayesian_quantifier', None) is not None
        )
        if model_loaded and not v10_complete:
            logger.warning(
                "  V10模块不完整 (缺少Mamba/iTransformer/Bayesian)，"
                "将重新训练以获得完整的6模型融合能力"
            )
            need_retrain = True

        from src.core.models.incremental_learning import (
            get_training_parameters,
            get_training_strategy,
            should_perform_incremental_update,
            update_training_timestamp,
        )

        if model_loaded and not need_retrain:
            if should_perform_incremental_update():
                need_retrain = True
                logger.info("  需要增量更新，将执行训练")
            else:
                logger.info("  已加载持久化模型 (V10完整版)，无需更新")

        if need_retrain or not model_loaded:
            if need_retrain:
                reasons = []
                if not model_loaded:
                    reasons.append("模型文件不存在")
                if model_loaded and old_feature_count != len(feature_cols):
                    reasons.append(f"特征维度变化({old_feature_count}->{len(feature_cols)})")
                if not v10_complete:
                    reasons.append("V10新模块缺失")
                if should_perform_incremental_update():
                    reasons.append("需要增量更新")
                logger.warning(f"  需要训练: {' + '.join(reasons)}")
            else:
                logger.warning("  模型文件不存在，执行即时训练...")

            strategy = get_training_strategy()
            params = get_training_parameters()
            logger.info(f"  使用训练策略: {strategy}")
            logger.info(f"  训练参数: {params}")

            predictor.fit(df_features, feature_cols, parallel=True, incremental=strategy != "deep")
            predictor.save_models()
            update_training_timestamp(strategy)

            logger.info("  训练完成并已保存模型 (含V10完整模块)")
            logger.info(f"  训练策略: {strategy}")
            logger.info(f"  预计训练时间: {params['train_time']} 小时")

        latest_features = df_features[feature_cols].iloc[-1].values
        recent_original_data = {pos: df[pos].values for pos in positions}

        # 【策略驱动·回退对齐 2026-08-19】即时推理回退路径同样应用深度优化选中策略，
        # 与调度链（preview/final/pre_sale）行为一致；失败回退动态权重（非致命）。
        # 注意：此路径仅在 pre_sale/final 预测文件均缺失时触发（生产极少走到）。
        try:
            _dsp = LOGS_DIR / "deep_strategy_optimization.json"
            if _dsp.exists():
                with open(_dsp, encoding='utf-8') as _f:
                    _dsj = json.load(_f)
                _bsn = _dsj.get('best_strategy')
                if _bsn:
                    from src.core.strategy_evaluator import StrategyEvaluator
                    _bcfg = StrategyEvaluator().define_strategies().get(_bsn)
                    if _bcfg:
                        predictor.apply_strategy_weights(
                            _bcfg.get('model_weights'),
                            ensemble_method=_bcfg.get('ensemble_method'),
                            feature_selection=_bcfg.get('feature_selection'),
                        )
                        logger.info(f"[策略驱动·回退] 即时推理应用选中策略: {_bsn}")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as _se:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[策略驱动·回退] 应用策略失败(回退动态权重): {_se}")

        predictions = predictor.predict(
            latest_features,
            recent_original_data=recent_original_data,
            top_k=8
        )

        logger.info("  模型推理完成")
        for pos in positions:
            top3 = predictions[pos]['top_k'][:3]
            logger.info(f"  {position_names[pos]}: Top-3 = {top3}")

    # ─────────────────────────────────────────
    # 3. 生成深度分析数据（基于真实模型输出）
    # ─────────────────────────────────────────
    logger.info("\n[3] 生成深度分析数据...")

    recent_30 = df.tail(30)
    recent_10 = df.tail(10)

    # 频率统计（作为辅助参考）
    analysis_results = {}
    for pos in positions:
        pos_data = recent_30[pos]
        analysis_results[pos] = {
            'hot_numbers': pos_data.value_counts().head(3).index.tolist(),
            'cold_numbers': pos_data.value_counts().tail(3).index.tolist(),
            'odd_ratio': float((pos_data % 2).sum() / 30),
            'big_ratio': float((pos_data >= 5).sum() / 30),
            'road_dist': [
                float((pos_data % 3 == 0).sum() / 30),
                float((pos_data % 3 == 1).sum() / 30),
                float((pos_data % 3 == 2).sum() / 30)
            ],
            'trend': "上升" if pos_data.tail(5).mean() > pos_data.head(25).mean() else "下降",
            'mean': float(pos_data.mean()),
            'std': float(pos_data.std())
        }

    # Copula 分析（使用真实模型数据）
    copula_data = {'mean_tau': 0.0, 'strongest_pair': 'N/A', 'max_tau': 0.0}
    if hasattr(predictor, 'copula_model') and predictor.copula_model is not None:
        if hasattr(predictor.copula_model, 'kendall_tau') and predictor.copula_model.kendall_tau is not None:
            tau = predictor.copula_model.kendall_tau
            copula_data = {
                'mean_tau': float(np.mean(np.abs(tau))),
                'max_tau': 0.0,
                'strongest_pair': 'N/A'
            }
            max_tau = 0.0
            for i in range(len(positions)):
                for j in range(i + 1, len(positions)):
                    if abs(tau[i, j]) > max_tau:
                        max_tau = abs(tau[i, j])
                        copula_data['strongest_pair'] = f"{positions[i]}-{positions[j]}"
            copula_data['max_tau'] = float(max_tau)

    # HMM 状态（使用真实模型输出）
    state_names_map = ['cold', 'hot', 'transition', 'mean_reversion']
    hmm_states = {}
    if hasattr(predictor, 'hmm_models'):
        for pos in positions:
            if pos in predictor.hmm_models:
                hmm = predictor.hmm_models[pos]
                recent_data = df[pos].values[-5:]
                try:
                    if hasattr(hmm, 'predict_states'):
                        states = hmm.predict_states(recent_data)
                        if len(states) > 0:
                            state_idx = int(states[-1]) % len(state_names_map)
                            state = state_names_map[state_idx]
                            if hasattr(hmm, 'get_state_probabilities'):
                                state_prob = float(np.max(hmm.get_state_probabilities(recent_data)))
                            else:
                                state_prob = 0.5
                        else:
                            state = 'unknown'
                            state_prob = 0.0
                    elif hasattr(hmm, 'state_posterior'):
                        # 【2026-11-03 修复·报告层接口错配】
                        # 生产 HMM(advanced_sequence.HiddenMarkovModel) 没有
                        # predict_states / get_state_probabilities；原 hasattr 恒 False
                        # ⇒ 五位状态恒 unknown(0.0)，走 if/else 而非 except，静默零告警
                        # （实测 2026-11-03 01:21 邮件报告：HMM状态 unknown × 5 位）。
                        # 注意：不能用 predict_proba 的 argmax —— 它返回 10 维数字分布，
                        # 拿它当状态会把「最看好的数字」误标成体制名。
                        _post = np.asarray(hmm.state_posterior(recent_data)).ravel()
                        if _post.size:
                            _idx = int(np.argmax(_post))
                            # 状态名表只有 4 个；实测 n_states 随位置自适应为 3/4/5，
                            # 直接 %4 会让 5 状态的第 5 个与 cold 重合（错位）。
                            if _post.size == len(state_names_map):
                                state = state_names_map[_idx]
                            else:
                                state = f'state_{_idx}(n={_post.size})'
                            state_prob = float(_post[_idx])
                        else:
                            state = 'unknown'
                            state_prob = 0.0
                    elif hasattr(hmm, 'predict_proba'):
                        # 再退一步：只拿到数字分布 → 明确标注为「数字峰值」，不冒充状态
                        _proba = np.asarray(hmm.predict_proba(recent_data)).ravel()
                        if _proba.size:
                            _d = int(np.argmax(_proba))
                            state = f'digit_peak({_d})'
                            state_prob = float(_proba[_d])
                        else:
                            state = 'unknown'
                            state_prob = 0.0
                    else:
                        logger.warning(
                            "  HMM状态分析跳过: %s 无 predict_states / state_posterior / predict_proba",
                            type(hmm).__name__,
                        )
                        state = 'unknown'
                        state_prob = 0.0
                except (AttributeError, TypeError, ValueError, IndexError, KeyError, RuntimeError) as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"  HMM状态分析失败: {e}")
                    state = 'unknown'
                    state_prob = 0.0
            else:
                state = 'unknown'
                state_prob = 0.0
            hmm_states[pos] = {
                'state': state,
                'probability': state_prob
            }

    analysis_data = {
        'copula': copula_data,
        'hmm_states': hmm_states,
        'form_analysis': {
            pos: {
                'hot_numbers': analysis_results[pos]['hot_numbers'],
                'cold_numbers': analysis_results[pos]['cold_numbers'],
                'odd_ratio': f"{analysis_results[pos]['odd_ratio']:.1%}",
                'big_ratio': f"{analysis_results[pos]['big_ratio']:.1%}",
                'trend': analysis_results[pos]['trend']
            }
            for pos in positions
        }
    }

    # ─────────────────────────────────────────
    # 4. 生成详细文本报告
    # ─────────────────────────────────────────
    logger.info("\n[4] 生成详细分析报告...")

    last_period = int(df['period'].iloc[-1])
    # 【M-24】原为裸 `str(last_period + 1)`：跨年时 2026365 → 2026366（正确应为 2027001），
    # 报告期号会指向一个不存在的期号。统一改用 compute_next_period（带开奖日历，
    # 跨年正确；无 date 时自动回退到等价旧行为）。
    try:
        from src.core.adaptive.period_calendar import compute_next_period

        _last_date = df['date'].iloc[-1] if 'date' in df.columns else None
        period = compute_next_period(last_period, _last_date)
    except (OSError, ValueError, KeyError, TypeError, IndexError, ImportError) as _pce:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[期号推算] compute_next_period 失败，回退 +1: {_pce}")
        period = str(last_period + 1)

    # 【兜底产出回写·客户指令 2026-10-06 固化】即时推理产出一经生成即回写为
    # 本周期预测文件（final_prediction.json, source=instant_inference）——
    # 后续任何 send_report 重跑都经 load_fresh 复用同一候选，保证兜底号码
    # 稳定、不因重跑漂移出第二套号码。回写失败不影响报告主路径。
    if prediction_source == "instant_inference":
        try:
            from pathlib import Path as _Path

            from src.core.config import LOGS_DIR as _LOGS_DIR

            atomic_write_json(
                _Path(_LOGS_DIR) / "final_prediction.json",
                {
                    "prediction_time": now_utc8().isoformat(),
                    "latest_period": str(last_period),
                    "next_period": str(period),
                    "source": "instant_inference",
                    "feature_config": {
                        "select_top": None,
                        "feature_selection_method": feature_selection_method,
                        "feature_cols": list(feature_cols),
                    },
                    "predictions": predictions,
                },
            )
            logger.info(
                "[兜底产出回写] 即时推理候选已写入 final_prediction.json "
                "(目标期 %s)——后续重跑将复用同一候选",
                period,
            )
        except (OSError, TypeError, ValueError) as _bw_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[兜底产出回写] 失败(不影响报告发送): %s", _bw_err)

    # 【台账补记·客户指令 2026-10-06】即时推理候选同构写入经验回放台账
    # (prediction_records.jsonl, kind=prediction)——主链失败由兜底产出时，该期
    # 不能在自学习(regret/经验回放 merit)里轮空。幂等闸：同 target_period 已有
    # 快照(主链已记或上次兜底已记)则跳过，绝不双记(merit JOIN 会重复计数)。
    if prediction_source == "instant_inference":
        try:
            from src.core.learning.experience_replay import (
                has_prediction_record,
                record_prediction_with_retry,
            )

            _t_period = int(period)
            if has_prediction_record(_t_period):
                logger.info(
                    "[replay·兜底补记] 第%s期已有预测快照，跳过补记(防双记)",
                    _t_period,
                )
            else:
                _per_strat = {
                    pos: (pred.get("top_k", []) if isinstance(pred, dict) else [])
                    for pos, pred in predictions.items()
                }
                _per_model = {
                    pos: (pred.get("model_top_k", {}) if isinstance(pred, dict) else {})
                    for pos, pred in predictions.items()
                }
                _fgs = [str(feature_selection_method)]
                try:
                    _eng_cfg = getattr(engineer, "config", None)
                    if _eng_cfg is not None:
                        _fgs.extend(
                            f"fg:{g}"
                            for g in (_eng_cfg.get_enabled_features() or [])
                            if g
                        )
                except (AttributeError, TypeError, ValueError, KeyError, RuntimeError) as _fge:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(
                        "[replay·兜底补记] 读取启用特征组失败(不影响补记): %s", _fge
                    )
                _fused_by_pos = {
                    pos: [float(x) for x in (pred.get("fused_probs") or [])[:10]]
                    for pos, pred in predictions.items()
                    if isinstance(pred, dict)
                    and len(pred.get("fused_probs") or []) >= 10
                }
                _period_confidence = None
                try:
                    _sums8 = {}
                    for pos, pred in predictions.items():
                        if not isinstance(pred, dict):
                            continue
                        _fp = pred.get("fused_probs") or []
                        if len(_fp) >= 10:
                            _sums8[pos] = float(sum(sorted(_fp, reverse=True)[:8]))
                        elif pred.get("probabilities"):
                            _sums8[pos] = float(sum(pred["probabilities"]))
                    if len(_sums8) == 5:
                        _vals = list(_sums8.values())
                        _period_confidence = {
                            "mean8": round(sum(_vals) / 5, 6),
                            "min8": round(min(_vals), 6),
                            "prod8": round(
                                _vals[0] * _vals[1] * _vals[2] * _vals[3] * _vals[4], 6
                            ),
                        }
                except (TypeError, ValueError, KeyError, IndexError, ZeroDivisionError) as _pce:  # 边界统一捕获（快照不带该字段，防御式）
                    logger.debug("[replay·兜底补记] 期置信度计算失败: %s", _pce)
                _ok, _meta = record_prediction_with_retry(
                    run_id=f"pred-{_t_period}-instant",
                    cycle=now_utc8().strftime("%Y-%m-%d"),
                    target_period=_t_period,
                    used_features={
                        "select_top": None,
                        "feature_selection_method": feature_selection_method,
                        "feature_cols": list(feature_cols),
                        "use_version": use_feature_version,
                    },
                    per_strategy_topk={"ensemble": _per_strat},
                    per_model_topk=_per_model,
                    feature_groups=_fgs,
                    contract_used={
                        "feature_cols": list(feature_cols),
                        "use_version": use_feature_version,
                    },
                    period_confidence=_period_confidence,
                    extra={
                        "_fused_by_pos": _fused_by_pos,
                        "_probability_export": "probability_export.v1",
                        "_instant_inference": True,
                    },
                    run_logger=logger,
                )
                if _ok:
                    logger.info(
                        "[replay·兜底补记] 即时推理快照已记录 period=%s meta=%s",
                        _t_period,
                        _meta,
                    )
                else:
                    logger.warning(
                        "[replay·兜底补记] 重试后仍失败(自学习该期将轮空): %s", _meta
                    )
        except (OSError, ValueError, TypeError, KeyError) as _re_err:  # 边界统一捕获（补记失败不影响报告发送）
            logger.warning(
                "[replay·兜底补记] 失败(不影响报告发送): %s", _re_err, exc_info=True
            )

    # 加载训练信息
    training_info = {
        'model_version': 'V10.4',
        'training_time': 0,
        'feature_count': len(feature_cols),
        'data_count': len(df),
        'latest_period': str(df['period'].iloc[-1]),
        'training_status': 'SUCCESS'
    }

    import json
    from pathlib import Path
    # 【修复 2026-08-19】原路径 Path(__file__).parent.parent/'logs' 指向不存在的 src/logs，
    # 且无条件 training_info={} 清空了上面的硬编码默认值 → 归档 training_info 恒空(0/148)。
    # 改用顶部 LOGS_DIR(项目根 logs/)，仅在 json 存在且非空时覆盖默认值。
    training_info_path = LOGS_DIR / 'training_info.json'
    if training_info_path.exists():
        try:
            with open(training_info_path, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if loaded:
                training_info = loaded
        except (OSError, ValueError) as _e:  # 边界统一捕获异常并记录（含异常对象）
            # [Tier-1] 训练信息读取失败会让报告"训练信息"章静默为空且无人知晓，须留痕
            logger.warning(f"读取 {training_info_path} 失败(训练信息章将用默认值): {_e}")

    # 【V10.4】版本展示口径：文件里的 model_version 是"上次训练时"写的旧值，
    # 升级代码后不重训就会让邮件继续显示旧版本。展示一律取当前代码版本，旧值备查。
    from src.core.utils.version_display import normalize_version_fields as _norm_ver

    _rec = str((training_info or {}).get('model_version') or '').strip()
    training_info = _norm_ver(training_info)
    if _rec and _rec != training_info.get('model_version'):
        logger.info(f"[版本] training_info 记录 {_rec} → 邮件展示统一为 {training_info['model_version']}")

    # 【V2修复】读取日循环佐证链结果，包含首次/二次/三次预测验证
    # 优先使用外部传入的 verification_results（如 auto_scheduler_v8 调用时）
    if verification_results is None:
        # 【修复 2026-08-19】原在此处用 Path(__file__).parent.parent/'logs' 局部重定义
        # LOGS_DIR，实际指向不存在的 src/logs → 独立运行时佐证文件永远读不到。
        # 顶部已 from src.core.config import LOGS_DIR（项目根 logs/），直接使用。
        verification_results = {}
        verification_files = {
            'first_verification':  'first_prediction_verification.json',
            'second_verification': 'second_prediction_verification.json',
            'third_verification':  'third_prediction_verification.json',
            'final_verification':  'prediction_verification.json',
            'deep_strategy':       'deep_strategy_optimization.json',
        }
        for key, filename in verification_files.items():
            fp = LOGS_DIR / filename
            if fp.exists():
                try:
                    with open(fp, 'r', encoding='utf-8') as vf:
                        verification_results[key] = json.load(vf)
                    logger.info(f"  佐证结果已读取: {filename}")
                except (OSError, ValueError) as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"  佐证结果读取失败: {filename}: {e}")

    # 【策略驱动·报告展示】读取本预测采用的策略（来自 final_prediction.json / prediction_preview.json）
    _strat_info = "（未启用策略驱动 / 默认动态权重）"
    try:
        for _sf in ["final_prediction.json", "prediction_preview.json"]:
            _sp = LOGS_DIR / _sf
            if _sp.exists():
                with open(_sp, encoding='utf-8') as _f:
                    _sj = json.load(_f)
                _scfg = _sj.get('selected_strategy_config') or _sj.get('selected_strategy')
                if _scfg:
                    if isinstance(_scfg, dict):
                        _sn = _scfg.get('name', _scfg)
                        _sm = _scfg.get('ensemble_method', 'weighted_average')
                        _fs = _scfg.get('feature_selection', 'all')
                        _strat_info = f"{_sn}（集成={_sm}, 特征={_fs}）"
                    else:
                        _strat_info = str(_scfg)
                    break
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as _se:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[策略驱动·报告] 读取选中策略失败: {_se}")

    text_report = f"""
================================================================================
排列五高阶数理分析预测系统 V10.4
第{period}期推理研究分析报告
================================================================================

【一、数据概况】
分析数据量: {len(df)} 条历史记录
数据期号范围: {df['period'].min()} - {df['period'].max()}
分析窗口: 最近30期

【二、模型信息】
模型版本: {training_info.get('model_version', 'V10.4')}
训练状态: {training_info.get('training_status', 'SUCCESS')}
训练时间: {training_info.get('training_time', 0):.2f} 秒
特征数量: {training_info.get('feature_count', len(feature_cols))}
最新数据期号: {training_info.get('latest_period', str(df['period'].iloc[-1]))}

【三、佐证链验证结果】（首次/二次/三次预测验证，用于验证预测稳健性）
""" + _format_verification_report(verification_results) + """

【四、近期开奖回顾（最近10期）】
"""

    # 【复盘·2026-08-16】插入上期预测 vs 实际 命中复盘(来自日循环任务14b 生成的 latest_review.json)
    _logs_dir = Path(__file__).resolve().parent.parent.parent / "logs"
    _review_json = _logs_dir / "latest_review.json"
    if _review_json.exists():
        try:
            _rv = json.loads(_review_json.read_text(encoding="utf-8"))
            _pn = {"wan": "万", "qian": "千", "bai": "百", "shi": "十", "ge": "个"}
            _marks = "".join(f"{_pn[p]}{'✅' if _rv.get('hits', {}).get(p) else '❌'}" for p in ["wan", "qian", "bai", "shi", "ge"])
            _actual = " ".join(str(_rv.get('actual', {}).get(p)) for p in ["wan", "qian", "bai", "shi", "ge"])
            text_report += (
                f"\n  ▶ 上期(第{_rv.get('period')}期)复盘：实际 {_actual} | "
                f"{_marks} = {_rv.get('hit_count')}/5 | 策略 {_rv.get('strategy')}\n"
            )
        except (OSError, ValueError, AttributeError, TypeError, KeyError) as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[复盘·邮件] 读取 latest_review.json 失败(非阻断): {_e}")

    for idx, row in recent_10.iterrows():
        text_report += f"  第{int(row['period'])}期: {int(row['wan'])}{int(row['qian'])}{int(row['bai'])}{int(row['shi'])}{int(row['ge'])}\n"

    text_report += "\n【四、各位置深度分析】\n"

    for pos in positions:
        result = analysis_results[pos]
        hmm_state = analysis_data['hmm_states'][pos]
        text_report += f"""
{position_names[pos]}分析:
  热号(近30期出现频率最高): {result['hot_numbers']}
  冷号(近30期出现频率最低): {result['cold_numbers']}
  奇偶比: {result['odd_ratio']:.1%} (奇数占比)
  大小比: {result['big_ratio']:.1%} (大数占比,大数>=5)
  012路分布: 0路={result['road_dist'][0]:.1%}, 1路={result['road_dist'][1]:.1%}, 2路={result['road_dist'][2]:.1%}
  均值: {result['mean']:.2f}, 标准差: {result['std']:.2f}
  趋势判断: {result['trend']}
  HMM状态: {hmm_state['state']} (置信度: {hmm_state['probability']:.1%})
"""

    text_report += f"""
【五、跨位置关联分析 (Copula模型)】
最强关联位置对: {analysis_data['copula']['strongest_pair']}
Kendall's tau: {analysis_data['copula']['max_tau']:.4f}
平均关联强度: {analysis_data['copula']['mean_tau']:.4f}

【六、模型预测推荐号码】(基于Stacking+HMM+Copula+BSTS+Mamba+iTransformer 6模型融合)
   采用策略: {_strat_info}
"""

    for pos in positions:
        pred = predictions[pos]
        top_8 = pred['top_k']
        top_5 = pred['top_k'][:5]
        top_3 = pred['top_k'][:3]

        # 从 full_distribution 提取 top 概率
        full_dist = pred.get('full_distribution', pred.get('probabilities', []))
        top_probs = []
        for idx_val in top_3:
            if isinstance(full_dist, list) and idx_val < len(full_dist):
                top_probs.append(f'{full_dist[idx_val]:.1%}')
            else:
                top_probs.append('N/A')

        text_report += f"""
{position_names[pos]}:
  推荐8个号码: {top_8}
  推荐5个号码: {top_5}
  推荐3个号码: {top_3}
  置信度: {top_probs}
"""

    # 【2026350】无技能期校准层标注（无该元数据时返回空串，报告逐字不变）。
    _calib_note = _format_calibration_note(predictions)
    if _calib_note:
        text_report += "\n" + _calib_note + "\n"

    text_report += f"""
【七、高阶数理方法应用】
1. Stacking集成模型 (RF+GB+ET+AdaBoost) — 多基模型集成
2. 隐马尔可夫模型(HMM) — GMM发射概率+自适应状态数
3. Copula联合分布 — 捕捉位置间非线性依赖
4. 贝叶斯结构时序模型(BSTS) — 趋势+季节+异常检测
5. Mamba选择性状态空间模型 — O(L)线性复杂度序列建模
6. iTransformer变量维度注意力 — 位置间动态交互建模
7. 贝叶斯不确定性量化 — 概率校准+共形预测+认知/偶然分解
8. 特征工程 — 多尺度特征提取+漂移检测

【八、风险提示】
1. 彩票本质是概率游戏，任何模型均只能提升概率优势，无法保证100%中奖
2. 本报告仅用于数理研究与规律分析，不构成购彩建议
3. 请理性购彩，量力而行

================================================================================
报告生成时间: {now_utc8().strftime('%Y-%m-%d %H:%M:%S')}
排列五高阶数理分析预测系统 V10.4 | 增强版
================================================================================
"""

    # ─────────────────────────────────────────
    # 5. 发送邮件（带重试机制 + 同期限去重）
    # ─────────────────────────────────────────
    # 【去重熔断】防止同一期被重复发邮件（典型场景：日常循环 send_report 与独立 analyze
    # 并发，或同一进程被多次触发）。
    #   - 同一期 6 小时内已成功发送(status=sent) -> 跳过发送（预测仍归档）
    #   - 同一期 10 分钟内正"发送中"(status=sending, 防同刻并发双发) -> 跳过
    # 关键：status=sent 仅在真正发送成功后才写入，避免"发送失败却误判已发"导致丢信。
    _email_lock_path = LOGS_DIR / "email_send_lock.json"
    _send_allowed = True
    try:
        if send_email and _email_lock_path.exists():
            _now = time.time()
            try:
                _lock = json.loads(_email_lock_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):  # 步骤1：先补留痕（下一步再收窄类型）
                logger.debug("[去重] 锁文件解析失败(按无锁处理): %s", _email_lock_path)
                _lock = {}
            _same_period = _lock.get('period') == period
            _ts = _lock.get('ts')
            _elapsed = (_now - float(_ts)) if _ts else 1e9
            _status = _lock.get('status', 'sent')
            if _same_period and (
                (_status == 'sent' and _elapsed < 6 * 3600) or
                (_status == 'sending' and _elapsed < 10 * 60)
            ):
                logger.warning(
                    f"[去重] 第{period}期邮件已在 {_elapsed:.0f}s 前发送/发送中"
                    f"({_status})，本次跳过重复发送（预测仍归档）"
                )
                _send_allowed = False
    except (OSError, ValueError, TypeError, KeyError) as _dle:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[去重] 锁检查失败(按正常发送): {_dle}")

    # 【去重·占位】发送前先落 reservation(status=sending)，降低同刻并发双发概率；
    # 真正 sent 标记仅在发送成功后才写（见下方），避免发送失败却误判已发而丢信。
    if send_email and _send_allowed:
        try:
            # 【M-2 加固·2026-09-22】原子写：避免同刻并发双发时 write_text 中途被调度切换
            # 写出半截锁(解析失败回退默认 -> 去重熔断失效 -> 重复发信)。
            atomic_write_json(
                _email_lock_path,
                {'period': period, 'ts': time.time(), 'status': 'sending'},
            )
        except (OSError, TypeError, ValueError) as _e:  # 边界统一捕获异常并记录（含异常对象）
            # [Tier-1] 防重锁"发送中"状态写不进去 = 并发/重入时可能重复发信，必须可见
            logger.warning(f"[邮件防重锁] 写入 sending 状态失败(已忽略): {_e}")

    logger.info("\n[5] 发送邮件...")

    html_report = generate_html_report(
        period, predictions, analysis_data, len(df),
        str(df['period'].iloc[-1]), str(df['period'].iloc[0]),
    )

    # 【2026350】校准层状态：无技能期的 top8 排序仅供参考（随邮件正文与 HTML 同步）。
    if _calib_note:
        html_report = _inject_section_before_close(
            html_report,
            (
                "<section style='margin-top:18px;padding:12px 14px;border-left:4px solid "
                "#d97706;background:#fffbeb;border-radius:6px;font-size:13px;color:#78350f;"
                "line-height:1.8'>"
                "<div style='font-weight:600;margin-bottom:6px'>校准层状态</div>"
                "<div>" + _calib_note.replace("\n", "<br>") + "</div>"
                "</section>"
            ),
        )

    # 【2026-10-20·复检建议③】覆盖保证说明：把"8 码"的**确定性事实**写进交付，防预期错配。
    # 依据（2026-10-20 实测）：Top-8 期望命中率是数学恒等 0.80（8 个不同号码 × 开奖均匀），
    # 五位全中 0.8^5 = 32.77%，二者与模型/算法无关；任何 8 码方案的期望覆盖完全相同。
    # 故此处只陈述组合数学事实，不作中奖率承诺。可用 PL5_COVERAGE_NOTE=0 关闭该段落。
    if str(os.environ.get("PL5_COVERAGE_NOTE", "1")).strip().lower() not in (
        "0",
        "false",
        "off",
        "no",
    ):
        html_report = _inject_section_before_close(
            html_report,
            (
                "<section style='margin-top:18px;padding-top:12px;"
                "border-top:1px solid #d8dee4;font-size:12px;color:#57606a;line-height:1.7'>"
                "<div style='font-weight:600;margin-bottom:4px'>"
                "覆盖保证说明（非中奖率提升承诺）</div>"
                "<div>本报告每位置给出 8 个不同号码 ⇒ 单位置命中概率 <b>80%</b>（=8/10），"
                "五位同时命中概率 <b>32.77%</b>（=0.8<sup>5</sup>）。</div>"
                "<div>上述两值由组合数学决定，<b>与模型/算法无关</b>；"
                "任何 8 码方案的期望覆盖完全相同。</div>"
                "<div>报告中的概率分布用于研究与审计，不构成投注建议。</div>"
                "</section>"
            ),
        )

    # 【科研平台·完整接骨】若传入科研台账摘要, 追加到报告正文与 HTML
    if research_summary:
        text_report += f"\n【九、科研平台摘要】\n{research_summary}\n"
        _safe_summary = research_summary.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html_report = _inject_section_before_close(html_report, (
            f"<section style='margin-top:16px;border-top:1px solid #ddd;padding-top:12px'>"
            f"<h2 style='font-size:15px;margin:0 0 8px'>科研平台摘要</h2>"
            f"<pre style='white-space:pre-wrap;font-family:monospace;font-size:12px'>{_safe_summary}</pre>"
            f"</section>"
        ))

    # 【2026-09-01·客户诉求】智能体知识简报（第十章节）：把自学习跨周期积累的
    # 知识(绩效/建议库/参数基线/经验回放/变化点台账/元选择器)以人可读形式随报告
    # 呈现, 让客户直接看到模块"知道什么、得出什么结论"。防御式读取, 简报缺失
    # (如首个周期尚未生成)时静默跳过, 不影响报告发送。
    try:
        _kb_path = Path(__file__).resolve().parent.parent.parent / 'logs' / 'agent_knowledge_brief.json'
        if _kb_path.exists():
            _kb = json.loads(_kb_path.read_text(encoding='utf-8'))
            _kb_lines = []
            _gen_at = _kb.get('generated_at', '')
            if _gen_at:
                _kb_lines.append(f"简报生成时间: {_gen_at}")
            for _c in (_kb.get('conclusions') or []):
                _kb_lines.append(f"  ▶ {_c}")
            _cp = (_kb.get('changepoint') or {})
            if _cp.get('open_events'):
                for _oe in _cp['open_events'][:5]:
                    _kb_lines.append(
                        f"  ▶ 变化点观测中 [{_oe.get('position')}]: 超频 {_oe.get('over_digits')}"
                        f"（已持续 {_oe.get('n_windows_observed')} 个监测窗, 自动跟踪后验甄别）"
                    )
            if _kb_lines:
                text_report += "\n【十、智能体知识简报（自学习跨周期积累）】\n" + "\n".join(_kb_lines) + "\n"
                _safe_kb = "\n".join(_kb_lines).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                html_report = _inject_section_before_close(html_report, (
                    f"<section style='margin-top:16px;border-top:1px solid #ddd;padding-top:12px'>"
                    f"<h2 style='font-size:15px;margin:0 0 8px'>智能体知识简报（自学习跨周期积累）</h2>"
                    f"<pre style='white-space:pre-wrap;font-family:monospace;font-size:12px'>{_safe_kb}</pre>"
                    f"</section>"
                ))
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as _kbe:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[知识简报·报告] 呈现失败(非阻断): {_kbe}")

    # 【2026-09-27·方案A 消费闭环】校正建议待批准清单 + 过程观察摘要：
    # 此前 get_suggestion_report 无主链调用方，报告链只渲染 agent_knowledge_brief.json，
    # correction_advisory 队列与 B/C-0+ 观察台账在报告侧无人读（半截死代码）。
    # 本区块把日报告接成真实消费入口：待批准清单（含批准命令提示）+ 感知台账摘要。
    # 防御式 fail-open，缺失/异常静默跳过，不影响报告发送。
    try:
        _root_adv = Path(__file__).resolve().parent.parent.parent
        _adv_lines = []
        _shp = _root_adv / 'models' / 'suggestion_history.json'
        if _shp.exists():
            _sh_raw = json.loads(_shp.read_text(encoding='utf-8'))
            _sh_hist = _sh_raw.get('suggestions') if isinstance(_sh_raw, dict) else _sh_raw
            _pending_adv = [
                _r for _r in (_sh_hist or [])
                if isinstance(_r, dict)
                and _r.get('category') == 'correction_advisory'
                and _r.get('status') == 'pending'
            ]
            if _pending_adv:
                _adv_lines.append(
                    f"待人工批准 correction_advisory ×{len(_pending_adv)}"
                    f"（批准: python scripts/approve_correction.py --id <id>，预览加 --dry-run，"
                    f"撤销用 --revoke）"
                )
                for _r in _pending_adv[-5:]:
                    _sm = _r.get('source_metrics') or {}
                    _adv_lines.append(
                        f"  ▶ [{_r.get('id')}] {_sm.get('position')}位 digit{_sm.get('digit')} "
                        f"{_sm.get('direction')}（σ={_sm.get('sigma')}，"
                        f"有效持续≈{_sm.get('approx_persistence_draws')}期，"
                        f"确认尺度{_sm.get('confirmed_scales')}）→ {_sm.get('recommended_action')}"
                    )
        _obs_sum = []
        _obp = _root_adv / 'logs' / 'self_learning_observations.jsonl'
        if _obp.exists():
            _ob_tail = _obp.read_text(encoding='utf-8').strip().splitlines()[-8:]
            for _ln in _ob_tail:
                try:
                    _o = json.loads(_ln)
                except (ValueError, TypeError):  # 步骤1：先补留痕（下一步再收窄类型）
                    logger.debug("[校正建议·报告] 观察台账行解析失败(跳过): %.120r", _ln)
                    continue
                _oc = _o.get('category')
                if _oc == 'process_integrity':
                    _opl = _o.get('payload') or {}
                    _obs_sum.append(
                        f"  ▶ 过程完整性: status={_opl.get('process_status')}（{str(_o.get('timestamp', ''))[:16]}）"
                    )
                elif _oc == 'deviation_trajectory':
                    _opl = _o.get('payload') or {}
                    _obs_sum.append(
                        f"  ▶ 偏差轨迹: 候选{_opl.get('n_candidates')}条 / "
                        f"时机信号{len(_opl.get('correction_timing_shadow') or [])}条"
                        f"（{str(_o.get('timestamp', ''))[:16]}）"
                    )
                elif _oc == 'correction_advisory':
                    _opl = _o.get('payload') or {}
                    _obs_sum.append(
                        f"  ▶ 校正建议观察: {_opl.get('n_advisories')}条（{str(_o.get('timestamp', ''))[:16]}）"
                    )
        if _adv_lines or _obs_sum:
            _adv_out = []
            _adv_out += _adv_lines
            if _obs_sum:
                _adv_out.append("近几轮感知台账摘要（B路径/C-0+）:")
                _adv_out += _obs_sum[-5:]
            text_report += (
                "\n【校正建议待批准（方案A·人工评审入口）】\n" + "\n".join(_adv_out) + "\n"
            )
            _safe_adv = "\n".join(_adv_out).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            html_report = _inject_section_before_close(html_report, (
                f"<section style='margin-top:16px;border-top:1px solid #ddd;padding-top:12px'>"
                f"<h2 style='font-size:15px;margin:0 0 8px'>校正建议待批准（方案A·人工评审入口）</h2>"
                f"<pre style='white-space:pre-wrap;font-family:monospace;font-size:12px'>{_safe_adv}</pre>"
                f"</section>"
            ))
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as _adle:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[校正建议·报告] 呈现失败(非阻断): {_adle}")

    # 【2026-09-02 优化】三轮佐证共识（排名稳健性）：把共识结果真正呈现在报告中，
    # 让"佐证"从孤立 JSON 升级为可读章节。防御式读取，缺失时静默跳过（非阻断）。
    try:
        _cs_path = Path(__file__).resolve().parent.parent.parent / 'logs' / 'verification_consensus.json'
        if _cs_path.exists():
            _cs = json.loads(_cs_path.read_text(encoding='utf-8'))
            _cs_text, _cs_html = _format_consensus_section(_cs)
            if _cs_text:
                text_report += (
                    "\n【十一、三轮佐证共识（排名稳健性）】\n" + _cs_text + "\n"
                )
                html_report = _inject_section_before_close(html_report, _cs_html)
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as _cse:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[佐证共识·报告] 呈现失败(非阻断): {_cse}")

    # 【2027-01-02 立项·和尾形态学链】辅助信号只读段落：读 results/hewei_chain/latest.json。
    # 硬边界：只呈现，不参与主预测；默认关闭时该文件不存在 → 静默跳过（fail-open）。
    try:
        from src.core.hewei.report import build_email_section as _hw_build
        from src.core.hewei.report import read_latest as _hw_read

        _hw_latest = _hw_read(Path(__file__).resolve().parent.parent.parent / 'results')
        if _hw_latest:
            _hw_text = _hw_build(_hw_latest)
            if _hw_text:
                text_report += "\n【十二、和尾形态学链（辅助信号·只读）】\n" + _hw_text + "\n"
                _safe_hw = (
                    _hw_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                )
                html_report = _inject_section_before_close(html_report, (
                    f"<section style='margin-top:16px;border-top:1px solid #ddd;padding-top:12px'>"
                    f"<h2 style='font-size:15px;margin:0 0 8px'>和尾形态学链（辅助信号·只读）</h2>"
                    f"<pre style='white-space:pre-wrap;font-family:monospace;font-size:12px'>"
                    f"{_safe_hw}</pre>"
                    f"</section>"
                ))
    except (OSError, ValueError, AttributeError, TypeError, KeyError, ImportError) as _hwe:
        logger.warning(f"[和尾链·报告] 呈现失败(非阻断): {_hwe}")

    # 【F-06 安全治理】凭据读取顺序（无新增第三方依赖，纯标准库）：
    #   1) 环境变量 PL5_AUTH_CODE / PL5_EMAIL / PL5_RECIPIENT（最高优先，CI/容器场景）
    #   2) config/email_config.prod.json（gitignored 显式生产密钥，绝不入库）
    #   3) config/email_config.json（gitignored 本地兜底，保持现状不破坏生产）
    #   4) 旧路径 email_config.json（兼容）
    #   5) 占位默认值（仅用于无配置时的安全失败）
    # 所有含凭据的 json 均已在 .gitignore 忽略，不会进入版本库。
    import os as _os
    # 【S-06】优先从仓库根 .env 加载凭据（python-dotenv 已有依赖；缺失/未装时静默走原路径）
    try:
        from dotenv import load_dotenv as _load_dotenv

        _load_dotenv(str(Path(__file__).resolve().parents[2] / '.env'))
    except ImportError:
        pass
    _cfg_dir = Path(__file__).parent.parent.parent / 'config'
    config_path_prod = _cfg_dir / 'email_config.prod.json'
    config_path_new = _cfg_dir / 'email_config.json'
    config_path_old = Path(__file__).parent.parent.parent / 'email_config.json'

    sender_email = _os.environ.get('PL5_EMAIL', '')
    auth_code = _os.environ.get('PL5_AUTH_CODE', '')
    recipient_email = _os.environ.get('PL5_RECIPIENT', '')

    _cfg_source = 'env'
    if not auth_code:
        for _cp in (config_path_prod, config_path_new, config_path_old):
            if _cp.exists():
                try:
                    with open(_cp, 'r', encoding='utf-8') as _f:
                        _ec = json.load(_f)
                    sender_email = sender_email or _ec.get('from_email', '')
                    auth_code = auth_code or _ec.get('auth_code', '')
                    recipient_email = recipient_email or _ec.get('to_email', '')
                    _cfg_source = str(_cp)
                    if auth_code:
                        break
                except (OSError, ValueError, AttributeError) as _ce:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"读取邮件配置失败 {_cp}: {_ce}")
        if not auth_code:
            logger.warning(
                f"未找到任何邮件凭据来源(环境变量/config/*.json)。\n"
                f"候选路径: {config_path_prod}, {config_path_new}, {config_path_old}"
            )
            sender_email = sender_email or 'your_email@qq.com'
            auth_code = 'your_auth_code'
            recipient_email = recipient_email or sender_email

    # 【F-06 安全自检】占位符/空凭据 → 阻断发信，避免无效重试与日志噪音
    if not auth_code or auth_code == 'your_auth_code' or not sender_email:
        logger.error(
            "  [F-06] 邮件凭据无效(占位符或空缺)，已阻断发送。请通过环境变量或 "
            "gitignored 的 config/email_config.prod.json 提供真实凭据。"
        )
        send_email = False

    logger.info(f"  [F-06] 邮件凭据来源: {_cfg_source} (env覆盖优先)")

    # 发送邮件（最多重试3次，间隔递增）
    email_sent = False
    email_attempted = False
    max_retries = 3
    retry_delays = [5, 15, 30]  # 秒
    if not send_email:
        logger.warning("  [熔断] send_email=False，已阻断邮件发送（预测仍归档，不做基于退化模型的动作）")
    for attempt in range(max_retries):
        if not send_email or not _send_allowed:
            break
        email_attempted = True
        try:
            sender = EmailSender(sender_email, auth_code)
            sender.send_report(
                recipient_email=recipient_email,
                subject=f"排列五第{period}期预测分析报告 V10.4 - {now_utc8().strftime('%Y-%m-%d')}",
                html_content=html_report,
                text_content=text_report
            )
            logger.info(f"  邮件发送成功: {recipient_email}")
            email_sent = True
            break
        except smtplib.SMTPAuthenticationError as auth_err:
            logger.error(f"  SMTP认证失败（账号或授权码错误），不再重试: {auth_err}")
            break
        # O-74: ssl.SSLError 是 OSError 子类、**不是** SMTPException 子类。
        # 2026-10-13 实测 send_report 首轮抛 [SSL: WRONG_VERSION_NUMBER]（对端瞬时非TLS响应），
        # 旧代码落入下方通用 except Exception 直接 break ⇒ 内层 3 次重试形同虚设，
        # 全靠 WorkflowOrchestrator 外层重试兜底。此处并入重试分支，语义与 SMTPException 一致。
        #
        # O-74-D（2026-10-14 补全）：同类瞬时故障不止 SSL——socket.gaierror（DNS 瞬时失败）、
        # TimeoutError / ConnectionError（含 Reset/Refused/Aborted）**同样**是 OSError 族、
        # 同样不是 SMTPException 子类，10-13 只补了 ssl.SSLError ⇒ 其余仍会落进通用 except
        # 直接 break，**同一根因的丢信风险原样保留**。此处显式全部并入。
        # 刻意**不含** FileNotFoundError / PermissionError 等非瞬时 OSError 子类 —— 对
        # 配置/附件类错误做 3 次重试只会白白拖长 50s，无收益。
        # 注意顺序：SMTPAuthenticationError 分支在前（它是 SMTPException 子类），不受影响。
        except (
            smtplib.SMTPException,
            ssl.SSLError,
            socket.gaierror,
            TimeoutError,
            ConnectionError,
        ) as smtp_err:
            if attempt < max_retries - 1:
                delay = retry_delays[attempt] if attempt < len(retry_delays) else 30
                logger.warning(f"  SMTP/SSL错误第{attempt+1}次，{delay}秒后重试: {smtp_err}")
                time.sleep(delay)
            else:
                logger.error(f"  SMTP发送失败，已达最大重试次数: {smtp_err}")
        except Exception as e:  # 【保留宽泛·已评估】邮件发送最后一道兜底：未知异常必须终止本轮发送但不能拖垮报告/归档主链；已 ERROR+堆栈留痕，监控 email_sent/email_attempted 与 logs/system.log
            logger.error(f"  邮件发送异常: {e!s}", exc_info=True)
            break

    # 【去重·落盘】仅在真正发送成功后标记 status=sent（修复：原实现在发送前就写锁，
    # 若发送失败仍误判已发，会导致合法重发被 6h 窗口拦截而丢信）。
    if email_sent:
        try:
            _email_lock_path.write_text(
                json.dumps({'period': period, 'ts': time.time(), 'status': 'sent'},
                           ensure_ascii=False),
                encoding='utf-8'
            )
        except (OSError, TypeError, ValueError) as _e:  # 边界统一捕获异常并记录（含异常对象）
            # [Tier-1] "已发送"状态写不进去 = 下轮无法判定该期已发，可能重复发送，必须可见
            logger.warning(f"[邮件防重锁] 写入 sent 状态失败(已忽略): {_e}")

    if not email_sent:
        # O-74-C（2026-10-13 实测事故）：发送失败后 `sending` 占位**从未回滚**，
        # 而去重窗口对 status=sending 有 10min 拦截 ⇒ WorkflowOrchestrator 的 2s/4s 级
        # 重试必然落在该窗口内被"去重"吞掉；外层却仍报 SUCCESS 并打 ✓ ⇒ 邮件静默丢失
        # （本周期 05:25:58 SSL 失败 → 05:26:07 重试被判"38s 前发送中"跳过 → 客户零收信）。
        # 此处显式回滚为 failed（ts=0 让 _elapsed 取极大值，双重保险放行重试）。
        if email_attempted:
            try:
                atomic_write_json(
                    _email_lock_path,
                    {'period': period, 'ts': 0.0, 'status': 'failed'},
                )
                logger.warning("[邮件防重锁] 发送失败，sending 占位已回滚为 failed（放行后续重试）")
            except (OSError, TypeError, ValueError) as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[邮件防重锁] 回滚 sending 状态失败(已忽略): {_e}")
        logger.info("\n[备用方案] 保存报告到本地文件...")

        from src.core.config import RESULTS_DIR
        report_path = RESULTS_DIR / f"prediction_{period}_report.txt"
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(text_report)
        logger.info(f"  报告已保存: {report_path}")

        html_path = RESULTS_DIR / f"prediction_{period}_report.html"
        with open(html_path, 'w', encoding='utf-8') as f:
            f.write(html_report)
        logger.info(f"  HTML报告已保存: {html_path}")

    # ─────────────────────────────────────────
    # 6. 输出报告摘要
    # ─────────────────────────────────────────
    logger.info("\n" + "=" * 80)
    logger.info("[预测结果摘要]")
    logger.info("=" * 80)
    logger.info(f"  采用策略: {_strat_info}")

    for pos in positions:
        logger.info(f"\n{position_names[pos]}:")
        logger.info(f"  8码: {predictions[pos]['top_k']}")
        logger.info(f"  5码: {predictions[pos]['top_k'][:5]}")
        logger.info(f"  3码: {predictions[pos]['top_k'][:3]}")

    # 计算总执行时间
    end_time = time.time()
    total_duration = end_time - start_time
    logger.info(f"\n总执行时间: {total_duration:.2f} 秒")
    logger.info(f"结束时间: {time.strftime('%H:%M:%S')}")

    # 检查是否在「邮件发送名义时刻」前完成（名义时刻真源见 _send_report_deadline_hm）
    # ⚠️ 语义澄清（2026-10-13 复核，勿再"修"）：日循环在 T 日 23:20 启动、T+1 日 05:26 收尾，
    # 产出的预测供 **T+1 日 21:25 开奖**使用 ⇒ 这里的 deadline 是**完成时刻所在日**（T+1）的
    # 发送名义时刻，凌晨 05:26 尚未到 ⇒ 判 ✓ 是正确的。曾一度改为"与当日实际耗时比较"，
    # 实测会把每轮正常的 ✓ 全翻成 WARNING，属误改，已撤回。
    # 【2026-10-14 补充·随 23:01 锚点平移】名义时刻不再硬编码 20:15（旧表值）：时间表平移后
    # 为 21:16，硬编码会让正常送达反被判超期。语义（完成时刻所在日）保持不变。
    current_time = time.localtime()
    _dl_hour, _dl_min = _send_report_deadline_hm()
    _dl_text = f"{_dl_hour:02d}:{_dl_min:02d}"
    if (current_time.tm_hour, current_time.tm_min) < (_dl_hour, _dl_min):
        # O-74: 原打点无条件打 ✓，2026-10-13 实测邮件 SSL 失败时仍输出「✓ 预测和邮件发送在…前完成」
        # ⇒ 静默成功，与同秒的 ERROR 自相矛盾。改为按发送结果分档，失败必须显式可见。
        if email_sent:
            logger.info(f"✓ 预测和邮件发送在{_dl_text}前完成")
        elif email_attempted:
            logger.warning(f"⚠ 预测在{_dl_text}前完成，但邮件发送失败（报告已本地落盘，不静默成功）")
        else:
            logger.info(f"✓ 预测在{_dl_text}前完成（本轮未请求发送邮件）")
    else:
        if email_sent:
            logger.warning(f"⚠ 预测和邮件发送超过{_dl_text}")
        elif email_attempted:
            logger.warning(f"⚠ 超过{_dl_text}，且邮件发送失败（报告已本地落盘，不静默成功）")
        else:
            logger.warning(f"⚠ 超过{_dl_text}，本轮未请求发送邮件")

    logger.info("\n" + "=" * 80)
    logger.info("V10.4 模型推理分析完成!")
    logger.info("=" * 80)

    # ─────────────────────────────────────────
    # 【新增】预测归档：把邮件含的全部有效信息写入按期号键控的储存文档
    #   路径: data/archive/prediction_archive.json + reports/prediction_{period}.html
    #   防御式：任何异常都不影响邮件发送主路径
    # ─────────────────────────────────────────
    try:
        from scripts.prediction_archive import save_prediction
        # 捕获预测时实际选定的策略(适配器 context_best 的实时最优策略)，写入归档供知识图谱真实归因
        _live_strategy = None
        try:
            import json
            from pathlib import Path
            _adp = Path(__file__).resolve().parent.parent.parent / "models" / "strategy_adaptor_state.json"
            if _adp.exists():
                _cb = json.loads(_adp.read_text(encoding="utf-8")).get("context_best", {}) or {}
                # 【修复 2026-08-19】原 next(iter(_cb.values())) 只取第一个策略名、丢上下文；
                # 改落盘完整 context_best {context: strategy}，保留真实归因信息
                _live_strategy = _cb if _cb else None
        except (OSError, ValueError, AttributeError, TypeError):  # 步骤1：先补留痕（下一步再收窄类型）
            logger.debug("[归档] 读取策略适配器状态失败(忽略): %s", _adp)
            _live_strategy = None
        # 【修复 2026-08-19】model_info 此前未传 → 归档 model_info 恒空(0/148)。
        # 落盘模型运行时配置(集成方法/特征数/特征选择方式/是否策略驱动)
        model_info = {
            'model_version': training_info.get('model_version', 'V10.4'),
            'ensemble_method': getattr(predictor, 'ensemble_method', 'weighted_average'),
            'feature_count': len(feature_cols) if feature_cols else 0,
            'feature_selection_method': feature_selection_method,
            'strategy_driven': getattr(predictor, '_strategy_weights', None) is not None,
        }
        # 【R-3 2026-11-04 修复】把「预测产生时刻」显式交给归档层，防止补发/重跑
        # 把 predicted_at 改写成归档时刻（事故实证：02:03 send_report 崩溃，
        # 06:18 补发后 2026294 期 predicted_at 由真实的 02:01 变成 06:18）。
        # 两级采信（严格按序，前者为空才走后者）：
        #   ① payload 内字段：prediction_time → pre_sale_time → verification_time → preview_time；
        #   ② 回读 logs/{final,pre_sale}_prediction.json 顶层同名字段
        #      （**要求 next_period == 本轮 period**，仅 precomputed_reuse 路径启用，防陈旧）。
        #   两者皆空 → 传 None，由 save_prediction 走「保留原值 / 当前时刻兜底」。
        # 全程防御式：任何异常都降级为 None，绝不影响邮件发送主路径。
        _arch_predicted_at = None
        try:
            # ① payload 内字段（当前调用链 payload 是位置字典 → 通常 None，保留兼容）
            _arch_predicted_at = _extract_predicted_at(precomputed_predictions)
            # ② payload 无时间字段 → 回读日循环产物顶层时间（期号必须匹配，防陈旧）
            if not _arch_predicted_at:
                _arch_predicted_at = _read_predicted_at_from_logs(
                    LOGS_DIR, period, prediction_source
                )
            # ③ 仍为 None → 交给 save_prediction 的「保留原值 / 当前时刻」两档
        except (TypeError, ValueError, KeyError, AttributeError, OSError) as _pa_err:  # 边界统一捕获异常并记录（含异常对象）
            _arch_predicted_at = None
            logger.warning(f"  [归档] 提取原始预测时刻失败(降级为 None，不影响归档): {_pa_err}")
        save_prediction(
            period=period,
            predictions=predictions,
            analysis_data=analysis_data,
            email_html=html_report,
            model_info=model_info,
            training_info=training_info,
            # 【防两份预测加固】来源如实区分: precomputed_reuse=正常完成复用 /
            # instant_inference=兜底独立推理, 台账-归档同源性可审计
            source=prediction_source,
            strategy=_live_strategy,
            # 【R-3】原始预测时刻（None = 由归档层保留原值/兜底）
            predicted_at=_arch_predicted_at,
        )
        logger.info(f"  [归档] 已保存第{period}期预测到 data/archive/ (来源={prediction_source}, 策略={_live_strategy})")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError) as _arch_err:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"  [归档] 保存失败(不影响邮件发送): {_arch_err}")

    return {
        'period': period,
        'predictions': predictions,
        'analysis_data': analysis_data,
        'text_report': text_report,
        'html_report': html_report,
        'training_info': training_info,
        'execution_time': total_duration,
        # 【D 修复·假成功】把邮件发送结果如实回传调用方，供 task_send_report 诚实判定
        # 周期发送成功/失败。email_attempted=False 表示合规不发送(熔断/无凭据/锁窗口)，
        # 不算失败；仅 email_attempted=True 且 email_sent=False 才为真实发送失败。
        'email_sent': email_sent,
        'email_attempted': email_attempted,
    }


if __name__ == "__main__":
    result = analyze_and_send()
