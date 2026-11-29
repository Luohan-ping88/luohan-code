# -*- coding: utf-8 -*-
"""把两个单文件实现包装成带设计说明的 Markdown 交付文档（代码自动内联，避免文档与代码不同步）。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PIPE = (ROOT / "data_pipeline.py").read_text(encoding="utf-8")
RENAME = (ROOT / "rename_tool.py").read_text(encoding="utf-8")


def fence(code: str, lang: str = "python") -> str:
    """用四反引号包裹代码，避免代码内的三反引号截断。"""
    return f"````{lang}\n{code.rstrip()}\n````"


DOC1 = f"""# PL5 数据处理自动化管道 · 设计与完整实现

> 文件：`data_pipeline.py`（单文件，可直接运行）　|　依赖：Python 3.10+ / pandas / openpyxl　|　版本 1.0.0

## 1. 为什么这么设计

| 决策点 | 选择 | 理由 |
|---|---|---|
| 配置模型 | `dataclasses` + JSON 往返 | 类型清晰、可校验、可被 CLI 覆盖；不引入 pydantic 额外依赖 |
| 数据源抽象 | `READERS` 注册表 + `SourceSpec(kind=...)` | 新增一种源只需实现一个函数并注册，不动主流程 |
| 清洗顺序 | 类型转换 → 去重 → 缺失 → 异常值 | 先统一类型再比对重复/异常，避免 `"3"` 与 `3` 被当成两个值 |
| 缺失填充默认 | 数值 median、类别 mode | 抗异常值；`mean` 在长尾数据上会被极值带偏 |
| 异常值检测 | IQR / Z-Score / MAD 三选一 | 纯 pandas 实现，无 sklearn/scipy 依赖；MAD 对重尾更稳 |
| 异常值处置 | `flag` / `clip` / `remove` | 默认 `flag`（只加 `__outlier_<col>` 列），保留原值可追溯 |
| 图表 | 手写内联 SVG | 报告单文件可分享，不依赖 matplotlib / 前端 CDN |
| 异常体系 | `PipelineError` → 4 个子类 | CLI 按类型分流退出码：配置/数据错 2、未知错 1、中断 130 |
| 日志 | `logging` + RotatingFileHandler | 控制台 + 文件双通道，5MB×3 轮转 |

## 2. 目录与产物

```
<out_dir>/
├── cleaned.csv                 # 清洗后全量数据（utf-8-sig，Excel 直接打开不乱码）
├── 分组统计.csv                 # 若配置 group_by + metrics
├── 透视表.csv                   # 若配置 pivot
├── 时间重采样.csv               # 若配置 resample
├── data_quality_report.html    # 质量报告（内联 SVG 图表）
└── logs/data_pipeline.log      # 运行日志
```

## 3. 三条命令上手

```bash
# 1) 生成配置模板（按扩展名推断源类型）
python data_pipeline.py init-config --source data/raw/sales.csv --out pipeline.json

# 2) 直接跑（不写配置，用默认清洗策略）
python data_pipeline.py run --source data/raw/sales.csv --out out/

# 3) 按完整配置跑（分组 + 透视 + 周重采样）
python data_pipeline.py run --config pipeline.json --out out/

# 附：只画像不落盘 / 只演练不写文件
python data_pipeline.py profile --source data/raw/finance.xlsx --table 明细
python data_pipeline.py run --config pipeline.json --dry-run
```

## 4. 配置示例（`pipeline.json`）

```json
{{
  "source": {{"kind": "csv", "path": "fixtures/sales.csv", "options": {{"encoding": "utf-8-sig"}}}},
  "cleaning": {{
    "drop_duplicates": true,
    "dedupe_subset": ["order_id"],
    "missing_strategy": "fill",
    "fill_numeric": "median",
    "fill_categorical": "mode",
    "type_map": {{"qty": "int", "amount": "float", "stat_date": "datetime", "rating": "float"}},
    "outlier_method": "iqr",
    "outlier_threshold": 1.5,
    "outlier_action": "clip"
  }},
  "aggregation": {{
    "group_by": ["city", "channel"],
    "metrics": {{
      "订单数": ["order_id", "count"],
      "销量": ["qty", "sum"],
      "销售额": ["amount", "sum"],
      "客单价": ["amount", "mean"]
    }},
    "pivot": {{"index": ["city"], "columns": ["channel"], "values": ["amount"], "aggfunc": "sum"}},
    "resample": {{"time_col": "stat_date", "freq": "W", "agg": {{"amount": "sum", "qty": "sum"}}}}
  }},
  "report": {{"title": "销售数据质量报告", "output": "sales_quality_report.html", "top_n": 10}},
  "out_dir": "out_full"
}}
```

> `metrics` 支持三种写法：`{{"别名": ("源列","sum")}}`、`{{"源列": "sum"}}`、`{{"别名": "源列"}}`（默认 sum）。
> `resample.agg` 同理，`freq` 用 pandas 频率别名（`D`/`W`/`M`/`H`）。

## 5. 实测验证（2026-10-25，本机 Python 3.12 / pandas 2.1.4 / openpyxl 3.1.5）

| 用例 | 命令 | 结果 |
|---|---|---|
| CSV 246 行（含 6 重复、27 缺失、3 极值、5 条字符串混入） | `run --source fixtures/sales.csv` | 246→240 行，去重 6，异常标记 5，报告 17.6KB |
| 完整聚合 | `run --config pipeline_full.json` | 分组 24 组、透视 (7,6)、周重采样 4 周，报告 20.2KB |
| JSON（嵌套 user 对象） | `run --source fixtures/events.json` | 展平 6 列 80 行 |
| Excel（指定 sheet） | `run --source fixtures/finance.xlsx` | 60 行 7 列 |
| SQLite（整表） | `run --config cfg_sqlite.json` | 100 行 7 列 |
| 缺文件 / sqlite 缺 table / 坏 JSON 配置 | 见上 | 全部 **exit 2**，日志给出中文原因 |
| HTML 结构 | 见 `out_full/sales_quality_report.html` | 6 个 SVG、7 张表、div 29/29 开闭平衡 |

## 6. 已知限制

- Excel 读取依赖 `openpyxl`；缺失时抛 `SourceError` 并提示安装命令，不会静默降级。
- 时间重采样要求 `time_col` 可被 `pd.to_datetime` 解析，无法解析的行会被丢弃（日志不逐行打印，仅在报告缺失统计中体现）。
- 报告图表为“够用”的 SVG 实现：无交互、无缩放；需要交互图请换 Plotly 版本（不在本文件范围）。
- 记录超过 10 万行时 `describe()` 与 SVG 直方图耗时会明显上升，建议先用 `--dry-run` 估算。

## 7. 完整代码

{fence(PIPE)}
"""

DOC2 = f"""# PL5 批量重命名 CLI · 设计与完整实现

> 文件：`rename_tool.py`（单文件）　|　依赖：click / rich / PyYAML　|　版本 1.0.0

## 1. 能力矩阵

| 能力 | 命令 / 参数 | 说明 |
|---|---|---|
| 正则替换 | `--regex "\\s+" --replace "_"` | 作用于主干，支持 `\\1` 反向引用 |
| 序号 | `--index --index-start 1 --index-width 3` | 默认后缀，可改前缀与分隔符（YAML） |
| 日期前缀 | `--date-prefix "%Y%m%d"` | 取当前时间；YAML 可切 `mtime` |
| 大小写 | `--case lower\\|upper\\|title\\|snake\\|kebab` | snake/kebab 会统一分隔符 |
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
| 非法字符 `< > : " / \\ \\| ? *` | 统一替换为 `_`，全角转半角，去首尾空格与点 |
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
  pattern: '\\s+'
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

{fence(RENAME)}
"""

out1 = ROOT / "01_数据管道_完整实现.md"
out2 = ROOT / "02_批量重命名CLI_完整实现.md"
out1.write_text(DOC1, encoding="utf-8")
out2.write_text(DOC2, encoding="utf-8")
print("written:", out1.name, out1.stat().st_size, "|", out2.name, out2.stat().st_size)
