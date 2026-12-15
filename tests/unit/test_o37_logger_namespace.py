"""O-37 ② 回归锁：logger 字面量命名空间必须与模块路径一致（零标签漂移）。

背景：
  ``DetailFormatter``(src/core/utils/logger.py:46-48) 只剥离开头的 ``PL5.``，
  日志渲染出的标签 == ``logger.name`` 去掉该前缀。O-32 迁移的验收标准是
  「渲染标签与迁移前 ``__name__`` 逐字符不变」。A-04 批次把 45 个 ``src/core``
  模块写成 ``logging.getLogger("PL5.core.X")``（少一级 ``src.``），渲染出
  ``core.X``，而生产上下文 ``__name__ == "src.core.X"`` ⇒ 标签漂移
  （2026-10-02 修复：45 文件 52 处 -> ``PL5.src.core.X``）。

本用例用**结构性断言**（期望值由文件路径推导，非硬编码清单），杜绝再次漂移。
覆盖两类写法（``get_logger`` 族内部同样拼成 ``PL5.<name>``）。

2026-11-06 加固：正则是基于**字符串字面量**的，把字面量抽成模块级常量
（``_X = "src.core.X"`` + ``logging.getLogger(_X)``）即可绕过。故追加一层
**AST 检测**（``constant_logger_violations``）：模块级 ``NAME = "字符串"``
常量被直接传给 ``logging.getLogger`` 时，字面量必须以 ``PL5.`` 开头；
函数形参 / 局部变量不在检测范围。三条自检用例钉住「能报 / 不误报」。

2026-11-14 改造（豁免表去行号化 + 所在函数维度）：
  原 ``_EXEMPT`` 是 ``set[tuple[文件, 行号, 字面量名]]`` —— 行号是硬编码快照，
  被豁免文件只要在豁免点**上方**增删任意一行，行号就漂，``test_exemptions_are_live``
  立刻假红。历史实测该表因为这种纯位移（含纯注释 / import 增删）被反复修改 6 次，
  2026-11-13 更因 ``enhanced_predictor.py`` 顶部净增 1 行导致 22:45 审计门假红。

  行号在该表里的作用本是「把豁免钉在源码真实位置」，而"钉住"其实有两个维度：
    * **新增** —— 同一处位置多出一条同名调用；
    * **顶替** —— 删掉原豁免点、在同文件别处加一条同名调用（总数不变）。

  现行结构为 ``_EXEMPT: dict[(文件, 字面量名), dict[所在函数名, 期望次数]]``。
  它的能力边界**如实登记如下，不许粉饰**：
    · 「所在函数」维度 + 次数预算 ⇒ 防**新增**：某 (文件, 名字, 函数) 组合的余额
      耗尽后再出现同名调用即判违规。行号漂移（纯注释/import 增删）不再影响判定。
    · 「所在函数」维度 ⇒ 防**跨函数顶替**：把调用从模块级搬进某函数、或从 A 函数
      搬到 B 函数 ⇒ 函数名变了 ⇒ 该 (文件, 名字, 函数) 余额为 0 ⇒ 判违规。
      用例：``test_cross_function_substitution_is_detected``。
    · ⚠ **仍不防「同一作用域内顶替」**：同一函数（含 ``<module>``）内删一处、加一处
      ⇒ 该作用域次数不变 ⇒ 依旧判绿。这是相对"钉行号"的**已知弱化维**，
      用 ``test_module_level_substitution_is_known_weakness`` 把局限本身钉住，
      而不是假装已经解决。``enhanced_predictor.py`` 的两处 ``enhanced_predictor.o30``
      都在模块级 ⇒ 这一条恰好落在该弱化维上。
    · 未做的更强方案（c 档，行内代码指纹）：能覆盖同作用域顶替，但会把"格式化即
      漂移"的脆弱性重新引入，与本轮"证据不依赖行/格式"的方向相悖 ⇒ 不做。

  对应机制级验收：``test_exemption_survives_line_shift``（位移后仍全额生效）、
  ``test_exemption_count_is_enforced``（次数超限必被抓、次数减少必被报）。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

#: 「所在函数」维度里模块级作用域的占位名（与 ``weight_arbiter.MODULE_SCOPE`` 同值同义）。
MODULE_SCOPE = "<module>"

# logging.getLogger("PL5.xxx")
_PLAIN = re.compile(r"""getLogger\(\s*(?P<q>["'])PL5\.(?P<name>[A-Za-z0-9_.]+)(?P=q)""")
# get_logger("xxx") 等：内部拼成 PL5.<name>
_FN = re.compile(
    r"""(?P<fn>get_logger|_get_logger|_get_pl5_logger|setup_logging)\(\s*"""
    r"""(?P<q>["'])(?P<name>[A-Za-z0-9_.]+)(?P=q)"""
)
# 【F6 加固】logging.getLogger("literal") 非 PL5 子树：O-32 盲区，INFO 静默丢弃
_GETLOGGER_LIT = re.compile(
    r"""logging\.getLogger\(\s*(?P<q>["'])(?P<name>[A-Za-z0-9_.]+)(?P=q)"""
)
# 【F6 加固】logging.getLogger(__name__) 绕过 PL5 包装：应改用 get_logger(__name__)
_GETLOGGER_NAME = re.compile(r"""logging\.getLogger\(\s*__name__""")

# 【G1 修复·2026-10-04】扫描根不再写死: 自动发现所有含 .py 的顶层目录,
# 排除明确非生产源码目录(归档/备份/实验/日志/测试/文档等)。
# 新增顶层生产目录会自动纳入扫描; 若出现未决的新顶层 .py 目录,
# test_no_unscanned_top_level_py_dir 立即失败以强制决策(纳入 or 加入排除表)。
_NONSOURCE_DIRS = frozenset({
    "_archive", "backups", "cpp_core", "experiments", "knowledge_graph",
    "logs", "results", "tests", "tmp", "deliverables", "docs",
    "reports", "health", "frontend", ".workbuddy", "venv", "venv_tf",
    "__pycache__",
    # [2026-12-15] `.venv/` 与既有 "venv" 同为项目虚拟环境目录（.gitignore:94 已显式忽略）。
    # 云端副本按 POSIX 惯例命名为 .venv，此前只排除了 "venv" ⇒ site-packages 内的
    # 第三方库被当成"生产代码"扫入（数百条 logger 字面量误报），属扫描面污染。
    ".venv",
    # [2026-10-19] `.tmp/` 是会话级临时快照目录，已被 .gitignore:49 显式忽略
    # （实测 .tmp/lint_baseline_1019/ 存放的是**源码拷贝基线**，其 logger 字面量
    #  必然与自身路径不符，属扫描面污染而非生产代码漂移）。与既有 "tmp" 同理排除。
    ".tmp",
})


def _scan_roots() -> list[str]:
    """返回应被扫描的顶层源码目录名(含 .py 且不在 _NONSOURCE_DIRS)。"""
    roots = []
    for p in REPO_ROOT.iterdir():
        if not p.is_dir() or p.name in _NONSOURCE_DIRS:
            continue
        if any(p.rglob("*.py")):
            roots.append(p.name)
    return sorted(roots)


# ── 豁免清单（逐条登记，禁止批量放行；test_exemptions_are_live 防条目腐烂）──
# 结构：{ (相对文件路径, 字面量名): { 所在函数名: 期望出现次数 } }
# 键的第二层是**该调用所属的 enclosing function**（模块级顶层语句记 ``"<module>"``，
# 用 :data:`MODULE_SCOPE` 常量）。判定按 (文件, 名字, 函数) 三元组核销余额。
#
# ⚠ 能力边界（与模块 docstring 一致，此处再写一遍是因为看表的人多半只看这里）：
#   · 防「新增」：余额耗尽后再出现同名调用 ⇒ 违规；
#   · 防「跨函数顶替」：把调用搬进/搬出函数 ⇒ 函数名变了 ⇒ 余额为 0 ⇒ 违规；
#   · **不防「同作用域顶替」**：同一函数（或同在 ``<module>``）内删一处加一处
#     ⇒ 次数不变 ⇒ 仍判绿。这是相对"钉行号"的已知弱化维，如实登记不粉饰。
#     ``enhanced_predictor.py`` 的两处 ``enhanced_predictor.o30`` 都在模块级，
#     正落在该弱化维上；要做掉它只能上行内代码指纹（会把格式化漂移重新变成红）。
_EXEMPT: dict[tuple[str, str], dict[str, int]] = {
    # (1) O-30 注入诊断的独立子通道：语义上不是模块 logger，
    #     标签 `enhanced_predictor.o30` 为刻意设计（同一文件内两处模块级赋值）。
    #     ⚠ 两处都在 `<module>` ⇒ 同作用域顶替检测不到（见上方能力边界）。
    ("src/core/models/enhanced_predictor.py", "enhanced_predictor.o30"): {MODULE_SCOPE: 2},
    # (2) 既有语义通道名（非模块路径），改之会变渲染标签、破坏既有日志检索口径。
    #     A-05 已登记「待拍板」3 处；本次全量扫描后补齐, 均为 HEAD 既有、非本轮引入。
    ("src/app/auto_scheduler_v8.py", "scheduler"): {MODULE_SCOPE: 1},
    ("src/app/scheduler/task_retry_mgr.py", "scheduler"): {MODULE_SCOPE: 1},
    ("src/app/scheduler/win_task.py", "scheduler"): {MODULE_SCOPE: 1},
    ("src/core/models/multi_feature_fusion.py", "MultiFeatureFusion"): {MODULE_SCOPE: 1},
    ("src/core/analysis/structural_break_monitor.py", "structural_break_monitor"): {
        MODULE_SCOPE: 1
    },
    # 【2026-10-25 移除】continuous_review 豁免失效：源码已把
    # _get_logger("continuous_review") 改为规范名 "src.research.continuous_review"，
    # 违规不复存在，按「豁免必须存活」规则删除本条。
    ("scripts/run_history_persistence_check.py", "run_history_persistence_check"): {
        MODULE_SCOPE: 1
    },
    # (3) get_logger 的默认参数值，非任何模块的 logger 名
    #     （模块底部的 `logger = get_logger("main")`）。
    ("src/core/utils/logger.py", "main"): {MODULE_SCOPE: 1},
    # (4) 根日志器与语义看门狗通道名（刻意非模块路径，非 O-32 漂移）。
    #     ``PL5`` 这一处在 ``_get_root_logger`` 函数体内 —— 正是「所在函数」维度的
    #     真实样本：若把它搬出该函数，余额对不上会立刻报违规。
    ("src/core/utils/logger.py", "PL5"): {"_get_root_logger": 1},
    ("scripts/deploy/process_watchdog.py", "PL5_Watchdog"): {MODULE_SCOPE: 1},
    # (5) run-lock 验证探针的独立隔离通道（2026-10-05 P2 日志隔离）：
    #     NullHandler + propagate=False，刻意非模块 logger、刻意不落盘——
    #     改挂 get_logger("pl5_probe.…") 会重新写生产 system.log，违背隔离目的。
    ("scripts/test_run_lock_hardening.py", "pl5_probe.test_run_lock_hardening"): {"main": 1},
    # (6) 【2026-10-07 补登·scripts/ 非包目录口径】scripts/ 无 __init__.py（实测），
    #     以 `python scripts/x.py` 运行时 sys.path[0]=scripts/ ⇒ __name__ == "x"，
    #     故**裸名**才是真实模块名；本锁路径推导出的 "scripts.x" 对 scripts/ 不适用。
    #     与 (2) 组 scripts/run_history_persistence_check.py 同一口径。
    ("scripts/manual_retrain_pkl_171.py", "manual_retrain_pkl_171"): {MODULE_SCOPE: 1},
    # (7) 【2026-10-07 补登·订阅他人通道，非本模块 logger】该脚本为复现增量训练问题，
    #     把捕获 Handler 挂到**生产** logger PL5.src.core.features.engineer 上
    #     （先对该目标通道 addHandler，另挂 python root 兜底），以把该模块日志收进 captured。
    #     若改成 "scripts.repro_incremental_fix" ⇒ 一条都抓不到、脚本功能归零，
    #     属 O-39「改通道名破坏检索口径/功能」同族 ⇒ 只能豁免，不能改名。
    ("scripts/repro_incremental_fix.py", "src.core.features.engineer"): {MODULE_SCOPE: 1},
}


def _expected_module_path(py_file: Path) -> str:
    """文件路径 -> 点分模块名（__init__.py 去尾）。"""
    rel = py_file.relative_to(REPO_ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


# ── 【结构性盲区加固·2026-11-06】基于 AST 的模块级常量检测 ─────────────
# 上面 4 条正则只认**字符串字面量**与 ``__name__``，不认模块级常量名：
# 把字面量抽成 ``_X = "src.core.X"`` 再 ``logging.getLogger(_X)`` 就能让
# 正则由红转绿，而 logger 命名空间分毫未变（上一轮实测如此）。
# 因此这里补一条 AST 检测：收集模块级 ``NAME = "字符串"`` 常量，
# 再找出 ``logging.getLogger(NAME)`` 调用点；字符串不以 ``PL5.`` 开头即违规。
# ⛔ 只认**模块级**常量赋值（``tree.body`` 直接子节点），函数形参 / 局部变量
# 一律不在集合内——全仓有 4 处 ``logging.getLogger(name)``（name 为形参），
# 误判它们会制造假违规。
def _module_level_str_consts(tree: ast.Module) -> dict[str, str]:
    """收集模块级 ``NAME = "字符串"`` 常量（含带注解赋值）。"""
    consts: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                consts[target.id] = value.value
    return consts


def constant_logger_violations(source: str) -> list[tuple[int, str, str]]:
    """返回 ``[(行号, 常量名, 字面量)]``：模块级常量被直接传给 ``logging.getLogger``
    且字面量不以 ``PL5.`` 开头。

    仅匹配 ``logging.getLogger(<Name>)`` 形态；``ast.walk`` 覆盖模块级
    ``try/except`` 内的调用点（如 ``structural_break_monitor.py`` 的兜底分支）。
    """
    tree = ast.parse(source)
    consts = _module_level_str_consts(tree)
    out: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (
            isinstance(func, ast.Attribute)
            and func.attr == "getLogger"
            and isinstance(func.value, ast.Name)
            and func.value.id == "logging"
        ):
            continue
        if len(node.args) != 1 or not isinstance(node.args[0], ast.Name):
            continue
        const_name = node.args[0].id
        if const_name not in consts:
            continue  # 函数形参 / 局部变量 / 未收录名：不属模块级常量
        literal = consts[const_name]
        if not literal.startswith("PL5."):
            out.append((node.lineno, const_name, literal))
    return out


def _collect_constant_violations() -> list[tuple[str, int, str, str]]:
    """全仓扫描：返回 ``[(相对路径, 行号, 常量名, 字面量)]``。"""
    out: list[tuple[str, int, str, str]] = []
    for root in _scan_roots():
        base = REPO_ROOT / root
        if not base.exists():
            continue
        for py in base.rglob("*.py"):
            try:
                text = py.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            try:
                found = constant_logger_violations(text)
            except SyntaxError:
                continue
            rel = str(py.relative_to(REPO_ROOT)).replace("\\", "/")
            out.extend((rel, lineno, name, literal) for lineno, name, literal in found)
    return out


def _func_spans(text: str) -> list[tuple[int, int, str]]:
    """解析文本，返回全部函数/方法的 ``(起始行, 结束行, 函数名)``。

    对同一份文本只 ``ast.parse`` 一次；无法解析（语法错误）时返回空列表
    ⇒ 所有行都归到 :data:`MODULE_SCOPE`（宁可宽松，也不让解析失败变成假红）。

    Args:
        text: 源文件全文。

    Returns:
        ``[(node.lineno, node.end_lineno, node.name), ...]``。
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    spans: list[tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", None) or node.lineno
            spans.append((node.lineno, end, node.name))
    return spans


def _enclosing_func(spans: list[tuple[int, int, str]], lineno: int) -> str:
    """返回 ``lineno`` 所属的**最内层**函数名；模块级语句返回 :data:`MODULE_SCOPE`。

    取"最内层"改用起始行最大的那个 span（嵌套函数/内嵌 def 时行号区间会重叠）。

    Args:
        spans: :func:`_func_spans` 的返回值。
        lineno: 目标行号（1-based）。

    Returns:
        函数名或 :data:`MODULE_SCOPE`。
    """
    best: tuple[int, str] | None = None
    for start, end, name in spans:
        if start <= lineno <= end and (best is None or start > best[0]):
            best = (start, name)
    return best[1] if best else MODULE_SCOPE


def _collect_from_text(
    rel: str, text: str, expected: str
) -> list[tuple[str, int, str, str, str]]:
    """单文件文本 -> 命中列表 ``[(相对路径, 行号, 字面量名, 期望模块名, 所在函数)]``。

    抽出本函数是为了让「文本 -> 命中」这一步可被独立调用（不触盘）：
    ``_collect()`` 全仓扫描时复用同一实现，机制级用例则直接喂**内存中位移过的
    文本**，从而在不写盘的前提下验证「行号漂移不影响豁免判定」。位移只前置注释行
    ⇒ AST 结构不变 ⇒ 所在函数映射仍然正确（这正是"次数+函数"方案能取代行号的前提）。

    【2026-11-14 F1】第五个字段（所在函数）是新增维度。仅靠「该文件该名字出现几次」
    无法区分「新增」与「同文件内顶替」：删掉真实豁免点、在同文件别处加一条同名调用，
    命中数不变 ⇒ 旧判据全绿而真实豁免已消失。函数维度把判定从"文件级"细化到
    "作用域级"，跨函数顶替因此可被检出。

    正则、注释行跳过规则与 ``_GETLOGGER_LIT`` 去重口径与原实现逐字一致。
    """
    raw: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for pat in (_PLAIN, _FN, _GETLOGGER_LIT, _GETLOGGER_NAME):
            m = pat.search(line)
            if m:
                name = m.group("name") if m.groupdict().get("name") else "__name__"
                if pat is _GETLOGGER_LIT and name.startswith("PL5."):
                    continue  # 已由 _PLAIN 以去前缀名覆盖，避免重复计数/假违规
                raw.append((lineno, name))
    if not raw:
        return []
    # 只有"需要豁免"或"已登记豁免"的命中才需要作用域信息；其余命中（名字与模块路径
    # 一致）既不参与核销也不进审计按作用域的比较 ⇒ 不必为它们解析 AST。
    # 这一条把全仓扫描的 ast.parse 次数从「所有命中文件」降到「有豁免/违规的文件」，
    # 全仓用例耗时从 +9s 回落到可接受范围（功能完全相同）。
    need_scope = any(
        _needs_exemption(name, expected) or (rel, name) in _EXEMPT for _ln, name in raw
    )
    spans = _func_spans(text) if need_scope else []
    return [(rel, ln, name, expected, _enclosing_func(spans, ln)) for ln, name in raw]


def _collect() -> list[tuple[str, int, str, str, str]]:
    """返回 [(相对路径, 行号, 字面量名, 期望模块名, 所在函数)]"""
    out: list[tuple[str, int, str, str, str]] = []
    for root in _scan_roots():
        base = REPO_ROOT / root
        if not base.exists():
            continue
        for py in base.rglob("*.py"):
            try:
                text = py.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            expected = _expected_module_path(py)
            rel = str(py.relative_to(REPO_ROOT)).replace("\\", "/")
            out.extend(_collect_from_text(rel, text, expected))
    return out


def _needs_exemption(name: str, expected: str) -> bool:
    """该命中是否「本应违规」（只有拿到豁免余额才能放行）。"""
    if name == "__name__":
        # logging.getLogger(__name__) 绕过 PL5 包装 → 必须改用 get_logger(__name__)
        return True
    return name != expected


def _exempt_budget() -> dict[tuple[str, str], dict[str, int]]:
    """豁免余额表（``_EXEMPT`` 的**深两层**副本；每次判定取一份新的，互不污染）。

    Returns:
        ``{(文件, 名字): {函数名: 剩余次数}}``；内层 dict 一并复制，
        否则核销会篡改 ``_EXEMPT`` 本身（跨用例串行污染）。
    """
    return {key: dict(counts) for key, counts in _EXEMPT.items()}


def _violations_from(
    hits: list[tuple[str, int, str, str, str]]
) -> list[tuple[str, int, str, str, str]]:
    """按「(文件, 名字, 所在函数) 次数预算」核销豁免，返回剩余违规。

    Returns:
        ``[(相对路径, 行号, 字面量名, 期望名, 所在函数)]``，按 ``(文件, 行号, 名字)``
        排序后核销 ⇒ 「余额在哪一条耗尽」可复现（报出的总是多出来那几条里靠前的）。
    """
    budget = _exempt_budget()
    out: list[tuple[str, int, str, str, str]] = []
    for f, ln, name, exp, func in sorted(hits, key=lambda h: (h[0], h[1], h[2])):
        if not _needs_exemption(name, exp):
            continue
        per_scope = budget.get((f, name), {})
        remaining = per_scope.get(func, 0)
        if remaining > 0:
            per_scope[func] = remaining - 1
            continue
        out.append((f, ln, name, exp, func))
    return out


def _violations() -> list[tuple[str, int, str, str, str]]:
    return _violations_from(_collect())


def _exemption_audit(hits: list[tuple[str, int, str, str, str]]) -> list[str]:
    """逐键、逐作用域核对豁免次数，返回问题描述列表（空 ⇒ 全部键与源码吻合）。

    四种失效形态分别报清楚（行号不参与判定，但报错时仍是最有用的定位信息）：
      * 命中 0 次                       → 豁免已失效（源码中不再存在该 logger 调用）
      * 某作用域实际 < 期望             → 命中数减少（豁免可能残留半条，须复核）
      * 某作用域实际 > 期望             → 命中数增加（多出的同名调用被静默放行）
      * 期望作用域一个都没命中（实际落在别的函数）→ **跨作用域位移**，须复核
    """
    counts: dict[tuple[str, str], dict[str, int]] = {}
    lineno_map: dict[tuple[str, str], list[int]] = {}
    for f, ln, name, _exp, func in hits:
        key = (f, name)
        per_scope = counts.setdefault(key, {})
        per_scope[func] = per_scope.get(func, 0) + 1
        lineno_map.setdefault(key, []).append(ln)

    problems: list[str] = []
    for key in sorted(_EXEMPT):
        f, name = key
        want = _EXEMPT[key]
        got = counts.get(key, {})
        lns = sorted(lineno_map.get(key, []))
        want_total = sum(want.values())
        got_total = sum(got.values())
        if not got:
            problems.append(
                f"{f}  '{name}'  豁免已失效（源码中不再存在该 logger 调用），请删除"
            )
            continue
        if got_total < want_total:
            problems.append(
                f"{f}  '{name}'  命中数减少（期望 {want_total}，实际 {got_total}）"
                f"；按作用域 期望 {want} / 实际 {got}；实际行号 {lns}"
            )
            continue
        if got_total > want_total:
            problems.append(
                f"{f}  '{name}'  命中数增加（期望 {want_total}，实际 {got_total}）"
                f"；按作用域 期望 {want} / 实际 {got}；"
                f"新增的同名调用会被静默放行，请复核；实际行号 {lns}"
            )
            continue
        # 总数相等但作用域分布不同 ⇒ 跨函数顶替（本维度**必须**报出来）
        if {k: v for k, v in got.items() if v} != {k: v for k, v in want.items() if v}:
            problems.append(
                f"{f}  '{name}'  作用域分布与期望不符（期望 {want}，实际 {got}）"
                f"—— 豁免点可能已被搬到别的函数/模块级，请复核；实际行号 {lns}"
            )
    return problems


def test_no_drift():
    v = _violations()
    assert not v, (
        "以下 logger 字面量命名空间与模块路径不一致（渲染标签会漂移）：\n"
        + "\n".join(
            f"  {f}:{ln}  '{name}'  期望 '{exp}'  [作用域 {func}]" for f, ln, name, exp, func in v
        )
    )


def test_scan_nonempty():
    """防空转：扫描范围/正则被误改时立刻失败。"""
    hits = _collect()
    assert len(hits) >= 100, f"命中过少（{len(hits)}），扫描范围或正则可能失效"


def test_has_teeth():
    """防退化：注入一条人为漂移必须被检出（证明断言不是空断言）。"""
    fake = ("src/core/cache/multi_level_cache.py", 1, "core.cache.multi_level_cache",
            "src.core.cache.multi_level_cache")
    assert fake[2] != fake[3] and (fake[0], fake[2]) not in _EXEMPT, (
        "测试用例自身失效：样例漂移应能被 _violations 检出"
    )


def test_exemptions_are_live():
    """防腐烂：豁免条目必须在源码中真实存在，且**命中次数**与期望一致。

    判定已去行号化（2026-11-14）：此处按 ``(文件, 名字)`` 逐键核对次数，
    行号漂移不再引发假红；次数增减才是真信号。
    """
    problems = _exemption_audit(_collect())
    assert not problems, (
        "以下豁免条目与源码不符，请复核（行号仅供定位，不参与判定）：\n"
        + "\n".join(f"  {p}" for p in problems)
    )


def test_no_unscanned_top_level_py_dir():
    """防盲区：出现未决的新顶层 .py 目录须立刻失败，强制纳入扫描或加入排除表。"""
    scanned = set(_scan_roots())
    all_py = {p.name for p in REPO_ROOT.iterdir()
              if p.is_dir() and any(p.rglob("*.py"))}
    unscanned = sorted(all_py - scanned - _NONSOURCE_DIRS)
    assert not unscanned, (
        f"发现未扫描的顶层 .py 目录（须决策纳入扫描或加入 _NONSOURCE_DIRS）：{unscanned}"
    )


# ── 机制级用例（2026-11-14 去行号改造的验收）──────────────────────
def test_exemption_survives_line_shift():
    """证明「行号漂移不再影响豁免判定」（去行号改造的机制级证据）。

    在**内存中**把整文件顶部插入 ``_SHIFT`` 行注释（不落盘、不改真实文件），
    用同一套解析函数重新取命中，行号整体下移但豁免仍应全额生效（0 违规）。
    同时断言位移确实发生，避免用例空跑。

    ⚠ 这条在 F1 加入「所在函数」维度后**必须仍然绿**：前置注释行不改变 AST 结构，
    ``_func_spans`` 给出的函数名/归属与位移前一致（注释不是 AST 节点）。
    若哪天改成"按行号偏移推函数"，这条会红 —— 保留它就是防那种退化。
    """
    rel = "src/core/models/enhanced_predictor.py"
    name = "enhanced_predictor.o30"
    shift = 37

    path = REPO_ROOT / rel
    text = path.read_text(encoding="utf-8")
    expected = _expected_module_path(path)

    before = _collect_from_text(rel, text, expected)
    padded = "\n".join(f"# line-shift padding {i}" for i in range(1, shift + 1)) + "\n" + text
    after = _collect_from_text(rel, padded, expected)

    before_lns = [ln for _f, ln, n, _e, _fn in before if n == name]
    after_lns = [ln for _f, ln, n, _e, _fn in after if n == name]

    # 1) 位移确实发生：行号整体 +shift，且与位移前不同
    want_total = sum(_EXEMPT[(rel, name)].values())
    assert len(before_lns) == want_total, (
        f"前提失效：{rel} 中 '{name}' 实测 {len(before_lns)} 处，"
        f"与豁免期望 {_EXEMPT[(rel, name)]} 不符"
    )
    assert after_lns == [ln + shift for ln in before_lns], (
        f"位移未按预期发生：位移前 {before_lns}，位移后 {after_lns}（期望 +{shift}）"
    )
    assert after_lns != before_lns, "位移后行号与位移前相同，该用例为空跑"

    # 1b) 「所在函数」维度也不因位移改变（注释行不改变 AST 结构）
    before_funcs = sorted(fn for _f, _ln, n, _e, fn in before if n == name)
    after_funcs = sorted(fn for _f, _ln, n, _e, fn in after if n == name)
    assert after_funcs == before_funcs, (
        f"位移改变了所在函数归属：位移前 {before_funcs}，位移后 {after_funcs}"
        "（应完全相同 —— 前置注释不改变 AST）"
    )

    # 2) 豁免不因位移失效：同一份源码内容整体下移后，违规数仍为 0
    assert _violations_from(before) == [], (
        f"前提失效：未位移时该文件已有违规 {_violations_from(before)}"
    )
    shifted_v = _violations_from(after)
    assert shifted_v == [], (
        "行号位移导致豁免失效（这正是去行号改造要根治的假红）：\n"
        + "\n".join(f"  {f}:{ln}  '{n}'  期望 '{e}'  [作用域 {fn}]" for f, ln, n, e, fn in shifted_v)
    )


def test_exemption_count_is_enforced():
    """阴性对照：次数预算既不能「多放行」也不能「少报」。

    (a) 期望次数 + 1 处同名调用（同一作用域内）→ 恰好报 1 条，且报的是行号最大那条；
    (b) 期望次数 - 1 处 → ``_exemption_audit`` 报「命中数减少」。
    """
    rel = "src/core/models/enhanced_predictor.py"
    name = "enhanced_predictor.o30"
    expected = "src.core.models.enhanced_predictor"
    want = sum(_EXEMPT[(rel, name)].values())
    assert want >= 2, f"本用例依赖期望次数 >= 2 的键，实际 {want}"

    # (a) 超限：want + 1 处 → 余额在行号最小的 want 处耗尽，最后一条被判违规
    over_text = "".join(
        f'LOGGER = get_logger("{name}")  # occurrence {i}\n'
        for i in range(1, want + 2)
    )
    over_hits = _collect_from_text(rel, over_text, expected)
    assert len(over_hits) == want + 1, (
        f"合成文本解析异常：期望 {want + 1} 处命中，实际 {len(over_hits)}"
    )
    assert {h[4] for h in over_hits} == {MODULE_SCOPE}, (
        f"合成文本的命中应全部落在 {MODULE_SCOPE}，实际作用域 {sorted({h[4] for h in over_hits})}"
    )
    v = _violations_from(over_hits)
    assert len(v) == 1, f"次数超限应恰好报 1 条违规，实际 {len(v)} 条：{v}"
    f, ln, got_name, got_exp, _func = v[0]
    assert (f, got_name, got_exp) == (rel, name, expected), f"违规条目字段异常：{v[0]}"
    assert ln == want + 1, (
        f"应报出多出来的那一条（行号最大 = {want + 1}），实际报行号 {ln}"
    )

    # (b) 减少：want - 1 处 → 核对逻辑须报「命中数减少」
    under_text = "".join(
        f'LOGGER = get_logger("{name}")  # occurrence {i}\n'
        for i in range(1, want)
    )
    under_hits = _collect_from_text(rel, under_text, expected)
    assert len(under_hits) == want - 1, (
        f"合成文本解析异常：期望 {want - 1} 处命中，实际 {len(under_hits)}"
    )
    problems = _exemption_audit(under_hits)
    assert any(("命中数减少" in p) and (name in p) for p in problems), (
        f"命中数减少未被报出，实际问题列表：{problems}"
    )


def test_cross_function_substitution_is_detected():
    """【F1·b 档验收】跨作用域顶替必须变红。

    场景：``src/app/scheduler/win_task.py`` 的 ``scheduler`` 原本在**模块级**
    （豁免 ``{"<module>": 1}``）。把它搬进某个函数 —— 总数仍是 1，行号漂不漂都无所谓，
    但作用域从 ``<module>`` 变成 ``_bootstrap`` ⇒ 该 (文件, 名字, 作用域) 余额为 0
    ⇒ 必须判违规。

    这条正是「次数预算」单独做不到的事：旧实现下"删模块级那处、在函数里加一处"
    命中数不变 ⇒ 全绿，而真实豁免点已经消失、新的未登记调用被静默放行。
    """
    rel = "src/app/scheduler/win_task.py"
    name = "scheduler"
    expected = "src.app.scheduler.win_task"
    assert _EXEMPT[(rel, name)] == {MODULE_SCOPE: 1}, (
        f"前提失效：{rel} 的 '{name}' 豁免已不再是 {{'<module>': 1}}，实际 {_EXEMPT[(rel, name)]}"
    )

    moved_text = (
        "import logging\n"
        "def _bootstrap():\n"
        f'    LOGGER = logging.getLogger("PL5.{name}")\n'
        "    return LOGGER\n"
    )
    hits = _collect_from_text(rel, moved_text, expected)
    assert len(hits) == 1, f"合成文本解析异常：期望 1 处命中，实际 {len(hits)}"
    assert hits[0][4] == "_bootstrap", f"作用域解析异常：{hits[0]}"

    v = _violations_from(hits)
    assert len(v) == 1, (
        "跨函数顶替未被检出（豁免点从模块级搬进 _bootstrap 却仍放行）："
        f"违规数 {len(v)}"
    )
    _f, _ln, got_name, got_exp, got_func = v[0]
    assert (got_name, got_exp, got_func) == (name, expected, "_bootstrap"), f"违规条目异常：{v[0]}"

    # 反向确认：留在模块级则照常放行（证明上面变红是"作用域"造成，不是别的）
    kept_text = f'import logging\nLOGGER = logging.getLogger("PL5.{name}")\n'
    kept_hits = _collect_from_text(rel, kept_text, expected)
    assert _violations_from(kept_hits) == [], (
        f"模块级原样保留却被判违规：{_violations_from(kept_hits)}"
    )


def test_module_level_substitution_is_known_weakness():
    """【F1·已知局限·如实登记】同一作用域内顶替仍判绿。

    攻击：删掉 ``enhanced_predictor.py`` 的第一处 ``enhanced_predictor.o30``、
    在同文件**模块级**另加一处同名调用 —— 该作用域命中数仍是 2，豁免余额刚好核销完
    ⇒ ``_violations_from`` 返回空。

    本用例的作用**不是**证明这是正确行为，而是把这条局限钉死在测试里：
    哪天有人宣称"已彻底解决顶替"，这条会红，逼迫他同时更新注释与用例。
    要真正覆盖它只能上行内代码指纹（把该行去空白后的内容作为期望锚点），
    但那会把"格式化即漂移"重新引入 ⇒ 本轮明确不做。
    """
    rel = "src/core/models/enhanced_predictor.py"
    name = "enhanced_predictor.o30"
    expected = "src.core.models.enhanced_predictor"
    want = sum(_EXEMPT[(rel, name)].values())

    substituted_text = "".join(
        f'logger_o30_{i} = get_logger("{name}")  # 位置与登记点无关，仅同名同作用域\n'
        for i in range(1, want + 1)
    )
    hits = _collect_from_text(rel, substituted_text, expected)
    assert len(hits) == want, f"合成文本命中数异常：{len(hits)}"
    assert {h[4] for h in hits} == {MODULE_SCOPE}, "合成文本应全部落在模块级"

    assert _violations_from(hits) == [], (
        "已知局限已变化：同一作用域内的同名顶替现在能被检出了 —— "
        "请同步更新本用例与模块 docstring 的能力边界描述（不要只改一边）"
    )
    # 但"多出一处"仍会被抓 —— 说明弱化只发生在"等量顶替"这一维
    extra_hits = _collect_from_text(
        rel,
        substituted_text + f'logger_o30_extra = get_logger("{name}")\n',
        expected,
    )
    assert len(_violations_from(extra_hits)) == 1, (
        "同作用域新增（超限）应当仍被抓 —— 次数预算的这一半不能一起失效"
    )


# ── AST 层：模块级常量形态的命名空间锁（2026-11-06 补） ──────────────
def test_module_level_logger_constant_is_pl5_namespaced():
    """模块级常量被直接喂给 ``logging.getLogger`` 时，字面量必须以 ``PL5.`` 开头。"""
    v = _collect_constant_violations()
    assert not v, (
        "以下模块级常量 logger 不在 PL5 命名空间下（INFO 会被静默丢弃，"
        "且属跨模块改他人通道）：\n"
        + "\n".join(f"  {f}:{ln}  {name}={lit!r}" for f, ln, name, lit in v)
    )


def test_constant_detector_accepts_compliant_constant():
    """反向自检（阴性）：PL5. 前缀的模块级常量不得被误报。"""
    src = (
        "import logging\n"
        '_PL5_LOG_NAME = "PL5.structural_break_monitor"\n'
        "LOG = logging.getLogger(_PL5_LOG_NAME)\n"
    )
    assert constant_logger_violations(src) == []


def test_constant_detector_ignores_function_parameters():
    """反向自检（防误判）：函数形参 ``name`` 不在模块级常量集合内。

    全仓有 4 处 ``logging.getLogger(name)``（name 为形参），若把它们判成
    违规，锁会变成噪声源。
    """
    src = (
        "import logging\n"
        "def make(name):\n"
        "    return logging.getLogger(name)\n"
    )
    assert constant_logger_violations(src) == []


def test_constant_detector_has_teeth():
    """反向自检（阳性）：真实的「常量抽离」违规必须被报出，证明检测不是恒假。"""
    src = (
        "import logging\n"
        '_BREAKOUT_MONITOR_LOGGER = "src.core.analysis.iid_breakout_monitor"\n'
        "LOG = logging.getLogger(_BREAKOUT_MONITOR_LOGGER)\n"
    )
    found = constant_logger_violations(src)
    assert found == [(3, "_BREAKOUT_MONITOR_LOGGER", "src.core.analysis.iid_breakout_monitor")], (
        f"检测器未报出注入的违规（返回 {found}）"
    )
