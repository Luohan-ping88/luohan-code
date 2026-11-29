# PL5_PreLaunch_FreeMemory (2026-09-23 O-11 rebuilt as DAILY task)
# 22:50 主链启动前释放 IM/DuMate 内存占用（原一次性任务自 2026-08-24 起静默失效）。
Get-Process | Where-Object { $_.Name -match '^DuMate$|^dumate-|^Weixin$|^WeChat' } | Stop-Process -Force -ErrorAction SilentlyContinue
