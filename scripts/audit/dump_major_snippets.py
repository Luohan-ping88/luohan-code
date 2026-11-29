"""SDD Spec v2.0 —— Major (M-01~M-88) 代码片段快照。

按 Spec 声称的文件/行号 dump 上下文代码，供人工逐条判定缺陷是否仍存在。
不做正则猜测，只做"把现场摆出来"。
"""
from __future__ import annotations

import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = r"F:\PL5"
OUT = os.path.join(ROOT, "results", "spec_v2_verification", "major_snippets.md")

# (编号, 相对路径, [(行号, 备注), ...])
ITEMS: list[tuple[str, str, list[tuple[int, str]]]] = [
    # 2A 安全加固
    ("M-01", r"src\ai\api.py", [(1808, "错误响应泄露 str(e)"), (1877, ""), (2066, ""), (2233, "")]),
    ("M-02", r"src\ai\api.py", [(1879, "print_exc"), (2068, ""), (2235, "")]),
    ("M-03", r"src\ai\api.py", [(595, "根路由信息最小化")]),
    ("M-04", r"src\tools\api_layer.py", [(205, "API Key 非常量时间比较")]),
    ("M-05", r"src\ai\security.py", [(1052, "_get_client_ip")]),
    ("M-06", r"src\ai\security.py", [(986, "_save_logs 追加写入")]),
    ("M-07", r"src\ai\security.py", [(1919, "scan_file_system 范围")]),
    ("M-08", r"src\ai\security.py", [(299, "SQL 注入模式")]),
    ("M-09", r"src\ai\security.py", [(363, "命令注入模式")]),
    ("M-10", r"src\ai\security.py", [(1396, "AntiDos requests")]),
    ("M-11", r"src\ai\security.py", [(166, "sanitize_string")]),
    ("M-12", r"src\tools\application_tools.py", [(2764, "HTML title 转义"), (2776, "")]),
    ("M-13", r"src\core\monitoring\performance_monitor.py", [(50, "SMTP 凭证")]),
    ("M-14", r"src\app\email_sender.py", [(494, "__main__ 凭据")]),
    ("M-15", r"src\app\auto_scheduler_v8.py", [(1284, "报警邮件 HTML 转义")]),
    # 2B 正确性
    ("M-16", r"src\core\models\enhanced_predictor.py", [(3837, "_thompson .get 防御")]),
    ("M-17", r"src\core\models\enhanced_predictor.py", [(2914, "model_idx_map")]),
    ("M-18", r"src\core\models\enhanced_predictor.py", [(4086, "save_models temp")]),
    ("M-19", r"src\core\models\enhanced_predictor.py", [(1387, "裸 except"), (2552, ""), (2686, ""), (2806, "")]),
    ("M-20", r"src\core\models\advanced_sequence.py", [(174, "裸 except"), (269, ""), (322, ""), (347, ""), (365, ""), (387, ""), (415, ""), (563, ""), (598, ""), (648, ""), (812, ""), (878, ""), (1059, ""), (1127, ""), (2051, "")]),
    ("M-21", r"src\core\self_learning.py", [(1177, "死调用")]),
    ("M-22", r"src\core\self_learning.py", [(1062, "旧阈值 0.15")]),
    ("M-23", r"src\app\auto_scheduler_v8.py", [(6582, "tuple 成功判定")]),
    ("M-24", r"src\app\analyze_and_send.py", [(527, "期号推算")]),
    ("M-25", r"main.py", [(28, "check_environment")]),
    ("M-26", r"src\core\pl5_intelligent_system.py", [(239, "虚假指标")]),
    ("M-27", r"src\core\intelligent_scheduler_integration.py", [(117, "HYBRID 哈希")]),
    ("M-28", r"src\core\utils\errors.py", [(565, "_get_uniform_prediction")]),
    ("M-29", r"src\core\utils\errors.py", [(600, "requests 导入")]),
    ("M-30", r"src\core\utils\unified_error_handler.py", [(442, "requests 导入")]),
    ("M-31", r"src\research\continuous_review.py", [(693, "分位-操作符映射")]),
    ("M-32", r"src\research\continuous_review.py", [(682, "死代码")]),
    ("M-33", r"src\core\strategy_evaluator.py", [(850, "全量特征浪费")]),
    ("M-34", r"src\core\data\collector.py", [(477, "period 排序")]),
    ("M-35", r"src\core\data\validator.py", [(64, "period 范围检查")]),
    # 2C 性能
    ("M-36", r"src\core\self_learning.py", [(883, "MK 检验向量化")]),
    ("M-37", r"src\core\features\engineer.py", [(1378, "逐行循环"), (1424, ""), (1447, ""), (1478, "")]),
    ("M-38", r"src\core\features\engineer.py", [(1524, "LSTM 缓存")]),
    ("M-39", r"src\core\learning\experience_replay.py", [(220, "_read_jsonl 惰性"), (278, ""), (530, ""), (562, "")]),
    ("M-40", r"src\core\knowledge_graph.py", [(536, "循环外加载")]),
    ("M-41", r"src\core\strategy_evaluator.py", [(712, "INFO→DEBUG")]),
    ("M-42", r"src\core\utils\performance.py", [(514, "RateLimiter deque")]),
    ("M-43", r"src\core\utils\performance.py", [(523, "wait Condition")]),
    ("M-44", r"src\core\utils\performance.py", [(546, "嵌套监控")]),
    ("M-45", r"src\tools\orchestrator.py", [(432, "execution_history 上限")]),
    ("M-46", r"src\core\models\multi_feature_fusion.py", [(43, "performance_history 窗口")]),
    ("M-47", r"src\research\continuous_review.py", [(747, "not in 索引集合")]),
    # 2D 可维护性
    ("M-49", r"src\app\auto_scheduler_v8.py", [(5135, "特征列排除常量")]),
    ("M-50", r"src\app\analyze_and_send.py", [(164, "870 行函数")]),
    ("M-52", r"src\app\email_sender.py", [(123, "内联 HTML")]),
    ("M-56", r"src\core\self_learning.py", [(1310, "非原子写")]),
    ("M-57", r"src\core\learning\experience_replay.py", [(451, "非原子写"), (500, "")]),
    ("M-58", r"src\core\features\auto_feature_learner.py", [(150, "非原子写"), (442, "")]),
    ("M-59", r"src\core\strategy_evaluator.py", [(382, "非原子写")]),
    ("M-60", r"src\core\adaptive\signal_gate.py", [(297, "硬编码路径"), (335, ""), (362, "")]),
    ("M-62", r"src\core\knowledge_graph.py", [(598, "子串匹配")]),
    ("M-63", r"src\core\feedback_learning.py", [(34, "__init__ 注入")]),
    ("M-64", r"src\core\feedback_learning.py", [(383, "中文字符串解析"), (805, "")]),
    ("M-65", r"src\core\features\auto_feature_learner.py", [(396, "concat 长度")]),
    ("M-66", r"src\core\features\auto_feature_learner.py", [(336, "置换早停")]),
    ("M-67", r"src\core\models\mamba_predictor.py", [(60, "随机种子"), (275, "")]),
    ("M-68", r"src\core\models\advanced_sequence.py", [(210, "种子"), (986, ""), (1000, ""), (1022, ""), (1030, "")]),
    ("M-69", r"src\core\models\enhanced_predictor.py", [(3840, "贝叶斯权重种子")]),
    ("M-71", r"src\core\config.py", [(80, "DeprecationWarning")]),
    ("M-72", r"src\core\infrastructure.py", [(181, "print→logger")]),
    ("M-73", r"src\core\utils\errors.py", [(347, "ConfigSafeLoader 权重")]),
    ("M-74", r"src\core\monitoring\alerting.py", [(34, "hash()")]),
    ("M-75", r"src\core\monitoring\performance_monitor.py", [(108, "基线更新频率")]),
    ("M-76", r"src\core\workflow\orchestrator.py", [(14, "时间常量统一"), (18, "")]),
    ("M-77", r"src\core\utils\async_support.py", [(1, "优先级队列老化")]),
    ("M-78", r"src\tools\orchestrator.py", [(876, "条件函数异常"), (1023, "")]),
    ("M-79", r"src\core\models\mamba_predictor.py", [(1, "NaN/Inf 检查")]),
    ("M-80", r"src\core\features\engineer.py", [(1187, "格兰杰检验")]),
    ("M-81", r"src\core\features\engineer.py", [(1978, "centroids 死代码")]),
    ("M-82", r"src\core\features\engineer.py", [(2578, "basic_cols DRY"), (2602, "")]),
    ("M-83", r"src\pl5_launcher.py", [(44, "venv 路径")]),
    ("M-84", r"src\ai\api.py", [(207, "RateLimitMiddleware 锁")]),
    ("M-85", r"src\ai\api.py", [(1539, "asyncio 导入")]),
    ("M-86", r"src\ai\api.py", [(1387, "死代码 lower"), (2001, "")]),
    ("M-87", r"src\core\utils\error_handler.py", [(730, "last_good 告警")]),
    ("M-88", r"src\core\infrastructure.py", [(176, "数值列类型转换")]),
]

CONTEXT_BEFORE = 3
CONTEXT_AFTER = 14


def main() -> int:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    buf: list[str] = ["# Major (M-01~M-88) 代码片段快照\n"]
    buf.append(f"根: `{ROOT}`　上下文: -{CONTEXT_BEFORE}/+{CONTEXT_AFTER} 行\n")
    for cid, rel, spots in ITEMS:
        path = os.path.join(ROOT, rel)
        buf.append(f"\n---\n\n## {cid}　`{rel}`\n")
        if not os.path.exists(path):
            buf.append("**FILE_MISSING**\n")
            continue
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
        total = len(lines)
        for ln, note in spots:
            buf.append(f"\n### {cid} L{ln} {note}\n")
            start = max(1, ln - CONTEXT_BEFORE)
            end = min(total, ln + CONTEXT_AFTER)
            buf.append("```python\n")
            for i in range(start, end + 1):
                mark = ">>" if i == ln else "  "
                buf.append(f"{mark}{i:6d}| {lines[i-1].rstrip()}")
            buf.append("```\n")
            if ln > total:
                buf.append(f"**LINE_OUT_OF_RANGE** 文件共 {total} 行\n")
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(buf))
    print("已写入:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
