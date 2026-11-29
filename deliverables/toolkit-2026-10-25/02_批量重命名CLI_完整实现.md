# PL5 批量重命名 CLI · 设计与完整实现

> 文件：`rename_tool.py`（单文件）　|　依赖：click / rich / PyYAML　|　版本 1.0.0

## 1. 能力矩阵

| 能力 | 命令 / 参数 | 说明 |
|---|---|---|
| 正则替换 | `--regex "\s+" --replace "_"` | 作用于主干，支持 `\1` 反向引用 |
| 序号 | `--index --index-start 1 --index-width 3` | 默认后缀，可改前缀与分隔符（YAML） |
| 日期前缀 | `--date-prefix "%Y%m%d"` | 取当前时间；YAML 可切 `mtime` |
| 大小写 | `--case lower\|upper\|title\|snake\|kebab` | snake/kebab 会统一分隔符 |
| 预览 | `preview` | 只算不改，冲突高亮 |
| 执行 | `rename [--yes] [--dry-run]` | 默认二次确认 |
| 回滚 | `undo --last` / `undo --id <记录id>` | 按历史文件反向 rename |
| 历史 | `history --limit 10` | 列出历史记录 id/时间/条目数 |

执行顺序固定：**正则 → 大小写 → 日期前缀 → 序号 → 非法字符清洗**。

## 2. 安全设计（这是本工具的重点，不是改名本身）

| 风险 | 处置 |
|---|---|
| 两个文件改成同一个名字 | 计划阶段即检测“目标重名”，有冲突**整批中止**，不做部分成功 |
| 目标文件已存在 | 记为冲突并中止（不提供静默覆盖） |
| Windows 保留名（CON/PRN/COM1…） | 自动加前缀 `_`，如 `CON.txt → _CON.txt` |
| 非法字符 `< > : " / \ \| ? *` | 统一替换为 `_`，全角转半角，去首尾空格与点 |
| 超长文件名 | 保留扩展名，主干截断到 180 字符预算 |
| 中途失败 | 已成功的条目仍写入历史，可用 `undo` 精确回滚；失败明细表格列出原因 |
| 回滚时目标被占用 | 检测到 `dst` 缺失或 `src` 已存在即拒绝回滚，要求人工清理 |
| 日志污染被改目录 | 日志写 `<path>/.rename_history/logs/`，不出现在文件列表里 |

## 3. 配置示例（`rename.yaml`）

```yaml
path: ./photos
pattern: "*.jpg"
recursive: false
include_dirs: false
regex:
  pattern: '\s+'
  replace: '_'
  apply_to: stem        # stem | name
case:
  style: kebab          # none|lower|upper|title|snake|kebab
index:
  enabled: true
  start: 1
  step: 1
  width: 3
  position: suffix      # prefix | suffix
  separator: '_'
date_prefix:
  enabled: false
  format: '%Y%m%d'
  source: now           # now | mtime
  separator: '_'
```

命令行参数优先于 YAML；`--path` / `--pattern` / `--recursive` 会覆盖配置里的同名项。

## 4. 实测验证（2026-10-25，本机 Python 3.12 / click 8.3 / rich）

| 用例 | 结果 |
|---|---|
| `preview --pattern "*.JPG" --case snake --index --index-width 2` | `Sales Report Q1.JPG → sales_report_q1_01.JPG`，预检通过 |
| `rename ... --yes` | 成功 2 项，历史 `20261025_075955_980f24.json` |
| `undo --last --yes` | 回滚 2/2，文件名还原 |
| 冲突场景（两文件都改成 `X 1.txt`） | 计划阶段标记“与 A 1.txt 目标重名”，`rename` 中止，**exit 1** |
| 保留名 / 非法字符 | `CON → _CON.txt`、`a/b?c → a_b_c.txt` |
| 坏 YAML | `Error: YAML 解析失败…`，exit 1，不触碰文件 |

## 5. 已知限制

- 以 Windows 设备名命名的**已存在文件**（如 `CON.txt`）无法被 `Path.is_file()` 识别（系统层面 stat 到的是设备），因此不会被扫描到；这是 Windows 的行为，不是脚本缺陷。正常文件名不受影响。
- 序号按“匹配到的文件排序”分配，重跑一次会重新编号（幂等性来自 `undo`，不是来自重跑）。
- 跨磁盘/网络盘的 `rename` 若跨卷会退化为复制+删除语义（`Path.rename` 在 Windows 跨卷会失败并记录为失败项）。

## 6. 完整代码

````python
#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""PL5 批量重命名工具（单文件生产级 CLI）。

能力
----
* 四类重命名动作，按固定顺序组合执行：正则替换 → 大小写转换 → 日期前缀 → 序号；
* Click 多级命令：``rename`` / ``preview`` / ``undo``（另有 ``history`` 便于排查）；
* Rich 彩色表格、冲突高亮、实时进度条；
* 日志双通道：控制台（Rich） + 文件（``logs/rename_tool.log``，按大小轮转）；
* YAML 配置文件 + 命令行覆盖（命令行优先）；
* 操作历史落盘（``.rename_history/*.json``），支持按 id 或"最近一次"回滚；
* 全流程预检：目标重名、目标已存在、非法字符、超长文件名一律先拦截，不做半途而废的批量改名。

依赖：click / rich / PyYAML（标准库以外仅这三项）。

用法
----
    python rename_tool.py preview --path ./photos --pattern "*.jpg" --case lower
    python rename_tool.py rename  --config rename.yaml --yes
    python rename_tool.py undo    --path ./photos --last
    python rename_tool.py history --path ./photos --limit 10

作者：工程保障团队 ｜ 版本：1.0.0
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
import sys
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

import click
import yaml
from rich.console import Console
from rich.logging import RichHandler
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.prompt import Confirm
from rich.table import Table

__version__ = "1.0.0"
HISTORY_DIRNAME = ".rename_history"
LOGGER = logging.getLogger("rename_tool")

# Windows 保留名：即使带扩展名也不允许作为文件名主干
WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

console = Console()


# ============================================================================
# 一、配置模型
# ============================================================================
@dataclass
class RegexRule:
    """正则替换规则。

    Attributes:
        pattern: Python 正则表达式。
        replace: 替换模板，支持反向引用（如 ``\\1``）。
        ignore_case: 是否忽略大小写。
        apply_to: 作用于 ``stem``（主干）或 ``name``（含扩展名）。
    """

    pattern: str = ""
    replace: str = ""
    ignore_case: bool = False
    apply_to: str = "stem"


@dataclass
class CaseRule:
    """大小写 / 命名风格转换规则。

    ``style`` 取值：``lower`` / ``upper`` / ``title`` / ``snake`` / ``kebab`` / ``none``。
    """

    style: str = "none"


@dataclass
class DateRule:
    """日期前缀规则。

    Attributes:
        enabled: 是否启用。
        format: ``strftime`` 格式串。
        source: ``now``（当前时间）或 ``mtime``（文件修改时间）。
        separator: 前缀与原文件名之间的分隔符。
    """

    enabled: bool = False
    format: str = "%Y%m%d"
    source: str = "now"
    separator: str = "_"


@dataclass
class IndexRule:
    """序号规则。

    Attributes:
        enabled: 是否启用。
        start: 起始序号。
        step: 步长。
        width: 补零宽度。
        position: ``prefix``（前置）或 ``suffix``（后置）。
        separator: 与主干的连接符。
    """

    enabled: bool = False
    start: int = 1
    step: int = 1
    width: int = 3
    position: str = "suffix"
    separator: str = "_"


@dataclass
class RenameConfig:
    """一次重命名任务的完整配置。"""

    path: str = "."
    pattern: str = "*"
    recursive: bool = False
    include_dirs: bool = False
    regex: RegexRule = field(default_factory=RegexRule)
    case: CaseRule = field(default_factory=CaseRule)
    date_prefix: DateRule = field(default_factory=DateRule)
    index: IndexRule = field(default_factory=IndexRule)

    @classmethod
    def from_yaml(cls, path: str | Path) -> "RenameConfig":
        """从 YAML 文件加载配置；文件不存在或格式错误时抛出 ``click.ClickException``。"""
        p = Path(path)
        if not p.exists():
            raise click.ClickException(f"配置文件不存在：{p}")
        try:
            payload = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise click.ClickException(f"YAML 解析失败：{exc}") from exc

        return cls(
            path=str(payload.get("path", ".")),
            pattern=str(payload.get("pattern", "*")),
            recursive=bool(payload.get("recursive", False)),
            include_dirs=bool(payload.get("include_dirs", False)),
            regex=RegexRule(**dict(payload.get("regex") or {})),
            case=CaseRule(**dict(payload.get("case") or {})),
            date_prefix=DateRule(**dict(payload.get("date_prefix") or {})),
            index=IndexRule(**dict(payload.get("index") or {})),
        )

    def merged(self, overrides: dict[str, Any]) -> "RenameConfig":
        """把命令行显式传入的参数覆盖到配置上（None 表示未传）。"""
        for key, value in overrides.items():
            if value is not None:
                setattr(self, key, value)
        return self


# ============================================================================
# 二、文件名生成
# ============================================================================
def to_snake(text: str) -> str:
    """把任意分隔风格的字符串转成 snake_case。"""
    text = re.sub(r"[\s\-]+", "_", text.strip())
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return re.sub(r"_+", "_", text).strip("_").lower()


def to_kebab(text: str) -> str:
    """把任意分隔风格的字符串转成 kebab-case。"""
    return to_snake(text).replace("_", "-")


def apply_case(stem: str, style: str) -> str:
    """按风格转换主干的大小写。"""
    if style in ("", "none"):
        return stem
    if style == "lower":
        return stem.lower()
    if style == "upper":
        return stem.upper()
    if style == "title":
        return stem.title()
    if style == "snake":
        return to_snake(stem)
    if style == "kebab":
        return to_kebab(stem)
    raise click.ClickException(f"不支持的大小写风格：{style}")


def sanitize(name: str, *, max_len: int = 180) -> str:
    """清洗非法字符并做长度裁剪（保留扩展名）。"""
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        stem, suffix = name, ""
    # 全角转半角，避免同名不同码
    stem = unicodedata.normalize("NFKC", stem)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
    if not stem:
        stem = "unnamed"
    if stem.upper() in WINDOWS_RESERVED:
        stem = f"_{stem}"
    budget = max_len - (len(suffix) + 1 if suffix else 0)
    return f"{stem[:budget]}.{suffix}" if suffix else stem[:budget]


def build_new_name(src: Path, cfg: RenameConfig, index_value: int) -> str:
    """按 正则 → 大小写 → 日期前缀 → 序号 的顺序计算新文件名。"""
    stem, suffix = src.stem, src.suffix

    # 1) 正则替换
    if cfg.regex.pattern:
        target = stem if cfg.regex.apply_to == "stem" else src.name
        flags = re.IGNORECASE if cfg.regex.ignore_case else 0
        try:
            replaced = re.sub(cfg.regex.pattern, cfg.regex.replace, target, flags=flags)
        except re.error as exc:
            raise click.ClickException(f"正则表达式非法：{cfg.regex.pattern}（{exc}）") from exc
        if cfg.regex.apply_to == "stem":
            stem = replaced
        else:
            new_path = Path(replaced)
            stem, suffix = new_path.stem, new_path.suffix or suffix

    # 2) 大小写 / 命名风格
    stem = apply_case(stem, cfg.case.style)

    # 3) 日期前缀
    if cfg.date_prefix.enabled:
        if cfg.date_prefix.source == "mtime":
            stamp = datetime.fromtimestamp(src.stat().st_mtime)
        else:
            stamp = datetime.now()
        try:
            prefix = stamp.strftime(cfg.date_prefix.format)
        except ValueError as exc:
            raise click.ClickException(f"日期格式非法：{cfg.date_prefix.format}") from exc
        stem = f"{prefix}{cfg.date_prefix.separator}{stem}"

    # 4) 序号
    if cfg.index.enabled:
        number = str(index_value).zfill(cfg.index.width)
        if cfg.index.position == "prefix":
            stem = f"{number}{cfg.index.separator}{stem}"
        else:
            stem = f"{stem}{cfg.index.separator}{number}"

    return sanitize(f"{stem}{suffix}")


# ============================================================================
# 三、计划与冲突检测
# ============================================================================
@dataclass
class PlanItem:
    """单条重命名计划。"""

    src: Path
    dst: Path
    changed: bool
    conflict: str = ""


def collect_files(cfg: RenameConfig) -> list[Path]:
    """按配置收集待处理文件（按名称排序，保证序号稳定）。"""
    root = Path(cfg.path)
    if not root.exists():
        raise click.ClickException(f"目录不存在：{root}")
    if not root.is_dir():
        raise click.ClickException(f"不是目录：{root}")
    iterator: Iterable[Path] = root.rglob(cfg.pattern) if cfg.recursive else root.glob(cfg.pattern)
    files = [p for p in iterator if p.is_file() or (cfg.include_dirs and p.is_dir())]
    return sorted(files, key=lambda p: (str(p.parent), p.name.lower()))


def build_plan(cfg: RenameConfig, files: Sequence[Path]) -> list[PlanItem]:
    """生成重命名计划并标记冲突（不改动磁盘）。"""
    plan: list[PlanItem] = []
    existing = {p.name.lower() for p in Path(cfg.path).iterdir()} if Path(cfg.path).is_dir() else set()
    seen: dict[str, Path] = {}

    for i, src in enumerate(files):
        index_value = cfg.index.start + i * cfg.index.step if cfg.index.enabled else 0
        new_name = build_new_name(src, cfg, index_value)
        dst = src.with_name(new_name)

        conflict = ""
        if new_name == src.name:
            conflict = ""
        elif dst.exists() and dst != src:
            conflict = "目标已存在"
        elif new_name.lower() in seen:
            conflict = f"与 {seen[new_name.lower()].name} 目标重名"
        elif new_name.lower() in existing and new_name.lower() != src.name.lower():
            conflict = "与目录内既有文件重名"

        if not conflict:
            seen[new_name.lower()] = src
        plan.append(PlanItem(src=src, dst=dst, changed=new_name != src.name, conflict=conflict))
    return plan


def assert_no_conflict(plan: Sequence[PlanItem]) -> None:
    """有任一冲突即中止整批（不做部分成功）。"""
    bad = [item for item in plan if item.conflict]
    if bad:
        detail = "\n".join(f"  - {i.src.name} → {i.dst.name}：{i.conflict}" for i in bad[:10])
        raise click.ClickException(f"检测到 {len(bad)} 处命名冲突，已中止：\n{detail}")


# ============================================================================
# 四、历史与回滚
# ============================================================================
def history_dir(root: Path) -> Path:
    """返回历史目录（不存在则创建）。"""
    path = root / HISTORY_DIRNAME
    path.mkdir(exist_ok=True)
    return path


def save_history(root: Path, cfg: RenameConfig, plan: Sequence[PlanItem]) -> Path:
    """把本次成功执行的改名记录写入历史文件，返回文件路径。"""
    record_id = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
    payload = {
        "id": record_id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "root": str(root.resolve()),
        "config": asdict(cfg),
        "items": [
            {"src": str(i.src), "dst": str(i.dst)}
            for i in plan if i.changed and not i.conflict
        ],
    }
    path = history_dir(root) / f"{record_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_history(root: Path, record_id: str | None = None) -> Path:
    """定位历史文件：给定 id 精确匹配，否则取最新一条。"""
    folder = history_dir(root)
    if record_id:
        candidate = folder / f"{record_id}.json"
        if not candidate.suffix:
            candidate = folder / f"{record_id}.json"
        if not candidate.exists():
            matches = sorted(folder.glob(f"*{record_id}*.json"))
            if not matches:
                raise click.ClickException(f"未找到历史记录：{record_id}")
            candidate = matches[-1]
        return candidate
    files = sorted(folder.glob("*.json"))
    if not files:
        raise click.ClickException("没有可回滚的历史记录")
    return files[-1]


# ============================================================================
# 五、日志
# ============================================================================
def setup_logging(log_dir: Path, verbose: bool) -> None:
    """配置 Rich 控制台 + 轮转文件双通道日志。"""
    log_dir.mkdir(parents=True, exist_ok=True)
    LOGGER.setLevel(logging.DEBUG if verbose else logging.INFO)
    LOGGER.handlers.clear()

    console_handler = RichHandler(console=console, show_path=False, markup=True)
    console_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    LOGGER.addHandler(console_handler)

    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "rename_tool.log", maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s"))
    LOGGER.addHandler(file_handler)
    LOGGER.propagate = False


# ============================================================================
# 六、展示
# ============================================================================
def render_plan(plan: Sequence[PlanItem], limit: int = 40) -> None:
    """用 Rich 表格展示改名计划（超长自动截断）。"""
    table = Table(title=f"重命名计划（共 {len(plan)} 项，变更 {sum(1 for i in plan if i.changed)} 项）",
                  show_lines=False, header_style="bold cyan")
    table.add_column("#", justify="right", width=4)
    table.add_column("原文件名", overflow="fold")
    table.add_column("新文件名", overflow="fold")
    table.add_column("状态", justify="center", width=10)

    for idx, item in enumerate(plan[:limit], start=1):
        if item.conflict:
            state = f"[red]{item.conflict}[/red]"
        elif item.changed:
            state = "[green]将改名[/green]"
        else:
            state = "[dim]不变[/dim]"
        table.add_row(str(idx), item.src.name, item.dst.name, state)

    console.print(table)
    if len(plan) > limit:
        console.print(f"[dim]仅展示前 {limit} 项，其余 {len(plan) - limit} 项省略[/dim]")


def render_config(cfg: RenameConfig) -> None:
    """打印生效配置，便于复现。"""
    body = (
        f"目录      : {cfg.path}\n"
        f"匹配      : {cfg.pattern}（递归={cfg.recursive}，含目录={cfg.include_dirs}）\n"
        f"正则      : {cfg.regex.pattern or '-'} → {cfg.regex.replace or '-'}\n"
        f"大小写    : {cfg.case.style}\n"
        f"日期前缀  : {'开' if cfg.date_prefix.enabled else '关'}"
        f"（{cfg.date_prefix.format}/{cfg.date_prefix.source}）\n"
        f"序号      : {'开' if cfg.index.enabled else '关'}"
        f"（start={cfg.index.start} step={cfg.index.step} width={cfg.index.width} {cfg.index.position}）"
    )
    console.print(Panel(body, title="生效配置", border_style="blue"))


# ============================================================================
# 七、CLI
# ============================================================================
def _common_options(func):
    """为子命令挂载通用选项（装饰器，避免三处重复声明）。"""
    func = click.option("--path", "-p", help="目标目录（默认取配置文件或当前目录）")(func)
    func = click.option("--pattern", help="glob 匹配，如 '*.jpg'")(func)
    func = click.option("--recursive/--no-recursive", default=None, help="是否递归子目录")(func)
    func = click.option("--config", "-c", type=click.Path(exists=True, dir_okay=False),
                        help="YAML 配置文件")(func)
    func = click.option("--regex", help="正则表达式（作用于文件名主干）")(func)
    func = click.option("--replace", help="正则替换模板，支持 \\1 反向引用")(func)
    func = click.option("--case", "case_style",
                        type=click.Choice(["none", "lower", "upper", "title", "snake", "kebab"]),
                        help="大小写 / 命名风格")(func)
    func = click.option("--date-prefix", "date_prefix_format", help="日期前缀格式，如 %%Y%%m%%d")(func)
    func = click.option("--index/--no-index", "index_enabled", default=None, help="是否追加序号")(func)
    func = click.option("--index-start", type=int, help="起始序号")(func)
    func = click.option("--index-width", type=int, help="序号补零宽度")(func)
    func = click.option("--verbose", "-v", is_flag=True, help="输出调试日志")(func)
    return func


def resolve_config(path: str | None, pattern: str | None, recursive: bool | None,
                   config: str | None, regex: str | None, replace: str | None,
                   case_style: str | None, date_prefix_format: str | None,
                   index_enabled: bool | None, index_start: int | None,
                   index_width: int | None) -> RenameConfig:
    """合成最终配置：YAML 打底，命令行覆盖。"""
    cfg = RenameConfig.from_yaml(config) if config else RenameConfig()
    cfg.merged({
        "path": path,
        "pattern": pattern,
        "recursive": recursive,
    })
    if regex is not None:
        cfg.regex.pattern = regex
    if replace is not None:
        cfg.regex.replace = replace
    if case_style is not None:
        cfg.case.style = case_style
    if date_prefix_format is not None:
        cfg.date_prefix.enabled = True
        cfg.date_prefix.format = date_prefix_format
    if index_enabled is not None:
        cfg.index.enabled = index_enabled
    if index_start is not None:
        cfg.index.start = index_start
        cfg.index.enabled = True
    if index_width is not None:
        cfg.index.width = index_width
    return cfg


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="rename_tool")
def cli() -> None:
    """PL5 批量重命名工具：预览 → 执行 → 回滚，全流程可审计。"""


@cli.command("preview")
@_common_options
def preview(path: str | None, pattern: str | None, recursive: bool | None, config: str | None,
            regex: str | None, replace: str | None, case_style: str | None,
            date_prefix_format: str | None, index_enabled: bool | None,
            index_start: int | None, index_width: int | None, verbose: bool) -> None:
    """只预览改名结果，不触碰磁盘。"""
    cfg = resolve_config(path, pattern, recursive, config, regex, replace, case_style,
                         date_prefix_format, index_enabled, index_start, index_width)
    setup_logging(history_dir(Path(cfg.path)) / "logs", verbose)
    render_config(cfg)

    files = collect_files(cfg)
    if not files:
        console.print("[yellow]未匹配到任何文件[/yellow]")
        return
    plan = build_plan(cfg, files)
    render_plan(plan)
    bad = sum(1 for i in plan if i.conflict)
    if bad:
        console.print(f"[red]存在 {bad} 处冲突，执行时会被中止[/red]")
    else:
        console.print("[green]预检通过，可执行 rename[/green]")


@cli.command("rename")
@_common_options
@click.option("--yes", "-y", is_flag=True, help="跳过确认，直接执行")
@click.option("--dry-run", is_flag=True, help="演练：只打印不落盘")
def rename(path: str | None, pattern: str | None, recursive: bool | None, config: str | None,
           regex: str | None, replace: str | None, case_style: str | None,
           date_prefix_format: str | None, index_enabled: bool | None,
           index_start: int | None, index_width: int | None, verbose: bool,
           yes: bool, dry_run: bool) -> None:
    """执行批量重命名（默认需二次确认，支持回滚）。"""
    cfg = resolve_config(path, pattern, recursive, config, regex, replace, case_style,
                         date_prefix_format, index_enabled, index_start, index_width)
    root = Path(cfg.path)
    setup_logging(history_dir(root) / "logs", verbose)
    render_config(cfg)

    files = collect_files(cfg)
    if not files:
        console.print("[yellow]未匹配到任何文件[/yellow]")
        return
    plan = build_plan(cfg, files)
    assert_no_conflict(plan)
    render_plan(plan)

    todo = [i for i in plan if i.changed]
    if not todo:
        console.print("[yellow]所有文件已是目标名称，无需改名[/yellow]")
        return
    if dry_run:
        console.print(Panel(f"演练模式：{len(todo)} 个文件将被改名（未落盘）", border_style="yellow"))
        return
    if not yes and not Confirm.ask(f"确认重命名 {len(todo)} 个文件？", default=False):
        console.print("[yellow]已取消[/yellow]")
        return

    done: list[PlanItem] = []
    errors: list[tuple[PlanItem, str]] = []
    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"),
                  BarColumn(), TextColumn("{task.completed}/{task.total}"),
                  TimeElapsedColumn(), console=console) as progress:
        task = progress.add_task("重命名中", total=len(todo))
        for item in todo:
            try:
                item.src.rename(item.dst)
                done.append(item)
                LOGGER.info("改名成功：%s → %s", item.src.name, item.dst.name)
            except OSError as exc:
                errors.append((item, str(exc)))
                LOGGER.error("改名失败：%s（%s）", item.src.name, exc)
            progress.advance(task)

    if done:
        record = save_history(root, cfg, done)
        console.print(Panel(
            f"成功 {len(done)} 项，失败 {len(errors)} 项\n"
            f"历史记录：{record.name}\n回滚命令：rename_tool.py undo --path \"{root}\" --last",
            title="执行结果", border_style="green" if not errors else "yellow"))

    if errors:
        table = Table(title="失败明细", header_style="bold red")
        table.add_column("文件")
        table.add_column("原因")
        for item, reason in errors[:20]:
            table.add_row(item.src.name, reason)
        console.print(table)
        raise click.ClickException(f"{len(errors)} 个文件改名失败")


@cli.command("undo")
@click.option("--path", "-p", default=".", help="目标目录（历史记录所在根）")
@click.option("--id", "record_id", help="历史记录 id（省略则用 --last）")
@click.option("--last", is_flag=True, help="回滚最近一次操作")
@click.option("--yes", "-y", is_flag=True, help="跳过确认")
def undo(path: str, record_id: str | None, last: bool, yes: bool) -> None:
    """按历史记录回滚（把 dst 还原为 src）。"""
    root = Path(path)
    setup_logging(history_dir(root) / "logs", False)
    record_path = load_history(root, None if last or not record_id else record_id)
    payload = json.loads(record_path.read_text(encoding="utf-8"))
    items = payload.get("items") or []
    if not items:
        console.print("[yellow]该记录没有可回滚的改名[/yellow]")
        return

    missing = [i for i in items if not Path(i["dst"]).exists()]
    blocked = [i for i in items if Path(i["dst"]).exists() and Path(i["src"]).exists()]
    if missing or blocked:
        console.print(f"[red]无法回滚：{len(missing)} 个目标缺失，{len(blocked)} 个原文件已被占用[/red]")
        raise click.ClickException("回滚前请先人工清理冲突文件")

    if not yes and not Confirm.ask(f"确认回滚 {len(items)} 项（记录 {payload['id']}）？", default=False):
        console.print("[yellow]已取消[/yellow]")
        return

    restored = 0
    with Progress(SpinnerColumn(), TextColumn("回滚中"), BarColumn(), console=console) as progress:
        task = progress.add_task("undo", total=len(items))
        for item in items:
            try:
                Path(item["dst"]).rename(Path(item["src"]))
                restored += 1
                LOGGER.info("回滚成功：%s → %s", Path(item["dst"]).name, Path(item["src"]).name)
            except OSError as exc:
                LOGGER.error("回滚失败：%s（%s）", item["dst"], exc)
            progress.advance(task)

    console.print(f"[green]回滚完成 {restored}/{len(items)} 项[/green]")


@cli.command("history")
@click.option("--path", "-p", default=".", help="目标目录")
@click.option("--limit", default=10, show_default=True, help="展示条数")
def history(path: str, limit: int) -> None:
    """列出历史改名记录。"""
    folder = history_dir(Path(path))
    files = sorted(folder.glob("*.json"), reverse=True)[:limit]
    if not files:
        console.print("[yellow]暂无历史记录[/yellow]")
        return
    table = Table(title="改名历史", header_style="bold cyan")
    table.add_column("记录 id")
    table.add_column("时间")
    table.add_column("条目数", justify="right")
    for f in files:
        try:
            payload = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        table.add_row(payload.get("id", f.stem), payload.get("created_at", "-"),
                      str(len(payload.get("items") or [])))
    console.print(table)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：捕获 Click 异常并统一退出码。"""
    try:
        cli.main(args=list(argv) if argv is not None else None, standalone_mode=False)
        return 0
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
    except click.Abort:
        console.print("[yellow]已中断[/yellow]")
        return 130
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
````
