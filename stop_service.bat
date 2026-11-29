@echo off
chcp 65001 >nul
title PL5 服务停止器 V10.3
color 0C
cd /d "%~dp0"
rem [A10 2026-10-25] 强制项目 venv 解释器，禁止落到 PATH 上的任意 python
set "PL5_PY=%~dp0venv\Scripts\python.exe"
if not exist "%PL5_PY%" (
    echo  [FATAL] 未找到项目 venv 解释器: %PL5_PY%
    pause
    exit /b 1
)


echo.
echo ╔═══════════════════════════════════════════════════════════════════╗
echo ║                                                                       ║
echo ║       PL5排列五智能分析系统 - 服务停止程序 V3.0                        ║
echo ║       【修复V3.0】严格三重匹配，不杀外部Python进程                      ║
echo ║                                                                       ║
echo ╚═══════════════════════════════════════════════════════════════════╝
echo.

echo 正在安全停止 PL5 后台服务...
echo.

:: 停止计划任务
echo [1/4] 停止计划任务...
powershell -Command "Stop-ScheduledTask -TaskName PL5_Intelligent_System -ErrorAction SilentlyContinue" 2>nul
echo   计划任务已停止

:: 使用Python精确停止PL5进程（V3.0三重匹配模式）
echo [2/4] 精确终止PL5相关进程（V3.0安全版）...
echo   三重匹配规则：Python进程 + PL5特定标识符 + PL5项目路径
echo.

"%PL5_PY%" scripts\deploy\stop_pl5_processes.py

echo.
echo   PL5相关进程已安全终止

:: 验证（V4.0统一模式）
echo [3/4] 验证状态（V4.0统一进程识别）...
echo   验证是否还有PL5相关进程残留...

"%PL5_PY%" scripts\deploy\check_pl5_processes.py

echo [4/4] 完成
echo.
echo ╔═══════════════════════════════════════════════════════════════════╗
echo ║                                                                       ║
echo ║              PL5 服务已安全停止！                                      ║
echo ║       （V3.0三重匹配：外部Python进程不受影响）                        ║
echo ║                                                                       ║
echo ║  重新启动: start_daemon.bat 或 start_pl5_reliable.bat          ║
echo ║                                                                       ║
echo ╚═══════════════════════════════════════════════════════════════════╝
echo.
echo 停止服务完成
