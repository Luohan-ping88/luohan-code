"""M-05 / M-06 / M-07 / M-08 / M-09 / M-10 / M-11 —— src/ai/security.py 批量修复。

精确字符串替换 + 计数断言，任何一处不匹配即整体中断（不落盘）。
"""
from __future__ import annotations

import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

P = r"F:\PL5\src\ai\security.py"

with open(P, "r", encoding="utf-8") as f:
    s = f.read()

orig_len = len(s)


def rep(old: str, new: str, expect: int, tag: str) -> None:
    global s
    n = s.count(old)
    if n != expect:
        raise SystemExit(f"[{tag}] 期望 {expect} 处，实际 {n} 处，中断。片段: {old[:100]!r}")
    s = s.replace(old, new, -1 if expect > 1 else 1)
    print(f"[{tag}] OK 替换 {n} 处")


def rep_first(old: str, new: str, tag: str) -> None:
    """只替换首次出现（用于存在重复定义、锚点不唯一的场景，如 C-11 重复类）。"""
    global s
    n = s.count(old)
    if n == 0:
        raise SystemExit(f"[{tag}] 未找到锚点，中断。片段: {old[:100]!r}")
    s = s.replace(old, new, 1)
    print(f"[{tag}] OK 替换首次出现（共 {n} 处同名锚点）")


# ── 顶部导入 time（M-10 需要） ────────────────────────────────
rep("import string\n", "import string\nimport time\n", 1, "顶部 time 导入")

# ── M-11: sanitize_string 黑名单删除 → 编码化 ─────────────────
rep(
    '''        if not isinstance(value, str):
            return str(value)

        # 移除危险字符
        dangerous_chars = [";", "'", '"', "`", "$", "|", "&", ">", "<", "!", "\\\\"]
        for char in dangerous_chars:
            value = value.replace(char, "")

        # 移除多余的空白字符
        value = " ".join(value.split())

        return value
''',
    '''        if not isinstance(value, str):
            return str(value)

        # 【M-11】原实现为"黑名单逐字符删除"，存在两个问题：
        #   1) 不可穷举——%00、控制字符、全角符号、Unicode 变体均不在名单内，形同虚设；
        #   2) 静默篡改数据——"O'Brien" 被改成 "OBrien"，调用方拿到的不是原值。
        # 改为"编码化"：保留原始内容，把具备注入能力的字符转义为实体，
        # 下游渲染/拼接时即失去语法作用，且信息不丢失。
        import html as _html

        # 归一化换行/制表符为空格，剔除不可见控制字符
        value = value.replace("\\r", " ").replace("\\n", " ").replace("\\t", " ")
        value = "".join(ch for ch in value if ch.isprintable())
        value = " ".join(value.split())

        return _html.escape(value, quote=True)
''',
    1,
    "M-11 sanitize_string",
)

# ── M-08: SQL 注入检测模式收紧 ────────────────────────────────
rep(
    '''        sql_patterns = [
            r"\\b(SELECT|INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|TRUNCATE)\\b",
            r"\\b(OR|AND)\\s+\\d+\\s*=\\s*\\d+",
            r"\\bUNION\\s+SELECT\\b",
            r"\\b--\\b",
            r"\\b;\\b",
            r"\\b\\'\\b",
            r"\\b\\"\\b",
            r"\\bEXEC\\b",
            r"\\bEXECUTE\\b",
            r"\\bXP_\\w+\\b",
            r"\\bsp_\\w+\\b",
        ]
''',
    '''        # 【M-08】删除裸分号 / 裸单引号 / 裸双引号三条过宽规则：
        # 它们对正常输入（"你好；世界"、"it's"、带引号的中文书名号）100% 误报，
        # 实际效果是"拒绝一切含标点的文本"，反而掩盖真正的注入特征。
        # 收紧为要求"SQL 语法上下文"：关键字 + 结构，或明显的注释截断 / 延时 / 系统表探测。
        sql_patterns = [
            r"\\b(SELECT|INSERT|UPDATE|DELETE|DROP|TRUNCATE)\\b\\s+\\b(FROM|INTO|TABLE|DATABASE|WHERE)\\b",
            r"\\bUNION\\s+(ALL\\s+)?SELECT\\b",
            r"\\b(OR|AND)\\s+\\d+\\s*=\\s*\\d+",
            r"\\b(OR|AND)\\s+[\\w\\'\\"(]+\\s*=\\s*[\\w\\'\\"(]+",
            r";\\s*(DROP|DELETE|UPDATE|INSERT|SELECT|TRUNCATE|ALTER|CREATE)\\b",
            r"(--|#|/\\*)\\s*$",
            r"/\\*.*?\\*/",
            r"\\b(SLEEP|BENCHMARK|PG_SLEEP)\\s*\\(",
            r"\\bWAITFOR\\s+DELAY\\b",
            r"\\b(EXEC|EXECUTE)\\s+(XP_|SP_)\\w+",
            r"\\bXP_\\w+\\b",
            r"\\bINFORMATION_SCHEMA\\b",
        ]
''',
    1,
    "M-08 SQL 模式",
)

# ── M-09: 命令注入检测模式收紧 ────────────────────────────────
rep(
    '''        cmd_patterns = [
            r"\\b(bash|sh|cmd|powershell|python|perl|ruby|php)\\b",
            r"\\b(echo|cat|ls|dir|rm|del|mkdir|touch|chmod|chown)\\b",
            r"\\b(\\|\\||\\&\\&|;|\\`|\\$\\()\\b",
            r"\\b(wget|curl|nc|netcat|telnet)\\b",
            r"\\b(/bin/|/usr/bin/|/usr/local/bin/)\\b",
        ]
''',
    '''        # 【M-09】原规则把 "python" / "ls" / "cat" / "echo" / "sh" 等常见单词本身当成注入，
        # 任何提及这些词的技术描述都会被误杀；而把分号、反引号、命令替换符这类标点
        # 两侧都加上词边界断言（\\b...\\b）时，断言本身也永远匹配不上。
        # 收紧为"命令 + 控制符/执行上下文"组合：命令替换、解释器 -c、危险命令拼接、
        # 下载即执行、写系统目录、反弹 shell 监听。
        cmd_patterns = [
            r"[;&|]{1,2}\\s*(rm|del|format|mkfs|dd|shutdown|reboot)\\b",
            r"\\$\\([^)]+\\)|\\`[^\\`]+\\`",
            r"\\b(bash|sh|zsh|powershell|cmd(\\.exe)?|python|perl|ruby|php)\\s+-c\\b",
            r"\\b(eval|exec|system|popen|subprocess)\\s*\\(",
            r"\\b(wget|curl)\\b[^\\n]{0,80}\\|\\s*(bash|sh|python|perl)\\b",
            r"(\\>|\\>\\>)\\s*/etc/\\w+",
            r"/(bin|usr/bin|usr/local/bin|sbin)/(sh|bash|python|perl|nc|curl|wget)\\b",
            r"\\b(nc|netcat)\\s+-[a-z]*l[a-z]*\\s+\\d+",
        ]
''',
    1,
    "M-09 命令注入模式",
)

# ── M-05: _get_client_ip 从 HTTP 头提取 ───────────────────────
rep(
    '''    def _get_client_ip(self) -> str:
        """获取客户端IP地址"""
        import socket

        try:
            # 尝试获取外部IP
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0)
            s.connect(("8.8.8.8", 1))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception:
            return socket.gethostbyname(socket.gethostname())
''',
    '''    def _get_client_ip(self, request: Any = None) -> str:
        """获取客户端IP地址

        【M-05】原实现用 UDP connect("8.8.8.8", 1) 后读 `getsockname()`——拿到的其实是
        **本机出口 IP**，与请求方毫无关系，导致审计日志中所有条目的 ip_address 都是同一个
        错误值（审计失真，且每次记录都要发一次外部 socket）。
        改为：有 request 时从 HTTP 头提取；无 request 上下文时返回 "unknown"——
        宁可缺失，不伪造。

        Args:
            request: 可选，FastAPI / Starlette Request 对象

        Returns:
            客户端 IP；无法获取时返回 "unknown"
        """
        return extract_client_ip(request)
''',
    1,
    "M-05 _get_client_ip",
)

# 模块级 extract_client_ip（插到 SecurityAuditor 类定义前）
rep(
    "class SecurityAuditor:",
    '''def extract_client_ip(request: Any) -> str:
    """从 HTTP 请求中提取客户端 IP（M-05 配套工具函数）。

    取值优先级：X-Forwarded-For 最左侧一跳 → X-Real-IP / CF-Connecting-IP →
    request.client.host → "unknown"。

    ⚠️ 安全前提：X-Forwarded-For 可被客户端伪造。仅当本服务部署在**可信反向代理**
    （由其覆写该头）之后才应信任；否则应改用 request.client.host。

    Args:
        request: FastAPI / Starlette Request 对象，可为 None

    Returns:
        IP 字符串；无法获取时返回 "unknown"
    """
    if request is None:
        return "unknown"

    headers = getattr(request, "headers", None)
    if headers is not None:
        get = getattr(headers, "get", None)
        if callable(get):
            xff = get("x-forwarded-for")
            if xff:
                # 取最左侧（最原始客户端）一跳
                return xff.split(",")[0].strip()
            for key in ("x-real-ip", "cf-connecting-ip", "true-client-ip"):
                val = get(key)
                if val:
                    return val.strip()

    client = getattr(request, "client", None)
    host = getattr(client, "host", None)
    return host or "unknown"


class SecurityAuditor:''',
    1,
    "M-05 extract_client_ip",
)

# 把 request 透传到日志链路，否则 M-05 修复无法在调用侧生效
rep(
    '''    def log_event(self, event_type: str, user: str, action: str, details: dict[str, Any]) -> None:
        """记录安全事件

        Args:
            event_type: 事件类型 (login, logout, tool_execution, error, etc.)
            user: 用户
            action: 操作
            details: 详细信息
        """
        # 创建日志条目
        log_entry = self._create_log_entry(event_type, user, action, details)''',
    '''    def log_event(
        self,
        event_type: str,
        user: str,
        action: str,
        details: dict[str, Any],
        request: Any = None,
    ) -> None:
        """记录安全事件

        Args:
            event_type: 事件类型 (login, logout, tool_execution, error, etc.)
            user: 用户
            action: 操作
            details: 详细信息
            request: 可选，HTTP Request 对象；传入时用于提取真实客户端 IP（M-05）
        """
        # 创建日志条目
        log_entry = self._create_log_entry(event_type, user, action, details, request)''',
    1,
    "M-05 log_event 透传",
)

rep(
    '''    def _create_log_entry(
        self, event_type: str, user: str, action: str, details: dict[str, Any]
    ) -> dict[str, Any]:''',
    '''    def _create_log_entry(
        self,
        event_type: str,
        user: str,
        action: str,
        details: dict[str, Any],
        request: Any = None,
    ) -> dict[str, Any]:''',
    1,
    "M-05 _create_log_entry 签名",
)

rep(
    '''            "ip_address": self._get_client_ip(),
            "process_id": os.getpid(),''',
    '''            "ip_address": self._get_client_ip(request),
            "process_id": os.getpid(),''',
    1,
    "M-05 日志条目取 IP",
)

# ── M-06: _save_logs 原子写 ───────────────────────────────────
rep(
    '''    def _save_logs(self) -> None:
        """保存日志到文件"""
        if self.log_file:
            try:
                import json

                # 确保目录存在
                log_dir = os.path.dirname(self.log_file)
                if log_dir:
                    os.makedirs(log_dir, exist_ok=True)
                with open(self.log_file, "w", encoding="utf-8") as f:
                    json.dump(self.audit_logs, f, ensure_ascii=False, indent=2)
            except Exception as e:
                logger.error(f"Failed to save audit logs: {e}")
''',
    '''    def _save_logs(self) -> None:
        """保存日志到文件（原子写）

        【M-06】原实现直接 `open(path, "w")` 覆盖写：写入过程中进程被杀 / 磁盘写满 /
        并发保存，都会留下被截断的 JSON——历史审计记录全部丢失且文件再也无法解析。
        改为「临时文件 → fsync → os.replace」原子替换：任意时刻读到的都是完整快照。
        （未采用追加写，是因为本方法写的是内存全量快照，追加会导致条目重复累积。）
        """
        if not self.log_file:
            return
        try:
            import json
            import tempfile

            # 确保目录存在
            log_dir = os.path.dirname(self.log_file)
            if log_dir:
                os.makedirs(log_dir, exist_ok=True)

            fd, tmp_path = tempfile.mkstemp(dir=log_dir or None, prefix=".audit_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.audit_logs, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, self.log_file)
            except Exception:
                # 写失败时清理临时文件，避免垃圾堆积
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as e:
            logger.error(f"Failed to save audit logs: {e}")
''',
    1,
    "M-06 _save_logs 原子写",
)

# ── M-07: scan_file_system 限制范围 / 深度 / 文件数 ────────────
rep(
    '''        for root, dirs, files in os.walk(directory):
            # 跳过某些目录
            dirs[:] = [d for d in dirs if d not in ["__pycache__", ".git", "node_modules"]]

            for file in files:
                if file in sensitive_files:
                    file_path = os.path.join(root, file)
                    vulnerabilities.append(
                        {
                            "type": "SENSITIVE_FILE",
                            "severity": "medium",
                            "description": f"Potentially sensitive file found: {file_path}",
                            "file": file_path,
                        }
                    )

        return vulnerabilities
''',
    '''        # 【M-07】原实现对传入目录做无范围、无深度的 os.walk：directory 一旦被外部控制
        # （如 "/" 或 "C:\\\\"）会遍历整个磁盘，且任意路径都会进入扫描结果（信息外泄面）。
        # 现加四道约束：①必须落在项目根内 ②最大深度 ③最大文件数 ④跳过噪声/依赖目录。
        scan_root = _resolve_scan_root(directory)
        if scan_root is None:
            return [
                {
                    "type": "SCAN_SCOPE_REJECTED",
                    "severity": "info",
                    "description": f"Refusing to scan outside the project root: {directory}",
                }
            ]

        scanned = 0
        truncated = False
        for root, dirs, files in os.walk(scan_root):
            # 深度上限：达到后不再下钻
            if root[len(scan_root) :].count(os.sep) >= _MAX_SCAN_DEPTH:
                dirs[:] = []
            dirs[:] = [d for d in dirs if d not in _SCAN_EXCLUDED_DIRS]

            for file in files:
                scanned += 1
                if scanned > _MAX_SCAN_FILES:
                    truncated = True
                    break
                if file in sensitive_files:
                    file_path = os.path.join(root, file)
                    vulnerabilities.append(
                        {
                            "type": "SENSITIVE_FILE",
                            "severity": "medium",
                            "description": f"Potentially sensitive file found: {file_path}",
                            "file": file_path,
                        }
                    )
            if truncated:
                logger.warning(
                    f"scan_file_system: 文件数达到上限 {_MAX_SCAN_FILES}，提前终止扫描"
                )
                break

        return vulnerabilities
''',
    1,
    "M-07 scan_file_system",
)

# M-07 配套常量与路径约束函数（插到 VulnerabilityScanner 类定义前）
rep_first(
    "class VulnerabilityScanner:",
    '''# 【M-07】文件系统扫描边界常量
_SCAN_EXCLUDED_DIRS = {
    "__pycache__",
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "venv_tf",
    ".mypy_cache",
    ".pytest_cache",
    ".idea",
    ".vscode",
    "dist",
    "build",
    "_archive",
    "backups",
    ".workbuddy",
}
_MAX_SCAN_DEPTH = 8
_MAX_SCAN_FILES = 20000


def _project_root() -> str:
    """返回项目根目录（src/ai/security.py → 上溯三级）。"""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _resolve_scan_root(directory: str | None) -> str | None:
    """把扫描目录约束到项目根内。

    Args:
        directory: 相对项目根的目录，或绝对路径

    Returns:
        归一化后的绝对路径；越界或不存在时返回 None（调用方应拒绝扫描）
    """
    root = _project_root()
    target = os.path.abspath(os.path.join(root, directory or "."))
    if target != root and not target.startswith(root + os.sep):
        return None
    return target if os.path.isdir(target) else None


class VulnerabilityScanner:''',
    "M-07 边界常量",
)

# ── M-10: AntiDosProtection 全局清扫 + 上限 ───────────────────
rep(
    '''        self.max_requests = max_requests
        self.window = window
        self.requests = {}
''',
    '''        self.max_requests = max_requests
        self.window = window
        self.requests = {}
        # 【M-10】原实现只在"同一个 ip 再次来访"时才清理它自己的记录：
        # 只来一次的 IP 条目永远留在字典里 → 无界增长，本身就是可被利用的 DoS 面。
        # 新增：全局定期清扫 + 追踪 IP 数量上限。
        self._last_sweep = time.time()
        self._max_tracked_ips = 10000
''',
    1,
    "M-10 __init__",
)

rep(
    '''        import time

        now = time.time()

        # 清理过期的请求记录
        if ip in self.requests:
            self.requests[ip] = [t for t in self.requests[ip] if now - t < self.window]

        # 检查请求数
        if ip not in self.requests:
            self.requests[ip] = []
''',
    '''        now = time.time()
        self._sweep_if_needed(now)

        # 清理过期的请求记录
        if ip in self.requests:
            self.requests[ip] = [t for t in self.requests[ip] if now - t < self.window]

        # 检查请求数
        if ip not in self.requests:
            self.requests[ip] = []
''',
    1,
    "M-10 check_request",
)

rep(
    '''    def get_request_count(self, ip: str) -> int:''',
    '''    def _sweep_if_needed(self, now: float) -> None:
        """全局定期清扫：剔除窗口内已无活动的 IP 条目，防止 self.requests 无界增长。

        Args:
            now: 当前时间戳
        """
        # 至少间隔一个窗口才清扫一次，避免高频遍历
        if now - self._last_sweep < self.window:
            return
        self._last_sweep = now

        stale = [k for k, ts in self.requests.items() if not ts]
        for k in stale:
            del self.requests[k]

        if len(self.requests) > self._max_tracked_ips:
            overflow = len(self.requests) - self._max_tracked_ips
            # 按"最后一次请求时间"升序淘汰最久未活跃的 IP
            by_last = sorted(
                self.requests.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0
            )
            for k, _ in by_last[:overflow]:
                del self.requests[k]
            logger.warning(
                f"AntiDosProtection: 追踪 IP 数超过上限 {self._max_tracked_ips}，已淘汰 {overflow} 条"
            )

    def get_request_count(self, ip: str) -> int:''',
    1,
    "M-10 _sweep_if_needed",
)

with open(P, "w", encoding="utf-8") as f:
    f.write(s)

print(f"\n完成：{orig_len} → {len(s)} 字符")
