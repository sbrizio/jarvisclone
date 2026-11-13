# Installatore dell'agent di Jarvis per Windows. Lo lancia Stefano, da utente normale (non amministratore):
#   tasto destro -> "Esegui con PowerShell"   oppure   powershell -ExecutionPolicy Bypass -File install-windows.ps1
# Cosa fa: installa Python se manca (winget, solo per l'utente), copia l'agent in %LOCALAPPDATA%\JarvisAgent,
# lo abbina con il codice della dashboard e lo fa partire a ogni login (Utilità di pianificazione).
$ErrorActionPreference = "Stop"
$dir = Join-Path $env:LOCALAPPDATA "JarvisAgent"
New-Item -ItemType Directory -Force -Path $dir | Out-Null

function Find-Python {
  foreach ($c in @("pyw", "pythonw")) { $p = Get-Command $c -ErrorAction SilentlyContinue; if ($p) { return $p.Source } }
  $p = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\pythonw.exe" -ErrorAction SilentlyContinue | Select-Object -Last 1
  if ($p) { return $p.FullName }
  return $null
}
$py = Find-Python
if (-not $py) {
  Write-Host "Installo Python 3.12 (solo per questo utente)..."
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  $py = Find-Python
  if (-not $py) { throw "Python non trovato dopo l'installazione: riapri PowerShell e rilancia lo script." }
}
$pyc = $py -replace "pythonw.exe$", "python.exe" -replace "pyw.exe$", "py.exe"

# File dell'agent (scritti dalla dashboard qui sotto)
Set-Content -Path (Join-Path $dir "jarvis_agent.py") -Value $AGENT -Encoding UTF8
Set-Content -Path (Join-Path $dir "ca.crt") -Value $CA -Encoding ASCII
Set-Content -Path (Join-Path $dir "server.txt") -Value $SERVER -Encoding ASCII

$name = Read-Host "Nome di questo computer per Jarvis (invio = pc-windows)"
if (-not $name) { $name = "pc-windows" }
$code = Read-Host "Codice a 6 cifre (dashboard > Macchine > Computer > Codice per un computer)"
& $pyc (Join-Path $dir "jarvis_agent.py") --enroll $code --name $name
if ($LASTEXITCODE -ne 0) { throw "Abbinamento non riuscito: codice sbagliato o scaduto." }
# il token lo legge solo questo utente
icacls (Join-Path $dir "token.txt") /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null

$action = New-ScheduledTaskAction -Execute $py -Argument "`"$(Join-Path $dir 'jarvis_agent.py')`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "JarvisAgent" -Action $action -Trigger $trigger -Settings $settings -RunLevel Limited -Force | Out-Null
Start-ScheduledTask -TaskName "JarvisAgent"
Write-Host "Fatto: l'agent parte a ogni login. Per toglierlo: Unregister-ScheduledTask JarvisAgent; rimuovi $dir"
