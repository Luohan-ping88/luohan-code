# A10-A 落地报告：venv 路径缺陷修复 + start.bat 解释器加固

- 日期：2026-10-25（10:31–11:00 窗口，主链空闲期：上轮 06:29 已收口，下轮 22:00）
- 对应立项：`refactor-register-2026-10-25.md` §A10-A
- 授权：客户 10-25 口头「做」（第 0 批：零风险、可逆、缺陷已真实发生）
- 变更性质：**环境层**（venv 内部 + 一个 .bat），**未触碰任何生产 .py**

---

## 一、结论

| 项 | 修复前 | 修复后 |
|---|---|---|
| `venv/Scripts/activate.bat:11` `VIRTUAL_ENV` | `E:\PL5\venv`（失效） | `F:\PL5\venv` ✅ |
| `venv/Scripts/activate`（bash）`:43,:46` | `cygpath 'E:\PL5\venv'` / `'E:\PL5\venv'` | `F:\PL5\venv` ✅ |
| `venv/pyvenv.cfg:5` `command` | `-m venv E:\PL5\venv` | `-m venv F:\PL5\venv` ✅ |
| 36 个 console launcher 内嵌 shebang | `#!E:\PL5\venv\Scripts\python.exe` | `#!F:\PL5\venv\Scripts\python.exe` ✅ |
| `pip.exe` | **rc=1，无任何输出（静默失败）** | rc=0，`pip 24.3.1 from F:\PL5\venv\...` ✅ |
| `f2py.exe` | **rc=1，无输出** | rc=0（正常报 `Unknown option '--version'`）✅ |
| `start.bat` | 5 处裸 `python` + 1 处裸 `pip`，**且 `pip install -r requirements.txt` 会装到 PATH 上的任意解释器** | 强制 `%~dp0venv\Scripts\python.exe`，缺失即 `[FATAL]` + `exit /b 1` ✅ |

> 关键升级：这不是「路径写错」这种观感问题。`pip.exe` 是**静默失败**（rc=1 零输出），极易被误判成「pip 没装」。`start.bat` 更危险：双击时若 PATH 先命中托管 3.13 或系统 3.12，第 2 步会**把 PL5 依赖装进错误环境**，或第 4 步**用错解释器跑 `pl5_daily.py schedule --once`**。

---

## 二、修复手段与安全性论证

### 1. 等长字节替换（不重装、不重建 venv）

`E:` → `F:` 两字符等长，`E:\PL5\venv\Scripts\python.exe`（30 字节）与 `F:\PL5\venv\Scripts\python.exe` **完全等长** ⇒ PE 结构、节偏移、内嵌 zip 追加区偏移全部不变，仅一个字节从 `0x45` 变 `0x46`。

- 未采用 `python -m venv --upgrade venv`：会重刷 `Scripts/`，可能改变 console script 集合，且需要联网/额外风险；对「只改盘符」是过度手段。
- 未采用 `pip install --force-reinstall`：会变更版本，属无谓扰动。

### 2. 原子写入

逐文件 `read_bytes → replace → 写 .tmpfix → os.replace`，每个文件落盘前校验 `len(new)==len(old)`；脚本 `tmp/_fix_venv_paths.py` 可重复执行（幂等）。

### 3. 命中统计

| 对象 | 文件数 | 替换次数 | 残留 |
|---|---|---|---|
| 文本（cfg/bat/sh） | 3 | 4 | 0 |
| console launcher（.exe + 4 个无扩展名） | 36 | 36 | 0 |
| **合计** | **39** | **40** | **0** |

备份：`tmp/venv-path-fix-backup-20261025/`（39 个原文件 + `exe_list.txt`，3.4MB）。

---

## 三、验收证据（全部实跑，非推断）

| # | 检查 | 命令 | 结果 |
|---|---|---|---|
| 1 | 解释器前缀 | `venv/Scripts/python.exe -c "import sys;print(sys.prefix)"` | `F:\PL5\venv` |
| 2 | pip 启动器 | `venv/Scripts/pip.exe --version` | `pip 24.3.1 from F:\PL5\venv\Lib\site-packages\pip (python 3.12)`，rc=0 |
| 3 | f2py 启动器 | `venv/Scripts/f2py.exe --version` | 报 `Unknown option`（已进解释器），rc=0 |
| 4 | 未受影响项 | `ruff.exe --version` / `pytest.exe --version` | `ruff 0.16.0` / `pytest 9.1.1`，rc=0 |
| 5 | cmd 激活 | `cmd /c "venv\Scripts\activate.bat & set VIRTUAL_ENV & where python"` | `VIRTUAL_ENV=F:\PL5\venv`；`where python` 首位为 `F:\PL5\venv\Scripts\python.exe` |
| 6 | bash 激活 | `source venv/Scripts/activate` | `VENV=/f/PL5/venv`、`prefix F:\PL5\venv` |
| 7 | 依赖栈完好 | 导入 numpy/pandas/sklearn/scipy/lightgbm/xgboost | 2.4.4 / 2.3.3 / 1.8.0 / 1.17.1 / 4.6.0 / 3.4.0（**无 TF/torch**，符合红线） |
| 8 | 工具链冒烟 | `pytest tests/unit/test_process_monitor_single_source.py -q` | **9 passed in 19.10s**（含 O-8 生产零写入哨兵） |
| 9 | 全仓残留扫描 | ripgrep `E:[\\/]PL5` | venv **零命中**；仅 2 个报告 .md 因描述该缺陷而命中 |

---

## 四、`start.bat` 加固细节（含一个新踩到的坑）

### 4.1 改动

```bat
set "PL5_PY=%~dp0venv\Scripts\python.exe"
if not exist "%PL5_PY%" (
    echo   [FATAL] 未找到项目虚拟环境解释器:
    echo           %PL5_PY%
    echo   请确认仓库完整且 venv 未被移动；禁止回退到系统 python。
    pause
    exit /b 1
)
```

- 5 处 `python xxx` → `"%PL5_PY%" xxx`
- `pip install -r requirements.txt` → `"%PL5_PY%" -m pip install -r requirements.txt`
- 依赖安装失败、核心模块导入失败 ⇒ 均 `[FATAL]` + `exit /b 1`（原版第 3 步失败仍继续，属「带病启动」）
- 断言：`grep -nE "(^|[^\"A-Za-z_])python( |$)" start.bat` 仅剩注释行一处

### 4.2 ⛔ 编码坑：UTF-8 + `chcp 65001` 会让中文行被吞掉

首版按原文件风格写成 UTF-8 + `chcp 65001`，实测守卫**解析错位**：

```
'鍒?venv' 不是内部或外部命令，也不是可运行的程序或批处理文件。
```

即 `echo   请确认仓库完整且 venv 未被移动…` 这一行被截断在 UTF-8 多字节边界，`venv` 被当成命令执行。

四方案实测（守卫负路径，`%~dp0=tmp`，应 exit 1 且零错位）：

| 方案 | 编码 | chcp | 解析错位行数 | 判定 |
|---|---|---|---|---|
| C1 | UTF-8 **BOM** | 65001 | 0 | ❌ BOM 让 `@echo off` 失效（回显全开） |
| C2 | GBK | 无 | 0 | ✅ 可用 |
| C3 | UTF-8 | 65001（原版风格） | **1** | ❌ 中文行被吞 |
| C4 | GBK | 936 | **0** | ✅ **采用** |

最终形态：**GBK 编码 + CRLF + `chcp 936` + 用 `[OK]/[WARN]/[FAIL]` 替代 emoji**（emoji 与 ⛔ 均非 GBK 可表示）。

三条路径验收：

| 路径 | 场景 | 结果 |
|---|---|---|
| A 守卫负路径 | `%~dp0` 指向无 venv 目录 | rc=1，打印 `[FATAL]` + 实际路径，**零错位** |
| B 正向 1–3 步 | 仓库根 | rc=0，`[OK] Python环境正常 (F:\PL5\venv\Scripts\python.exe)`、`[OK] 依赖检查完成`、`核心模块验证通过` |
| C 菜单选 3 | 全文（含菜单） | rc=0，正常退出、无阻塞 |

> 注：测试副本已删除 `pause`（非交互下 `pause` 会阻塞并被判超时，不代表脚本有问题）；正式文件保留 `pause` 以便双击时看到报错。

---

## 五、生产隔离复核（为什么这次改动对 22:00 主链零风险）

| 计划任务 | Execute | WorkDir | 最近结果 |
|---|---|---|---|
| PL5_DataQualityGate | `F:\PL5\venv\Scripts\python.exe` | `F:\PL5` | 10-25 08:43:43 / rc=0 |
| PL5_ObservabilityCenter | `F:\PL5\venv\Scripts\python.exe` | `F:\PL5` | **从未运行**（rc=267011，首次 10-26 07:05） |
| PL5_PreCycleAuditGate | `F:\PL5\venv\Scripts\python.exe` | `F:\PL5` | 10-24 22:45:45 / rc=0 |
| PL5_PreLaunch_FreeMemory | `PowerShell.exe -File F:\PL5\scripts\prelaunch_free_memory.ps1` | `F:\PL5` | 10-24 21:55:55 / rc=0 |
| WB_DataCycleSentinel | `F:\PL5\venv\Scripts\python.exe` | `F:\PL5` | 10-25 10:49:49 / rc=0 |
| WB_WorkflowSnapshot | `F:\PL5\venv\Scripts\python.exe` | `F:\PL5` | 10-24 21:50:50 / rc=0 |

结论：**6/6 全是绝对 `F:` 路径 + `WorkDir=F:\PL5`** ⇒ 生产链路从未依赖 activate 脚本或 PATH，本次改动对 22:00 主链零影响。

修一个记忆订正：`observability_center_state.json` 的 `built_at=2026-10-25T09:00:47` **不是** A2 任务生成（该任务 `LastTaskResult=267011` 从未运行），是人工执行 —— 原记忆里的「A2 任务生效」判定应降级为「待 10-26 07:05 首次验证」。

---

## 六、回滚（一条命令）

```powershell
Copy-Item -Force F:\PL5\tmp\venv-path-fix-backup-20261025\* -Destination F:\PL5\venv\Scripts\ -ErrorAction SilentlyContinue
Copy-Item -Force F:\PL5\tmp\venv-path-fix-backup-20261025\pyvenv.cfg F:\PL5\venv\
Copy-Item -Force F:\PL5\tmp\venv-path-fix-backup-20261025\start.bat F:\PL5\
```

或对单个 exe 回滚；`exe_list.txt` 列出全部 36 个被改文件。

---

## 七、遗留（不在本批，需拍板）

| 项 | 说明 |
|---|---|
| A10-B 包化 / `sys.path` ×180 | 需重构 `tests/` 与 `scripts/` 的导入方式，属结构改动，未动 |
| `venv_tf` 沙箱 | 有意隔离（0 调用），**未改**，保持原状 |
| 其他 4 个 venv（若有） | 本次仅盘点 `F:\PL5\venv`；`venv_tf` 未含 E: 引用 |
| A5/A6/A9 | 仍待客户拍板，本轮未动 |

---

# 八、完善批次 A10-A2（同日 11:00–11:35）

首轮只把「venv 路径」修完，**解释器钉定只覆盖了 `start.bat`**。本批次把同类隐患一次收口，并加回归锁。

## 8.1 新发现（首轮未覆盖）

| # | 事实 | 证据 |
|---|---|---|
| 1 | **漏了第 11 个启动器** `start_pl5_reliable.bat:13` `pythonw pl5_daily.py schedule --once` | 首轮 `maxdepth 3` 扫描未命中；由回归锁的反向断言抓出 |
| 2 | **`scripts/watchdog.ps1` 是 UTF-8 无 BOM** ⇒ PS 5.1 按 ANSI 解码，中文字符串破坏引号配对 | AST 解析 **9 处语法错误**；**备份原件同样 9 处** ⇒ 既有缺陷、非本轮引入。即这个"看门狗"在 PS 5.1 下**根本无法运行** |
| 3 | **`scripts/create_scheduled_tasks.ps1:29` `$PythonPath = (Get-Command python).Source`** | **计划任务错路径的根因**：注册任务时把 PATH 上第一个 python 写进 Execute 字段 |
| 4 | **`scripts/watchdog.ps1:132` `Get-Command pythonw.exe`** | 看门狗重启生产时会用系统/托管解释器 |
| 5 | `start_daemon.bat` 用 `where pythonw.exe` 解析后台解释器 | 同上，guard / keepalive / scheduler 三个后台进程全受影响 |

## 8.2 改动（8 个文件，全部只动"解释器解析"）

| 文件 | 改动 | 验证 |
|---|---|---|
| `start_daemon.bat` | 插 `%PL5_PY%` 守卫；2 处 `python`→`"%PL5_PY%"`；`where pythonw.exe` 块→ `venv\Scripts\pythonw.exe` 优先 + FATAL | 解析探针 0 错位；无 venv 目录下 rc=1 |
| `start_pl5_foreground.bat` | 插守卫；`python pl5_daily.py`→`"%PL5_PY%"` | 同上 |
| `start_pl5_reliable.bat` | 插守卫（含 `%PL5_PYW%`）；`pythonw`→`"%PL5_PYW%"` | 同上 |
| `stop_service.bat` | 补 `cd /d "%~dp0"`（原来依赖调用方 cwd）+ 守卫；2 处 `python`→`"%PL5_PY%"` | 同上 |
| `scripts/create_scheduled_tasks.ps1` | venv 优先；缺失才回退并显式 `[WARN]` 打印实际解释器 | AST 0 errors |
| `scripts/watchdog.ps1` | venv `pythonw.exe` 优先；回退时 `Write-Log WARN` | AST 0 errors |
| `scripts/watchdog.ps1` | **加 UTF-8 BOM**（9 处语法错误 → 0） | 加 BOM 前后 AST 对照 |
| `scripts/prelaunch_free_memory.ps1` | 加 UTF-8 BOM（当前 0 错误，防未来把中文写进字符串） | 前后均 0 errors |

> 编码策略：**三个 bat 保持原 UTF-8**（实测解析 0 错位，无证据支持改编码，避免无收益的大 diff）；仅把混合 / LF 行尾统一为 CRLF。

## 8.3 回归锁（新增 `tests/unit/test_a10_interpreter_path_lock.py`，15 例全绿）

| 用例 | 锁什么 |
|---|---|
| `test_venv_config_and_activators_have_no_stale_drive` | venv 三个配置文件无 `E:\PL5` |
| `test_console_launchers_have_no_stale_shebang` | 36 个 launcher 无 `#!E:`（防再次静默失败） |
| `test_pinned_bat_has_no_bare_python[×5]` | 5 个入口 bat 无裸 python（注释行除外） |
| `test_pinned_bat_references_venv[×5]` | 必须引用 `%PL5_PY%`；用 `%PYTHONW%` 的必须钉到 venv pythonw |
| `test_start_bat_is_crlf_encoded` | start.bat 全 CRLF 且 GBK 可解码（防 cmd 解析错位） |
| `test_no_new_unpinned_bat` | **反向断言**：新增任一含裸 python 的 .bat 即失败（本批正是它抓出 `start_pl5_reliable.bat`） |
| `test_ps1_with_non_ascii_has_bom` | 含非 ASCII 的 .ps1 必须带 BOM（PS 5.1 解析前提） |

跑法：`venv\Scripts\python.exe -m pytest tests/unit/test_a10_interpreter_path_lock.py -q` → **15 passed**；与 process_monitor 合并跑 **31 passed**。

## 8.4 明确不改（留债，已进豁免清单）

| 文件 | 裸 python 数 | 不改理由 |
|---|---|---|
| `cpp_core/build_cpp.bat` | 5 | pybind 构建辅助，非生产入口；无法在不触发编译的前提下全流程验证 |
| `scripts/deploy/deploy.bat` | 5 | 部署工具链，语义可能是"目标机器环境" |
| `scripts/deploy/install_dependencies.bat` | 13 | 面向新机器装依赖，可能就是要装到系统 python |
| `scripts/deploy/setup_windows_service.bat` | 1 | 服务安装，同上 |

这 4 个已写入测试的 `ALLOWED_UNPINNED_BATS`，**新增同类文件会立刻红**。

## 8.5 回滚

```
Copy-Item -Force F:\PL5\tmp\venv-path-fix-backup-20261025\entry\*  -Destination F:\PL5\ -ErrorAction SilentlyContinue
Copy-Item -Force F:\PL5\tmp\venv-path-fix-backup-20261025\entry\watchdog.ps1,F:\PL5\tmp\venv-path-fix-backup-20261025\entry\create_scheduled_tasks.ps1 -Destination F:\PL5\scripts\
```

（注意：entry 目录内 `prelaunch_free_memory.ps1` 为**加 BOM 前**原件，回滚会一并去掉 BOM。）

## 九、提交边界（重要：venv 内的修复**不会**出现在 git 历史里）

本批改动分成"可入库"与"不可入库"两半，看 `git log` 时不要误判成"没做"：

| 范围 | 是否入库 | 说明 |
|---|---|---|
| `venv/` 内 39 文件 40 处 `E:\PL5`→`F:\PL5` | ❌ **不入库** | `.gitignore` 有 `venv/` 规则。这是**本机环境修复**，按设计不版本化；换机器重建 venv 后需重跑 `tmp/_fix_venv_paths.py`（幂等，残留 0 时无操作）。 |
| 5 个入口 `.bat` + 3 个 `.ps1` | ✅ 入库 | commit `5742f9c` |
| `tests/unit/test_a10_interpreter_path_lock.py` | ✅ 入库 | 同上；其中 launcher 用例在 venv 缺失时自动 skip，不会因换机而红。 |

**验证"venv 修复是否还在"的唯一正确方式**（不要看 git）：

```bash
F:/PL5/venv/Scripts/python.exe -c "import sys;print(sys.prefix)"   # 必须 F:\PL5\venv
F:/PL5/venv/Scripts/pip.exe --version                              # 必须 rc=0，有输出
```

**已知残余**：`module-registry-2026-10-25.csv` / `script-registry-2026-10-25.csv` 是
10-25 生成时的快照；本轮把 3 个一次性探针脚本从 `scripts/` 移入 `tmp/audit_probes_2026-10-25/`
（避免被 `_recheck_worktree_drift.py` 当成未提交生产 `.py` 计入漂移），故 CSV 比实际多 3 行。
两份 CSV 均带日期后缀，属快照而非实时清单，**不需要追平**。
