# -*- coding: utf-8 -*-
"""pytest 公共夹具：把仓库根加入 sys.path，使 `import src.*` 可用。

运行方式（在 F:\\PL5 仓库根执行）：
    venv/Scripts/python.exe -m pytest results/architecture_audit_20260905/tests -v

说明：
- 本目录不属于生产代码，新增文件不会影响 24/7 日循环。
- 所有用例只读生产模块、写入仅限 pytest 自带 tmp_path，不触碰任何生产状态文件。
"""

import os
import sys

# 仓库根 = 本文件往上 3 层（results/architecture_audit_20260905/tests -> F:\PL5）
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# 仓库根 import monitor.xxx 需同时加 "." 与 "./src"（沿用项目既有约定）
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
_SRC = os.path.join(_REPO_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
