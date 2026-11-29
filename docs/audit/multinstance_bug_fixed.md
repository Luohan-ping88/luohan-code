# PL5 多实例（双开/克隆体）BUG 根因定位与修复报告

> 日期: 2026-07-20 | 系统: PL5 V10.3 | 结论: **已修复并端到端验证**

## 1. 现象
每个经 `venv\Scripts\python.exe` 启动的脚本（`pl5_keepalive.py` / `pl5_guard.py` / `pl5_daily.py` 等）都会同时产生一个**系统 Python 克隆体**：
- 父进程: `F:\PL5\venv\Scripts\python.exe  <脚本>`
- 子进程: `C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe  <同一脚本>`

后果：日志被两进程并发写坏、模型重复训练争内存、进程身份识别混乱。跨 7 个会话未能定位。

## 2. 根因（决定性定位）
`F:\PL5\venv\Scripts\python.exe` 与 `pythonw.exe` **不是 CPython 解释器，而是 Python Launcher for Windows (`py.exe`)**：
- `InternalName = Python Launcher`，`OriginalFilename = py.exe`
- 二进制含 `CreateProcessWX`、`venvlauncher.pdb`、用法 `-2/-3/-X.Y/-V:TAG/--list`

`py.exe` 启动时会读取 `pyvenv.cfg`（`home = …\Python312`），用 `CreateProcessW` **派生子进程**调用真正的系统解释器来执行脚本——这就是"系统 Python 克隆体"。由于 re-exec 发生在 `.exe` 的 C 代码内，**所有 Python 层 spawn 钩子（subprocess / os.system / os.exec* / ctypes CreateProcess / ShellExecute）均捕获不到**，且对**所有** venv 启动脚本一致生效。

> 校验命令：`(Get-Item venv\Scripts\python.exe).VersionInfo.OriginalFilename` 应返回 `python.exe`（InternalName=Python Console）；若返回 `py.exe` 即为故障。

## 3. 排除过程（关键证据）
1. **A/B 实验（干净环境）**：`unset PYTHONPATH / CODEBUDDY_SESSION_ID / PL5_SPAWN_PROBE` 后启动 `pl5_keepalive.py`，克隆体**依然出现** → 排除 WorkBuddy shim、SESSION_ID、诊断用 `sitecustomize` 探针为诱因。
2. **广义 spawn 探针**（`scripts/deploy/_probe_general.py`，对所有 spawn API 打调用栈）：日志显示**零** spawn 调用 → 确认非 Python 层 spawn。
3. **`venv python -c` 父进程消失** + **哈希比对**（venv exe `3638CD6A…` ≠ 系统 `python.exe` `805FD296…`）→ 锁定 venv exe 是 py.exe 包装而非解释器副本。

## 4. 修复
- 备份损坏 launcher exe → `backups/venv_exe_broken_20260720_174752/`
- 用真实解释器覆盖：
  - `C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe` → `venv\Scripts\python.exe`
  - 同上 `pythonw.exe` → `venv\Scripts\pythonw.exe`
- 校验：`sys.prefix = F:\PL5\venv`，`base_prefix = …Python312`，`pandas 2.3.3 / sklearn 1.8.0 / numpy 2.4.4` 均从 `venv\Lib\site-packages` 导入正常。

## 5. 端到端验证
启动 `pl5_launcher.py` 后进程树：
```
PID=38544 [venv python] F:\PL5\monitor\pl5_keepalive.py
PID=78184 [venv python] F:\PL5\pl5_daily.py schedule --once
PID=93680 [venv python] F:\PL5\monitor\pl5_guard.py
```
实例计数：`pl5_keepalive.py:1  pl5_guard.py:1  pl5_daily.py:1`；**无任何系统 Python 克隆体**。系统现已以单实例运行优化版（14 步日循环执行中）。

## 6. 关联清理
- 删除诊断残留：`venv/Lib/site-packages/sitecustomize.py`（PL5 探针）、`logs/_spawn_probe*.log`、`_probe_general.log`、`_exe_check.txt`、`_wmi_capture.log`、`scripts/deploy/_probe_spawn.py`、`_probe_general.py`、`scripts/_wmi_capture.ps1`。
- 启动脚本版本号对齐：`start.bat`、`start_pl5_reliable.bat` 的 `V11.0` → `V10.3`（与 `main.py` / `start_daemon.bat` 一致）。

## 7. 遗留待办（非阻塞）
- 包内 `__version__` 漂移：`src/__init__.py=11.0.0`、`src/tools/__init__.py=V10.0`，与 `main.py` 的 V10.3 不一致，待确认真实版本后统一。
- `write_runtime_pids()` 接入 `scheduler.run()`（PID 文件精确停止）。
- 可选 deferred BUG B6/B7/B8。
