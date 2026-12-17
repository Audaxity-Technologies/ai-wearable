<#
Turns this laptop into Audaxity's always-on server.

Before running, install (from their official sites):
  - Python 3.14       python.org        tick "Add python.exe to PATH"
  - PostgreSQL 18     postgresql.org    remember the 'postgres' password you choose
  - Tailscale         tailscale.com     sign in; same account on your phone

Then, in PowerShell **as Administrator**, from the bundle folder:
    powershell -ExecutionPolicy Bypass -File Hello\backend\scripts\home_server\2_install_on_home_laptop.ps1 -Bundle E:\audaxity-move

What it changes on this laptop, so nothing is a surprise:
  - copies Audaxity to C:\Audaxity and installs its Python packages
  - adds the pgvector extension files to PostgreSQL 18
  - creates the audaxity database user and loads your data into it
    (you type the postgres password at psql's own prompt)
  - registers a task, "Audaxity API", that starts the server at boot
  - on mains power: never sleep, and closing the lid does nothing
  - lets port 8000 in from Tailscale addresses only (100.64.0.0/10), not
    from the open internet or the local Wi-Fi
#>
param(
  [Parameter(Mandatory = $true)][string]$Bundle,
  [string]$Target = 'C:\Audaxity'
)
$ErrorActionPreference = 'Stop'
$pg = 'C:\Program Files\PostgreSQL\18'

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
  [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Run this in PowerShell opened as Administrator.' }
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { throw 'Python is not on PATH. Install Python 3.14 with "Add python.exe to PATH".' }
if (-not (Test-Path "$pg\bin\psql.exe")) { throw 'PostgreSQL 18 is not installed in its default folder.' }
$env:PATH = "$pg\bin;$env:PATH"

Write-Host '1/7 Copying Audaxity to' $Target
robocopy (Join-Path $Bundle 'Hello') $Target /E /NFL /NDL /NJH /NJS /NP | Out-Null
$backend = Join-Path $Target 'backend'
Copy-Item (Join-Path $Bundle 'backend.env') (Join-Path $backend '.env') -Force
robocopy (Join-Path $Bundle 'audio') (Join-Path $backend 'data\audio') /E /NFL /NDL /NJH /NJS /NP | Out-Null

Write-Host '2/7 Python packages (a few minutes; includes the local search model)...'
# One model folder for both this download and the server, which runs as
# SYSTEM and would otherwise look in a different user's cache and find nothing.
$env:HF_HOME = Join-Path $Target 'models'
& $python -m pip install --upgrade pip | Out-Null
& $python -m pip install -r (Join-Path $backend 'requirements-embeddings.txt')
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
& $python -c "from sentence_transformers import SentenceTransformer as S; S('BAAI/bge-small-en-v1.5')"

Write-Host '3/7 pgvector into PostgreSQL 18...'
Copy-Item (Join-Path $Bundle 'pgvector\lib\vector.dll') "$pg\lib" -Force
Copy-Item (Join-Path $Bundle 'pgvector\extension\*') "$pg\share\extension" -Force

Write-Host '4/7 Database user and databases (type the postgres password when psql asks)...'
Push-Location $backend
& $python scripts\setup_postgres.py
if ($LASTEXITCODE -ne 0) { Pop-Location; throw 'Postgres setup failed' }

Write-Host '5/7 Loading your data...'
$url = (Get-Content .env | Where-Object { $_ -match '^DATABASE_URL=' }) -replace '^DATABASE_URL=', ''
$env:PGPASSWORD = ([uri]$url).UserInfo.Split(':', 2)[1]
& pg_restore -h localhost -U audaxity -d audaxity --no-owner --role=audaxity --clean --if-exists (Join-Path $Bundle 'audaxity.dump')
Remove-Item Env:PGPASSWORD
Pop-Location

Write-Host '6/7 Start at boot...'
New-Item -ItemType Directory -Force (Join-Path $backend 'logs') | Out-Null
$run = "cd /d `"$backend`" && set HF_HOME=$Target\models&& `"$python`" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 >> logs\api.log 2>&1"
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c $run"
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'Audaxity API' -Action $action -Trigger $trigger -Principal $principal `
  -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName 'Audaxity API'

Write-Host '7/7 Power and firewall...'
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
powercfg /setactive SCHEME_CURRENT
Get-NetFirewallRule -DisplayName 'Audaxity API (Tailscale only)' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName 'Audaxity API (Tailscale only)' -Direction Inbound -Protocol TCP `
  -LocalPort 8000 -RemoteAddress 100.64.0.0/10 -Action Allow | Out-Null

Start-Sleep -Seconds 20
try {
  $h = Invoke-RestMethod http://localhost:8000/v1/health
  Write-Host "Server is up: $($h.status), storage $($h.storage)."
} catch { Write-Host "Not answering yet; it may still be loading. Log: $backend\logs\api.log" }

$ts = (& tailscale ip -4 2>$null | Select-Object -First 1)
$name = (& tailscale status --self --json 2>$null | ConvertFrom-Json).Self.DNSName
Write-Host ''
Write-Host 'Done. Keep this laptop plugged in; it can stay closed.'
if ($name) { Write-Host "In the Audaxity app: Settings -> server -> http://$($name.TrimEnd('.')):8000" }
elseif ($ts) { Write-Host "In the Audaxity app: Settings -> server -> http://${ts}:8000" }
else { Write-Host 'Sign in to Tailscale, then use this laptop''s Tailscale address with :8000 in the app.' }
Write-Host 'Then delete the bundle from the USB drive: it holds your keys.'
