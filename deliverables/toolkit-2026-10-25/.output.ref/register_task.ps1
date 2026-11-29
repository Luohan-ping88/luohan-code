$ErrorActionPreference = "Stop"
$name = "PL5_DataQualityGate"

$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($existing) {
    Write-Output "EXISTS: unregistering old definition"
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
}

$action = New-ScheduledTaskAction -Execute "F:\PL5\venv\Scripts\python.exe" `
    -Argument "scripts\data_quality_gate.py" -WorkingDirectory "F:\PL5"
$trigger = New-ScheduledTaskTrigger -Daily -At 6:25AM
$principal = New-ScheduledTaskPrincipal -UserId "Administrator" -LogonType S4U -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings `
    -Description "Data quality gate: read-only check of pl5_history, writes logs/data_quality.json" | Out-Null

$t = Get-ScheduledTask -TaskName $name
Write-Output ("REGISTERED state=" + $t.State + " action=" + $t.Actions[0].Execute + " " + $t.Actions[0].Arguments)
Write-Output ("TRIGGER " + ($t.Triggers[0].StartBoundary))
