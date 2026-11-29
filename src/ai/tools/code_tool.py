"""代码工具实现"""
# ARCHIVE-TAG: parasitic framework layer — 0 production references. DO NOT import from production code (src/app, src/core, src/tools, src/agents, src/research). Kept for archival only.

import os
import subprocess  # nosec B404 -- 受控子进程(固定参数, 无 shell 拼接)
import sys
import tempfile
from typing import Any

from ..ai_types import ToolCategory, ToolResult
from .base import BaseTool


class CodeTool(BaseTool):
    """代码工具

    支持代码执行和代码生成。
    """

    name = "code"
    description = "执行代码或生成代码"
    category = ToolCategory.BUILTIN
    tags = ["code", "execution"]  # 类级可变默认按既有语义保留，待专项重构审查
    parameters = [  # 类级可变默认按既有语义保留，待专项重构审查
        {
            "name": "code",
            "type": "str",
            "description": "要执行或生成的代码",
            "required": True,
            "example": "print('Hello, World!')",
        },
        {
            "name": "language",
            "type": "str",
            "description": "代码语言",
            "required": False,
            "default": "python",
            "enum": ["python", "javascript", "bash"],
            "example": "python",
        },
        {
            "name": "action",
            "type": "str",
            "description": "操作类型 (execute 或 generate)",
            "required": True,
            "enum": ["execute", "generate"],
            "example": "execute",
        },
    ]

    def run(self, parameters: dict[str, Any]) -> ToolResult:
        """执行代码工具

        Args:
            parameters: 工具参数

        Returns:
            代码执行或生成结果
        """
        code = parameters.get("code")
        language = parameters.get("language", "python")
        action = parameters.get("action")

        try:
            if action == "execute":
                result = self._execute_code(code, language)
            else:
                result = self._generate_code(code, language)

            return ToolResult(success=True, data=result)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            return ToolResult(success=False, error=f"代码工具执行失败: {e!s}")

    def execute(self, parameters: dict[str, Any]) -> ToolResult:
        """执行代码工具

        Args:
            parameters: 工具参数

        Returns:
            代码执行或生成结果
        """
        return super().execute(parameters)

    def _execute_code(self, code: str, language: str) -> dict:
        """执行代码

        Args:
            code: 要执行的代码
            language: 代码语言

        Returns:
            执行结果
        """
        if language == "python":
            return self._execute_python(code)
        elif language == "javascript":
            return self._execute_javascript(code)
        elif language == "bash":
            return self._execute_bash(code)
        else:
            raise ValueError(f"不支持的语言: {language}")

    def _execute_python(self, code: str) -> dict:
        """执行Python代码

        Args:
            code: Python代码

        Returns:
            执行结果
        """
        try:
            # 创建临时文件
            with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
                f.write(code)
                temp_file = f.name

            # 执行代码
            # [2026-10-29] 解释器从裸 "python" 改钉 sys.executable：
            # ① 裸 python 靠 PATH 解析，而本仓库 venv\Scripts\python.exe 没有自带
            #    python312.dll，须靠 PATH 上的基座目录解析（build_safe_env 已改为
            #    无条件前置基座目录），钉 sys.executable 后「前置是否改变裸 python
            #    解析」这个问题结构上不再存在；
            # ② 语义本就更对：应当用正在跑 pipeline 的那个 venv 解释器执行用户代码，
            #    基座解释器的 site-packages 里没有 venv 的 pandas/numpy 等依赖。
            result = subprocess.run(  # nosec B603 -- 受控解释器路径（sys.executable），非 PATH 查找
                [sys.executable, temp_file], capture_output=True, text=True, timeout=30
            )

            # 清理临时文件
            os.unlink(temp_file)

            return {
                "stdout": result.stdout,
                "stderr": result.stderr,
                "returncode": result.returncode,
                "success": result.returncode == 0,
            }
        except subprocess.TimeoutExpired:
            return {"stdout": "", "stderr": "代码执行超时", "returncode": 1, "success": False}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            return {"stdout": "", "stderr": str(e), "returncode": 1, "success": False}

    def _execute_javascript(self, code: str) -> dict:
        """执行JavaScript代码

        Args:
            code: JavaScript代码

        Returns:
            执行结果
        """
        try:
            # 创建临时文件
            with tempfile.NamedTemporaryFile(mode="w", suffix=".js", delete=False) as f:
                f.write(code)
                temp_file = f.name

            # 执行代码
            result = subprocess.run(["node", temp_file], capture_output=True, text=True, timeout=30)  # nosec B603 B607 -- 受控解释器/系统工具固定调用

            # 清理临时文件
            os.unlink(temp_file)

            return {
                "stdout": result.stdout,
                "stderr": result.stderr,
                "returncode": result.returncode,
                "success": result.returncode == 0,
            }
        except subprocess.TimeoutExpired:
            return {"stdout": "", "stderr": "代码执行超时", "returncode": 1, "success": False}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            return {"stdout": "", "stderr": str(e), "returncode": 1, "success": False}

    def _execute_bash(self, code: str) -> dict:
        """执行Bash代码

        Args:
            code: Bash代码

        Returns:
            执行结果
        """
        try:
            # 执行代码
            result = subprocess.run(  # nosec B603 B607 -- 受控解释器/系统工具固定调用
                ["bash", "-c", code], capture_output=True, text=True, timeout=30
            )

            return {
                "stdout": result.stdout,
                "stderr": result.stderr,
                "returncode": result.returncode,
                "success": result.returncode == 0,
            }
        except subprocess.TimeoutExpired:
            return {"stdout": "", "stderr": "代码执行超时", "returncode": 1, "success": False}
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            return {"stdout": "", "stderr": str(e), "returncode": 1, "success": False}

    def _generate_code(self, prompt: str, language: str) -> dict:
        """生成代码

        Args:
            prompt: 代码生成提示
            language: 代码语言

        Returns:
            生成的代码
        """
        # 模拟代码生成
        # 实际实现可以使用大模型生成代码
        generated_code = f"""# {language} code generated for: {prompt}

# Generated code here
print('Hello, Code Generation!')
"""

        return {"generated_code": generated_code, "language": language, "prompt": prompt}
