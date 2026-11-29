"""M-01 / M-02 / M-84 / M-85 / M-86 —— src/ai/api.py 批量修复。

全部为精确字符串替换 + 计数断言，失败即中断，不做模糊匹配。
"""
from __future__ import annotations

import io
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[2]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

P = r"F:\PL5\src\ai\api.py"

with open(P, "r", encoding="utf-8") as f:
    s = f.read()

orig_len = len(s)


def rep(old: str, new: str, expect: int, tag: str) -> None:
    global s
    n = s.count(old)
    if n != expect:
        raise SystemExit(f"[{tag}] 期望 {expect} 处，实际 {n} 处，中断。片段: {old[:80]!r}")
    s = s.replace(old, new)
    print(f"[{tag}] OK 替换 {n} 处")


# ── M-85: import asyncio 提升到文件顶部 ──────────────────────
rep(
    "import json\nimport logging\n",
    "import asyncio\nimport json\nimport logging\n",
    1,
    "M-85 顶部导入",
)
rep(
    "            await asyncio.sleep(5)\n\n    import asyncio\n\n    asyncio.create_task(poll())\n",
    "            await asyncio.sleep(5)\n\n    asyncio.create_task(poll())\n",
    1,
    "M-85 局部导入#1",
)
rep(
    '    """发送工作流状态更新"""\n    import asyncio\n\n    message = {\n',
    '    """发送工作流状态更新"""\n    message = {\n',
    1,
    "M-85 局部导入#2",
)

# ── M-01: 对外错误响应泛化 ───────────────────────────────────
rep(
    "logger = get_logger(__name__)\n",
    'logger = get_logger(__name__)\n\n'
    "# 【M-01】对外错误响应统一泛化，避免把内部异常细节（路径/堆栈/依赖名）返回给调用方；\n"
    "# 详细原因只写入服务端日志，便于排障又不泄露实现。\n"
    '_INTERNAL_ERROR_MSG = "内部错误，详情见服务端日志"\n',
    1,
    "M-01 常量",
)
rep('"error": str(e),', '"error": _INTERNAL_ERROR_MSG,', 4, "M-01 str(e) 逗号式")
rep('"error": str(e)}', '"error": _INTERNAL_ERROR_MSG}', 1, "M-01 str(e) 尾式")

# ── M-02: traceback.print_exc() → logger.exception ──────────
rep(
    "        import traceback\n\n        traceback.print_exc()\n",
    "",
    3,
    "M-02 移除 print_exc",
)
for zh in ("获取PL5预测失败", "获取训练状态失败", "获取日循环时间线失败"):
    rep(
        f'        logger.error(f"{zh}: {{e}}")\n',
        f'        logger.exception("{zh}")\n',
        1,
        f"M-02 logger.exception({zh})",
    )

# ── M-86: 删除结果被丢弃的死代码 .lower() ────────────────────
rep("                    line.lower()\n", "", 1, "M-86 line.lower()")
rep("            task_name.lower()\n", "", 1, "M-86 task_name.lower()")

# ── M-84: RateLimitMiddleware 加互斥锁 ───────────────────────
rep(
    "import asyncio\nimport json\nimport logging\n",
    "import asyncio\nimport json\nimport logging\nimport threading\n",
    1,
    "M-84 threading 导入",
)

rep(
    "        self.block_duration_seconds = int(os.getenv(\"RATE_LIMIT_BLOCK_SECONDS\", \"600\"))  # 默认封禁10分钟\n"
    "        self._last_cleanup = time.time()\n",
    "        self.block_duration_seconds = int(os.getenv(\"RATE_LIMIT_BLOCK_SECONDS\", \"600\"))  # 默认封禁10分钟\n"
    "        self._last_cleanup = time.time()\n"
    "        # 【M-84】计数器为共享可变状态，多 worker / 线程池并发下存在读-改-写竞态；\n"
    "        # 加锁保证「封禁检查 + 配额消费」原子化（锁内不含任何 await）。\n"
    "        self._lock = threading.Lock()\n",
    1,
    "M-84 锁初始化",
)

OLD_CALL = '''        path = scope.get("path", "")
        category = self._get_endpoint_category(path)
        limit_config = self._get_limit_config(category)
        max_requests = limit_config["max_requests"]
        window_seconds = limit_config["window_seconds"]

        # 初始化或清理请求记录
        if client_ip not in self.requests:
            self.requests[client_ip] = {}
        self.requests[client_ip]["last_seen"] = now
        if category not in self.requests[client_ip]:
            self.requests[client_ip][category] = []

        # 清理过期记录
        self.requests[client_ip][category] = [
            t for t in self.requests[client_ip][category] if now - t < window_seconds
        ]

        # 检查请求数
        if len(self.requests[client_ip][category]) >= max_requests:
            # 记录违规次数
            if "violations" not in self.requests[client_ip]:
                self.requests[client_ip]["violations"] = 0
            self.requests[client_ip]["violations"] += 1

            # 如果违规超过5次，封禁IP（带 TTL，而非永久）
            if self.requests[client_ip]["violations"] >= 5:
                self.blocked_ips[client_ip] = now
                response = JSONResponse(
                    status_code=http_status.HTTP_403_FORBIDDEN,
                    content={"detail": "IP blocked due to repeated rate limit violations"},
                )
            else:
                response = JSONResponse(
                    status_code=http_status.HTTP_429_TOO_MANY_REQUESTS,
                    content={
                        "detail": f"Rate limit exceeded for {category} endpoints",
                        "retry_after": window_seconds,
                        "violations": self.requests[client_ip]["violations"],
                        "max_violations_before_block": 5,
                    },
                )
            await response(scope, receive, send)
            return

        # 记录请求
        self.requests[client_ip][category].append(now)

        # 处理请求
        await self.app(scope, receive, send)
'''

NEW_CALL = '''        path = scope.get("path", "")

        # 【M-84】在锁内一次性完成「封禁检查 + 配额消费」，锁内无 await，不会阻塞事件循环。
        with self._lock:
            allowed, status_code, content = self._check_and_consume(client_ip, path, now)

        if not allowed:
            await JSONResponse(status_code=status_code, content=content)(scope, receive, send)
            return

        # 处理请求
        await self.app(scope, receive, send)
'''

rep(OLD_CALL, NEW_CALL, 1, "M-84 __call__ 重构")

# 删除 __call__ 中已被 _check_and_consume 吸收的封禁检查块
OLD_BLOCKED = '''        now = time.time()
        # 【P2修复】定期清理过期封禁/陈旧记录
        self._cleanup_stale(now)

        # 检查是否被封禁（带 TTL）
        blocked_at = self.blocked_ips.get(client_ip)
        if blocked_at is not None and now - blocked_at < self.block_duration_seconds:
            response = JSONResponse(
                status_code=http_status.HTTP_403_FORBIDDEN,
                content={
                    "detail": "IP blocked due to repeated rate limit violations",
                    "retry_after": int(self.block_duration_seconds - (now - blocked_at)),
                },
            )
            await response(scope, receive, send)
            return
        elif blocked_at is not None:
            # 封禁已过期，自动解除
            del self.blocked_ips[client_ip]

'''
NEW_BLOCKED = '''        now = time.time()

'''
rep(OLD_BLOCKED, NEW_BLOCKED, 1, "M-84 移除旧封禁检查块")

# 移除不再使用的局部 http_status 导入
rep(
    "        from fastapi import Request\n        from fastapi import status as http_status\n        from fastapi.responses import JSONResponse\n",
    "        from fastapi import Request\n        from fastapi.responses import JSONResponse\n",
    1,
    "M-84 清理未用导入",
)

# 新增 _check_and_consume 方法（插在 __call__ 之前）
HELPER = '''    def _check_and_consume(
        self, client_ip: str, path: str, now: float
    ) -> tuple[bool, int, dict[str, Any]]:
        """在持有 self._lock 的前提下完成「封禁检查 + 配额消费」。

        ⚠️ 约定：必须在 `with self._lock:` 内调用；本方法内不得出现 await / I/O，
        否则会把事件循环堵在锁上。

        Args:
            client_ip: 客户端 IP
            path: 请求路径
            now: 当前时间戳（由调用方统一传入，保证同一请求内时间一致）

        Returns:
            (是否放行, HTTP 状态码, 响应内容)；放行时后两项无意义。
        """
        # 1) 定期清理：解除过期封禁 + 移除长期无活动 IP 的计数
        self._cleanup_stale(now)

        # 2) 封禁检查（带 TTL）
        blocked_at = self.blocked_ips.get(client_ip)
        if blocked_at is not None:
            if now - blocked_at < self.block_duration_seconds:
                return (
                    False,
                    403,  # HTTP 403 Forbidden
                    {
                        "detail": "IP blocked due to repeated rate limit violations",
                        "retry_after": int(self.block_duration_seconds - (now - blocked_at)),
                    },
                )
            # 封禁已过期，自动解除
            del self.blocked_ips[client_ip]

        # 3) 配额消费
        category = self._get_endpoint_category(path)
        limit_config = self._get_limit_config(category)
        max_requests = limit_config["max_requests"]
        window_seconds = limit_config["window_seconds"]

        if client_ip not in self.requests:
            self.requests[client_ip] = {}
        self.requests[client_ip]["last_seen"] = now
        if category not in self.requests[client_ip]:
            self.requests[client_ip][category] = []

        # 清理过期记录
        self.requests[client_ip][category] = [
            t for t in self.requests[client_ip][category] if now - t < window_seconds
        ]

        if len(self.requests[client_ip][category]) >= max_requests:
            if "violations" not in self.requests[client_ip]:
                self.requests[client_ip]["violations"] = 0
            self.requests[client_ip]["violations"] += 1

            # 违规超过 5 次封禁 IP（带 TTL，而非永久）
            if self.requests[client_ip]["violations"] >= 5:
                self.blocked_ips[client_ip] = now
                return (
                    False,
                    403,  # HTTP 403 Forbidden
                    {"detail": "IP blocked due to repeated rate limit violations"},
                )
            return (
                False,
                429,  # HTTP 429 Too Many Requests
                {
                    "detail": f"Rate limit exceeded for {category} endpoints",
                    "retry_after": window_seconds,
                    "violations": self.requests[client_ip]["violations"],
                    "max_violations_before_block": 5,
                },
            )

        # 记录本次请求
        self.requests[client_ip][category].append(now)
        return True, 200, {}

    async def __call__(self, scope, receive, send):
'''

ANCHOR = (
    '    def _get_limit_config(self, category: str) -> dict:\n'
    '        """获取限制配置"""\n'
    '        return self.config.get(category, self.config["default"])\n\n'
    "    async def __call__(self, scope, receive, send):\n"
)
rep(ANCHOR, ANCHOR.replace("    async def __call__(self, scope, receive, send):\n", HELPER), 1, "M-84 插入 helper")

with open(P, "w", encoding="utf-8") as f:
    f.write(s)

print(f"\n完成：{orig_len} → {len(s)} 字符")