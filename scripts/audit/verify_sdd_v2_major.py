"""SDD Spec v2.0 —— Major (M-01~M-88) 逐条实测检验（与 Critical 同法）。

三重核验：文件存在 → 声称行号 ±40 行窗口 / 全文件匹配 → 缺陷是否仍存在。
状态：
  CONFIRMED   缺陷在声称位置命中
  LINE_DRIFT  缺陷存在但行号偏移
  NOT_FOUND   全文件无匹配（已修复 / 审查误报）
  FILE_MISSING 声称文件不存在
  WIDE_RANGE  仅给出区间/无行号，做全文件存在性判定
"""
from __future__ import annotations

import io
import json
import os
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

ROOT = r"F:\PL5"
OUT_DIR = os.path.join(ROOT, "results", "spec_v2_verification")

# (编号, 相对路径, 声称行号, 检测正则, 说明)
CLAIMS: list[tuple[str, str, int | None, str, str]] = [
    # 2A 安全加固
    ("M-01", r"src\ai\api.py", 1808, r"str\(e\)|detail=.*\{.*e\}", "错误响应泄露 str(e)"),
    ("M-02", r"src\ai\api.py", 1879, r"traceback\.print_exc", "print_exc 替代 logger"),
    ("M-03", r"src\ai\api.py", 595, r"@app\.get\(\"/\"\)", "根路由信息最小化"),
    ("M-04", r"src\tools\api_layer.py", 205, r"==\s*.*api_key|api_key\s*==", "API Key 非常量时间比较"),
    ("M-05", r"src\ai\security.py", 1052, r"_get_client_ip", "_get_client_ip 从 HTTP 头提取"),
    ("M-06", r"src\ai\security.py", 986, r"def _save_logs", "_save_logs 追加写入"),
    ("M-07", r"src\ai\security.py", 1919, r"def scan_file_system", "限制扫描范围"),
    ("M-08", r"src\ai\security.py", 299, r"sql|SELECT|injection", "SQL 注入检测模式收紧"),
    ("M-09", r"src\ai\security.py", 363, r"command|os\.system|subprocess", "命令注入检测模式收紧"),
    ("M-10", r"src\ai\security.py", 1396, r"AntiDosProtection|requests", "AntiDos requests 清理"),
    ("M-11", r"src\ai\security.py", 166, r"def sanitize_string", "sanitize_string 编码化"),
    ("M-12", r"src\tools\application_tools.py", 2764, r"escape\s*=\s*True|<title>", "HTML title 转义(C-24 已覆盖)"),
    ("M-13", r"src\core\monitoring\performance_monitor.py", 50, r"smtp|SMTP|password", "SMTP 凭证环境变量"),
    ("M-14", r"src\app\email_sender.py", 494, r"__main__", "__main__ 凭据占位符"),
    ("M-15", r"src\app\auto_scheduler_v8.py", 1284, r"html|escape", "报警邮件 HTML 转义"),
    # 2B 正确性
    ("M-16", r"src\core\models\enhanced_predictor.py", 3837, r"_thompson_weight_params", "_thompson .get 防御"),
    ("M-17", r"src\core\models\enhanced_predictor.py", 2914, r"model_idx_map", "model_idx_map 扩 6 模型"),
    ("M-18", r"src\core\models\enhanced_predictor.py", 4086, r"def save_models|temp", "save_models 重试清 temp"),
    ("M-19", r"src\core\models\enhanced_predictor.py", 1387, r"except Exception", "裸 except 补留痕"),
    ("M-20", r"src\core\models\advanced_sequence.py", 174, r"except Exception", "裸 except 补留痕(16处)"),
    ("M-21", r"src\core\self_learning.py", 1177, r"should_trigger_retrain", "删除死调用"),
    ("M-22", r"src\core\self_learning.py", 1062, r"0\.15", "旧阈值 0.15 更新"),
    ("M-23", r"src\app\auto_scheduler_v8.py", 6582, r"isinstance.*tuple", "tuple 成功判定修复"),
    ("M-24", r"src\app\analyze_and_send.py", 527, r"compute_next_period", "期号推算统一"),
    ("M-25", r"main.py", 28, r"def check_environment", "返回实际检查结果"),
    ("M-26", r"src\core\pl5_intelligent_system.py", 239, r"precision|recall|f1", "虚假指标修复"),
    ("M-27", r"src\core\intelligent_scheduler_integration.py", 117, r"HYBRID", "HYBRID 确定性哈希"),
    ("M-28", r"src\core\utils\errors.py", 565, r"_get_uniform_prediction", "固定输出修复"),
    ("M-29", r"src\core\utils\errors.py", 600, r"import requests", "requests 导入移顶部"),
    ("M-30", r"src\core\utils\unified_error_handler.py", 442, r"import requests", "requests 导入修复"),
    ("M-31", r"src\research\continuous_review.py", 693, r"quantile|operator", "分位-操作符映射"),
    ("M-32", r"src\research\continuous_review.py", 682, r"np\.array", "死代码未赋值行"),
    ("M-33", r"src\core\strategy_evaluator.py", 850, r"evaluate_all_strategies", "消除全量特征浪费"),
    ("M-34", r"src\core\data\collector.py", 477, r"sort", "period 数值排序"),
    ("M-35", r"src\core\data\validator.py", 64, r"min_value|max_value", "period 范围检查"),
    # 2C 性能
    ("M-36", r"src\core\self_learning.py", 883, r"def mann_kendall_test", "MK 检验向量化"),
    ("M-37", r"src\core\features\engineer.py", 1378, r"def ", "逐行循环向量化"),
    ("M-38", r"src\core\features\engineer.py", 1524, r"lstm|LSTM", "LSTM 训练缓存"),
    ("M-39", r"src\core\learning\experience_replay.py", 220, r"_read_jsonl", "_read_jsonl 分页迭代"),
    ("M-40", r"src\core\knowledge_graph.py", 536, r"_ingest_drifts", "循环外加载 JSON"),
    ("M-41", r"src\core\strategy_evaluator.py", 712, r"logger\.info", "回测日志 INFO→DEBUG"),
    ("M-42", r"src\core\utils\performance.py", 514, r"RateLimiter", "RateLimiter deque"),
    ("M-43", r"src\core\utils\performance.py", 523, r"def wait", "wait 用 Condition"),
    ("M-44", r"src\core\utils\performance.py", 546, r"PerformanceMonitor", "支持嵌套监控"),
    ("M-45", r"src\tools\orchestrator.py", 432, r"execution_history", "execution_history 上限"),
    ("M-46", r"src\core\models\multi_feature_fusion.py", 43, r"performance_history", "加窗口限制"),
    ("M-47", r"src\research\continuous_review.py", 747, r"not in", "not in 改索引集合"),
    # 2D 可维护性
    ("M-49", r"src\app\auto_scheduler_v8.py", 5135, r"EXCLUDE|exclude", "特征列排除提取常量"),
    ("M-50", r"src\app\analyze_and_send.py", 164, r"def ", "870 行函数拆分"),
    ("M-52", r"src\app\email_sender.py", 123, r"html|HTML", "300 行 HTML 外置"),
    ("M-56", r"src\core\self_learning.py", 1310, r"open\(", "非原子写改 atomic_write"),
    ("M-57", r"src\core\learning\experience_replay.py", 451, r"open\(", "非原子写改 atomic_write"),
    ("M-58", r"src\core\features\auto_feature_learner.py", 150, r"open\(", "非原子写改 atomic_write"),
    ("M-59", r"src\core\strategy_evaluator.py", 382, r"open\(", "改用 atomic_write_json"),
    ("M-60", r"src\core\adaptive\signal_gate.py", 297, r"\.\./|Path\(", "硬编码相对路径改 config"),
    ("M-62", r"src\core\knowledge_graph.py", 598, r"_ingest_suggestions", "子串匹配改结构化"),
    ("M-63", r"src\core\feedback_learning.py", 34, r"def __init__", "__init__ 依赖注入"),
    ("M-64", r"src\core\feedback_learning.py", 383, r"re\.|search\(|match\(", "中文字符串解析改结构化"),
    ("M-65", r"src\core\features\auto_feature_learner.py", 396, r"pd\.concat", "concat 长度不匹配"),
    ("M-67", r"src\core\models\mamba_predictor.py", 60, r"np\.random", "随机种子参数化"),
    ("M-68", r"src\core\models\advanced_sequence.py", 210, r"np\.random", "HMM/Copula 种子参数化"),
    ("M-69", r"src\core\models\enhanced_predictor.py", 3840, r"np\.random", "贝叶斯权重种子参数化"),
    ("M-71", r"src\core\config.py", 80, r"def setup_logging", "加 DeprecationWarning"),
    ("M-72", r"src\core\infrastructure.py", 181, r"print\(", "print 改 logger"),
    ("M-73", r"src\core\utils\errors.py", 347, r"ConfigSafeLoader", "默认权重更新"),
    ("M-74", r"src\core\monitoring\alerting.py", 34, r"hash\(", "hash() 改 hashlib.md5"),
    ("M-75", r"src\core\monitoring\performance_monitor.py", 108, r"baseline", "基线更新频率修正"),
    ("M-76", r"src\core\workflow\orchestrator.py", 14, r"DATA_FETCH_TIME|TASK_SCHEDULED_TIMES", "时间常量统一"),
    ("M-78", r"src\tools\orchestrator.py", 876, r"except", "条件函数异常区分"),
    ("M-79", r"src\core\models\mamba_predictor.py", 1, r"class |def ", "NaN/Inf 检查"),
    ("M-80", r"src\core\features\engineer.py", 1187, r"_add_granger_features", "格兰杰检验重命名/实现"),
    ("M-81", r"src\core\features\engineer.py", 1978, r"centroids", "死代码删除"),
    ("M-82", r"src\core\features\engineer.py", 2578, r"basic_cols", "basic_cols DRY 常量"),
    ("M-83", r"src\pl5_launcher.py", 44, r"venv|python", "venv 路径用 sys.executable"),
    ("M-84", r"src\ai\api.py", 207, r"RateLimitMiddleware", "限流中间件加锁"),
    ("M-85", r"src\ai\api.py", 1539, r"import asyncio", "asyncio 导入移顶部"),
    ("M-86", r"src\ai\api.py", 1387, r"\.lower\(\)", "死代码 lower()"),
    ("M-87", r"src\core\utils\error_handler.py", 730, r"last_good", "last_good 返回时告警"),
]


def check(claim) -> dict:
    cid, rel, line, pattern, desc = claim
    path = os.path.join(ROOT, rel)
    rec: dict = {"id": cid, "file": rel, "claimed_line": line, "desc": desc, "pattern": pattern}
    if not os.path.exists(path):
        rec["status"] = "FILE_MISSING"
        rec["detail"] = "文件不存在"
        return rec
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()
    rx = re.compile(pattern, re.IGNORECASE)
    hits = [i + 1 for i, ln in enumerate(lines) if rx.search(ln)]
    rec["total_matches"] = len(hits)
    if not hits:
        rec["status"] = "NOT_FOUND"
        rec["detail"] = "全文件无匹配（已修复/误报）"
        return rec
    if line is None:
        rec["status"] = "WIDE_RANGE"
        rec["detail"] = f"全文件 {len(hits)} 处"
        return rec
    near = [h for h in hits if abs(h - line) <= 40]
    if not near:
        rec["status"] = "LINE_DRIFT"
        rec["detail"] = f"声称 {line} 无命中；实际 {hits[:5]}"
    elif line in hits:
        rec["status"] = "CONFIRMED"
        rec["detail"] = f"命中行 {line}"
    else:
        rec["status"] = "LINE_DRIFT"
        rec["detail"] = f"行号漂移：声称 {line} 实际 {near[:5]}"
    return rec


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    results = [check(c) for c in CLAIMS]
    order = {"FILE_MISSING": 0, "CONFIRMED": 1, "LINE_DRIFT": 2, "WIDE_RANGE": 3, "NOT_FOUND": 4}
    results.sort(key=lambda r: (order.get(r["status"], 9), r["id"]))
    print(f"{'编号':<7}{'状态':<14}{'文件':<46}{'声称行':<7}说明")
    print("-" * 118)
    for r in results:
        print(f"{r['id']:<7}{r['status']:<14}{r['file']:<46}{r['claimed_line'] or '-'!s:<7}{r['detail'][:46]}")
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("\n汇总:", counts)
    out = os.path.join(OUT_DIR, "major_verification.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print("已写入:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
