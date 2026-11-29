@echo off
chcp 936 > nul
cd /d "%~dp0"

rem ============================================================
rem  A10-A 加固（2026-10-25）：强制项目 venv 解释器
rem  原版 5 处裸解释器调用 + 1 处裸 pip：双击时若 PATH 上是其他解释器
rem  （系统 3.12 / 托管 3.13），会用错环境跑生产、并可能装错依赖。
rem  [!] 禁止回退到系统 python；找不到 venv 直接报错退出。
rem ============================================================
set "PL5_PY=%~dp0venv\Scripts\python.exe"
if not exist "%PL5_PY%" (
    echo   [FATAL] 未找到项目虚拟环境解释器:
    echo           %PL5_PY%
    echo   请确认仓库完整且 venv 未被移动；禁止回退到系统 python。
    pause
    exit /b 1
)

echo ====================================
echo   PL5 系统部署启动 V10.3
echo ====================================
echo.

echo [1/4] 检查Python环境...
"%PL5_PY%" --version > nul 2>&1
if %errorlevel% neq 0 (
    echo   [FATAL] venv 解释器无法执行: %PL5_PY%
    echo   [FATAL] 解释器启动失败（PATH 未含基座 Python 目录 / DLL 解析失败）—— 并非 venv 损坏
    echo   基座目录见 venv\pyvenv.cfg 的 home= 字段，把该目录加入 PATH 后重试
    echo   绕过方式：基座 python.exe 加 PYTHONPATH=venv\Lib\site-packages
    echo   若上方出现"xx 不是内部或外部命令"或行首字符丢失，属本文件冷读/编码问题，重跑即可，非 venv 故障
    pause
    exit /b 1
)
echo   [OK] Python环境正常 (%PL5_PY%)

echo.
echo [2/4] 检查依赖...
"%PL5_PY%" -c "import fastapi, uvicorn, numpy, pandas" > nul 2>&1
if %errorlevel% neq 0 (
    echo   [WARN] 部分依赖缺失
    echo   正在用 venv 安装依赖（禁止裸 pip，避免污染其他环境）...
    "%PL5_PY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo   [FATAL] 依赖安装失败，请手动排查后重试。
        pause
        exit /b 1
    )
    if not errorlevel 0 (
        echo   [FATAL] 依赖安装失败：命令未能启动或退出码为负，请检查解释器与 PATH/env。
        pause
        exit /b 1
    )
)
echo   [OK] 依赖检查完成

echo.
echo [3/4] 验证核心模块...
"%PL5_PY%" -c "from src.core.models.enhanced_predictor import EnhancedPL5Predictor; print('  核心模块验证通过')"
if %errorlevel% neq 0 (
    echo   [FATAL] 核心模块导入失败，已中止（不带病启动）。
    pause
    exit /b 1
)
echo   [OK] 模块验证完成

echo.
echo [4/4] 启动系统...
echo.
echo 请选择启动方式:
echo   1. 启动API服务 (Web接口)
echo   2. 启动完整系统 (定时调度)
echo   3. 退出
echo.

set /p choice=请选择 (1-3): 

if "%choice%"=="1" (
    echo.
    echo 启动API服务...
    "%PL5_PY%" src/ai/api.py
) else if "%choice%"=="2" (
    echo.
    echo 启动完整系统（日循环单次执行）...
    "%PL5_PY%" pl5_daily.py schedule --once
) else (
    echo.
    echo 退出
)

pause
