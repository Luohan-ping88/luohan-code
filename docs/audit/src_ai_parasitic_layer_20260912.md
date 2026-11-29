# `src/ai` 寄生框架层审计（IN-07 / Q-05 / Task-08）

> 结论：`src/ai/` 为**寄生框架层（parasitic framework layer）**——被误带入仓库，
> 对生产代码（src/app, src/core, src/tools, src/agents, src/research）**零引用（0 production references）**。
> 它**不是**生产业务链路的一部分，仅作归档保留。

## 1. 规模
- 文件数：**41** 个 `.py` 文件（递归统计：`src/ai/` 及其 `agents/`、`memory/`、`models/`、`tools/` 子包）。
- 行数占比：含 2 个 ≥1800 行的大文件（`src/ai/api.py` 2331 行、`src/ai/security.py` 2100 行）。

## 2. 生产引用核实（trust-but-verify）
- 命令：`git grep -rn "src.ai\|src/ai\|from ai\|import ai" -- src`
- 结果：**0 处命中**（空输出）。确认无生产代码导入 `src/ai`。
- 交叉验证：`config/config.json` 虽被 `src/ai/api.py` 读取，但 `src/ai/api.py` 本身已是寄生层，不构成生产依赖。

## 3. 处置动作（已执行，仅注释/docstring，不改逻辑）
- 对全部 **41** 个 `.py` 文件统一加入了模块级头注释（位于原有模块 docstring 之后或文件顶部）：
  ```
  # ARCHIVE-TAG: parasitic framework layer — 0 production references. DO NOT import from production code (src/app, src/core, src/tools, src/agents, src/research). Kept for archival only.
  ```
- 核实：`src/ai` 下 41/41 文件均已含 `ARCHIVE-TAG`。
- 同步更正 `F:/PL5/README.md`：在文件顶部加入「归档声明」，明确 `src/ai` 非生产链路、相关 `python -m src.ai.api` 命令不应在生产环境运行（README 原内容整篇描述该框架，已保留作归档参考）。

## 4. 41 文件清单
```
src/ai/__init__.py
src/ai/agents/__init__.py
src/ai/agents/agent_orchestrator.py
src/ai/agents/base.py
src/ai/agents/conversation_agent.py
src/ai/agents/react.py
src/ai/agents/tool_calling.py
src/ai/ai_types.py
src/ai/anomaly_detector.py
src/ai/api.py
src/ai/async_support.py
src/ai/error_handling.py
src/ai/memory/__init__.py
src/ai/memory/base.py
src/ai/memory/conversation.py
src/ai/memory/execution.py
src/ai/memory/long_term_memory.py
src/ai/memory/vector_memory.py
src/ai/model_protection.py
src/ai/models/__init__.py
src/ai/models/base.py
src/ai/models/hf.py
src/ai/models/local.py
src/ai/models/model_manager.py
src/ai/models/openai.py
src/ai/monitoring.py
src/ai/orchestrator.py
src/ai/performance.py
src/ai/registry.py
src/ai/security.py
src/ai/system_health.py
src/ai/tools/__init__.py
src/ai/tools/base.py
src/ai/tools/builtin.py
src/ai/tools/calculator_tool.py
src/ai/tools/code_tool.py
src/ai/tools/pl5.py
src/ai/tools/pl5_tool.py
src/ai/tools/registry.py
src/ai/tools/search_tool.py
src/ai/users.py
```

## 5. 建议
- **禁止**从任何生产模块导入 `src/ai` 中的符号（CI/评审应加护栏）。
- 后续可整体迁移至 `_archive/` 或独立仓库，从主仓库剥离，减少噪音与误用风险。
- 本轮仅做归档标注，未删除、未改逻辑，符合"安全配置/注释变更"约束。
