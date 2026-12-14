<#
 Start Intruder Guard automatically when you sign in to Windows (hidden, no window), restart it if it stops.
   powershell -ExecutionPolicy Bypass -File tools\install_autostart.ps1            # install
   powershell -ExecutionPolicy Bypass -File tools\install_autostart.ps1 -Remove    # uninstall
#>
param([switch]$Remove)
$name = "IntruderGuard"
if ($Remove) { Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue; "removed"; return }
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$py = (Get-Command python.exe).Source
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = $py }
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$root\tools\run_service.py`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Intruder Guard service + public link (tools/run_service.py)" -Force | Out-Null
"installed: starts at every sign-in. Start it now with:  Start-ScheduledTask -TaskName $name"
