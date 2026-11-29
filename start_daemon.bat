@echo off
chcp 65001 >nul
title PL5后台启动器 V10.3
color 0A

echo.
echo  ============================================
echo    PL5智能分析系统 - 后台守护进程启动器
echo    (关闭窗口后系统继续运行)
echo  ============================================
echo.

::: 设置工作目录
cd /d "%~dp0"
rem [A10 2026-10-25] 强制项目 venv 解释器，禁止落到 PATH 上的任意 python
set "PL5_PY=%~dp0venv\Scripts\python.exe"
if not exist "%PL5_PY%" (
    echo  [FATAL] 未找到项目 venv 解释器: %PL5_PY%
    pause
    exit /b 1
)

echo  [工作目录] %CD%
echo.

::: 【V4.0】使用统一进程识别检查是否已有PL5实例在运行（杜绝子串误杀）
echo  [检查] 检查是否已有PL5实例在运行...

"%PL5_PY%" scripts\deploy\check_pl5_processes.py

if %errorlevel% equ 1 (
    echo.
    set /p confirm="是否继续启动? (y/N): "
    if /I not "%confirm%"=="y" (
        echo  已取消启动
        pause
        exit /b 1
    )
)

::: 查找pythonw.exe（动态获取，避免硬编码路径）
rem [A10 2026-10-25] 锁定 venv 的 pythonw.exe（原先 where pythonw.exe 会命中任意环境）
set "PYTHONW=%~dp0venv\Scripts\pythonw.exe"
if not exist "%PYTHONW%" set "PYTHONW=%PL5_PY%"
if not exist "%PYTHONW%" (
    echo  [FATAL] 未找到 venv 解释器
    pause
    exit /b 1
)

echo  [Python] %PYTHONW%
echo.

::: 【修复V10.1】增加监控文件存在性检查，防止静默失败
::: 【审计修复2026-08-31】统一使用隐身包装器 pl5_keepalive.py / pl5_guard.py，
::: 与 pl5_launcher.py 生产入口保持一致，避免被 E:\pailiewu-01 进程扫描器误杀
if not exist "monitor\pl5_keepalive.py" (
    echo  [警告] monitor\pl5_keepalive.py 不存在，将跳过防睡眠保护
)
if not exist "monitor\pl5_guard.py" (
    echo  [警告] monitor\pl5_guard.py 不存在，将跳过系统监控
)
echo.

::: 启动防睡眠保护（后台）- 使用隐身包装器
echo  [1/3] 启动防睡眠保护...
if exist "monitor\pl5_keepalive.py" (
    start /min "" "%PYTHONW%" monitor\pl5_keepalive.py
    timeout /t 1 >nul
    echo  [OK] 防睡眠保护已启动
) else (
    echo  [跳过] 防睡眠保护未启动（文件不存在）
)
echo.

::: 启动系统监控（后台）- 使用隐身包装器
echo  [2/3] 启动系统监控服务...
if exist "monitor\pl5_guard.py" (
    start /min "" "%PYTHONW%" monitor\pl5_guard.py
    timeout /t 1 >nul
    echo  [OK] 监控服务已启动
) else (
    echo  [跳过] 系统监控未启动（文件不存在）
)
echo.

::: 启动主调度器（使用pythonw - 无窗口后台运行）
echo  [3/3] 启动主调度器（日循环单次执行模式）...
echo.
echo  日循环流程（run_full_pipeline 16步顺序执行）:
echo    data_fetch -> reconcile_archive -> evaluation -> optimization
echo    -> training -> self_evolve -> incremental_training
echo    -> first/second/third_prediction_verification
echo    -> deep_strategy_optimization -> prediction_preview
echo    -> final_prediction -> final_prediction_verification
echo    -> pre_sale_prediction -> send_report
echo.
echo  正在启动守护进程...
echo.

::: 【审计修复2026-08-31】统一使用 pl5_daily.py 隐身入口（与 pl5_launcher.py 一致）
::: 原路径 pythonw -m src.app.auto_scheduler_v8 调用 scheduler.run()，该方法依赖
::: 已标记为 DEAD-CODE 的 setup_schedule()/check_intelligent_scheduling()，实际不工作。
start /B "" "%PYTHONW%" pl5_daily.py schedule --once

timeout /t 3 >nul

::: 【V4.0】验证进程启动成功（统一进程识别，--expect-running）
timeout /t 3 >nul

"%PL5_PY%" scripts\deploy\check_pl5_processes.py --expect-running

if %errorlevel% equ 0 (
    echo.
    echo  ============================================
    echo   [OK] 守护进程启动成功！
    echo  ============================================
    echo.
    echo   系统已在后台运行，可以安全关闭此窗口
    echo.
    echo   查看状态: type logs\scheduler_v8_status.json
echo   查看日志: type logs\pl5_system.log
echo   停止系统: stop_service.bat
    echo.
) else (
    echo  [错误] 守护进程启动失败，请检查日志
)

echo.
echo  按任意键关闭此窗口（系统将继续在后台运行）...
pause >nul
