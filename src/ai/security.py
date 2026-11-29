"""安全加固

提供AI工具系统的安全功能，包括输入验证、权限控制、敏感信息保护等。
"""
# ARCHIVE-TAG: parasitic framework layer — 0 production references. DO NOT import from production code (src/app, src/core, src/tools, src/agents, src/research). Kept for archival only.

import hashlib
import logging
import os
import re
import secrets
import stat
import string
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

# 【C-12 修复 2026-09-07】SecretsManager 盐持久化文件（权限 0o600），重启后复用同一盐，
# 否则每次重启重新生成盐会导致已加密密钥无法解密。
_SECRETS_SALT_FILE = Path(__file__).resolve().parent.parent.parent / "config" / ".secrets_salt"
# 【C-13 修复 2026-09-07】导出/导入密钥的 PBKDF2 派生盐（固定 PEPPER），避免裸 sha256 弱派生。
_EXPORT_KEY_SALT = b"pl5-security-export-pepper-v1"

logger = logging.getLogger("PL5.src.ai.security")


class InputValidator:
    """输入验证器

    用于验证和清理用户输入，防止注入攻击。
    """

    @staticmethod
    def validate_string(value: str, max_length: int = 1000, allow_empty: bool = False) -> bool:
        """验证字符串

        Args:
            value: 字符串值
            max_length: 最大长度
            allow_empty: 是否允许空字符串

        Returns:
            是否有效
        """
        if not isinstance(value, str):
            return False

        if not allow_empty and not value:
            return False

        if len(value) > max_length:
            return False

        return True

    @staticmethod
    def validate_integer(
        value: int, min_value: int | None = None, max_value: int | None = None
    ) -> bool:
        """验证整数

        Args:
            value: 整数值
            min_value: 最小值
            max_value: 最大值

        Returns:
            是否有效
        """
        if not isinstance(value, int):
            return False

        if min_value is not None and value < min_value:
            return False

        if max_value is not None and value > max_value:
            return False

        return True

    @staticmethod
    def validate_float(
        value: float, min_value: float | None = None, max_value: float | None = None
    ) -> bool:
        """验证浮点数

        Args:
            value: 浮点数值
            min_value: 最小值
            max_value: 最大值

        Returns:
            是否有效
        """
        if not isinstance(value, (int, float)):
            return False

        if min_value is not None and value < min_value:
            return False

        if max_value is not None and value > max_value:
            return False

        return True

    @staticmethod
    def validate_boolean(value: bool) -> bool:
        """验证布尔值

        Args:
            value: 布尔值

        Returns:
            是否有效
        """
        return isinstance(value, bool)

    @staticmethod
    def validate_list(value: list, min_length: int = 0, max_length: int = 100) -> bool:
        """验证列表

        Args:
            value: 列表
            min_length: 最小长度
            max_length: 最大长度

        Returns:
            是否有效
        """
        if not isinstance(value, list):
            return False

        if len(value) < min_length:
            return False

        if len(value) > max_length:
            return False

        return True

    @staticmethod
    def validate_dict(value: dict, required_keys: list[str] | None = None) -> bool:
        """验证字典

        Args:
            value: 字典
            required_keys: 必需的键

        Returns:
            是否有效
        """
        if not isinstance(value, dict):
            return False

        if required_keys:
            for key in required_keys:
                if key not in value:
                    return False

        return True

    @staticmethod
    def sanitize_string(value: str) -> str:
        """清理字符串

        Args:
            value: 字符串

        Returns:
            清理后的字符串
        """
        if not isinstance(value, str):
            return str(value)

        # 【M-11】原实现为"黑名单逐字符删除"，存在两个问题：
        #   1) 不可穷举——%00、控制字符、全角符号、Unicode 变体均不在名单内，形同虚设；
        #   2) 静默篡改数据——"O'Brien" 被改成 "OBrien"，调用方拿到的不是原值。
        # 改为"编码化"：保留原始内容，把具备注入能力的字符转义为实体，
        # 下游渲染/拼接时即失去语法作用，且信息不丢失。
        import html as _html

        # 归一化换行/制表符为空格，剔除不可见控制字符
        value = value.replace("\r", " ").replace("\n", " ").replace("\t", " ")
        value = "".join(ch for ch in value if ch.isprintable())
        value = " ".join(value.split())

        return _html.escape(value, quote=True)

    @staticmethod
    def validate_email(value: str) -> bool:
        """验证邮箱格式

        Args:
            value: 邮箱地址

        Returns:
            是否有效
        """
        if not isinstance(value, str):
            return False

        email_pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
        return re.match(email_pattern, value) is not None

    @staticmethod
    def validate_url(value: str) -> bool:
        """验证URL格式

        Args:
            value: URL地址

        Returns:
            是否有效
        """
        if not isinstance(value, str):
            return False

        url_pattern = r"^https?://[^\s]+$"
        return re.match(url_pattern, value) is not None

    @staticmethod
    def validate_ip_address(value: str) -> bool:
        """验证IP地址格式

        Args:
            value: IP地址

        Returns:
            是否有效
        """
        if not isinstance(value, str):
            return False

        # IPv4 正则
        ipv4_pattern = r"^(\d{1,3}\.){3}\d{1,3}$"
        if re.match(ipv4_pattern, value):
            parts = value.split(".")
            return all(0 <= int(part) <= 255 for part in parts)

        # IPv6 正则（简化版）
        ipv6_pattern = r"^([0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}$"
        return re.match(ipv6_pattern, value) is not None

    @staticmethod
    def validate_password_strength(value: str) -> tuple[bool, str | None]:
        """验证密码强度

        Args:
            value: 密码

        Returns:
            (是否有效, 错误信息)
        """
        if not isinstance(value, str):
            return False, "Password must be a string"

        if len(value) < 12:
            return False, "Password must be at least 12 characters long"

        if not re.search(r"[A-Z]", value):
            return False, "Password must contain at least one uppercase letter"

        if not re.search(r"[a-z]", value):
            return False, "Password must contain at least one lowercase letter"

        if not re.search(r"[0-9]", value):
            return False, "Password must contain at least one digit"

        if not re.search(r'[!@#$%^&*(),.?":{}|<>]', value):
            return False, "Password must contain at least one special character"

        return True, None

    @staticmethod
    def validate_username(value: str) -> tuple[bool, str | None]:
        """验证用户名格式

        Args:
            value: 用户名

        Returns:
            (是否有效, 错误信息)
        """
        if not isinstance(value, str):
            return False, "Username must be a string"

        if len(value) < 3:
            return False, "Username must be at least 3 characters long"

        if len(value) > 32:
            return False, "Username must be at most 32 characters long"

        # 只允许字母、数字和下划线
        if not re.match(r"^[a-zA-Z0-9_]+$", value):
            return False, "Username can only contain letters, numbers, and underscores"

        return True, None

    @staticmethod
    def detect_sql_injection(value: str) -> bool:
        """检测SQL注入攻击

        Args:
            value: 输入字符串

        Returns:
            是否检测到SQL注入
        """
        if not isinstance(value, str):
            return False

        # 【M-08】删除裸分号 / 裸单引号 / 裸双引号三条过宽规则：
        # 它们对正常输入（"你好；世界"、"it's"、带引号的中文书名号）100% 误报，
        # 实际效果是"拒绝一切含标点的文本"，反而掩盖真正的注入特征。
        # 收紧为要求"SQL 语法上下文"：关键字 + 结构，或明显的注释截断 / 延时 / 系统表探测。
        sql_patterns = [
            r"\b(SELECT|INSERT|UPDATE|DELETE|DROP|TRUNCATE)\b\s+\b(FROM|INTO|TABLE|DATABASE|WHERE)\b",
            r"\bUNION\s+(ALL\s+)?SELECT\b",
            r"\b(OR|AND)\s+\d+\s*=\s*\d+",
            r"\b(OR|AND)\s+[\w\'\"(]+\s*=\s*[\w\'\"(]+",
            r";\s*(DROP|DELETE|UPDATE|INSERT|SELECT|TRUNCATE|ALTER|CREATE)\b",
            r"(--|#|/\*)\s*$",
            r"/\*.*?\*/",
            r"\b(SLEEP|BENCHMARK|PG_SLEEP)\s*\(",
            r"\bWAITFOR\s+DELAY\b",
            r"\b(EXEC|EXECUTE)\s+(XP_|SP_)\w+",
            r"\bXP_\w+\b",
            r"\bINFORMATION_SCHEMA\b",
        ]

        for pattern in sql_patterns:
            if re.search(pattern, value, re.IGNORECASE):
                return True

        return False

    @staticmethod
    def detect_xss(value: str) -> bool:
        """检测XSS攻击

        Args:
            value: 输入字符串

        Returns:
            是否检测到XSS攻击
        """
        if not isinstance(value, str):
            return False

        xss_patterns = [
            r"<script[^>]*>.*?</script>",
            r"javascript:",
            r"on\w+\s*=",
            r"<iframe[^>]*>",
            r"<img[^>]*onerror=",
            r"<svg[^>]*onload=",
            r"data:text/html",
            r"vbscript:",
            r"mshtml:",
        ]

        for pattern in xss_patterns:
            if re.search(pattern, value, re.IGNORECASE):
                return True

        return False

    @staticmethod
    def detect_command_injection(value: str) -> bool:
        """检测命令注入攻击

        Args:
            value: 输入字符串

        Returns:
            是否检测到命令注入
        """
        if not isinstance(value, str):
            return False

        # 【M-09】原规则把 "python" / "ls" / "cat" / "echo" / "sh" 等常见单词本身当成注入，
        # 任何提及这些词的技术描述都会被误杀；而把分号、反引号、命令替换符这类标点
        # 两侧都加上词边界断言（\b...\b）时，断言本身也永远匹配不上。
        # 收紧为"命令 + 控制符/执行上下文"组合：命令替换、解释器 -c、危险命令拼接、
        # 下载即执行、写系统目录、反弹 shell 监听。
        cmd_patterns = [
            r"[;&|]{1,2}\s*(rm|del|format|mkfs|dd|shutdown|reboot)\b",
            r"\$\([^)]+\)|\`[^\`]+\`",
            r"\b(bash|sh|zsh|powershell|cmd(\.exe)?|python|perl|ruby|php)\s+-c\b",
            r"\b(eval|exec|system|popen|subprocess)\s*\(",
            r"\b(wget|curl)\b[^\n]{0,80}\|\s*(bash|sh|python|perl)\b",
            r"(\>|\>\>)\s*/etc/\w+",
            r"/(bin|usr/bin|usr/local/bin|sbin)/(sh|bash|python|perl|nc|curl|wget)\b",
            r"\b(nc|netcat)\s+-[a-z]*l[a-z]*\s+\d+",
        ]

        for pattern in cmd_patterns:
            if re.search(pattern, value, re.IGNORECASE):
                return True

        return False

    @staticmethod
    def validate_json(value: str) -> tuple[bool, str | None]:
        """验证JSON格式

        Args:
            value: JSON字符串

        Returns:
            (是否有效, 错误信息)
        """
        if not isinstance(value, str):
            return False, "Input must be a string"

        try:
            import json

            json.loads(value)
            return True, None
        except json.JSONDecodeError as e:
            return False, f"Invalid JSON: {e!s}"

    @staticmethod
    def validate_numeric_range(
        value: float, min_value: float, max_value: float
    ) -> tuple[bool, str | None]:
        """验证数值范围

        Args:
            value: 数值
            min_value: 最小值
            max_value: 最大值

        Returns:
            (是否有效, 错误信息)
        """
        if not isinstance(value, (int, float)):
            return False, "Value must be a number"

        if value < min_value:
            return False, f"Value must be greater than or equal to {min_value}"

        if value > max_value:
            return False, f"Value must be less than or equal to {max_value}"

        return True, None

    @staticmethod
    def validate_and_sanitize(
        value: Any, expected_type: str, **kwargs
    ) -> tuple[Any, str | None]:
        """验证并清理输入

        Args:
            value: 输入值
            expected_type: 期望类型 (string, integer, float, boolean, list, dict, email, url, ip)
            **kwargs: 额外参数

        Returns:
            (清理后的值, 错误信息)
        """
        # 类型验证
        if expected_type == "string":
            if not isinstance(value, str):
                return None, "Expected string type"
            max_length = kwargs.get("max_length", 1000)
            if len(value) > max_length:
                return None, f"String exceeds maximum length of {max_length}"

            # 检测攻击
            if InputValidator.detect_sql_injection(value):
                return None, "Potential SQL injection detected"
            if InputValidator.detect_xss(value):
                return None, "Potential XSS attack detected"
            if InputValidator.detect_command_injection(value):
                return None, "Potential command injection detected"

            # 清理字符串
            return InputValidator.sanitize_string(value), None

        elif expected_type == "integer":
            if not isinstance(value, int):
                return None, "Expected integer type"
            min_value = kwargs.get("min_value")
            max_value = kwargs.get("max_value")
            if min_value is not None and value < min_value:
                return None, f"Value must be at least {min_value}"
            if max_value is not None and value > max_value:
                return None, f"Value must be at most {max_value}"
            return value, None

        elif expected_type == "float":
            if not isinstance(value, (int, float)):
                return None, "Expected float type"
            min_value = kwargs.get("min_value")
            max_value = kwargs.get("max_value")
            if min_value is not None and value < min_value:
                return None, f"Value must be at least {min_value}"
            if max_value is not None and value > max_value:
                return None, f"Value must be at most {max_value}"
            return float(value), None

        elif expected_type == "boolean":
            if not isinstance(value, bool):
                return None, "Expected boolean type"
            return value, None

        elif expected_type == "list":
            if not isinstance(value, list):
                return None, "Expected list type"
            max_length = kwargs.get("max_length", 100)
            if len(value) > max_length:
                return None, f"List exceeds maximum length of {max_length}"
            return value, None

        elif expected_type == "dict":
            if not isinstance(value, dict):
                return None, "Expected dict type"
            required_keys = kwargs.get("required_keys", [])
            for key in required_keys:
                if key not in value:
                    return None, f"Missing required key: {key}"
            return value, None

        elif expected_type == "email":
            if not InputValidator.validate_email(value):
                return None, "Invalid email format"
            return value.lower(), None

        elif expected_type == "url":
            if not InputValidator.validate_url(value):
                return None, "Invalid URL format"
            return value, None

        elif expected_type == "ip":
            if not InputValidator.validate_ip_address(value):
                return None, "Invalid IP address format"
            return value, None

        else:
            return None, f"Unknown type: {expected_type}"

    @staticmethod
    def validate_tool_parameters(
        parameters: dict[str, Any], tool_schema: dict[str, Any]
    ) -> tuple[bool, str | None]:
        """验证工具参数

        Args:
            parameters: 工具参数
            tool_schema: 工具参数 schema

        Returns:
            (是否有效, 错误信息)
        """
        if not isinstance(parameters, dict):
            return False, "Parameters must be a dictionary"

        # 检查必需参数
        required = tool_schema.get("required", [])
        for param_name in required:
            if param_name not in parameters:
                return False, f"Missing required parameter: {param_name}"

        # 检查参数类型
        properties = tool_schema.get("properties", {})
        for param_name, param_value in parameters.items():
            if param_name in properties:
                param_schema = properties[param_name]
                param_type = param_schema.get("type")

                if param_type == "string" and not isinstance(param_value, str):
                    return False, f"Parameter {param_name} must be a string"
                elif param_type == "integer" and not isinstance(param_value, int):
                    return False, f"Parameter {param_name} must be an integer"
                elif param_type == "number" and not isinstance(param_value, (int, float)):
                    return False, f"Parameter {param_name} must be a number"
                elif param_type == "boolean" and not isinstance(param_value, bool):
                    return False, f"Parameter {param_name} must be a boolean"
                elif param_type == "array" and not isinstance(param_value, list):
                    return False, f"Parameter {param_name} must be a list"
                elif param_type == "object" and not isinstance(param_value, dict):
                    return False, f"Parameter {param_name} must be a dictionary"

        return True, None


class PermissionManager:
    """权限管理器

    用于管理工具系统的权限。
    """

    def __init__(self):
        """初始化权限管理器"""
        self.permissions = {
            "admin": ["*"],  # 管理员拥有所有权限
            "user": ["calculator", "search"],  # 普通用户只能使用无文件副作用的基础工具
            "guest": ["calculator"],  # 访客只能使用计算器
        }
        # 资源权限映射
        self.resource_permissions = {
            "workflow": {
                "admin": ["create", "run", "list", "resume", "delete"],
                "user": ["create", "run", "list"],
                "guest": [],
            },
            "template": {
                "admin": ["save", "load", "list", "delete"],
                "user": ["load", "list"],
                "guest": [],
            },
            "memory": {
                "admin": ["create", "add", "get"],
                "user": ["create", "add", "get"],
                "guest": [],
            },
        }

    def has_permission(self, role: str, tool_name: str) -> bool:
        """检查用户是否有使用工具的权限

        Args:
            role: 用户角色
            tool_name: 工具名称

        Returns:
            是否有权限
        """
        if role not in self.permissions:
            return False

        # 检查是否有通配符权限
        if "*" in self.permissions[role]:
            return True

        return tool_name in self.permissions[role]

    def has_resource_permission(self, role: str, resource: str, action: str) -> bool:
        """检查用户是否有操作资源的权限

        Args:
            role: 用户角色
            resource: 资源类型
            action: 操作类型

        Returns:
            是否有权限
        """
        if role not in self.permissions:
            return False

        # 检查是否有通配符权限
        if "*" in self.permissions[role]:
            return True

        # 检查资源权限
        if resource in self.resource_permissions:
            resource_actions = self.resource_permissions[resource].get(role, [])
            return action in resource_actions

        return False

    def add_permission(self, role: str, tool_name: str) -> None:
        """添加权限

        Args:
            role: 用户角色
            tool_name: 工具名称
        """
        if role not in self.permissions:
            self.permissions[role] = []

        if tool_name not in self.permissions[role]:
            self.permissions[role].append(tool_name)

    def add_resource_permission(self, role: str, resource: str, action: str) -> None:
        """添加资源权限

        Args:
            role: 用户角色
            resource: 资源类型
            action: 操作类型
        """
        if resource not in self.resource_permissions:
            self.resource_permissions[resource] = {}

        if role not in self.resource_permissions[resource]:
            self.resource_permissions[resource][role] = []

        if action not in self.resource_permissions[resource][role]:
            self.resource_permissions[resource][role].append(action)

    def remove_permission(self, role: str, tool_name: str) -> None:
        """移除权限

        Args:
            role: 用户角色
            tool_name: 工具名称
        """
        if role in self.permissions and tool_name in self.permissions[role]:
            self.permissions[role].remove(tool_name)

    def remove_resource_permission(self, role: str, resource: str, action: str) -> None:
        """移除资源权限

        Args:
            role: 用户角色
            resource: 资源类型
            action: 操作类型
        """
        if (
            resource in self.resource_permissions
            and role in self.resource_permissions[resource]
            and action in self.resource_permissions[resource][role]
        ):
            self.resource_permissions[resource][role].remove(action)

    def list_permissions(self, role: str) -> list[str]:
        """列出角色的所有权限

        Args:
            role: 用户角色

        Returns:
            权限列表
        """
        if role not in self.permissions:
            return []

        return self.permissions[role]

    def list_resource_permissions(self, role: str) -> dict[str, list[str]]:
        """列出角色的所有资源权限

        Args:
            role: 用户角色

        Returns:
            资源权限映射
        """
        if role not in self.permissions:
            return {}

        # 检查是否有通配符权限
        if "*" in self.permissions[role]:
            return {resource: ["*"] for resource in self.resource_permissions}

        resource_perms = {}
        for resource, actions in self.resource_permissions.items():
            if role in actions:
                resource_perms[resource] = actions[role]

        return resource_perms


class SecretsManager:
    """密钥管理器

    用于管理敏感信息，如API密钥等。
    """

    def __init__(self):
        """初始化密钥管理器"""
        self.secrets = {}
        # 【C-12 修复 2026-09-07】盐持久化：首次生成并落盘(0o600)，后续从文件加载，
        # 保证重启后密钥可解密（旧实现每次重启重新生成盐 => 旧密钥永久失效）。
        self._salt = self._load_or_create_salt()
        self._encryption_key = self._generate_encryption_key()

    def _load_or_create_salt(self) -> str:
        """加载已持久化的盐；不存在则生成并持久化（仅属主可读写）。"""
        try:
            if _SECRETS_SALT_FILE.exists():
                stored = _SECRETS_SALT_FILE.read_text(encoding="utf-8").strip()
                if stored:
                    return stored
        except OSError:
            pass
        salt = self._generate_salt()
        try:
            _SECRETS_SALT_FILE.parent.mkdir(parents=True, exist_ok=True)
            _SECRETS_SALT_FILE.write_text(salt, encoding="utf-8")
            try:
                os.chmod(_SECRETS_SALT_FILE, stat.S_IRUSR | stat.S_IWUSR)  # 0o600
            except OSError:
                pass
        except OSError:
            pass
        return salt

    def _derive_export_key(self, password: str) -> bytes:
        """【C-13 修复 2026-09-07】PBKDF2-HMAC-SHA256(100000 迭代) 派生导出密钥，
        取代原 sha256(password) 弱派生（无盐/无迭代，易被暴力破解）。"""
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), _EXPORT_KEY_SALT, 100000)

    def _generate_salt(self) -> str:
        """生成盐值

        Returns:
            盐值
        """
        return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32))

    def _generate_encryption_key(self) -> bytes:
        """生成加密密钥

        Returns:
            加密密钥
        """
        return hashlib.sha256(self._salt.encode()).digest()

    def _hash_key(self, key: str) -> str:
        """哈希密钥

        Args:
            key: 密钥

        Returns:
            哈希值
        """
        combined = key + self._salt
        return hashlib.sha256(combined.encode()).hexdigest()

    def _encrypt(self, value: str) -> str:
        """加密值

        Args:
            value: 原始值

        Returns:
            加密后的值
        """
        import base64

        from cryptography.fernet import Fernet

        # 使用密钥派生函数生成Fernet密钥
        fernet_key = base64.urlsafe_b64encode(self._encryption_key)
        fernet = Fernet(fernet_key)

        # 加密数据
        encrypted = fernet.encrypt(value.encode())
        return base64.b64encode(encrypted).decode()

    def _decrypt(self, encrypted_value: str) -> str:
        """解密值

        Args:
            encrypted_value: 加密后的值

        Returns:
            原始值
        """
        import base64

        from cryptography.fernet import Fernet

        try:
            # 使用密钥派生函数生成Fernet密钥
            fernet_key = base64.urlsafe_b64encode(self._encryption_key)
            fernet = Fernet(fernet_key)

            # 解密数据
            encrypted = base64.b64decode(encrypted_value.encode())
            decrypted = fernet.decrypt(encrypted)
            return decrypted.decode()
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[security._decrypt] 解密失败: {_e}")
            return ""

    def set_secret(self, name: str, value: str) -> None:
        """设置密钥

        Args:
            name: 密钥名称
            value: 密钥值
        """
        hashed_name = self._hash_key(name)
        encrypted_value = self._encrypt(value)
        self.secrets[hashed_name] = encrypted_value

    def get_secret(self, name: str) -> str | None:
        """获取密钥

        Args:
            name: 密钥名称

        Returns:
            密钥值，如果不存在返回None
        """
        hashed_name = self._hash_key(name)
        encrypted_value = self.secrets.get(hashed_name)
        if encrypted_value:
            return self._decrypt(encrypted_value)
        return None

    def delete_secret(self, name: str) -> bool:
        """删除密钥

        Args:
            name: 密钥名称

        Returns:
            是否删除成功
        """
        hashed_name = self._hash_key(name)
        if hashed_name in self.secrets:
            del self.secrets[hashed_name]
            return True
        return False

    def clear_secrets(self) -> None:
        """清空所有密钥"""
        self.secrets.clear()

    def mask_secret(self, value: str, show_chars: int = 4) -> str:
        """掩码密钥

        Args:
            value: 密钥值
            show_chars: 显示的字符数

        Returns:
            掩码后的字符串
        """
        if not value:
            return ""

        if len(value) <= show_chars:
            return "*" * len(value)

        return value[:show_chars] + "*" * (len(value) - show_chars)

    def export_secrets(self, password: str) -> str:
        """导出密钥（加密格式）

        Args:
            password: 导出密码

        Returns:
            加密后的密钥数据
        """
        import base64
        import json

        from cryptography.fernet import Fernet

        # 使用密码生成导出密钥
        export_key = self._derive_export_key(password)
        fernet_key = base64.urlsafe_b64encode(export_key)
        fernet = Fernet(fernet_key)

        # 序列化密钥数据
        secrets_data = json.dumps(self.secrets)
        encrypted_data = fernet.encrypt(secrets_data.encode())

        return base64.b64encode(encrypted_data).decode()

    def import_secrets(self, encrypted_data: str, password: str) -> bool:
        """导入密钥

        Args:
            encrypted_data: 加密的密钥数据
            password: 导入密码

        Returns:
            是否导入成功
        """
        import base64
        import json

        from cryptography.fernet import Fernet

        try:
            # 使用密码生成导出密钥
            export_key = self._derive_export_key(password)
            fernet_key = base64.urlsafe_b64encode(export_key)
            fernet = Fernet(fernet_key)

            # 解密数据
            encrypted = base64.b64decode(encrypted_data.encode())
            decrypted_data = fernet.decrypt(encrypted)
            secrets_data = json.loads(decrypted_data.decode())

            # 更新密钥
            self.secrets.update(secrets_data)
            return True
        except Exception as e:  # 边界统一捕获全部异常（兜底）
            logger.warning("[security.py:L991 import_secrets] 密钥导入解密失败(按 False 处理): %r", e)
            return False


def extract_client_ip(request: Any) -> str:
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


class SecurityAuditor:
    """安全审计器

    用于记录安全相关的事件。
    """

    # 事件类型常量
    EVENT_LOGIN = "login"
    EVENT_LOGIN_FAILED = "login_failed"
    EVENT_LOGOUT = "logout"
    EVENT_PERMISSION_CHANGE = "permission_change"
    EVENT_TOOL_EXECUTION = "tool_execution"
    EVENT_TOOL_EXECUTION_FAILED = "tool_execution_failed"
    EVENT_ERROR = "error"
    EVENT_SENSITIVE_OPERATION = "sensitive_operation"
    EVENT_DATA_ACCESS = "data_access"
    EVENT_SESSION_CREATE = "session_create"
    EVENT_SESSION_INVALIDATE = "session_invalidate"
    EVENT_CONFIG_CHANGE = "config_change"
    EVENT_MODEL_ACCESS = "model_access"
    EVENT_BACKUP_RESTORE = "backup_restore"

    def __init__(self, log_file: str | None = None, max_logs: int = 100000):
        """初始化安全审计器

        Args:
            log_file: 日志文件路径
            max_logs: 最大日志条数（超过后自动清理旧日志）
        """
        self.audit_logs = []
        self.log_file = log_file
        self.max_logs = max_logs
        # 加载历史日志
        if log_file and os.path.exists(log_file):
            self._load_logs()

    def _load_logs(self) -> None:
        """加载历史日志"""
        try:
            import json

            with open(self.log_file, "r", encoding="utf-8") as f:
                self.audit_logs = json.load(f)
            # 确保不超过最大日志数
            if len(self.audit_logs) > self.max_logs:
                self.audit_logs = self.audit_logs[-self.max_logs :]
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"Failed to load audit logs: {e}")

    def _save_logs(self) -> None:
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"Failed to save audit logs: {e}")

    def _clean_old_logs(self, days_to_keep: int = 90) -> None:
        """清理指定天数之前的日志

        Args:
            days_to_keep: 保留的天数
        """
        import time

        cutoff_time = time.time() - (days_to_keep * 24 * 3600)
        original_count = len(self.audit_logs)
        self.audit_logs = [log for log in self.audit_logs if log["timestamp"] >= cutoff_time]
        removed_count = original_count - len(self.audit_logs)
        if removed_count > 0:
            logger.info(f"Cleaned {removed_count} old audit logs")

    def _create_log_entry(
        self,
        event_type: str,
        user: str,
        action: str,
        details: dict[str, Any],
        request: Any = None,
    ) -> dict[str, Any]:
        """创建日志条目

        Args:
            event_type: 事件类型
            user: 用户
            action: 操作
            details: 详细信息

        Returns:
            日志条目
        """
        import socket
        import time

        return {
            "timestamp": time.time(),
            "event_type": event_type,
            "user": user,
            "action": action,
            "details": details,
            "ip_address": self._get_client_ip(request),
            "process_id": os.getpid(),
            "hostname": socket.gethostname(),
        }

    def _get_client_ip(self, request: Any = None) -> str:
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

    def log_event(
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
        log_entry = self._create_log_entry(event_type, user, action, details, request)

        # 添加到日志列表
        self.audit_logs.append(log_entry)

        # 记录到应用日志
        logger.info(
            f"Security event: {event_type} - {action} by {user} from {log_entry['ip_address']}"
        )

        # 检查日志数量并清理旧日志
        if len(self.audit_logs) > self.max_logs:
            self._clean_old_logs()

        # 保存日志到文件
        self._save_logs()

    def log_login(
        self, user: str, success: bool, ip_address: str | None = None, reason: str | None = None  # 需人工确认（隐式 Optional）
    ) -> None:
        """记录登录事件

        Args:
            user: 用户
            success: 是否成功
            ip_address: IP地址
            reason: 失败原因（如果失败）
        """
        event_type = self.EVENT_LOGIN if success else self.EVENT_LOGIN_FAILED
        details = {"success": success, "ip_address": ip_address or self._get_client_ip()}
        if reason:
            details["reason"] = reason

        self.log_event(event_type, user, "login", details)

    def log_logout(self, user: str) -> None:
        """记录登出事件

        Args:
            user: 用户
        """
        self.log_event(self.EVENT_LOGOUT, user, "logout", {})

    def log_permission_change(
        self, user: str, role: str, action: str, details: dict[str, Any]
    ) -> None:
        """记录权限变更事件

        Args:
            user: 用户
            role: 角色
            action: 操作 (add, remove, update)
            details: 详细信息
        """
        log_details = {"role": role, "action": action}
        log_details.update(details)
        self.log_event(self.EVENT_PERMISSION_CHANGE, user, f"permission_{action}", log_details)

    def log_tool_execution(
        self,
        user: str,
        tool_name: str,
        success: bool,
        parameters: dict[str, Any] | None = None,  # 需人工确认（隐式 Optional）
        error: str | None = None,  # 需人工确认（隐式 Optional）
    ) -> None:
        """记录工具执行事件

        Args:
            user: 用户
            tool_name: 工具名称
            success: 是否成功
            parameters: 参数
            error: 错误信息
        """
        event_type = self.EVENT_TOOL_EXECUTION if success else self.EVENT_TOOL_EXECUTION_FAILED
        details = {"tool_name": tool_name, "success": success}
        if parameters:
            # 脱敏处理敏感参数
            sanitized_params = {}
            for key, value in parameters.items():
                if key.lower() in ["password", "secret", "token", "api_key"]:
                    sanitized_params[key] = "***"
                else:
                    sanitized_params[key] = value
            details["parameters"] = sanitized_params
        if error:
            details["error"] = error

        action = f"execute_tool_{tool_name}"
        self.log_event(event_type, user, action, details)

    def log_error(self, user: str, error_type: str, message: str, stack_trace: str | None = None) -> None:  # 需人工确认（隐式 Optional）
        """记录错误事件

        Args:
            user: 用户
            error_type: 错误类型
            message: 错误消息
            stack_trace: 堆栈跟踪
        """
        details = {"error_type": error_type, "message": message}
        if stack_trace:
            details["stack_trace"] = stack_trace

        self.log_event(self.EVENT_ERROR, user, "error", details)

    def log_sensitive_operation(
        self,
        user: str,
        operation: str,
        resource: str,
        success: bool,
        details: dict[str, Any] | None = None,  # 需人工确认（隐式 Optional）
    ) -> None:
        """记录敏感操作事件

        Args:
            user: 用户
            operation: 操作类型
            resource: 资源
            success: 是否成功
            details: 详细信息
        """
        log_details = {"operation": operation, "resource": resource, "success": success}
        if details:
            log_details.update(details)

        self.log_event(self.EVENT_SENSITIVE_OPERATION, user, operation, log_details)

    def log_data_access(
        self, user: str, data_type: str, action: str, success: bool, details: dict[str, Any] | None = None  # 需人工确认（隐式 Optional）
    ) -> None:
        """记录数据访问事件

        Args:
            user: 用户
            data_type: 数据类型
            action: 操作 (read, write, delete)
            success: 是否成功
            details: 详细信息
        """
        log_details = {"data_type": data_type, "action": action, "success": success}
        if details:
            log_details.update(details)

        self.log_event(self.EVENT_DATA_ACCESS, user, f"data_{action}", log_details)

    def log_config_change(self, user: str, config_key: str, old_value: Any, new_value: Any) -> None:
        """记录配置变更事件

        Args:
            user: 用户
            config_key: 配置键
            old_value: 旧值
            new_value: 新值
        """
        # 脱敏处理敏感配置
        if config_key.lower() in ["password", "secret", "token", "api_key"]:
            old_value = "***"
            new_value = "***"

        details = {"config_key": config_key, "old_value": old_value, "new_value": new_value}

        self.log_event(self.EVENT_CONFIG_CHANGE, user, "config_change", details)

    def log_model_access(
        self, user: str, model_name: str, action: str, success: bool, details: dict[str, Any] | None = None  # 需人工确认（隐式 Optional）
    ) -> None:
        """记录模型访问事件

        Args:
            user: 用户
            model_name: 模型名称
            action: 操作 (load, save, train, predict)
            success: 是否成功
            details: 详细信息
        """
        log_details = {"model_name": model_name, "action": action, "success": success}
        if details:
            log_details.update(details)

        self.log_event(self.EVENT_MODEL_ACCESS, user, f"model_{action}", log_details)

    def get_logs(
        self,
        event_type: str | None = None,
        user: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """获取审计日志

        Args:
            event_type: 事件类型，None表示所有类型
            user: 用户，None表示所有用户
            start_time: 开始时间戳
            end_time: 结束时间戳
            limit: 限制数量

        Returns:
            审计日志列表
        """
        logs = self.audit_logs

        # 过滤日志
        if event_type:
            logs = [log for log in logs if log["event_type"] == event_type]

        if user:
            logs = [log for log in logs if log["user"] == user]

        if start_time:
            logs = [log for log in logs if log["timestamp"] >= start_time]

        if end_time:
            logs = [log for log in logs if log["timestamp"] <= end_time]

        return logs[-limit:]

    def get_event_statistics(self, days: int = 7) -> dict[str, Any]:
        """获取事件统计信息

        Args:
            days: 统计天数

        Returns:
            事件统计信息
        """
        import collections
        import time

        start_time = time.time() - (days * 24 * 3600)
        recent_logs = [log for log in self.audit_logs if log["timestamp"] >= start_time]

        # 统计事件类型
        event_counts = collections.Counter([log["event_type"] for log in recent_logs])

        # 统计用户活动
        user_counts = collections.Counter([log["user"] for log in recent_logs])

        # 统计操作
        action_counts = collections.Counter([log["action"] for log in recent_logs])

        return {
            "total_events": len(recent_logs),
            "event_counts": dict(event_counts),
            "user_counts": dict(user_counts),
            "action_counts": dict(action_counts),
            "time_range": {"start": start_time, "end": time.time()},
        }

    def detect_anomalies(self, threshold: int = 100) -> list[dict[str, Any]]:
        """检测异常活动

        Args:
            threshold: 异常阈值

        Returns:
            异常事件列表
        """
        import collections
        import time

        # 检查最近1小时的事件
        start_time = time.time() - 3600
        recent_logs = [log for log in self.audit_logs if log["timestamp"] >= start_time]

        # 按IP地址统计事件数
        ip_counts = collections.Counter([log.get("ip_address", "unknown") for log in recent_logs])

        # 按用户统计事件数
        user_counts = collections.Counter([log["user"] for log in recent_logs])

        # 检测异常
        anomalies = []

        # IP地址异常
        for ip, count in ip_counts.items():
            if count > threshold:
                anomalies.append(
                    {
                        "type": "ip_anomaly",
                        "ip": ip,
                        "count": count,
                        "message": f"IP {ip} generated {count} events in the last hour",
                    }
                )

        # 用户活动异常
        for user, count in user_counts.items():
            if count > threshold:
                anomalies.append(
                    {
                        "type": "user_anomaly",
                        "user": user,
                        "count": count,
                        "message": f"User {user} generated {count} events in the last hour",
                    }
                )

        return anomalies

    def clear_logs(self) -> None:
        """清空审计日志"""
        self.audit_logs.clear()
        self._save_logs()


class AntiDosProtection:
    """防DoS保护

    用于防止DoS攻击。
    """

    def __init__(self, max_requests: int = 100, window: int = 60):
        """初始化防DoS保护

        Args:
            max_requests: 时间窗口内的最大请求数
            window: 时间窗口（秒）
        """
        self.max_requests = max_requests
        self.window = window
        self.requests = {}
        # 【M-10】原实现只在"同一个 ip 再次来访"时才清理它自己的记录：
        # 只来一次的 IP 条目永远留在字典里 → 无界增长，本身就是可被利用的 DoS 面。
        # 新增：全局定期清扫 + 追踪 IP 数量上限。
        self._last_sweep = time.time()
        self._max_tracked_ips = 10000

    def check_request(self, ip: str) -> bool:
        """检查请求是否允许

        Args:
            ip: 请求IP

        Returns:
            是否允许请求
        """
        now = time.time()
        self._sweep_if_needed(now)

        # 清理过期的请求记录
        if ip in self.requests:
            self.requests[ip] = [t for t in self.requests[ip] if now - t < self.window]

        # 检查请求数
        if ip not in self.requests:
            self.requests[ip] = []

        if len(self.requests[ip]) >= self.max_requests:
            return False

        # 记录请求
        self.requests[ip].append(now)
        return True

    def _sweep_if_needed(self, now: float) -> None:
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

    def get_request_count(self, ip: str) -> int:
        """获取IP的请求数

        Args:
            ip: 请求IP

        Returns:
            请求数
        """
        import time

        now = time.time()

        if ip in self.requests:
            self.requests[ip] = [t for t in self.requests[ip] if now - t < self.window]
            return len(self.requests[ip])

        return 0


# 【M-07】文件系统扫描边界常量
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


class VulnerabilityScanner:
    """漏洞扫描器

    用于扫描系统中的安全漏洞。
    """

    def __init__(self):
        """初始化漏洞扫描器"""
        self.vulnerabilities = []

    def scan_input_validation(self, input_data: Any) -> list[dict[str, Any]]:
        """扫描输入验证漏洞

        Args:
            input_data: 输入数据

        Returns:
            漏洞列表
        """
        vulnerabilities = []

        # 检查字符串长度
        if isinstance(input_data, str) and len(input_data) > 1000:
            vulnerabilities.append(
                {
                    "type": "input_validation",
                    "severity": "medium",
                    "message": "Input string too long",
                    "details": {"length": len(input_data), "limit": 1000},
                }
            )

        # 检查SQL注入
        if isinstance(input_data, str) and any(
            pattern in input_data.lower()
            for pattern in ["union select", "drop table", "insert into"]
        ):
            vulnerabilities.append(
                {
                    "type": "sql_injection",
                    "severity": "high",
                    "message": "Potential SQL injection",
                    "details": {"input": input_data[:100]},
                }
            )

        # 检查XSS
        if isinstance(input_data, str) and any(
            pattern in input_data.lower() for pattern in ["<script>", "javascript:", "onerror="]
        ):
            vulnerabilities.append(
                {
                    "type": "xss",
                    "severity": "high",
                    "message": "Potential XSS attack",
                    "details": {"input": input_data[:100]},
                }
            )

        self.vulnerabilities.extend(vulnerabilities)
        return vulnerabilities

    def scan_config(self, config: dict[str, Any]) -> list[dict[str, Any]]:
        """扫描配置漏洞

        Args:
            config: 配置数据

        Returns:
            漏洞列表
        """
        vulnerabilities = []

        # 检查调试模式
        if config.get("debug", False):
            vulnerabilities.append(
                {
                    "type": "config",
                    "severity": "medium",
                    "message": "Debug mode is enabled",
                    "details": {"setting": "debug", "value": True},
                }
            )

        # 检查密钥配置
        if "secret" in config and len(config["secret"]) < 8:
            vulnerabilities.append(
                {
                    "type": "config",
                    "severity": "high",
                    "message": "Weak secret key",
                    "details": {"setting": "secret", "length": len(config["secret"])},
                }
            )

        self.vulnerabilities.extend(vulnerabilities)
        return vulnerabilities

    def scan_filesystem(self, directory: str = ".") -> list[dict[str, Any]]:
        """扫描文件系统漏洞

        Args:
            directory: 扫描目录

        Returns:
            漏洞列表
        """
        vulnerabilities = []

        # 检查敏感文件
        sensitive_files = [".env", "config.py", "secrets.json"]
        for file in sensitive_files:
            if os.path.exists(os.path.join(directory, file)):
                vulnerabilities.append(
                    {
                        "type": "filesystem",
                        "severity": "medium",
                        "message": f"Sensitive file found: {file}",
                        "details": {"file": file, "path": os.path.join(directory, file)},
                    }
                )

        self.vulnerabilities.extend(vulnerabilities)
        return vulnerabilities

    def run_full_scan(
        self,
        input_data: Any | None = None,
        config: dict[str, Any] | None = None,
        directory: str = ".",
    ) -> list[dict[str, Any]]:
        """运行完整扫描

        Args:
            input_data: 输入数据
            config: 配置数据
            directory: 扫描目录

        Returns:
            漏洞列表
        """
        all_vulnerabilities = []

        if input_data is not None:
            all_vulnerabilities.extend(self.scan_input_validation(input_data))

        if config is not None:
            all_vulnerabilities.extend(self.scan_config(config))

        all_vulnerabilities.extend(self.scan_filesystem(directory))

        return all_vulnerabilities

    def generate_report(self) -> dict[str, Any]:
        """生成扫描报告

        Returns:
            扫描报告
        """
        import time

        # 按严重程度分组
        severity_counts = {"high": 0, "medium": 0, "low": 0}
        for vuln in self.vulnerabilities:
            severity = vuln.get("severity", "low")
            if severity in severity_counts:
                severity_counts[severity] += 1

        report = {
            "scan_time": time.time(),
            "total_vulnerabilities": len(self.vulnerabilities),
            "severity_counts": severity_counts,
            "vulnerabilities": self.vulnerabilities,
        }

        return report

    def get_vulnerabilities(self, severity: str | None = None) -> list[dict[str, Any]]:
        """获取漏洞列表

        Args:
            severity: 严重程度过滤

        Returns:
            漏洞列表
        """
        if severity:
            return [vuln for vuln in self.vulnerabilities if vuln.get("severity") == severity]
        return self.vulnerabilities

    def clear_vulnerabilities(self) -> None:
        """清空漏洞列表"""
        self.vulnerabilities.clear()


# 全局安全组件实例
_global_validator = InputValidator()
_global_permission_manager = PermissionManager()
_global_secrets_manager = SecretsManager()
_global_auditor = SecurityAuditor(log_file="./security_audit.log")
_global_anti_dos = AntiDosProtection()
_global_scanner = VulnerabilityScanner()


def get_scanner() -> VulnerabilityScanner:
    """获取全局漏洞扫描器

    Returns:
        漏洞扫描器实例
    """
    return _global_scanner


def get_validator() -> InputValidator:
    """获取全局输入验证器

    Returns:
        输入验证器实例
    """
    return _global_validator


def get_permission_manager() -> PermissionManager:
    """获取全局权限管理器

    Returns:
        权限管理器实例
    """
    return _global_permission_manager


def get_secrets_manager() -> SecretsManager:
    """获取全局密钥管理器

    Returns:
        密钥管理器实例
    """
    return _global_secrets_manager


def get_auditor() -> SecurityAuditor:
    """获取全局安全审计器

    Returns:
        安全审计器实例
    """
    return _global_auditor


def get_anti_dos() -> AntiDosProtection:
    """获取全局防DoS保护

    Returns:
        防DoS保护实例
    """
    return _global_anti_dos


# 安全装饰器
def secure_tool(func: Callable) -> Callable:
    """安全工具装饰器

    为工具添加安全检查。
    """

    def wrapper(*args, **kwargs):
        # 记录工具执行
        get_auditor().log_event(
            "tool_execution",
            "system",
            f"Executing tool: {func.__name__}",
            {"args": args, "kwargs": kwargs},
        )

        try:
            # 执行工具
            result = func(*args, **kwargs)

            # 记录成功
            get_auditor().log_event(
                "tool_execution",
                "system",
                f"Tool execution success: {func.__name__}",
                {"success": True},
            )

            return result
        except Exception as e:
            # 记录错误
            get_auditor().log_event(
                "error", "system", f"Tool execution error: {func.__name__}", {"error": str(e)}
            )
            raise

    return wrapper




class SecurityConfig:
    """安全配置

    安全相关的配置。
    """

    # 输入验证配置
    MAX_STRING_LENGTH = 500
    MAX_LIST_LENGTH = 50
    MAX_DICT_DEPTH = 5

    # 防DoS配置
    MAX_REQUESTS_PER_MINUTE = 60
    MAX_REQUESTS_PER_HOUR = 500

    # 密码策略
    PASSWORD_MIN_LENGTH = 12
    PASSWORD_REQUIRE_UPPERCASE = True
    PASSWORD_REQUIRE_LOWERCASE = True
    PASSWORD_REQUIRE_DIGIT = True
    PASSWORD_REQUIRE_SPECIAL = True
    PASSWORD_EXPIRATION_DAYS = 60
    PASSWORD_HISTORY_SIZE = 10

    # 会话配置
    SESSION_TIMEOUT = 1800  # 30分钟
    SESSION_MAX_INACTIVE_INTERVAL = 900  # 15分钟

    # 令牌配置
    TOKEN_EXPIRATION = 1800  # 30分钟
    REFRESH_TOKEN_EXPIRATION = 43200  # 12小时

    # 安全策略
    ENABLE_CORS = True
    ENABLE_RATE_LIMITING = True
    ENABLE_XSS_PROTECTION = True
    ENABLE_CSRF_PROTECTION = True
    ENABLE_CONTENT_SECURITY_POLICY = True
    ENABLE_HTTPS_REDIRECT = True
    ENABLE_HSTS = True

    # 日志配置
    LOG_SECURITY_EVENTS = True
    LOG_AUDIT_EVENTS = True
    LOG_ERRORS = True
    LOG_ACCESS = True

    # 数据保护
    ENCRYPT_SENSITIVE_DATA = True
    DATA_RETENTION_DAYS = 30
    ENABLE_DATA_ENCRYPTION = True

    @staticmethod
    def validate_password(password: str) -> tuple[bool, str | None]:
        """验证密码强度

        Args:
            password: 密码

        Returns:
            (是否有效, 错误信息)
        """
        if len(password) < SecurityConfig.PASSWORD_MIN_LENGTH:
            return (
                False,
                f"Password must be at least {SecurityConfig.PASSWORD_MIN_LENGTH} characters long",
            )

        if SecurityConfig.PASSWORD_REQUIRE_UPPERCASE and not re.search(r"[A-Z]", password):
            return False, "Password must contain at least one uppercase letter"

        if SecurityConfig.PASSWORD_REQUIRE_LOWERCASE and not re.search(r"[a-z]", password):
            return False, "Password must contain at least one lowercase letter"

        if SecurityConfig.PASSWORD_REQUIRE_DIGIT and not re.search(r"[0-9]", password):
            return False, "Password must contain at least one digit"

        if SecurityConfig.PASSWORD_REQUIRE_SPECIAL and not re.search(
            r'[!@#$%^&*(),.?":{}|<>]', password
        ):
            return False, "Password must contain at least one special character"

        return True, None

    @classmethod
    def load_from_file(cls, config_file: str) -> "SecurityConfig":
        """从文件加载安全配置

        Args:
            config_file: 配置文件路径

        Returns:
            安全配置实例
        """
        import json

        try:
            with open(config_file, "r", encoding="utf-8") as f:
                config_data = json.load(f)

            # 更新配置
            for key, value in config_data.items():
                if hasattr(cls, key):
                    setattr(cls, key, value)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[security.py:L2108] 静默异常已留痕: {e!r}")
        return cls

    @classmethod
    def save_to_file(cls, config_file: str) -> bool:
        """保存安全配置到文件

        Args:
            config_file: 配置文件路径

        Returns:
            是否保存成功
        """
        import json

        try:
            config_data = {
                "MAX_STRING_LENGTH": cls.MAX_STRING_LENGTH,
                "MAX_LIST_LENGTH": cls.MAX_LIST_LENGTH,
                "MAX_DICT_DEPTH": cls.MAX_DICT_DEPTH,
                "MAX_REQUESTS_PER_MINUTE": cls.MAX_REQUESTS_PER_MINUTE,
                "MAX_REQUESTS_PER_HOUR": cls.MAX_REQUESTS_PER_HOUR,
                "PASSWORD_MIN_LENGTH": cls.PASSWORD_MIN_LENGTH,
                "PASSWORD_REQUIRE_UPPERCASE": cls.PASSWORD_REQUIRE_UPPERCASE,
                "PASSWORD_REQUIRE_LOWERCASE": cls.PASSWORD_REQUIRE_LOWERCASE,
                "PASSWORD_REQUIRE_DIGIT": cls.PASSWORD_REQUIRE_DIGIT,
                "PASSWORD_REQUIRE_SPECIAL": cls.PASSWORD_REQUIRE_SPECIAL,
                "PASSWORD_EXPIRATION_DAYS": cls.PASSWORD_EXPIRATION_DAYS,
                "PASSWORD_HISTORY_SIZE": cls.PASSWORD_HISTORY_SIZE,
                "SESSION_TIMEOUT": cls.SESSION_TIMEOUT,
                "SESSION_MAX_INACTIVE_INTERVAL": cls.SESSION_MAX_INACTIVE_INTERVAL,
                "TOKEN_EXPIRATION": cls.TOKEN_EXPIRATION,
                "REFRESH_TOKEN_EXPIRATION": cls.REFRESH_TOKEN_EXPIRATION,
                "ENABLE_CORS": cls.ENABLE_CORS,
                "ENABLE_RATE_LIMITING": cls.ENABLE_RATE_LIMITING,
                "ENABLE_XSS_PROTECTION": cls.ENABLE_XSS_PROTECTION,
                "ENABLE_CSRF_PROTECTION": cls.ENABLE_CSRF_PROTECTION,
                "ENABLE_CONTENT_SECURITY_POLICY": cls.ENABLE_CONTENT_SECURITY_POLICY,
                "LOG_SECURITY_EVENTS": cls.LOG_SECURITY_EVENTS,
                "LOG_AUDIT_EVENTS": cls.LOG_AUDIT_EVENTS,
                "LOG_ERRORS": cls.LOG_ERRORS,
                "ENCRYPT_SENSITIVE_DATA": cls.ENCRYPT_SENSITIVE_DATA,
                "DATA_RETENTION_DAYS": cls.DATA_RETENTION_DAYS,
            }

            with open(config_file, "w", encoding="utf-8") as f:
                json.dump(config_data, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:  # 边界统一捕获全部异常（兜底）
            logger.warning("[security.py:L2100 save_to_file] 配置保存失败(按 False 处理): %r", e)
            return False
