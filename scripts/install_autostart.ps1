$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$VbsPath = Join-Path $ScriptDir "start_daemon.vbs"

# 1. Windows Startup Folder Shortcut (runs automatically at user sign-in)
$StartupFolder = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupFolder "AutoJobPilot24x7.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = "`"$VbsPath`""
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = "Auto Job Pilot 24/7 Background Service"
$Shortcut.Save()

Write-Host "[OK] Startup shortcut created: $ShortcutPath" -ForegroundColor Green

# 2. Windows Task Scheduler Task (AtLogOn + auto-restart on failure)
$TaskName = "AutoJobPilot_24x7"
$Action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$VbsPath`"" -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

try {
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Starts Auto Job Pilot 24/7 automatically when Windows starts" -Force | Out-Null
    Write-Host "[OK] Scheduled Task registered: $TaskName" -ForegroundColor Green
} catch {
    Write-Warning "Scheduled Task registration skipped ($($_.Exception.Message)); Startup folder shortcut is active and sufficient."
}

# Launch immediately in background
Start-Process "wscript.exe" -ArgumentList "`"$VbsPath`""
Write-Host "[OK] Auto Job Pilot 24/7 started silently! Open http://127.0.0.1:8765 in your browser." -ForegroundColor Cyan
