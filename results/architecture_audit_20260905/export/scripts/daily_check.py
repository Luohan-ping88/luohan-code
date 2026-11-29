#!/usr/bin/env python3
"""
PL5 每日自动检查脚本
=====================
每日对 PL5 项目进行全面检查，排查 BUG 并提供优化方案。

检查项：
  1. Git 健康检查（未提交变更、未跟踪文件）
  2. 代码 Lint（ruff）
  3. 格式检查（black --check）
  4. 测试执行（pytest）
  5. 安全扫描（bandit + 自定义凭据扫描）
  6. BUG 模式检测（AST 静态分析）
  7. 导入健康检查
  8. 依赖一致性检查

输出：reports/daily/daily_check_YYYY-MM-DD.md
"""

import ast
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import logging

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
REPORTS_DIR = PROJECT_ROOT / "reports" / "daily"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# 排除目录（不检查）
EXCLUDE_DIRS = {
    ".git", ".venv", "venv", "__pycache__", ".dumate", ".tmp",
    ".trae", ".codebuddy", ".workbuddy", ".github", "_archive",
    "backups", "node_modules", ".pytest_cache", ".ruff_cache",
    ".benchmarks", "backup", "reports", "scripts",
}

# 严重级别
SEVERITY_P0 = "P0"  # 阻断性：必须立即修复
SEVERITY_P1 = "P1"  # 高优先级：应尽快修复
SEVERITY_P2 = "P2"  # 中优先级：计划修复
SEVERITY_P3 = "P3"  # 低优先级/建议

# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def run_cmd(cmd, timeout=120, cwd=None):
    """运行命令，返回 (returncode, stdout, stderr)。"""
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd or str(PROJECT_ROOT),
            encoding="utf-8",
            errors="replace",
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", f"命令超时 ({timeout}s): {' '.join(cmd)}"
    except FileNotFoundError:
        return -2, "", f"命令未找到: {cmd[0]}"
    except Exception as e:
        return -3, "", f"执行异常: {e}"


def collect_python_files(root_dir):
    """收集所有需要检查的 Python 文件。"""
    files = []
    for path in Path(root_dir).rglob("*.py"):
        # 跳过排除目录
        parts = path.parts
        if any(ex in parts for ex in EXCLUDE_DIRS):
            continue
        files.append(path)
    return files


def severity_icon(sev):
    """严重级别图标。"""
    return {
        SEVERITY_P0: "[P0]",
        SEVERITY_P1: "[P1]",
        SEVERITY_P2: "[P2]",
        SEVERITY_P3: "[P3]",
    }.get(sev, "[??]")


# ---------------------------------------------------------------------------
# 检查器
# ---------------------------------------------------------------------------

class Finding:
    """一条检查发现。"""

    def __init__(self, severity, category, file_path, line, description, suggestion=""):
        self.severity = severity
        self.category = category
        self.file_path = str(file_path)
        self.line = line or 0
        self.description = description
        self.suggestion = suggestion

    def to_dict(self):
        return {
            "severity": self.severity,
            "category": self.category,
            "file": self.file_path,
            "line": self.line,
            "description": self.description,
            "suggestion": self.suggestion,
        }

    def rel_path(self):
        """返回相对路径。"""
        try:
            return str(Path(self.file_path).relative_to(PROJECT_ROOT))
        except ValueError:
            return self.file_path


class CheckResult:
    """一个检查器的结果。"""

    def __init__(self, name, status, summary, findings=None, raw_output=""):
        self.name = name
        self.status = status  # "pass", "fail", "warn", "skip"
        self.summary = summary
        self.findings = findings or []
        self.raw_output = raw_output[:5000]  # 截断原始输出


# ---------------------------------------------------------------------------
# 1. Git 健康检查
# ---------------------------------------------------------------------------

def check_git_health():
    """检查 Git 仓库状态。"""
    findings = []

    # 未提交的变更
    rc, stdout, _ = run_cmd(["git", "diff", "--name-only"])
    modified = [f for f in stdout.strip().split("\n") if f] if rc == 0 else []

    # 未跟踪文件
    rc2, stdout2, _ = run_cmd(["git", "ls-files", "--others", "--exclude-standard"])
    untracked = [f for f in stdout2.strip().split("\n") if f] if rc2 == 0 else []

    # 暂存区变更
    rc3, stdout3, _ = run_cmd(["git", "diff", "--cached", "--name-only"])
    staged = [f for f in stdout3.strip().split("\n") if f] if rc3 == 0 else []

    if modified:
        findings.append(Finding(
            SEVERITY_P2, "Git", "", 0,
            f"工作区有 {len(modified)} 个未提交的修改文件",
            "及时提交或 stash，避免变更丢失。重点文件: " + ", ".join(modified[:10]),
        ))

    if untracked:
        # 过滤掉报告和临时文件
        significant = [f for f in untracked if not f.startswith(("reports/", "bandit-", ".tmp"))]
        if significant:
            findings.append(Finding(
                SEVERITY_P3, "Git", "", 0,
                f"有 {len(significant)} 个未跟踪的新文件",
                "确认是否需要 git add 或加入 .gitignore。文件: " + ", ".join(significant[:10]),
            ))

    status = "warn" if (modified or staged) else "pass"
    summary = f"修改: {len(modified)}, 暂存: {len(staged)}, 未跟踪: {len(untracked)}"
    return CheckResult("Git 健康检查", status, summary, findings)


# ---------------------------------------------------------------------------
# 2. Ruff Lint
# ---------------------------------------------------------------------------

def check_ruff():
    """运行 ruff lint。"""
    rc, stdout, stderr = run_cmd(
        ["ruff", "check", "src/", "--output-format=json"],
        timeout=180,
    )

    findings = []
    stats = defaultdict(int)

    if rc == 0:
        return CheckResult("Ruff Lint", "pass", "无 lint 问题", [])

    if rc == -2:
        return CheckResult("Ruff Lint", "skip", "ruff 未安装")

    # 解析 JSON 输出
    try:
        issues = json.loads(stdout) if stdout else []
    except json.JSONDecodeError:
        # 尝试文本输出
        issues = []
        if stderr:
            findings.append(Finding(SEVERITY_P2, "Lint", "", 0,
                                    f"ruff 输出解析失败: {stderr[:200]}"))

    for issue in issues:
        code = issue.get("code", "?")
        filename = issue.get("filename", "?")
        line_no = issue.get("location", {}).get("row", 0)
        message = issue.get("message", "")
        url = issue.get("url", "")

        # 根据规则代码确定严重级别
        if code.startswith(("F", "E9")):  # pyflakes / syntax errors
            sev = SEVERITY_P0
        elif code.startswith("S"):  # security
            sev = SEVERITY_P1
        elif code.startswith(("E", "W")):  # pycodestyle
            sev = SEVERITY_P3
        else:
            sev = SEVERITY_P2

        stats[code] += 1
        findings.append(Finding(
            sev, f"Lint:{code}", filename, line_no,
            f"{code}: {message}",
            f"参考: {url}" if url else f"运行 `ruff check --fix src/{Path(filename).name}` 自动修复" if code.startswith("F") else "",
        ))

    # 按严重级别排序
    sev_order = {SEVERITY_P0: 0, SEVERITY_P1: 1, SEVERITY_P2: 2, SEVERITY_P3: 3}
    findings.sort(key=lambda f: (sev_order.get(f.severity, 9), f.file_path, f.line))

    summary = f"发现 {len(findings)} 个 lint 问题"
    if stats:
        top_rules = ", ".join(f"{k}({v})" for k, v in sorted(stats.items(), key=lambda x: -x[1])[:5])
        summary += f" | Top: {top_rules}"

    return CheckResult("Ruff Lint", "fail" if findings else "pass", summary, findings)


# ---------------------------------------------------------------------------
# 3. Black 格式检查
# ---------------------------------------------------------------------------

def check_black():
    """运行 black --check。"""
    rc, stdout, stderr = run_cmd(
        ["black", "--check", "--quiet", "src/"],
        timeout=180,
    )

    if rc == 0:
        return CheckResult("Black 格式检查", "pass", "所有文件格式正确")

    if rc == -2:
        return CheckResult("Black 格式检查", "skip", "black 未安装")

    # 解析需要重新格式化的文件
    unformatted = []
    for line in (stdout + stderr).split("\n"):
        m = re.match(r"would reformat\s+(.+)", line)
        if m:
            unformatted.append(m.group(1).strip())

    findings = [Finding(
        SEVERITY_P3, "格式", f, 0,
        "文件需要重新格式化",
        "运行 `black src/` 自动修复",
    ) for f in unformatted]

    summary = f"{len(unformatted)} 个文件需要格式化"
    return CheckResult("Black 格式检查", "fail" if unformatted else "pass", summary, findings)


# ---------------------------------------------------------------------------
# 4. Pytest 测试
# ---------------------------------------------------------------------------

def _has_pytest_timeout():
    """检测 pytest-timeout 插件是否可用（缺失时 --timeout 参数会导致 usage error）。"""
    try:
        import importlib.util
        return importlib.util.find_spec("pytest_timeout") is not None
    except Exception:
        return False


def _parse_pytest_summary(text):
    """解析 pytest 输出中的统计数字。

    注意两种输出形态：
      - `--collect-only`:  "392 tests collected in 98.61s"
      - 全量执行:          "13 failed, 365 passed, 2 skipped, 12 errors in 558.04s"
    后者**不会**输出 "N tests collected"，故收集数需由实际计数回推，
    否则会显示误导性的 "收集: 0"（判定仍正确，但读数会让人误以为没跑到测试）。
    """
    def grab(patterns, cast=int, default=0):
        val = default
        for pat in patterns:
            for m in re.finditer(pat, text):
                val = cast(m.group(1))
        return val

    passed = grab([r"(\d+) passed"])
    failed = grab([r"(\d+) failed"])
    errors = grab([r"(\d+) errors?"])
    skipped = grab([r"(\d+) skipped"])
    collected = grab([r"(\d+) tests? collected", r"collected (\d+) items?"])

    if collected == 0:
        # 全量执行模式：用实际计数回推收集数
        collected = passed + failed + errors + skipped

    return {"passed": passed, "failed": failed, "errors": errors,
            "skipped": skipped, "collected": collected}


def check_pytest():
    """运行 pytest。

    修复三重缺陷（2026-09-05 实测定位）：
    1. 解释器错配：原实现调用 PATH 中的 `pytest`，实测解析到系统 Python312
       （/c/Users/.../Python312/Scripts/pytest），与 venv 依赖环境不一致，
       PL5 测试收集不到却仍报 pass。改为 `sys.executable -m pytest`，
       强制使用当前（venv）解释器。
    2. 无效参数：原实现硬编码 `--timeout=60`，该参数需 pytest-timeout 插件，
       而 venv 实测只装了 pytest 9.1.1 + pytest-cov（无 pytest-timeout）
       -> pytest 直接 usage error 退出，测试从未真正运行。
       改为按插件是否存在条件性追加。
    3. 静默成功：原实现在解析不到 "N passed" 时四个计数保持 0，
       于是 `failed == 0 and errors == 0` 成立 -> 报 pass（假绿灯）。
       改为：收集数为 0 一律判 fail，杜绝"没跑=通过"。
    """
    cmd = [sys.executable, "-m", "pytest", "tests/", "--tb=short", "-q", "--no-header"]
    if _has_pytest_timeout():
        cmd.append("--timeout=60")  # 不用 -x，收集所有结果
    # 全量实测 392 用例约 9m20s，给足余量
    rc, stdout, stderr = run_cmd(cmd, timeout=900)

    if rc == -2:
        return CheckResult("Pytest 测试", "skip", "pytest 未安装")

    combined = stdout + "\n" + stderr

    # 工具链级失败（usage error / 参数不识别）必须显式暴露，不能退化成 pass
    if rc == 4 or "unrecognized arguments" in combined or "error: unrecognized" in combined:
        return CheckResult(
            "Pytest 测试", "fail",
            f"pytest 调用失败(rc={rc})：参数不被识别，测试未运行",
            [Finding(
                SEVERITY_P0, "测试", "scripts/daily_check.py", 0,
                f"pytest 参数错误: {combined[:200]}",
                "检查 pytest 插件是否安装（如 pytest-timeout），或移除对应参数",
            )],
            combined[-2000:],
        )

    if rc == -1:
        return CheckResult(
            "Pytest 测试", "fail", "pytest 执行超时（>900s）",
            [Finding(
                SEVERITY_P1, "测试", "", 0, "pytest 全量执行超时",
                "拆分测试范围或提高超时上限",
            )],
            combined[-2000:],
        )

    findings = []
    s = _parse_pytest_summary(combined)
    passed, failed = s["passed"], s["failed"]
    errors, skipped = s["errors"], s["skipped"]
    collected = s["collected"]

    # 提取失败的测试和集合错误
    failed_tests = []
    for line in combined.split("\n"):
        line = line.strip()
        if line.startswith("FAILED"):
            failed_tests.append(line)
        elif line.startswith("ERROR"):
            failed_tests.append(line)
        # 集合阶段的导入错误
        elif "ImportError" in line or "ModuleNotFoundError" in line:
            m = re.match(r"(tests/\S+\.py)", line)
            if m:
                failed_tests.append(f"ERROR {m.group(1)} - {line[:150]}")

    for ft in failed_tests[:20]:
        m = re.match(r"(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+.+)?$", ft)
        test_name = m.group(1) if m else ft
        file_part = test_name.split("::")[0] if "::" in test_name else test_name.split(" - ")[0]
        findings.append(Finding(
            SEVERITY_P0, "测试", file_part, 0,
            f"测试失败/错误: {test_name[:150]}",
            "检查测试用例和被测代码，修复后重新运行 `pytest tests/ -v`",
        ))

    # 如果有 errors 但没提取到具体测试，从 stderr 补充
    if errors > 0 and not failed_tests and stderr:
        findings.append(Finding(
            SEVERITY_P0, "测试", "", 0,
            f"有 {errors} 个集合错误，详情: {stderr[:300]}",
            "检查测试文件的导入语句和依赖",
        ))

    summary = (f"收集: {collected}, 通过: {passed}, 失败: {failed}, "
               f"错误: {errors}, 跳过: {skipped}")

    # 关键：收集到 0 个测试 = 测试根本没被发现/执行，绝不能判定为通过。
    # 这正是三重缺陷中最危险的一环——"没跑"被当成"全过"。
    if collected == 0 and passed == 0:
        return CheckResult(
            "Pytest 测试", "fail",
            f"{summary} —— 收集到 0 个测试，测试未被执行（解释器/插件/收集错误）",
            [Finding(
                SEVERITY_P0, "测试", "tests/", 0,
                "pytest 收集到 0 个测试，不能判定为通过",
                "确认使用 venv 解释器执行 pytest；检查 conftest.py 与插件依赖是否完整",
            )],
            combined[-2000:],
        )

    status = "pass" if (failed == 0 and errors == 0) else "fail"
    return CheckResult("Pytest 测试", status, summary, findings, combined[-2000:])


# ---------------------------------------------------------------------------
# 5. Bandit 安全扫描
# ---------------------------------------------------------------------------

def check_bandit():
    """运行 bandit 安全扫描。"""
    rc, stdout, stderr = run_cmd(
        ["bandit", "-r", "src/", "-f", "json", "-q"],
        timeout=180,
    )

    if rc == -2:
        return CheckResult("Bandit 安全扫描", "skip", "bandit 未安装")

    findings = []

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return CheckResult("Bandit 安全扫描", "warn", "bandit 输出解析失败", [],
                           stderr[:500])

    issues = data.get("results", [])
    metrics = data.get("metrics", {}).get("_totals", {})

    sev_map = {"HIGH": SEVERITY_P0, "MEDIUM": SEVERITY_P1, "LOW": SEVERITY_P2}

    for issue in issues:
        sev = sev_map.get(issue.get("issue_severity", ""), SEVERITY_P3)
        test_id = issue.get("test_id", "?")
        filename = issue.get("filename", "?")
        line_no = issue.get("line_number", 0)
        text = issue.get("issue_text", "")
        conf = issue.get("issue_cwe", {}).get("link", "")

        findings.append(Finding(
            sev, f"安全:{test_id}", filename, line_no,
            f"{test_id}: {text}",
            f"参考: {conf}" if conf else "按 bandit 建议修复安全风险",
        ))

    high = metrics.get("SEVERITY.HIGH", 0)
    medium = metrics.get("SEVERITY.MEDIUM", 0)
    low = metrics.get("SEVERITY.LOW", 0)
    summary = f"HIGH: {high}, MEDIUM: {medium}, LOW: {low}"
    status = "fail" if high > 0 else ("warn" if medium > 0 else "pass")
    return CheckResult("Bandit 安全扫描", status, summary, findings)


# ---------------------------------------------------------------------------
# 6. 自定义凭据/密钥扫描
# ---------------------------------------------------------------------------

CREDENTIAL_PATTERNS = [
    (r'(?i)(password|passwd|pwd)\s*=\s*["\'][^"\']{4,}["\']', "硬编码密码"),
    (r'(?i)(api[_-]?key|apikey)\s*=\s*["\'][^"\']{8,}["\']', "硬编码 API Key"),
    (r'(?i)(secret|token)\s*=\s*["\'][^"\']{8,}["\']', "硬编码密钥/Token"),
    (r'sk-[a-zA-Z0-9]{20,}', "OpenAI API Key 泄露"),
    (r'(?i)mysql://[^:\s]+:[^@\s]+@', "数据库连接串含明文密码"),
    (r'(?i)redis://:[^@]+@', "Redis 连接串含明文密码"),
    (r'-----BEGIN (RSA |EC |DSA )?PRIVATE KEY-----', "私钥泄露"),
]

def check_credentials():
    """扫描源码中的硬编码凭据。"""
    findings = []
    py_files = collect_python_files(SRC_DIR)

    # 也扫描配置文件
    config_files = []
    for pattern in ["*.json", "*.yaml", "*.yml", "*.ini", "*.cfg", "*.env"]:
        config_files.extend(PROJECT_ROOT.glob(pattern))
        config_files.extend((PROJECT_ROOT / "config").glob(pattern))

    all_files = py_files + config_files

    for fpath in all_files:
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] scripts/daily_check.py:L518 in check_credentials: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        for i, line in enumerate(content.split("\n"), 1):
            for pattern, desc in CREDENTIAL_PATTERNS:
                if re.search(pattern, line):
                    # 排除明显的占位符/示例
                    if any(x in line.lower() for x in ["your_", "example", "placeholder",
                                                        "xxx", "change_me", "test_",
                                                        "dummy", "fake", "<", ">"]):
                        continue
                    findings.append(Finding(
                        SEVERITY_P0, "凭据泄露", fpath, i,
                        f"{desc}: {line.strip()[:100]}",
                        "将凭据移到环境变量或 .env 文件，源码中用 os.getenv() 读取",
                    ))

    # 去重（同文件同行只报一次最高级别）
    seen = set()
    unique = []
    for f in findings:
        key = (f.file_path, f.line)
        if key not in seen:
            seen.add(key)
            unique.append(f)

    summary = f"发现 {len(unique)} 处疑似硬编码凭据"
    return CheckResult("凭据扫描", "fail" if unique else "pass", summary, unique)


# ---------------------------------------------------------------------------
# 7. AST BUG 模式检测
# ---------------------------------------------------------------------------

class BugPatternVisitor(ast.NodeVisitor):
    """AST 遍历器，检测常见 BUG 模式。"""

    def __init__(self, filepath):
        self.filepath = filepath
        self.findings = []

    def _add(self, sev, category, node, desc, suggestion=""):
        self.findings.append(Finding(
            sev, category, self.filepath, getattr(node, "lineno", 0),
            desc, suggestion,
        ))

    def visit_ExceptHandler(self, node):
        # bare except: 捕获所有异常（包括 SystemExit, KeyboardInterrupt）
        if node.type is None:
            self._add(SEVERITY_P1, "BUG:裸except", node,
                      "裸 except 会吞掉 SystemExit/KeyboardInterrupt",
                      "改为 `except Exception as e:` 并记录日志")
        # except Exception 太宽泛且 pass
        elif (isinstance(node.type, ast.Name) and node.type.id == "Exception"):
            body = node.body
            if len(body) == 1 and isinstance(body[0], ast.Pass):
                self._add(SEVERITY_P1, "BUG:静默异常", node,
                          "except Exception: pass 会隐藏所有错误",
                          "至少记录日志: `logger.exception(...)` 或 `logger.error(...)`")
            elif len(body) == 1 and isinstance(body[0], ast.Expr) and \
                 isinstance(body[0].value, ast.Call):
                func = body[0].value.func
                if isinstance(func, ast.Name) and func.id == "print":
                    self._add(SEVERITY_P2, "BUG:print异常", node,
                              "异常处理用 print 而非 logger，生产环境不可见",
                              "替换为 logger.error() 或 logger.exception()")

        self.generic_visit(node)

    def visit_Assert(self, node):
        # assert 用于运行时检查（生产环境 -O 会跳过）
        if isinstance(node.test, ast.Compare):
            self._add(SEVERITY_P3, "BUG:assert校验", node,
                      "assert 在 python -O 模式下会被跳过，不应用于运行时校验",
                      "改为显式 if + raise")
        self.generic_visit(node)

    def visit_Call(self, node):
        # eval / exec 危险调用
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
            if func_name == "eval":
                self._add(SEVERITY_P1, "BUG:eval", node,
                          "eval() 执行任意代码，存在注入风险",
                          "使用 ast.literal_eval() 或专用解析器")
            elif func_name == "exec":
                self._add(SEVERITY_P1, "BUG:exec", node,
                          "exec() 执行任意代码，存在注入风险",
                          "重构为函数调用或专用解析逻辑")
            elif func_name == "globals":
                self._add(SEVERITY_P3, "BUG:globals", node,
                          "使用 globals() 可能导致意外变量注入",
                          "显式传递所需变量")

        # os.system / subprocess shell=True
        if isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr == "system":
                self._add(SEVERITY_P1, "BUG:os.system", node,
                          "os.system() 存在命令注入风险",
                          "使用 subprocess.run() 并传列表参数，不使用 shell=True")
            elif attr == "run" or attr == "Popen" or attr == "call":
                # 检查 shell=True
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        self._add(SEVERITY_P1, "BUG:shell=True", node,
                                  f"subprocess.{attr}(shell=True) 存在命令注入风险",
                                  "传列表参数，设 shell=False")

        self.generic_visit(node)

    def visit_With(self, node):
        # 检查 open() 未在 with 中使用（在函数级别检查）
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        # 检查函数参数默认值使用可变对象
        defaults = node.args.defaults + node.args.kw_defaults
        for default in defaults:
            if default is None:
                continue
            if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                self._add(SEVERITY_P2, "BUG:可变默认参数", node,
                          f"函数 {node.name} 使用可变对象作为默认参数",
                          "改为 None 并在函数内初始化: `arg = arg or []`")
        self.generic_visit(node)

    def visit_Import(self, node):
        # 检查导入但未使用的（ruff 通常会查，这里补充检测）
        self.generic_visit(node)

    def visit_Compare(self, node):
        # == None / != None
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)):
                if isinstance(comp, ast.Constant) and comp.value is None:
                    self._add(SEVERITY_P3, "BUG:==None", node,
                              "使用 == None 而非 is None",
                              "Python 惯例用 `is None` / `is not None`")
        self.generic_visit(node)


def check_bug_patterns():
    """AST 静态分析检测 BUG 模式。"""
    findings = []
    py_files = collect_python_files(SRC_DIR)

    parse_errors = 0
    for fpath in py_files:
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(content, filename=str(fpath))
        except SyntaxError as e:
            findings.append(Finding(
                SEVERITY_P0, "BUG:语法错误", fpath, e.lineno or 0,
                f"语法错误: {e.msg}",
                "修复语法错误后才能通过其他检查",
            ))
            parse_errors += 1
            continue
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] scripts/daily_check.py:L679 in check_bug_patterns: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        visitor = BugPatternVisitor(fpath)
        visitor.visit(tree)
        findings.extend(visitor.findings)

    # 按严重级别排序
    sev_order = {SEVERITY_P0: 0, SEVERITY_P1: 1, SEVERITY_P2: 2, SEVERITY_P3: 3}
    findings.sort(key=lambda f: (sev_order.get(f.severity, 9), f.file_path, f.line))

    summary = f"扫描 {len(py_files)} 文件，发现 {len(findings)} 个 BUG 模式"
    if parse_errors:
        summary += f" ({parse_errors} 个文件有语法错误)"
    return CheckResult("BUG 模式检测", "fail" if findings else "pass", summary, findings)


# ---------------------------------------------------------------------------
# 8. 导入健康检查
# ---------------------------------------------------------------------------

def check_imports():
    """检查所有 Python 文件能否被正常导入（语法层面）。"""
    findings = []
    py_files = collect_python_files(SRC_DIR)

    import_errors = 0
    for fpath in py_files:
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(content, filename=str(fpath))
        except SyntaxError as e:
            import_errors += 1
            # 已在 bug_patterns 中报告，这里不重复
            continue
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] scripts/daily_check.py:L714 in check_imports: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        # 检查是否有明显的循环导入风险（同模块内互相 import）
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module and node.module.startswith("src."):
                    imports.append(node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("src."):
                        imports.append(alias.name)

    # 检查项目能否被 import
    rc, stdout, stderr = run_cmd(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, '.'); "
         "import importlib; "
         "mods = ['src.core.features.engineer', 'src.core.models.enhanced_predictor', "
         "'src.app.auto_scheduler_v8']; "
         "[print(f'OK: {m}') if importlib.util.find_spec(m) else print(f'MISS: {m}') for m in mods]"],
        timeout=30,
    )

    if rc != 0 and stderr:
        findings.append(Finding(
            SEVERITY_P1, "导入", "", 0,
            f"核心模块导入检查异常: {stderr[:200]}",
            "检查 sys.path 配置和 __init__.py 文件",
        ))

    missing = []
    for line in stdout.split("\n"):
        if line.startswith("MISS:"):
            missing.append(line[5:].strip())

    for mod in missing:
        findings.append(Finding(
            SEVERITY_P1, "导入", "", 0,
            f"核心模块无法找到: {mod}",
            "检查模块路径或 __init__.py 是否存在",
        ))

    summary = f"检查核心模块导入，{'发现 ' + str(len(missing)) + ' 个缺失' if missing else '全部正常'}"
    status = "fail" if missing else "pass"
    return CheckResult("导入健康检查", status, summary, findings)


# ---------------------------------------------------------------------------
# 9. 依赖一致性检查
# ---------------------------------------------------------------------------

def check_dependencies():
    """检查 requirements.txt 中的依赖是否已安装（使用 pip 元数据，而非 import）。"""
    req_files = list(PROJECT_ROOT.glob("requirements*.txt"))
    req_files.extend((PROJECT_ROOT / "config").glob("requirements*.txt"))

    if not req_files:
        return CheckResult("依赖检查", "skip", "未找到 requirements.txt")

    findings = []
    total_deps = 0
    missing_deps = []
    seen_pkgs = set()

    for req_file in req_files:
        try:
            content = req_file.read_text(encoding="utf-8", errors="replace")
        except Exception:
            logging.getLogger(__name__).warning('[silent-except] scripts/daily_check.py:L783 in check_dependencies: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue

        for line in content.split("\n"):
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("-"):
                continue
            # 提取包名（去掉版本约束和 extras）
            pkg = re.split(r"[<>=!~\[ ]", line)[0].strip()
            if not pkg or pkg in seen_pkgs:
                continue
            seen_pkgs.add(pkg)
            total_deps += 1

            # 用 importlib.metadata 检查（对应 pip 注册名，不受 import 名差异影响）
            rc, _, _ = run_cmd(
                [sys.executable, "-c",
                 f"import importlib.metadata as m; m.version('{pkg}')"],
                timeout=10,
            )
            if rc != 0:
                missing_deps.append(f"{pkg} (from {req_file.name})")

    for dep in missing_deps:
        findings.append(Finding(
            SEVERITY_P2, "依赖", "", 0,
            f"未安装的依赖: {dep}",
            f"运行 `pip install {dep.split(' ')[0]}` 安装",
        ))

    summary = f"声明 {total_deps} 个依赖，缺失 {len(missing_deps)} 个"
    status = "warn" if missing_deps else "pass"
    return CheckResult("依赖一致性检查", status, summary, findings)


# ---------------------------------------------------------------------------
# 报告生成
# ---------------------------------------------------------------------------

def generate_report(results, check_date):
    """生成 Markdown 报告。"""
    report_path = REPORTS_DIR / f"daily_check_{check_date}.md"

    # 统计
    all_findings = []
    for r in results:
        all_findings.extend(r.findings)

    sev_counts = defaultdict(int)
    for f in all_findings:
        sev_counts[f.severity] += 1

    total_p0 = sev_counts[SEVERITY_P0]
    total_p1 = sev_counts[SEVERITY_P1]
    total_p2 = sev_counts[SEVERITY_P2]
    total_p3 = sev_counts[SEVERITY_P3]

    # 生成报告
    lines = []
    lines.append(f"# PL5 每日自动检查报告")
    lines.append(f"")
    lines.append(f"**检查日期**: {check_date}")
    lines.append(f"**生成时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"**项目路径**: {PROJECT_ROOT}")
    lines.append(f"")
    lines.append(f"---")
    lines.append(f"")
    lines.append(f"## 概览")
    lines.append(f"")
    lines.append(f"| 检查项 | 状态 | 摘要 |")
    lines.append(f"|--------|------|------|")
    for r in results:
        icon = {"pass": "✅", "fail": "❌", "warn": "⚠️", "skip": "⏭️"}.get(r.status, "?")
        lines.append(f"| {r.name} | {icon} {r.status} | {r.summary} |")
    lines.append(f"")
    lines.append(f"### 问题统计")
    lines.append(f"")
    lines.append(f"| 严重级别 | 数量 | 说明 |")
    lines.append(f"|----------|------|------|")
    lines.append(f"| P0 阻断性 | {total_p0} | 必须立即修复，阻断部署 |")
    lines.append(f"| P1 高优先 | {total_p1} | 应尽快修复 |")
    lines.append(f"| P2 中优先 | {total_p2} | 计划修复 |")
    lines.append(f"| P3 低/建议 | {total_p3} | 可选优化 |")
    lines.append(f"| **合计** | **{len(all_findings)}** | |")
    lines.append(f"")

    # 健康评分
    score = 100
    score -= total_p0 * 10
    score -= total_p1 * 3
    score -= total_p2 * 1
    score -= total_p3 * 0.5
    score = max(0, int(score))
    score_icon = "🟢" if score >= 80 else ("🟡" if score >= 60 else "🔴")
    lines.append(f"**项目健康评分**: {score_icon} {score}/100")
    lines.append(f"")
    lines.append(f"---")
    lines.append(f"")

    # 按检查项详细展开
    for r in results:
        lines.append(f"## {r.name}")
        lines.append(f"")
        lines.append(f"**状态**: {r.status} | **摘要**: {r.summary}")
        lines.append(f"")

        if not r.findings:
            lines.append(f"无发现问题。")
            lines.append(f"")
            continue

        # 按严重级别分组
        for sev in [SEVERITY_P0, SEVERITY_P1, SEVERITY_P2, SEVERITY_P3]:
            sev_findings = [f for f in r.findings if f.severity == sev]
            if not sev_findings:
                continue

            lines.append(f"### {severity_icon(sev)} {sev} ({len(sev_findings)} 项)")
            lines.append(f"")
            lines.append(f"| 文件 | 行号 | 类别 | 描述 | 优化建议 |")
            lines.append(f"|------|------|------|------|----------|")
            for f in sev_findings[:50]:  # 每级别最多50条
                desc = f.description.replace("|", "\\|").replace("\n", " ")[:120]
                sug = f.suggestion.replace("|", "\\|").replace("\n", " ")[:120]
                lines.append(f"| `{f.rel_path()}` | {f.line} | {f.category} | {desc} | {sug} |")
            if len(sev_findings) > 50:
                lines.append(f"| ... | ... | ... | 还有 {len(sev_findings) - 50} 项 | ... |")
            lines.append(f"")

        lines.append(f"---")
        lines.append(f"")

    # 优化方案汇总
    lines.append(f"## 优化方案汇总")
    lines.append(f"")

    if total_p0 > 0:
        lines.append(f"### {severity_icon(SEVERITY_P0)} 立即修复（P0）")
        lines.append(f"")
        p0_findings = [f for f in all_findings if f.severity == SEVERITY_P0]
        seen_cats = set()
        for f in p0_findings:
            if f.category in seen_cats:
                continue
            seen_cats.add(f.category)
            lines.append(f"- **{f.category}**: {f.description[:100]}")
            if f.suggestion:
                lines.append(f"  - 优化: {f.suggestion}")
        lines.append(f"")

    if total_p1 > 0:
        lines.append(f"### {severity_icon(SEVERITY_P1)} 尽快修复（P1）")
        lines.append(f"")
        p1_findings = [f for f in all_findings if f.severity == SEVERITY_P1]
        seen_cats = set()
        for f in p1_findings:
            if f.category in seen_cats:
                continue
            seen_cats.add(f.category)
            lines.append(f"- **{f.category}**: {f.description[:100]}")
            if f.suggestion:
                lines.append(f"  - 优化: {f.suggestion}")
        lines.append(f"")

    # 建议的优化路径
    lines.append(f"### 推荐修复顺序")
    lines.append(f"")
    lines.append(f"1. **P0 阻断性问题** ({total_p0} 项): 语法错误、测试失败、凭据泄露 — 阻断部署")
    lines.append(f"2. **P1 高优先级** ({total_p1} 项): 安全风险、裸异常、危险函数 — 影响安全和稳定性")
    lines.append(f"3. **P2 中优先级** ({total_p2} 项): 可变默认参数、依赖缺失 — 影响可维护性")
    lines.append(f"4. **P3 低/建议** ({total_p3} 项): 格式、代码风格 — 提升代码质量")
    lines.append(f"")
    lines.append(f"---")
    lines.append(f"")
    lines.append(f"*本报告由 PL5 每日自动检查脚本生成，脚本路径: `scripts/daily_check.py`*")
    lines.append(f"")

    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


# ---------------------------------------------------------------------------
# 主函数
# ---------------------------------------------------------------------------

def main():
    check_date = datetime.now().strftime("%Y-%m-%d")
    print(f"[{datetime.now().strftime('%H:%M:%S')}] PL5 每日检查开始 — {check_date}")
    print(f"项目路径: {PROJECT_ROOT}")
    print()

    results = []

    # 1. Git 健康
    print("[1/9] Git 健康检查...")
    results.append(check_git_health())

    # 2. Ruff Lint
    print("[2/9] Ruff Lint...")
    results.append(check_ruff())

    # 3. Black 格式
    print("[3/9] Black 格式检查...")
    results.append(check_black())

    # 4. Pytest
    print("[4/9] Pytest 测试...")
    results.append(check_pytest())

    # 5. Bandit 安全扫描
    print("[5/9] Bandit 安全扫描...")
    results.append(check_bandit())

    # 6. 凭据扫描
    print("[6/9] 凭据/密钥扫描...")
    results.append(check_credentials())

    # 7. BUG 模式检测
    print("[7/9] AST BUG 模式检测...")
    results.append(check_bug_patterns())

    # 8. 导入健康
    print("[8/9] 导入健康检查...")
    results.append(check_imports())

    # 9. 依赖一致性
    print("[9/9] 依赖一致性检查...")
    results.append(check_dependencies())

    # 生成报告
    print()
    print("生成报告...")
    report_path = generate_report(results, check_date)

    # 打印摘要
    print()
    print("=" * 60)
    print(f"检查完成 — {check_date}")
    print(f"报告已保存: {report_path}")
    print()
    print(f"{'检查项':<25} {'状态':<8} {'摘要'}")
    print("-" * 60)
    for r in results:
        print(f"{r.name:<25} {r.status:<8} {r.summary}")
    print("-" * 60)

    total_findings = sum(len(r.findings) for r in results)
    p0 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P0)
    p1 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P1)
    p2 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P2)
    p3 = sum(1 for r in results for f in r.findings if f.severity == SEVERITY_P3)
    print(f"总计: {total_findings} 项 (P0:{p0} P1:{p1} P2:{p2} P3:{p3})")
    print("=" * 60)

    # 返回退出码：有 P0 则返回 1
    return 1 if p0 > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
