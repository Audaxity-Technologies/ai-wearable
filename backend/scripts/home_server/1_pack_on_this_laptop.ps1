<#
Packs everything the home-server laptop needs into one folder: the code,
your Postgres data, recorded audio, the pgvector files and backend\.env.

Run on THIS laptop, from M:\Hello\backend:
    powershell -ExecutionPolicy Bypass -File scripts\home_server\1_pack_on_this_laptop.ps1 -Out E:\audaxity-move

-Out should be a USB drive (or a folder you then copy to one). The bundle
holds backend\.env, which has your API keys and database password: carry it
by hand, never through chat, email or a cloud drive, and delete it from the
USB once the new laptop is running.
#>
param([Parameter(Mandatory = $true)][string]$Out)
$ErrorActionPreference = 'Stop'
$backend = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$repo = Resolve-Path (Join-Path $backend '..')
$pg = 'C:\Program Files\PostgreSQL\18'
New-Item -ItemType Directory -Force $Out | Out-Null

Write-Host '1/4 Code (without node_modules, builds or local data)...'
robocopy $repo (Join-Path $Out 'Hello') /E /NFL /NDL /NJH /NJS /NP `
  /XD mobile node_modules .git android build .expo data data_device data_device2 data_phone __pycache__ .pytest_cache demo_output `
  /XF .env *.apk | Out-Null

Write-Host '2/4 Recorded audio...'
robocopy (Join-Path $backend 'data\audio') (Join-Path $Out 'audio') /E /NFL /NDL /NJH /NJS /NP | Out-Null

Write-Host '3/4 Database (pg_dump of audaxity)...'
$envFile = Join-Path $backend '.env'
$url = (Get-Content $envFile | Where-Object { $_ -match '^DATABASE_URL=' }) -replace '^DATABASE_URL=', ''
if (-not $url) { throw 'DATABASE_URL is not in backend\.env' }
$env:PGPASSWORD = ([uri]$url).UserInfo.Split(':', 2)[1]
& "$pg\bin\pg_dump.exe" -h localhost -U audaxity -Fc -f (Join-Path $Out 'audaxity.dump') audaxity
Remove-Item Env:PGPASSWORD
if ($LASTEXITCODE -ne 0) { throw 'pg_dump failed' }

Write-Host '4/4 pgvector files and backend\.env...'
$vec = Join-Path $Out 'pgvector'
New-Item -ItemType Directory -Force (Join-Path $vec 'lib'), (Join-Path $vec 'extension') | Out-Null
Copy-Item "$pg\lib\vector.dll" (Join-Path $vec 'lib')
Copy-Item "$pg\share\extension\vector*" (Join-Path $vec 'extension')
Copy-Item $envFile (Join-Path $Out 'backend.env')

Write-Host ''
Write-Host "Packed into $Out. It contains your keys (backend.env): move it by USB only."
Write-Host 'Next, on the other laptop: install Python 3.14, PostgreSQL 18 and Tailscale, then run'
Write-Host '  Hello\backend\scripts\home_server\2_install_on_home_laptop.ps1 from the bundle, as Administrator.'
