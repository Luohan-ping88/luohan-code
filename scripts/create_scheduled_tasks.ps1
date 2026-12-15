# ================================================================
# 排列五自动化系统 V5.3 - Windows 任务计划程序配置
# 以管理员身份运行 PowerShell 执行此脚本
# 用法: PowerShell -ExecutionPolicy Bypass -File scripts\create_scheduled_tasks.ps1
# ================================================================

param(
    [switch]$RemoveOnly  # 仅删除旧任务
)

$Host.UI.RawUI.WindowTitle = "PL5 V5.3 - Task Scheduler Setup"

Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  PL5 V5.3 - Windows 任务计划程序配置" -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""

# 检查管理员权限
if (-NOT ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "[FAIL] 需要以管理员身份运行" -ForegroundColor Red
    Write-Host "       请右键 PowerShell -> 以管理员身份运行" -ForegroundColor Yellow
    exit 1
}

# 自动探测项目路径（脚本所在目录的父目录）
$ProjectPath = (Split-Path -Parent $PSScriptRoot)
# [A10 2026-10-25] 优先项目 venv：原先 Get-Command python 会把 PATH 上的任意解释器
# 写进计划任务（错解释器跑生产）。venv 缺失时才回退，并显式告警。
$VenvPython = Join-Path $ProjectPath 'venv\Scripts\python.exe'
if (Test-Path $VenvPython) {
    $PythonPath = $VenvPython
} else {
    $PythonPath = (Get-Command python -ErrorAction SilentlyContinue).Source
    Write-Host "[WARN] 未找到 venv 解释器，将回退到 PATH 上的 python：$PythonPath" -ForegroundColor Yellow
}

if (-not $PythonPath) {
    Write-Host "[FAIL] 未找到 Python，请确保 Python 已加入 PATH" -ForegroundColor Red
    exit 1
}

Write-Host "  项目路径:  $ProjectPath" -ForegroundColor Green
Write-Host "  Python:    $PythonPath"  -ForegroundColor Green
Write-Host ""

$TaskNamePrefix = "PL5_"

# ----------------------------------------------------------------
# 1. 清理旧任务
# ----------------------------------------------------------------
Write-Host "[1/3] 清理旧任务..." -ForegroundColor Yellow
$allTaskNames = @(
    "${TaskNamePrefix}DataFetch",
    "${TaskNamePrefix}Evaluate",
    "${TaskNamePrefix}Optimize",
    "${TaskNamePrefix}Train",
    "${TaskNamePrefix}SendReport",
    "${TaskNamePrefix}Monitor",
    "${TaskNamePrefix}Watchdog"
)
foreach ($tn in $allTaskNames) {
    if (Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $tn -Confirm:$false | Out-Null
        Write-Host "    Removed: $tn" -ForegroundColor Gray
    }
}
Write-Host "  [OK] 旧任务清理完成" -ForegroundColor Green
Write-Host ""

if ($RemoveOnly) {
    Write-Host "  --RemoveOnly 模式，清理完成退出" -ForegroundColor Yellow
    exit 0
}

# ----------------------------------------------------------------
# 2. 定义任务列表
# ----------------------------------------------------------------
# 【优化】统一时间配置，与 auto_scheduler_v8.py 保持一致
# 确保唤醒功能覆盖所有关键任务时间点
#
# 【2026-10-14 修复】唤醒 vs 执行的参数口径：
#   本表的 14 个任务按语义分两类——
#   ① 真实执行（--task fetch/evaluate/optimize/train/send_report）：这 5 个在 argparse
#      choices 内，单任务模式会真正跑一次该任务（受 run-lock/任务互斥保护，主链在跑时自动中止）；
#   ② 纯唤醒（--wake-only）：其余 9 个（增量训练×3/首次预测验证/深度策略优化/预测预生成/
#      最终预测/最终预测验证/售前预测）**只负责唤醒机器**，任务本体由内部依赖链与续跑逻辑
#      驱动。此前这 9 个写成 `--task <config 任务名>`，而 --task 的 choices 只有 5 个值
#      ⇒ 每次触发都以 argparse SystemExit(2) 收场，计划任务历史里长期是"失败"噪声
#      （真故障被淹没）。注意：**不要**把这里改成 `--manual-task <任务名>`——那会绕过
#      "本周期已完成即跳过"的续跑语义，在白天重复触发训练/优化（历史 OOM/假死诱因）。
$tasks = @(
    @{
        Name        = "${TaskNamePrefix}DailyCycle"
        # 【2026-11-14】原为 23:16 + `pl5_daily.py schedule --once`：该动作绕过 22:45 审计门 /
        # 重启配额 / 内存下限 / 双拉锁，只能靠 Disabled 防误触发（任务表长期 267011）。
        # 改为幂等兜底入口，复用 guard._maybe_restart 的全部护栏；主链在跑或本周期已完成则空转退出。
        # ⛔ 不要再改回直连 pl5_daily.py：重装任务表会把今日的修复静默回滚。
        Description = "PL5 - 周期启动幂等兜底 (23:20; 复用 guard 护栏，不新增启动逻辑)"
        Time        = "23:20"
        Argument    = "scripts\ensure_cycle_launch.py"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}DataFetch"
        # 【2026-12-15 数学理论阶段】唤醒锚点由 23:01 提前到 23:00：机器先醒，
        # 主链仍在既有 23:01 周期锚点（CYCLE_BOUNDARY，受审计门/配额/guard 护栏锁定）
        # 由 guard/sentinel 幂等拉起；拉起后**第一个**执行的是 math_theory（1–2h），
        # 随后才是 data_fetch/训练/预测。本任务仍为 --wake-only，不执行任何任务。
        Description = "PL5 - 唤醒占位 (23:00; 数学理论阶段起跑，实际执行由 PL5_DailyCycle 统一负责)"
        Time        = "23:00"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}Evaluate"
        Description = "PL5 - 唤醒占位 (23:16; 实际执行由 PL5_DailyCycle 统一负责)"
        Time        = "23:16"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}Optimize"
        Description = "PL5 - 唤醒占位 (03:31; 实际执行由 PL5_DailyCycle 统一负责)"
        Time        = "03:31"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}Train"
        Description = "PL5 - 唤醒占位 (05:01; 实际执行由 PL5_DailyCycle 统一负责)"
        Time        = "05:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}IncrementalTrain"
        Description = "PL5 - 上午增量训练 (09:01)"
        Time        = "09:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}FirstPrediction"
        Description = "PL5 - 首次预测验证 (11:01)"
        Time        = "11:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}NoonTrain"
        Description = "PL5 - 中午增量训练 (13:01)"
        Time        = "13:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}AfternoonTrain"
        Description = "PL5 - 下午增量训练 (15:01)"
        Time        = "15:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}DeepOptimize"
        Description = "PL5 - 深度策略优化 (17:01)"
        Time        = "17:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}PredictionPreview"
        Description = "PL5 - 预测预生成 (18:01)"
        Time        = "18:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}FinalPrediction"
        Description = "PL5 - 最终预测 (19:01)"
        Time        = "19:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}FinalVerification"
        Description = "PL5 - 最终预测验证 (20:01)"
        Time        = "20:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}PreSalePrediction"
        Description = "PL5 - 售前最终预测 (21:01)"
        Time        = "21:01"
        Argument    = "-m src.app.auto_scheduler_v8 --wake-only"
        WakeToRun   = $true
    },
    @{
        Name        = "${TaskNamePrefix}SendReport"
        Description = "PL5 - 发送训练报告 (21:16)"
        Time        = "21:16"
        Argument    = "-m src.app.auto_scheduler_v8 --task send_report"
        WakeToRun   = $true
    }
)

# ----------------------------------------------------------------
# 3. 创建定时任务
# ----------------------------------------------------------------
Write-Host "[2/3] 创建定时任务..." -ForegroundColor Yellow
$ok = 0; $fail = 0

foreach ($task in $tasks) {
    $trigger  = New-ScheduledTaskTrigger -Daily -At $task.Time
    $action   = New-ScheduledTaskAction  -Execute $PythonPath `
                    -Argument $task.Argument `
                    -WorkingDirectory $ProjectPath
    $settings = New-ScheduledTaskSettingsSet `
                    -WakeToRun:$task.WakeToRun `
                    -StartWhenAvailable `
                    -RunOnlyIfNetworkAvailable:$false `
                    -DontStopOnIdleEnd `
                    -AllowStartIfOnBatteries `
                    -DontStopIfGoingOnBatteries `
                    -ExecutionTimeLimit (New-TimeSpan -Hours 18)

    try {
        Register-ScheduledTask `
            -TaskName    $task.Name `
            -Description $task.Description `
            -Trigger     $trigger `
            -Action      $action `
            -Settings    $settings `
            -RunLevel    Highest `
            -Force | Out-Null
        Write-Host ("    [OK]  {0,-35} [{1}] (Wake={2})" -f $task.Name, $task.Time, $task.WakeToRun) -ForegroundColor Green
        $ok++
    } catch {
        Write-Host ("    [FAIL] {0} - {1}" -f $task.Name, $_.Exception.Message) -ForegroundColor Red
        $fail++
    }
}

# ----------------------------------------------------------------
# 4. 系统监控守护任务（开机自启，每30分钟刷新一次状态文件）
# ----------------------------------------------------------------
Write-Host ""
Write-Host "[3/3] 创建系统监控守护任务..." -ForegroundColor Yellow

# 开机自启：启动 perfect_monitor
$monTrigger  = New-ScheduledTaskTrigger -AtStartup
$monAction   = New-ScheduledTaskAction  -Execute $PythonPath `
                   -Argument "monitor\perfect_monitor.py --save-report" `
                   -WorkingDirectory $ProjectPath
$monSettings = New-ScheduledTaskSettingsSet `
                   -StartWhenAvailable `
                   -DontStopOnIdleEnd `
                   -AllowStartIfOnBatteries `
                   -ExecutionTimeLimit (New-TimeSpan -Days 365)
try {
    Register-ScheduledTask `
        -TaskName    "${TaskNamePrefix}Monitor" `
        -Description "PL5 - 系统监控守护进程 (开机自启)" `
        -Trigger     $monTrigger `
        -Action      $monAction `
        -Settings    $monSettings `
        -RunLevel    Highest `
        -Force | Out-Null
    Write-Host "    [OK]  ${TaskNamePrefix}Monitor (开机自启)" -ForegroundColor Green
    $ok++
} catch {
    Write-Host ("    [FAIL] ${TaskNamePrefix}Monitor - {0}" -f $_.Exception.Message) -ForegroundColor Red
    $fail++
}

# 【B2-1.2 2026-10-25】watchdog.ps1 已归档至 _archive/auto_20261025/，此处不再创建
# PL5_Watchdog 任务。自愈职责由常驻 pl5_guard.py（+ cycle_sentinel）承担：旧 watchdog
# 的进程名表不含 guard/keepalive/daily，恒判「未运行」并重复拉链（B2 方案一 1.2 依据）。
# 注意：上方清理列表保留 ${TaskNamePrefix}Watchdog，--RemoveOnly 仍可移除历史残留任务。

# ----------------------------------------------------------------
# 汇总
# ----------------------------------------------------------------
Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ("  任务创建完成: {0} 成功, {1} 失败" -f $ok, $fail) -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "  已注册任务（与系统内部调度保持一致）:" -ForegroundColor Green
Write-Host "    23:00  唤醒→数学理论阶段(1–2h)   (WakeToRun=True)"  -ForegroundColor White
Write-Host "    23:16  评估预测准确性          (WakeToRun=True)"  -ForegroundColor White
Write-Host "    03:31  策略优化学习            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    05:01  深度学习训练            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    09:01  上午增量训练            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    11:01  首次预测验证            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    13:01  中午增量训练            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    15:01  下午增量训练            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    17:01  深度策略优化            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    18:01  预测预生成              (WakeToRun=True)"  -ForegroundColor White
Write-Host "    19:01  最终预测                (WakeToRun=True)"  -ForegroundColor White
Write-Host "    20:01  最终预测验证            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    21:01  售前最终预测            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    21:16  发送训练报告            (WakeToRun=True)"  -ForegroundColor White
Write-Host "    开机   监控守护进程"                    -ForegroundColor White
Write-Host "    (Watchdog 已退役：自愈由常驻 pl5_guard.py 承担, B2-1.2)" -ForegroundColor DarkGray
Write-Host ""
Write-Host "  重要提示:" -ForegroundColor Yellow
Write-Host "    1. 确保电脑连接电源（笔记本必须插电）" -ForegroundColor Yellow
Write-Host "    2. BIOS 中启用 Wake on Timer / RTC Wake" -ForegroundColor Yellow
Write-Host "    3. 运行 scripts\setup_wake_timers.bat 配置电源选项" -ForegroundColor Yellow
Write-Host ""
Write-Host "  查看任务: 任务计划程序 -> 任务计划程序库" -ForegroundColor Cyan
Write-Host ""

if ($fail -gt 0) { exit 1 } else { exit 0 }
