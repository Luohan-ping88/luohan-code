@echo off
chcp 65001 >nul
::: 【修复V10.1】使用 %~dp0 动态获取脚本所在目录，移除硬编码路径
cd /d "%~dp0"
rem [A10 2026-10-25] 强制项目 venv 解释器，禁止落到 PATH 上的任意 python
set "PL5_PY=%~dp0venv\Scripts\python.exe"
if not exist "%PL5_PY%" (
    echo  [FATAL] 未找到项目 venv 解释器: %PL5_PY%
    pause
    exit /b 1
)

echo ============================================================
echo PL5智能分析系统启动中 (V10.3)...
echo ============================================================
echo.
"%PL5_PY%" pl5_daily.py schedule --once
if %errorlevel% neq 0 (
    echo.
    echo 系统异常退出！按任意键退出...
    pause >nul
)
