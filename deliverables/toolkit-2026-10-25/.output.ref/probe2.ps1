$path = "F:\PL5\deliverables\toolkit-2026-10-25\output.xlsx"
$excel = New-Object -ComObject Excel.Application
$excel.Visible = $false
$excel.DisplayAlerts = $false
Start-Sleep -Milliseconds 500
Write-Output ("PV windows: " + $excel.ProtectedViewWindows.Count)
Write-Output ("Workbooks before: " + $excel.Workbooks.Count)
$wb = $excel.Workbooks.Open($path)
Start-Sleep -Milliseconds 1500
Write-Output ("wb name: [" + $wb.Name + "]")
Write-Output ("wb fullname: [" + $wb.FullName + "]")
Write-Output ("sheets: " + $wb.Sheets.Count)
Write-Output ("readonly: " + $wb.ReadOnly)
$wb.Close($false)
$excel.Quit()
[GC]::Collect()
