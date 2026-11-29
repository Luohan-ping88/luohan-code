$ErrorActionPreference = "Stop"
$name = "PL5_ObservabilityCenter"
$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($existing) { Unregister-ScheduledTask -TaskName $name -Confirm:$false }

$action = New-ScheduledTaskAction -Execute "F:\PL5\venv\Scripts\python.exe" `
    -Argument "scripts\build_observability_center.py --no-rechecks" -WorkingDirectory "F:\PL5"
$trigger = New-ScheduledTaskTrigger -Daily -At 7:05AM
$principal = New-ScheduledTaskPrincipal -UserId "Administrator" -LogonType S4U -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings `
    -Description "Observability center snapshot: writes models/observability_center_state.json + daily trajectory/report" | Out-Null

$t = Get-ScheduledTask -TaskName $name
Write-Output ("REGISTERED state=" + $t.State + " trigger=" + $t.Triggers[0].StartBoundary)
