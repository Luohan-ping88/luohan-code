"""SDD Spec v2.0 —— Critical (C-01~C-25) 逐条实测检验。

对每条声称的缺陷做三重核验：
  1) 文件是否存在；
  2) 声称行号附近是否真有该模式（行号漂移检测：全文件搜索 + ±40 行窗口）；
  3) 缺陷是否已被修复（模式不存在 => ALREADY_FIXED / 误报）。

输出：控制台表 + results/spec_v2_verification/critical_verification.json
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
    ("C-01", r"src\core\models\predictor.py", 676, r"pickle\.load", "裸 pickle.load RCE"),
    ("C-02", r"src\core\models\predictor_v9.py", 596, r"pickle\.load", "裸 pickle.load RCE"),
    ("C-03", r"src\core\features\engineer.py", 318, r"pickle\.load", "裸 pickle.load RCE(3处)"),
    ("C-04", r"src\core\workflow\orchestrator.py", 241, r"pickle\.load", "裸 pickle.load RCE"),
    ("C-05", r"src\app\auto_scheduler_v8.py", 148, r"pickle\.load", "裸 pickle.load RCE"),
    ("C-06", r"src\ai\api.py", 672, r"def\s+\w*login\w*", "登录端点凭据走 URL"),
    ("C-07", r"src\ai\api.py", 745, r"list_tools|/tools", "工具列表端点缺认证"),
    ("C-08", r"src\ai\api.py", 1608, r"update_security_config|security_config", "安全配置缺白名单"),
    ("C-09", r"src\ai\api.py", 97, r"chmod|write_text|key_file", "JWT 密钥文件权限"),
    ("C-10", r"src\ai\api.py", 1618, r"directory|scan", "安全扫描 directory 未限制"),
    ("C-11", r"src\ai\security.py", 1446, r"class\s+VulnerabilityScanner", "重复类定义"),
    ("C-12", r"src\ai\security.py", 738, r"salt", "SecretsManager 盐未持久化"),
    ("C-13", r"src\ai\security.py", 896, r"pbkdf2|sha256", "弱密钥派生"),
    ("C-14", r"src\core\models\enhanced_predictor.py", 840, r"_states_history|_rewards_history", "RL 历史未填充"),
    ("C-15", r"src\core\models\enhanced_predictor.py", 3598, r"[\"']bayesian[\"']", "权重键 bayesian 未统一 bsts"),
    ("C-16", r"src\core\models\multi_feature_fusion.py", 598, r"hit\s*=\s*False", "hit 硬编码 False"),
    ("C-17", r"src\core\utils\error_handler.py", 619, r"STRATEGYY", "STRATEGYY 拼写错误"),
    ("C-18", r"src\core\utils\unified_error_handler.py", 13, r"basicConfig", "模块级 basicConfig"),
    ("C-19", r"src\core\knowledge_graph.py", None, r"(?<![\w.])print\(", "print 替代 logger"),
    ("C-20", r"src\core\self_learning.py", 2649, r"get\(\s*[\"']direction[\"']", "mk key 应为 trend"),
    ("C-21", r"src\core\strategy_evaluator.py", 590, r"overall|total_tests", "命中率分母错误"),
    ("C-22", r"src\core\config.py", 38, r"mkdir", "模块级目录创建副作用"),
    ("C-23", r"src\core\config.py", 50, r"http://", "数据源 HTTP 明文"),
    ("C-24", r"src\tools\application_tools.py", 2782, r"to_html", "HTML 导出未 escape"),
    ("C-25", r"tests\test_ai_system.py", 61, r"(?<![\w.])eval\(", "测试用 eval 任意代码执行"),
]


def read_lines(path: str) -> list[str] | None:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.readlines()
    except OSError:
        return None


def check(claim) -> dict:
    cid, rel, line, pattern, desc = claim
    path = os.path.join(ROOT, rel)
    rec: dict = {"id": cid, "file": rel, "claimed_line": line, "desc": desc, "pattern": pattern}

    if not os.path.exists(path):
        rec["status"] = "FILE_MISSING"
        rec["detail"] = "声称的文件不存在（路径错误或已被删除）"
        return rec

    lines = read_lines(path) or []
    rx = re.compile(pattern)
    all_hits = [i + 1 for i, ln in enumerate(lines) if rx.search(ln)]
    rec["total_matches"] = len(all_hits)
    rec["match_lines"] = all_hits[:20]

    if not all_hits:
        rec["status"] = "NOT_FOUND"
        rec["detail"] = "全文件未匹配到该模式：缺陷不存在或已修复（审查误报）"
        return rec

    if line is None:
        rec["status"] = "CONFIRMED"
        rec["detail"] = f"全文件 {len(all_hits)} 处匹配"
        return rec

    near = [h for h in all_hits if abs(h - line) <= 40]
    if near:
        rec["status"] = "CONFIRMED" if line in all_hits or near else "LINE_DRIFT"
        rec["detail"] = f"声称行 {line} 附近命中: {near[:6]}"
        if line not in all_hits:
            rec["status"] = "LINE_DRIFT"
            rec["detail"] = f"行号漂移：声称 {line}，实际命中 {near[:6]}"
    else:
        rec["status"] = "LINE_DRIFT"
        rec["detail"] = f"声称行 {line} 无匹配；文件内命中于 {all_hits[:6]}"
    return rec


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    results = [check(c) for c in CLAIMS]

    order = {"FILE_MISSING": 0, "CONFIRMED": 1, "LINE_DRIFT": 2, "NOT_FOUND": 3}
    results.sort(key=lambda r: (order.get(r["status"], 9), r["id"]))

    print(f"{'编号':<6}{'状态':<14}{'文件':<46}{'声称行':<8}说明")
    print("-" * 130)
    for r in results:
        print(f"{r['id']:<6}{r['status']:<14}{r['file']:<46}{r['claimed_line'] or '-'!s:<8}{r['detail'][:52]}")

    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("\n汇总:", counts)

    out = os.path.join(OUT_DIR, "critical_verification.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print("已写入:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
