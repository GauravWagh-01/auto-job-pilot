$StartupFolder = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupFolder "AutoJobPilot24x7.lnk"

if (Test-Path $ShortcutPath) {
    Remove-Item $ShortcutPath -Force
    Write-Host "[OK] Removed Startup shortcut: $ShortcutPath" -ForegroundColor Yellow
}

try {
    Unregister-ScheduledTask -TaskName "AutoJobPilot_24x7" -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "[OK] Removed Scheduled Task: AutoJobPilot_24x7" -ForegroundColor Yellow
} catch {}

Get-Process pythonw -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Write-Host "[OK] Auto Job Pilot auto-start uninstalled." -ForegroundColor Green
