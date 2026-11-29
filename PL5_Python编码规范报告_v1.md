# PL5 Python 编码规范报告

> **文档版本**: v1.0
> **修订时间**: 2026-09-15
> **状态**: 待评审
> **适用范围**: F:\PL5 全部生产代码（`src/app`、`src/core`、`src/tools`、`src/agents`、`src/research`、`src/platforms`、`src/utils`）、工具/巡检脚本（`scripts/`）、测试代码（`tests/`）。`src/ai`（寄生框架层，生产引用为 0）仅作归档，不参与本期规范验收。
> **基线事实（2026-09-15 实测）**: Python 3.12.9（venv）／ruff 0.16.0／bandit 1.9.4／pytest 9.1.1；当前质量基线：ruff 默认口径 `src/ + scripts/` = 0 error，bandit `HIGH=0 / MEDIUM=0 / LOW=69`，`pytest tests/unit` = 421 passed / 1 skipped。

---

## 1. 适用范围与权威等级

| 等级 | 来源 | 强制力 |
|------|------|--------|
| 强制（必须遵守） | 本文件「红线与禁止项」、PEP 8 基础项、本项目工具链实测配置 | 违反即评审不通过 |
| 推荐（尽量遵守） | PEP 8 风格建议、python skill 惯用法、docstring 模板 | 评审时提示改进 |
| 参考（允许例外） | 样式微调、非关键路径的格式自由度 | 记录理由即可 |

**规则冲突解决**：当本文件与 PEP 8、python skill 或第三方工具默认配置冲突时，**以本文件为准**（本项目已用 `pyproject.toml` / `ruff.toml` / `pytest.ini` 显式固化），任何改动须经评审。

---

## 2. 环境与工具链（实测锁定）

| 工具 | 版本（venv 口径） | 用途 | 验收命令 |
|------|------|------|----------|
| Python | 3.12.9（venv；系统另有 3.13.13） | 运行环境 | `venv/Scripts/python.exe --version` |
| ruff | 0.16.0 | Lint（默认口径 CI 门禁） | `venv/Scripts/ruff check src/ scripts/` |
| bandit | 1.9.4 | 安全扫描 | `venv/Scripts/bandit -r src -c .bandit.yaml -q` |
| pytest | 9.1.1 | 单元/集成测试 | `venv/Scripts/python.exe -m pytest tests/unit -q` |
| black | pyproject.toml 配置 | 格式化参考（line-length=100，target py312） | 本地 `black . --check`（非 CI 门禁） |
| isort | pyproject.toml 配置 | 导入排序（profile=black, line_length=100） | 本地 `isort --check-only`（非 CI 门禁） |

**规则**：
- 依赖安装优先 `uv`，其次 `venv/Scripts/python.exe -m pip`；新增依赖写入 `requirements*.txt` 并同步 `requirements-lock.txt`，禁止只装不写。
- 所有验收命令以 `venv` 口径为准，禁止用系统 Python（3.13.13）代替。
- CI（`.github/workflows/ci-cd.yml`）与本地门禁统一使用 ruff 默认口径（`ruff check src scripts`），作用域为 `src + scripts`。

---

## 3. 代码风格（PEP 8 + 项目配置）

### 3.1 基础

- 缩进：4 空格，禁止 Tab。
- 行宽：**100 字符上限**（`pyproject.toml [tool.black] line-length=100` 与 ruff 对齐）。
- 空行：顶层定义前后各 2 空行；类内方法之间 1 空行。
- 引号：字符串统一双引号（black 默认）；docstring 统一三双引号。
- 行尾：LF；禁止 CRLF 混入（Windows 编辑器复制粘贴注意）。
- 编码：源文件 UTF-8（无 BOM）。

### 3.2 导入

- 顺序：标准库 → 第三方 → 第一方（`src`、`scripts`、`tests`、`monitor`、`config`），组间 1 空行，组内按字母序。
- （isort 配置：`profile = "black"`、`known_first_party = ["src", "scripts", "tests", "monitor", "config"]`）
- 禁止 `from module import *`；禁止运行时隐性导入。
- 再导出例外：`src/core/rl/__init__.py` 为门控再导出（F401 许可，已配 `ruff.toml [lint.per-file-ignores]`），其余文件一律清零未用导入（F401）。

### 3.3 空白与括号

- 行内避免多余空格；二元运算符两侧 1 空格；默认参数 `def f(a, b=1)` 等号两侧无空格。
- 长函数签名/调用可用括号内换行，续行缩进 4 空格或悬挂缩进。

---

## 4. 命名规范

| 对象 | 规则 | 示例 |
|------|------|------|
| 模块/包 | 全小写，下划线分隔（`advanced_sequence.py`） | `src/core/features/engineer.py` |
| 函数/方法/变量 | snake_case | `run_full_pipeline()`、`top_k` |
| 类 | PascalCase | `AutoSchedulerV8`、`SignalDetector` |
| 常量 | UPPER_SNAKE_CASE | `BASE_WEIGHTS`、`K_DEFAULT` |
| 私有 | 前缀单下划线；模块私有常量 `_TOP8_WARN_BELOW` | `_is_holiday()` |
| 临时变量 | `_` 用于占位；循环计数 `i, j, k` | `for _, row in df.iterrows()` |

**禁止**：拼音命名、单字母变量（循环计数例外）、与内置函数同名的变量（`list`、`dict`、`id`）、`lambda` 赋给变量后使用（应改 `def`）。

---

## 5. 语言特性与惯用法（Python 3.12 现代风格）

### 5.1 优先使用

- **类型注解**：所有公共函数签名必须带注解；容器用泛型 `list[str]`、`dict[str, int]`、`tuple[int, ...]`；可选参数用 `X | None`。
- 推导式：列表/字典/集合推导优先于手写循环（复杂逻辑仍用循环+注释）。
- 上下文管理器：所有文件/锁/资源操作必须 `with`。
- 解包：`first, *rest = items`、`a, b = b, a`、`for k, v in d.items():`。
- EAFP（先尝试后捕获）：`try: v = d[key] except KeyError: v = default`，优于先查后取。
- f-string（仅 `str.format`/`%` 不可表达或性能关键处例外）。
- `dataclasses`：数据容器申明为 `@dataclass`（本项目模型参数、台账记录类适用）。
- `pathlib.Path` 代替 `os.path` 拼接（`config_path = Path("config") / "config.json"`）。
- `enumerate`/`zip(strict=True)` 代替手工索引。
- `match` 语句仅用于整块分派且可读性明显提升处；walrus `:=` 仅用于"先取再判"且避免重复表达式处。

### 5.2 禁止模式（anti-patterns）

```python
# ❌ 可变默认参数（跨调用共享同一对象）
def bad(items=[]): ...
def good(items=None): items = items or []

# ❌ 裸 except（吞掉 SystemExit / KeyboardInterrupt）
except: ...

# ❌ 模块级可变全局状态、from module import *

# ❌ 循环内字符串拼接（用 join）
s = "".join(x for x in parts)

# ❌ == None（用 is None）/ len(x) == 0（用 not x）
if value is None: ...
if not items: ...

# ❌ 用 type(x) == SomeClass（用 isinstance）
```

---

## 6. Docstring 与注释

### 6.1 要求

- 新建/大改文件必须有**模块 docstring**（文件作用、入口、依赖）。
- 公共类/函数：Args / Returns / Raises，与类型注解保持一致。
- 安全相关修复：注明风险与缓解措施（评审必查）。
- `noqa` / `nosec`：必须置于报错行，且带一行理由；禁止空 noqa；保证 RUF100 零残留（CI 默认口径会拦）。
- "为什么"注释：写清**为何如此实现**（尤其 Task 级语义改写处），不只写"What"。

### 6.2 模板

```python
def fetch_user(user_id: int, include_deleted: bool = False) -> User | None:
    """按 ID 获取用户。

    Args:
        user_id: 唯一用户标识。
        include_deleted: 为 True 时包含软删除用户。

    Returns:
        命中返回 User 对象，否则 None。

    Raises:
        DatabaseError: 连接失败时。
    """
```

---

## 7. 安全编码红线（违反即拒绝合并）

| 红线 | 规则 | 依据 |
|------|------|------|
| 反序列化 | **禁止裸 `pickle.load`**；序列化统一走 `RestrictedUnpickler`/`SafeUnpickler`（已达标，防回潮） | 既往 Critical：5 处 pickle RCE |
| 动态执行 | 禁止 `eval` / `exec`（含 `compile`+`exec` 变体） | 注入面 |
| 凭据 | 密钥/Token/密码只允许存在于 `.env`（已 gitignore）；禁止硬编码、禁止入库、禁止打印 | 机密性 |
| 网络 | 数据源统一 HTTPS 主源；HTTP 仅作内容校验回退（语义保持）；外部下载锁 revision | data/config.py 已统一 |
| SQL | 禁止字符串拼接 SQL；参数化占位符（B608 已参数化） | 注入 |
| 文件权限 | 敏感文件写入后 `chmod 0o600` | 防越权读 |
| 错误信息 | API/日志不得泄露 `str(e)` 全文细节（内部堆栈走 logger debug） | 信息泄露 |
| 超时 | 所有网络请求带超时（B113 类告警为 0） | 防挂死 |
| 进程安全 | 禁止释义性命令行暴露 `main.py` 等标识符（隐名入口 iron rule） | 跨工作区扫描器误杀 |

---

## 8. 异常与日志

### 8.1 异常

- 捕获必须精确：`except (KeyError, ValueError):` 而非 `except Exception:`；禁止裸 `except:`。
- 区分"预期可恢复"（捕获处理）与"不可恢复"（快速失败并告警）。
- `try-except` 尽量窄范围；`try-else` 仅当 else 分支绝对无异常预期时使用；无把握的语义改写一律置 noqa + 理由，禁止 `--unsafe-fixes`。

### 8.2 日志

- 统一 `logging`（模块级 `logger = logging.getLogger(__name__)`）；**禁止模块级 `basicConfig`**（入口处统一配置）。
- 禁止 `print` 替代 logger——**唯一例外**：`log_manager.py` 5 处 print（2026-09-09 警示牌铁律：改为 logger 会触发日志轮转无限递归事故），该文件加白名单标注，其余一律 logger。
- 关键业务事件（预测、融合、自学习落地）必须留痕；`datetime` 统一 `now_utc8()`（禁裸 `datetime.now()`）。

---

## 9. 测试与质量门禁（验收锚，2026-09-15 实测基线）

| 门禁 | 命令 | 通过标准 |
|------|------|----------|
| 语法 | `venv/Scripts/python.exe -m py_compile <file>` | 无错误 |
| Lint（默认口径） | `venv/Scripts/ruff check src/ scripts/` | 0 errors |
| 安全 | `venv/Scripts/bandit -r src -c .bandit.yaml -q` | HIGH=0 / MEDIUM=0 |
| 单元测试 | `venv/Scripts/python.exe -m pytest tests/unit -q` | ≥ 421 passed / 0 failed（skipped ≤ 1） |
| 导入健康 | `venv/Scripts/python.exe -c "import src.app.auto_scheduler_v8"` 等生产入口 | 无 ImportError |
| 调试残留 | grep `breakpoint\|pdb`（白名单外） | 0 |

**测试编写要求**：
- 文件名 `test_*.py`，函数 `test_*`，类 `Test*`；存放 `tests/unit`（单元）、`tests/integration`（集成）、`tests/e2e`（端到端）。
- 优先 pytest；Use focused unit tests, mock external dependencies（网络/邮件/调度时区依赖必须 mock）。
- 关键路径（调度状态机、融合权重、自学习落地）必须补断言测试。

---

## 10. 提交与协作规范

- **禁止半提交态（AM）**：`git add` 后一旦发现同一文件再修改，必须补齐差异后重新提交，禁止以"staged 快照 + 工作区修改"并存状态合入。
- 提交粒度：每个修复/功能独立 commit，message 标注 Spec 编号：`fix(self-learn): 描述（Spec v6 IN-xx）`。
- **不提交任何 scratch 制品**：`_dtz_*`、`_orig_*`、`_fix_*`、`54d93d5`、`__probe__.log` 等一律 `.gitignore`，禁止入库。
- 文件互斥：同一文件同一时刻仅一个 Task 修改（多 Agent 并行铁律）。
- 不修改 git config；不 push --force；不经用户明确要求不创建提交。

---

## 11. 快速检查清单（提交前逐项勾选）

- [ ] `venv/Scripts/python.exe -m py_compile` 语法通过
- [ ] `ruff check src/ scripts/` = 0（无空 noqa）
- [ ] `bandit -r src -c .bandit.yaml` HIGH/MEDIUM = 0
- [ ] `pytest tests/unit -q` ≥ 421 passed / 0 failed
- [ ] 公共函数类型注解齐全、docstring 规范
- [ ] 无裸 pickle / eval / exec / 硬编码凭据
- [ ] 文件 UTF-8、LF 行尾、行长 ≤ 100
- [ ] 无调试残留（breakpoint / 临时 print）
- [ ] 无 AM 半提交态、无 scratch 文件入暂存区
- [ ] 依赖如需新增已同步 requirements 锁文件

---

> **文档结束**
>
> 本报告与 `ruff.toml`（默认口径）、`pyproject.toml`（black/isort）、`pytest.ini` 共同构成 PL5 编码规范的单一权威来源；实现阶段任何 Task 的代码改动以此为准。评审确认后可作为 SDD Spec 第 8 章"文档产出要求"的附件引用。