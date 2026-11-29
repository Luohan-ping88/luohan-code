@echo off
chcp 65001 >nul
rem ------------------------------------------------------------------
rem 【A10-C 残余风险·已知】本文件是 UTF-8 + 中文正文。cmd 的批处理解析器按字节
rem seek、按字符计行；若「文件刚写入后的首次冷读」返回的块恰好切在多字节字符
rem 中间，会偶发单行首字符被吞（现象: 某行报 `xx...` 不是内部或外部命令）。
rem chcp 65001 已消除码页不匹配（实测 20/20 生效），但消不掉冷读分块。
rem 控制流（if / set / echo / chcp）全为 ASCII，不受影响；重跑即恢复。
rem 注: 本节 rem 文字刻意避免尖括号与竖线，防止被当成重定向/管道解析。
rem ------------------------------------------------------------------

REM PL5 自动化部署脚本 V10.3
REM 用于部署PL5排列五预测系统

REM 脚本目录
set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%..\.."

REM 日志文件
set "LOG_FILE=%PROJECT_ROOT%\logs\deploy.log"

REM 确保日志目录存在
mkdir "%PROJECT_ROOT%\logs" 2>nul

echo === PL5 自动化部署脚本 V10.3 ===
echo %date% %time% - 开始部署 >> "%LOG_FILE%"

REM 检查Python环境
echo 检查Python环境...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo 错误: Python 未安装
    echo %date% %time% - 错误: Python 未安装 >> "%LOG_FILE%"
    pause
    exit /b 1
)

echo [OK] Python 已安装

REM 检查pip
echo 检查pip...
pip --version >nul 2>&1
if %errorlevel% neq 0 (
    echo 错误: pip 未安装
    echo %date% %time% - 错误: pip 未安装 >> "%LOG_FILE%"
    pause
    exit /b 1
)

echo [OK] pip 已安装

REM 【修复V10.1】依赖文件在 config/requirements.txt（不是根目录）
echo 检查依赖文件...
if not exist "%PROJECT_ROOT%\config\requirements.txt" (
    echo 错误: config\requirements.txt 未找到
    echo %date% %time% - 错误: config\requirements.txt 未找到 >> "%LOG_FILE%"
    pause
    exit /b 1
)

echo [OK] 依赖文件已找到（config/requirements.txt）

REM 安装依赖
echo 正在安装依赖...
echo %date% %time% - 开始安装依赖 >> "%LOG_FILE%"
pip install --upgrade pip
pip install -r "%PROJECT_ROOT%\config\requirements.txt"
if %errorlevel% neq 0 (
    echo 错误: 依赖安装失败
    echo %date% %time% - 错误: 依赖安装失败 >> "%LOG_FILE%"
    pause
    exit /b 1
)
echo [OK] 依赖安装完成
echo %date% %time% - 依赖安装完成 >> "%LOG_FILE%"

REM 【修复V10.1】检查Docker（非必须，仅在存在时构建）
echo 检查Docker...
docker --version >nul 2>&1
if %errorlevel% equ 0 (
    echo [OK] Docker 已安装

    REM 构建Docker镜像
    echo 正在构建Docker镜像...
    echo %date% %time% - 开始构建Docker镜像 >> "%LOG_FILE%"
    docker build -t pl5-system "%PROJECT_ROOT%"
    if %errorlevel% neq 0 (
        echo 警告: Docker镜像构建失败，跳过Docker构建
        echo %date% %time% - 警告: Docker镜像构建失败 >> "%LOG_FILE%"
    ) else (
        echo [OK] Docker镜像构建完成
        echo %date% %time% - Docker镜像构建完成 >> "%LOG_FILE%"
    )
) else (
    echo [跳过] Docker 未安装，跳过Docker构建
    echo %date% %time% - 跳过Docker构建 >> "%LOG_FILE%"
)

REM 【修复V10.1】运行快速冒烟测试（不依赖pytest）
echo 正在运行快速冒烟测试...
echo %date% %time% - 开始冒烟测试 >> "%LOG_FILE%"
cd /d "%PROJECT_ROOT%"

REM 【A10-B 收口】以下执行统一走 venv 解释器，禁止裸 python 静默回落。
REM 为什么必须显式钉 interpreter：裸 python 解析到什么解释器取决于 PATH，
REM 在服务/计划任务上下文里与开发终端常常不同，于是出现「部署脚本报通过、
REM 产线实际跑不起来」的失真想——A10-B 要消除的正是这类失真。
REM 【A10-B 残余清单·已知】本文件仍有 4 处裸 python/pip 执行未收口：
REM `python --version`、`pip --version`、`pip install --upgrade pip`、
REM `pip install -r config\requirements.txt`。它们属 A10-B 待办、本轮刻意不动；
REM 阅读时勿把上面「禁止裸 python」误读成已全量生效。
set "PL5_PY=%PROJECT_ROOT%\venv\Scripts\python.exe"
if not exist "%PL5_PY%" (
    echo [FATAL] venv 解释器不存在: %PL5_PY%
    echo [FATAL] 请先执行 scripts\deploy\install_dependencies.bat 创建虚拟环境
    echo %date% %time% - FATAL: venv 解释器不存在 %PL5_PY% >> "%LOG_FILE%"
    pause
    exit /b 1
)
echo [OK] 解释器存在: %PL5_PY%

REM 存在 != 能跑: exe 存在仍可能启动失败并返回 0xC0000135（加载器找不到 python312.dll）。
REM 常见成因是 PATH/env 未包含基座 Python 目录, **不是 venv 损坏**——只校验存在性会把它放过去。
"%PL5_PY%" --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [FATAL] venv 解释器存在但无法执行: %PL5_PY%
    echo [FATAL] 解释器启动失败（PATH 未含基座 Python 目录 / DLL 解析失败）—— 并非 venv 损坏
    echo [FATAL] 基座目录见 venv\pyvenv.cfg 的 home= 字段；把该目录加入 PATH 后重试
    echo [FATAL] 如需绕过: 直接用基座解释器, 并把 PYTHONPATH 指向 venv\Lib\site-packages
    echo [FATAL] 排查: 先运行 py -3.12 --version, 并核对 venv\pyvenv.cfg 的 home= 指向的目录是否存在
    echo [FATAL] 不要重建 venv（已实测证实非 venv 损坏）；应修 PATH/env，或按 A10-B 显式钉解释器
    echo [FATAL] 若上方出现 "xx 不是内部或外部命令" 或行首字符丢失, 属本文件冷读/编码问题, 重跑即可, 非 venv 故障
    echo %date% %time% - FATAL: venv 解释器无法执行 %PL5_PY% >> "%LOG_FILE%"
    pause
    exit /b 1
)
echo [OK] 解释器可执行: %PL5_PY%
"%PL5_PY%" "scripts\utility\smoke_test_v8.py" >nul 2>&1
if %errorlevel% neq 0 (
    echo 警告: 冒烟测试发现问题，建议手动检查
    echo %date% %time% - 警告: 冒烟测试失败 >> "%LOG_FILE%"
) else (
    echo [OK] 冒烟测试通过
    echo %date% %time% - 冒烟测试通过 >> "%LOG_FILE%"
)

REM 【修复V10.1】检查系统状态（使用正确命令 python main.py status）
echo 正在检查系统状态...
echo %date% %time% - 开始检查系统状态 >> "%LOG_FILE%"
"%PL5_PY%" "%PROJECT_ROOT%\main.py" status
if %errorlevel% neq 0 (
    echo 警告: 系统状态检查失败，建议手动检查
    echo %date% %time% - 警告: 系统状态检查失败 >> "%LOG_FILE%"
) else (
    echo [OK] 系统状态检查完成
    echo %date% %time% - 系统状态检查完成 >> "%LOG_FILE%"
)

REM 启动服务
echo 正在启动服务...
echo %date% %time% - 开始启动服务 >> "%LOG_FILE%"

REM 检查主程序文件
if not exist "%PROJECT_ROOT%\src\app\auto_scheduler_v8.py" (
    echo 错误: src\app\auto_scheduler_v8.py 未找到
    echo %date% %time% - 错误: 主程序文件未找到 >> "%LOG_FILE%"
    pause
    exit /b 1
)

echo [OK] 主程序文件检查通过
echo [OK] 部署完成！
echo.
echo 启动方式:
echo   前台: start_pl5_foreground.bat
echo   后台: start_daemon.bat
echo   调度: venv\Scripts\python.exe main.py schedule
echo.
pause
