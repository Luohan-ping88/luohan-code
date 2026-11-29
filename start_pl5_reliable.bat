@echo off
chcp 65001 >nul
::: 【修复V10.1】使用 %~dp0 动态获取脚本所在目录，移除硬编码路径
cd /d "%~dp0"
rem [A10 2026-10-25] 强制项目 venv 解释器，禁止落到 PATH 上的任意 python
set "PL5_PY=%~dp0venv\Scripts\python.exe"
set "PL5_PYW=%~dp0venv\Scripts\pythonw.exe"
if not exist "%PL5_PY%" (
    echo  [FATAL] 未找到项目 venv 解释器: %PL5_PY%
    pause
    exit /b 1
)


echo ============================================================
echo 启动 PL5 智能分析系统 (V10.3)...
echo ============================================================
echo.

rem 使用 pythonw 后台运行
echo 系统正在启动，请稍候...
"%PL5_PYW%" pl5_daily.py schedule --once

echo.
echo ============================================================
echo 系统已启动！
echo 请不要关闭此窗口
echo ============================================================
echo.
echo 按任意键退出...
pause >nul
