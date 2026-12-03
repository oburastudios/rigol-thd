<#
  Start the rigol-thd web interface automatically on Windows.

  Windows has no systemd; the equivalent is a scheduled task.  This script
  registers one that runs the web interface and restarts it if it stops.

  Run it in PowerShell from the folder you unpacked rigol-thd into:

      powershell -ExecutionPolicy Bypass -File deploy\windows\install_task.ps1

  Options:
      -Port 8080            port to listen on (default 8080)
      -Bind 127.0.0.1       0.0.0.0 to allow access from the network
      -Scope 192.168.1.50   connect to this instrument at start-up
      -AtStartup            run at boot as SYSTEM instead of at logon
                            (needs an elevated PowerShell)
      -Remove               delete the task again

  The interface has no password.  Use -Bind 0.0.0.0 only on a network you
  trust, or put an SSH tunnel or a reverse proxy in front of it.
#>
[CmdletBinding()]
param(
  [int]    $Port = 8080,
  [string] $Bind = "127.0.0.1",
  [string] $Scope = "",
  [string] $TaskName = "rigol-thd web",
  [switch] $AtStartup,
  [switch] $Remove
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path

if ($Remove) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
  Write-Host "Removed the scheduled task '$TaskName'."
  exit 0
}

if (-not (Test-Path (Join-Path $root "rigol_thd\cli.py"))) {
  throw "rigol_thd was not found in $root - run this from the unpacked folder."
}

# The Python that will run it: prefer the launcher, fall back to python.exe.
$py = (Get-Command py.exe -ErrorAction SilentlyContinue)
if ($py) { $exe = $py.Source; $pre = @("-3") }
else {
  $py = (Get-Command python.exe -ErrorAction SilentlyContinue)
  if (-not $py) { throw "Python 3.9 or newer was not found in PATH." }
  $exe = $py.Source; $pre = @()
}

& $exe @($pre + @("-c", "import numpy, sys; sys.exit(0)")) | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "numpy is missing.  Install it with:  $exe $pre -m pip install numpy"
}

$argline = @($pre + @("-m", "rigol_thd", "--web", "$Port", "--bind", $Bind))
if ($Scope -ne "") { $argline += @("--scope", $Scope, "--connect") }

$action = New-ScheduledTaskAction -Execute $exe `
            -Argument ($argline -join " ") -WorkingDirectory $root

# Keep it running: restart every minute, for a day's worth of attempts.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
              -DontStopIfGoingOnBatteries -StartWhenAvailable `
              -RestartInterval (New-TimeSpan -Minutes 1) -RestartCount 999 `
              -ExecutionTimeLimit (New-TimeSpan -Seconds 0)

if ($AtStartup) {
  $trigger = New-ScheduledTaskTrigger -AtStartup
  $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" `
                 -LogonType ServiceAccount -RunLevel Highest
} else {
  $trigger = New-ScheduledTaskTrigger -AtLogOn
  $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
                 -LogonType Interactive
}

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
  -Settings $settings -Principal $principal -Force | Out-Null

Write-Host "Registered the scheduled task '$TaskName'."
Write-Host "  command : $exe $($argline -join ' ')"
Write-Host "  folder  : $root"
Write-Host "  address : http://$(if ($Bind -eq '0.0.0.0') { $env:COMPUTERNAME } else { '127.0.0.1' }):$Port/"
Write-Host ""
Write-Host "Start it now with : Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Stop it with      : Stop-ScheduledTask  -TaskName '$TaskName'"
Write-Host "Remove it with    : powershell -File deploy\windows\install_task.ps1 -Remove"
if ($Bind -eq "0.0.0.0") {
  Write-Host ""
  Write-Host "Windows Firewall will ask once whether to allow the connection."
  Write-Host "To add the rule without the prompt (elevated PowerShell):"
  Write-Host "  New-NetFirewallRule -DisplayName 'rigol-thd' -Direction Inbound ``"
  Write-Host "    -Protocol TCP -LocalPort $Port -Action Allow -Profile Private"
}
