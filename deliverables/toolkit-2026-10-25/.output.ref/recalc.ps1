$ErrorActionPreference = "Stop"
$path = "F:\PL5\deliverables\toolkit-2026-10-25\output.xlsx"
$out  = "F:\PL5\deliverables\toolkit-2026-10-25\.output.ref\recalc_report.txt"
$excel = New-Object -ComObject Excel.Application
$excel.Visible = $false
$excel.DisplayAlerts = $false
try {
    $wb = $excel.Workbooks.Open($path)
    $excel.CalculateFullRebuild()
    $excel.Calculate()
    Start-Sleep -Milliseconds 800
    $s1 = $wb.Worksheets.Item(1)
    $s2 = $wb.Worksheets.Item(2)
    $s3 = $wb.Worksheets.Item(3)
    $s4 = $wb.Worksheets.Item(4)

    $rows = @()
    $rows += "S2.B4_ctrl_visitors=" + $s2.Range("B4").Value2
    $rows += "S2.C4_trt_visitors=" + $s2.Range("C4").Value2
    $rows += "S2.B5_ctrl_conv=" + $s2.Range("B5").Value2
    $rows += "S2.C5_trt_conv=" + $s2.Range("C5").Value2
    $rows += "S2.B7_ctrl_rate=" + $s2.Range("B7").Value2
    $rows += "S2.C7_trt_rate=" + $s2.Range("C7").Value2
    $rows += "S2.D7_diff=" + $s2.Range("D7").Value2
    $rows += "S2.D8_diff_pp=" + $s2.Range("D8").Value2
    $rows += "S2.F40_total_rate=" + $s2.Range("F40").Value2
    $rows += "S3.B7_rel_lift=" + $s3.Range("B7").Value2
    $rows += "S3.B10_se=" + $s3.Range("B10").Value2
    $rows += "S3.B11_z=" + $s3.Range("B11").Value2
    $rows += "S3.B12_p=" + $s3.Range("B12").Value2
    $rows += "S3.B13_sig=" + $s3.Range("B13").Value2
    $rows += "S3.B14_ci_lo=" + $s3.Range("B14").Value2
    $rows += "S3.B15_ci_hi=" + $s3.Range("B15").Value2
    $rows += "S3.B17_concl=" + $s3.Range("B17").Value2
    $rows += "S3.B21_mde80=" + $s3.Range("B21").Value2
    $rows += "S3.B22_power=" + $s3.Range("B22").Value2
    $rows += "S3.B23_n_req=" + $s3.Range("B23").Value2
    $rows += "S3.B24_n_cur=" + $s3.Range("B24").Value2
    $rows += "S3.B25_enough=" + $s3.Range("B25").Value2
    $rows += "S3.B32_dur_diff=" + $s3.Range("B32").Value2
    $rows += "S3.B34_dur_z=" + $s3.Range("B34").Value2
    $rows += "S3.B35_dur_p=" + $s3.Range("B35").Value2
    $rows += "S3.B36_dur_verdict=" + $s3.Range("B36").Value2
    $rows += "S4.B4_advice=" + $s4.Range("B4").Value2
    $rows += "S4.B13_inc_conv=" + $s4.Range("B13").Value2
    $rows += "S4.B15_inc_month=" + $s4.Range("B15").Value2
    $rows += "S4.B16_inc_year=" + $s4.Range("B16").Value2
    $rows += "S4.B17_inc_lo=" + $s4.Range("B17").Value2
    $rows += "S4.B18_inc_hi=" + $s4.Range("B18").Value2
    $rows += "S1.A18_headline=" + $s1.Range("A18").Value2

    $errCount = 0
    foreach ($ws in $wb.Worksheets) {
        $used = $ws.UsedRange
        try {
            $found = $used.SpecialCells(-4123, 16)
            if ($found) {
                $errCount += $found.Count
                $rows += ("ERR@" + $ws.Index + ":" + $found.Address($false, $false))
            }
        } catch { }
    }
    $rows += "ERROR_CELLS=$errCount"

    $wb.Save()
    $rows -join "`r`n" | Set-Content -Path $out -Encoding UTF8
    $wb.Close($true)
    Write-Output ("DONE errors=" + $errCount)
}
finally {
    $excel.Quit()
    [System.Runtime.Interopservices.Marshal]::ReleaseComObject($excel) | Out-Null
    [GC]::Collect()
}
