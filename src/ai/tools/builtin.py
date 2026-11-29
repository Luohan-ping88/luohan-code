"""内置工具"""
# ARCHIVE-TAG: parasitic framework layer — 0 production references. DO NOT import from production code (src/app, src/core, src/tools, src/agents, src/research). Kept for archival only.

import os
from pathlib import Path
from typing import Any

from ..ai_types import ToolCategory, ToolParameter, ToolResult
from .base import BaseTool


class SearchTool(BaseTool):
    """搜索工具

    使用系统命令进行简单搜索，实际应用中可以集成更强大的搜索引擎。
    """

    name = "search"
    description = "在互联网上搜索信息"
    category = ToolCategory.BUILTIN
    tags = ["search", "web"]  # 类级可变默认按既有语义保留，待专项重构审查
    parameters = [  # 类级可变默认按既有语义保留，待专项重构审查
        ToolParameter(name="query", type="str", description="搜索查询词", required=True),
        ToolParameter(
            name="max_results", type="int", description="最大结果数量", required=False, default=5
        ),
    ]

    def run(self, parameters: dict[str, Any]) -> ToolResult:
        """执行搜索"""
        query = parameters.get("query")
        max_results = parameters.get("max_results", 5)

        try:
            # 这里使用一个简单的模拟实现
            # 实际应用中可以集成Google Search API或其他搜索引擎
            results = [f"搜索结果 {i+1}: 关于 '{query}' 的信息" for i in range(max_results)]

            return ToolResult(
                success=True, data={"query": query, "results": results, "total": len(results)}
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            return ToolResult(success=False, error=f"搜索失败: {e!s}")


class CalculatorTool(BaseTool):
    """计算工具

    执行数学计算。
    """

    name = "calculator"
    description = "执行数学计算"
    category = ToolCategory.BUILTIN
    tags = ["calculator", "math"]  # 类级可变默认按既有语义保留，待专项重构审查
    parameters = [  # 类级可变默认按既有语义保留，待专项重构审查
        ToolParameter(name="expression", type="str", description="数学表达式", required=True)
    ]

    def run(self, parameters: dict[str, Any]) -> ToolResult:
        """执行计算"""
        expression = parameters.get("expression")

        try:
            # 安全的计算方式
            # 只允许基本的数学运算
            allowed_chars = "0123456789.+-*/() "
            for char in expression:
                if char not in allowed_chars:
                    return ToolResult(success=False, error="表达式包含不允许的字符")

            # 计算结果（改用 AST 白名单安全求值，替代裸 eval，杜绝注入/沙箱逃逸）
            from src.core.utils.safe_eval import safe_eval

            result = safe_eval(expression)

            return ToolResult(success=True, data={"expression": expression, "result": result})
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            return ToolResult(success=False, error=f"计算失败: {e!s}")


class FileTool(BaseTool):
    """文件工具

    处理文件操作，如读取、写入文件。
    """

    name = "file"
    description = "文件操作工具"
    category = ToolCategory.BUILTIN
    tags = ["file", "io"]  # 类级可变默认按既有语义保留，待专项重构审查
    parameters = [  # 类级可变默认按既有语义保留，待专项重构审查
        ToolParameter(
            name="action",
            type="str",
            description="操作类型: read, write, list",
            required=True,
            enum=["read", "write", "list"],
        ),
        ToolParameter(name="path", type="str", description="文件路径", required=True),
        ToolParameter(
            name="content", type="str", description="文件内容（仅write操作需要）", required=False
        ),
        ToolParameter(
            name="max_lines",
            type="int",
            description="最大读取行数（仅read操作需要）",
            required=False,
            default=100,
        ),
    ]

    def _resolve_path(self, requested_path: str) -> Path:
        """Resolve a path inside the tool workspace and reject escapes."""
        if not isinstance(requested_path, str) or not requested_path.strip():
            raise ValueError("Path must be a non-empty string")

        root = Path(os.getenv("FILE_TOOL_ROOT", "data/tool_workspace")).resolve()
        root.mkdir(parents=True, exist_ok=True)
        candidate = Path(requested_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        resolved = candidate.resolve()
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError("Path must stay inside the file tool workspace") from exc
        return resolved

    def run(self, parameters: dict[str, Any]) -> ToolResult:
        """执行文件操作"""
        action = parameters.get("action")
        path = parameters.get("path")
        content = parameters.get("content")
        max_lines = parameters.get("max_lines", 100)

        try:
            resolved_path = self._resolve_path(path)
            if action == "read":
                # 读取文件
                with resolved_path.open("r", encoding="utf-8") as f:
                    lines = f.readlines()[:max_lines]
                    file_content = "".join(lines)

                return ToolResult(
                    success=True,
                    data={"path": str(resolved_path), "content": file_content, "lines": len(lines)},
                )

            elif action == "write":
                # 写入文件
                if content is None:
                    return ToolResult(
                        success=False, error="Write operation requires content parameter"
                    )

                # 确保目录存在
                resolved_path.parent.mkdir(parents=True, exist_ok=True)

                with resolved_path.open("w", encoding="utf-8") as f:
                    f.write(content)

                return ToolResult(success=True, data={"path": str(resolved_path), "written": True})

            elif action == "list":
                # 列出目录内容
                if resolved_path.is_dir():
                    files = [entry.name for entry in resolved_path.iterdir()]
                    return ToolResult(
                        success=True,
                        data={"path": str(resolved_path), "files": files, "count": len(files)},
                    )
                else:
                    return ToolResult(success=False, error="Path is not a directory")

            else:
                return ToolResult(
                    success=False, error="Invalid action. Must be one of: read, write, list"
                )

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            return ToolResult(success=False, error=f"文件操作失败: {e!s}")
