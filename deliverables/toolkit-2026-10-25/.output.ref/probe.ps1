$ErrorActionPreference = "Continue"
$path = "F:\PL5\deliverables\toolkit-2026-10-25\output.xlsx"
$out  = "F:\PL5\deliverables\toolkit-2026-10-25\.output.ref\recalc_report.txt"
$log  = "F:\PL5\deliverables\toolkit-2026-10-25\.output.ref\recalc_err.txt"
$errs = @()
$excel = $null
$wb = $null
try {
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.AutomationSecurity = 3
    Write-Output "excel version: $($excel.Version)"
    $wb = $excel.Workbooks.Open($path, 0, $false)
    Write-Output "sheets: $($wb.Worksheets.Count)"
    $null = $excel.CalculateFullRebuild()
    $null = $excel.Calculate()
    Start-Sleep -Milliseconds 500
    $s3 = $wb.Worksheets.Item(3)
    Write-Output ("p=" + $s3.Range("B12").Value2)
    Write-Output ("sig=" + $s3.Range("B13").Value2)
    Write-Output ("advice=" + $wb.Worksheets.Item(4).Range("B4").Value2)
    $wb.Save()
    Write-Output "saved"
}
catch {
    $errs += ("OPEN/RECALC: " + $_.Exception.Message)
}
if ($wb) { try { $wb.Close($true) } catch { $errs += ("CLOSE: " + $_.Exception.Message) } }
if ($excel) { try { $excel.Quit() } catch { $errs += ("QUIT: " + $_.Exception.Message) } }
[GC]::Collect()
$errs -join "`r`n" | Set-Content -Path $log -Encoding UTF8
Write-Output ("ERRCOUNT=" + $errs.Count)
