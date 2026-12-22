# Create (or replace) the two Windows scheduled tasks that run the weekly update from this repository.
# Same settings as the original machine:
#   "IndustryRadar Weekly Update"   Monday 07:00, wakes the computer, starts late if the computer was off, 12-hour limit
#   "IndustryRadar Weekly Catch-up" 10 minutes after log on + daily 12:30, runs weekly_update.ps1 -Resume (finishes an
#                                   interrupted week; exits at once when the week is complete)
# Both run as the current user, only while logged on (interactive), normal privileges; one instance at a time; on battery too.
# Usage (normal PowerShell window, no admin needed):  powershell -ExecutionPolicy Bypass -File ops\install_tasks.ps1
#        -Remove   deletes both tasks.   ASCII only (Windows PowerShell 5.1).
param([switch]$Remove, [string]$Prefix = "IndustryRadar")
$ErrorActionPreference = "Stop"
$Main = "$Prefix Weekly Update"
$Catch = "$Prefix Weekly Catch-up"
if ($Remove) {
  foreach ($n in $Main, $Catch) { if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $n -Confirm:$false; Write-Host "removed $n" } }
  exit 0
}
$Root = Split-Path -Parent $PSScriptRoot
$Script = Join-Path $PSScriptRoot "weekly_update.ps1"
if (-not (Test-Path (Join-Path $PSScriptRoot "local.json"))) { Write-Host "ABORT: create ops\local.json first (copy ops\local.example.json)"; exit 1 }
$User = "$env:USERDOMAIN\$env:USERNAME"
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
function Act([string]$extra) {
  New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $Root `
    -Argument ("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Script`"" + $extra)
}
function Sets([bool]$wake) {
  $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 12) -StartWhenAvailable -MultipleInstances IgnoreNew `
         -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  $s.WakeToRun = $wake
  return $s
}
$tw = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At "07:00"
Register-ScheduledTask -TaskName $Main -Action (Act "") -Trigger $tw -Settings (Sets $true) -Principal $Principal -Force | Out-Null
$tl = New-ScheduledTaskTrigger -AtLogOn -User $User
$tl.Delay = "PT10M"
$td = New-ScheduledTaskTrigger -Daily -At "12:30"
Register-ScheduledTask -TaskName $Catch -Action (Act " -Resume") -Trigger @($tl, $td) -Settings (Sets $false) -Principal $Principal -Force | Out-Null
foreach ($n in $Main, $Catch) {
  $i = Get-ScheduledTask -TaskName $n | Get-ScheduledTaskInfo
  Write-Host ("{0}: next run {1}" -f $n, $i.NextRunTime)
}
Write-Host "tasks run: $Script"
