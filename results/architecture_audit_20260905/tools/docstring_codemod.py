# -*- coding: utf-8 -*-
"""docstring codemod：为生产关键文件的未文档化函数插入真实 docstring。

原则（用户铁律）：只写基于已读实现的准确描述，拒绝无信息量占位。
每个条目 = (file, func_name, lineno, docstring)，lineno 来自本轮 AST 扫描，
codemod 按 (name, lineno) 在新扫描中重定位（防行号漂移错插）。

插入位置：函数体第一条语句之前，缩进取 body[0].col_offset。
安全守门：每文件插入后 ast.parse 校验失败即回滚该文件。
"""
import ast
import io
import os
import sys

ROOT = r"F:\PL5"

# (file, func_name, lineno_from_scan, docstring)
ENTRIES = [
    # ---------- monitor/pl5_guard.py ----------
    ("monitor/pl5_guard.py", "_dep_fingerprint", 57,
     '"""pl5_proc_utils.py 的 md5 指纹，用于依赖变更自检；读取失败返回 None。"""'),
    ("monitor/pl5_guard.py", "_latest_prod_log_mtime", 152,
     '"""logs/ 下最新 PROD 日志的 mtime（秒）。\n\n'
     '    glob 覆盖裸 ``.log`` 与 gzip 轮转的 ``.log.gz``（C-03 修复：压缩后裸日志\n'
     '    不存在，原实现恒返 0.0 使判活退化为 CPU 单通道）。无匹配/异常返回 0.0。\n'
     '    """'),
    ("monitor/pl5_guard.py", "_free_mem_mb", 207,
     '"""系统可用内存(MB)；psutil 失败时返回 0.0（保守方向：触发内存门而非漏判）。"""'),
    ("monitor/pl5_guard.py", "_kill_tree", 214,
     '"""杀掉 pid 及其全部子进程树（先子后父）；单个杀失败仅告警不中断。"""\n'),
    ("monitor/pl5_guard.py", "_maybe_restart", 229,
     '"""按安全策略重启 pipeline，含五道护栏。\n\n'
     '    依次检查：启动前排查锁推迟 -> 当日重启计数复位 -> 今日周期已成功跳过 ->\n'
     '    重启上限(MAX_RESTARTS) -> 可用内存下限。全部通过后在 F-8 cycle_launch_lock\n'
     '    互斥锁内二次确认 pipeline 仍缺失再拉起，杜绝 guard/sentinel 双拉。\n'
     '    """'),
    ("monitor/pl5_guard.py", "ensure_keepalive", 273,
     '"""keep-alive 进程不在则拉起；存活则仅记录。"""\n'),
    ("monitor/pl5_guard.py", "ensure_pipeline", 281,
     '"""pipeline 存活监护：缺失走 _maybe_restart；存在按 CPU/日志双通道判活。\n\n'
     '    判活真源为 _pipeline_progress（CPU 增量 OR PROD 日志 mtime 前进）：\n'
     '    静默但 CPU 高负荷的长训练阶段不会被误杀；仅 STALL_TIMEOUT 内双通道\n'
     '    均无进展才判挂死并 kill + 重启。\n'
     '    """'),
    ("monitor/pl5_guard.py", "main_loop", 308,
     '"""守卫主循环：每 HEARTBEAT 秒做依赖指纹自检 + keep-alive/pipeline 监护。\n\n'
     '    pl5_proc_utils.py 指纹变化时 self-restart 以加载新逻辑（计划任务自动拉起）；\n'
     '    单轮异常不退出守卫。\n'
     '    """'),
    # ---------- monitor/pl5_proc_utils.py ----------
    ("monitor/pl5_proc_utils.py", "_is_our_workspace", 40,
     '"""判定进程属于本工作区：cmdline 含根标记，或 cwd 命中本仓库目录。"""\n'),
    ("monitor/pl5_proc_utils.py", "_audit_lock_unlink", 350,
     '"""删除启动前排查锁文件；OSError 静默（锁可能已被他方清理）。"""\n'),
    # ---------- src/core/learning/counterfactual_ledger.py ----------
    ("src/core/learning/counterfactual_ledger.py", "_now_iso", 89,
     '"""当前时间 ISO 字符串（秒级），用作记录时间戳。"""\n'),
    ("src/core/learning/counterfactual_ledger.py", "_group_by_cycle", 255,
     '"""按 cycle 分组决策记录；非 decision 类型跳过。"""\n'),
    ("src/core/learning/counterfactual_ledger.py", "in_band", 370,
     '"""决策的 confidence_level 是否落在 RDD 带宽内；解析失败视为不在带内。"""\n'),
    # ---------- src/core/adaptive/period_calendar.py ----------
    ("src/core/adaptive/period_calendar.py", "_suspension_ranges", 53,
     '"""解析日历 suspensions 配置为 (start, end) 日期区间列表；非法条目跳过并留痕。"""\n'),
    # ---------- src/core/adaptive/signal_gate.py ----------
    ("src/core/adaptive/signal_gate.py", "_entropy", 50,
     '"""香农熵（自然对数）；输入按和归一化（1e-12 平滑），零向量熵为 0。"""\n'),
    ("src/core/adaptive/signal_gate.py", "_get_dist", 62,
     '"""从模型分布 dict 取 10 维概率向量，兼容 ``key``/``p_key`` 字段名；形状不符返回 None。"""\n'),
    ("src/core/adaptive/signal_gate.py", "conviction_from_signal", 105,
     '"""信号分映射置信档位：>=high 为 high，>=low 为 low，否则 none。"""\n'),
    ("src/core/adaptive/signal_gate.py", "_eval_grid", 187,
     '"""对 (位置 x 阈值) 网格逐格计算二项双侧 p 值；样本不足 min_n 的格跳过。"""\n'),
    ("src/core/adaptive/signal_gate.py", "_rd", 497,
     '"""容错读 JSON：不存在或解析失败返回 None。（load_runtime_conclusions 内嵌套）"""\n'),
    # ---------- src/core/self_learning.py ----------
    ("src/core/self_learning.py", "label", 208,
     '"""优先级中文标签（3=紧急 / 2=重要 / 1=常规）。"""\n'),
    ("src/core/self_learning.py", "color_tag", 212,
     '"""带 emoji 的优先级标记，用于报告文本行首。"""\n'),
    ("src/core/self_learning.py", "to_dict", 289,
     '"""序列化为报告用 dict；有参数建议时附 parameter 块，效果估计折算为百分比增益。"""\n'),
    ("src/core/self_learning.py", "to_display_text", 325,
     '"""渲染为人类可读多行文本（优先级标记/标题/参数现值与建议值/理由），供邮件报告。"""\n'),
    ("src/core/self_learning.py", "_load_history", 462,
     '"""读取评估历史；兼容 dict(evaluations) 与 list 两种格式，失败置空。"""\n'),
    ("src/core/self_learning.py", "_save_history", 480,
     '"""原子写入评估历史（tmp+fsync+os.replace）；失败仅告警不抛出。"""\n'),
    ("src/core/self_learning.py", "_load_suggestion_history", 491,
     '"""读取建议历史；兼容 list 与 dict(suggestions) 两种格式，失败置空。"""\n'),
    ("src/core/self_learning.py", "_save_suggestion_history", 509,
     '"""原子写入建议历史；失败仅告警不抛出。"""\n'),
    ("src/core/self_learning.py", "record_suggestion_outcome", 716,
     '"""按 id 更新建议结局（状态/实际效果/备注）并落盘；id 不存在返回 False。"""\n'),
    ("src/core/self_learning.py", "get_suggestion_history", 740,
     '"""返回建议历史（可按状态过滤），按时间戳倒序，最多 limit 条。"""\n'),
    ("src/core/self_learning.py", "get_suggestion_statistics", 751,
     '"""建议采纳率与实际效果统计（均值/中位数/极值/正效果率）；无效果样本时为 None/0。"""\n'),
    ("src/core/self_learning.py", "calculate_dynamic_threshold", 813,
     '"""按准确率变异系数(CV)自适应重训阈值：base*(1+CV*volatility_factor)，上限 5 倍下限 0.3 倍。\n\n'
     '    序列经 _metric_accuracy_series 口径隔离，旧口径记录不参与波动估计。\n'
     '    """'),
    ("src/core/self_learning.py", "mann_kendall_test", 846,
     '"""Mann-Kendall 趋势检验（连续性校正 z、解析双侧 p）。\n\n'
     '    p<0.05 判显著增/减(increasing/decreasing)；否则 |tau|>0.15 判弱趋势\n'
     '    (improving/declining)；样本 <4 返回 unknown。重训判据与告警的趋势信号源。\n'
     '    """'),
    ("src/core/self_learning.py", "compute_comprehensive_score", 889,
     '"""多维综合评分：准确率/命中率/置信度/稳定性加权，缺失指标权重归一化，clip [0,1]。\n\n'
     '    Top-8 口径稳态约 0.65、重退化 <0.40；旧口径 x2 放大公式已移除(2026-08-30 S3)。\n'
     '    """'),
    ("src/core/self_learning.py", "check_performance_alert", 949,
     '"""性能告警：Top-8 命中对照 0.74/0.77 告警线 + MK 趋势 + 综合分<0.40 三路信号。\n\n'
     '    新口径下边缘(exploit)信号以 POSITIVE/INFO 记入 reasons；返回 alert_level 与理由列表。\n'
     '    """'),
    ("src/core/self_learning.py", "_mk_trend_recent", 1057,
     '"""近窗口口径隔离序列的 MK 检验；有效样本 <4 返回 unknown。"""\n'),
    ("src/core/self_learning.py", "evaluate_recent_performance", 1065,
     '"""近窗口性能概要：口径隔离均值/极差/标准差与趋势（>=4 样本用 MK，3 样本用线性斜率）。"""\n'),
    ("src/core/self_learning.py", "should_trigger_retrain", 1123,
     '"""重训判据（按序短路）：Top-8 低于 0.74 管线故障线 -> 显著下降趋势 ->\n'
     '    下降且综合分<0.40 -> 历史均值跌幅超动态阈值 -> URGENT 告警。返回 (是否重训, 理由)。\n'
     '    """'),
    ("src/core/self_learning.py", "_determine_priority", 1272,
     '"""按跌幅/当前命中率/趋势映射建议优先级（URGENT/IMPORTANT/REGULAR）。"""\n'),
    ("src/core/self_learning.py", "_estimate_optimization_effect", 1285,
     '"""按建议类别取基础效果三元组并按当前命中率缩放；有同类历史实测效果时按 0.4/0.6\n'
     '    融合并校准置信度。返回 (low, mid, high, confidence)。\n'
     '    """'),
    ("src/core/self_learning.py", "_compute_accuracy_drop", 1332,
     '"""口径隔离的峰值->近期跌幅 (绝对, 相对, 峰值)；有效样本 <3 返回 (0,0,0)。"""\n'),
    ("src/core/self_learning.py", "_get_similar_historical_stats", 1691,
     '"""汇总同类(类别前缀匹配)已落地建议的实际效果统计；无样本返回 None。"""\n'),
    ("src/core/self_learning.py", "generate_optimization_suggestions", 2898,
     '"""生成结构化建议并渲染为文本行列表（邮件报告入口）。"""\n'),
    ("src/core/self_learning.py", "_load_param_baseline", 2983,
     '"""读取「未经自学习改动」的参数基线快照；缺失返回空 dict。"""\n'),
    ("src/core/self_learning.py", "_save_param_baseline", 2992,
     '"""原子写参数基线快照（S8 漂移熔断对照基准）；失败仅告警。"""\n'),
    ("src/core/self_learning.py", "get_suggestion_report", 3703,
     '"""生成建议文本报告：总数/优先级分布 + 逐条渲染 + 历史效果统计；无建议时输出稳定声明。"""\n'),
    ("src/core/self_learning.py", "flush", 3737,
     '"""清空内存中的评估历史并落盘（保留文件但置空记录列表）。"""\n'),
    ("src/core/self_learning.py", "_cf_record", 3587,
     '"""反事实账本落盘辅助：把采纳/跳过决策写入 counterfactual_ledger；失败仅 debug 不阻断。（auto_apply_suggestions 内嵌套）"""\n'),
    ("src/core/self_learning.py", "get_summary", 3742,
     '"""汇总自学习全景（性能/告警/动态阈值/综合分/学习决策/建议清单）供外部报告消费。"""\n'),
    # ---------- src/core/models/enhanced_predictor.py ----------
    ("src/core/models/enhanced_predictor.py", "_load_rl_modules", 127,
     '"""惰性加载 RL 权重优化模块；失败置 _HAS_RL=False 走备用方案，不影响预测主链。"""\n'),
    ("src/core/models/enhanced_predictor.py", "_persist_raw_model_scores", 667,
     '"""把各模型原始概率向量与当次权重 append 到 jsonl（供事后审计/RL 训练）；失败静默不影响预测。"""\n'),
    ("src/core/models/enhanced_predictor.py", "find_class", 103,
     '"""RestrictedUnpickler 白名单：仅授权模块前缀与安全内建基础类型可反序列化，\n'
     '        其余一律拒绝（防被篡改的模型文件借 __reduce__ 执行代码）。"""\n'),
    ("src/core/models/enhanced_predictor.py", "fit_position_models", 451,
     '"""逐位置训练 Stacking：基模型 TimeSeriesSplit 折外概率(OOF)拼装元特征，\n'
     '        自动选择元学习器后拟合；完成后置 _fitted=True。返回 self。"""\n'),
    ("src/core/models/enhanced_predictor.py", "_safe_proba", 582,
     '"""概率向量 pad/截断到 n_classes 并归一化（1e-12 防零除）。"""\n'),
    ("src/core/models/enhanced_predictor.py", "predict_proba_position", 588,
     '"""单位置预测：未训练/无模型回退均匀分布；基模型 OOF 元特征 -> 元学习器概率，\n'
     '        含 monotonic_cst 兼容重试。"""\n'),
    # ---------- src/app/auto_scheduler_v8.py ----------
    ("src/app/auto_scheduler_v8.py", "should_retry", 134,
     '"""任务重试次数未达上限则允许重试。"""\n'),
    ("src/app/auto_scheduler_v8.py", "increment_retry_count", 139,
     '"""任务重试计数 +1（首次访问自动初始化为 0）。"""\n'),
    ("src/app/auto_scheduler_v8.py", "reset_retry_count", 144,
     '"""任务重试计数清零（任务成功后调用）。"""\n'),
    ("src/app/auto_scheduler_v8.py", "get_delay", 147,
     '"""指数退避延迟：base_delay * backoff_factor^重试次数，上限 max_delay。"""\n'),
    ("src/app/auto_scheduler_v8.py", "record_failure", 154,
     '"""记录任务失败详情（错误信息/类型/时间/重试次数）供诊断报告。"""\n'),
    ("src/app/auto_scheduler_v8.py", "init_orchestrator", 537,
     '"""初始化智能工作流编排器并注册自定义任务；失败降级禁用工作流（workflow_enabled=False）。"""\n'),
    ("src/app/auto_scheduler_v8.py", "_pid_alive", 880,
     '"""os.kill(pid, 0) 探测进程存活；OSError 判死，其他异常保守判活。"""\n'),
    ("src/app/auto_scheduler_v8.py", "_run_lock_failcount_path", 1020,
     '"""运行锁连续失败计数的落盘路径。"""\n'),
    ("src/app/auto_scheduler_v8.py", "_release_run_lock", 1216,
     '"""释放运行锁：仅当锁归属本进程(pid 匹配)才删除。\n\n'
     '        锁内容不可解析时按老化阈值二分：较新则保留（避免误删运行中实例的锁），\n'
     '        已老化按陈旧残留清理（保证活性）；整体失败不阻断主流程。\n'
     '        """'),
    ("src/app/auto_scheduler_v8.py", "sort_key", 636,
     '"""嵌套排序键：按 expected_order 位置排序，未知任务排最后。"""\n'),
    ("src/app/auto_scheduler_v8.py", "_wrapped_task", 6463,
     '"""嵌套包装：执行任务并保证锁在 finally 中释放。"""\n'),
    ("src/app/auto_scheduler_v8.py", "_counted_as_done", 4688,
     '"""嵌套判定：SUCCESS/SUCCESS_WITH_WARNING 或被其他执行器完成的 SKIPPED 计为已完成。"""\n'),
]


def load(path):
    with io.open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def locate(tree, name, lineno_hint):
    """按函数名定位（全文件唯一性校验）；行号仅作参考提示。

    幂等：函数已有 docstring 时返回 None（调用方跳过）。
    """
    cands = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    ]
    if len(cands) != 1:
        raise LookupError("ambiguous/missing: %s@%d (%d candidates)" % (name, lineno_hint, len(cands)))
    node = cands[0]
    b0 = node.body[0]
    if isinstance(b0, ast.Expr) and isinstance(b0.value, ast.Constant) and isinstance(b0.value.value, str):
        return None  # 已有 docstring -> 幂等跳过
    return node


def build_changes(path, entries):
    src = load(path)
    tree = ast.parse(src)
    lines = src.split("\n")
    ins = []  # (insert_at_line0, indent, text)
    for name, lineno, doc in entries:
        node = locate(tree, name, lineno)
        if node is None:
            continue  # 已有 docstring（幂等重跑）
        b0 = node.body[0]
        indent = " " * b0.col_offset
        doc_lines = [(indent + dl) if dl else "" for dl in doc.split("\n")]
        ins.append((b0.lineno - 1, doc_lines, name))
    ins.sort(key=lambda x: -x[0])  # 自底向上插入防行号位移
    for at, doc_lines, _name in ins:
        lines[at:at] = doc_lines
    new_src = "\n".join(lines)
    ast.parse(new_src)  # 守门
    return new_src, len(ins)


def main(apply: bool):
    by_file = {}
    for f, name, ln, doc in ENTRIES:
        by_file.setdefault(f, []).append((name, ln, doc))
    total = 0
    for f, entries in by_file.items():
        new_src, n = build_changes(f, entries)
        if apply:
            p = os.path.join(ROOT, f)
            bak = p + ".bak_docstring"
            with io.open(p, encoding="utf-8") as fh:
                orig = fh.read()
            with io.open(bak, "w", encoding="utf-8") as fh:
                fh.write(orig)
            with io.open(p, "w", encoding="utf-8") as fh:
                fh.write(new_src)
            try:
                import py_compile

                py_compile.compile(p, doraise=True)
                os.remove(bak)
            except Exception as e:
                with io.open(p, "w", encoding="utf-8") as fh:
                    fh.write(orig)
                print("ROLLBACK %s: %s" % (f, e))
                continue
        print("%-52s %d docstrings %s" % (f, n, "APPLIED" if apply else "(dry-run)"))
        total += n
    print("TOTAL: %d" % total)


if __name__ == "__main__":
    main("--apply" in sys.argv)
